"""Creation status gates dispatch, session state and the client's job id.

Why this module exists
----------------------
``store.create()`` returns a typed :class:`JobCreateResult` whose ``status`` is
the only authority on whether a write happened (P0-3.4.4). RB-7 adds the second
half: a confirmed creation must also issue an :class:`AuthorityToken`, and every
worker receives that exact token as a keyword-only argument. A confirmed row
without an issued token is not dispatchable. This module pins the consumer half:
every submit path must refuse to *act* on anything except ``WRITE_CONFIRMED``
with a usable token, and workers never fall back to creating a job themselves.

The four outcomes are not interchangeable:

* ``WRITE_CONFIRMED`` -- durable and token-bearing. Dispatch with that token,
  flip the session, answer with a pollable job id. A confirmed row without a
  token is still refused.
* ``WRITE_FAILED``     -- the write was rejected. No dispatch, controlled error.
* ``WRITE_UNKNOWN``    -- the outcome cannot be decided. No dispatch, no job id
  handed to the client, and no blind retry: reconciliation is the only path.
* ``CREATED_LOCAL``    -- the store said it is process-local. No durable
  dispatch and no durable-acceptance promise.

The stores here are doubles (``job_store_fakes``); nothing touches a database,
R2 or Supabase.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from job_store_fakes import ConfirmedWriteJobStore, UnconfirmedJobStore

import audiomind.api.jobs as jobs_mod
import audiomind.api.upload as upload_mod
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.errors import (
    PUBLIC_JOB_CREATION_DETAIL,
    job_creation_unavailable,
)
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import AnalysisResult, SessionData
from audiomind.services import dsp_worker, separate_jobs, supabase_client
from audiomind.services import job_store as job_store_mod
from audiomind.services.dsp_worker import MasterJobPayload
from audiomind.services.job_store import (
    AuthorityToken,
    InMemoryJobStore,
    JobCreateResult,
    JobCreateStatus,
    JobStatus,
)

client = TestClient(app)

_SR = 44100


# ── Harness ────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Temp dirs, no license, no demo cap, and a clean session registry.

    Job creation is an authenticated mutation after Phase 1. These tests are
    about ``WRITE_CONFIRMED + AuthorityToken``, not ownership or DNS, so they
    use a verified test identity and stub the ownership validator.
    """

    class _Auth:
        def get_user(self, token: str) -> Any:
            return SimpleNamespace(user=SimpleNamespace(id=DEV_USER_ID))

    fake_client = SimpleNamespace(auth=_Auth())
    monkeypatch.setattr(
        supabase_client, "get_supabase_client", lambda *_a, **_k: fake_client
    )
    monkeypatch.setattr(jobs_mod, "_authorize_master_payload", lambda *_a, **_k: None)
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    client.headers["Authorization"] = "Bearer phase1-test"
    before = set(upload_mod.sessions)
    yield tmp_path
    client.headers.pop("Authorization", None)
    job_store_mod.set_job_store(None)
    for session_id in set(upload_mod.sessions) - before:
        upload_mod.sessions.pop(session_id, None)


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, tuple, dict]]:
    """Record every background dispatch instead of running it.

    ``TestClient`` runs background tasks synchronously, so a recorded call is
    proof the submit path actually enqueued the work; an empty list is proof it
    did not. The keyword-only ``token`` is mandatory: a submit path that cannot
    name the issuing authority fails here instead of being silently recorded.
    """
    calls: list[tuple[str, tuple, dict]] = []

    def _recorder(name: str):
        def _record(*args: Any, token: AuthorityToken) -> None:
            assert isinstance(token, AuthorityToken), (
                f"{name} was dispatched without an AuthorityToken"
            )
            calls.append((name, args, {"token": token}))

        return _record

    for name in (
        "run_mix_job",
        "run_agent_job",
        "run_analyze_job",
        "run_async_master_job",
    ):
        monkeypatch.setattr(jobs_mod, name, _recorder(name))
    # The agent routes refuse early when no LLM transport is configured; this
    # module is about creation status, not transport availability.
    monkeypatch.setattr(jobs_mod, "ensure_transport_available", lambda: None)
    return calls


class _TokenlessConfirmedWriteJobStore(InMemoryJobStore):
    """Confirmed creation whose row carries no usable fencing identity.

    The row exists, but ``JobCreateResult.token`` is ``None`` because the
    durable identity is missing. A confirmed status alone must not be enough
    to dispatch a worker.
    """

    def create(
        self,
        kind: str,
        *,
        session_id: str | None = None,
        result: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        job_id: str | None = None,
    ) -> JobCreateResult:
        created = super().create(
            kind,
            session_id=session_id,
            result=result,
            meta=meta,
            job_id=job_id,
        )
        record = created.record
        assert record is not None
        record.operation_id = None
        return JobCreateResult(status=JobCreateStatus.WRITE_CONFIRMED, record=record)


