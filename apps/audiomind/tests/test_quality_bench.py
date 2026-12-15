"""Bloque 6, Q0: the quality bench script (scripts/quality_bench.py)."""

from __future__ import annotations

import importlib.util
import json
import random
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import soundfile as sf

from audiomind.processing.loudness import measure_lufs

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "quality_bench.py"
_STUDIO = _ROOT.parent / "studio" / "src"
SR = 44100


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("quality_bench", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = _load()


def _tone(seconds: float = 3.0, freq: float = 220.0, gain: float = 0.3) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    left = gain * np.sin(2 * np.pi * freq * t)
    right = gain * np.sin(2 * np.pi * freq * t + 0.3)
    return np.stack([left, right], axis=1)


def _rec(route: str = "master_only", preset: str = "fuego", target: float = -12.0,
         adjustments: list[tuple[str, float]] | None = None,
         trims: list[tuple[str, float]] | None = None) -> SimpleNamespace:
    mix = None
    if route == "mix_then_master":
        mix = SimpleNamespace(
            auto_balance=True,
            stem_trims=[SimpleNamespace(stem=s, db=d) for s, d in (trims or [])],
        )
    return SimpleNamespace(
        route=route,
        mix=mix,
        master=SimpleNamespace(
            preset_id=preset,
            target_lufs_db=target,
            adjustments=[SimpleNamespace(param=p, delta=d) for p, d in (adjustments or [])],
        ),
    )


# ── the Studio's proposal → parameters mapping, ported ─────────────────────


def _ts_number_pairs(block: str) -> dict[str, float]:
    return {k: float(v) for k, v in re.findall(r"(\w+):\s*(-?\d+(?:\.\d+)?)", block)}


def test_the_ported_presets_match_the_studio_ones() -> None:
    """A drift between the Studio's PRESETS and the port would bench a route
    the product never runs."""
    client = (_STUDIO / "adapters" / "api" / "client.ts").read_text(encoding="utf-8")
    default_block = re.search(r"DEFAULT_PARAMS: MasteringParameters = \{(.*?)\};", client, re.S)
    assert default_block is not None
    defaults = _ts_number_pairs(default_block.group(1))
    panel = (_STUDIO / "presentation" / "components" / "ModulePanel.tsx").read_text(
        encoding="utf-8"
    )
    presets = re.findall(r'id: "(\w+)",.*?params: \{(.*?)\}', panel, re.S)
    assert len(presets) == 8
    assert set(bench.PRESETS) == {pid for pid, _ in presets}
    for pid, block in presets:
        expected = {**defaults, **_ts_number_pairs(block)}
        ported = bench.PRESETS[pid]
        for key, value in expected.items():
            assert ported[key] == pytest.approx(value), (pid, key)


def test_master_params_apply_the_target_and_the_clamped_deltas() -> None:
    rec = _rec(adjustments=[("clarity_brightness_db", 9.0), ("compression_ratio", -1.5)])
    params = bench.brik_master_params(rec)
    assert params["target_lufs_db"] == -12.0
    # 1.0 (preset) + 9 clamps at the knob's top, 6.
    assert params["clarity_brightness_db"] == 6.0
    assert params["compression_ratio"] == 3.5  # 5.0 - 1.5
    assert params["transient_boost_db"] == 3.0  # untouched preset value


def test_master_params_refuse_an_unknown_preset() -> None:
    with pytest.raises(ValueError, match="Unknown preset"):
        bench.brik_master_params(_rec(preset="nope"))


def test_mix_options_only_for_a_mix_first_proposal() -> None:
    assert bench.brik_mix_options(_rec()) is None
    options = bench.brik_mix_options(
        _rec(route="mix_then_master", trims=[("vocals_db", 1.5), ("bass_db", 0.0)])
    )
    assert options == {"auto_balance": True, "stem_trims": {"vocals_db": 1.5}}


# ── loudness matching, letters and the Moi lookup ──────────────────────────


def test_match_loudness_brings_every_side_to_the_quietest_one() -> None:
    sides = {"original": (_tone(gain=0.1), SR), "brik": (_tone(gain=0.5), SR),
             "moi": (_tone(gain=0.3), SR)}
    before = {name: measure_lufs(a.T, sr) for name, (a, sr) in sides.items()}
    matched, lufs = bench.match_loudness(sides)
    assert lufs == pytest.approx(min(before.values()), abs=0.1)
    for audio, sr in matched.values():
        assert abs(measure_lufs(audio.T, sr) - lufs) <= bench.MATCH_TOLERANCE_LU
    # Nobody is turned up, so no peak can rise past what was delivered.
    for name in sides:
        assert np.max(np.abs(matched[name][0])) <= np.max(np.abs(sides[name][0])) + 1e-9


def test_assign_letters_is_a_permutation_of_the_sides() -> None:
    letters = bench.assign_letters(["original", "brik", "moi"], random.Random(3))
    assert list(letters) == ["A", "B", "C"]
    assert sorted(letters.values()) == ["brik", "moi", "original"]


def test_find_moi_accepts_any_audio_extension(tmp_path: Path) -> None:
    song = tmp_path / "source" / "Vintage.mp3"
    song.parent.mkdir()
    song.write_bytes(b"")
    assert bench.find_moi(song, [tmp_path, song.parent]) is None
    moi = tmp_path / "Vintage_moi.wav"
    moi.write_bytes(b"")
    assert bench.find_moi(song, [tmp_path, song.parent]) == moi


def test_list_songs_skips_the_moi_exports(tmp_path: Path) -> None:
    for name in ("a.mp3", "a_moi.wav", "b.wav", "notes.txt"):
        (tmp_path / name).write_bytes(b"")
    assert [p.name for p in bench.list_songs(tmp_path)] == ["a.mp3", "b.wav"]


# ── metrics ────────────────────────────────────────────────────────────────


def test_measure_reports_every_metric_the_brief_names() -> None:
    audio = _tone(gain=0.5)
    m = bench.measure(audio, SR, "trap")
    for key in ("lufs", "true_peak_db", "lra", "crest_db", "spectral_deviation_db",
                "stereo_correlation", "clipped_samples"):
        assert key in m
    assert m["clipped_samples"] == 0
    assert m["stereo_correlation"] == pytest.approx(np.cos(0.3), abs=0.02)


def test_measure_counts_clipped_samples_and_has_no_correlation_in_mono() -> None:
    mono = np.clip(_tone(gain=2.0)[:, :1], -1.0, 1.0)
    m = bench.measure(mono, SR, None)
    assert m["clipped_samples"] > 1000
    assert m["stereo_correlation"] is None


def test_tone_issues_name_the_bands_away_from_released_music() -> None:
    from audiomind.analysis.tonal_balance import TYPICAL_SHAPE_DB

    assert bench.tone_issues(list(TYPICAL_SHAPE_DB)) == []
    muddy = list(TYPICAL_SHAPE_DB)
    muddy[2] += 6.0  # 400 Hz
    issues = bench.tone_issues(muddy)
    assert len(issues) >= 1 and issues[0].startswith("400 Hz +")
    assert all(isinstance(i, str) for i in issues)
    assert bench.tone_issues(None) == []


def test_saved_json_accepts_engine_models(tmp_path: Path) -> None:
    from audiomind.models.audio import Deficiency

    deficiency = Deficiency(band_hz=400, delta_db=-4.0, direction="excess")
    bench._save_json(tmp_path / "x.json", {"d": [deficiency]})
    assert json.loads((tmp_path / "x.json").read_text(encoding="utf-8"))["d"][0]["band_hz"] == 400


def test_bleed_is_near_zero_for_disjoint_stems_and_grows_with_leakage() -> None:
    n = SR * 2
    t = np.arange(n) / SR
    low = np.sin(2 * np.pi * 100 * t)
    high = np.sin(2 * np.pi * 5000 * t)
    clean = bench.bleed_estimate({"bass": low, "vocals": high}, SR)
    assert clean["overall_pct"] < 1.0
    leaky = bench.bleed_estimate({"bass": low + 0.03 * high, "vocals": high}, SR)
    assert leaky["per_stem_pct"]["bass"] > clean["per_stem_pct"]["bass"]
    assert leaky["overall_pct"] > clean["overall_pct"]


def test_the_bench_uses_the_engine_bleed_estimate_not_a_copy() -> None:
    from audiomind.processing import separation_quality

    # One implementation: the bench (and stems_6s_eval through it) imports it.
    assert bench.bleed_estimate is separation_quality.bleed_estimate
    assert "def bleed_estimate" not in _SCRIPT.read_text(encoding="utf-8")


def test_a_missing_value_reads_as_a_dash() -> None:
    assert bench._fmt(None) == "—"
    text = _SCRIPT.read_text(encoding="utf-8")
    assert "Ã" not in text and "â”" not in text  # no mojibake


def test_a_faint_vocal_stem_is_bleed_not_a_voice() -> None:
    assert bench.has_voice(None) is False
    assert bench.has_voice(-27.8) is False  # a lead synth leaking into "vocals"
    assert bench.has_voice(-9.1) is False  # bench beats: leads leak at -8..-14 LU
    assert bench.has_voice(-1.8) is True  # bench songs with a voice: -2..+3 LU
    assert bench.has_voice(-4.0) is True


def test_vocal_ratio_is_none_when_there_is_no_voice() -> None:
    inst = _tone(gain=0.3)
    assert bench.vocal_ratio_db(np.zeros_like(inst), inst, SR) is None
    ratio = bench.vocal_ratio_db(_tone(gain=0.15, freq=440), inst, SR)
    assert ratio == pytest.approx(-6.0, abs=0.5)


# ── the blind render ───────────────────────────────────────────────────────


def _fake_brik(song: Path, work: Path) -> tuple[Path, dict[str, Any]]:
    audio, sr = sf.read(song, always_2d=True)
    out = work / f"{song.stem}_brik.wav"
    sf.write(out, np.clip(audio * 2.5, -1, 1), sr)
    return out, {"route": "master_only", "preset_id": "universal", "mix_state": "mixed"}


def _bench_dirs(tmp_path: Path) -> tuple[Path, Path, Path]:
    source, out, private = tmp_path / "source", tmp_path / "blind", tmp_path / "private"
    source.mkdir()
    sf.write(source / "one.wav", _tone(gain=0.2), SR)
    sf.write(source / "two.wav", _tone(gain=0.1, freq=330), SR)
    sf.write(tmp_path / "two_moi.wav", _tone(gain=0.6, freq=330), SR)
    return source, out, private


def test_render_writes_equal_loudness_sides_with_the_key_apart(tmp_path: Path) -> None:
    source, out, private = _bench_dirs(tmp_path)
    bench.render(bench.list_songs(source), out, private, moi_roots=[tmp_path, source],
                 brik=_fake_brik, separate=None, rng=random.Random(1))

    key = json.loads((private / "key.json").read_text(encoding="utf-8"))
    manifest = json.loads((out / "pairs" / "manifest.json").read_text(encoding="utf-8"))
    assert [p["pair"] for p in manifest["pairs"]] == ["01", "02"]
    assert manifest["pairs"][0]["sides"] == ["A", "B"]  # no Moi export for "one"
    assert manifest["pairs"][1]["sides"] == ["A", "B", "C"]
    # Nothing uploadable names a side.
    uploadable = " ".join(p.read_text(encoding="utf-8") for p in (out / "pairs").glob("*.json"))
    for word in ("original", "brik", "moi"):
        assert word not in uploadable
    assert not list(out.rglob("key*"))
    for pair in manifest["pairs"]:
        levels = []
        for side in pair["sides"]:
            audio, sr = sf.read(out / "pairs" / f"{pair['pair']}_{side}.flac", always_2d=True)
            levels.append(measure_lufs(audio.T, sr))
        assert max(levels) - min(levels) <= 2 * bench.MATCH_TOLERANCE_LU
        assert sorted(key[pair["pair"]]["sides"].values()) == sorted(
            ["original", "brik", "moi"][: len(pair["sides"])]
        )
    metrics = json.loads((private / "metrics.json").read_text(encoding="utf-8"))
    assert set(metrics["two.wav"]["results"]) == {"original", "brik", "moi"}
    assert metrics["two.wav"]["brik"]["route"] == "master_only"
    report = (private / "report.md").read_text(encoding="utf-8")
    assert "| two.wav | moi |" in report


def test_render_resumes_without_touching_a_finished_pair(tmp_path: Path) -> None:
    source, out, private = _bench_dirs(tmp_path)
    songs = bench.list_songs(source)
    bench.render(songs, out, private, moi_roots=[tmp_path], brik=_fake_brik,
                 separate=None, rng=random.Random(1))
    first = (private / "key.json").read_text(encoding="utf-8")
    calls: list[str] = []

    def counting(song: Path, work: Path) -> tuple[Path, dict[str, Any]]:
        calls.append(song.name)
        return _fake_brik(song, work)

    bench.render(songs, out, private, moi_roots=[tmp_path], brik=counting,
                 separate=None, rng=random.Random(99))
    assert calls == []
    assert (private / "key.json").read_text(encoding="utf-8") == first


def test_a_song_added_later_gets_the_next_number_and_keeps_the_others(tmp_path: Path) -> None:
    """The owner adds songs (and Moi exports) over time: numbers stay put."""
    source, out, private = _bench_dirs(tmp_path)
    bench.render(bench.list_songs(source), out, private, moi_roots=[tmp_path],
                 brik=_fake_brik, separate=None, rng=random.Random(1))
    sf.write(source / "aaa.wav", _tone(gain=0.2, freq=550), SR)  # sorts first

    bench.render(bench.list_songs(source), out, private, moi_roots=[tmp_path],
                 brik=_fake_brik, separate=None, rng=random.Random(1))

    key = json.loads((private / "key.json").read_text(encoding="utf-8"))
    assert {p: k["song"] for p, k in key.items()} == {
        "01": "one.wav", "02": "two.wav", "03": "aaa.wav"
    }
    manifest = json.loads((out / "pairs" / "manifest.json").read_text(encoding="utf-8"))
    assert [p["pair"] for p in manifest["pairs"]] == ["01", "02", "03"]


def test_main_refuses_a_private_folder_inside_the_upload_folder(tmp_path: Path) -> None:
    source, out, _ = _bench_dirs(tmp_path)
    with pytest.raises(SystemExit):
        bench.main(["render", "--source", str(source), "--out", str(out),
                    "--private", str(out / "private")])


def test_a_variant_side_renders_brik_with_its_flags_on_and_restores_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bloque 6 T8: the Q2-Q4 flags as one more blind side, next to today's Brik."""
    from audiomind.config import settings

    monkeypatch.setattr(settings, "engineer_mix", False)
    monkeypatch.setattr(settings, "delivery_qc", False)
    source, out, private = _bench_dirs(tmp_path)
    seen: list[tuple[str, bool, bool]] = []

    def brik(song: Path, work: Path) -> tuple[Path, dict[str, Any]]:
        seen.append((work.name, settings.engineer_mix, settings.delivery_qc))
        work.mkdir(parents=True, exist_ok=True)
        return _fake_brik(song, work)

    stems = private / "work" / "bench-one" / "stems"
    stems.mkdir(parents=True)
    (stems / "vocals.wav").write_bytes(b"cached")

    bench.render(bench.list_songs(source)[:1], out, private, moi_roots=[], brik=brik,
                 separate=None, rng=random.Random(1),
                 variants={"brik_q6": ("engineer_mix", "delivery_qc")})

    assert seen == [("work", False, False), ("brik_q6", True, True)]
    assert settings.engineer_mix is False and settings.delivery_qc is False
    key = json.loads((private / "key.json").read_text(encoding="utf-8"))
    assert sorted(key["01"]["sides"].values()) == ["brik", "brik_q6", "original"]
    # The variant reuses the separated stems instead of running Demucs again.
    assert (private / "work" / "brik_q6" / "bench-one" / "stems" / "vocals.wav").exists()
    metrics = json.loads((private / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["one.wav"]["variants"]["brik_q6"]["flags"] == ["engineer_mix", "delivery_qc"]
    assert "| one.wav | brik_q6 |" in (private / "report.md").read_text(encoding="utf-8")


def test_the_cli_refuses_an_unknown_variant_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        bench.main(["render", "--source", str(tmp_path), "--private", str(tmp_path / "p"),
                    "--out", str(tmp_path / "o"), "--variant", "brik_q6=no_such_flag"])
    assert "unknown flag: no_such_flag" in capsys.readouterr().err


def test_a_variant_side_can_turn_a_flag_off_and_restores_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """master-quality-pass S3: ``-flag`` renders today's Brik with a flag off."""
    from audiomind.config import settings

    monkeypatch.setattr(settings, "master_stereo_guard", True)
    source, out, private = _bench_dirs(tmp_path)
    seen: list[tuple[str, bool]] = []

    def brik(song: Path, work: Path) -> tuple[Path, dict[str, Any]]:
        seen.append((work.name, settings.master_stereo_guard))
        work.mkdir(parents=True, exist_ok=True)
        return _fake_brik(song, work)

    bench.render(bench.list_songs(source)[:1], out, private, moi_roots=[], brik=brik,
                 separate=None, rng=random.Random(1),
                 variants={"brik_before": ("-master_stereo_guard",)})

    assert seen == [("work", True), ("brik_before", False)]
    assert settings.master_stereo_guard is True
