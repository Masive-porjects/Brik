"""Quality bench (Bloque 6, Q0): the yardstick every engine change is measured on.

For each song of the bench it produces the original, the result of Brik's
automatic route (Brik IA proposal -> mix when proposed -> master) and, when the
owner dropped one, the Moi export (same name + ``_moi``). All sides are brought
to the SAME integrated loudness (every side is turned DOWN to the quietest, so
no peak rises), written as FLAC and lettered A/B/C at random. The key, the
metrics and the report go to a separate private folder that is never uploaded.

    python scripts/quality_bench.py inventory --source DIR --private DIR [--work DIR]
    python scripts/quality_bench.py render --source DIR --out DIR --private DIR
        [--work DIR] [--moi-root DIR ...] [--no-separate] [--variant SIDE=FLAG,-FLAG ...]
    python scripts/quality_bench.py upload --out DIR --batch NAME

``upload`` sends ``<out>/pairs`` to ``ab/NAME/`` in the bucket the environment
names (``AUDIOMIND_R2_BUCKET``); the storage layer refuses the production
bucket outside production (decision D9).

The route is the Studio's, ported: ``build_recommendation`` decides, then
``brikMasterParams`` / ``brikMixOptions`` (``features/brik-ai/applyRecommendation.ts``)
turn the proposal into the master parameters and mix options, and the master
runs like ``POST /session/{id}/process`` (one bounded retry on a LUFS miss).
A test pins the ported presets to the Studio's ``PRESETS``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import secrets
import shutil
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import soundfile as sf

from audiomind.processing.separation_quality import bleed_estimate

#: Loudness all sides of a song end up at must agree within this (LU).
MATCH_TOLERANCE_LU = 0.1
AUDIO_EXTENSIONS = (".wav", ".flac", ".mp3", ".aif", ".aiff", ".m4a", ".ogg")
MOI_SUFFIX = "_moi"
LETTERS = "ABCDEFGH"

# ── the Studio's presets and proposal mapping, ported ──────────────────────

#: ``DEFAULT_PARAMS`` (studio ``adapters/api/client.ts``).
DEFAULT_PARAMS: dict[str, Any] = {
    "clarity_wet": 0.15,
    "clarity_brightness_db": 1.0,
    "compression_ratio": 2.0,
    "limiter_ceiling_db": -1.0,
    "transient_boost_db": 0.0,
    "saturation_drive_db": 0.0,
    "saturation_warmth_db": 0.0,
    "stereo_width": 1.0,
    "haas_delay_ms": 0.0,
    "output_bit_depth": 24,
    "processing_mode": "master",
    "output_sr": "same_as_input",
    "strict_mode": False,
}


def _preset(**changes: float) -> dict[str, Any]:
    return {**DEFAULT_PARAMS, **changes}


#: ``PRESETS`` (studio ``presentation/components/ModulePanel.tsx``).
PRESETS: dict[str, dict[str, Any]] = {
    "universal": _preset(target_lufs_db=-14),
    "fuego": _preset(compression_ratio=5.0, transient_boost_db=3.0, saturation_drive_db=2.0,
                     saturation_warmth_db=0.5, limiter_ceiling_db=-1.0, stereo_width=1.0,
                     haas_delay_ms=0, target_lufs_db=-12),
    "claridad": _preset(clarity_wet=0.35, clarity_brightness_db=4.0, compression_ratio=2.0,
                        transient_boost_db=2.0, stereo_width=1.3, haas_delay_ms=6,
                        target_lufs_db=-13),
    "cinta": _preset(saturation_drive_db=3.0, saturation_warmth_db=4.0, compression_ratio=2.0,
                     limiter_ceiling_db=-1.5, clarity_brightness_db=-0.5,
                     transient_boost_db=0.5, stereo_width=1.0, target_lufs_db=-12),
    "natural": _preset(compression_ratio=1.5, limiter_ceiling_db=-2.0, clarity_wet=0.05,
                       clarity_brightness_db=0.5, saturation_drive_db=0.3,
                       saturation_warmth_db=0.5, transient_boost_db=0.5, stereo_width=1.0,
                       haas_delay_ms=0, target_lufs_db=-14),
    "espacial": _preset(stereo_width=1.8, haas_delay_ms=15, clarity_brightness_db=2.0,
                        clarity_wet=0.3, compression_ratio=2.0, target_lufs_db=-13),
    "cinematico": _preset(stereo_width=1.6, haas_delay_ms=12, clarity_brightness_db=2.5,
                          clarity_wet=0.3, saturation_warmth_db=2.5, saturation_drive_db=2.0,
                          compression_ratio=2.5, transient_boost_db=2.5, target_lufs_db=-12),
    "empuje": _preset(compression_ratio=8.0, limiter_ceiling_db=-1.0, transient_boost_db=4.0,
                      saturation_drive_db=4.0, clarity_brightness_db=1.0, stereo_width=1.0,
                      haas_delay_ms=0, target_lufs_db=-12),
}

#: ``BRIK_PARAM_RANGE`` (applyRecommendation.ts).
BRIK_PARAM_RANGE: dict[str, tuple[float, float]] = {
    "clarity_brightness_db": (-6, 6),
    "compression_ratio": (1, 10),
    "transient_boost_db": (0, 6),
}


def brik_master_params(rec: Any) -> dict[str, Any]:
    """``brikMasterParams``: the preset, its target and the clamped deltas."""
    preset = PRESETS.get(rec.master.preset_id)
    if preset is None:
        raise ValueError(f"Unknown preset {rec.master.preset_id}")
    params = {**preset, "target_lufs_db": rec.master.target_lufs_db}
    for adjustment in rec.master.adjustments:
        low, high = BRIK_PARAM_RANGE[adjustment.param]
        value = float(params.get(adjustment.param) or 0) + adjustment.delta
        params[adjustment.param] = round(min(high, max(low, value)), 1)
    return params


def brik_mix_options(rec: Any) -> dict[str, Any] | None:
    """``brikMixOptions``: auto balance plus the non-zero trims, or None."""
    if rec.route != "mix_then_master" or not rec.mix:
        return None
    trims = {trim.stem: trim.db for trim in rec.mix.stem_trims if trim.db != 0}
    return {"auto_balance": rec.mix.auto_balance, "stem_trims": trims}


# ── files ──────────────────────────────────────────────────────────────────


def _is_audio(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS


def list_songs(source: Path) -> list[Path]:
    """The bench's songs, without the Moi exports."""
    return sorted(
        p for p in source.iterdir() if _is_audio(p) and not p.stem.endswith(MOI_SUFFIX)
    )


