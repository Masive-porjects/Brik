"""R2 object keys for session artifacts (R1.22k).

Session artifacts (masters, mixes, agent outputs, change reports) are stored
at ``{scope}/{session_id}/{uuid4}/{kind}/{filename}``:

* ``scope`` is the owner's user id, ``demo`` for an anonymous demo session, or
  ``legacy`` for an unowned session persisted before ownership existed (kept
  apart so a future demo-retention sweep can never reach it);
* the random UUID4 makes the key impossible to derive from the session id, so
  knowing a session id never addresses its audio in the bucket.

Every write mints a new key. The key that was written is stored on the session
or in the job result and is the only one ever read back: no reader rebuilds a
key from the session id.
"""

from __future__ import annotations

import uuid
from typing import Any

from audiomind.services import storage

DEMO_SCOPE = "demo"
LEGACY_SCOPE = "legacy"


def session_object_key(
    session_id: str,
    owner_id: str | None,
    is_demo: bool,
    kind: str,
    filename: str,
) -> str:
    """A fresh, owner-scoped key for one artifact of ``session_id``."""
    if owner_id:
        scope = owner_id
    elif is_demo:
        scope = DEMO_SCOPE
    else:
        scope = LEGACY_SCOPE
    return storage.build_key(scope, session_id, str(uuid.uuid4()), kind, filename)


def strip_storage_keys(payload: Any) -> Any:
    """A copy of ``payload`` without object keys, for a client response.

    Drops every mapping entry named ``r2_key`` or ending in ``_r2_key``, at
    any depth (Bloque 2 U1). Clients reach audio through presigned URLs or
    authenticated routes, never by key.
    """
    if isinstance(payload, dict):
        return {
            k: strip_storage_keys(v)
            for k, v in payload.items()
            if not (isinstance(k, str) and (k == "r2_key" or k.endswith("_r2_key")))
        }
    if isinstance(payload, list):
        return [strip_storage_keys(item) for item in payload]
    return payload


def key_for_session(session_id: str, kind: str, filename: str) -> str:
    """:func:`session_object_key` for a session looked up by id.

    For background jobs that only carry the session id. A session that is no
    longer in memory is treated as unowned and not a demo (``legacy``).
    """
    # Lazy import: api.upload imports services that import this module.
    from audiomind.api.upload import sessions

    session = sessions.get(session_id)
    return session_object_key(
        session_id,
        session.owner_id if session else None,
        session.is_demo if session else False,
        kind,
        filename,
    )
