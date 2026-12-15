"""Bloque 6 Q4 (S15): the master is checked before it is delivered.

"Revisión automática del resultado: clipping, true peak, cambio de balance
espectral excesivo, pérdida de dinámica extrema, artefactos audibles estimados.
Si algo falla, Brik lo corrige o lo dice antes de entregar."

Behind ``settings.delivery_qc`` (off by default). Clipped samples and a true
peak over the ceiling are corrected (the true-peak limiter runs again at the
ceiling); everything else leaves the sound alone and is said, in Spanish.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from scipy.signal import butter, sosfilt

from audiomind.api.mastering import _mastering_report_from_engine
from audiomind.config import settings
from audiomind.models.audio import MasteringParameters
from audiomind.processing import delivery_qc as qc
from audiomind.processing import engine
from audiomind.processing.engine import process_audio
from audiomind.processing.loudness import true_peak_db

SR = 44100
CHECK_NAMES = {
    "clipping",
    "true_peak",
    "spectral_balance",
    "dynamics",
    "limiter_pinned",
    "hf_hash",
}


def _noise(seconds: float = 6.0, level: float = 0.1, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.standard_normal((2, int(SR * seconds))) * level


def _music_like(seconds: float = 6.0, seed: int = 5) -> np.ndarray:
    """Quiet noise bed plus short loud bursts every half second (~20 dB crest)."""
    rng = np.random.default_rng(seed)
    n = int(SR * seconds)
    program = rng.standard_normal(n) * 0.04
    burst = int(0.02 * SR)
    for start in range(0, n, SR // 2):
        program[start : start + burst] += rng.standard_normal(burst) * 0.25
    program = np.clip(program, -0.8, 0.8)
    return np.stack([program, program])


def _filtered(audio: np.ndarray, kind: str, freq: float | list[float]) -> np.ndarray:
    sos = butter(8, freq, btype=kind, fs=SR, output="sos")
    return sosfilt(sos, audio, axis=-1)


def _by_name(report: dict) -> dict[str, dict]:
    return {c["name"]: c for c in report["checks"]}


# ── clipping ────────────────────────────────────────────────────────────


def test_clipping_counts_full_scale_samples_and_their_longest_run() -> None:
    master = _noise(level=0.05)
    master[0, 1000:1005] = 1.0
    master[1, 3000] = -1.0

    check, warning = qc.check_clipping(master)

    assert check == {
        "name": "clipping",
        "passed": False,
        "value": 6,
        "limit": 0,
        "corrected": False,
    }
    assert warning is not None and "6 muestras saturadas" in warning
    assert "5 seguidas" in warning


def test_a_clean_master_has_no_clipping() -> None:
    check, warning = qc.check_clipping(_noise(level=0.05))

    assert check["passed"] is True and check["value"] == 0
    assert warning is None


# ── true peak ───────────────────────────────────────────────────────────


def test_a_true_peak_over_the_ceiling_fails() -> None:
    master = _noise(level=0.3)  # peaks near 0 dBFS

    check, warning = qc.check_true_peak(master, SR, ceiling_db=-1.0)

    assert check["passed"] is False
    assert check["limit"] == -1.0
    assert check["value"] > -1.0
    assert warning is not None and "dBTP" in warning and "techo" in warning


def test_a_true_peak_under_the_ceiling_passes() -> None:
    check, warning = qc.check_true_peak(_noise(level=0.02), SR, ceiling_db=-1.0)

    assert check["passed"] is True
    assert warning is None


# ── spectral balance ────────────────────────────────────────────────────


def test_a_band_boosted_far_past_the_threshold_fails_and_names_the_band() -> None:
    reference = _noise(level=0.1)
    master = reference + 2.16 * _filtered(reference, "bandpass", [700, 1400])  # ~+10 dB

    check, warning = qc.check_spectral_balance(reference, master, SR)

    assert check["passed"] is False
    assert check["limit"] == qc.SPECTRAL_MAX_DELTA_DB
    assert check["value"] > qc.SPECTRAL_MAX_DELTA_DB
    assert warning is not None and "1 kHz" in warning and "balance tonal" in warning


def test_a_plain_gain_change_is_not_a_spectral_change() -> None:
    reference = _noise(level=0.1)

    check, warning = qc.check_spectral_balance(reference, reference * 2.0, SR)

    assert check["passed"] is True
    assert check["value"] == pytest.approx(0.0, abs=0.05)
    assert warning is None


# ── dynamics ────────────────────────────────────────────────────────────


def test_a_crushed_master_fails_the_dynamics_check() -> None:
    reference = _music_like()
    master = np.tanh(reference * 40.0) * 0.5

    check, warning = qc.check_dynamics(reference, master)

    assert check["passed"] is False
    assert check["value"] < check["limit"]
    assert warning is not None and "dinámica" in warning and "factor de cresta" in warning


def test_a_master_that_keeps_its_dynamics_passes() -> None:
    reference = _music_like()

    check, warning = qc.check_dynamics(reference, reference * 0.5)

    assert check["passed"] is True
    assert warning is None


def test_an_already_squashed_input_left_alone_is_not_blamed_on_the_master() -> None:
    squashed = np.tanh(_music_like() * 40.0) * 0.5

    check, warning = qc.check_dynamics(squashed, squashed.copy())

    assert check["passed"] is True
    assert warning is None


# ── estimated artifacts ─────────────────────────────────────────────────


def test_a_limiter_pinned_through_most_of_the_song_fails() -> None:
    master = np.tanh(_noise(level=0.2) * 40.0) * 0.5  # every frame at -6 dBFS

    check, warning = qc.check_limiter_pinned(master, SR, ceiling_db=-6.0)

    assert check["passed"] is False
    assert check["value"] > qc.LIMITER_PINNED_MAX_FRACTION
    assert warning is not None and "limitador" in warning


def test_a_limiter_that_only_catches_the_hits_passes() -> None:
    check, warning = qc.check_limiter_pinned(_music_like(), SR, ceiling_db=-1.0)

    assert check["passed"] is True
    assert warning is None


def test_new_high_frequency_hash_fails() -> None:
    reference = _filtered(_noise(level=0.1), "lowpass", 8000)
    hash_ = _filtered(_noise(level=0.03, seed=9), "highpass", 17000)

    check, warning = qc.check_hf_hash(reference, reference + hash_, SR)

    assert check["passed"] is False
    assert check["value"] > qc.HF_HASH_MAX_RISE_DB
    assert warning is not None and "16 kHz" in warning


def test_the_same_high_frequencies_pass_the_hash_check() -> None:
    reference = _filtered(_noise(level=0.1), "lowpass", 8000)

    check, warning = qc.check_hf_hash(reference, reference * 1.5, SR)

    assert check["passed"] is True
    assert warning is None


# ── run_delivery_qc: correct or say ─────────────────────────────────────


def test_a_clipped_master_over_the_ceiling_is_corrected_and_rechecked() -> None:
    reference = _noise(level=0.1)
    master = np.clip(_noise(level=0.5), -1.0, 1.0)

    out, report, warnings = qc.run_delivery_qc(reference, master, SR, ceiling_db=-1.0)

    checks = _by_name(report)
    assert set(checks) == CHECK_NAMES
    for name in ("clipping", "true_peak"):
        assert checks[name]["corrected"] is True
        assert checks[name]["passed"] is True
    assert checks["clipping"]["value"] == 0
    assert true_peak_db(out, SR) <= -1.0 + 1e-6
    assert not any("saturadas" in w or "techo" in w for w in warnings)


def test_a_limiter_overshoot_left_after_the_second_pass_is_trimmed() -> None:
    """Heavy limiting: the true-peak limiter alone lands ~0.15 dB over its
    ceiling on this material; the residual is removed with a gain trim."""
    hot = _music_like() * 8.0

    out = qc.correct_peaks(hot, SR, ceiling_db=-1.0)

    assert true_peak_db(out, SR) <= -1.0 + 1e-6


def test_a_spectral_failure_is_said_and_the_audio_is_left_alone() -> None:
    reference = _noise(level=0.1)
    master = reference + 2.16 * _filtered(reference, "bandpass", [700, 1400])
    master = master * (0.3 / np.max(np.abs(master)))  # well under the ceiling

    out, report, warnings = qc.run_delivery_qc(reference, master, SR, ceiling_db=-1.0)

    assert np.array_equal(out, master)
    assert report["passed"] is False
    assert _by_name(report)["spectral_balance"]["passed"] is False
    assert all(not c["corrected"] for c in report["checks"])
    assert any("balance tonal" in w for w in warnings)


def test_a_passthrough_without_a_ceiling_is_never_corrected_only_said() -> None:
    master = np.clip(_noise(level=0.5), -1.0, 1.0)

    out, report, warnings = qc.run_delivery_qc(master, master, SR, ceiling_db=None)

    assert out is master
    checks = _by_name(report)
    assert checks["clipping"]["passed"] is False
    assert checks["clipping"]["corrected"] is False
    assert checks["true_peak"]["limit"] == 0.0
    assert any("saturadas" in w for w in warnings)


# ── the engine, behind the flag ─────────────────────────────────────────


def _write(path: Path, audio: np.ndarray) -> Path:
    sf.write(path, audio.T, SR, subtype="FLOAT")
    return path


@pytest.fixture
def qc_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "delivery_qc", True)


def test_the_flag_is_on_by_default() -> None:
    assert type(settings).model_fields["delivery_qc"].default is True


def test_with_the_flag_off_the_result_has_no_qc_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "delivery_qc", False)
    def _never(*_a: object, **_k: object) -> None:
        raise AssertionError("delivery QC ran with the flag off")

    monkeypatch.setattr(engine, "run_delivery_qc", _never)
    src = _write(tmp_path / "mix.wav", _music_like())
    params = MasteringParameters(target_lufs_db=-14.0)

    result = process_audio(src, tmp_path / "out.wav", params)
    transparent = process_audio(
        src,
        tmp_path / "t.wav",
        MasteringParameters(processing_mode="transparent", target_lufs_db=-14.0),
    )

    assert "delivery_qc" not in result
    assert "delivery_qc" not in transparent
    assert _mastering_report_from_engine(result).delivery_qc is None


def test_a_clean_master_with_the_flag_on_is_bit_identical_and_reports_the_qc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = _write(tmp_path / "mix.wav", _music_like())
    params = MasteringParameters(target_lufs_db=-20.0)  # peaks stay under the ceiling
    off = process_audio(src, tmp_path / "off.wav", params)

    monkeypatch.setattr(settings, "delivery_qc", True)
    on = process_audio(src, tmp_path / "on.wav", params)

    assert (tmp_path / "off.wav").read_bytes() == (tmp_path / "on.wav").read_bytes()
    qc_result = on["delivery_qc"]
    assert {c["name"] for c in qc_result["checks"]} == CHECK_NAMES
    assert qc_result["passed"] is True
    assert not any(c["corrected"] for c in qc_result["checks"])
    assert on["warnings"] == off["warnings"]
    report = _mastering_report_from_engine(on)
    assert report.delivery_qc is not None
    assert report.delivery_qc.passed == qc_result["passed"]
    assert [c.name for c in report.delivery_qc.checks] == [
        c["name"] for c in qc_result["checks"]
    ]


def test_the_transparent_path_is_checked_too(tmp_path: Path, qc_on: None) -> None:
    src = _write(tmp_path / "mix.wav", _music_like())
    params = MasteringParameters(processing_mode="transparent", target_lufs_db=-14.0)

    result = process_audio(src, tmp_path / "out.wav", params)

    assert {c["name"] for c in result["delivery_qc"]["checks"]} == CHECK_NAMES
    assert _mastering_report_from_engine(result).delivery_qc is not None


def test_a_master_over_its_ceiling_is_limited_again_before_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qc_on: None
) -> None:
    """The chain's own limiter misbehaves (stubbed out); QC catches it."""

    def _no_limit(audio: np.ndarray, *_a: object, **_k: object) -> np.ndarray:
        return audio

    monkeypatch.setattr(engine, "final_limit", _no_limit)
    monkeypatch.setattr(engine, "soft_clip", _no_limit)
    src = _write(tmp_path / "mix.wav", _noise(level=0.1))

    result = process_audio(src, tmp_path / "out.wav", MasteringParameters(target_lufs_db=-8.0))

    tp = _by_name(result["delivery_qc"])["true_peak"]
    assert tp["corrected"] is True
    assert tp["passed"] is True
    delivered, _ = sf.read(tmp_path / "out.wav", always_2d=True)
    assert true_peak_db(delivered.T, SR) <= tp["limit"] + 0.01  # 24-bit PCM rounding


def test_a_crushed_master_is_said_and_its_audio_is_not_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A limiter that crushes the program (stubbed): the warning, same file."""

    def _crush(audio: np.ndarray, *_a: object, **_k: object) -> np.ndarray:
        return np.tanh(audio * 30.0) * 0.3

    monkeypatch.setattr(engine, "final_limit", _crush)
    src = _write(tmp_path / "mix.wav", _music_like())
    params = MasteringParameters(target_lufs_db=-14.0)
    process_audio(src, tmp_path / "off.wav", params)

    monkeypatch.setattr(settings, "delivery_qc", True)
    on = process_audio(src, tmp_path / "on.wav", params)

    assert (tmp_path / "off.wav").read_bytes() == (tmp_path / "on.wav").read_bytes()
    assert _by_name(on["delivery_qc"])["dynamics"]["passed"] is False
    assert on["delivery_qc"]["passed"] is False
    report = _mastering_report_from_engine(on)
    assert any("factor de cresta" in w for w in report.warnings)
