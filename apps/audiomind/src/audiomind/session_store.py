"""Durable session store: in-memory dict, one durable backend behind it.

LAYERS
------
``api.upload.sessions`` is the in-memory dict and the source of truth for
READS. This module is the write-behind: it decides what actually has to reach
the durable backend and does so through ``services.session_backend``.

The public surface is deliberately unchanged -- ``load_sessions()`` and
``save_sessions(sessions)`` keep their exact signatures -- because seven
modules import that dict and call ``save_sessions`` with the whole store
(``mastering.py`` alone does it ten times). Nothing outside this file had to
change when the backend moved from a JSON file to Postgres.

WHY DIGESTS
-----------
``save_sessions`` receives the ENTIRE dict, so it cannot tell what changed. A
JSON file has no alternative -- it is rewritten whole -- but a database would
turn every one of those ~20 call sites into N upserts, one per session. Hashing
each session's serialized form and comparing it against the last written value
means a typical save persists exactly the session that actually changed.

DELETION IS EXPLICIT (R1.22b)
-----------------------------
Being absent from the in-memory dict is NOT a reason to delete a row. Only an
id passed to ``mark_deleted`` (the demo TTL janitor, an anonymous rejected
upload) reaches ``delete_many``. A session that disappears without a mark is
logged and kept in the backend; the next load brings it back. An owned session
is never deleted through a mark either: it is logged and kept, and the only
way to remove it is ``delete_owned`` with the matching owner. The backends
enforce the same rule again (``delete_many`` filters ``owner_id IS NULL``).

A digest is advanced only once the backend CONFIRMS the write. A session whose
upsert failed keeps its stale digest, so the next ``save_sessions`` re-sends it
rather than assuming it landed. The same holds for a refused delete: the mark
stays pending and is retried, not forgotten.

THE PRUNING GUARD
-----------------
``load_all()`` distinguishes "empty" from "unreadable", and this module
propagates that distinction into a ``_load_complete`` flag. If the last full
load did not succeed, the in-memory dict may be missing sessions that still
exist in the backend -- so ``save_sessions`` refuses to delete anything and
only upserts. Deleting on an incomplete view is how a single Supabase timeout
would wipe the whole table; there is no undo for that and no exception to catch
it, because the delete would itself succeed.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import Any

from audiomind.models.audio import SessionData
from audiomind.services.session_backend import get_session_backend

logger = logging.getLogger(__name__)

#: Serializes reconcile+write so two threads cannot interleave an upsert with
#: a delete, which is exactly the pair that could resurrect a pruned session.
_save_lock = threading.Lock()

#: session_id -> digest of the last form we handed to the backend. The authority
#: on "what is already persisted".
_last_digests: dict[str, str] = {}

#: session_id -> owner_id of the last form we handed to the backend (or loaded).
#: Lets a marked delete refuse an owned session before it reaches the backend.
_last_owners: dict[str, str | None] = {}

#: Ids explicitly marked for deletion and not yet confirmed deleted.
_pending_deletes: set[str] = set()

#: False when the last ``load_sessions()`` could not actually read the backend.
#: While False, deletion is refused.
_load_complete = False


def _digest(payload: dict[str, Any]) -> str:
    """Stable content hash of a serialized session.

    ``sort_keys`` because dict ordering is not part of the value: two payloads
    that differ only in key order must not read as "changed" and trigger a
    pointless write.
    """
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def load_sessions() -> dict[str, SessionData]:
    """Load every persisted session.

    Returns ``{}`` when the backend cannot be read, but records that the load
    was incomplete so ``save_sessions`` will not prune on this view. That is
    the behaviour the old implementation had for a corrupt file, now carried
    over to a backend that can also be unreachable.

    A failed load leaves the digest map alone on purpose -- see the branch
    below.
    """
    global _last_digests, _last_owners, _load_complete

    backend = get_session_backend()
    loaded = backend.load_all()
    if loaded is None:
        # Deliberately KEEPING _last_digests. A failed read is not new
        # information: what we believed was persisted still is, because
        # nothing was written or deleted to change it. Clearing the map here
        # would erase the only evidence of what exists, and pruning would then
        # have nothing left to defer -- turning the guard below into decoration.
        _load_complete = False
        logger.warning(
            "Session load failed; the in-memory view may be incomplete. "
            "Writes will upsert but NOT delete until a load succeeds."
        )
        return {}

    _last_digests = {
        sid: _digest(session.model_dump(mode="json"))
        for sid, session in loaded.items()
    }
    _last_owners = {sid: session.owner_id for sid, session in loaded.items()}
    _load_complete = True
    return loaded


def mark_deleted(session_id: str) -> None:
    """Mark a session for deletion on the next ``save_sessions``.

    The caller removes it from the in-memory dict; the mark is what authorizes
    removing the durable row. Owned sessions are refused at save time.
    """
    with _save_lock:
        _pending_deletes.add(session_id)


def delete_owned(session_id: str, owner_id: str) -> bool:
    """Delete one owned session's row, only if ``owner_id`` matches.

    The caller removes the session from the in-memory dict BEFORE calling
    this, so a concurrent save cannot re-upsert it after the delete.
    """
    global _last_digests, _last_owners

    backend = get_session_backend()
    with _save_lock:
        if not backend.delete_owned(session_id, owner_id):
            return False
        _last_digests.pop(session_id, None)
        _last_owners.pop(session_id, None)
        _pending_deletes.discard(session_id)
        return True


def save_sessions(sessions: dict[str, SessionData]) -> bool:
    """Persist the sessions that changed since the last write.

    Best-effort by contract: a persistence failure is logged, never raised,
    because it must not be the reason an audio request fails. What the backends
    report back decides whether a change is considered done, though -- see the
    digest docstring above.

    Returns ``True`` when every changed session's upsert was CONFIRMED (or
    nothing changed). Deletes are retried on their own and do not affect the
    result. Most callers ignore it; a caller that must know whether ONE
    session landed uses :func:`persist_session_confirmed`.
    """
    global _last_digests, _last_owners

    backend = get_session_backend()

    with _save_lock:
        changed: dict[str, dict[str, Any]] = {}
        digests: dict[str, str] = {}
        owners: dict[str, str | None] = {}
        for sid, session in sessions.items():
            payload = session.model_dump(mode="json")
            current = _digest(payload)
            digests[sid] = current
            owners[sid] = session.owner_id
            if _last_digests.get(sid) != current:
                changed[sid] = payload

        live = set(sessions)
        # A marked id that is live again was re-created; its mark is stale.
        _pending_deletes.difference_update(live)

        unmarked = set(_last_digests) - live - _pending_deletes
        if unmarked:
            # Absence alone never deletes. The row stays in the backend and
            # the next load brings it back; its digest is simply forgotten.
            logger.warning(
                "Session(s) %s left the in-memory store without a delete "
                "mark; keeping their stored rows.",
                ", ".join(sorted(unmarked)),
            )

        owned = {sid for sid in _pending_deletes if _last_owners.get(sid)}
        if owned:
            logger.warning(
                "Refusing to delete owned session(s) %s marked for deletion; "
                "owned sessions are removed only by delete_owned.",
                ", ".join(sorted(owned)),
            )
            _pending_deletes.difference_update(owned)

        # `settled` is what we will BELIEVE is persisted once this call returns.
        # Anything unconfirmed keeps its previous digest so the next save
        # retries it, instead of being written off as done.
        settled = dict(digests)

        upserts_confirmed = True
        if changed and not backend.upsert_many(changed):
            upserts_confirmed = False
            for sid in changed:
                settled.pop(sid, None)

        doomed = set(_pending_deletes)
        if doomed and not _load_complete:
            # The in-memory view may be missing sessions that are still stored.
            # Deleting on that evidence is how one timeout wipes the table.
            logger.warning(
                "Deferring the removal of %d session(s) (%s): the last full "
                "load did not succeed, so this in-memory view cannot prove "
                "they are really gone. Retried on a later save.",
                len(doomed),
                ", ".join(sorted(doomed)),
            )
        elif doomed and backend.delete_many(doomed):
            _pending_deletes.difference_update(doomed)

        _last_digests = settled
        _last_owners = owners
        return upserts_confirmed


def persist_session_confirmed(
    sessions: dict[str, SessionData], session_id: str
) -> bool:
    """Save, then report whether ``session_id`` in its CURRENT form is stored.

    ``True`` only when the digest the backend confirmed matches the session as
    it is now, so a failed upsert of this session (or one of a batch it was in)
    reads as ``False``. A session missing from ``sessions`` is never confirmed.
    """
    save_sessions(sessions)
    with _save_lock:
        session = sessions.get(session_id)
        if session is None:
            return False
        current = _digest(session.model_dump(mode="json"))
        return _last_digests.get(session_id) == current


def forget_session(sessions: dict[str, SessionData], session_id: str) -> bool:
    """Roll ONE just-created session back: memory and durable row together.

    For a request that created a session and then could not make it durable
    (the upload's persist failure). ``save_sessions`` cannot do this: a failed
    upsert never records a digest, so absence alone would never delete a row
    that may have landed anyway (a timeout after the commit).

    The in-memory ``pop`` happens INSIDE ``_save_lock``: popping first would let
    a concurrent ``save_sessions`` read the session between the delete and the
    pop and resurrect the row. Owned sessions go through the backend's
    ``delete_owned`` with their own owner, anonymous ones through
    ``delete_many``; either way the backend's ownership filter still applies.

    Deliberately bypasses the ``_load_complete`` pruning guard: this is a
    targeted delete of a session the caller just created, not a prune over an
    incomplete view.

    Returns ``True`` only when the backend CONFIRMED the delete. ``False``
    means the row may still exist and the caller must say so.
    """
    backend = get_session_backend()  # outside the lock, same order as save_sessions

    with _save_lock:
        session = sessions.pop(session_id, None)
        owner_id = session.owner_id if session is not None else _last_owners.get(session_id)
        if owner_id:
            ok = backend.delete_owned(session_id, owner_id)
        else:
            ok = backend.delete_many([session_id])
        if ok:
            _last_digests.pop(session_id, None)
            _last_owners.pop(session_id, None)
            _pending_deletes.discard(session_id)
        return ok