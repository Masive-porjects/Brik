"""P0-3.4.8: no public surface may echo exception text.

Every surface that used to answer with ``str(e)``/``repr(e)`` has two halves now,
and this module asserts both for a representative of each family:

1. **Public**: the client-visible string is the one generic detail
   (``public_error_detail()``), with no driver message, bucket name, presigned
   URL, absolute path or anything else an exception can carry.
2. **Internal**: the real diagnostic still reaches the log, so refusing to leak
   never turns a five-minute investigation into a guessing game.

``_SECRET`` stands for whatever an exception can leak. It is deliberately
shaped like a presigned storage URL: that is the worst case, not a synthetic
one -- ``boto``/`supabase` errors carry exactly this.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient
from job_store_fakes import ConfirmedWriteJobStore

import audiomind.api.mix as mix_mod
import audiomind.api.upload as upload_mod
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.errors import PUBLIC_ERROR_DETAIL, public_error_detail
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import AnalysisResult, SessionData
from audiomind.processing import agentic_loop as al
from audiomind.services import job_store as job_store_mod
from audiomind.services import mix_jobs
from audiomind.services.job_store import AuthorityToken, JobStatus

# Mix mutations are authenticated after Phase 1; this module tests error
# sanitization, not guest policy, so it carries a verified dev identity.
client = TestClient(app, headers={"Authorization": "Bearer phase1-test"})

_SR = 44100

#: What an exception may carry and the client must never read.
_SECRET = (
    "https://acct.r2.cloudflarestorage.com/private-bucket/"
    "mixes/x.wav?X-Amz-Signature=deadbeef"
)


# ══ The contract itself ══════════════════════════════════════════════════════


class TestPublicDetailContract:
    def test_it_is_the_single_generic_string(self):
        """One detail for every surface: four wordings would be four leaks."""
        assert public_error_detail() == PUBLIC_ERROR_DETAIL

    def test_it_looks_like_nothing_an_exception_can_carry(self):
        detail = public_error_detail()
        assert "://" not in detail
        assert "/" not in detail
        assert ":" not in detail
        assert "Error" not in detail
        assert "Exception" not in detail


# ══ In-process tool envelope (agentic loop) ══════════════════════════════════


class TestToolEnvelope:
    """`ToolResult` reaches the LLM transcript; a traceback there is a leak."""

    def test_a_broken_tool_reports_a_clean_detail_and_logs_the_reason(self, caplog):
        def exploding_rag(query: str, k: int) -> list[dict]:
            raise RuntimeError(_SECRET)

        state = al.AgentState(
            session_id="t", input_path=Path("x.wav"), rag=exploding_rag
        )

        with caplog.at_level(
            logging.WARNING, logger="audiomind.processing.agentic_loop"
        ):
            result = al.dispatch(state, "search_knowledge", {"query": "voz"})

        assert result.ok is False
        assert _SECRET not in result.detail
        assert _SECRET not in (result.error or "")
        # The loop must still answer: a dead RAG never cuts the run.
        assert result.error
        assert _SECRET in caplog.text, "the diagnostic must survive in the log"


# ══ Async worker job state (what the poller reads) ═══════════════════════════


def _register_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Create a session with a real (tiny) audio file on disk."""
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)

    session_id = str(uuid.uuid4())
    audio = tmp_path / f"{session_id}_orig.wav"
    sf.write(audio, np.zeros((_SR, 2), dtype=np.float32), _SR)

    upload_mod.sessions[session_id] = SessionData(
        session_id=session_id,
        owner_id=DEV_USER_ID,
        original_path=str(audio),
        original_filename="orig.wav",
        analysis=AnalysisResult(
            integrated_lufs=-14.0,
            true_peak_db=-1.0,
            dynamic_range_db=10.0,
            spectral_centroid=2000.0,
            tempo_bpm=120.0,
            duration_seconds=1.0,
            sample_rate=_SR,
            channels=2,
            detected_genre="pop",
            genre_confidence=0.9,
        ),
    )
    return session_id


@pytest.fixture
def confirmed_store(monkeypatch: pytest.MonkeyPatch) -> ConfirmedWriteJobStore:
    """Force a confirmed-write store so no test reaches a real database."""
    store = ConfirmedWriteJobStore()
    monkeypatch.setattr(job_store_mod, "_store", store)
    yield store
    monkeypatch.setattr(job_store_mod, "_store", None)


class TestJobState:
    def test_a_dead_mix_job_stores_the_generic_detail_and_logs_the_reason(
        self, tmp_path, monkeypatch, confirmed_store, caplog
    ):
        session_id = _register_session(tmp_path, monkeypatch)

        def exploding_mix(*args, **kwargs):
            raise RuntimeError(_SECRET)

        monkeypatch.setattr(mix_jobs, "build_mix", exploding_mix)

        created = mix_jobs.submit_mix_job(
            session_id, mix_jobs.MixJobOptions(), original_path="unused"
        )
        assert created.record is not None
        job = created.record

        with caplog.at_level(logging.ERROR):
            mix_jobs.run_mix_job(
                job.job_id, session_id, mix_jobs.MixJobOptions(), token=AuthorityToken.from_record(job)
            )

        stored = confirmed_store.get(job.job_id)
        assert stored is not None
        assert stored.status is JobStatus.ERROR
        assert stored.error == public_error_detail()
        assert _SECRET not in (stored.error or "")
        assert _SECRET in caplog.text, "the operator needs the real reason"


# ══ HTTP surfaces (what the client reads) ═══════════════════════════════════


class TestHttpSurfaces:
    def test_a_failed_mix_answers_the_generic_detail(
        self, tmp_path, monkeypatch, caplog
    ):
        session_id = _register_session(tmp_path, monkeypatch)

        def exploding_mix(*args, **kwargs):
            raise RuntimeError(_SECRET)

        monkeypatch.setattr(mix_mod, "build_mix", exploding_mix)

        with caplog.at_level(logging.ERROR, logger="audiomind.api.mix"):
            resp = client.post(f"/api/session/{session_id}/mix")

        assert resp.status_code == 500
        assert resp.json()["detail"] == public_error_detail()
        assert _SECRET not in resp.text
        # The session must still tell the truth about the run.
        assert upload_mod.sessions[session_id].mix_status == "failed"
        assert _SECRET in caplog.text
