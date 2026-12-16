"""Full access for admins only: AI features and audio downloads.

A common user uploads, gets the analysis, the diagnosis and the Brik IA
recommendation (owner decision 2026-12-16), masters, tries 30 s windows and
listens. The agent, its chat and every download-only route are for admins
(``public.is_admin()``: role ``admin``).

:func:`require_full_access` reuses :func:`~audiomind.api.ab_review.caller_is_admin`,
so a signed-in caller is required (401 otherwise) and any failure to ask
Supabase counts as "not an admin". Add it as a route dependency so it runs
before the route's own lookups: a non-admin gets the same 403 whether or not
the resource exists.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, status

from audiomind.api.ab_review import caller_is_admin

ADMIN_REQUIRED_CODE = "admin_required"
ADMIN_REQUIRED_MESSAGE = "This feature is only available to administrators."


def ensure_admin(admin: bool) -> None:
    """Raise the ``admin_required`` 403 unless ``admin`` is true."""
    if not admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": ADMIN_REQUIRED_CODE, "message": ADMIN_REQUIRED_MESSAGE},
        )


def require_full_access(admin: Annotated[bool, Depends(caller_is_admin)]) -> None:
    """FastAPI dependency: only an admin gets past it."""
    ensure_admin(admin)
