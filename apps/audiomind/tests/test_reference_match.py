"""Mastering against a reference (master-quality-pass S4).

With an uploaded reference (``POST /session/{id}/reference-file``) and
``reference_match_enabled``, the master's Match EQ targets the reference's
spectral shape instead of the genre curve, and its loudness target is the
reference's, clamped to a safe range. Off (default) is bit-exact to today.
"""

import io
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from audiomind.analysis.analyzer import TARGET_BANDS_HZ, analyze_band_energies
from audiomind.analysis.reference_compare import (
    REFERENCE_LUFS_MAX,
    REFERENCE_LUFS_MIN,
    clamp_reference_lufs,
    reference_target,
)
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import MasteringParameters
from audiomind.processing.engine import build_match_eq, process_audio

client = TestClient(app)
SR = 44100
BAND_10K = TARGET_BANDS_HZ.index(10000)


def _program(seconds: float = 4.0, tilt_db_per_oct: float = 0.0, seed: int = 3) -> np.ndarray:
    """Stereo noise with a spectral tilt (negative = darker), plus a tone."""
    rng = np.random.default_rng(seed)
    n = int(SR * seconds)
    spec = np.fft.rfft(rng.standard_normal(n))
    freqs = np.fft.rfftfreq(n, 1 / SR)
    octaves = np.log2(np.maximum(freqs, 20.0) / 1000.0)
    spec *= 10 ** (tilt_db_per_oct * octaves / 20)
    mono = np.fft.irfft(spec, n)
    mono = 0.1 * mono / np.max(np.abs(mono))
    side = 0.02 * rng.standard_normal(n)
    return np.stack([mono + side, mono - side])


def _shape(audio: np.ndarray) -> np.ndarray:
    levels = np.array(analyze_band_energies(np.mean(audio, axis=0), SR, TARGET_BANDS_HZ))
    return levels - levels.mean()


def _write(path: Path, audio: np.ndarray) -> Path:
    sf.write(path, audio.T, SR, subtype="FLOAT")
    return path


# ── reference_target / clamp ─────────────────────────────────────────────


def test_reference_target_measures_shape_loudness_and_correlation(tmp_path):
    ref = _write(tmp_path / "ref.wav", _program(tilt_db_per_oct=-1.5))
    target = reference_target(ref)
    assert len(target["band_shape_db"]) == len(TARGET_BANDS_HZ)
    assert np.mean(target["band_shape_db"]) == pytest.approx(0.0, abs=1e-6)
    assert target["band_shape_db"][0] > target["band_shape_db"][-1]  # darker top
    assert -40.0 < target["lufs"] < 0.0
    assert 0.0 < target["correlation"] <= 1.0


def test_reference_target_rejects_a_silent_file(tmp_path):
    ref = _write(tmp_path / "ref.wav", np.zeros((2, SR)))
    with pytest.raises(ValueError):
        reference_target(ref)


@pytest.mark.parametrize(
    ("lufs", "expected", "clamped"),
    [(-5.0, REFERENCE_LUFS_MAX, True), (-22.0, REFERENCE_LUFS_MIN, True), (-10.3, -10.3, False)],
)
def test_clamp_reference_lufs_keeps_the_target_in_the_safe_range(lufs, expected, clamped):
    assert clamp_reference_lufs(lufs) == (expected, clamped)


# ── build_match_eq with a reference shape ────────────────────────────────


def test_match_eq_with_the_same_shape_as_the_reference_adds_no_filter():
    audio = _program()
    assert build_match_eq(audio, SR, [], None, target_shape_db=list(_shape(audio))) == []


def test_match_eq_boosts_the_top_of_a_darker_input_within_bounds():
    dark, bright = _program(tilt_db_per_oct=-2.0), _program(tilt_db_per_oct=1.0)
    plugins = build_match_eq(dark, SR, [], None, target_shape_db=list(_shape(bright)))
    gains = {round(p.cutoff_frequency_hz): p.gain_db for p in plugins}
    assert gains[10000] > 0.0
    assert all(abs(g) <= 3.0 for g in gains.values())


# ── engine ───────────────────────────────────────────────────────────────