def find_moi(song: Path, roots: Sequence[Path]) -> Path | None:
    """``<song>_moi.<any audio extension>`` in the first root that has it."""
    for root in roots:
        if not root.is_dir():
            continue
        for candidate in sorted(root.iterdir()):
            if _is_audio(candidate) and candidate.stem == f"{song.stem}{MOI_SUFFIX}":
                return candidate
    return None


def read_audio(path: Path) -> tuple[np.ndarray, int]:
    """``(samples, channels)`` float64 and the native sample rate."""
    try:
        audio, sr = sf.read(path, always_2d=True, dtype="float64")
        return audio, int(sr)
    except Exception:  # noqa: BLE001 -- formats libsndfile cannot open
        import librosa

        y, sr = librosa.load(path, sr=None, mono=False)
        y = np.atleast_2d(np.asarray(y, dtype=np.float64))
        return y.T, int(sr)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "song"


# ── metrics ────────────────────────────────────────────────────────────────

#: A sample at or above this magnitude counts as clipped.
CLIP_LEVEL = 0.999
#: Below this (LUFS) a vocal stem is treated as empty.
NO_VOICE_LUFS = -50.0
#: A vocal stem this far below the instrumental (LU) or closer is a voice;
#: further down it is a lead or pad leaking into "vocals". Calibrated on the
#: first bench run: songs with a voice sit at -2..+3 LU, beats whose leads leak
#: at -8..-14 LU. Still an assumption between -6 and -8.
VOICE_PRESENT_LU = -6.0


def has_voice(vocal_ratio: float | None) -> bool:
    return vocal_ratio is not None and vocal_ratio >= VOICE_PRESENT_LU


