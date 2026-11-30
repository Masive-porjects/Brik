"""Durable job store for long-running DSP work.

Why this module exists
----------------------
``FastAPI BackgroundTasks`` solves exactly one problem: the HTTP response
leaves before the heavy work finishes, so an edge proxy (Vercel/Railway) no
longer kills the connection with a 502/504. It solves nothing about
*survival*. The task lives in the worker process, so when the container is
restarted -- deploy, OOM, autoscaler scale-down -- the task is gone. The job
is still ``processing`` in whatever asked about it, and the client polls a
promise no process is keeping.

So the authoritative job state lives OUTSIDE the process:

* ``SupabaseJobStore`` writes to a Postgres table. State survives restarts,
  redeploys and scale events, and the worker running on a different replica
  can still read it.
* ``InMemoryJobStore`` keeps the same contract for local dev and tests.

Both are selected by ``get_job_store()`` from the environment, so a
misconfigured deployment degrades to an explicit warning instead of a
silent data-loss path.

Stale jobs
----------
Durability alone is not enough. A worker that dies mid-task still leaves a
``processing`` row behind, because the code that would have written
``completed`` died with it. Every job therefore carries a ``lease_expires_at``
and is heartbeated while it runs. A reader whose lease has expired treats the
job as abandoned and reports ``error`` (with a reason) instead of an eternal
``processing``. That is what stops the frontend from spinning forever.

Contract
--------
Status vocabulary is intentionally the same as the existing mastering jobs
(``dsp_worker``): ``processing`` | ``completed`` | ``error``. One vocabulary
for every job kind means one polling client and one UI state machine, instead
of two incompatible job systems in the same backend.

Conditional writes (Block 2 / E1)
---------------------------------
``update`` and ``heartbeat`` apply only while the job is *live*: status
``processing`` and a lease that has not expired (a null lease counts as live,
matching ``is_stale``). Each returns a :class:`JobWriteResult`:

* ``SUCCESS``: the store confirmed the write; ``record`` is the stored row.
* ``REJECTED``: the job is missing, terminal or stale, or another writer
  finished it between the read and the write. Nothing changed.
* ``ERROR``: infrastructure failure or unverifiable outcome. Never presented
  as success, and the previous record is never handed back as confirmation.

So ``completed``/``error`` are final, and a stale job cannot be revived by a
late heartbeat or update.

Fencing (RB-7)
--------------
Every protected write presents an immutable :class:`AuthorityToken` binding
``(job_id, authority_generation, operation_id)``. The token comes from a
confirmed creation or from an explicit takeover; it is never reconstructed
from a later read. Both stores reject a missing, mismatched or stale token,
and Supabase additionally uses an ``updated_at`` precondition so a
read-modify-write cannot silently lose a concurrent ``meta``/``result``
update. There is no authority-free write path.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, Field

from audiomind.config import settings

logger = logging.getLogger(__name__)


class JobStatus(StrEnum):
    """Lifecycle of a durable job.

    Mirrors the mastering job vocabulary in ``dsp_worker`` on purpose:
    ``processing`` covers queued-and-running so the client has one branch for
    "not finished yet".
    """

    PROCESSING = "processing"
    COMPLETED = "completed"
    ERROR = "error"


TERMINAL_STATUSES = frozenset({JobStatus.COMPLETED, JobStatus.ERROR})

#: Every column `SupabaseJobStore` reads or writes. Kept next to `JobRecord` so
#: adding a field to the model without adding it here fails the probe instead of
#: failing silently at the first write. Order is irrelevant to PostgREST.
WRITE_COLUMNS = (
    "job_id",
    "kind",
    "status",
    "progress",
    "stage",
    "session_id",
    "meta",
    "result",
    "error",
    "created_at",
    "updated_at",
    "lease_expires_at",
    "authority_generation",
    "operation_id",
    "finalized_operation_id",
)


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def new_job_id(prefix: str = "job") -> str:
    """Opaque job identifier. Short and unguessable enough to poll, and
    carries its kind so a log line is self-describing."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class JobRecord(BaseModel):
    """A job as persisted. Field names are the Postgres column names."""

    job_id: str
    kind: str
    status: JobStatus = JobStatus.PROCESSING
    #: 0..100, best-effort. Only meaningful as UI feedback, never as truth.
    progress: int = 0
    #: Free-form stage label mirroring the DSP chain (see ``mixI18n``).
    stage: str | None = None
    #: Session this job belongs to, so a reload can reattach to its job.
    session_id: str | None = None
    #: Submit-time metadata that is *not* output. Kept separate from
    #: ``result`` so a reader can tell what the job was asked to do from what
    #: it produced: the mastering job needs its ``track_id`` back to answer
    #: ``GET /jobs/master/{id}``, and that is input, not a deliverable.
    meta: dict[str, Any] = Field(default_factory=dict)
    #: Kind-specific output (R2 key, download URL, analysis payload...).
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
    #: Worker heartbeat. A reader past this instant considers the job dead.
    lease_expires_at: datetime | None = None
    #: RB-7 fencing token. PostgreSQL owns every increment: takeover and
    #: cancellation advance it, and every mid-run write must present the value
    #: the worker was granted. A stale token is never enough to write.
    authority_generation: int = Field(default=1, ge=1)
    #: Idempotency key of this logical job attempt. A retry of the SAME attempt
    #: reuses it; a new logical attempt gets a new job_id and operation_id.
    operation_id: str | None = Field(default_factory=lambda: str(uuid.uuid4()))
    #: Set by the private finalization RPC once the terminal state is durable.
    finalized_operation_id: str | None = None

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES


