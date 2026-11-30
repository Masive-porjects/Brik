"""RB-7: stale-worker fencing and transactional master publication.

These tests model PostgREST/RPC behaviour with an in-process fake that applies
the same preconditions and atomic commit boundary as the SQL migration. They
cover real interleavings (takeover between work and finalization, concurrent
takeovers, timeout after commit) and drive the production worker/finalization
entry points, not isolated helpers.

No real Supabase, R2, HTTP or Git operation is performed here.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from audiomind.services import dsp_worker
from audiomind.services.dsp_worker import MasterJobPayload, MasterJobResult
from audiomind.services.job_store import (
    AuthorityToken,
    InMemoryJobStore,
    JobStatus,
    JobWriteStatus,
    SupabaseJobStore,
    finish_job,
)
from audiomind.services.supabase_client import (
    MasterFinalizationStatus,
    finalize_master_record,
    recover_master_finalization,
)

_OWNER = "user-rb7"
_TRACK = "track-rb7"
_LEASE_SECONDS = 900


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


# ---------------------------------------------------------------------------
# Fake RPC/PostgREST boundary. The SQL migration owns these preconditions in
# PostgreSQL; this fake reproduces them so the Python call path is testable.
# ---------------------------------------------------------------------------


class _FenceDb:
    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.masters: dict[str, dict[str, Any]] = {}
        self.outbox: dict[str, dict[str, Any]] = {}
        self.fail_outbox = False
        self.timeout_after_commit = False
        self.rpc_calls: list[tuple[str, dict[str, Any]]] = []
        self.lock = threading.RLock()

    # -- fixtures ---------------------------------------------------------
    def new_job(self) -> dict[str, Any]:
        stamp = _now()
        row = {
            "job_id": f"job_rb7_{uuid.uuid4().hex[:8]}",
            "kind": "master",
            "status": JobStatus.PROCESSING.value,
            "progress": 0,
            "stage": None,
            "session_id": None,
            "meta": {"track_id": _TRACK},
            "result": {},
            "error": None,
            "created_at": _iso(stamp),
            "updated_at": _iso(stamp),
            "lease_expires_at": _iso(stamp + timedelta(seconds=_LEASE_SECONDS)),
            "authority_generation": 1,
            "operation_id": str(uuid.uuid4()),
            "finalized_operation_id": None,
        }
        with self.lock:
            self.jobs[row["job_id"]] = row
        return dict(row)

    def add_pending_master(
        self,
        *,
        job_id: str,
        generation: int,
        operation_id: str,
        master_id: str | None = None,
    ) -> dict[str, Any]:
        row = {
            "id": master_id or str(uuid.uuid4()),
            "track_id": _TRACK,
            "user_id": _OWNER,
            "job_id": job_id,
            "authority_generation": generation,
            "operation_id": operation_id,
            "status": "pending",
            "storage_path": f"{_OWNER}/{_TRACK}/master.wav",
        }
        with self.lock:
            self.masters[row["id"]] = row
        return dict(row)

    def expire_lease(self, job_id: str) -> None:
        with self.lock:
            self.jobs[job_id]["lease_expires_at"] = _iso(_now() - timedelta(seconds=30))

    def copy_job(self, job_id: str) -> dict[str, Any]:
        with self.lock:
            return dict(self.jobs[job_id])

    def copy_master(self, master_id: str) -> dict[str, Any]:
        with self.lock:
            return dict(self.masters[master_id])

    # -- RPCs -------------------------------------------------------------
    def _rpc_takeover(self, params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            job = self.jobs.get(params["p_job_id"])
            if job is None:
                return _rpc_result("rejected", reason="job not found")
            if job["status"] != JobStatus.PROCESSING.value:
                return _rpc_result("rejected", reason="job is terminal")
            lease = job.get("lease_expires_at")
            if lease and _parse(lease) > _now():
                return _rpc_result("rejected", reason="lease still live")
            job["authority_generation"] = int(job["authority_generation"]) + 1
            job["operation_id"] = str(uuid.uuid4())
            job["lease_expires_at"] = _iso(
                _now()
                + timedelta(seconds=params.get("p_lease_seconds", _LEASE_SECONDS))
            )
            job["updated_at"] = _iso(_now())
            return _rpc_result("success", job=dict(job))

    def _rpc_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            job = self.jobs.get(params["p_job_id"])
            if job is None:
                return _rpc_result("rejected", reason="job not found")
            if job["status"] != JobStatus.PROCESSING.value:
                return _rpc_result("rejected", reason="job is terminal")
            job["status"] = JobStatus.ERROR.value
            job["error"] = params.get("p_reason") or "cancelled"
            job["authority_generation"] = int(job["authority_generation"]) + 1
            job["lease_expires_at"] = None
            job["updated_at"] = _iso(_now())
            return _rpc_result("success", job=dict(job))

    def _rpc_finalize(self, params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            status = params["p_status"]
            if status not in {"completed", "error"}:
                return _rpc_result("rejected", reason="invalid status")
            job = dict(self.jobs.get(params["p_job_id"], {}))
            if not job:
                return _rpc_result("rejected", reason="job not found")
            operation_id = params["p_operation_id"]
            if job.get("finalized_operation_id") == operation_id:
                existing_outbox = self.outbox.get(operation_id, {})
                if (
                    not existing_outbox
                    or existing_outbox.get("master_id") != params["p_master_id"]
                ):
                    return _rpc_result("rejected", reason="outbox mismatch")
                return _rpc_result(
                    "already_finalized",
                    job=job,
                    master=self.masters.get(params["p_master_id"], {}),
                    outbox=existing_outbox,
                )
            if job.get("status") != JobStatus.PROCESSING.value:
                return _rpc_result("rejected", reason="job is terminal")
            if int(job.get("authority_generation", 0)) != int(
                params["p_authority_generation"]
            ):
                return _rpc_result("rejected", reason="stale generation")
            if job.get("operation_id") != operation_id:
                return _rpc_result("rejected", reason="operation mismatch")
            lease = job.get("lease_expires_at")
            if not lease or _parse(lease) <= _now():
                return _rpc_result("rejected", reason="lease expired")

            master = dict(self.masters.get(params["p_master_id"], {}))
            if not master:
                return _rpc_result("rejected", reason="master not found")
            if (
                master.get("job_id") != params["p_job_id"]
                or master.get("authority_generation")
                != params["p_authority_generation"]
                or master.get("operation_id") != operation_id
                or master.get("user_id") != params["p_user_id"]
                or master.get("track_id") != params["p_track_id"]
                or master.get("status") != "pending"
            ):
                return _rpc_result("rejected", reason="master does not match job")

            final_job = dict(job)
            final_job.update(
                status=status,
                progress=100 if status == "completed" else job["progress"],
                result=params.get("p_result") or {},
                error=params.get("p_error"),
                lease_expires_at=None,
                finalized_operation_id=operation_id,
                updated_at=_iso(_now()),
            )
            final_master = dict(master)
            if status == "completed":
                final_master["status"] = "completed"
                final_master["published_at"] = _iso(_now())
            outbox_row = {
                "operation_id": operation_id,
                "job_id": params["p_job_id"],
                "master_id": params["p_master_id"],
                "user_id": params["p_user_id"],
                "track_id": params["p_track_id"],
                "event_type": (
                    "master_job_completed"
                    if status == "completed"
                    else "master_job_failed"
                ),
                "payload": params.get("p_result") or {},
            }
            if self.fail_outbox:
                raise RuntimeError("outbox insert failed")

            # One commit boundary: job, master and outbox become visible together.
            self.jobs[params["p_job_id"]] = final_job
            self.masters[params["p_master_id"]] = final_master
            self.outbox[operation_id] = outbox_row

            if self.timeout_after_commit:
                self.timeout_after_commit = False
                raise TimeoutError("rpc timeout after commit")
            return _rpc_result(
                "success", job=final_job, master=final_master, outbox=outbox_row
            )

    def _rpc_get_finalization(self, params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            job = self.jobs.get(params["p_job_id"])
            if job is None:
                return _rpc_result("rejected", reason="job not found")
            if job.get("finalized_operation_id") != params["p_operation_id"]:
                if job.get("status") == JobStatus.PROCESSING.value:
                    return _rpc_result("pending", job=dict(job))
                return _rpc_result(
                    "rejected", reason="job finalized by another operation"
                )
            outbox = self.outbox.get(params["p_operation_id"])
            if outbox is None:
                return _rpc_result("rejected", reason="outbox row missing")
            return _rpc_result(
                "success",
                job=dict(job),
                master=self.masters.get(params["p_master_id"], {}),
                outbox=dict(outbox),
            )

    def _rpc_get_finalization_fenced(self, params: dict[str, Any]) -> dict[str, Any]:
        """Fenced read-only recovery: validates the full identity tuple."""
        with self.lock:
            job = self.jobs.get(params["p_job_id"])
            if job is None:
                return _rpc_result("rejected", reason="job not found")
            if int(job.get("authority_generation", 0)) != int(
                params["p_authority_generation"]
            ):
                return _rpc_result("rejected", reason="stale generation")
            if job.get("operation_id") != params["p_operation_id"]:
                return _rpc_result("rejected", reason="operation mismatch")
            outbox = self.outbox.get(params["p_operation_id"])
            if outbox is None:
                if job.get("status") == JobStatus.PROCESSING.value:
                    return _rpc_result("pending", job=dict(job))
                return _rpc_result("rejected", reason="outbox row missing")
            if (
                outbox.get("master_id") != params["p_master_id"]
                or outbox.get("user_id") != params["p_user_id"]
                or outbox.get("track_id") != params["p_track_id"]
            ):
                return _rpc_result("rejected", reason="finalization identity mismatch")
            return _rpc_result(
                "success",
                job=dict(job),
                master=self.masters.get(params["p_master_id"], {}),
                outbox=dict(outbox),
            )

    def dispatch(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        self.rpc_calls.append((name, dict(params)))
        handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "rb7_takeover_job": self._rpc_takeover,
            "rb7_cancel_job": self._rpc_cancel,
            "rb7_finalize_master": self._rpc_finalize,
            "rb7_get_finalization": self._rpc_get_finalization,
            "rb7_get_finalization_fenced": self._rpc_get_finalization_fenced,
        }
        if name not in handlers:
            raise AssertionError(f"unexpected rpc {name}")
        return handlers[name](params)

    # -- PostgREST surface used by SupabaseJobStore -----------------------
    def table(self, name: str) -> _Table:
        return _Table(self, name)

    def client(self) -> _Client:
        return _Client(self)


def _rpc_result(status: str, **extra: Any) -> dict[str, Any]:
    return {"status": status, **extra}


class _Response:
    def __init__(self, data: Any) -> None:
        self.data = data


class _RpcCall:
    def __init__(self, invoke: Callable[[], dict[str, Any]]) -> None:
        self._invoke = invoke

    def execute(self) -> _Response:
        return _Response(self._invoke())


class _Query:
    def __init__(
        self, db: _FenceDb, table: str, op: str, payload: dict[str, Any] | None = None
    ) -> None:
        self._db = db
        self._table = table
        self._op = op
        self._payload = payload or {}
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

    def execute(self) -> _Response:
        with self._db.lock:
            rows = self._store()
            if self._op == "insert":
                key = "job_id" if self._table == "dsp_jobs" else "id"
                rows[self._payload[key]] = dict(self._payload)
                return _Response([dict(self._payload)])
            if self._op == "select":
                return _Response(
                    [dict(row) for row in rows.values() if _matches(row, self._filters)]
                )
            touched = []
            for row in list(rows.values()):
                if _matches(row, self._filters):
                    row.update(self._payload)
                    touched.append(dict(row))
            return _Response(touched)

    def _store(self) -> dict[str, dict[str, Any]]:
        if self._table == "dsp_jobs":
            return self._db.jobs
        if self._table == "masters":
            return self._db.masters
        if self._table == "track_events":
            return self._db.outbox  # never asserted; keeps legacy logging harmless
        raise AssertionError(f"unexpected table {self._table}")


class _Table:
    def __init__(self, db: _FenceDb, name: str) -> None:
        self._db = db
        self._name = name

    def select(self, columns: str) -> _Query:
        return _Query(self._db, self._name, "select").select(columns)

    def insert(self, payload: dict[str, Any]) -> _Query:
        return _Query(self._db, self._name, "insert", payload)

    def update(self, payload: dict[str, Any]) -> _Query:
        return _Query(self._db, self._name, "update", payload)


class _Client:
    def __init__(self, db: _FenceDb) -> None:
        self._db = db

    def table(self, name: str) -> _Table:
        return self._db.table(name)

    def rpc(self, name: str, params: dict[str, Any]) -> _RpcCall:
        return _RpcCall(lambda: self._db.dispatch(name, params))


def _matches(row: dict[str, Any], filters: list[tuple[Any, ...]]) -> bool:
    for flt in filters:
        if flt[0] == "eq":
            if str(row.get(flt[1])) != str(flt[2]):
                return False
        elif flt[0] == "or":
            if not any(_clause(row, part) for part in flt[1].split(",")):
                return False
        else:  # pragma: no cover - the fake must know every filter
            raise AssertionError(f"unsupported filter {flt}")
    return True


def _clause(row: dict[str, Any], clause: str) -> bool:
    column, op, value = clause.split(".", 2)
    current = row.get(column)
    if op == "is" and value == "null":
        return current is None
    if op == "gt":
        return current is not None and _parse(current) > _parse(value)
    raise AssertionError(f"unsupported clause {clause}")  # pragma: no cover


@dataclass
class _Harness:
    db: _FenceDb
    job: dict[str, Any]
    master: dict[str, Any]

    @property
    def client(self) -> _Client:
        return self.db.client()

    def finalize(
        self, *, generation: int | None = None, operation_id: str | None = None
    ):
        return finalize_master_record(
            self.client,
            job_id=self.job["job_id"],
            authority_generation=(
                generation
                if generation is not None
                else self.job["authority_generation"]
            ),
            operation_id=operation_id or self.job["operation_id"],
            master_id=self.master["id"],
            user_id=self.master["user_id"],
            track_id=self.master["track_id"],
            status="completed",
            result={"master_id": self.master["id"]},
        )


def _harness() -> _Harness:
    db = _FenceDb()
    job = db.new_job()
    master = db.add_pending_master(
        job_id=job["job_id"],
        generation=job["authority_generation"],
        operation_id=job["operation_id"],
    )
    return _Harness(db=db, job=job, master=master)


def _payload() -> MasterJobPayload:
    return MasterJobPayload(
        track_id=_TRACK,
        user_id=_OWNER,
        input_storage_path=f"{_OWNER}/{_TRACK}.wav",
        format="wav",
    )


def _token(job: dict[str, Any], generation: int | None = None) -> AuthorityToken:
    """Test authority built from the immutable job snapshot, never a later read."""
    return AuthorityToken(
        job_id=job["job_id"],
        authority_generation=generation
        if generation is not None
        else job["authority_generation"],
        operation_id=job["operation_id"],
    )


def _worker_result(h: _Harness) -> MasterJobResult:
    return MasterJobResult(
        success=True,
        job_id=h.job["job_id"],
        track_id=_TRACK,
        master_id=h.master["id"],
        status="pending",
        storage_path=h.master["storage_path"],
        format="wav",
    )


# ---------------------------------------------------------------------------
# 14 mandatory RB-7 scenarios.
# ---------------------------------------------------------------------------


class TestRb7Fencing:
    def test_01_stale_worker_cannot_publish_after_takeover(self):
        h = _harness()
        old_generation = h.job["authority_generation"]
        h.db.expire_lease(h.job["job_id"])
        takeover = h.db.dispatch("rb7_takeover_job", {"p_job_id": h.job["job_id"]})
        assert takeover["status"] == "success"
        assert h.db.copy_job(h.job["job_id"])["authority_generation"] == 2

        with (
            patch.object(dsp_worker, "get_job_store"),
            patch.object(dsp_worker, "update_track_status") as track_status,
            patch.object(dsp_worker, "log_track_event") as log_event,
        ):
            final = dsp_worker.finalize_master_job(
                _payload(),
                _worker_result(h),
                h.job["job_id"],
                client=h.client,
                token=_token(h.job, old_generation),
            )

        assert final.success is False
        assert final.status == "error"
        assert h.db.copy_master(h.master["id"])["status"] == "pending"
        assert h.db.outbox == {}
        track_status.assert_not_called()
        log_event.assert_not_called()

    def test_02_stale_heartbeat_is_rejected(self):
        h = _harness()
        old_generation = h.job["authority_generation"]
        h.db.expire_lease(h.job["job_id"])
        h.db.dispatch("rb7_takeover_job", {"p_job_id": h.job["job_id"]})
        lease_before = h.db.copy_job(h.job["job_id"])["lease_expires_at"]

        outcome = SupabaseJobStore(h.client).heartbeat(
            h.job["job_id"], token=_token(h.job, old_generation)
        )
        assert outcome.status is JobWriteStatus.REJECTED
        assert h.db.copy_job(h.job["job_id"])["lease_expires_at"] == lease_before

    def test_03_stale_finalization_is_rejected(self):
        store = InMemoryJobStore()
        created = store.create("master", meta={"track_id": _TRACK})
        assert created.record is not None
        old_generation = created.record.authority_generation
        store._jobs[created.record.job_id].lease_expires_at = _now() - timedelta(
            seconds=30
        )
        takeover = store.takeover_job(created.record.job_id)
        assert takeover.succeeded

        outcome = finish_job(
            store,
            created.record.job_id,
            token=AuthorityToken(
                created.record.job_id, old_generation, created.record.operation_id
            ),
            status=JobStatus.ERROR,
        )
        assert outcome.status is JobWriteStatus.REJECTED
        assert store.get(created.record.job_id).status is JobStatus.PROCESSING

    def test_04_stale_master_publication_is_rejected(self):
        h = _harness()
        h.db.expire_lease(h.job["job_id"])
        h.db.dispatch("rb7_takeover_job", {"p_job_id": h.job["job_id"]})

        result = h.finalize()

        assert result.status is MasterFinalizationStatus.REJECTED
        assert h.db.copy_master(h.master["id"])["status"] == "pending"
        assert h.db.outbox == {}

    def test_05_current_worker_can_publish(self):
        h = _harness()
        with (
            patch.object(dsp_worker, "get_job_store"),
            patch.object(dsp_worker, "update_track_status") as track_status,
            patch.object(dsp_worker, "log_track_event") as log_event,
        ):
            final = dsp_worker.finalize_master_job(
                _payload(),
                _worker_result(h),
                h.job["job_id"],
                client=h.client,
                token=_token(h.job),
            )

        assert final.success is True
        assert final.status == "completed"
        assert h.db.copy_master(h.master["id"])["status"] == "completed"
        assert len(h.db.outbox) == 1
        track_status.assert_called_once()
        log_event.assert_called_once()

    def test_06_two_concurrent_workers_do_not_both_get_authority(self):
        db = _FenceDb()
        job = db.new_job()
        db.expire_lease(job["job_id"])
        barrier = threading.Barrier(2)

        def attempt() -> dict[str, Any]:
            barrier.wait()
            return db.dispatch("rb7_takeover_job", {"p_job_id": job["job_id"]})

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: attempt(), range(2)))

        statuses = sorted(result["status"] for result in results)
        assert statuses == ["rejected", "success"]
        assert db.copy_job(job["job_id"])["authority_generation"] == 2

    def test_07_live_lease_blocks_takeover(self):
        db = _FenceDb()
        job = db.new_job()
        result = db.dispatch("rb7_takeover_job", {"p_job_id": job["job_id"]})
        assert result["status"] == "rejected"
        assert db.copy_job(job["job_id"])["authority_generation"] == 1

    def test_08_expired_lease_allows_legitimate_takeover(self):
        db = _FenceDb()
        job = db.new_job()
        db.expire_lease(job["job_id"])
        result = db.dispatch("rb7_takeover_job", {"p_job_id": job["job_id"]})
        assert result["status"] == "success"
        updated = db.copy_job(job["job_id"])
        assert updated["authority_generation"] == 2
        assert updated["operation_id"] != job["operation_id"]
        assert _parse(updated["lease_expires_at"]) > _now()

    def test_09_cancellation_invalidates_prior_generation(self):
        h = _harness()
        old_generation = h.job["authority_generation"]
        cancelled = h.db.dispatch(
            "rb7_cancel_job",
            {"p_job_id": h.job["job_id"], "p_reason": "owner cancelled"},
        )
        assert cancelled["status"] == "success"
        assert h.db.copy_job(h.job["job_id"])["status"] == JobStatus.ERROR.value

        result = h.finalize(generation=old_generation)
        assert result.status is MasterFinalizationStatus.REJECTED
        assert h.db.outbox == {}

    def test_10_retries_do_not_duplicate_publication(self):
        h = _harness()
        first = h.finalize()
        second = h.finalize()
        assert first.status is MasterFinalizationStatus.SUCCESS
        assert second.status is MasterFinalizationStatus.ALREADY_FINALIZED
        assert h.db.copy_master(h.master["id"])["status"] == "completed"
        assert len(h.db.outbox) == 1

        # The fake mirrors the SQL replay guard: a replay carrying a different
        # master must be rejected instead of being reported as already finalized.
        other_master = h.db.add_pending_master(
            job_id=h.job["job_id"],
            generation=h.job["authority_generation"],
            operation_id=h.job["operation_id"],
        )
        mismatched = finalize_master_record(
            h.client,
            job_id=h.job["job_id"],
            authority_generation=h.job["authority_generation"],
            operation_id=h.job["operation_id"],
            master_id=other_master["id"],
            user_id=_OWNER,
            track_id=_TRACK,
            status="completed",
        )
        assert mismatched.status is MasterFinalizationStatus.REJECTED
        assert mismatched.reason == "outbox mismatch"
        assert h.db.copy_master(other_master["id"])["status"] == "pending"
        assert len(h.db.outbox) == 1

    def test_11_ambiguous_timeout_can_recover_persisted_result(self):
        h = _harness()
        h.db.timeout_after_commit = True
        ambiguous = h.finalize()
        assert ambiguous.succeeded is False
        assert h.db.copy_job(h.job["job_id"])["status"] == JobStatus.COMPLETED.value

        recovered = recover_master_finalization(
            h.client,
            job_id=h.job["job_id"],
            authority_generation=h.job["authority_generation"],
            operation_id=h.job["operation_id"],
            master_id=h.master["id"],
            user_id=h.master["user_id"],
            track_id=h.master["track_id"],
        )
        assert recovered.status is MasterFinalizationStatus.SUCCESS
        assert recovered.master_id == h.master["id"]

        # The production worker entry point performs the same read-only
        # recovery on an ambiguous transport result instead of guessing.
        worker_h = _harness()
        worker_h.db.timeout_after_commit = True
        with (
            patch.object(dsp_worker, "get_job_store"),
            patch.object(dsp_worker, "update_track_status"),
            patch.object(dsp_worker, "log_track_event"),
        ):
            final = dsp_worker.finalize_master_job(
                _payload(),
                _worker_result(worker_h),
                worker_h.job["job_id"],
                client=worker_h.client,
                token=_token(worker_h.job),
            )
        assert final.success is True
        assert final.status == "completed"
        assert worker_h.db.copy_master(worker_h.master["id"])["status"] == "completed"
        assert len(worker_h.db.outbox) == 1

    def test_12_outbox_failure_leaves_no_contradictory_state(self):
        h = _harness()
        h.db.fail_outbox = True
        result = h.finalize()
        assert result.succeeded is False
        assert h.db.copy_job(h.job["job_id"])["status"] == JobStatus.PROCESSING.value
        assert h.db.copy_master(h.master["id"])["status"] == "pending"
        assert h.db.outbox == {}

    def test_13_master_associated_with_another_job_cannot_publish(self):
        h = _harness()
        foreign_master = h.db.add_pending_master(
            job_id="job_other",
            generation=h.job["authority_generation"],
            operation_id=h.job["operation_id"],
        )
        result = finalize_master_record(
            h.client,
            job_id=h.job["job_id"],
            authority_generation=h.job["authority_generation"],
            operation_id=h.job["operation_id"],
            master_id=foreign_master["id"],
            user_id=_OWNER,
            track_id=_TRACK,
            status="completed",
        )
        assert result.status is MasterFinalizationStatus.REJECTED
        assert h.db.copy_master(foreign_master["id"])["status"] == "pending"
        assert h.db.outbox == {}

    def test_14_rb6_availability_rule_is_preserved_on_rejection(self):
        h = _harness()
        h.db.expire_lease(h.job["job_id"])
        h.db.dispatch("rb7_takeover_job", {"p_job_id": h.job["job_id"]})
        with (
            patch.object(dsp_worker, "get_job_store"),
            patch.object(dsp_worker, "update_track_status") as track_status,
            patch.object(dsp_worker, "log_track_event") as log_event,
        ):
            final = dsp_worker.finalize_master_job(
                _payload(),
                _worker_result(h),
                h.job["job_id"],
                client=h.client,
                token=_token(h.job, 1),
            )
        assert final.status == "error"
        assert final.download_url is None
        assert h.db.copy_master(h.master["id"])["status"] == "pending"
        assert h.db.outbox == {}
        track_status.assert_not_called()
        log_event.assert_not_called()


class TestRb7MigrationContract:
    def test_migration_defines_atomic_outbox_and_private_rpcs(self):
        path = (
            Path(__file__).resolve().parents[3]
            / "supabase"
            / "migrations"
            / "20261124000000_add_rb7_fencing.sql"
        )
        sql = path.read_text(encoding="utf-8").lower()
        assert "create table if not exists public.rb7_outbox" in sql
        assert "insert into public.rb7_outbox" in sql
        assert "set search_path = public, pg_temp" in sql
        assert "rb7_finalize_master" in sql
        assert "rb7_takeover_job" in sql
        assert "rb7_cancel_job" in sql
        assert "revoke all on function" in sql
        assert "grant execute on function" in sql
        assert "delete from" not in sql

    def test_additive_migration_removes_legacy_rpc_paths(self) -> None:
        path = (
            Path(__file__).resolve().parents[3]
            / "supabase"
            / "migrations"
            / "20261127000000_rb7_fenced_authority.sql"
        )
        sql = path.read_text(encoding="utf-8").lower()
        assert "create or replace function public.rb7_cancel_job_fenced" in sql
        assert "create or replace function public.rb7_get_finalization_fenced" in sql
        assert "create or replace function public.rb7_finalize_master" in sql
        assert "p_authority_generation" in sql
        assert "p_operation_id" in sql
        assert "revoke all on function public.rb7_cancel_job(text, bigint, text)" in sql
        assert "from public, anon, authenticated, service_role" in sql
        assert "delete from" not in sql

    def test_no_direct_master_publication_helper_remains(self) -> None:
        src = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "audiomind"
            / "services"
            / "supabase_client.py"
        )
        assert "def publish_master_record" not in src.read_text(encoding="utf-8")

    def test_legacy_write_status_vocabulary_is_unchanged(self):
        assert {status.value for status in JobWriteStatus} == {
            "success",
            "rejected",
            "error",
        }
