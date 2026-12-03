"""Shared ownership checks for session-scoped backend resources."""

from __future__ import annotations

from fastapi import HTTPException

from audiomind.api.auth import UserContext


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
