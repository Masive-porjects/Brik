"""Shared ownership checks for session- and job-scoped backend resources.

``session_id`` and ``job_id`` are identifiers, never credentials. Every route
that addresses one resolves the caller's verified identity (never a
client-supplied owner) and applies :func:`require_owner` before touching any
file, decoding audio, running DSP or mutating state.

The rule (D2) is the same everywhere:

* an owned resource is visible only to its exact owner;
* an unowned (anonymous or legacy) resource is visible only to an anonymous
  caller, so an authenticated user can never claim it;
* missing, foreign and unreadable resources all answer the same 404.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Annotated, Any

from fastapi import Depends, HTTPException

from audiomind.api.auth import UserContext, get_optional_user_context
from audiomind.models.audio import SessionData

#: Detail shared by session routes for missing AND foreign sessions, so a
#: caller cannot probe which session ids exist.
SESSION_NOT_FOUND = "Session not found"

#: Non-disclosing detail used when an anonymous caller requests a mutation
#: that is not on the explicit guest-operation allowlist.
ANONYMOUS_OPERATION_DENIED = "Resource not found"

#: The only ownerless mutations with a demonstrated server-side contract:
#: creating a public demo session. DSP, job creation and transcript writes on
#: ownerless sessions are deliberately excluded.
ANONYMOUS_OWNERLESS_MUTATIONS = frozenset({"upload_session", "create_session"})


def require_owner(
    owner_id: str | None,
    ctx: UserContext | None,
    not_found_detail: str,
    *,
    allow_dev_fallback: bool = False,
) -> None:
    """Reject foreign or unowned resources without disclosing their existence.

    Anonymous callers may use anonymous resources. The explicit
    ``allow_dev_fallback`` exception preserves SongStarter's established local
    development access to unowned legacy resources; other callers must be
    genuinely anonymous to use them.
    """
    if owner_id is not None and ctx is not None and owner_id == ctx.user_id:
        return
    if owner_id is None and (
        ctx is None or (allow_dev_fallback and ctx.token is None)
    ):
        return
    raise HTTPException(status_code=404, detail=not_found_detail)


def get_owned_session(
    session_id: str,
    ctx: UserContext | None,
    not_found_detail: str = SESSION_NOT_FOUND,
    *,
    store: Mapping[str, SessionData] | None = None,
) -> SessionData:
    """Resolve a session and authorize ``ctx`` on it, or answer 404.

    ``store`` defaults to the in-memory session pool; callers that read
    sessions from disk (the agent chat) pass the mapping they loaded.
    """
    if store is None:
        # Imported lazily: ``api.upload`` itself imports this module.
        from audiomind.api.upload import sessions

        store = sessions
    session = store.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=not_found_detail)
    require_owner(session.owner_id, ctx, not_found_detail)
    return session


def require_session_owner(
    session_id: str,
    ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
) -> SessionData:
    """Route dependency guarding a ``{session_id}`` path.

    Declare it as an endpoint parameter AFTER any license dependency, so the
    license gate keeps answering first (403 before a token is validated).
    """
    return get_owned_session(session_id, ctx)


def require_anonymous_operation(
    operation: str,
) -> Callable[[UserContext | None], None]:
    """Fail closed for anonymous callers on unapproved mutation routes.

    Ownership still answers first on session routes; this dependency only adds
    the explicit per-operation decision for callers with no verified identity.
    Authenticated callers keep the existing D2 path unchanged.
    """

    def _dependency(
        ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
    ) -> None:
        if ctx is None and operation not in ANONYMOUS_OWNERLESS_MUTATIONS:
            raise HTTPException(
                status_code=404, detail=ANONYMOUS_OPERATION_DENIED
            )

    return _dependency


def job_owner(meta: Any) -> tuple[bool, str | None]:
    """Read a job's recorded owner from its ``meta``.

    Returns ``(readable, owner)``. A missing ``meta`` or a missing (or null)
    ``user_id`` is an unowned, anonymous job. Any other shape is unreadable:
    unknown metadata never grants access.
    """
    if meta is None:
        return True, None
    if not isinstance(meta, Mapping):
        return False, None
    owner = meta.get("user_id")
    if owner is None:
        return True, None
    if not isinstance(owner, str) or not owner:
        return False, None
    return True, owner


class JobOwnerGuard:
    """Route dependency guarding a ``{job_id}`` path.

    The verifiable owner of a job is ``meta["user_id"]``, written from the
    verified identity when the job is created. ``not_found_detail`` is the
    route's own missing-job detail (``{job_id}`` is substituted), so missing,
    foreign and unreadable jobs are indistinguishable.
    """

    def __init__(self, not_found_detail: str) -> None:
        self.not_found_detail = not_found_detail

    def __call__(
        self,
        job_id: str,
        ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
    ) -> None:
        # Imported lazily so this module stays importable without the store.
        from audiomind.services.job_store import get_job_store

        detail = self.not_found_detail.format(job_id=job_id)
        record = get_job_store().get(job_id)
        if record is None:
            raise HTTPException(status_code=404, detail=detail)
        readable, owner = job_owner(getattr(record, "meta", None))
        if not readable:
            raise HTTPException(status_code=404, detail=detail)
        require_owner(owner, ctx, detail)


def owner_meta(ctx: UserContext | None) -> dict[str, str]:
    """Job meta binding the verified caller as owner (empty when anonymous)."""
    return {"user_id": ctx.user_id} if ctx is not None else {}