def _spectral_deviation(mono: np.ndarray, sr: int, genre: str | None) -> list[float] | None:
    """Per-band deviation from the genre's target, in dB.

    The target is the released-music shape (``tonal_balance.TYPICAL_SHAPE_DB``,
    the same meter scale) tilted by the genre profile's offsets
    (``analyzer.GENRE_TARGET_PROFILES``). The profiles alone are pink-noise
    referenced while the meter reports spectral density, which biases a raw
    comparison by 12-25 dB per band (see the ``tonal_balance`` docstring).
    """
    from audiomind.analysis.analyzer import (
        TARGET_BANDS_HZ,
        analyze_band_energies,
        get_genre_target_profile,
    )
    from audiomind.analysis.tonal_balance import tonal_deviations

    deviations = tonal_deviations(analyze_band_energies(mono, sr, list(TARGET_BANDS_HZ)))
    if not deviations:
        return None
    profile = np.asarray(get_genre_target_profile(genre or "other"), dtype=float)
    tilt = profile - profile.mean()
    return [round(d.deviation_db - float(t), 1) for d, t in zip(deviations, tilt, strict=True)]


def tone_issues(band_energies_db: list[float] | None) -> list[str]:
    """Bands this far from released music (``TONE_THRESHOLD_DB``), as text.

    The same reading Brik's proposal uses (``tonal_balance``): "400 Hz +4.1"
    reads as more low-mid energy than typical (mud), "10000 Hz -5.0" as
    missing air. Biggest first.
    """
    from audiomind.analysis.tonal_balance import TONE_THRESHOLD_DB, tonal_deviations

    far = [d for d in tonal_deviations(band_energies_db)
           if abs(d.deviation_db) >= TONE_THRESHOLD_DB]
    far.sort(key=lambda d: -abs(d.deviation_db))
    return [f"{d.band_hz} Hz {d.deviation_db:+.1f}" for d in far]


def measure(audio: np.ndarray, sr: int, genre: str | None) -> dict[str, Any]:
    """Objective metrics of one delivered result. ``audio`` is (samples, ch)."""
    from audiomind.analysis.tonal_balance import BALANCE_BANDS_HZ, BANDS_HZ
    from audiomind.processing.loudness import measure_lra, measure_lufs
    from audiomind.processing.spatial import measure_stereo_correlation
    from audiomind.processing.truepeak import calculate_crest_factor, measure_true_peak

    channels = audio.T
    bands = _spectral_deviation(audio.mean(axis=1), sr, genre)
    judged = [v for hz, v in zip(BANDS_HZ, bands or [], strict=False) if hz in BALANCE_BANDS_HZ]
    lra = measure_lra(channels, sr)
    correlation = measure_stereo_correlation(channels)
    return {
        "lufs": round(measure_lufs(channels, sr), 2),
        "true_peak_db": round(float(measure_true_peak(channels, sr)), 2),
        "lra": None if lra is None else round(lra, 1),
        "crest_db": round(calculate_crest_factor(channels), 1),
        "spectral_deviation_db": (
            round(float(np.sqrt(np.mean(np.square(judged)))), 1) if judged else None
        ),
        "spectral_bands_db": bands,
        "stereo_correlation": None if correlation is None else round(correlation, 3),
        "clipped_samples": int(np.count_nonzero(np.abs(audio) >= CLIP_LEVEL)),
        "sample_rate": sr,
        "channels": int(audio.shape[1]),
        "duration_s": round(audio.shape[0] / sr, 1),
    }


def vocal_ratio_db(vocals: np.ndarray, instrumental: np.ndarray, sr: int) -> float | None:
    """Voice minus instrumental integrated loudness (LU), None without a voice."""
    from audiomind.processing.loudness import measure_lufs

    voice = measure_lufs(vocals.T, sr)
    if voice <= NO_VOICE_LUFS:
        return None
    return round(voice - measure_lufs(instrumental.T, sr), 1)


Separator = Callable[[Path, Path], dict[str, str]]


