"""Fail-close contract for job creation outcomes (P0-3.4.4).

Covers the typed ``JobCreateResult`` contract that ``JobStore.create`` now
returns:

1. INSERT confirmed with a materialisable row -> ``WRITE_CONFIRMED``.
2. INSERT rejected -> ``WRITE_FAILED``.
3. Transport exception -> ``WRITE_FAILED``.
4. Timeout -> ``WRITE_UNKNOWN``.
5. Empty acknowledged response -> ``WRITE_UNKNOWN``.
6. Malformed response -> ``WRITE_UNKNOWN``.
7. Row not materialisable -> ``WRITE_UNKNOWN``.
8. ``InMemoryJobStore`` -> ``CREATED_LOCAL``.
9. ``job_id`` preservation on ambiguous/failed results.
10. Safe error propagation.

The Supabase client is faked at the table/insert/execute boundary; no real
infrastructure, credentials or network access are involved.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from audiomind.services.job_store import (
    InMemoryJobStore,
    JobCreateResult,
    JobCreateStatus,
    JobStatus,
    SupabaseJobStore,
)


class _FakeInsert:
    def __init__(self, data: Any) -> None:
        self._data = data

    def execute(self) -> Any:
        if isinstance(self._data, BaseException):
            raise self._data
        return SimpleNamespace(data=self._data)


class _FakeTable:
    def __init__(self, data: Any) -> None:
        self._data = data

    def insert(self, _payload: dict[str, Any]) -> _FakeInsert:
        return _FakeInsert(self._data)


class _FakeClient:
    def __init__(self, data: Any) -> None:
        self._data = data

    def table(self, _name: str) -> _FakeTable:
        return _FakeTable(self._data)


def _stored_row(
    *, job_id: str = "job_abc123def456", kind: str = "master"
) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "job_id": job_id,
        "kind": kind,
        "status": JobStatus.PROCESSING.value,
        "progress": 0,
        "stage": None,
        "session_id": None,
        "meta": {"track_id": "t1"},
        "result": {},
        "error": None,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
        "lease_expires_at": (now + timedelta(seconds=30)).isoformat(),
    }


class TestSupabaseCreateWriteConfirmed:
    def test_confirmed_insert_returns_write_confirmed(self) -> None:
        store = SupabaseJobStore(_FakeClient([_stored_row()]))
        result: JobCreateResult = store.create("master", meta={"track_id": "t1"})

        assert result.status is JobCreateStatus.WRITE_CONFIRMED
        assert result.error is None
        assert result.record is not None
        assert result.record.job_id == "job_abc123def456"
        assert result.record.kind == "master"
        assert result.record.status is JobStatus.PROCESSING

    def test_confirmed_insert_preserves_explicit_job_id(self) -> None:
        store = SupabaseJobStore(_FakeClient([_stored_row(job_id="job_fixed000001", kind="mix")]))
        result = store.create("mix", session_id="s1", job_id="job_fixed000001")

        assert result.status is JobCreateStatus.WRITE_CONFIRMED
        assert result.record is not None
        assert result.record.job_id == "job_fixed000001"
        assert result.record.kind == "mix"


class TestSupabaseCreateWriteFailed:
    def test_rejected_insert_fails_closed(self) -> None:
        store = SupabaseJobStore(_FakeClient(RuntimeError("duplicate key value")))
        result = store.create("master", meta={"track_id": "t1"})

        assert result.status is JobCreateStatus.WRITE_FAILED
        assert result.error is not None
        assert "RuntimeError" in result.error
        assert "duplicate key value" in result.error
        # The local record is context only; it must never read as success.
        assert result.record is not None
        assert result.record.job_id

    def test_transport_exception_fails_closed(self) -> None:
        store = SupabaseJobStore(_FakeClient(RuntimeError("connection refused")))
        result = store.create("mix", session_id="s1")

        assert result.status is JobCreateStatus.WRITE_FAILED
        assert result.error is not None
        assert result.record is not None


class TestSupabaseCreateWriteUnknown:
    def test_timeout_is_unknown_not_failed(self) -> None:
        store = SupabaseJobStore(_FakeClient(TimeoutError("timed out")))
        result = store.create("agent", session_id="s1")

        assert result.status is JobCreateStatus.WRITE_UNKNOWN
        assert result.error is not None
        assert "TimeoutError" in result.error

    def test_empty_acknowledged_response_is_unknown(self) -> None:
        store = SupabaseJobStore(_FakeClient(SimpleNamespace(data=None)))
        result = store.create("agent", session_id="s1")

        assert result.status is JobCreateStatus.WRITE_UNKNOWN
        assert result.error is not None
        assert "no row could be materialised" in result.error
        assert result.record is not None

    def test_malformed_response_is_unknown(self) -> None:
        store = SupabaseJobStore(_FakeClient(SimpleNamespace(data="garbage")))
        result = store.create("agent", session_id="s1")

        assert result.status is JobCreateStatus.WRITE_UNKNOWN
        assert result.error is not None

    def test_unmaterialisable_row_is_unknown(self) -> None:
        store = SupabaseJobStore(_FakeClient([{"not_a_job_row": True}]))
        result = store.create("agent", session_id="s1")

        assert result.status is JobCreateStatus.WRITE_UNKNOWN
        assert result.error is not None


class TestJobIdPreservation:
    def test_ambiguous_failure_keeps_the_same_job_id(self) -> None:
        store = SupabaseJobStore(_FakeClient(RuntimeError("boom")))
        result = store.create("agent", session_id="s1", job_id="job_fixed000001")

        assert result.status is JobCreateStatus.WRITE_FAILED
        assert result.record is not None
        assert result.record.job_id == "job_fixed000001"

    def test_unknown_result_keeps_the_same_job_id(self) -> None:
        store = SupabaseJobStore(_FakeClient(SimpleNamespace(data=None)))
        result = store.create("agent", session_id="s1", job_id="job_fixed000002")

        assert result.status is JobCreateStatus.WRITE_UNKNOWN
        assert result.record is not None
        assert result.record.job_id == "job_fixed000002"


class TestInMemoryCreate:
    def test_create_is_local_and_stored(self) -> None:
        store = InMemoryJobStore()
        result = store.create("mix", session_id="s1")

        assert result.status is JobCreateStatus.CREATED_LOCAL
        assert result.error is None
        assert result.record is not None
        assert result.record.job_id.startswith("mix_")
        assert store.get(result.record.job_id) is not None
        assert store.get(result.record.job_id).status is JobStatus.PROCESSING


def test_job_create_result_defaults_to_created_local() -> None:
    result = JobCreateResult()

    assert result.status is JobCreateStatus.CREATED_LOCAL
    assert result.record is None
    assert result.error is None