class JobCreateStatus(StrEnum):
    """Outcome of a job-creation write attempt.

    Distinguishes "the job object was built locally" from "the durable store
    confirmed the write" and from "the write outcome is unknown".
    """

    CREATED_LOCAL = "created_local"
    WRITE_CONFIRMED = "write_confirmed"
    WRITE_FAILED = "write_failed"
    WRITE_UNKNOWN = "write_unknown"


class JobCreateResult(BaseModel):
    """Typed outcome of a job-creation attempt.

    ``status`` is authoritative: ``record`` is carried for context and must
    never be interpreted as proof of durability unless ``status`` is
    ``WRITE_CONFIRMED``.
    """

    status: JobCreateStatus = JobCreateStatus.CREATED_LOCAL
    record: JobRecord | None = None
    error: str | None = None

    @property
    def token(self) -> AuthorityToken | None:
        """Authority issued by this creation, when the row is usable.

        Only a ``WRITE_CONFIRMED`` creation may be treated as authority in a
        real run; callers must still check ``status`` before dispatching.
        """
        if self.record is None or not self.record.operation_id:
            return None
        return AuthorityToken(
            job_id=self.record.job_id,
            authority_generation=self.record.authority_generation,
            operation_id=self.record.operation_id,
        )


class JobWriteStatus(StrEnum):
    """Outcome of a conditional ``update``/``heartbeat``."""

    SUCCESS = "success"
    #: The expected state did not hold (missing, terminal, stale, lost race).
    REJECTED = "rejected"
    #: Infrastructure failure or unverifiable outcome.
    ERROR = "error"


class JobWriteResult(BaseModel):
    """Typed outcome of a conditional job write.

    ``record`` is set only on ``SUCCESS`` and is the row the store returned.
    It is never the pre-write record.
    """

    status: JobWriteStatus
    record: JobRecord | None = None
    reason: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status is JobWriteStatus.SUCCESS


class JobWriteRejectedError(RuntimeError):
    """A running job stopped accepting writes: abort before publishing more."""


class JobWritePersistenceError(RuntimeError):
    """A required write could not be confirmed durably: fail closed."""


class JobWriteReason(StrEnum):
    """Stable rejection reasons shared by both store implementations."""

    JOB_NOT_FOUND = "job not found"
    JOB_TERMINAL = "job is terminal"
    STALE_AUTHORITY = "stale authority generation or operation"
    LEASE_EXPIRED = "job lease expired"
    CONCURRENCY_CONFLICT = "concurrent update conflict"
    PERSISTENCE_FAILED = "persistence failed"
    BACKEND_UNAVAILABLE = "backend unavailable"


@dataclass(frozen=True, slots=True)
class AuthorityToken:
    """Immutable fencing authority granted for one job execution.

    A token is created only from a confirmed job creation or an explicit
    takeover. Workers carry the same instance through every protected write;
    they must never rebuild it from a later read of the job row.
    """

    job_id: str
    authority_generation: int
    operation_id: str

    def __post_init__(self) -> None:
        if not self.job_id:
            raise ValueError("authority token requires a job_id")
        if self.authority_generation < 1:
            raise ValueError("authority generation must be positive")
        if not self.operation_id:
            raise ValueError("authority token requires an operation_id")

    @classmethod
    def from_record(cls, record: JobRecord | None) -> AuthorityToken:
        if record is None:
            raise ValueError("job record is missing")
        if not record.operation_id:
            raise ValueError(f"job {record.job_id} has no operation_id")
        return cls(record.job_id, record.authority_generation, record.operation_id)

    def matches(self, record: JobRecord) -> bool:
        return (
            record.job_id == self.job_id
            and record.authority_generation == self.authority_generation
            and record.operation_id == self.operation_id
        )


class JobStartResult(BaseModel):
    """Typed acquisition outcome: the token is present only on success."""

    status: JobWriteStatus
    token: AuthorityToken | None = None
    record: JobRecord | None = None
    reason: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status is JobWriteStatus.SUCCESS


def _is_live(record: JobRecord, now: datetime) -> bool:
    """The write precondition: ``processing`` with an unexpired lease.

    A null lease counts as live, the same way ``is_stale`` reads it.
    """
    if record.status is not JobStatus.PROCESSING:
        return False
    return record.lease_expires_at is None or record.lease_expires_at > now


def _not_live_reason(record: JobRecord) -> str:
    if record.is_terminal:
        return f"{JobWriteReason.JOB_TERMINAL.value}: {record.status.value}"
    return JobWriteReason.LEASE_EXPIRED.value


def _stale_reason() -> str:
    return JobWriteReason.STALE_AUTHORITY.value