def _assert_dispatch_token(
    calls: list[Any], name: str, store: Any, job_id: str
) -> AuthorityToken:
    """The single dispatch must carry the authority issued by creation."""
    assert [seen_name for seen_name, _a, _k in calls] == [name]
    token = calls[0][2]["token"]
    assert isinstance(token, AuthorityToken)
    record = store.get(job_id)
    assert record is not None
    assert token == AuthorityToken.from_record(record)
    assert token.job_id == job_id
    assert token.operation_id == record.operation_id
    return token


def _use(store: Any) -> Any:
    job_store_mod.set_job_store(store)
    return store


def _register_session(tmp_path: Path) -> str:
    session_id = str(uuid.uuid4())
    audio = tmp_path / f"{session_id}_orig.wav"
    audio.write_bytes(b"RIFF....WAVE-original")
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
        ),
    )
    return session_id


def _master_payload() -> dict[str, Any]:
    return {
        "track_id": str(uuid.uuid4()),
        "input_audio_url": "https://example.com/audio.wav",
        "preset_id": "universal",
        "is_async": True,
    }


class _Tasks:
    """Minimal ``BackgroundTasks`` stand-in for the service-level tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, tuple, dict]] = []

    def add_task(self, func: Any, *args: Any, token: AuthorityToken) -> None:
        assert isinstance(token, AuthorityToken), (
            "separate worker was queued without an AuthorityToken"
        )
        self.calls.append((func, args, {"token": token}))


# ── Mix submit ─────────────────────────────────────────────────────────────


class TestMixSubmitGate:
    def test_confirmed_creation_dispatches_and_flips_the_session(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        store = _use(ConfirmedWriteJobStore())
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/mix/{session_id}", json={})

        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert store.get(body["job_id"]) is not None
        _assert_dispatch_token(dispatched, "run_mix_job", store, body["job_id"])
        assert upload_mod.sessions[session_id].mix_status == "processing"

    def test_confirmed_creation_without_a_token_never_dispatches(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        _use(_TokenlessConfirmedWriteJobStore())
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/mix/{session_id}", json={})

        assert resp.status_code == 503
        assert resp.json()["detail"] == PUBLIC_JOB_CREATION_DETAIL
        assert "job_id" not in resp.json()
        assert dispatched == []

    def test_write_failed_never_dispatches_nor_marks_the_session_processing(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        store = _use(UnconfirmedJobStore(JobCreateStatus.WRITE_FAILED))
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/mix/{session_id}", json={})

        assert resp.status_code == 503
        # S1: the store's diagnostics never reach the client, even though this
        # endpoint is anonymous and the caller would love to know why.
        assert resp.json()["detail"] == PUBLIC_JOB_CREATION_DETAIL
        assert "insert rejected" not in resp.text
        assert dispatched == []
        assert store._jobs == {}
        # The session must not advertise a mix that was never queued.
        assert upload_mod.sessions[session_id].mix_status != "processing"

    def test_write_unknown_never_dispatches_and_never_answers_a_job_id(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        store = _use(UnconfirmedJobStore(JobCreateStatus.WRITE_UNKNOWN, "timeout"))
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/mix/{session_id}", json={})

        assert resp.status_code == 503
        assert "job_id" not in resp.json()
        assert resp.json()["detail"] == PUBLIC_JOB_CREATION_DETAIL
        assert "timeout" not in resp.text
        assert dispatched == []
        # No blind retry: exactly the one attempt that left the outcome unknown.
        assert store.create_calls == 1
        assert upload_mod.sessions[session_id].mix_status != "processing"

    def test_created_local_is_not_a_durable_dispatch(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        store = _use(InMemoryJobStore())
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/mix/{session_id}", json={})

        assert resp.status_code == 503
        assert dispatched == []
        assert upload_mod.sessions[session_id].mix_status != "processing"
        # The row exists in this process, so the refusal is about durability,
        # not about the insert: no client may poll it.
        assert store._jobs != {}


# ── Mastering (async) submit ───────────────────────────────────────────────


class TestMasterAsyncSubmitGate:
    def test_confirmed_creation_dispatches(self, dispatched: list[Any]) -> None:
        store = _use(ConfirmedWriteJobStore())

        resp = client.post("/api/jobs/master", json=_master_payload())

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "processing"
        _assert_dispatch_token(
            dispatched, "run_async_master_job", store, body["job_id"]
        )

    def test_confirmed_creation_without_a_token_never_dispatches(
        self, dispatched: list[Any]
    ) -> None:
        _use(_TokenlessConfirmedWriteJobStore())

        resp = client.post("/api/jobs/master", json=_master_payload())

        assert resp.status_code == 503
        assert resp.json()["detail"] == PUBLIC_JOB_CREATION_DETAIL
        assert "job_id" not in resp.json()
        assert dispatched == []

    @pytest.mark.parametrize(
        "status",
        [JobCreateStatus.WRITE_FAILED, JobCreateStatus.WRITE_UNKNOWN],
    )
    def test_unconfirmed_creation_never_dispatches(
        self, status: JobCreateStatus, dispatched: list[Any]
    ) -> None:
        store = _use(UnconfirmedJobStore(status))

        resp = client.post("/api/jobs/master", json=_master_payload())

        assert resp.status_code == 503
        assert dispatched == []
        assert store._jobs == {}

    def test_created_local_never_dispatches(self, dispatched: list[Any]) -> None:
        _use(InMemoryJobStore())

        resp = client.post("/api/jobs/master", json=_master_payload())

        assert resp.status_code == 503
        assert dispatched == []


# ── Agent + analysis submit ────────────────────────────────────────────────


class TestAgentSubmitGate:
    def test_confirmed_creation_dispatches(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        store = _use(ConfirmedWriteJobStore())
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/agent/{session_id}", json={"prompt": "más aire"})

        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert store.get(body["job_id"]) is not None
        _assert_dispatch_token(dispatched, "run_agent_job", store, body["job_id"])

    def test_confirmed_creation_without_a_token_never_dispatches(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        _use(_TokenlessConfirmedWriteJobStore())
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/agent/{session_id}", json={"prompt": "más aire"})

        assert resp.status_code == 503
        assert resp.json()["detail"] == PUBLIC_JOB_CREATION_DETAIL
        assert "job_id" not in resp.json()
        assert dispatched == []

    def test_write_failed_never_dispatches(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        store = _use(UnconfirmedJobStore(JobCreateStatus.WRITE_FAILED))
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/agent/{session_id}", json={})

        assert resp.status_code == 503
        assert dispatched == []
        assert store._jobs == {}


class TestAnalyzeSubmitGate:
    def test_confirmed_creation_dispatches(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        store = _use(ConfirmedWriteJobStore())
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/agent/{session_id}/analyze")

        assert resp.status_code == 202, resp.text
        body = resp.json()
        _assert_dispatch_token(dispatched, "run_analyze_job", store, body["job_id"])

    def test_confirmed_creation_without_a_token_never_dispatches(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        _use(_TokenlessConfirmedWriteJobStore())
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/agent/{session_id}/analyze")

        assert resp.status_code == 503
        assert resp.json()["detail"] == PUBLIC_JOB_CREATION_DETAIL
        assert "job_id" not in resp.json()
        assert dispatched == []

    def test_write_unknown_never_dispatches(
        self, tmp_path: Path, dispatched: list[Any]
    ) -> None:
        store = _use(UnconfirmedJobStore(JobCreateStatus.WRITE_UNKNOWN, "timeout"))
        session_id = _register_session(tmp_path)

        resp = client.post(f"/api/jobs/agent/{session_id}/analyze")

        assert resp.status_code == 503
        assert dispatched == []
        assert store.create_calls == 1
        assert store._jobs == {}


# ── Mastering worker (fenced acquisition) ──────────────────────────────────


class TestMasteringWorkerGate:
    def test_an_unconfirmed_defensive_creation_skips_the_chain(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A worker must not spend minutes of DSP on an unpollable job."""
        store = _use(UnconfirmedJobStore(JobCreateStatus.WRITE_UNKNOWN))
        ran: list[str] = []

        def _execute(
            payload: MasterJobPayload,
            *,
            job_id: str,
            token: AuthorityToken,
            authority_lost: Any,
        ) -> Any:
            assert isinstance(token, AuthorityToken)
            ran.append("ran")
            return None

        def _finalize(
            payload: MasterJobPayload,
            result: Any,
            job_id: str,
            *,
            token: AuthorityToken,
            authority_lost: Any,
        ) -> Any:
            assert isinstance(token, AuthorityToken)
            ran.append("finalized")
            return result

        monkeypatch.setattr(dsp_worker, "execute_master_job", _execute)
        monkeypatch.setattr(dsp_worker, "finalize_master_job", _finalize)

        payload = MasterJobPayload(track_id="t1", input_audio_url="https://x/a.wav")
        token = AuthorityToken("master_missing", 1, "op-missing")

        assert (
            dsp_worker._ensure_master_job("master_missing", "t1", token=token) is None
        )
        dsp_worker.run_async_master_job(payload, "master_missing", token=token)

        assert ran == []
        # RB-7 removed the worker-side creation fallback: no row, no retry.
        assert store.get("master_missing") is None
        assert store.create_calls == 0

    def test_a_confirmed_defensive_creation_registers_and_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _use(ConfirmedWriteJobStore())
        creation = store.create(
            "master", job_id="master_known", meta={"track_id": "t1"}
        )
        token = creation.token
        assert token is not None
        seen_tokens: list[AuthorityToken] = []

        def _execute(
            payload: MasterJobPayload,
            *,
            job_id: str,
            token: AuthorityToken,
            authority_lost: Any,
        ) -> Any:
            assert job_id == "master_known"
            assert token == creation.token
            seen_tokens.append(token)
            return object()

        def _finalize(
            payload: MasterJobPayload,
            result: Any,
            job_id: str,
            *,
            token: AuthorityToken,
            authority_lost: Any,
        ) -> Any:
            assert job_id == "master_known"
            assert token == creation.token
            seen_tokens.append(token)
            return result

        monkeypatch.setattr(dsp_worker, "execute_master_job", _execute)
        monkeypatch.setattr(dsp_worker, "finalize_master_job", _finalize)

        payload = MasterJobPayload(track_id="t1", input_audio_url="https://x/a.wav")
        record = dsp_worker._ensure_master_job("master_known", "t1", token=token)

        assert record is not None
        assert store.get("master_known") is not None
        assert record.status is JobStatus.PROCESSING
        dsp_worker.run_async_master_job(payload, "master_known", token=token)
        # Both seams receive the exact token issued by creation, not a rebuilt
        # one from a later read of the row.
        assert seen_tokens == [token, token]