def separation_metrics(path: Path, stems_dir: Path, separate: Separator) -> dict[str, Any]:
    """Voice/instrumental ratio and bleed of one file's 4-stem separation."""
    stems = separate(path, stems_dir)
    audio = {name: read_audio(Path(p)) for name, p in stems.items()}
    sr = next(iter(audio.values()))[1]
    arrays = {name: a for name, (a, _) in audio.items()}
    instrumental = sum(a for name, a in arrays.items() if name != "vocals")
    vocals = arrays.get("vocals")
    return {
        "vocal_ratio_db": (
            None if vocals is None or isinstance(instrumental, int)
            else vocal_ratio_db(vocals, instrumental, sr)
        ),
        "bleed": bleed_estimate(arrays, sr),
    }


def demucs_separate(path: Path, stems_dir: Path) -> dict[str, str]:
    """The product's separation (``split_audio``, cached by content hash)."""
    from audiomind.processing.splitter import split_audio

    return dict(split_audio(path, output_dir=stems_dir)["stems"])


# ── Brik's automatic route, in process ─────────────────────────────────────

BrikRoute = Callable[[Path, Path], tuple[Path, dict[str, Any]]]


def brik_route(song: Path, work: Path) -> tuple[Path, dict[str, Any]]:
    """Proposal -> mix (when proposed) -> master, like the Studio's "Aprobar"."""
    from audiomind.analysis.analyzer import analyze_audio
    from audiomind.analysis.key import estimate_key
    from audiomind.analysis.recommendation import build_recommendation
    from audiomind.analysis.verdict import build_verdict
    from audiomind.api.mastering import _retry_once_on_lufs_miss
    from audiomind.config import settings
    from audiomind.models.audio import MasteringParameters
    from audiomind.processing.engine import process_audio
    from audiomind.processing.mix_engine import build_mix
    from audiomind.processing.presets import PRESET_CHAINS
    from audiomind.services.agent_jobs import _band_energies

    started = time.perf_counter()
    slug = _slug(song.stem)
    analysis = analyze_audio(song)
    bands = _band_energies(str(song), analysis.sample_rate)
    verdict = build_verdict(analysis, bands)
    rec = build_recommendation(
        analysis, verdict, stems_ready=False, spectrum_measured=bands is not None,
        band_energies_db=bands, key=estimate_key(song),
    )
    params = brik_master_params(rec)
    mix = brik_mix_options(rec)
    source, master_analysis, mix_metadata, stems_dir = song, analysis, None, None
    if mix is not None:
        # The mix engine keeps its stems under ``settings.output_dir``.
        settings.output_dir = work
        session_id = f"bench-{slug}"
        result = build_mix(
            session_id, str(song), dimension_profiles={},
            auto_balance=mix["auto_balance"], stem_trims=mix["stem_trims"] or None,
            output_path=work / f"{slug}_mix.wav",
        )
        source = Path(result["mix_path"])
        mix_metadata = result.get("mix_metadata")
        stems_dir = work / session_id / "stems"
        master_analysis = analyze_audio(source)
    out = work / f"{slug}_brik.wav"
    model = MasteringParameters.model_validate(params)
    # Like ``POST /session/{id}/process``: the first attempt without the mix
    # handshake, then the bounded retry on a LUFS miss (which carries it).
    result = process_audio(input_path=str(source), output_path=out, params=model,
                           analysis_result=master_analysis)
    preset_entry = PRESET_CHAINS.get(rec.master.preset_id)
    retried = False
    if preset_entry is not None:
        result, retried = _retry_once_on_lufs_miss(
            result=result, session=None, params=model, output_path=out,
            preset_entry=preset_entry, progress_cb=lambda _p: None,
            master_input=SimpleNamespace(input_path=str(source), mix_metadata=mix_metadata),
            analysis=master_analysis,
        )
    return Path(result.get("output_path", out)), {
        "route": rec.route,
        "mix_state": rec.input.mix_state,
        "already_mastered": rec.input.already_mastered,
        "recording_quality": rec.input.recording_quality,
        "genre": rec.input.genre,
        "genre_confidence": rec.input.genre_confidence,
        "preset_id": rec.master.preset_id,
        "target_lufs_db": rec.master.target_lufs_db,
        "adjustments": [{"param": a.param, "delta": a.delta} for a in rec.master.adjustments],
        "mix": mix,
        "tone_issues": tone_issues(bands),
        "warnings": [str(getattr(w, "code", w)) for w in rec.warnings],
        "summary": rec.summary,
        "retried": retried,
        "stems_dir": str(stems_dir) if stems_dir else None,
        "seconds": round(time.perf_counter() - started, 1),
    }