def start_job(
    store: JobStore,
    job_id: str,
    *,
    token: AuthorityToken,
    progress: int,
    stage: str,
) -> JobStartResult:
    """Validate an already-granted authority and make the first run write.

    The token must come from ``JobCreateResult.token`` (or an explicit
    takeover); this function never reads a generation to invent authority.
    A confirmed conditional write is the acquisition gate: only then may the
    worker start processing or hold a lease.
    """
    if token.job_id != job_id:
        return JobStartResult(
            status=JobWriteStatus.REJECTED,
            reason=f"{_stale_reason()}: token belongs to another job",
        )
    outcome = store.update(job_id, token=token, progress=progress, stage=stage)
    if outcome.succeeded:
        return JobStartResult(status=outcome.status, token=token, record=outcome.record)
    log = logger.warning if outcome.status is JobWriteStatus.REJECTED else logger.error
    log("Job %s not started (%s): %s", job_id, outcome.status.value, outcome.reason)
    return JobStartResult(
        status=outcome.status, record=outcome.record, reason=outcome.reason
    )


def acquire_authority(
    store: JobStore,
    job_id: str,
    *,
    token: AuthorityToken | None = None,
) -> AuthorityToken | None:
    """Return a usable token without ever deriving one from a passive read.

    Supplying a creation token validates only its identity; the fenced write
    that follows still decides whether it is current. Without a token the only
    permitted route is an explicit atomic takeover, which advances the
    generation and is rejected while the current lease is live.
    """
    if token is not None:
        return token if token.job_id == job_id else None
    outcome = store.takeover_job(job_id)
    if not outcome.succeeded or outcome.record is None:
        logger.warning(
            "Job %s authority not acquired (%s): %s",
            job_id,
            outcome.status.value,
            outcome.reason,
        )
        return None
    try:
        return AuthorityToken.from_record(outcome.record)
    except ValueError as exc:
        logger.error("Job %s takeover returned an unusable token: %s", job_id, exc)
        return None


def ensure_accepted(outcome: JobWriteResult, job_id: str, action: str) -> None:
    """Stop the run on rejection OR unconfirmed persistence.

    Progress is diagnostic, but a rejected write means authority was lost and
    an error write means the outcome cannot be trusted. Neither may be treated
    as if the worker were still entitled to publish.
    """
    if outcome.status is JobWriteStatus.REJECTED:
        raise JobWriteRejectedError(
            f"Job {job_id} no longer accepts writes ({action}): {outcome.reason}"
        )
    if outcome.status is JobWriteStatus.ERROR:
        raise JobWritePersistenceError(
            f"Job {job_id} write not confirmed ({action}): {outcome.reason}"
        )


