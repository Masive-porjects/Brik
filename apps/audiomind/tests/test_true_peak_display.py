"""The peak a user reads is a real true peak (dBTP), the DSP inputs do not move.

``AnalysisResult.true_peak_db`` is the sample peak of the MONO sum: an
inter-sample peak, or a peak in one channel that the other cancels in the sum,
reads lower than it is. The DSP decisions (already-mastered detection, smart
gate, genre targets) keep reading it until the bench validates the change.
What the user reads -- the Brik IA warning and card, the change report -- uses
``true_peak_dbtp``: the oversampled peak over every channel.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf

from audiomind.analysis.analyzer import TARGET_BANDS_HZ, analyze_audio
from audiomind.analysis.change_report import build_change_report
from audiomind.analysis.recommendation import build_recommendation
from audiomind.analysis.verdict import build_verdict
from audiomind.models.audio import AnalysisResult

_SR = 44100


def _intersample_wav(path: Path, *, anti_phase: bool = False) -> Path:
    """A full-scale sine at fs/4 with a 45 degree phase: every sample sits at
    +/-0.707 (-3 dB) while the waveform between them reaches 1.0 (0 dBTP)."""
    n = np.arange(_SR * 2)
    left = np.sin(2 * np.pi * (_SR / 4) * n / _SR + np.pi / 4).astype(np.float32)
    right = -left if anti_phase else left
    sf.write(path, np.stack([left, right], axis=1), _SR, subtype="FLOAT")
    return path


def _analysis(**overrides: Any) -> AnalysisResult:
    values: dict[str, Any] = dict(
        integrated_lufs=-15.0,
        true_peak_db=-3.0,
        dynamic_range_db=6.0,
        spectral_centroid=2500.0,
        tempo_bpm=95.0,
        duration_seconds=180.0,
        sample_rate=_SR,
        channels=2,
        detected_genre="other",
        genre_confidence=0.3,
        crest_factor_db=14.0,
    )
    values.update(overrides)
    return AnalysisResult(**values)


def _recommend(analysis: AnalysisResult) -> Any:
    return build_recommendation(analysis, build_verdict(analysis, None))


# ── the analysis measures both, and keeps the DSP input as it was ───────────


def test_analysis_reports_the_inter_sample_peak_and_keeps_the_dsp_peak(tmp_path: Path) -> None:
    result = analyze_audio(_intersample_wav(tmp_path / "isp.wav"))

    assert result.true_peak_dbtp is not None
    assert result.true_peak_dbtp == pytest.approx(0.0, abs=0.3)
    # Unchanged DSP input: the sample peak of the mono sum.
    assert result.true_peak_db == pytest.approx(-3.0, abs=0.2)


def test_analysis_sees_a_peak_the_mono_sum_cancels(tmp_path: Path) -> None:
    result = analyze_audio(_intersample_wav(tmp_path / "anti.wav", anti_phase=True))

    assert result.true_peak_dbtp is not None
    assert result.true_peak_dbtp > -0.5
    assert result.true_peak_db < -60.0


def test_silence_has_no_true_peak(tmp_path: Path) -> None:
    path = tmp_path / "silence.wav"
    sf.write(path, np.zeros((_SR, 2), dtype=np.float32), _SR, subtype="FLOAT")

    assert analyze_audio(path).true_peak_dbtp is None


# ── Brik IA shows the real true peak ────────────────────────────────────────


def test_brik_ia_warns_on_the_true_peak_the_sample_peak_hides() -> None:
    rec = _recommend(_analysis(true_peak_db=-3.0, true_peak_dbtp=0.2))

    warning = next(w for w in rec.warnings if w.code == "peaks_over_zero")
    assert "0,2 dBTP" in warning.message
    assert rec.input.true_peak_db == pytest.approx(0.2)


def test_brik_ia_keeps_the_stored_peak_for_analyses_without_a_true_peak() -> None:
    rec = _recommend(_analysis(true_peak_db=-3.0))

    assert all(w.code != "peaks_over_zero" for w in rec.warnings)
    assert rec.input.true_peak_db == pytest.approx(-3.0)


# ── the change report compares true peak with true peak ─────────────────────


def test_change_report_measures_the_true_peak_of_the_output(tmp_path: Path) -> None:
    out = _intersample_wav(tmp_path / "out.wav")

    report = build_change_report(
        before=_analysis(true_peak_dbtp=-1.0, band_energies_db=[], bands_hz=[]),
        input_path=out,
        output_path=out,
    )

    assert report.status == "ready", report.message
    assert report.after_true_peak_db == pytest.approx(0.0, abs=0.3)
    assert report.before_true_peak_db == pytest.approx(0.0, abs=0.3)


def test_change_report_never_mixes_a_sample_peak_into_the_delta(tmp_path: Path) -> None:
    out = _intersample_wav(tmp_path / "out.wav")
    bands = [-20.0] * 8

    # A stored analysis from before true_peak_dbtp, input file gone: the
    # before side has no true peak, so there is no delta rather than a wrong one.
    report = build_change_report(
        before=_analysis(true_peak_db=-3.0, band_energies_db=bands, bands_hz=list(TARGET_BANDS_HZ)),
        input_path=tmp_path / "missing.wav",
        output_path=out,
    )

    assert report.status == "ready", report.message
    assert report.before_true_peak_db is None
    assert report.true_peak_delta_db is None
    assert report.after_true_peak_db == pytest.approx(0.0, abs=0.3)
