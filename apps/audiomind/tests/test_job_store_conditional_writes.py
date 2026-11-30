"""E1: conditional job writes (Block 2).

Every write to a job row must name the state it expects. ``update`` and
``heartbeat`` apply only while the job is still live: ``processing`` with a
lease that has not expired. Anything else is REJECTED and changes nothing.
An infrastructure failure is ERROR, never SUCCESS, and never hands back the
previous record as if it had been written.

The ``SupabaseJobStore`` cases run against ``_FakePostgrest``, an in-process
fake that evaluates the filters the store sends. They prove the store sends
the right predicates and reads the outcome correctly. They do NOT prove real
PostgREST/Postgres semantics (row locking, READ COMMITTED re-evaluation);
that needs an integration test against a real database.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from audiomind.services import (
    agent_jobs,
    dsp_worker,
    job_store,
    mix_jobs,
    project_jobs,
    separate_jobs,
)
from audiomind.services.job_store import (
    AuthorityToken,
    InMemoryJobStore,
    JobStatus,
    SupabaseJobStore,
    is_stale,
    set_job_store,
)

SUCCESS = "success"
REJECTED = "rejected"
ERROR = "error"


def _status_of(outcome: Any) -> Any:
    """The outcome's status, or a marker when the store returned no outcome."""
    return getattr(outcome, "status", f"<no outcome: {outcome!r}>")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _token(store: Any, job_id: str) -> AuthorityToken:
    """Build a test token; reads are never authority in production code."""
    record = store.get(job_id)
    if record is not None:
        return AuthorityToken.from_record(record)
    return AuthorityToken(job_id, 1, "00000000-0000-0000-0000-000000000000")


# --------------------------------------------------------------------------
# Fake PostgREST: evaluates eq / or_(is.null, gt) filters atomically.
# --------------------------------------------------------------------------


class _FakeDb:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.update_filters: list[list[tuple[Any, ...]]] = []
        self.select_error: Exception | None = None
        self.update_error: Exception | None = None
        self.update_response: Any = None
        #: Runs after the store read the row and before the write applies.
        self.before_update: Any = None


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _matches(row: dict[str, Any], filters: list[tuple[Any, ...]]) -> bool:
    for flt in filters:
        if flt[0] == "eq":
            _, column, value = flt
            current = row.get(column)
            if (
                column in {"updated_at", "created_at", "lease_expires_at"}
                and isinstance(current, str)
                and isinstance(value, str)
            ):
                try:
                    if _parse_ts(current) != _parse_ts(value):
                        return False
                    continue
                except (ValueError, TypeError):
                    pass
            if str(current) != str(value):
                return False
        elif flt[0] == "or":
            if not any(_clause(row, clause) for clause in flt[1].split(",")):
                return False
        else:  # pragma: no cover - the fake must know every filter used
            raise AssertionError(f"unsupported filter {flt}")
    return True


def _clause(row: dict[str, Any], clause: str) -> bool:
    column, op, value = clause.split(".", 2)
    current = row.get(column)
    if op == "is" and value == "null":
        return current is None
    if op == "gt":
        return current is not None and _parse_ts(current) > _parse_ts(value)
    raise AssertionError(f"unsupported clause {clause}")  # pragma: no cover


class _Query:
    def __init__(self, db: _FakeDb, op: str, payload: Any = None) -> None:
        self._db = db
        self._op = op
        self._payload = payload
        self._filters: list[tuple[Any, ...]] = []

    def select(self, _columns: str) -> _Query:
        return self

    def eq(self, column: str, value: Any) -> _Query:
        self._filters.append(("eq", column, value))
        return self

    def or_(self, expression: str) -> _Query:
        self._filters.append(("or", expression))
        return self

    def limit(self, _n: int) -> _Query:
        return self

    def execute(self) -> Any:
        db = self._db
        if self._op == "insert":
            db.rows[self._payload["job_id"]] = dict(self._payload)
            return _Response([dict(self._payload)])
        if self._op == "select":
            if db.select_error is not None:
                raise db.select_error
            return _Response(
                [dict(r) for r in db.rows.values() if _matches(r, self._filters)]
            )
        # update
        db.update_filters.append(list(self._filters))
        if db.before_update is not None:
            db.before_update()
        if db.update_error is not None:
            raise db.update_error
        if db.update_response is not None:
            return db.update_response
        with db.lock:
            touched = []
            for row in db.rows.values():
                if _matches(row, self._filters):
                    row.update(self._payload)
                    touched.append(dict(row))
            return _Response(touched)