# ── Separation service gate ────────────────────────────────────────────────


class TestSeparateServiceGate:
    def test_confirmed_creation_enqueues_the_worker(self) -> None:
        store = _use(ConfirmedWriteJobStore())
        tasks = _Tasks()

        outcome = separate_jobs.submit_separate_job(
            user_id="user-a",
            project_id="p1",
            asset_id="a1",
            media_hash=None,
            background_tasks=tasks,
        )

        assert outcome.job_id is not None
        assert outcome.status == "processing"
        assert outcome.creation is not None
        assert outcome.creation.status is JobCreateStatus.WRITE_CONFIRMED
        assert [fn for fn, _a, _k in tasks.calls] == [separate_jobs.run_separate_job]
        token = tasks.calls[0][2]["token"]
        assert isinstance(token, AuthorityToken)
        record = store.get(outcome.job_id)
        assert record is not None
        assert token == AuthorityToken.from_record(record)

    def test_confirmed_creation_without_a_token_never_dispatches(self) -> None:
        _use(_TokenlessConfirmedWriteJobStore())
        tasks = _Tasks()

        outcome = separate_jobs.submit_separate_job(
            user_id="user-a",
            project_id="p1",
            asset_id="a1",
            media_hash=None,
            background_tasks=tasks,
        )

        assert outcome.reused is False
        assert outcome.job_id is None
        assert outcome.creation is not None
        assert outcome.creation.status is JobCreateStatus.WRITE_CONFIRMED
        assert tasks.calls == []

    @pytest.mark.parametrize(
        "status",
        [
            JobCreateStatus.WRITE_FAILED,
            JobCreateStatus.WRITE_UNKNOWN,
            JobCreateStatus.CREATED_LOCAL,
        ],
    )
    def test_unconfirmed_creation_does_not_dispatch_nor_expose_a_job_id(
        self, status: JobCreateStatus
    ) -> None:
        store = (
            InMemoryJobStore()
            if status is JobCreateStatus.CREATED_LOCAL
            else UnconfirmedJobStore(status)
        )
        _use(store)
        tasks = _Tasks()

        outcome = separate_jobs.submit_separate_job(
            user_id="user-a",
            project_id="p1",
            asset_id="a1",
            media_hash=None,
            background_tasks=tasks,
        )

        assert outcome.reused is False
        # A locally generated id must never look like a pollable job.
        assert outcome.job_id is None
        assert outcome.creation is not None
        assert outcome.creation.status is status
        assert tasks.calls == []


