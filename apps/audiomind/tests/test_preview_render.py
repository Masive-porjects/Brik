"""Light 30 s trial: ``POST /session/{id}/preview/render``.

The studio tries ONE preset at a time on a 30 s window, and only that window
is mastered (owner decision 2026-12-16: quick trials over byte-for-byte
consistency with the full master). These tests pin:

* the route is dark while ``AUDIOMIND_PREVIEW_30S`` is off (404);
* the engine receives only the requested window, and the answer is its master;
* the session's masters never move (the full song is ``/process``'s job);
* the same request is served from the cache; other parameters render again;
* the refusals (unknown preset, reference match, analysis running, license);
* a real engine run on a short window answers a WAV of that length.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import ProcessingStatus, SessionData
from audiomind.processing import engine

client = TestClient(app, headers={"Authorization": "Bearer test-owner"})

_SR = 8000
_PCM16_STEP = 1.0 / 32768.0


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    sessions.clear()
    monkeypatch.setattr(settings, "preview_30s", True)
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    (tmp_path / "outputs").mkdir()
    yield
    sessions.clear()


class _HalfGain:
    """Stands in for the engine: the master is the input at half gain."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def __call__(self, input_path: Any, output_path: Any, params: Any, **kwargs: Any) -> dict:
        audio, sr = sf.read(str(input_path), dtype="float32", always_2d=True)
        self.calls.append({"frames": audio.shape[0], "sr": sr, "params": params, **kwargs})
        sf.write(str(output_path), audio * 0.5, sr, subtype="FLOAT")
        return {"output_path": str(output_path)}


@pytest.fixture
def fake_engine(monkeypatch: pytest.MonkeyPatch) -> _HalfGain:
    fake = _HalfGain()
    monkeypatch.setattr(engine, "process_audio", fake)
    return fake


def _ramp(seconds: float) -> np.ndarray:
    n = int(_SR * seconds)
    return (np.arange(n, dtype=np.float64) / n) * 0.5


def _register(tmp_path: Path, seconds: float = 60.0) -> tuple[str, np.ndarray]:
    sid = str(uuid.uuid4())
    audio = _ramp(seconds)
    original = tmp_path / f"{sid}_input.wav"
    sf.write(str(original), audio, _SR, subtype="FLOAT")
    sessions[sid] = SessionData(
        session_id=sid,
        owner_id=DEV_USER_ID,
        original_path=str(original.resolve()),
        original_filename="mi_tema.wav",
        status=ProcessingStatus.UPLOADED,
    )
    return sid, audio


def _render(sid: str, **body: Any) -> Any:
    payload = {"preset_id": "fuego", "params": {}, **body}
    return client.post(f"/api/session/{sid}/preview/render", json=payload)


def test_the_render_is_dark_while_the_flag_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_engine: _HalfGain
) -> None:
    monkeypatch.setattr(settings, "preview_30s", False)
    sid, _ = _register(tmp_path)

    assert _render(sid).status_code == 404
    assert fake_engine.calls == []


def test_only_the_window_is_mastered_and_served(
    tmp_path: Path, fake_engine: _HalfGain
) -> None:
    sid, audio = _register(tmp_path)

    resp = _render(sid, start=10.0, duration=30.0)

    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "audio/wav"
    assert float(resp.headers["X-Preview-Start"]) == pytest.approx(10.0)
    assert float(resp.headers["X-Preview-Duration"]) == pytest.approx(30.0)
    assert np.isfinite(float(resp.headers["X-Preview-Lufs"]))
    assert np.isfinite(float(resp.headers["X-Preview-Original-Lufs"]))
    # The engine saw the 30 s window alone, not the 60 s song.
    [call] = fake_engine.calls
    assert call["frames"] == 30 * _SR
    served, sr = sf.read(BytesIO(resp.content), dtype="float64")
    assert sr == _SR
    expected = audio[10 * _SR : 40 * _SR] * 0.5
    np.testing.assert_allclose(served, expected, atol=_PCM16_STEP)


