"""Public error surface shared by the job-creation endpoints (P0-3.4.6).

Why this module exists
----------------------
``JobCreateResult.error`` is operator diagnostics, not client copy: it is
built as ``f"{type(exc).__name__}: {exc}"`` and therefore carries raw
PostgREST bodies, internal URLs, table names and key fragments. Before
P0-3.4.6 that string was passed straight through as the ``detail`` of the
fail-close 503, so an anonymous caller of ``POST /api/jobs/mix`` or
``POST /api/jobs/agent/{id}`` could read the database's own error message.

The rule now has two halves, and both are mandatory:

* **Public**: one generic, stable message. It says what happened to the
  caller's request (nothing was created, nothing ran) without naming any
  component, table, host or credential.
* **Internal**: the full diagnostic, at ERROR level, correlated by job id
  when the store produced one and by job kind when it did not. Losing this
  would turn a five-minute investigation into a guessing game, so it is
  logged once, at the boundary that refuses the request, and never
  duplicated deeper in the stack.

Language: this surface is English, matching the job endpoints it guards.
"""

from __future__ import annotations

import logging
from typing import Final

from fastapi import HTTPException, status

from audiomind.services.job_store import JobCreateResult

logger = logging.getLogger(__name__)

#: The only job-creation failure text a client may ever see. Defined once so
#: the four submit surfaces cannot drift into four different wordings.
PUBLIC_JOB_CREATION_DETAIL: Final = (
    "The job could not be created. Nothing was started; please retry."
)

#: Generic public detail for operation failures that must not echo exception
#: text (P0-3.4.8). Defined once so no route can drift into its own wording and
#: reintroduce ``str(e)``-style leakage. Full diagnostics stay in internal logs.
PUBLIC_ERROR_DETAIL: Final = "The operation could not be completed. Please try again."


def public_error_detail() -> str:
    """The only error detail a client may receive for a generic operation
    failure. English, stable, exception-free; internal callers log the real
    diagnostic themselves."""
    return PUBLIC_ERROR_DETAIL


def job_creation_unavailable(
    result: JobCreateResult | None, *, kind: str
) -> HTTPException:
    """Log the diagnostic and build the generic fail-close 503.

    ``result`` is ``None`` only for a submit path that could not even produce
    a typed outcome; the response is identical because the caller's contract
    is the same: no job exists, do not retry blindly.
    """
    job_id = None
    if result is not None and result.record is not None:
        job_id = result.record.job_id
    logger.error(
        "Job creation not confirmed: kind=%s status=%s job_id=%s detail=%s",
        kind,
        result.status.value if result is not None else "missing",
        job_id or "-",
        (result.error if result is not None else None) or "-",
    )
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=PUBLIC_JOB_CREATION_DETAIL,
    )
