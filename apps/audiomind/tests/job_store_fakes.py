"""Job-store test doubles for the fail-close creation contract.

Why this module exists
----------------------
Only ``WRITE_CONFIRMED`` may dispatch a job (see
``services/job_store.JobCreateStatus``). ``InMemoryJobStore`` is honest about
being process-local and reports ``CREATED_LOCAL``, so a test that drives a
submit endpoint or a worker with it is (correctly) refused with a 503 or a
skipped run. That honesty is the contract, not a bug; it just means tests that
exercise the DISPATCH path need a store that reports what a durable store
reports after a successful insert, without inventing a database.

These doubles never touch real infrastructure: they hold rows in a dict exactly
like the in-memory store and differ only in the creation status they report.
"""

from __future__ import annotations

from typing import Any

from audiomind.services.job_store import (
    InMemoryJobStore,
    JobCreateResult,
    JobCreateStatus,
)


class ConfirmedWriteJobStore(InMemoryJobStore):
    """In-memory rows reported as a durably confirmed insert.

    Stand-in for ``SupabaseJobStore`` after PostgREST acknowledged the row and
    the row could be materialised: ``create()`` answers ``WRITE_CONFIRMED`` so
    the dispatch path can be exercised. The row still lives in process memory;
    this fake is never evidence that persistence is durable.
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
        return JobCreateResult(
            status=JobCreateStatus.WRITE_CONFIRMED, record=created.record
        )


class UnconfirmedJobStore(InMemoryJobStore):
    """A store whose creation never confirms, and never persists the row.

    ``WRITE_FAILED`` models an insert the backend rejected; ``WRITE_UNKNOWN``
    models an outcome that cannot be decided (e.g. a timeout). In both cases
    nothing is stored, so ``get(record.job_id)`` is ``None``: a caller that
    dispatched anyway or handed the id to the client would be pointing at a
    row nobody can serve.
    """

    def __init__(
        self, status: JobCreateStatus, error: str | None = "insert rejected"
    ) -> None:
        super().__init__()
        self.status = status
        self.error = error
        #: How many times ``create`` was attempted. ``WRITE_UNKNOWN`` must never
        #: be retried blindly, so tests assert this stays at 1.
        self.create_calls = 0

    def create(
        self,
        kind: str,
        *,
        session_id: str | None = None,
        result: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        job_id: str | None = None,
    ) -> JobCreateResult:
        self.create_calls += 1
        # Build the record for context only: the contract says ``record`` never
        # proves durability, and this store deliberately does not keep it.
        created = super().create(
            kind,
            session_id=session_id,
            result=result,
            meta=meta,
            job_id=job_id,
        )
        if created.record is not None:
            self._jobs.pop(created.record.job_id, None)
        return JobCreateResult(
            status=self.status, record=created.record, error=self.error
        )