def finish_job(
    store: JobStore,
    job_id: str,
    *,
    token: AuthorityToken,
    status: JobStatus,
    progress: int | None = None,
    stage: str | None = None,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> JobWriteResult:
    """Write the final state under the same authority used for the run."""
    outcome = store.update(
        job_id,
        token=token,
        status=status,
        progress=progress,
        stage=stage,
        result=result,
        error=error,
    )
    if outcome.status is JobWriteStatus.REJECTED:
        logger.warning(
            "Job %s final state %s not recorded: %s",
            job_id,
            status.value,
            outcome.reason,
        )
    elif outcome.status is JobWriteStatus.ERROR:
        logger.error(
            "Job %s final state %s not recorded: %s",
            job_id,
            status.value,
            outcome.reason,
        )
    return outcome


def keep_lease(
    store: Any,
    job_id: str,
    stop: threading.Event,
    *,
    token: AuthorityToken,
    authority_lost: threading.Event | None = None,
) -> None:
    """Refresh the lease while the granted authority remains current.

    A REJECTED heartbeat ends the loop and signals ``authority_lost`` so the
    worker thread stops before publishing. An ERROR is retried on the next
    tick but never reported as a successful renewal.
    """
    interval = max(5, settings.job_lease_seconds // 3)
    while not stop.wait(interval):
        outcome = store.heartbeat(job_id, token=token)
        if outcome.status is JobWriteStatus.REJECTED:
            logger.warning(
                "Heartbeat for job %s rejected, lease no longer renewed: %s",
                job_id,
                outcome.reason,
            )
            if authority_lost is not None:
                authority_lost.set()
            return
        if outcome.status is JobWriteStatus.ERROR:
            logger.warning("Heartbeat for job %s failed: %s", job_id, outcome.reason)


class JobStoreBackend(StrEnum):
    """Which implementation is currently serving job state."""

    SUPABASE = "supabase"
    MEMORY = "memory"
    #: Nothing has been selected yet: readiness must not guess.
    UNRESOLVED = "unresolved"


class JobStoreStatus(BaseModel):
    """What the selected store can honestly promise (P0-3.4.6).

    ``durable`` describes the implementation, never a probe: a store whose
    rows die with the process cannot become durable because an earlier
    ``SELECT`` succeeded. ``durable_required`` is the environment policy and
    ``accepts_new_jobs`` is its only derived field, because that is the
    question every caller actually asks.
    """

    backend: JobStoreBackend = JobStoreBackend.UNRESOLVED
    durable: bool = False
    durable_required: bool = False
    accepts_new_jobs: bool = False


def durability_required() -> bool:
    """Whether this environment refuses to run without a durable job store.

    P0-3.4.7: the environment is the single source of truth for this policy.
    ``production`` requires a durable job store (fail closed); ``development``
    and ``test`` may use the in-memory fallback. ``AUDIOMIND_JOB_STORE_REQUIRE_DURABLE``
    overrides that derivation explicitly, which keeps a deployment able to
    assert durability (or opt out) without touching the environment. The auth
    flag (``allow_dev_auth``) no longer derives this policy: auth configuration
    must not indirectly decide job durability.
    """
    override = settings.job_store_require_durable
    if override is not None:
        return override
    return settings.environment == "production"


def job_store_status() -> JobStoreStatus:
    """Report the CURRENT selection without triggering one.

    Readiness calls this after its probe already forced a selection, so it
    must stay free of I/O: a probe that timed out leaves ``_store`` unset and
    the caller reports ``unresolved`` instead of blocking the response on a
    second attempt.
    """
    required = durability_required()
    if _store is None:
        return JobStoreStatus(durable_required=required)
    durable = bool(getattr(_store, "durable", False))
    return JobStoreStatus(
        backend=(JobStoreBackend.SUPABASE if durable else JobStoreBackend.MEMORY),
        durable=durable,
        durable_required=required,
        accepts_new_jobs=durable or not required,
    )


def resolve_job_store_status() -> JobStoreStatus:
    """Force selection, then report it. Only for probe/readiness callers."""
    get_job_store()
    return job_store_status()


def _with_lease(record: JobRecord) -> JobRecord:
    """Stamp a fresh lease on a record that is about to be stored."""
    record.lease_expires_at = _now() + timedelta(seconds=settings.job_lease_seconds)
    record.updated_at = _now()
    return record


class JobStore(Protocol):
    """The persistence contract. Implementations must be safe to call from a
    request handler and from a background task."""

    def create(
        self,
        kind: str,
        *,
        session_id: str | None = None,
        result: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        job_id: str | None = None,
    ) -> JobCreateResult: ...

    def get(self, job_id: str) -> JobRecord | None: ...

    def update(
        self,
        job_id: str,
        *,
        token: AuthorityToken,
        status: JobStatus | None = None,
        progress: int | None = None,
        stage: str | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> JobWriteResult: ...

    def heartbeat(self, job_id: str, *, token: AuthorityToken) -> JobWriteResult: ...

    def takeover_job(self, job_id: str) -> JobWriteResult: ...

    def cancel_job(
        self,
        job_id: str,
        *,
        token: AuthorityToken,
        reason: str | None = None,
    ) -> JobWriteResult: ...

    def find_completed_separate(
        self,
        user_id: str,
        project_id: str,
        media_hash: str,
        exclude_job_id: str,
    ) -> JobRecord | None: ...


class InMemoryJobStore:
    """Process-local store for local development and unit tests.

    NOT production-safe: everything dies with the process. It exists so the
    test suite and a laptop dev server exercise the same code path as
    production without requiring Supabase.
    """

    #: Process-local state is never a durability claim (P0-3.4.6).
    durable = False

    def __init__(self) -> None:
        self._jobs: dict[str, JobRecord] = {}
        # Check-and-write must be one step, or two threads both see "live".
        self._lock = threading.Lock()

    def create(
        self,
        kind: str,
        *,
        session_id: str | None = None,
        result: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        job_id: str | None = None,
    ) -> JobCreateResult:
        # An explicit id lets a worker that was handed a job_id register the
        # record under THAT id. Generating a fresh one would orphan it: the
        # poller would look up the caller's id and find nothing.
        record = _with_lease(
            JobRecord(
                job_id=job_id or new_job_id(kind),
                kind=kind,
                session_id=session_id,
                result=result or {},
                meta=meta or {},
            )
        )
        self._jobs[record.job_id] = record
        # The job lives in process-local memory: never report it as durable.
        return JobCreateResult(status=JobCreateStatus.CREATED_LOCAL, record=record)

    def get(self, job_id: str) -> JobRecord | None:
        return self._jobs.get(job_id)

    def update(
        self,
        job_id: str,
        *,
        token: AuthorityToken,
        status: JobStatus | None = None,
        progress: int | None = None,
        stage: str | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> JobWriteResult:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED,
                    reason=JobWriteReason.JOB_NOT_FOUND.value,
                )
            if token.job_id != job_id or not token.matches(record):
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED, reason=_stale_reason()
                )
            if not _is_live(record, _now()):
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED, reason=_not_live_reason(record)
                )
            if status is not None:
                record.status = status
            if progress is not None:
                record.progress = max(0, min(100, progress))
            if stage is not None:
                record.stage = stage
            if result is not None:
                record.result = {**record.result, **result}
            if error is not None:
                record.error = error
            if meta is not None:
                # Shallow merge so a later backfill (e.g. the computed media_hash)
                # adds to the submit-time context without dropping it.
                record.meta = {**record.meta, **meta}
            if record.is_terminal:
                # A finished job holds no lease: nothing is left to keep alive.
                record.lease_expires_at = None
            else:
                _with_lease(record)
            return JobWriteResult(
                status=JobWriteStatus.SUCCESS, record=record.model_copy(deep=True)
            )

    def heartbeat(self, job_id: str, *, token: AuthorityToken) -> JobWriteResult:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED,
                    reason=JobWriteReason.JOB_NOT_FOUND.value,
                )
            if token.job_id != job_id or not token.matches(record):
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED, reason=_stale_reason()
                )
            if not _is_live(record, _now()):
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED, reason=_not_live_reason(record)
                )
            _with_lease(record)
            return JobWriteResult(
                status=JobWriteStatus.SUCCESS, record=record.model_copy(deep=True)
            )

    def takeover_job(self, job_id: str) -> JobWriteResult:
        """Grant a new generation only after the current lease has expired.

        In-memory implementation for local development and tests. Production
        uses the PostgreSQL RPC, where the clock and the increment are atomic.
        """
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED, reason="job not found"
                )
            if record.status is not JobStatus.PROCESSING:
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED,
                    reason=f"job is {record.status.value}",
                )
            if record.lease_expires_at is not None and record.lease_expires_at > _now():
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED, reason="lease still live"
                )
            record.authority_generation += 1
            record.operation_id = str(uuid.uuid4())
            _with_lease(record)
            return JobWriteResult(
                status=JobWriteStatus.SUCCESS, record=record.model_copy(deep=True)
            )

    def cancel_job(
        self,
        job_id: str,
        *,
        token: AuthorityToken,
        reason: str | None = None,
    ) -> JobWriteResult:
        """Invalidate the current authority without deleting any state."""
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED,
                    reason=JobWriteReason.JOB_NOT_FOUND.value,
                )
            if token.job_id != job_id or not token.matches(record):
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED, reason=_stale_reason()
                )
            if record.status is not JobStatus.PROCESSING:
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED,
                    reason=f"{JobWriteReason.JOB_TERMINAL.value}: {record.status.value}",
                )
            record.status = JobStatus.ERROR
            record.error = reason or "cancelled"
            record.authority_generation += 1
            record.operation_id = str(uuid.uuid4())
            record.lease_expires_at = None
            record.updated_at = _now()
            return JobWriteResult(
                status=JobWriteStatus.SUCCESS, record=record.model_copy(deep=True)
            )

    def find_completed_separate(
        self,
        user_id: str,
        project_id: str,
        media_hash: str,
        exclude_job_id: str,
    ) -> JobRecord | None:
        """A finished ``separate`` job for this project + audio bytes, if any.

        The idempotency probe behind stem separation: the same audio must not
        run Demucs twice. The separation context (``user_id``/``project_id``/
        ``media_hash``) lives in ``meta`` (see ``separate_jobs``), mirroring how
        the mastering job stores ``meta={"track_id": ...}``. Scoped to one
        project on purpose: the stems it would reuse are registered under that
        project, and reusing them for a different project would hand back
        assets owned by the wrong document.
        """
        for record in self._jobs.values():
            if (
                record.kind != "separate"
                or record.status != JobStatus.COMPLETED
                or record.job_id == exclude_job_id
            ):
                continue
            meta = record.meta if isinstance(record.meta, dict) else {}
            if (
                meta.get("user_id") == user_id
                and meta.get("project_id") == project_id
                and meta.get("media_hash") == media_hash
            ):
                return record
        return None


