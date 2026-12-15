"""Stereo guard (master-quality-pass S1, behind ``MASTER_STEREO_GUARD``).

The bench measured the Clarity side reverb collapsing stereo correlation on
11/13 songs (0.86 -> 0.17). The guard bounds the reverb's side-level rise and
the master's correlation drop against the input; off is the previous render.
"""

import numpy as np
import pytest
import soundfile as sf

from audiomind.config import settings
from audiomind.models.audio import MasteringParameters
from audiomind.processing import stereo_guard as sg
from audiomind.processing.engine import process_audio
from audiomind.processing.spatial import (
    measure_stereo_correlation,
    mid_side_decode,
    mid_side_encode,
)

SR = 44100


def _correlated_stereo(seconds: float = 4.0, side_ratio: float = 0.3) -> np.ndarray:
    rng = np.random.default_rng(7)
    n = int(SR * seconds)
    t = np.arange(n) / SR
    mid = 0.3 * np.sin(2 * np.pi * 220 * t) + 0.1 * rng.standard_normal(n)
    side = side_ratio * 0.1 * rng.standard_normal(n)
    return mid_side_decode(mid, side)


# ── bound_side_rise ──────────────────────────────────────────────────────


def test_bound_side_rise_keeps_a_side_within_the_limit_untouched():
    before = np.ones(1000)
    after = before * 10 ** (0.5 / 20)
    out, trim_db = sg.bound_side_rise(before, after, max_rise_db=1.0)
    assert out is after
    assert trim_db == 0.0


def test_bound_side_rise_trims_a_side_that_rose_too_much_to_the_limit():
    before = np.ones(1000)
    after = before * 10 ** (6.6 / 20)
    out, trim_db = sg.bound_side_rise(before, after, max_rise_db=1.0)
    rise = 20 * np.log10(np.sqrt(np.mean(out**2)) / np.sqrt(np.mean(before**2)))
    assert rise == pytest.approx(1.0, abs=1e-6)
    assert trim_db == pytest.approx(-5.6, abs=1e-6)


def test_bound_side_rise_on_a_silent_side_does_nothing():
    before = np.zeros(1000)
    after = np.ones(1000)
    out, trim_db = sg.bound_side_rise(before, after, max_rise_db=1.0)
    assert out is after
    assert trim_db == 0.0


# ── correlation model ────────────────────────────────────────────────────


@pytest.mark.parametrize("gain", [0.0, 0.3, 1.0, 2.5])
def test_correlation_at_side_gain_matches_the_bench_meter(gain):
    audio = _correlated_stereo(side_ratio=3.0)
    mid, side = mid_side_encode(audio)
    expected = measure_stereo_correlation(mid_side_decode(mid, side * gain))
    stats = sg.frame_stats(mid, side)
    assert sg.correlation_at_side_gain(stats, gain) == pytest.approx(expected, abs=1e-6)


# ── guard_correlation ────────────────────────────────────────────────────


def test_guard_correlation_restores_a_collapsed_image_to_the_floor():
    source = _correlated_stereo(side_ratio=0.3)
    source_corr = measure_stereo_correlation(source)
    mid, side = mid_side_encode(source)
    collapsed = mid_side_decode(mid, side * 12.0)
    assert measure_stereo_correlation(collapsed) < source_corr - 0.5

    out, report = sg.guard_correlation(collapsed, source_corr, margin=0.15)

    got = measure_stereo_correlation(out)
    assert got == pytest.approx(source_corr - 0.15, abs=0.01)
    assert report["side_trim_db"] < 0.0
    assert report["input_correlation"] == pytest.approx(source_corr, abs=1e-3)
    assert report["output_correlation"] == pytest.approx(got, abs=1e-3)
    # The mid (the mono fold-down) is untouched.
    np.testing.assert_allclose(mid_side_encode(out)[0], mid, atol=1e-9)


def test_guard_correlation_leaves_an_image_within_the_margin_untouched():
    source = _correlated_stereo(side_ratio=0.3)
    source_corr = measure_stereo_correlation(source)
    out, report = sg.guard_correlation(source, source_corr, margin=0.15)
    assert out is source
    assert report is None


def test_guard_correlation_ignores_mono_input():
    mono = np.ones((1, SR))
    out, report = sg.guard_correlation(mono, None, margin=0.15)
    assert out is mono
    assert report is None


# ── engine wiring ────────────────────────────────────────────────────────


def _write(tmp_path, audio):
    path = tmp_path / "in.wav"
    sf.write(path, audio.T, SR, subtype="FLOAT")
    return path


def _render(tmp_path, monkeypatch, guard: bool, params: MasteringParameters, name: str):
    monkeypatch.setattr(settings, "master_stereo_guard", guard)
    src = _write(tmp_path, _correlated_stereo(side_ratio=0.5))
    out = tmp_path / f"{name}.wav"
    result = process_audio(src, out, params)
    audio, _ = sf.read(out, always_2d=True)
    return audio.T, result


def test_guard_is_on_by_default():
    assert type(settings).model_fields["master_stereo_guard"].default is True


def test_clarity_reverb_no_longer_collapses_the_image_with_the_guard(tmp_path, monkeypatch):
    # 0.15 is the default and the all-default params are a bypass; 0.2 engages.
    params = MasteringParameters(clarity_wet=0.2)
    source_corr = measure_stereo_correlation(_correlated_stereo(side_ratio=0.5))
    guarded, result = _render(tmp_path, monkeypatch, True, params, "on")
    unguarded, legacy = _render(tmp_path, monkeypatch, False, params, "off")

    assert measure_stereo_correlation(guarded) >= source_corr - 0.2
    assert measure_stereo_correlation(guarded) > measure_stereo_correlation(unguarded)
    assert "stereo_guard" in result
    assert "stereo_guard" not in legacy


def test_neutral_params_render_the_same_with_and_without_the_guard(tmp_path, monkeypatch):
    params = MasteringParameters(clarity_wet=0.0)
    on, result = _render(tmp_path, monkeypatch, True, params, "on")
    off, _ = _render(tmp_path, monkeypatch, False, params, "off")
    np.testing.assert_array_equal(on, off)
    assert "stereo_guard" not in result
