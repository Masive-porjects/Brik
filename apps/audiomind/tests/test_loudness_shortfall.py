"""Bloque 5B IA5: a master that cannot reach its loudness target says why.

The loudness stage caps its gain at +6 dB after the input was normalised to
-6 dBFS peaks (more gain would only feed the limiter and flatten the
dynamics). A mix whose peaks sit far above its average lands under the
target; the report must say it was a deliberate cap, not hide it.
"""

from __future__ import annotations

import numpy as np
import soundfile as sf

from audiomind.api.mastering import _mastering_report_from_engine
from audiomind.models.audio import MasteringParameters
from audiomind.processing.engine import process_audio, target_lufs


def _peaky_mix(path, sr=44100, seconds=8):
    """Quiet program plus sharp full-scale hits: ~25 dB of crest."""
    rng = np.random.default_rng(7)
    program = rng.standard_normal(sr * seconds) * 0.01
    for start in range(0, sr * seconds, sr // 2):
        program[start : start + 64] = 0.95
    sf.write(path, np.stack([program, program], axis=1), sr)


def test_target_lufs_reports_the_capped_gain():
    sr = 44100
    quiet = np.random.default_rng(1).standard_normal((2, sr * 2)) * 0.001
    info: dict[str, float] = {}

    target_lufs(quiet, sr, -14.0, report=info)

    assert info["gain_applied_db"] == 6.0
    assert info["gain_needed_db"] > 6.0


def test_a_capped_master_reports_the_shortfall(tmp_path):
    src = tmp_path / "mix.wav"
    _peaky_mix(src)
    params = MasteringParameters(target_lufs_db=-14.0)

    result = process_audio(src, tmp_path / "out.wav", params)

    shortfall = result["loudness_shortfall"]
    assert shortfall["reason"] == "gain_capped"
    assert shortfall["target_lufs"] == -14.0
    assert shortfall["reached_lufs"] < -15.0
    assert shortfall["gain_needed_db"] > shortfall["gain_applied_db"]
    report = _mastering_report_from_engine(result)
    assert report.loudness_shortfall is not None
    assert report.loudness_shortfall.reason == "gain_capped"
    assert any("dinámica" in w for w in report.warnings)


def test_a_master_on_target_reports_no_shortfall(tmp_path):
    src = tmp_path / "dense.wav"
    sr = 44100
    dense = np.random.default_rng(3).standard_normal((sr * 6, 2)) * 0.2
    sf.write(src, dense, sr)

    result = process_audio(src, tmp_path / "out.wav", MasteringParameters(target_lufs_db=-14.0))

    assert result.get("loudness_shortfall") is None


def test_the_reported_target_includes_the_texture_adjustment():
    """Bloque 5C A4: the engine aims at target + loudness_delta_lu; the note
    must show that effective target, not the preset's."""
    from audiomind.processing.engine import loudness_shortfall

    shortfall = loudness_shortfall(
        -14.0, -17.0, {"gain_needed_db": 4.0, "gain_applied_db": 4.0}, loudness_delta_lu=-1.0
    )

    assert shortfall is not None
    assert shortfall["target_lufs"] == -15.0


def test_the_warning_names_the_real_reason():
    from audiomind.processing.engine import shortfall_warning

    capped = shortfall_warning({"target_lufs": -14.0, "reached_lufs": -16.6, "reason": "gain_capped"})
    limiter = shortfall_warning({"target_lufs": -14.0, "reached_lufs": -16.6, "reason": "limiter"})

    assert "dinámica" in capped
    assert "limitador" in limiter
    assert "aplastar" not in limiter