# ── the blind render ───────────────────────────────────────────────────────


def match_loudness(
    sides: dict[str, tuple[np.ndarray, int]],
) -> tuple[dict[str, tuple[np.ndarray, int]], float]:
    """Every side turned down to the quietest side's integrated loudness."""
    from audiomind.processing.loudness import measure_lufs

    levels = {name: measure_lufs(a.T, sr) for name, (a, sr) in sides.items()}
    target = min(levels.values())
    matched = {
        name: (a * 10 ** ((target - levels[name]) / 20), sr) for name, (a, sr) in sides.items()
    }
    for name, (a, sr) in matched.items():
        got = measure_lufs(a.T, sr)
        assert abs(got - target) <= MATCH_TOLERANCE_LU, (name, got, target)
    return matched, round(target, 2)


def assign_letters(names: list[str], rng: Any) -> dict[str, str]:
    """``{"A": side, "B": side, ...}`` in a random order."""
    shuffled = list(names)
    rng.shuffle(shuffled)
    return {LETTERS[i]: name for i, name in enumerate(shuffled)}


def _load_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _jsonable(value: Any) -> Any:
    """Engine models (pydantic) as plain dicts."""
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=_jsonable),
                    encoding="utf-8")


def _fmt(value: Any) -> str:
    return "—" if value is None else str(value)


