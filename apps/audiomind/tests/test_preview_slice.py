"""preview-30s T1: ``GET /session/{id}/preview/{audio_type}``.

The 30 s preview is an exact SLICE of a master that was already rendered on
the whole track (decision L5/L6 of ``odd/tasks/preview-30s.md``): the
chain measures the whole buffer, so only a slice of the full render sounds
like the delivered master. These tests pin:

* the endpoint is dark while ``AUDIOMIND_PREVIEW_30S`` is off (404);
* the slice holds exactly the source samples of ``[start, start + duration)``;
* ``mastered`` slices the requested preset's own file;
* a window past the end is pulled back inside the track, a track shorter
  than the window is served whole, and the headers state the real window;
* ``GET /api/brik/features`` reports the flag to the studio.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import PresetMasterEntry, SessionData

client = TestClient(app, headers={"Authorization": "Bearer test-owner"})

_SR = 8000
_PCM16_STEP = 1.0 / 32768.0


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    sessions.clear()
    monkeypatch.setattr(settings, "preview_30s", True)
    yield
    sessions.clear()


def _ramp(seconds: float, offset: float = 0.0) -> np.ndarray:
    """A mono signal whose every sample is distinct, so a slice is traceable."""
    n = int(_SR * seconds)
    return (np.arange(n, dtype=np.float64) / n) * 0.5 + offset


def _write(path: Path, audio: np.ndarray) -> str:
    sf.write(str(path), audio, _SR, subtype="FLOAT")
    return str(path.resolve())


def _register(tmp_path: Path, seconds: float = 60.0) -> str:
    sid = str(uuid.uuid4())
    original = _write(tmp_path / f"{sid}_input.wav", _ramp(seconds))
    sessions[sid] = SessionData(
        session_id=sid,
        owner_id=DEV_USER_ID,
        original_path=original,
        original_filename="mi_tema.wav",
    )
    return sid


def _read(content: bytes) -> tuple[np.ndarray, int]:
    audio, sr = sf.read(BytesIO(content), dtype="float64")
    return audio, sr


def test_preview_is_dark_while_the_flag_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "preview_30s", False)
    sid = _register(tmp_path)

    res = client.get(f"/api/session/{sid}/preview/original")

    assert res.status_code == 404


def test_original_preview_is_the_exact_30s_window(tmp_path: Path) -> None:
    sid = _register(tmp_path)

    res = client.get(f"/api/session/{sid}/preview/original?start=10")

    assert res.status_code == 200
    assert res.headers["content-type"] == "audio/wav"
    assert res.headers["x-preview-start"] == "10.000"
    assert res.headers["x-preview-duration"] == "30.000"
    audio, sr = _read(res.content)
    assert sr == _SR
    expected = _ramp(60.0)[10 * _SR : 40 * _SR]
    assert audio.shape == expected.shape
    np.testing.assert_allclose(audio, expected, atol=_PCM16_STEP)


def test_mastered_preview_slices_the_requested_preset_master(tmp_path: Path) -> None:
    sid = _register(tmp_path)
    master = _ramp(60.0, offset=0.25)
    sessions[sid].preset_masters["fuego"] = PresetMasterEntry(
        preset_id="fuego",
        output_path=_write(tmp_path / f"{sid}_fuego_mastered.wav", master),
        status="completed",
        progress=1.0,
    )

    res = client.get(f"/api/session/{sid}/preview/mastered?preset_id=fuego&start=5")

    assert res.status_code == 200
    audio, _ = _read(res.content)
    np.testing.assert_allclose(audio, master[5 * _SR : 35 * _SR], atol=_PCM16_STEP)


def test_a_window_past_the_end_is_pulled_back_inside_the_track(tmp_path: Path) -> None:
    sid = _register(tmp_path)

    res = client.get(f"/api/session/{sid}/preview/original?start=50")

    assert res.status_code == 200
    assert res.headers["x-preview-start"] == "30.000"
    assert res.headers["x-preview-duration"] == "30.000"
    audio, _ = _read(res.content)
    np.testing.assert_allclose(audio, _ramp(60.0)[30 * _SR :], atol=_PCM16_STEP)


def test_a_track_shorter_than_the_window_is_served_whole(tmp_path: Path) -> None:
    sid = _register(tmp_path, seconds=12.0)

    res = client.get(f"/api/session/{sid}/preview/original?start=4")

    assert res.status_code == 200
    assert res.headers["x-preview-start"] == "0.000"
    assert res.headers["x-preview-duration"] == "12.000"
    audio, _ = _read(res.content)
    assert audio.shape == (12 * _SR,)


def test_an_unrendered_preset_has_no_preview(tmp_path: Path) -> None:
    sid = _register(tmp_path)

    res = client.get(f"/api/session/{sid}/preview/mastered?preset_id=cinta")

    assert res.status_code == 404


@pytest.mark.parametrize("query", ["duration=31", "duration=0", "start=-1"])
def test_a_window_outside_the_limits_is_rejected(tmp_path: Path, query: str) -> None:
    sid = _register(tmp_path)

    res = client.get(f"/api/session/{sid}/preview/original?{query}")

    assert res.status_code == 422


def test_an_unknown_audio_type_is_rejected(tmp_path: Path) -> None:
    sid = _register(tmp_path)

    res = client.get(f"/api/session/{sid}/preview/stems")

    assert res.status_code == 400


@pytest.mark.parametrize("enabled", [True, False])
def test_features_report_the_preview_flag(
    monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    monkeypatch.setattr(settings, "preview_30s", enabled)

    res = client.get("/api/brik/features")

    assert res.status_code == 200
    assert res.json()["preview_30s"] is enabled
