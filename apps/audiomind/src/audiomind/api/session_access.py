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

Original rehydration (Slice 2)
------------------------------
Once a caller has passed the ownership check, :func:`session_for` makes sure
the session's original is on the local disk: when the local file is gone (a
container restart, or the janitor's eviction of an owned session's cache) and
the session has a confirmed ``original_r2_key``, the original is downloaded
from R2 with exactly that stored key. Doing it here, the one place every
session-addressed route goes through, covers the original-reading routes and
the jobs they launch without touching each consumer. The path dependencies
are plain ``def`` functions, so FastAPI runs the download in its threadpool,
not on the event loop; a route that calls :func:`session_for` from an
``async`` body (agent chat) blocks for that one download, once per restart.
Failure is never fatal here: the consumer keeps its own "no audio file"
answer.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException

from audiomind.api.auth import (
    UserContext,
    get_optional_user_context,
    get_user_context,
)
from audiomind.api.ownership import require_owner
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.services import storage
from audiomind.services.audio_formats import is_supported
from audiomind.session_store import save_sessions

logger = logging.getLogger(__name__)

SESSION_NOT_FOUND = "Session not found"

#: One lock per session id, so concurrent requests download an original once.
_rehydrate_locks: dict[str, threading.Lock] = {}
_rehydrate_locks_guard = threading.Lock()


def _rehydrate_lock(session_id: str) -> threading.Lock:
    with _rehydrate_locks_guard:
        return _rehydrate_locks.setdefault(session_id, threading.Lock())


def _original_is_local(session: SessionData) -> bool:
    return bool(session.original_path) and Path(str(session.original_path)).exists()


def ensure_original_local(session: SessionData) -> bool:
    """Bring the original back from R2 when its local copy is missing.

    Returns ``True`` when the original is on the local disk afterwards. Reads
    ONLY the stored ``original_r2_key`` (never a key rebuilt from the session
    id) and writes ONLY to a server-chosen path under ``settings.upload_dir``
    (never to the persisted ``original_path``, which is data, not a target).
    Never raises: a failure is logged with the redacted key.
    """
    key = session.original_r2_key
    if _original_is_local(session) or not key:
        return _original_is_local(session)

    with _rehydrate_lock(session.session_id):
        if _original_is_local(session):
            return True  # another request rehydrated it meanwhile
        suffix = Path(key.rsplit("/", 1)[-1]).suffix.lower()
        upload_dir = settings.upload_dir.resolve()
        target = (upload_dir / f"{session.session_id}_original_from_r2{suffix}").resolve()
        if not is_supported(suffix) or target.parent != upload_dir:
            logger.warning(
                "Refusing to rehydrate the original of session %s from %s: "
                "unexpected key or session id shape",
                session.session_id,
                storage.redact_key(key),
            )
            return False
        partial = target.with_name(target.name + ".part")
        try:
            upload_dir.mkdir(parents=True, exist_ok=True)
            storage.download_to(key, str(partial))
            size = partial.stat().st_size
            if size <= 0:
                raise storage.StorageError("R2 returned an empty original")
            os.replace(partial, target)
        except (storage.StorageError, OSError) as exc:
            partial.unlink(missing_ok=True)
            logger.warning(
                "Could not rehydrate the original of session %s from %s: %s",
                session.session_id,
                storage.redact_key(key),
                type(exc).__name__,
            )
            return False

        session.original_path = str(target)
        save_sessions(sessions)
        logger.info(
            "Rehydrated the original of session %s from %s (%d bytes)",
            session.session_id,
            storage.redact_key(key),
            size,
        )
        return True


def session_for(session_id: str, ctx: UserContext | None) -> SessionData:
    """The session ``session_id`` if ``ctx`` may use it; else 404.

    For routes that carry the session id in the request body, where the path
    dependency below cannot reach it. Call it before any other work.
    """
    session = sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=SESSION_NOT_FOUND)
    require_owner(session.owner_id, ctx, SESSION_NOT_FOUND, is_demo=session.is_demo)
    # Only after the ownership check: a caller who may not use the session
    # never costs a download.
    ensure_original_local(session)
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
