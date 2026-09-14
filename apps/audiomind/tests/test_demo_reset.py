"""Tests for the reset anti-resurrection guarantee.

A reset bumps ``session.master_epoch``. Any background master job accepted
BEFORE the reset must never re-apply its output:

* pre-DSP guard — job still queued when the reset lands: it aborts before
  any DSP runs and releases its booked demo slot (``dsp_reserved_count``
  returns to 0, ``process_audio`` never fires);
* post-DSP guard — reset lands WHILE the pipeline is running: the stale
  job discards its result, the session stays UPLOADED and untracked.
"""
import sys

sys.path.insert(0, "src")

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from audiomind.main import app
from audiomind.config import settings
from audiomind.api.upload import sessions
from audiomind.services import demo_guard
from audiomind.models.audio import ProcessingStatus
import soundfile as sf

client = TestClient(app)


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    sessions.clear()
    demo_guard.clear_flights()
    demo_guard.clear_activity()
    demo_guard.reset_dsp_count()
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "max_concurrent_dsp", 1)
    demo_guard.reset_gate()
    yield
    demo_guard.clear_flights()
    demo_guard.clear_activity()
    sessions.clear()


# ── Helpers ──────────────────────────────────────────────────────────


def _tiny_wav(path, sr=8000, duration=0.5):
    """Write a tiny valid WAV."""
    t = np.linspace(0, duration, int(sr * duration), endpoint=False)
    wave = 0.1 * np.sin(2 * np.pi * 220 * t)
    sf.write(str(path), wave, sr)


def _make_session(name="reset"):
    """Create a session via /api/session/new with a fake original file."""
    resp = client.post("/api/session/new", json={"name": name})
    assert resp.status_code == 200
    sid = resp.json()["session_id"]
    session = sessions[sid]
    original = settings.upload_dir / f"{sid}_orig.wav"
    _tiny_wav(original)
    session.original_path = str(original.resolve())
    return sid


def _blocking_process_stub(calls, started, release):
    """process_audio stub: writes fake output, then blocks until `release`."""

    def _fake(input_path, output_path, params, **kwargs):
        calls["n"] += 1
        Path(output_path).write_bytes(b"FAKE")
        started.set()
        release.wait(timeout=10)
        return {
            "output_path": str(Path(output_path).resolve()),
            # -13 LUFS is within ±1.5 tolerance of every preset target.
            "integrated_lufs": -13.0,
            "true_peak_db": -1.0,
            "crest_factor_db": 10.0,
        }

    return _fake


# ── Post-DSP guard: reset while the pipeline is running ──────────────


class TestResetMidProcess:
    def test_reset_during_processing_never_resurrects(self, monkeypatch):
        """Reset while a preset job is inside DSP: output is discarded."""
        import audiomind.api.mastering as mastering_mod

        calls = {"n": 0}
        started = threading.Event()
        release = threading.Event()
        monkeypatch.setattr(
            mastering_mod,
            "process_audio",
            _blocking_process_stub(calls, started, release),
        )
        monkeypatch.setattr(mastering_mod, "analyze_audio", lambda _p: None)

        sid = _make_session()

        # Fire /process in a worker thread; the stubbed DSP stays blocked
        # until we release it, so the reset interleaves mid-pipeline.
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                lambda: client.post(
                    f"/api/session/{sid}/process?preset_id=fuego", json={}
                )
            )
            assert started.wait(timeout=10), "preset job never reached DSP"

            resp = client.post(f"/api/session/{sid}/reset")
            assert resp.status_code == 200
            assert sessions[sid].master_epoch == 1

            release.set()
            status = future.result(timeout=15).status_code
            assert status == 200  # stale job completes harmlessly

        session = sessions[sid]
        assert session.status == ProcessingStatus.UPLOADED
        assert session.mastered_path is None
        assert session.master_result is None
        assert "fuego" not in session.preset_masters
        assert session.master_epoch == 1
        assert session.original_path is not None  # upload untouched
        assert demo_guard.dsp_reserved_count() == 0


# ── Pre-DSP guard: reset while the job is still queued ───────────────


class TestResetWhileQueued:
    def test_reset_before_job_runs_aborts_no_dsp(self, monkeypatch):
        """Reset while a second preset job waits on the DSP gate: no DSP.

        Job A is processing (blocked in the stubbed pipeline) and job B is
        QUEUED behind it on the serialized DSP pool. A reset lands: job A
        must discard its output (post-DSP guard) and job B must abort on
        the pre-DSP guard — ``process_audio`` is never called for B and
        the session stays UPLOADED.
        """
        import audiomind.api.mastering as mastering_mod

        calls = {"n": 0}
        started_a = threading.Event()
        release_a = threading.Event()
        monkeypatch.setattr(
            mastering_mod,
            "process_audio",
            _blocking_process_stub(calls, started_a, release_a),
        )
        monkeypatch.setattr(mastering_mod, "analyze_audio", lambda _p: None)

        sid = _make_session()

        with ThreadPoolExecutor(max_workers=2) as pool:
            future_a = pool.submit(
                lambda: client.post(
                    f"/api/session/{sid}/process?preset_id=fuego", json={}
                )
            )
            # Job A is now inside DSP (single pool worker busy).
            assert started_a.wait(timeout=10), "job A never reached DSP"

            # Job B joins the SAME preset? No — a DIFFERENT preset queues
            # on the global gate behind A. Its flight registers immediately.
            future_b = pool.submit(
                lambda: client.post(
                    f"/api/session/{sid}/process?preset_id=cinta", json={}
                )
            )
            deadline = time.time() + 10
            while (sid, "cinta") not in demo_guard._flights:
                assert time.time() < deadline, "flight B never registered"
                time.sleep(0.02)

            # Reset while A is mid-pipeline and B is queued.
            resp = client.post(f"/api/session/{sid}/reset")
            assert resp.status_code == 200
            assert sessions[sid].master_epoch == 1

            # Let A finish, then B runs and must abort pre-DSP.
            release_a.set()
            status_a = future_a.result(timeout=15).status_code
            status_b = future_b.result(timeout=15).status_code
            assert status_a == 200 and status_b == 200

        session = sessions[sid]
        # A ran (and was discarded post-DSP); B never reached the pipeline.
        assert calls["n"] == 1, f"expected only job A, got {calls['n']} DSP calls"
        assert session.status == ProcessingStatus.UPLOADED
        assert session.mastered_path is None
        assert "fuego" not in session.preset_masters
        assert "cinta" not in session.preset_masters
        assert demo_guard.dsp_reserved_count() == 0