class _Response:
    def __init__(self, data: Any) -> None:
        self.data = data


class _Table:
    def __init__(self, db: _FakeDb) -> None:
        self._db = db

    def select(self, columns: str) -> _Query:
        return _Query(self._db, "select").select(columns)

    def insert(self, payload: dict[str, Any]) -> _Query:
        return _Query(self._db, "insert", payload)

    def update(self, patch: dict[str, Any]) -> _Query:
        return _Query(self._db, "update", patch)


class _FakeClient:
    def __init__(self, db: _FakeDb) -> None:
        self.db = db

    def table(self, _name: str) -> _Table:
        return _Table(self.db)


# --------------------------------------------------------------------------
# Backend harness: one set of store tests, both implementations.
# --------------------------------------------------------------------------


class _Harness:
    def __init__(self, kind: str) -> None:
        self.kind = kind
        if kind == "memory":
            self.store: Any = InMemoryJobStore()
            self.db = None
        else:
            self.db = _FakeDb()
            self.store = SupabaseJobStore(_FakeClient(self.db))

    def new_job(self) -> str:
        created = self.store.create("mix", meta={"user_id": "u1"})
        assert created.record is not None
        return created.record.job_id

    def force(self, job_id: str, **fields: Any) -> None:
        """Set raw row state behind the store's back."""
        if self.db is None:
            record = self.store._jobs[job_id]
            for key, value in fields.items():
                setattr(record, key, value)
            return
        row = self.db.rows[job_id]
        for key, value in fields.items():
            if isinstance(value, datetime):
                value = _iso(value)
            elif isinstance(value, JobStatus):
                value = value.value
            row[key] = value

    def read(self, job_id: str) -> Any:
        return self.store.get(job_id)


@pytest.fixture(params=["memory", "supabase"])
def harness(request: pytest.FixtureRequest) -> _Harness:
    return _Harness(request.param)


def _expired() -> datetime:
    return datetime.now(UTC) - timedelta(seconds=30)


# --------------------------------------------------------------------------
# 1-2. Terminal states never go back to processing.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("terminal", [JobStatus.COMPLETED, JobStatus.ERROR])
class TestTerminalStatesAreFinal:
    def test_terminal_job_does_not_return_to_processing(
        self, harness: _Harness, terminal: JobStatus
    ) -> None:
        job_id = harness.new_job()
        harness.force(job_id, status=terminal, lease_expires_at=None, result={"k": 1})

        outcome = harness.store.update(
            job_id,
            token=_token(harness.store, job_id),
            status=JobStatus.PROCESSING,
            progress=5,
        )

        assert _status_of(outcome) == REJECTED
        record = harness.read(job_id)
        assert record.status == terminal
        assert record.progress != 5
        assert record.lease_expires_at is None

    def test_terminal_job_result_is_not_overwritten(
        self, harness: _Harness, terminal: JobStatus
    ) -> None:
        job_id = harness.new_job()
        harness.force(job_id, status=terminal, lease_expires_at=None, result={"k": 1})

        other = (
            JobStatus.ERROR if terminal is JobStatus.COMPLETED else JobStatus.COMPLETED
        )
        outcome = harness.store.update(
            job_id, token=_token(harness.store, job_id), status=other, result={"k": 2}
        )

        assert _status_of(outcome) == REJECTED
        record = harness.read(job_id)
        assert record.status == terminal
        assert record.result == {"k": 1}


# --------------------------------------------------------------------------
# 3-4. Heartbeat never revives a stale job nor touches a terminal one.
# --------------------------------------------------------------------------


