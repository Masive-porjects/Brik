"""Shared ownership checks for session-scoped backend resources."""

from __future__ import annotations

from fastapi import HTTPException

from audiomind.api.auth import UserContext


def require_owner(
    owner_id: str | None,
    ctx: UserContext | None,
    not_found_detail: str,
    *,
    is_demo: bool = False,
    allow_dev_fallback: bool = False,
) -> None:
    """Reject foreign or unowned resources without disclosing their existence.

    Anonymous callers may use anonymous DEMO resources only (``is_demo``).
    An unowned resource that is not a demo is a legacy row persisted before
    ownership existed: its real owner is unknown, so nobody may use it
    (R1.22j). ``is_demo`` defaults to False so a caller that forgets it fails
    closed. The explicit ``allow_dev_fallback`` exception preserves
    SongStarter's local development access to unowned legacy resources.
    """
    if owner_id is not None and ctx is not None and owner_id == ctx.user_id:
        return
    if owner_id is None and (
        (ctx is None and is_demo) or (allow_dev_fallback and ctx is not None and ctx.token is None)
    ):
        return
    raise HTTPException(status_code=404, detail=not_found_detail)
