"""Review #4 MEDIUM findings that need no owner decision (Bloque 3A, night queue 3).

* F1 (B2b R4-5): ``GET /prerender/{preset}`` takes the active generation; a
  ``POST /process`` still rendering can then publish nothing, so the session
  must not be left in ``processing``.

Isolation follows ``test_session_fencing.py`` (two DSP slots, in-memory R2,
gated DSP fake that writes at the end).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

import audiomind.api.mastering as mastering_mod
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.services import demo_guard, storage
from tests.test_session_fencing import (
    _WAIT,
    FakeR2,
    GatedDsp,
    _analysis,
    _in_background,
    _process,
    _register,
    _wait,
    _wav_bytes,
    client,
)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    sessions.clear()
    mastering_mod._prerender_cache.clear()
    demo_guard.clear_flights()
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    monkeypatch.setattr(settings, "prebuilt_dir", tmp_path / "prebuilt")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    for name in ("outputs", "uploads", "prebuilt"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mastering_mod, "analyze_audio", lambda *_a, **_k: _analysis())
    previous_width = settings.max_concurrent_dsp
    settings.max_concurrent_dsp = 2
    demo_guard.reset_gate()
    yield
    settings.max_concurrent_dsp = previous_width
    demo_guard.reset_gate()
    demo_guard.clear_flights()
    sessions.clear()
    mastering_mod._prerender_cache.clear()


@pytest.fixture(autouse=True)
def r2(monkeypatch: pytest.MonkeyPatch) -> FakeR2:
    fake = FakeR2()
    monkeypatch.setattr(storage, "upload_file", fake.upload_file)
    monkeypatch.setattr(storage, "presigned_url", lambda key, **_k: f"https://r2.test/{key}")
    return fake


@pytest.fixture
def dsp(monkeypatch: pytest.MonkeyPatch) -> GatedDsp:
    fake = GatedDsp()
    monkeypatch.setattr(mastering_mod, "process_audio", fake)
    return fake


def _prerendered(sid: str, preset_id: str) -> Path:
    path = settings.output_dir / f"{sid}_{preset_id}_prerender.wav"
    path.write_bytes(_wav_bytes())
    mastering_mod._prerender_cache.setdefault(sid, {})[preset_id] = {
        "status": "completed",
        "output_path": str(path.resolve()),
        "master_result": None,
        "validation": None,
    }
    return path.resolve()


# ── F1 (B2b R4-5) GET /prerender must not leave the session processing ──


class TestPrerenderPlaybackPublishesACompletedMaster:
    def test_a_render_superseded_by_the_playback_leaves_a_completed_session(
        self, tmp_path: Path, dsp: GatedDsp
    ) -> None:
        sid = _register(tmp_path)
        prerendered = _prerendered(sid, "fuego")
        dsp.gate(0)

        pool, render = _in_background(lambda: _process(sid))
        _wait(dsp.entered[0])
        assert sessions[sid].status.value == "processing"
        played = client.get(f"/api/session/{sid}/prerender/fuego")
        assert played.status_code == 200, played.text
        dsp.release[0].set()
        late = render.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        assert session.mastered_path == str(prerendered)
        assert session.status.value == "completed", "the session stayed processing"
        assert session.progress == 1.0
        assert session.error is None