class TestHeartbeat:
    def test_heartbeat_does_not_revive_a_stale_job(self, harness: _Harness) -> None:
        job_id = harness.new_job()
        harness.force(job_id, lease_expires_at=_expired())
        assert is_stale(harness.read(job_id))

        outcome = harness.store.heartbeat(job_id, token=_token(harness.store, job_id))

        assert _status_of(outcome) == REJECTED
        assert is_stale(harness.read(job_id))

    @pytest.mark.parametrize("terminal", [JobStatus.COMPLETED, JobStatus.ERROR])
    def test_heartbeat_does_not_alter_a_terminal_job(
        self, harness: _Harness, terminal: JobStatus
    ) -> None:
        job_id = harness.new_job()
        harness.force(job_id, status=terminal, lease_expires_at=None)
        before = harness.read(job_id)

        outcome = harness.store.heartbeat(job_id, token=_token(harness.store, job_id))

        assert _status_of(outcome) == REJECTED
        after = harness.read(job_id)
        assert after.status == terminal
        assert after.lease_expires_at is None
        assert after.updated_at == before.updated_at

    def test_heartbeat_on_a_live_job_extends_the_lease(self, harness: _Harness) -> None:
        job_id = harness.new_job()
        soon = datetime.now(UTC) + timedelta(seconds=5)
        harness.force(job_id, lease_expires_at=soon)

        outcome = harness.store.heartbeat(job_id, token=_token(harness.store, job_id))

        assert _status_of(outcome) == SUCCESS
        assert harness.read(job_id).lease_expires_at > soon

    def test_heartbeat_on_a_missing_job_is_rejected(self, harness: _Harness) -> None:
        assert (
            _status_of(
                harness.store.heartbeat(
                    "mix_missing", token=_token(harness.store, "mix_missing")
                )
            )
            == REJECTED
        )


# --------------------------------------------------------------------------
# 5. Zero rows affected is REJECTED.
# --------------------------------------------------------------------------


class TestZeroRowsIsRejected:
    def test_update_of_a_missing_job_is_rejected(self, harness: _Harness) -> None:
        outcome = harness.store.update(
            "mix_missing", token=_token(harness.store, "mix_missing"), progress=10
        )
        assert _status_of(outcome) == REJECTED
        assert getattr(outcome, "record", None) is None

    def test_update_of_a_stale_job_is_rejected(self, harness: _Harness) -> None:
        job_id = harness.new_job()
        harness.force(job_id, lease_expires_at=_expired())

        outcome = harness.store.update(
            job_id, token=_token(harness.store, job_id), status=JobStatus.COMPLETED
        )

        assert _status_of(outcome) == REJECTED
        record = harness.read(job_id)
        assert record.status == JobStatus.PROCESSING
        assert is_stale(record)

    def test_lost_race_between_read_and_write_is_rejected(self) -> None:
        """The row was live when read, then finished by someone else."""
        h = _Harness("supabase")
        job_id = h.new_job()
        assert h.db is not None

        def finish_first() -> None:
            h.db.rows[job_id]["status"] = "completed"
            h.db.rows[job_id]["lease_expires_at"] = None
            h.db.before_update = None

        h.db.before_update = finish_first
        outcome = h.store.update(
            job_id, token=_token(h.store, job_id), status=JobStatus.ERROR, error="late"
        )

        assert _status_of(outcome) == REJECTED
        assert h.db.rows[job_id]["status"] == "completed"
        assert h.db.rows[job_id]["error"] is None

    def test_write_carries_the_expected_state_predicate(self) -> None:
        h = _Harness("supabase")
        job_id = h.new_job()
        assert h.db is not None

        h.store.update(job_id, token=_token(h.store, job_id), progress=20)
        h.store.heartbeat(job_id, token=_token(h.store, job_id))

        assert len(h.db.update_filters) >= 2
        for filters in h.db.update_filters:
            assert ("eq", "job_id", job_id) in filters
            assert ("eq", "status", "processing") in filters
            assert any(f[0] == "eq" and f[1] == "authority_generation" for f in filters)
            assert any(f[0] == "eq" and f[1] == "operation_id" for f in filters)
            lease = [f for f in filters if f[0] == "or"]
            assert len(lease) == 1
            assert lease[0][1].startswith(
                "lease_expires_at.is.null,lease_expires_at.gt."
            )


# --------------------------------------------------------------------------
# 6-7. Infrastructure failures are ERROR and never return the old record.
# --------------------------------------------------------------------------