def test_the_session_masters_never_move(tmp_path: Path, fake_engine: _HalfGain) -> None:
    sid, _ = _register(tmp_path)

    assert _render(sid).status_code == 200

    session = sessions[sid]
    assert session.preset_masters == {}
    assert session.mastered_path is None
    assert session.status == ProcessingStatus.UPLOADED


def test_a_window_past_the_end_is_pulled_back(tmp_path: Path, fake_engine: _HalfGain) -> None:
    sid, _ = _register(tmp_path, seconds=40.0)

    resp = _render(sid, start=35.0)

    assert resp.status_code == 200
    assert float(resp.headers["X-Preview-Start"]) == pytest.approx(10.0)
    assert float(resp.headers["X-Preview-Duration"]) == pytest.approx(30.0)


def test_the_same_request_is_served_from_the_cache(
    tmp_path: Path, fake_engine: _HalfGain
) -> None:
    sid, _ = _register(tmp_path)

    first = _render(sid, start=5.0)
    second = _render(sid, start=5.0)

    assert first.status_code == second.status_code == 200
    assert second.content == first.content
    assert second.headers["X-Preview-Lufs"] == first.headers["X-Preview-Lufs"]
    assert len(fake_engine.calls) == 1


def test_other_parameters_or_another_window_render_again(
    tmp_path: Path, fake_engine: _HalfGain
) -> None:
    sid, _ = _register(tmp_path)

    assert _render(sid, start=5.0).status_code == 200
    assert _render(sid, start=5.0, params={"target_lufs_db": -10.0}).status_code == 200
    assert _render(sid, start=20.0).status_code == 200
    assert _render(sid, preset_id="claridad", start=5.0).status_code == 200

    assert len(fake_engine.calls) == 4


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"preset_id": "no-such-preset"}, 422),
        ({"params": {"reference_match_enabled": True}}, 422),
    ],
)
def test_bad_requests_are_refused(
    tmp_path: Path, fake_engine: _HalfGain, body: dict[str, Any], code: int
) -> None:
    sid, _ = _register(tmp_path)

    assert _render(sid, **body).status_code == code
    assert fake_engine.calls == []


def test_a_track_still_analyzed_is_asked_to_retry(
    tmp_path: Path, fake_engine: _HalfGain
) -> None:
    sid, _ = _register(tmp_path)
    sessions[sid].status = ProcessingStatus.ANALYZING

    assert _render(sid).status_code == 409
    assert fake_engine.calls == []


def test_the_render_needs_the_license(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_engine: _HalfGain
) -> None:
    sid, _ = _register(tmp_path)
    monkeypatch.setattr(settings, "license_key", "lic-123")

    assert _render(sid).status_code == 403
    assert fake_engine.calls == []


def test_a_real_engine_run_answers_the_window(tmp_path: Path) -> None:
    sr = 44100
    t = np.arange(int(sr * 12.0)) / sr
    rng = np.random.default_rng(7)
    tone = 0.25 * np.sin(2 * np.pi * 110 * t) + 0.1 * np.sin(2 * np.pi * 880 * t)
    music = np.stack([tone, tone], axis=1) + 0.02 * rng.standard_normal((t.size, 2))
    sid = str(uuid.uuid4())
    original = tmp_path / f"{sid}_input.wav"
    sf.write(str(original), music.astype(np.float32), sr, subtype="FLOAT")
    sessions[sid] = SessionData(
        session_id=sid,
        owner_id=DEV_USER_ID,
        original_path=str(original.resolve()),
        status=ProcessingStatus.UPLOADED,
    )

    resp = _render(sid, start=2.0, duration=5.0)

    assert resp.status_code == 200, resp.text
    served, served_sr = sf.read(BytesIO(resp.content), dtype="float32", always_2d=True)
    assert served.shape[0] == pytest.approx(5.0 * served_sr, abs=served_sr * 0.05)
    assert np.isfinite(served).all()