def test_master_moves_toward_the_reference_shape(tmp_path):
    src = _write(tmp_path / "in.wav", _program(tilt_db_per_oct=-2.0))
    bright = _program(tilt_db_per_oct=1.0, seed=9)
    ref_shape = _shape(bright)
    params = MasteringParameters(clarity_wet=0.0, target_lufs_db=-12.0)

    plain = process_audio(src, tmp_path / "plain.wav", params)
    matched = process_audio(
        src, tmp_path / "ref.wav", params,
        reference_target={"band_shape_db": list(ref_shape), "lufs": -12.0, "correlation": 0.9},
    )

    def _distance(path):
        audio, _ = sf.read(path, always_2d=True)
        return float(np.mean(np.abs(_shape(audio.T) - ref_shape)))

    assert _distance(matched["output_path"]) < _distance(plain["output_path"])
    assert matched["reference_match"]["band_gains_db"]
    assert "reference_match" not in plain


def test_no_reference_target_is_bit_identical_to_omitting_it(tmp_path):
    src = _write(tmp_path / "in.wav", _program())
    params = MasteringParameters(clarity_wet=0.0, target_lufs_db=-12.0)
    process_audio(src, tmp_path / "a.wav", params)
    process_audio(src, tmp_path / "b.wav", params, reference_target=None)
    assert (tmp_path / "a.wav").read_bytes() == (tmp_path / "b.wav").read_bytes()


def test_reference_match_is_off_by_default():
    assert MasteringParameters().reference_match_enabled is False


# ── API ──────────────────────────────────────────────────────────────────


@pytest.fixture
def api(monkeypatch):
    import audiomind.api.mastering as mastering_mod

    sessions.clear()
    monkeypatch.setattr(settings, "license_key", "")
    captured: dict = {}

    def _fake_process(input_path, output_path, params, **kwargs):
        captured["params"] = params
        captured["reference_target"] = kwargs.get("reference_target")
        _write(Path(output_path), _program(seconds=1.0))
        return {"output_path": str(Path(output_path).resolve())}

    monkeypatch.setattr(mastering_mod, "process_audio", _fake_process)
    monkeypatch.setattr(mastering_mod, "analyze_audio", lambda _p: None)
    yield captured
    sessions.clear()


def _session() -> str:
    resp = client.post("/api/session/new", json={"name": "refmatch"})
    session_id = resp.json()["session_id"]
    original = settings.upload_dir / f"{session_id}_orig.wav"
    _write(original, _program(seconds=1.0))
    sessions[session_id].original_path = str(original.resolve())
    return session_id


def _upload(session_id: str, audio: np.ndarray) -> None:
    buf = io.BytesIO()
    sf.write(buf, audio.T, SR, format="WAV", subtype="FLOAT")
    resp = client.post(
        f"/api/session/{session_id}/reference-file",
        files={"file": ("ref.wav", buf.getvalue(), "audio/wav")},
    )
    assert resp.status_code == 200


def test_process_with_reference_match_and_no_reference_is_a_400(api):
    session_id = _session()
    resp = client.post(
        f"/api/session/{session_id}/process", json={"reference_match_enabled": True}
    )
    assert resp.status_code == 400
    assert "reference" in resp.json()["detail"].lower()


def test_process_with_reference_match_targets_the_reference(api):
    session_id = _session()
    _upload(session_id, _program(seconds=2.0, tilt_db_per_oct=1.0))
    resp = client.post(
        f"/api/session/{session_id}/process?preset_id=universal",
        json={"reference_match_enabled": True, "target_lufs_db": -14.0},
    )
    assert resp.status_code == 200
    target = api["reference_target"]
    assert target is not None and len(target["band_shape_db"]) == len(TARGET_BANDS_HZ)
    expected, _ = clamp_reference_lufs(target["lufs"])
    assert api["params"].target_lufs_db == pytest.approx(expected)


def test_process_without_reference_match_passes_no_target(api):
    session_id = _session()
    _upload(session_id, _program(seconds=2.0))
    resp = client.post(f"/api/session/{session_id}/process", json={"target_lufs_db": -14.0})
    assert resp.status_code == 200
    assert api["reference_target"] is None
    assert api["params"].target_lufs_db == -14.0


def test_the_mastering_report_carries_the_guard_and_the_reference_match():
    from audiomind.api.mastering import _mastering_report_from_engine

    report = _mastering_report_from_engine({
        "stereo_guard": {"input_correlation": 0.8, "side_trim_db": -3.2},
        "reference_match": {"band_gains_db": {"10000": 2.5}, "reference_lufs": -9.1},
    })
    assert report.stereo_guard is not None and report.stereo_guard.side_trim_db == -3.2
    assert report.reference_match is not None
    assert report.reference_match.band_gains_db == {"10000": 2.5}
    assert _mastering_report_from_engine({}).reference_match is None
