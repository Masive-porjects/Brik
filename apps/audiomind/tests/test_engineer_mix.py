"""Bloque 6 Q2 (S13) + S12: the engineer mix behind ``settings.engineer_mix``.

Each rule is tested on synthetic stems through the module's public functions
(measure -> decide -> apply) and, end to end, through ``build_mix``. Every
decision the engine takes carries a short Spanish reason for the user (the
C3 change list); nothing is recorded when nothing was done.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from scipy.signal import butter, sosfilt

import audiomind.processing.mix_engine as mix_engine
from audiomind.config import settings
from audiomind.processing import engineer_mix as em
from audiomind.processing.dynamics import BUS_COMPRESSOR_PROFILE
from audiomind.processing.loudness import measure_lufs, true_peak_db

SR = 44100


# ── synthetic material ──────────────────────────────────────────────────────


def _pink(seconds: float, seed: int, gain: float = 0.1) -> np.ndarray:
    """Pink noise (-3 dB per octave), mono, RMS ~= ``gain``."""
    n = int(seconds * SR)
    rng = np.random.default_rng(seed)
    spectrum = np.fft.rfft(rng.standard_normal(n))
    freqs = np.fft.rfftfreq(n, 1.0 / SR)
    spectrum[1:] /= np.sqrt(freqs[1:])
    spectrum[0] = 0.0
    x = np.fft.irfft(spectrum, n)
    return gain * x / np.sqrt(np.mean(x**2))


def _sine(hz: float, seconds: float, gain: float) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return gain * np.sin(2 * np.pi * hz * t)


def _band(x: np.ndarray, low: float, high: float) -> np.ndarray:
    sos = butter(4, [low, high], btype="bandpass", fs=SR, output="sos")
    return np.asarray(sosfilt(sos, x))


def _hole(x: np.ndarray, low: float, high: float, gain_db: float) -> np.ndarray:
    """``x`` with the ``low``-``high`` band scaled by ``gain_db`` (zero phase)."""
    spectrum = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(x.size, 1.0 / SR)
    spectrum[(freqs >= low) & (freqs < high)] *= 10 ** (gain_db / 20)
    return np.fft.irfft(spectrum, x.size)


def _stereo(x: np.ndarray) -> np.ndarray:
    """Channels-first stereo float32 (the engine's stem layout)."""
    return np.stack([x, x]).astype(np.float32)


def _energy_db(x: np.ndarray, low: float, high: float) -> float:
    mono = x.mean(axis=0) if x.ndim == 2 else x
    band = _band(mono, low, high)
    return float(10 * np.log10(np.mean(band**2) + 1e-20))


def _assert_record(decision: dict[str, Any], stem: str, action: str) -> None:
    assert decision["stem"] == stem
    assert decision["action"] == action
    assert "amount_db" in decision or "value" in decision
    reason = decision["reason"]
    assert isinstance(reason, str) and len(reason) > 10
    json.dumps(decision)  # it travels in the mix payload


# ── (3) subtractive EQ first, then a moderate additive move ─────────────────


def test_mud_excess_gets_a_capped_cut_at_the_measured_resonance() -> None:
    muddy = _stereo(_pink(3.0, 1) + _sine(310.0, 3.0, 0.2))

    bands, decisions = em.plan_eq("other", muddy, SR, residue=False)

    cuts = [b for b in bands if b["gain_db"] < 0]
    assert len(cuts) == 1
    assert 200.0 <= cuts[0]["freq_hz"] <= 400.0
    assert abs(cuts[0]["freq_hz"] - 310.0) < 25.0  # the measured resonance
    assert -em.MAX_CUT_DB <= cuts[0]["gain_db"] < 0.0
    _assert_record(decisions[0], "other", "eq_cut")
    assert decisions[0]["amount_db"] == cuts[0]["gain_db"]
    assert "barro" in decisions[0]["reason"]

    shaped = em.apply_eq(muddy, SR, bands)
    assert _energy_db(shaped, 290, 330) < _energy_db(muddy, 290, 330) - 1.0


def test_harshness_excess_gets_a_cut_between_2_and_5_khz() -> None:
    harsh = _stereo(_pink(3.0, 2) + _sine(3500.0, 3.0, 0.1))

    bands, decisions = em.plan_eq("vocals", harsh, SR, residue=False)

    cut = next(b for b in bands if b["gain_db"] < 0)
    assert 2000.0 <= cut["freq_hz"] <= 5000.0
    assert cut["gain_db"] >= -em.MAX_CUT_DB
    _assert_record(decisions[0], "vocals", "eq_cut")
    assert "dureza" in decisions[0]["reason"]


def test_a_stem_with_a_typical_shape_is_left_alone() -> None:
    clean = _stereo(_pink(3.0, 3))

    bands, decisions = em.plan_eq("other", clean, SR, residue=False)

    assert bands == []
    assert decisions == []
    assert em.apply_eq(clean, SR, bands) is clean


def test_a_band_that_holds_almost_nothing_of_the_stem_is_not_cut() -> None:
    # A bass: its 200-400 Hz and 2-5 kHz bands are a noise floor, whatever
    # their shape against typical music.
    rng = np.random.default_rng(9)
    floor = 1e-4 * rng.standard_normal(3 * SR) + _sine(300.0, 3.0, 1e-3) + _sine(3000.0, 3.0, 1e-3)
    bass = _stereo(_sine(55.0, 3.0, 0.3) + floor)

    bands, decisions = em.plan_eq("bass", bass, SR, residue=False)

    assert bands == [] and decisions == []


def test_a_dull_voice_gets_a_moderate_presence_boost_after_the_cuts() -> None:
    pink = _pink(3.0, 4)
    dull = _hole(pink, 2000.0, 5000.0, -12.0) + _sine(310.0, 3.0, 0.2)

    bands, decisions = em.plan_eq("vocals", _stereo(dull), SR, residue=False)

    gains = [b["gain_db"] for b in bands]
    assert gains[0] < 0 < gains[-1]  # cuts first, boosts after
    boost = bands[-1]
    assert 0.0 < boost["gain_db"] <= em.MAX_BOOST_DB
    assert 2000.0 <= boost["freq_hz"] <= 5000.0
    _assert_record(decisions[-1], "vocals", "eq_boost")
    assert "presencia" in decisions[-1]["reason"]


def test_a_residue_stem_is_never_boosted() -> None:
    pink = _pink(3.0, 4)
    dull = _hole(pink, 2000.0, 5000.0, -12.0)

    bands, decisions = em.plan_eq("vocals", _stereo(dull), SR, residue=True)

    assert all(b["gain_db"] <= 0 for b in bands)
    assert all(d["action"] != "eq_boost" for d in decisions)


# ── (4) de-esser on the voice from its measured sibilance ───────────────────


def _sibilant_voice() -> np.ndarray:
    voice = _sine(220.0, 3.0, 0.2)
    rng = np.random.default_rng(5)
    hiss = _band(rng.standard_normal(voice.size), 5000.0, 9000.0)
    gate = np.zeros(voice.size)
    for start in np.arange(0.3, 3.0, 0.5):
        a = int(start * SR)
        gate[a : a + int(0.08 * SR)] = 1.0
    return _stereo(voice + 0.6 * hiss * gate)


def test_a_sibilant_voice_is_de_essed_and_the_esses_drop() -> None:
    voice = _sibilant_voice()

    assert em.measure_sibilance_db(voice, SR) > em.SIBILANCE_THRESHOLD_DB
    out, decision = em.deess_vocals(voice, SR)

    assert decision is not None
    _assert_record(decision, "vocals", "deesser")
    assert decision["amount_db"] < 0
    assert "sibil" in decision["reason"]
    assert _energy_db(out, 5000, 9000) < _energy_db(voice, 5000, 9000) - 1.0


def test_a_voice_without_esses_is_not_de_essed() -> None:
    voice = _stereo(_sine(220.0, 3.0, 0.2))

    out, decision = em.deess_vocals(voice, SR)

    assert decision is None
    assert out is voice


# ── (5) sidechain kick -> bass when the genre asks for it ───────────────────


def _kick_and_bass() -> tuple[np.ndarray, np.ndarray]:
    seconds = 4.0
    bass = _sine(55.0, seconds, 0.3)
    kick = np.zeros(bass.size)
    hit = _sine(60.0, 0.15, 0.8) * np.exp(-np.arange(int(0.15 * SR)) / (0.04 * SR))
    for start in np.arange(0.0, seconds - 0.2, 0.5):  # 120 BPM
        a = int(start * SR)
        kick[a : a + hit.size] += hit
    return _stereo(bass), _stereo(kick)


def _level_on_and_off_the_kicks(bass: np.ndarray) -> tuple[float, float]:
    mono = bass.mean(axis=0)
    on, off = [], []
    for start in np.arange(0.5, 3.5, 0.5):
        a = int(start * SR)
        on.append(np.sqrt(np.mean(mono[a + 220 : a + 2205] ** 2)))
        off.append(np.sqrt(np.mean(mono[a + 13230 : a + 19845] ** 2)))
    return float(20 * np.log10(np.mean(on))), float(20 * np.log10(np.mean(off)))


@pytest.mark.parametrize("genre", ["hip_hop", "reggaeton", "electronic", "trap"])
def test_the_bass_ducks_under_the_kick_in_genres_that_ask_for_it(genre: str) -> None:
    bass, drums = _kick_and_bass()

    out, decision = em.sidechain_bass(bass, drums, SR, genre=genre, bpm=120.0)

    assert decision is not None
    _assert_record(decision, "bass", "sidechain")
    assert decision["amount_db"] < 0
    on, off = _level_on_and_off_the_kicks(out)
    assert on < off - 1.0  # ducked while the kick hits


def test_no_sidechain_for_genres_that_do_not_ask_for_it() -> None:
    bass, drums = _kick_and_bass()

    out, decision = em.sidechain_bass(bass, drums, SR, genre="rock", bpm=120.0)

    assert decision is None
    assert out is bass


# ── (6) masking: open the voice's presence band in "other" ──────────────────


def test_other_gets_a_presence_cut_proportional_to_its_overlap_with_the_voice() -> None:
    rng = np.random.default_rng(7)
    voice = _stereo(_band(rng.standard_normal(3 * SR), 2000.0, 5000.0) * 0.2)
    full = _stereo(_band(rng.standard_normal(3 * SR), 2000.0, 5000.0) * 0.2)
    half = full.copy()
    half[:, : half.shape[1] // 2] *= 0.001  # competes only half the time

    full_overlap = em.masking_overlap(voice, full, SR)
    half_overlap = em.masking_overlap(voice, half, SR)
    band_full, decision_full = em.masking_cut(full_overlap)
    band_half, _ = em.masking_cut(half_overlap)

    assert full_overlap > 0.9
    assert 0.3 < half_overlap < 0.7
    assert band_full is not None and band_half is not None
    assert -em.MAX_MASK_CUT_DB <= band_full["gain_db"] < band_half["gain_db"] < 0
    assert 2000.0 <= band_full["freq_hz"] <= 5000.0
    assert decision_full is not None
    _assert_record(decision_full, "other", "masking_cut")
    assert "voz" in decision_full["reason"]


def test_no_masking_cut_when_other_does_not_compete() -> None:
    voice = _stereo(_band(np.random.default_rng(8).standard_normal(3 * SR), 2000.0, 5000.0) * 0.2)
    low = _stereo(_sine(200.0, 3.0, 0.2))

    band, decision = em.masking_cut(em.masking_overlap(voice, low, SR))

    assert band is None and decision is None


def test_no_masking_measured_where_neither_stem_has_presence_energy() -> None:
    # Two low tones: their 2-5 kHz bands are window leakage, not competition.
    voice = _stereo(_sine(440.0, 3.0, 0.25))
    other = _stereo(_sine(330.0, 3.0, 0.25))

    assert em.masking_overlap(voice, other, SR) == 0.0


# ── (7) bass and kick centred ───────────────────────────────────────────────


def _side_low_db(x: np.ndarray) -> float:
    side = 0.5 * (x[0] - x[1])
    return _energy_db(side, 30, 110)


@pytest.mark.parametrize("stem", ["bass", "drums"])
def test_wide_lows_on_bass_and_drums_are_folded_to_the_centre(stem: str) -> None:
    left = _sine(60.0, 2.0, 0.3)
    right = _sine(60.0, 2.0, 0.3) * 0.2
    wide = np.stack([left, right]).astype(np.float32)

    out, decision = em.center_low_end(stem, wide, SR)

    assert decision is not None
    _assert_record(decision, stem, "mono_low_end")
    assert decision["value"] == em.MONO_BELOW_HZ
    assert _side_low_db(out) < _side_low_db(wide) - 20.0


def test_centred_lows_and_other_stems_are_left_alone() -> None:
    centred = _stereo(_sine(60.0, 2.0, 0.3))
    out, decision = em.center_low_end("bass", centred, SR)
    assert decision is None and out is centred

    wide = np.stack([_sine(60.0, 2.0, 0.3), np.zeros(2 * SR)]).astype(np.float32)
    out, decision = em.center_low_end("other", wide, SR)
    assert decision is None and out is wide


# ── (2) per-genre voice/instrumental and bass/drums targets ─────────────────


def _balance_stems(voice_gain: float, bass_gain: float) -> dict[str, np.ndarray]:
    return {
        "drums": _stereo(_pink(3.0, 11, 0.1)),
        "bass": _stereo(_pink(3.0, 12, 0.1 * bass_gain)),
        "other": _stereo(_pink(3.0, 13, 0.1)),
        "vocals": _stereo(_pink(3.0, 14, 0.1 * voice_gain)),
    }


def _voice_minus_instrumental(stems: dict[str, np.ndarray]) -> float:
    inst = stems["drums"] + stems["bass"] + stems["other"]
    return measure_lufs(stems["vocals"], SR) - measure_lufs(inst, SR)


def test_the_voice_and_the_bass_move_toward_the_genre_targets() -> None:
    stems = _balance_stems(voice_gain=1.0, bass_gain=10 ** (-6 / 20))
    target = em.GENRE_BALANCE_TARGETS["pop"]

    gains, decisions = em.balance_gains(stems, SR, "pop", residue=set())

    assert 0.0 < gains["vocals"] <= em.MAX_BALANCE_DB
    assert gains["bass"] > 0.0
    balanced = em.apply_gains(stems, gains)
    before = abs(_voice_minus_instrumental(stems) - target["vocal_lu"])
    after = abs(_voice_minus_instrumental(balanced) - target["vocal_lu"])
    assert after < before - 2.0
    by_stem = {d["stem"]: d for d in decisions}
    _assert_record(by_stem["vocals"], "vocals", "gain")
    _assert_record(by_stem["bass"], "bass", "gain")
    assert by_stem["vocals"]["amount_db"] == gains["vocals"]


def test_targets_differ_by_genre_and_unknown_genres_fall_back() -> None:
    assert em.GENRE_BALANCE_TARGETS["hip_hop"] != em.GENRE_BALANCE_TARGETS["acoustic"]
    assert em.resolve_genre("reggaeton", 0.8) == "reggaeton"
    assert em.resolve_genre("reggaeton", 0.3) == "other"  # low confidence
    assert em.resolve_genre("polka", 0.9) == "other"
    assert em.resolve_genre(None, None) == "other"


def test_a_balanced_mix_gets_no_balance_decision() -> None:
    stems = _balance_stems(voice_gain=1.0, bass_gain=1.0)
    target = em.GENRE_BALANCE_TARGETS["other"]
    # Put both ratios on target (bass/drums first: the bass is in the instrumental).
    bass_fix = target["bass_lu"] - (measure_lufs(stems["bass"], SR) - measure_lufs(stems["drums"], SR))
    stems["bass"] = stems["bass"] * np.float32(10 ** (bass_fix / 20))
    voice_fix = target["vocal_lu"] - _voice_minus_instrumental(stems)
    stems["vocals"] = stems["vocals"] * np.float32(10 ** (voice_fix / 20))

    gains, decisions = em.balance_gains(stems, SR, "other", residue=set())

    assert gains == {}
    assert decisions == []


def test_a_residue_stem_is_never_raised_by_the_balance() -> None:
    stems = _balance_stems(voice_gain=10 ** (-1 / 20), bass_gain=10 ** (-8 / 20))

    gains, _ = em.balance_gains(stems, SR, "pop", residue={"vocals", "bass"})

    assert gains.get("vocals", 0.0) <= 0.0
    assert gains.get("bass", 0.0) <= 0.0


def test_no_bass_drums_balance_against_a_residue_stem() -> None:
    stems = _balance_stems(voice_gain=1.0, bass_gain=10 ** (-8 / 20))
    stems["drums"] = stems["drums"] * np.float32(0.05)  # audible, but residue

    gains, decisions = em.balance_gains(stems, SR, "pop", residue={"drums"})

    assert "bass" not in gains
    assert all(d["stem"] != "bass" for d in decisions)


# ── (8) soft bus glue ───────────────────────────────────────────────────────


def test_the_glue_is_the_bus_profile_made_softer() -> None:
    glue = em.soft_glue_profile(BUS_COMPRESSOR_PROFILE)

    assert 1.0 < glue["ratio"] < BUS_COMPRESSOR_PROFILE["ratio"]
    assert glue["makeup_db"] == 0.0
    assert glue["attack_ms"] == BUS_COMPRESSOR_PROFILE["attack_ms"]
    assert BUS_COMPRESSOR_PROFILE["ratio"] == 2.0  # the shared constant is untouched
    decision = em.glue_decision(1.2)
    assert decision is not None
    _assert_record(decision, "mix", "bus_glue")
    assert em.glue_decision(0.0) is None


# ── (1) gain staging to the source's loudness, true peak <= -1 dBTP ─────────


def test_the_bus_lands_at_the_source_loudness_under_the_peak_ceiling() -> None:
    bus = _stereo(_pink(4.0, 21, 0.02))
    bus[:, SR] = 0.999  # one transient at full scale (finding F3)
    source = _stereo(_pink(4.0, 22, 0.12))
    source_lufs = measure_lufs(source, SR)

    staged, gain_db, decision = em.stage_gain(bus, SR, source_lufs)

    assert gain_db > 6.0
    assert abs(measure_lufs(staged, SR) - source_lufs) <= 0.5
    assert true_peak_db(staged, SR) <= em.TRUE_PEAK_CEILING_DB + 0.05
    assert decision is not None
    _assert_record(decision, "mix", "gain_staging")


# ── (9) S12: conservative parallel mix when the separation bleeds ───────────


def test_a_bleeding_separation_blends_the_level_matched_original() -> None:
    processed = _stereo(_pink(3.0, 31, 0.05))
    original = _stereo(_pink(3.0, 32, 0.2))
    presence = dict.fromkeys(("drums", "bass", "other", "vocals"), True)

    mild, mild_decision = em.parallel_blend(processed, original, SR, {"other": 8.75, "vocals": 1.0}, presence)
    heavy, heavy_decision = em.parallel_blend(processed, original, SR, {"other": 82.7, "drums": 57.7}, presence)

    assert mild_decision is not None and heavy_decision is not None
    _assert_record(heavy_decision, "mix", "parallel_blend")
    assert 0.0 < mild_decision["value"] < heavy_decision["value"] <= em.MAX_BLEND
    assert "sangrado" in heavy_decision["reason"]
    # Level-matched: the blend does not change the loudness much.
    assert abs(measure_lufs(heavy, SR) - measure_lufs(processed, SR)) < 1.5
    # The original is in there: the blend correlates with it.
    corr = np.corrcoef(heavy.mean(axis=0), original.mean(axis=0))[0, 1]
    assert corr > 0.3


def test_a_clean_separation_is_not_blended() -> None:
    processed = _stereo(_pink(3.0, 31, 0.05))
    original = _stereo(_pink(3.0, 32, 0.2))
    presence = dict.fromkeys(("drums", "bass", "other", "vocals"), True)

    out, decision = em.parallel_blend(processed, original, SR, {"other": 2.5, "drums": 0.02}, presence)

    assert decision is None
    assert out is processed


# ── build_mix: the flag, the payload and the end-to-end rules ───────────────


_CLEAN_SPECS = {"drums": 1500.0, "bass": 55.0, "other": 600.0, "vocals": 3000.0}


def _write(path: Path, x: np.ndarray) -> None:
    sf.write(str(path), np.asarray(x).T, SR)


def _make_split(residue_drums: bool) -> Any:
    def _split(input_path: str | Path, output_dir: str | Path | None = None,
               model: str = "htdemucs") -> dict[str, Any]:
        out = Path(str(output_dir))
        out.mkdir(parents=True, exist_ok=True)
        stems: dict[str, str] = {}
        rng = np.random.default_rng(41)
        for name, hz in _CLEAN_SPECS.items():
            x = _sine(hz, 2.0, 0.25) + 0.002 * rng.standard_normal(2 * SR)
            if name == "drums" and residue_drums:
                x = 0.02 * _sine(_CLEAN_SPECS["vocals"], 2.0, 0.25)
            path = out / f"{name}.wav"
            _write(path, np.stack([x, 0.95 * x]))
            stems[name] = str(path)
        return {"stems": stems, "sample_rate": SR, "duration_seconds": 2.0,
                "stem_audio_dir": str(out)}

    return _split


def _source(tmp_path: Path) -> Path:
    path = tmp_path / "input.wav"
    x = sum(_sine(hz, 2.0, 0.25) for hz in _CLEAN_SPECS.values())
    _write(path, np.stack([x, 0.95 * x]) * 0.5)
    return path


def _build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, residue_drums: bool = False,
           neutral: bool = True, name: str = "mix") -> dict[str, Any]:
    monkeypatch.setattr(settings, "output_dir", tmp_path)
    monkeypatch.setattr(mix_engine, "split_audio", _make_split(residue_drums))
    stages: dict[str, Any] = (
        {"profiles": {}, "pan_profiles": {}, "dimension_profiles": {},
         "compressor_profiles": {}, "emphasis_profiles": {}}
        if neutral else {}
    )
    return mix_engine.build_mix(
        f"q2-{name}", _source(tmp_path), genre="hip_hop", genre_confidence=0.9,
        with_versions=not neutral, output_path=tmp_path / f"{name}.wav", **stages,
    )


def _digest(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_flag_off_keeps_the_mix_bit_identical_and_adds_no_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "engineer_mix", False)
    before = _build(tmp_path, monkeypatch, neutral=False, name="a")

    def _forbidden(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the engineer chain ran with the flag off")

    for fn in ("engineer_stems", "finish_bus", "soft_glue_profile", "stage_version"):
        monkeypatch.setattr(em, fn, _forbidden)
    after = _build(tmp_path, monkeypatch, neutral=False, name="b")

    assert "engineer_decisions" not in before
    assert sorted(after) == sorted(before)
    assert _digest(after["mix_path"]) == _digest(before["mix_path"])
    for version in ("vocal_up", "vocal_down", "instrumental", "tv_mix"):
        assert _digest(after["versions"][version]["path"]) == _digest(before["versions"][version]["path"])


def test_flag_on_records_every_decision_and_lands_at_the_source_loudness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "engineer_mix", True)

    result = _build(tmp_path, monkeypatch, neutral=False)

    decisions = result["engineer_decisions"]
    assert isinstance(decisions, list) and decisions
    for decision in decisions:
        assert set(decision) <= {"stem", "action", "amount_db", "value", "freq_hz", "reason"}
        assert decision["stem"] in {"drums", "bass", "other", "vocals", "mix"}
        assert isinstance(decision["reason"], str) and decision["reason"]
    actions = {d["action"] for d in decisions}
    assert {"gain_staging", "bus_glue"} <= actions
    json.dumps(decisions)

    mix, sr = sf.read(result["mix_path"], always_2d=True)
    source, _ = sf.read(str(tmp_path / "input.wav"), always_2d=True)
    assert abs(measure_lufs(mix.T, sr) - measure_lufs(source.T, sr)) <= 1.0
    assert true_peak_db(mix.T, sr) <= em.TRUE_PEAK_CEILING_DB + 0.1
    # The versions follow the same staging (no version louder than the ceiling).
    for version in ("vocal_up", "instrumental"):
        v, _ = sf.read(result["versions"][version]["path"], always_2d=True)
        assert true_peak_db(v.T, sr) <= em.TRUE_PEAK_CEILING_DB + 0.1


def test_flag_on_blends_the_original_when_a_stem_is_residue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "engineer_mix", True)

    residue = _build(tmp_path, monkeypatch, residue_drums=True, name="residue")
    clean = _build(tmp_path, monkeypatch, residue_drums=False, name="clean")

    blend = [d for d in residue["engineer_decisions"] if d["action"] == "parallel_blend"]
    assert len(blend) == 1
    assert "batería" in blend[0]["reason"]
    assert not any(
        d["stem"] == "drums" and d.get("amount_db", 0) > 0 for d in residue["engineer_decisions"]
    )
    assert all(d["action"] != "parallel_blend" for d in clean["engineer_decisions"])


def test_the_engineer_mix_is_on_by_default() -> None:
    """master-quality-pass S2: the bus gain staging (F3) ships on by default."""
    assert type(settings).model_fields["engineer_mix"].default is True