def write_report(metrics: dict[str, Any], path: Path) -> None:
    """One Markdown table: every song, every side, every metric."""
    head = ("| Song | Side | LUFS | TP dBTP | LRA | Crest dB | Spectral dev dB | Corr | "
            "Voice/inst LU | Clipped | Bleed % | Route / state |")
    lines = ["# Quality bench report", "",
             "Listen blind first: this table names the sides.", "", head,
             "|" + "---|" * 12]
    for song, entry in metrics.items():
        routes = {"brik": entry.get("brik", {}), **entry.get("variants", {})}
        for side, m in entry["results"].items():
            brik = routes.get(side)
            note = (f"{brik.get('route')} / {brik.get('mix_state')} / {brik.get('preset_id')}"
                    if brik else "")
            bleed = (m.get("bleed") or {}).get("overall_pct")
            lines.append(
                f"| {song} | {side} | {_fmt(m['lufs'])} | {_fmt(m['true_peak_db'])} | "
                f"{_fmt(m['lra'])} | {_fmt(m['crest_db'])} | {_fmt(m['spectral_deviation_db'])} | "
                f"{_fmt(m['stereo_correlation'])} | {_fmt(m.get('vocal_ratio_db'))} | "
                f"{m['clipped_samples']} | {_fmt(bleed)} | {note} |"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@contextlib.contextmanager
def _flags_on(flags: Sequence[str]) -> Iterator[None]:
    """Turn the given ``settings`` flags on (``-flag``: off), and back after."""
    from audiomind.config import settings

    wanted = {flag.lstrip("-"): not flag.startswith("-") for flag in flags}
    before = {flag: getattr(settings, flag) for flag in wanted}
    try:
        for flag, value in wanted.items():
            setattr(settings, flag, value)
        yield
    finally:
        for flag, value in before.items():
            setattr(settings, flag, value)


def _seed_stems(work: Path, variant_work: Path) -> None:
    """Copy the separated stems into a variant's work folder (no new Demucs run)."""
    for session in work.glob("bench-*"):
        target = variant_work / session.name
        if (session / "stems").is_dir() and not target.exists():
            shutil.copytree(session, target)


def render(
    songs: list[Path],
    out: Path,
    private: Path,
    *,
    moi_roots: Sequence[Path],
    work: Path | None = None,
    brik: BrikRoute = brik_route,
    separate: Separator | None = demucs_separate,
    rng: Any = None,
    variants: Mapping[str, Sequence[str]] | None = None,
) -> None:
    """Render, letter and measure every song; resumable after a cut.

    ``variants`` (Bloque 6 T8) adds one blind side per entry: the Brik route
    rendered again with those ``settings`` flags on, e.g.
    ``{"brik_q6": ("engineer_mix", "delivery_qc")}``; a ``-flag`` turns it off,
    e.g. ``{"brik_before": ("-master_stereo_guard",)}``.
    """
    rng = rng or secrets.SystemRandom()
    work = work or private / "work"
    pairs_dir = out / "pairs"
    for folder in (work, pairs_dir, private):
        folder.mkdir(parents=True, exist_ok=True)
    key_path, manifest_path = private / "key.json", pairs_dir / "manifest.json"
    metrics_path = private / "metrics.json"
    key = _load_json(key_path, {})
    manifest = _load_json(manifest_path, {"kind": "bench", "pairs": []})["pairs"]
    metrics = _load_json(metrics_path, {})
    done = {item["pair"] for item in manifest}
    # Numbers are stable per song: a song added later takes the next free one,
    # so the owner can keep dropping songs and Moi exports into the bench.
    numbers = {entry["song"]: pair for pair, entry in key.items()}
    next_number = max((int(p) for p in key), default=0)
    for song in songs:
        pair = numbers.get(song.name)
        if pair is None:
            next_number += 1
            pair = f"{next_number:02d}"
        if pair in done:
            print(f"{pair} {song.name}: already rendered", flush=True)
            continue
        brik_path, info = brik(song, work)
        paths = {"original": song, "brik": brik_path}
        variant_info: dict[str, Any] = {}
        for side, flags in (variants or {}).items():
            variant_work = work / side
            variant_work.mkdir(parents=True, exist_ok=True)
            _seed_stems(work, variant_work)
            with _flags_on(flags):
                paths[side], variant_info[side] = brik(song, variant_work)
            variant_info[side]["flags"] = list(flags)
        moi = find_moi(song, moi_roots)
        if moi is not None:
            paths["moi"] = moi
        delivered = {name: read_audio(p) for name, p in paths.items()}
        results = {}
        for name, (audio, sr) in delivered.items():
            results[name] = measure(audio, sr, info.get("genre"))
            if separate is not None:
                sep_dir = work / "stems" / f"{_slug(song.stem)}-{name}"
                results[name].update(separation_metrics(paths[name], sep_dir, separate))
        matched, lufs = match_loudness(delivered)
        letters = assign_letters(list(matched), rng)
        for letter, name in letters.items():
            audio, sr = matched[name]
            sf.write(pairs_dir / f"{pair}_{letter}.flac", audio, sr, subtype="PCM_24")
        key[pair] = {"song": song.name, "sides": letters}
        manifest.append({"pair": pair, "title": song.stem, "lufs": lufs,
                         "genre": info.get("genre"), "sides": list(letters)})
        metrics[song.name] = {"pair": pair, "brik": info, "results": results,
                              "sources": {n: str(p) for n, p in paths.items()}}
        if variant_info:
            metrics[song.name]["variants"] = variant_info
        _save_json(key_path, key)
        _save_json(manifest_path, {"kind": "bench", "pairs": manifest})
        _save_json(metrics_path, metrics)
        write_report(metrics, private / "report.md")
        print(f"{pair} {song.name}: {len(letters)} sides at {lufs:.2f} LUFS", flush=True)
    print(f"key -> {key_path} (keep it apart; never upload it)")


# ── inventory ──────────────────────────────────────────────────────────────


def inventory(songs: list[Path], private: Path, work: Path,
              separate: Separator | None = demucs_separate) -> list[dict[str, Any]]:
    """Name, duration, format, rate, loudness, state and voice of every file."""
    from audiomind.analysis.analyzer import analyze_audio
    from audiomind.analysis.recommendation import detected_mix_state
    from audiomind.analysis.verdict import build_verdict
    from audiomind.services.agent_jobs import _band_energies

    rows = []
    for song in songs:
        audio, sr = read_audio(song)
        analysis = analyze_audio(song)
        bands = _band_energies(str(song), analysis.sample_rate)
        verdict = build_verdict(analysis, bands)
        row = {
            "name": song.name,
            "format": song.suffix.lower().lstrip("."),
            "duration_s": round(audio.shape[0] / sr, 1),
            "sample_rate": sr,
            "genre": analysis.detected_genre,
            "genre_confidence": round(float(analysis.genre_confidence), 2),
            "state": detected_mix_state(analysis, verdict),
            "route": verdict.recommended_path,
            "tone_issues": tone_issues(bands),
            **{k: v for k, v in measure(audio, sr, analysis.detected_genre).items()
               if k in ("lufs", "true_peak_db", "lra", "crest_db", "spectral_deviation_db")},
        }
        if separate is not None:
            row.update(separation_metrics(song, work / "stems" / f"{_slug(song.stem)}-original",
                                          separate))
            row["has_voice"] = has_voice(row["vocal_ratio_db"])
        rows.append(row)
        print(f"{song.name}: {row['lufs']} LUFS, {row['state']}", flush=True)
    _save_json(private / "inventory.json", rows)
    head = ("| File | Fmt | Dur s | SR | LUFS | TP | LRA | Crest | Genre | State | Route | "
            "Voice | Voice/inst LU | Tone vs released music |")
    lines = ["# Bench inventory", "", head, "|" + "---|" * 14]
    for r in rows:
        lines.append(
            f"| {r['name']} | {r['format']} | {r['duration_s']} | {r['sample_rate']} | "
            f"{r['lufs']} | {r['true_peak_db']} | {_fmt(r['lra'])} | {r['crest_db']} | "
            f"{r['genre']} ({r['genre_confidence']}) | {r['state']} | {r['route']} | "
            f"{_fmt(r.get('has_voice'))} | {_fmt(r.get('vocal_ratio_db'))} | "
            f"{', '.join(r['tone_issues']) or '—'} |"
        )
    (private / "inventory.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rows


def upload(out: Path, batch: str) -> None:
    from audiomind.services import storage

    for path in sorted((out / "pairs").iterdir()):
        content_type = "audio/flac" if path.suffix == ".flac" else "application/json"
        storage.upload_file(str(path), f"ab/{batch}/{path.name}", content_type=content_type)
        print("uploaded", f"ab/{batch}/{path.name}", flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    inv = sub.add_parser("inventory")
    ren = sub.add_parser("render")
    for p in (inv, ren):
        p.add_argument("--source", type=Path, required=True)
        p.add_argument("--private", type=Path, required=True)
        p.add_argument("--work", type=Path)
        p.add_argument("--no-separate", action="store_true")
    ren.add_argument("--out", type=Path, required=True)
    ren.add_argument("--moi-root", type=Path, action="append", default=[])
    ren.add_argument("--variant", action="append", default=[], metavar="SIDE=FLAG[,FLAG]",
                     help="one more blind side: Brik with these settings flags on (-flag: off)")
    up = sub.add_parser("upload")
    up.add_argument("--out", type=Path, required=True)
    up.add_argument("--batch", required=True)
    args = parser.parse_args(argv)

    if args.command == "upload":
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", args.batch):
            parser.error("--batch must match the A/B page's batch pattern")
        upload(args.out, args.batch)
        return 0
    variants: dict[str, tuple[str, ...]] = {}
    if args.command == "render":
        from audiomind.config import settings

        for spec in args.variant:
            side, _, names = spec.partition("=")
            flags = tuple(f for f in names.split(",") if f)
            if not re.fullmatch(r"[a-z0-9_]{1,30}", side) or side in ("original", "brik", "moi"):
                parser.error(f"bad variant side: {side!r}")
            for flag in flags:
                if not isinstance(getattr(settings, flag.lstrip("-"), None), bool):
                    parser.error(f"unknown flag: {flag}")
            variants[side] = flags
    separate = None if args.no_separate else demucs_separate
    work = args.work or args.private / "work"
    songs = list_songs(args.source)
    if args.command == "inventory":
        inventory(songs, args.private, work, separate)
        return 0
    if args.private.resolve().is_relative_to(args.out.resolve()):
        # Everything under --out/pairs is uploadable: key and report live apart.
        parser.error("--private must be outside --out, so the key is never uploaded")
    roots = [*args.moi_root, args.source, args.source.parent]
    render(songs, args.out, args.private, moi_roots=roots, work=work, separate=separate,
           variants=variants)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