class TestFailuresAreErrors:
    @pytest.mark.parametrize(
        "exc", [RuntimeError("connection reset"), TimeoutError("t")]
    )
    def test_write_exception_is_error_not_success(self, exc: Exception) -> None:
        h = _Harness("supabase")
        job_id = h.new_job()
        assert h.db is not None
        h.db.update_error = exc

        outcome = h.store.update(
            job_id,
            token=_token(h.store, job_id),
            status=JobStatus.COMPLETED,
            result={"k": 1},
        )

        assert _status_of(outcome) == ERROR
        assert getattr(outcome, "record", "missing") is None

    def test_failed_write_does_not_return_the_previous_record(self) -> None:
        h = _Harness("supabase")
        job_id = h.new_job()
        assert h.db is not None
        h.db.update_error = RuntimeError("boom")

        outcome = h.store.update(job_id, token=_token(h.store, job_id), progress=40)

        assert not isinstance(outcome, job_store.JobRecord)
        assert getattr(outcome, "record", "missing") is None
        assert getattr(outcome, "reason", None)

    def test_read_failure_is_error_not_rejected(self) -> None:
        """A failed read is not proof the job is gone."""
        h = _Harness("supabase")
        job_id = h.new_job()
        assert h.db is not None
        h.db.select_error = RuntimeError("PGRST timeout")

        outcome = h.store.update(job_id, token=_token(h.store, job_id), progress=40)

        assert _status_of(outcome) == ERROR
        assert h.db.update_filters == []

    def test_unreadable_write_response_is_error(self) -> None:
        h = _Harness("supabase")
        job_id = h.new_job()
        assert h.db is not None
        h.db.update_response = _Response(None)

        assert (
            _status_of(
                h.store.update(job_id, token=_token(h.store, job_id), progress=40)
            )
            == ERROR
        )

    def test_heartbeat_exception_is_error(self) -> None:
        h = _Harness("supabase")
        job_id = h.new_job()
        assert h.db is not None
        h.db.update_error = RuntimeError("boom")

        assert (
            _status_of(h.store.heartbeat(job_id, token=_token(h.store, job_id)))
            == ERROR
        )


# --------------------------------------------------------------------------
# 8. Concurrent terminal writes: exactly one wins.
# --------------------------------------------------------------------------


