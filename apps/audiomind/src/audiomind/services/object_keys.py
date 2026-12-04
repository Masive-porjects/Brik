"""R2 object keys for session artifacts (R1.22k).

Session artifacts (masters, mixes, agent outputs, change reports) are stored
at ``{scope}/{session_id}/{uuid4}/{kind}/{filename}``:

* ``scope`` is an opaque, stable owner token (:func:`owner_scope`: truncated
  HMAC-SHA256 of the owner id under a server secret, never the id in clear),
  ``demo`` for an anonymous demo session, or
  ``legacy`` for an unowned session persisted before ownership existed (kept
  apart so a future demo-retention sweep can never reach it);
* the random UUID4 makes the key impossible to derive from the session id, so
  knowing a session id never addresses its audio in the bucket.

Every write mints a new key. The key that was written is stored on the session
or in the job result and is the only one ever read back: no reader rebuilds a
key from the session id.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from typing import Any

from audiomind.config import settings
from audiomind.services import storage

DEMO_SCOPE = "demo"
LEGACY_SCOPE = "legacy"

#: Minimum length of ``settings.object_key_secret`` in a real deployment.
MIN_SECRET_LENGTH = 32
#: Hex characters kept from the HMAC (128 bits).
SCOPE_HEX_LENGTH = 32
#: Used only when R2 is not configured: no key ever reaches a bucket then.
_DEV_ONLY_SECRET = "audiomind-dev-only-object-key-secret-not-for-r2"


def _scope_secret() -> bytes:
    secret = settings.object_key_secret
    if len(secret) >= MIN_SECRET_LENGTH:
        return secret.encode("utf-8")
    if settings.r2_is_configured:
        # Fail closed: a real bucket never gets a key with a clear user id.
        raise storage.StorageError(
            "AUDIOMIND_OBJECT_KEY_SECRET is missing or shorter than "
            f"{MIN_SECRET_LENGTH} characters; refusing to build an R2 key"
        )
    return _DEV_ONLY_SECRET.encode("utf-8")


def owner_scope(owner_id: str) -> str:
    """Opaque, stable key scope for ``owner_id`` (Bloque 2 U2)."""
    digest = hmac.new(_scope_secret(), owner_id.encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()[:SCOPE_HEX_LENGTH]


def session_object_key(
    session_id: str,
    owner_id: str | None,
    is_demo: bool,
    kind: str,
    filename: str,
) -> str:
    """A fresh, owner-scoped key for one artifact of ``session_id``."""
    if owner_id:
        scope = owner_scope(owner_id)
    elif is_demo:
        scope = DEMO_SCOPE
    else:
        scope = LEGACY_SCOPE
    return storage.build_key(scope, session_id, str(uuid.uuid4()), kind, filename)


def project_asset_key(owner_id: str, project_id: str, *parts: str) -> str:
    """Key of one project asset: ``{owner_scope}/projects/{project_id}/...`` (Bloque 3B S2a).

    Every key written into ``audio_assets`` is minted here, so it lies in the
    owner's opaque scope and :func:`belongs_to_owner` accepts it.
    """
    return storage.build_key(owner_scope(owner_id), "projects", project_id, *parts)


def beats_prefix(owner_id: str) -> str:
    """Prefix of every saved beat of ``owner_id``: ``{owner_scope}/beats/`` (ND5)."""
    return storage.build_key(owner_scope(owner_id), "beats") + "/"


def beat_object_key(owner_id: str, beat_id: str, filename: str) -> str:
    """Key of one saved-beat object: ``{owner_scope}/beats/{beat_id}/{filename}`` (ND5)."""
    return storage.build_key(owner_scope(owner_id), "beats", beat_id, filename)


def belongs_to_owner(key: str | None, owner_id: str | None) -> bool:
    """Whether ``key`` lies in the opaque scope of ``owner_id`` (Bloque 3B S2a).

    RLS lets a user write any ``r2_key`` into their own ``audio_assets`` row,
    and the backend signs and downloads those keys with service credentials.
    Every reader of such a key checks it here BEFORE signing or downloading:
    another user's scope, ``demo``/``legacy`` and the unscoped ``projects/...``
    layout of keys minted before this check are all rejected. A missing scope
    secret (fail closed in :func:`_scope_secret`) rejects every key.
    """
    if not key or not owner_id:
        return False
    try:
        scope = owner_scope(owner_id)
    except storage.StorageError:
        return False
    return key.startswith(scope + "/")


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