class SupabaseJobStore:
    """Durable store backed by the ``dsp_jobs`` Postgres table.

    Reads and writes go through PostgREST. ``create()`` is the exception:
    it returns a typed :class:`JobCreateResult` and never pretends a failed
    insert succeeded, because every submit path gates processing on
    ``WRITE_CONFIRMED``. ``update`` and ``heartbeat`` are conditional writes
    returning a :class:`JobWriteResult` (see the module docstring); the
    caller decides what a REJECTED or ERROR means for its run. ``get`` and
    ``find_completed_separate`` still swallow their failures.
    """

    TABLE = "dsp_jobs"

    #: Rows outlive the process; this is the only durable implementation.
    durable = True

    def __init__(self, client: Any) -> None:
        self._client = client

    @classmethod
    def probe(cls, client: Any) -> None:
        """Raise unless the job table can actually carry a job through.

        Deliberately a real read of *every column the writes touch* rather than
        a metadata check: Supabase reports a missing table, a revoked key and a
        disabled project differently, and this only needs to distinguish
        "usable" from "not usable" before we commit to the durable path.

        WHY EVERY COLUMN, NOT JUST ``job_id``: probing the primary key alone is
        not enough. ``create()`` inserts the full ``JobRecord`` payload and
        ``update()`` patches ``lease_expires_at``, so a table carrying only
        ``job_id`` passes a key-only probe and then fails every single write.
        That is the exact production failure this guards: the store is chosen,
        each insert raises and is swallowed by ``create()``, the endpoint still
        answers 202 with the in-memory record, and the first poll returns 404
        while the DSP happily produced a master nobody can fetch. Probing the
        write contract turns that into a log line at startup.
        """
        response = (
            client.table(cls.TABLE).select(", ".join(WRITE_COLUMNS)).limit(1).execute()
        )
        # A row-less result is fine: the table exists, it is just empty.
        if getattr(response, "data", None) is None:
            raise RuntimeError(f"Supabase returned no data for {cls.TABLE}")

    def _row(self, data: Any) -> JobRecord | None:
        if not data:
            return None
        row = data[0] if isinstance(data, list) else data
        if not isinstance(row, dict):
            return None
        try:
            return JobRecord.model_validate(row)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Unreadable job row dropped: %s", exc)
            return None

    def create(
        self,
        kind: str,
        *,
        session_id: str | None = None,
        result: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        job_id: str | None = None,
    ) -> JobCreateResult:
        # An explicit id lets a worker that was handed a job_id register the
        # record under THAT id. Generating a fresh one would orphan it: the
        # poller would look up the caller's id and find nothing.
        record = _with_lease(
            JobRecord(
                job_id=job_id or new_job_id(kind),
                kind=kind,
                session_id=session_id,
                result=result or {},
                meta=meta or {},
            )
        )
        payload = record.model_dump(mode="json")
        # mode="json" already renders every timestamp as an ISO-8601 string,
        # which is what the timestamptz columns expect; PostgREST casts it.
        # The lease has to go in the payload explicitly because ``_with_lease``
        # stamps the record after the model was built.
        payload["lease_expires_at"] = _iso(record.lease_expires_at)
        try:
            response = self._client.table(self.TABLE).insert(payload).execute()
            stored = self._row(getattr(response, "data", None))
            if stored is not None:
                # The durable store confirmed the row: this is the only state
                # from which dispatching the job may be considered safe.
                return JobCreateResult(
                    status=JobCreateStatus.WRITE_CONFIRMED, record=stored
                )
            # The insert was acknowledged but the row could not be
            # materialised: the outcome stays unknown, never success.
            return JobCreateResult(
                status=JobCreateStatus.WRITE_UNKNOWN,
                record=record,
                error=(
                    f"Supabase acknowledged the insert for job {record.job_id} "
                    f"but no row could be materialised"
                ),
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            # Fail close: the local record is context only, never a claim of
            # durable creation. A timeout means the outcome may be unknowable,
            # so it maps to WRITE_UNKNOWN rather than assuming failure.
            status = (
                JobCreateStatus.WRITE_UNKNOWN
                if isinstance(exc, TimeoutError)
                else JobCreateStatus.WRITE_FAILED
            )
            logger.error("Could not persist job %s: %s", record.job_id, exc)
            return JobCreateResult(status=status, record=record, error=error)

    def _fetch(self, job_id: str) -> JobRecord | None:
        """Read one row. Raises on failure: unlike ``get``, a failed read is
        not reported as "no such job"."""
        response = (
            self._client.table(self.TABLE)
            .select("*")
            .eq("job_id", job_id)
            .limit(1)
            .execute()
        )
        data = getattr(response, "data", None)
        if data is None:
            raise RuntimeError(f"Supabase returned no data for job {job_id}")
        record = self._row(data)
        if record is None and data:
            raise RuntimeError(f"Job row {job_id} is unreadable")
        return record

    def get(self, job_id: str) -> JobRecord | None:
        try:
            return self._fetch(job_id)
        except Exception as exc:
            logger.error("Could not read job %s: %s", job_id, exc)
            return None

    @staticmethod
    def _live_lease_filter(now: datetime) -> str:
        """PostgREST ``or`` filter: lease unset or still in the future."""
        stamp = now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return f"lease_expires_at.is.null,lease_expires_at.gt.{stamp}"

    def _rejection_reason(self, job_id: str, token: AuthorityToken) -> str:
        """Classify a zero-row write. The read is diagnostic, not authority."""
        try:
            current = self._fetch(job_id)
        except Exception:
            return JobWriteReason.CONCURRENCY_CONFLICT.value
        if current is None:
            return JobWriteReason.JOB_NOT_FOUND.value
        if current.is_terminal:
            return f"{JobWriteReason.JOB_TERMINAL.value}: {current.status.value}"
        if not token.matches(current):
            return _stale_reason()
        if current.lease_expires_at is not None and current.lease_expires_at <= _now():
            return JobWriteReason.LEASE_EXPIRED.value
        return JobWriteReason.CONCURRENCY_CONFLICT.value

    def _conditional_write(
        self,
        job_id: str,
        patch: dict[str, Any],
        action: str,
        *,
        token: AuthorityToken,
        expected_updated_at: datetime | None = None,
    ) -> JobWriteResult:
        """Atomic ``UPDATE ... WHERE job_id AND authority AND lease live``.

        PostgREST returns the updated rows, so an empty list means the
        precondition did not hold: REJECTED, not a failure. Generation *and*
        operation id are always part of the predicate. When a read-modify-write
        supplied the merge base, ``updated_at`` is also part of it: a concurrent
        writer can no longer be silently overwritten.
        """
        if token.job_id != job_id:
            return JobWriteResult(
                status=JobWriteStatus.REJECTED,
                reason=f"{_stale_reason()}: token belongs to another job",
            )
        try:
            query = (
                self._client.table(self.TABLE)
                .update(patch)
                .eq("job_id", job_id)
                .eq("status", JobStatus.PROCESSING.value)
                .eq("authority_generation", token.authority_generation)
                .eq("operation_id", token.operation_id)
                .or_(self._live_lease_filter(_now()))
            )
            if expected_updated_at is not None:
                query = query.eq("updated_at", _iso(expected_updated_at))
            response = query.execute()
        except TimeoutError as exc:
            logger.error("Job %s %s backend unavailable: %s", job_id, action, exc)
            return JobWriteResult(
                status=JobWriteStatus.ERROR,
                reason=f"{JobWriteReason.BACKEND_UNAVAILABLE.value}: {type(exc).__name__}: {exc}",
            )
        except Exception as exc:
            logger.error("Job %s %s failed: %s", job_id, action, exc)
            return JobWriteResult(
                status=JobWriteStatus.ERROR,
                reason=f"{JobWriteReason.PERSISTENCE_FAILED.value}: {type(exc).__name__}: {exc}",
            )
        data = getattr(response, "data", None)
        if not isinstance(data, list):
            return JobWriteResult(
                status=JobWriteStatus.ERROR,
                reason=f"{action} response unverifiable",
            )
        if not data:
            return JobWriteResult(
                status=JobWriteStatus.REJECTED,
                reason=self._rejection_reason(job_id, token),
            )
        stored = self._row(data)
        if stored is None:
            return JobWriteResult(
                status=JobWriteStatus.ERROR,
                reason=f"{action} applied but the row is unreadable",
            )
        return JobWriteResult(status=JobWriteStatus.SUCCESS, record=stored)

    def update(
        self,
        job_id: str,
        *,
        token: AuthorityToken,
        status: JobStatus | None = None,
        progress: int | None = None,
        stage: str | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> JobWriteResult:
        # The read supplies only the JSON merge base. ``updated_at`` is carried
        # into the conditional UPDATE, so a concurrent writer cannot be lost.
        for attempt in range(3):
            try:
                current = self._fetch(job_id)
            except TimeoutError as exc:
                return JobWriteResult(
                    status=JobWriteStatus.ERROR,
                    reason=f"{JobWriteReason.BACKEND_UNAVAILABLE.value}: {exc}",
                )
            except Exception as exc:
                logger.error("Could not read job %s before update: %s", job_id, exc)
                return JobWriteResult(
                    status=JobWriteStatus.ERROR,
                    reason=f"{JobWriteReason.PERSISTENCE_FAILED.value}: {type(exc).__name__}: {exc}",
                )
            if current is None:
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED,
                    reason=JobWriteReason.JOB_NOT_FOUND.value,
                )
            if not token.matches(current):
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED, reason=_stale_reason()
                )
            if not _is_live(current, _now()):
                return JobWriteResult(
                    status=JobWriteStatus.REJECTED, reason=_not_live_reason(current)
                )

            patch: dict[str, Any] = {"updated_at": _iso(_now())}
            if status is not None:
                patch["status"] = status.value
            if progress is not None:
                patch["progress"] = max(0, min(100, progress))
            if stage is not None:
                patch["stage"] = stage
            if result is not None:
                patch["result"] = {**current.result, **result}
            if error is not None:
                patch["error"] = error
            if meta is not None:
                patch["meta"] = {**current.meta, **meta}

            if status is not None and status in TERMINAL_STATUSES:
                patch["lease_expires_at"] = None
            else:
                patch["lease_expires_at"] = _iso(
                    _now() + timedelta(seconds=settings.job_lease_seconds)
                )

            outcome = self._conditional_write(
                job_id,
                patch,
                "update",
                token=token,
                expected_updated_at=current.updated_at,
            )
            if outcome.succeeded or outcome.status is JobWriteStatus.ERROR:
                return outcome
            if (
                outcome.reason != JobWriteReason.CONCURRENCY_CONFLICT.value
                or attempt == 2
            ):
                return outcome
        return JobWriteResult(
            status=JobWriteStatus.REJECTED,
            reason=JobWriteReason.CONCURRENCY_CONFLICT.value,
        )

    def heartbeat(self, job_id: str, *, token: AuthorityToken) -> JobWriteResult:
        patch = {
            "updated_at": _iso(_now()),
            "lease_expires_at": _iso(
                _now() + timedelta(seconds=settings.job_lease_seconds)
            ),
        }
        return self._conditional_write(job_id, patch, "heartbeat", token=token)

    def _rpc_write(
        self, name: str, params: dict[str, Any], action: str
    ) -> JobWriteResult:
        """Call a private PostgreSQL fencing RPC and translate its JSON result."""
        try:
            response = self._client.rpc(name, params).execute()
        except Exception as exc:
            outcome = "outcome unknown" if isinstance(exc, TimeoutError) else "failed"
            logger.error(
                "Job %s %s %s: %s", params.get("p_job_id"), action, outcome, exc
            )
            return JobWriteResult(
                status=JobWriteStatus.ERROR,
                reason=f"{action} {outcome}: {type(exc).__name__}: {exc}",
            )
        data = getattr(response, "data", None)
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                data = None
        if not isinstance(data, dict):
            return JobWriteResult(
                status=JobWriteStatus.ERROR, reason=f"{action} response unverifiable"
            )
        status = data.get("status")
        if status == "success":
            stored = self._row(data.get("job"))
            if stored is None:
                return JobWriteResult(
                    status=JobWriteStatus.ERROR,
                    reason=f"{action} applied but the row is unreadable",
                )
            return JobWriteResult(status=JobWriteStatus.SUCCESS, record=stored)
        if status == "rejected":
            return JobWriteResult(
                status=JobWriteStatus.REJECTED, reason=str(data.get("reason") or action)
            )
        return JobWriteResult(
            status=JobWriteStatus.ERROR,
            reason=f"{action} returned an unknown status: {status!r}",
        )

    def takeover_job(self, job_id: str) -> JobWriteResult:
        """Take over only when PostgreSQL agrees the lease has expired."""
        return self._rpc_write(
            "rb7_takeover_job",
            {"p_job_id": job_id, "p_lease_seconds": settings.job_lease_seconds},
            "takeover",
        )

    def cancel_job(
        self,
        job_id: str,
        *,
        token: AuthorityToken,
        reason: str | None = None,
    ) -> JobWriteResult:
        """Cancel under the current authority and invalidate it durably.

        Requires the additive ``rb7_cancel_job_fenced`` RPC, which also rotates
        ``operation_id`` so no old token can match a future attempt.
        """
        if token.job_id != job_id:
            return JobWriteResult(
                status=JobWriteStatus.REJECTED,
                reason=f"{_stale_reason()}: token belongs to another job",
            )
        return self._rpc_write(
            "rb7_cancel_job_fenced",
            {
                "p_job_id": job_id,
                "p_authority_generation": token.authority_generation,
                "p_operation_id": token.operation_id,
                "p_reason": reason,
            },
            "cancel",
        )

    def find_completed_separate(
        self,
        user_id: str,
        project_id: str,
        media_hash: str,
        exclude_job_id: str,
    ) -> JobRecord | None:
        """A finished ``separate`` job for this project + audio bytes, if any.

        The separation context lives in the ``meta`` jsonb, so the probe is a
        PostgREST json-path filter (``meta->>user_id``/``project_id``/
        ``media_hash``). A failure here is not fatal: it only means "no
        reusable separation found", so the caller proceeds to a fresh
        separation rather than erroring.
        """
        try:
            response = (
                self._client.table(self.TABLE)
                .select("*")
                .eq("kind", "separate")
                .eq("status", JobStatus.COMPLETED.value)
                .neq("job_id", exclude_job_id)
                .eq("meta->>user_id", user_id)
                .eq("meta->>project_id", project_id)
                .eq("meta->>media_hash", media_hash)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            logger.warning(
                "Could not probe for a reusable separation (project=%s): %s",
                project_id,
                exc,
            )
            return None
        return self._row(getattr(response, "data", None))


_store: JobStore | None = None


def get_job_store() -> JobStore:
    """Return the process-wide job store.

    Prefers Supabase (durable) and falls back to in-memory with a loud
    warning, because a laptop dev server has no Supabase credentials and
    should still work. A production deployment that forgot to configure
    Supabase therefore gets an obvious log line rather than silent job loss.

    Supabase is *already* configured in production for ``tracks`` and
    ``masters``, so "credentials present" says nothing about the job table.
    Without the probe below, a deployment missing ``dsp_jobs`` would pick the
    durable store, fail every write, still answer ``202`` on submit (the
    record is returned even when the insert failed) and then ``404`` on the
    first poll -- while the DSP happily ran and uploaded a mix nobody could
    ever fetch. Probing turns that into a log line and a working in-memory
    store, which is the correct behaviour when the table has not been
    created yet.
    """
    global _store
    if _store is not None:
        return _store

    if settings.supabase_url and settings.supabase_service_role_key:
        try:
            from audiomind.services.supabase_client import (
                get_admin_supabase_client,
            )

            client = get_admin_supabase_client()
            if client is not None:
                SupabaseJobStore.probe(client)
                _store = SupabaseJobStore(client)
                logger.info(
                    "Durable job store: Supabase table %s", SupabaseJobStore.TABLE
                )
                return _store
        except Exception as exc:
            logger.warning(
                "Supabase job store unusable (%s); using the in-memory store. "
                "Job state will not survive a backend restart until the %s "
                "table exists. Supabase credentials alone are not enough: "
                "see supabase/migrations/ for the schema.",
                exc,
                SupabaseJobStore.TABLE,
            )

    logger.warning(
        "Falling back to the in-memory job store. Jobs will NOT survive a "
        "backend restart. Configure AUDIOMIND_SUPABASE_URL and "
        "AUDIOMIND_SUPABASE_SERVICE_ROLE_KEY for durable job state."
    )
    _store = InMemoryJobStore()
    if durability_required():
        # Fail close, loudly: this deployment will refuse every job creation
        # with a 503 (P0-3.4.5 gate) because the store cannot promise the row
        # will still exist when the client polls. The process stays up and
        # every non-job route keeps working, so this must be an error, not a
        # warning nobody reads.
        logger.error(
            "DURABILITY POLICY VIOLATED: this environment requires a durable "
            "job store, but only the in-memory fallback is available. Job "
            "creation will answer 503 for every request until Supabase job "
            "storage is configured and its table probes clean."
        )
    return _store


def set_job_store(store: JobStore | None) -> None:
    """Override the process-wide store. Used by tests and by the app factory."""
    global _store
    _store = store


def is_stale(record: JobRecord) -> bool:
    """True when a non-terminal job outlived its lease.

    A worker that died mid-task cannot write ``error`` itself, so the reader
    detects the orphan. Without this the frontend would poll forever.
    """
    if record.is_terminal or record.lease_expires_at is None:
        return False
    return record.lease_expires_at < _now()


def public_view(record: JobRecord) -> dict[str, Any]:
    """The client-facing job payload.

    Deliberately flat and small: the frontend polls this every couple of
    seconds, and it must not have to know about leases or internal columns.
    """
    return {
        "job_id": record.job_id,
        "kind": record.kind,
        "status": record.status.value,
        "progress": record.progress,
        "stage": record.stage,
        "session_id": record.session_id,
        "result": record.result,
        "error": record.error,
        "created_at": _iso(record.created_at),
        "updated_at": _iso(record.updated_at),
    }
