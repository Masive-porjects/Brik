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
import re
import uuid
from dataclasses import dataclass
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


#: A preset id or job id as a key segment: no separators, no dots, no case.
_SEGMENT_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
#: The input a preset master was rendered from (``models.audio.MasterSource``).
MASTER_SOURCES = frozenset({"original", "mix"})
_STEM_NAMES = frozenset({"drums", "bass", "other", "vocals"})
_SCOPE_RE = re.compile(rf"[0-9a-f]{{{SCOPE_HEX_LENGTH}}}")
_UUID_FILE_RE = re.compile(r"([0-9a-f-]{36})\.([a-z0-9]{1,5})")


def _is_canonical_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _check_segment(value: str, what: str) -> str:
    if not _SEGMENT_RE.fullmatch(value):
        raise ValueError(f"invalid {what} for an object key")
    return value


def _check_uuid(value: str, what: str) -> str:
    if not _is_canonical_uuid(value):
        raise ValueError(f"invalid {what} for an object key")
    return value


def project_master_key(
    owner_id: str, project_id: str, source: str, preset_id: str, object_id: str
) -> str:
    """Key of a chosen master: ``{scope}/projects/{pid}/master/{source}/{preset_id}/{oid}.wav``.

    The key is server-only, so it is where the preset and the source live (ND2).
    ``object_id`` is fresh per choice: a re-choice never overwrites the bytes an
    existing row points at. Raises ``ValueError`` for an unknown source or a
    segment outside the charset.
    """
    if source not in MASTER_SOURCES:
        raise ValueError("invalid master source for an object key")
    return project_asset_key(
        owner_id,
        _check_uuid(project_id, "project id"),
        "master",
        source,
        _check_segment(preset_id, "preset id"),
        f"{_check_uuid(object_id, 'object id')}.wav",
    )


def project_mix_key(owner_id: str, project_id: str, asset_id: str) -> str:
    """Key of a durable mix: ``{scope}/projects/{pid}/mix/{aid}.wav`` (ND4)."""
    return project_asset_key(
        owner_id,
        _check_uuid(project_id, "project id"),
        "mix",
        f"{_check_uuid(asset_id, 'asset id')}.wav",
    )


def project_reference_key(
    owner_id: str, project_id: str, preset_id: str, render_id: str
) -> str:
    """Cache key of a Crudo reference render (ND6), never an ``audio_assets`` row.

    ``{scope}/projects/{pid}/cache/reference/{preset_id}/{render_id}.wav``.
    """
    return project_asset_key(
        owner_id,
        _check_uuid(project_id, "project id"),
        "cache",
        "reference",
        _check_segment(preset_id, "preset id"),
        f"{_check_uuid(render_id, 'render id')}.wav",
    )


@dataclass(frozen=True, slots=True)
class AssetKeyInfo:
    """What a project asset key says about its object (ND2)."""

    role: str
    preset_id: str | None = None
    source: str | None = None


def _uuid_file(name: str, *, ext: str | None = None) -> bool:
    match = _UUID_FILE_RE.fullmatch(name)
    if match is None or not _is_canonical_uuid(match.group(1)):
        return False
    return ext is None or match.group(2) == ext


def _job_file(name: str) -> bool:
    stem, dot, ext = name.rpartition(".")
    return bool(dot) and ext == "wav" and _SEGMENT_RE.fullmatch(stem) is not None


def parse_asset_key(key: str | None) -> AssetKeyInfo | None:
    """Role, preset and source of a project asset key; ``None`` if unrecognised.

    Strict on purpose: the scope must be an owner token, the project id a
    canonical UUID, and the rest one of the layouts minted in this module or by
    the project routes and jobs. Anything else (another layout, a path trick,
    an unscoped legacy key, a session artifact) is ``None``, never a guess.
    Ownership is a separate check: :func:`belongs_to_owner`.
    """
    if not key:
        return None
    parts = key.split("/")
    if len(parts) < 4 or parts[1] != "projects":
        return None
    if not _SCOPE_RE.fullmatch(parts[0]) or not _is_canonical_uuid(parts[2]):
        return None
    rest = parts[3:]
    head, tail = rest[0], rest[1:]
    if len(tail) == 1:
        name = tail[0]
        if head in ("original", "stem", "master") and _uuid_file(name):
            return AssetKeyInfo(role=head)
        if head == "mix" and _uuid_file(name, ext="wav"):
            return AssetKeyInfo(role="mix")
        if head == "masters" and _job_file(name):
            return AssetKeyInfo(role="master")
        return None
    if len(tail) == 2 and head == "stems":
        job, name = tail
        stem, _, ext = name.rpartition(".")
        if _SEGMENT_RE.fullmatch(job) and ext == "wav" and stem in _STEM_NAMES:
            return AssetKeyInfo(role="stem")
        return None
    if len(tail) == 3 and head == "master":
        source, preset_id, name = tail
        if (
            source in MASTER_SOURCES
            and _SEGMENT_RE.fullmatch(preset_id)
            and _uuid_file(name, ext="wav")
        ):
            return AssetKeyInfo(role="master", preset_id=preset_id, source=source)
        return None
    if len(tail) == 3 and head == "cache" and tail[0] == "reference":
        _, preset_id, name = tail
        if _SEGMENT_RE.fullmatch(preset_id) and _uuid_file(name, ext="wav"):
            return AssetKeyInfo(role="reference", preset_id=preset_id)
        return None
    return None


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
