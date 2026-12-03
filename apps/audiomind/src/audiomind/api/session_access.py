"""Session ownership as a FastAPI dependency (R1.22e).

Every route that addresses a session by ``{session_id}`` takes the session
through :data:`OwnedSession` instead of reading the in-memory dict itself::

    async def handler(session_id: str, session: OwnedSession) -> ...:

The dependency loads the session and applies :func:`require_owner` before the
handler body runs and before FastAPI validates the request body, so a caller
who does not own the session gets the same 404 as for a session that does not
exist, whatever else the request carries. Anonymous sessions stay usable by
anonymous callers (the public demo), exactly as ``require_owner`` defines.

``tests/test_route_ownership_inventory.py`` checks that each route listed as
owned by this mechanism really resolves it.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException

from audiomind.api.auth import UserContext, get_optional_user_context
from audiomind.api.ownership import require_owner
from audiomind.api.upload import sessions
from audiomind.models.audio import SessionData

SESSION_NOT_FOUND = "Session not found"


def owned_session(
    session_id: str,
    ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
) -> SessionData:
    """The session addressed by the path, if the caller may use it; else 404."""
    session = sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=SESSION_NOT_FOUND)
    require_owner(session.owner_id, ctx, SESSION_NOT_FOUND)
    return session


OwnedSession = Annotated[SessionData, Depends(owned_session)]