# ── S1: superficie pública de errores (P0-3.4.6) ──────────────────────────


#: A store error shaped like a real PostgREST rejection. Every fragment below
#: would identify infrastructure, a table or a credential host if it reached a
#: response.
_LEAKY_ERROR = (
    "APIError: {'message': 'relation \"dsp_jobs\" does not exist', "
    "'code': '42P01', 'details': None, "
    "'hint': 'https://xyzcompany.supabase.co/rest/v1'}"
)

_LEAK_FRAGMENTS = (
    "dsp_jobs",
    "supabase.co",
    "42P01",
    "relation",
    "APIError",
    "insert rejected",
    "timeout",
)


class TestPublicErrorSurface:
    """The fail-close 503 is generic; the diagnostic stays in the server log."""

    @staticmethod
    def _assert_generic(resp: Any) -> None:
        assert resp.status_code == 503, resp.text
        assert resp.json()["detail"] == PUBLIC_JOB_CREATION_DETAIL
        # Nothing internal may survive anywhere in the response body.
        for fragment in _LEAK_FRAGMENTS:
            assert fragment not in resp.text
        assert "job_id" not in resp.json()

    @staticmethod
    def _error_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
        return [
            record
            for record in caplog.records
            if record.name == "audiomind.api.errors" and record.levelno == logging.ERROR
        ]

    def test_mix_write_failed_hides_the_store_error(
        self,
        tmp_path: Path,
        dispatched: list[Any],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _use(UnconfirmedJobStore(JobCreateStatus.WRITE_FAILED, _LEAKY_ERROR))
        session_id = _register_session(tmp_path)

        with caplog.at_level(logging.ERROR, logger="audiomind.api.errors"):
            resp = client.post(f"/api/jobs/mix/{session_id}", json={})

        self._assert_generic(resp)
        assert dispatched == []
        records = self._error_records(caplog)
        assert len(records) == 1
        message = records[0].getMessage()
        assert "kind=mix" in message
        assert "status=write_failed" in message
        # The diagnostic is preserved internally: that is the whole point.
        assert "dsp_jobs" in message

    @pytest.mark.parametrize(
        "status",
        [JobCreateStatus.WRITE_UNKNOWN, JobCreateStatus.CREATED_LOCAL],
    )
    def test_master_unconfirmed_creation_hides_the_store_error(
        self,
        status: JobCreateStatus,
        dispatched: list[Any],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        store = (
            InMemoryJobStore()
            if status is JobCreateStatus.CREATED_LOCAL
            else UnconfirmedJobStore(status, _LEAKY_ERROR)
        )
        _use(store)

        with caplog.at_level(logging.ERROR, logger="audiomind.api.errors"):
            resp = client.post("/api/jobs/master", json=_master_payload())

        self._assert_generic(resp)
        assert dispatched == []
        records = self._error_records(caplog)
        assert len(records) == 1
        assert "kind=master" in records[0].getMessage()

    def test_agent_creation_failure_is_generic(
        self,
        tmp_path: Path,
        dispatched: list[Any],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _use(UnconfirmedJobStore(JobCreateStatus.WRITE_FAILED, _LEAKY_ERROR))
        session_id = _register_session(tmp_path)

        with caplog.at_level(logging.ERROR, logger="audiomind.api.errors"):
            resp = client.post(f"/api/jobs/agent/{session_id}", json={})

        self._assert_generic(resp)
        assert dispatched == []
        assert "kind=agent" in self._error_records(caplog)[0].getMessage()

    def test_analyze_creation_failure_is_generic(
        self,
        tmp_path: Path,
        dispatched: list[Any],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _use(UnconfirmedJobStore(JobCreateStatus.WRITE_UNKNOWN, _LEAKY_ERROR))
        session_id = _register_session(tmp_path)

        with caplog.at_level(logging.ERROR, logger="audiomind.api.errors"):
            resp = client.post(f"/api/jobs/agent/{session_id}/analyze")

        self._assert_generic(resp)
        assert dispatched == []
        assert "kind=agent_analyze" in self._error_records(caplog)[0].getMessage()

    def test_unknown_status_without_a_result_is_still_generic(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A submit path that produced no typed outcome answers the same."""
        with caplog.at_level(logging.ERROR, logger="audiomind.api.errors"):
            exc = job_creation_unavailable(None, kind="separate")

        assert exc.status_code == 503
        assert exc.detail == PUBLIC_JOB_CREATION_DETAIL
        records = self._error_records(caplog)
        assert len(records) == 1
        assert "status=missing" in records[0].getMessage()