class TestConcurrentTerminalWrites:
    def _race(self, store: Any, job_id: str, before_write: Any = None) -> list[Any]:
        outcomes: list[Any] = [None, None]
        start = threading.Barrier(2)

        def worker(i: int, status: JobStatus) -> None:
            start.wait()
            outcomes[i] = store.update(
                job_id,
                token=_token(store, job_id),
                status=status,
                result={"by": status.value},
            )

        threads = [
            threading.Thread(target=worker, args=(0, JobStatus.COMPLETED)),
            threading.Thread(target=worker, args=(1, JobStatus.ERROR)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        return outcomes

    def test_supabase_both_read_live_then_only_one_write_applies(self) -> None:
        h = _Harness("supabase")
        job_id = h.new_job()
        assert h.db is not None
        both_read = threading.Barrier(2)
        h.db.before_update = lambda: both_read.wait(timeout=10)

        outcomes = self._race(h.store, job_id)

        statuses = sorted(str(_status_of(o)) for o in outcomes)
        assert statuses == [REJECTED, SUCCESS]
        winner = next(o for o in outcomes if _status_of(o) == SUCCESS)
        row = h.db.rows[job_id]
        assert row["status"] == winner.record.status.value
        assert row["result"] == {"by": row["status"]}

    def test_memory_only_one_terminal_write_applies(self) -> None:
        h = _Harness("memory")
        job_id = h.new_job()

        outcomes = self._race(h.store, job_id)

        statuses = sorted(str(_status_of(o)) for o in outcomes)
        assert statuses == [REJECTED, SUCCESS]
        record = h.read(job_id)
        assert record.result == {"by": record.status.value}


# --------------------------------------------------------------------------
# 10. Legitimate behaviour keeps working.
# --------------------------------------------------------------------------


class TestLegitimateWrites:
    def test_live_update_succeeds_and_returns_the_stored_record(
        self, harness: _Harness
    ) -> None:
        job_id = harness.new_job()

        outcome = harness.store.update(
            job_id,
            token=_token(harness.store, job_id),
            progress=150,
            stage="mix",
            meta={"h": "x"},
        )

        assert _status_of(outcome) == SUCCESS
        assert outcome.record.progress == 100
        assert outcome.record.stage == "mix"
        assert outcome.record.meta == {"user_id": "u1", "h": "x"}
        assert harness.read(job_id).meta == {"user_id": "u1", "h": "x"}

    def test_terminal_write_on_a_live_job_succeeds_and_clears_the_lease(
        self, harness: _Harness
    ) -> None:
        job_id = harness.new_job()

        outcome = harness.store.update(
            job_id,
            token=_token(harness.store, job_id),
            status=JobStatus.COMPLETED,
            progress=100,
            result={"url": "u"},
        )

        assert _status_of(outcome) == SUCCESS
        record = harness.read(job_id)
        assert record.status == JobStatus.COMPLETED
        assert record.result == {"url": "u"}
        assert record.lease_expires_at is None

    def test_legacy_live_row_without_lease_still_accepts_writes(
        self, harness: _Harness
    ) -> None:
        """``is_stale`` treats a null lease as live; the write predicate agrees."""
        job_id = harness.new_job()
        harness.force(job_id, lease_expires_at=None)
        assert not is_stale(harness.read(job_id))

        assert (
            _status_of(
                harness.store.update(
                    job_id, token=_token(harness.store, job_id), progress=30
                )
            )
            == SUCCESS
        )


# --------------------------------------------------------------------------
# 9. Callers handle REJECTED and ERROR explicitly.
# --------------------------------------------------------------------------


@pytest.fixture
def memory_store() -> Any:
    store = InMemoryJobStore()
    set_job_store(store)
    yield store
    set_job_store(None)


def _runners() -> list[Any]:
    payload = dsp_worker.MasterJobPayload(track_id="trk-1")
    return [
        pytest.param(
            mix_jobs,
            "_execute",
            lambda j, t: mix_jobs.run_mix_job(
                j, "sess", mix_jobs.MixJobOptions(), token=t
            ),
            id="mix",
        ),
        pytest.param(
            agent_jobs,
            "_execute",
            lambda j, t: agent_jobs.run_agent_job(j, "sess", token=t),
            id="agent",
        ),
        pytest.param(
            agent_jobs,
            "_execute_analyze",
            lambda j, t: agent_jobs.run_analyze_job(j, "sess", token=t),
            id="analyze",
        ),
        pytest.param(
            project_jobs,
            "_execute_mix",
            lambda j, t: project_jobs.run_project_mix_job(j, token=t),
            id="project_mix",
        ),
        pytest.param(
            project_jobs,
            "_execute_master",
            lambda j, t: project_jobs.run_project_master_job(j, token=t),
            id="project_master",
        ),
        pytest.param(
            separate_jobs,
            "_execute",
            lambda j, t: separate_jobs.run_separate_job(j, token=t),
            id="separate",
        ),
        pytest.param(
            dsp_worker,
            "execute_master_job",
            lambda j, t: dsp_worker.run_async_master_job(payload, j, token=t),
            id="master",
        ),
    ]


class TestCallersHandleOutcomes:
    @pytest.mark.parametrize(("module", "execute_name", "run"), _runners())
    @pytest.mark.parametrize("state", ["completed", "error", "stale"])
    def test_runner_does_not_execute_a_job_that_is_no_longer_live(
        self,
        memory_store: InMemoryJobStore,
        monkeypatch: pytest.MonkeyPatch,
        module: Any,
        execute_name: str,
        run: Any,
        state: str,
    ) -> None:
        created = memory_store.create("mix")
        job_id = created.record.job_id  # type: ignore[union-attr]
        token = AuthorityToken.from_record(created.record)  # type: ignore[arg-type]
        record = memory_store._jobs[job_id]
        if state == "stale":
            record.lease_expires_at = _expired()
        else:
            record.status = JobStatus(state)
            record.lease_expires_at = None
            record.result = {"kept": True}
        snapshot = record.model_copy(deep=True)
        calls: list[Any] = []
        monkeypatch.setattr(module, execute_name, lambda *a, **k: calls.append(a))

        run(job_id, token)

        assert calls == []
        after = memory_store._jobs[job_id]
        assert after.status == snapshot.status
        assert after.result == snapshot.result
        assert after.lease_expires_at == snapshot.lease_expires_at

    def test_progress_rejection_aborts_the_run_before_publishing(
        self, memory_store: InMemoryJobStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        created = memory_store.create("mix")
        job_id = created.record.job_id  # type: ignore[union-attr]
        token = AuthorityToken.from_record(created.record)  # type: ignore[arg-type]
        reached: list[bool] = []

        def fake_execute(_job_id: str, _sid: str, _opts: Any, **kw: Any) -> Any:
            memory_store._jobs[job_id].lease_expires_at = _expired()
            kw["progress_cb"](50.0, "mix")
            reached.append(True)  # would upload/publish here
            return {"r2_key": "x"}

        monkeypatch.setattr(mix_jobs, "_execute", fake_execute)
        monkeypatch.setattr(mix_jobs, "_mark_mix_failed", lambda _sid: None)

        mix_jobs.run_mix_job(job_id, "sess", mix_jobs.MixJobOptions(), token=token)

        assert reached == []
        record = memory_store._jobs[job_id]
        assert record.status == JobStatus.PROCESSING
        assert record.result == {}
        assert is_stale(record)

    def test_progress_infrastructure_error_stops_before_publication(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unconfirmed progress write fails closed before publication."""

        class FlakyProgress(InMemoryJobStore):
            def update(self, job_id: str, **kw: Any) -> Any:
                if kw.get("stage") == "mix":
                    return job_store.JobWriteResult(
                        status=job_store.JobWriteStatus.ERROR, reason="network"
                    )
                return super().update(job_id, **kw)

        store = FlakyProgress()
        set_job_store(store)
        try:
            created = store.create("mix")
            job_id = created.record.job_id  # type: ignore[union-attr]
            token = AuthorityToken.from_record(created.record)  # type: ignore[arg-type]
            reached: list[bool] = []

            def fake_execute(_j: str, _s: str, _o: Any, **kw: Any) -> Any:
                kw["progress_cb"](50.0, "mix")
                reached.append(True)
                return {"r2_key": "x"}

            monkeypatch.setattr(mix_jobs, "_execute", fake_execute)
            mix_jobs.run_mix_job(job_id, "sess", mix_jobs.MixJobOptions(), token=token)

            assert reached == []
            assert store._jobs[job_id].status == JobStatus.ERROR
            assert store._jobs[job_id].result == {}
        finally:
            set_job_store(None)

    def test_terminal_write_error_is_logged_not_hidden(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        class FailingTerminal(InMemoryJobStore):
            def update(self, job_id: str, **kw: Any) -> Any:
                if kw.get("status") is not None:
                    return job_store.JobWriteResult(
                        status=job_store.JobWriteStatus.ERROR, reason="network"
                    )
                return super().update(job_id, **kw)

        store = FailingTerminal()
        set_job_store(store)
        try:
            created = store.create("mix")
            job_id = created.record.job_id  # type: ignore[union-attr]
            token = AuthorityToken.from_record(created.record)  # type: ignore[arg-type]
            monkeypatch.setattr(mix_jobs, "_execute", lambda *a, **k: {"r2_key": "x"})
            with caplog.at_level(logging.ERROR):
                mix_jobs.run_mix_job(
                    job_id, "sess", mix_jobs.MixJobOptions(), token=token
                )

            assert store._jobs[job_id].status == JobStatus.PROCESSING
            assert any(
                job_id in r.getMessage() and "not recorded" in r.getMessage()
                for r in caplog.records
                if r.levelno >= logging.ERROR
            )
        finally:
            set_job_store(None)

    @pytest.mark.parametrize(
        "module", [mix_jobs, agent_jobs, project_jobs, separate_jobs, dsp_worker]
    )
    def test_heartbeat_loop_stops_once_rejected(self, module: Any) -> None:
        calls: list[str] = []

        class RejectingStore:
            def heartbeat(self, job_id: str, **kw: Any) -> Any:
                calls.append(job_id)
                return job_store.JobWriteResult(
                    status=job_store.JobWriteStatus.REJECTED, reason="terminal"
                )

        class NeverStops:
            def __init__(self) -> None:
                self.waits = 0

            def wait(self, _timeout: float) -> bool:
                self.waits += 1
                return self.waits > 5

        module._heartbeat_loop(
            RejectingStore(),
            "job_x",
            NeverStops(),
            token=AuthorityToken("job_x", 1, "00000000-0000-0000-0000-000000000000"),
            authority_lost=threading.Event(),
        )

        assert calls == ["job_x"]

    def test_heartbeat_loop_keeps_trying_after_an_infrastructure_error(self) -> None:
        calls: list[str] = []

        class FlakyStore:
            def heartbeat(self, job_id: str, **kw: Any) -> Any:
                calls.append(job_id)
                return job_store.JobWriteResult(
                    status=job_store.JobWriteStatus.ERROR, reason="network"
                )

        class StopsAfterThree:
            def __init__(self) -> None:
                self.waits = 0

            def wait(self, _timeout: float) -> bool:
                self.waits += 1
                return self.waits > 3

        mix_jobs._heartbeat_loop(
            FlakyStore(),
            "job_x",
            StopsAfterThree(),
            token=AuthorityToken("job_x", 1, "00000000-0000-0000-0000-000000000000"),
            authority_lost=threading.Event(),
        )

        assert calls == ["job_x"] * 3
