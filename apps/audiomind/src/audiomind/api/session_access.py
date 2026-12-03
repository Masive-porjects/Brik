"""Session ownership as a FastAPI dependency (R1.22e).

Every route that addresses a session by ``{session_id}`` takes the session
through :data:`OwnedSession` instead of reading the in-memory dict itself::

    async def handler(session_id: str, session: OwnedSession) -> ...:

The dependency loads the session and applies :func:`require_owner` before the
handler body runs and before FastAPI validates the request body, so a caller
who does not own the session gets the same 404 as for a session that does not
exist, whatever else the request carries. Anonymous demo sessions stay usable
by anonymous callers (the public demo); unowned legacy sessions are closed to
everyone, exactly as ``require_owner`` defines.

``tests/test_route_ownership_inventory.py`` checks that each route listed as
owned by this mechanism really resolves it.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException

from audiomind.api.auth import (
    UserContext,
    get_optional_user_context,
    get_user_context,
)
from audiomind.api.ownership import require_owner
from audiomind.api.upload import sessions
from audiomind.models.audio import SessionData

SESSION_NOT_FOUND = "Session not found"


def session_for(session_id: str, ctx: UserContext | None) -> SessionData:
    """The session ``session_id`` if ``ctx`` may use it; else 404.

    For routes that carry the session id in the request body, where the path
    dependency below cannot reach it. Call it before any other work.
    """
    session = sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=SESSION_NOT_FOUND)
    require_owner(session.owner_id, ctx, SESSION_NOT_FOUND, is_demo=session.is_demo)
    return session


def owned_session(
    session_id: str,
    ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
) -> SessionData:
    """The session addressed by the path, if the caller may use it; else 404."""
    return session_for(session_id, ctx)


def authenticated_owned_session(
    session_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
) -> SessionData:
    """Like :func:`owned_session`, but a signed-in caller is mandatory.

    No token is a 401 (``get_user_context``). For routes that queue paid or
    long work, where the anonymous demo path does not apply.
    """
    return session_for(session_id, ctx)


OwnedSession = Annotated[SessionData, Depends(owned_session)]
AuthenticatedOwnedSession = Annotated[
    SessionData, Depends(authenticated_owned_session)
]
