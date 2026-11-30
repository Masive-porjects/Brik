"""Supabase client integration for AudioMind worker and API.

Provides typed access to Supabase Storage and Postgres tables for
stateless DSP processing, decoupling the mastering engine from in-memory
sessions and enabling cloud-native workflow execution.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from storage3.exceptions import StorageApiError
from supabase import Client, ClientOptions, create_client

from audiomind.config import settings
from audiomind.services.safe_fetch import UnsafeURLError, fetch_bytes

logger = logging.getLogger(__name__)

# Cached default client instance
_default_client: Client | None = None


def _admin_key() -> str | None:
    """Service-role key only. Anon is never a fallback for admin/worker paths."""
    key = settings.supabase_service_role_key.strip()
    return key or None


def _create_user_client(url: str, token: str) -> Client | None:
    """Build a user-scoped client without passing the JWT as the project key.

    ``create_client``'s second argument is the project api key. The user JWT
    belongs only in the Authorization header, where PostgREST and Auth can
    resolve it as the caller identity for RLS and ``auth.get_user(jwt)``.
    """
    key = settings.supabase_anon_key.strip()
    if not key:
        return None

    options = ClientOptions(
        headers={**ClientOptions().headers, "Authorization": f"Bearer {token}"}
    )
    try:
        return create_client(url, key, options)
    except Exception as e:
        # Log the exception TYPE only: constructor errors can echo arguments,
        # and the user JWT must never reach a log sink.
        logger.warning("Failed to initialize token-specific Supabase client: %s", type(e).__name__)
        return None


def _create_admin_client(url: str, key: str) -> Client | None:
    """Build the unchanged service-role admin/worker client."""
    try:
        return create_client(url, key)
    except Exception as e:
        logger.error("Failed to initialize default Supabase client: %s", type(e).__name__)
        return None


def get_supabase_client(token: str | None = None) -> Client | None:
    """Single factory for Supabase clients.

    With a token, the client uses the project publishable key as ``apikey`` and
    the user JWT as the bearer credential, so RLS enforces ownership. Without a
    token, this is an explicit admin/worker client built from the service role
    key. There is deliberately no silent anon fallback: an unconfigured worker
    must fail closed instead of querying with weaker credentials. User-facing
    callers must use ``get_user_supabase_client``.
    """
    global _default_client

    url = settings.supabase_url.strip()
    if not url:
        return None

    if token:
        return _create_user_client(url, token.strip())

    key = _admin_key()
    if not key:
        return None

    if _default_client is None:
        _default_client = _create_admin_client(url, key)
        if _default_client is None:
            return None
        logger.info("Supabase client initialized successfully against %s", url)

    return _default_client


def get_user_supabase_client(token: str | None) -> Client | None:
    """Client for user-facing endpoints. Never escalates to service_role.

    A missing token returns ``None``; callers treat that as an auth failure
    (or as the explicit dev fallback) instead of silently reading every row.
    """
    if not token or not token.strip():
        return None
    return get_supabase_client(token.strip())


def get_admin_supabase_client() -> Client | None:
    """Client for workers and admin operations that intentionally bypass RLS."""
    return get_supabase_client()


def download_storage_file(
    source: str,
    bucket: str | None = None,
    client: Client | None = None,
) -> bytes:
    """Download audio file bytes from an HTTP/signed URL or Supabase Storage path.

    Parameters
    ----------
    source:
        Either a full HTTP/HTTPS URL (e.g., signed URL) or a storage path within
        the specified bucket (e.g., ``userId/trackId.wav``).
    bucket:
        Supabase bucket name (defaults to ``settings.supabase_originals_bucket``).
    client:
        Optional Supabase client. If None, `get_supabase_client()` is used.
    """
    # 1. Approved HTTPS storage URL (pre-signed R2/Supabase references only).
    #    Client-controlled URLs go through the shared fetch boundary, never an
    #    unrestricted httpx request.
    if source.startswith(("http://", "https://")):
        logger.info("Downloading audio via approved HTTPS URL: %s...", source[:60])
        try:
            return fetch_bytes(source)
        except UnsafeURLError as exc:
            raise RuntimeError(str(exc)) from exc

    # 2. Supabase Storage download
    resolved_bucket = bucket or settings.supabase_originals_bucket
    target_client = client or get_supabase_client()
    if target_client is None:
        raise RuntimeError(
            "Supabase client is not configured and source is not an HTTP URL."
        )

    clean_path = source
    # Strip optional prefix like "audio-originals:"
    if ":" in clean_path and not clean_path.startswith("http"):
        clean_path = clean_path.split(":", 1)[1]

    logger.info(
        "Downloading from Supabase Storage: bucket=%s path=%s",
        resolved_bucket,
        clean_path,
    )
    data = target_client.storage.from_(resolved_bucket).download(clean_path)
    return data


def upload_storage_file(
    file_bytes: bytes,
    destination_path: str,
    bucket: str | None = None,
    content_type: str = "audio/wav",
    client: Client | None = None,
) -> str:
    """Upload audio file bytes directly to Supabase Storage.

    Returns the clean destination storage path.
    """
    resolved_bucket = bucket or settings.supabase_masters_bucket
    target_client = client or get_supabase_client()
    if target_client is None:
        raise RuntimeError("Supabase client is not configured for storage upload.")

    clean_path = destination_path
    if ":" in clean_path and not clean_path.startswith("http"):
        clean_path = clean_path.split(":", 1)[1]

    clean_path = clean_path.lstrip("/")

    logger.info(
        "Uploading to Supabase Storage: bucket=%s path=%s (%d bytes)",
        resolved_bucket,
        clean_path,
        len(file_bytes),
    )

    target_client.storage.from_(resolved_bucket).upload(
        path=clean_path,
        file=file_bytes,
        file_options={"content-type": content_type, "upsert": "true"},
    )
    return clean_path


class StorageObjectState(StrEnum):
    """Internal outcome of a real Supabase Storage readback."""

    CONFIRMED = "confirmed"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class StorageObjectConfirmation:
    """Evidence returned by the Storage object-info readback."""

    status: StorageObjectState
    path: str | None = None
    size_bytes: int | None = None


def confirm_storage_object(
    client: Client,
    path: str,
    *,
    bucket: str | None = None,
) -> StorageObjectConfirmation:
    """Confirm an object through the installed Storage SDK's ``info`` call.

    ``create_signed_url`` is deliberately not used: a signed URL can be minted
    for a path without proving that an object exists. This is a Supabase
    Storage operation only; no R2 API is involved.

    A missing object, a zero-byte object or a path mismatch are known failures.
    Transport errors and unrecognised payloads stay UNKNOWN instead of being
    silently promoted to success or to a definite failure.
    """
    resolved_bucket = bucket or settings.supabase_masters_bucket
    clean_path = path
    if ":" in clean_path and not clean_path.startswith("http"):
        clean_path = clean_path.split(":", 1)[1]
    clean_path = clean_path.lstrip("/")

    try:
        info = client.storage.from_(resolved_bucket).info(clean_path)
    except StorageApiError as exc:
        missing = str(exc.status) in {"400", "404"} or str(exc.code).lower() in {
            "404",
            "notfound",
            "not_found",
        }
        state = StorageObjectState.FAILED if missing else StorageObjectState.UNKNOWN
        return StorageObjectConfirmation(status=state)
    except Exception:
        return StorageObjectConfirmation(status=StorageObjectState.UNKNOWN)

    if not isinstance(info, dict):
        return StorageObjectConfirmation(status=StorageObjectState.UNKNOWN)

    reported_path = info.get("name") or info.get("path")
    if not isinstance(reported_path, str) or reported_path.lstrip("/") != clean_path:
        return StorageObjectConfirmation(status=StorageObjectState.FAILED)

    metadata = info.get("metadata")
    raw_size = metadata.get("size") if isinstance(metadata, dict) else info.get("size")
    if isinstance(raw_size, bool) or not isinstance(raw_size, (int, str)):
        return StorageObjectConfirmation(status=StorageObjectState.UNKNOWN)
    try:
        size = int(raw_size)
    except (TypeError, ValueError):
        return StorageObjectConfirmation(status=StorageObjectState.UNKNOWN)
    if size <= 0:
        return StorageObjectConfirmation(status=StorageObjectState.FAILED)

    return StorageObjectConfirmation(
        status=StorageObjectState.CONFIRMED,
        path=clean_path,
        size_bytes=size,
    )


_UNIQUE_VIOLATION = "23505"


class MasterRecordConflictError(RuntimeError):
    """A new master row collided with an existing primary key."""


class MasterRecordUnconfirmedError(RuntimeError):
    """The INSERT response did not prove that the master row exists."""


class MasterPublishUnconfirmedError(RuntimeError):
    """The conditional pending -> completed UPDATE did not prove publication."""


class MasterFinalizationError(RuntimeError):
    """The private RPC could not be invoked or returned an unusable payload."""


class MasterFinalizationStatus(StrEnum):
    """Outcome of the private, transactional finalization RPC.

    ``UNKNOWN`` is deliberately separate: an ambiguous transport result is
    never folded into ``SUCCESS``. The caller may recover the persisted outcome
    with :func:`recover_master_finalization` instead of guessing.
    """

    SUCCESS = "success"
    ALREADY_FINALIZED = "already_finalized"
    REJECTED = "rejected"
    ERROR = "error"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class MasterFinalizationResult:
    """Typed outcome of a finalization RPC invocation."""

    status: MasterFinalizationStatus
    master_id: str | None = None
    job_status: str | None = None
    reason: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status in {
            MasterFinalizationStatus.SUCCESS,
            MasterFinalizationStatus.ALREADY_FINALIZED,
        }


def _call_rpc(client: Client, name: str, params: dict[str, Any]) -> dict[str, Any]:
    try:
        response = client.rpc(name, params).execute()
    except Exception as exc:
        raise MasterFinalizationError(
            f"{name} failed: {type(exc).__name__}: {exc}"
        ) from exc
    data = getattr(response, "data", None)
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError as exc:
            raise MasterFinalizationError(f"{name} returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise MasterFinalizationError(f"{name} returned an unverifiable payload")
    return data


def _parse_finalization(data: dict[str, Any]) -> MasterFinalizationResult:
    raw_status = data.get("status")
    try:
        status = MasterFinalizationStatus(str(raw_status))
    except ValueError:
        return MasterFinalizationResult(
            status=MasterFinalizationStatus.UNKNOWN,
            reason=f"unrecognized RPC status {raw_status!r}",
        )
    payload_master = data.get("master") or {}
    master_id = (
        payload_master.get("id")
        if isinstance(payload_master, dict)
        else data.get("master_id")
    )
    payload_job = data.get("job") or {}
    job_status = (
        payload_job.get("status")
        if isinstance(payload_job, dict)
        else data.get("job_status")
    )
    return MasterFinalizationResult(
        status=status,
        master_id=str(master_id) if master_id is not None else None,
        job_status=str(job_status) if job_status is not None else None,
        reason=data.get("reason"),
    )


def _missing_identity(
    *,
    job_id: str,
    authority_generation: int,
    operation_id: str,
    master_id: str,
    user_id: str,
    track_id: str,
) -> str | None:
    """Reject an absent or empty finalization identity before any RPC call.

    The two fencing fields must be copied from the worker's ``AuthorityToken``;
    neither they nor the identity fields may come from a later read of the row.
    """
    if not isinstance(job_id, str) or not job_id.strip():
        return "finalization requires a job_id"
    if (
        isinstance(authority_generation, bool)
        or not isinstance(authority_generation, int)
        or authority_generation < 1
    ):
        return "finalization requires a positive authority_generation from the token"
    if not isinstance(operation_id, str) or not operation_id.strip():
        return "finalization requires an operation_id from the token"
    if not isinstance(master_id, str) or not master_id.strip():
        return "finalization requires a master_id"
    if not isinstance(user_id, str) or not user_id.strip():
        return "finalization requires a user_id"
    if not isinstance(track_id, str) or not track_id.strip():
        return "finalization requires a track_id"
    return None


def finalize_master_record(
    client: Client,
    *,
    job_id: str,
    authority_generation: int,
    operation_id: str,
    master_id: str,
    user_id: str,
    track_id: str,
    status: str,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> MasterFinalizationResult:
    """Finish the job, publish the master and write the outbox in one RPC.

    ``authority_generation`` and ``operation_id`` are the exact fields of the
    creation-issued ``AuthorityToken`` carried by the worker; a missing or
    empty value is rejected here, before any network call. The private
    PostgreSQL function re-checks ownership, generation, lease, job-master
    linkage and pending status before committing. A stale worker cannot reach
    any of those writes. Transport failures never become success.
    """
    missing = _missing_identity(
        job_id=job_id,
        authority_generation=authority_generation,
        operation_id=operation_id,
        master_id=master_id,
        user_id=user_id,
        track_id=track_id,
    )
    if missing is not None:
        return MasterFinalizationResult(
            status=MasterFinalizationStatus.ERROR,
            master_id=master_id,
            reason=missing,
        )
    try:
        data = _call_rpc(
            client,
            "rb7_finalize_master",
            {
                "p_job_id": job_id,
                "p_authority_generation": authority_generation,
                "p_operation_id": operation_id,
                "p_master_id": master_id,
                "p_user_id": user_id,
                "p_track_id": track_id,
                "p_status": status,
                "p_result": result or {},
                "p_error": error,
            },
        )
    except Exception as exc:
        return MasterFinalizationResult(
            status=MasterFinalizationStatus.ERROR,
            master_id=master_id,
            reason=f"{type(exc).__name__}: {exc}",
        )
    return _parse_finalization(data)


def recover_master_finalization(
    client: Client,
    *,
    job_id: str,
    authority_generation: int,
    operation_id: str,
    master_id: str,
    user_id: str,
    track_id: str,
    event_type: str = "master_job_completed",
) -> MasterFinalizationResult:
    """Read the persisted outcome after an ambiguous finalization response.

    Recovery is strictly read-only. It presents the token's two fencing fields
    plus the full finalization identity so the guarded RPC cannot report a
    committed publication for a different job, operation, owner, track or
    outbox event. Missing or empty identity values are rejected locally.
    """
    missing = _missing_identity(
        job_id=job_id,
        authority_generation=authority_generation,
        operation_id=operation_id,
        master_id=master_id,
        user_id=user_id,
        track_id=track_id,
    )
    if missing is not None:
        return MasterFinalizationResult(
            status=MasterFinalizationStatus.ERROR,
            master_id=master_id,
            reason=missing,
        )
    if not isinstance(event_type, str) or not event_type.strip():
        return MasterFinalizationResult(
            status=MasterFinalizationStatus.ERROR,
            master_id=master_id,
            reason="finalization requires an event_type",
        )
    try:
        data = _call_rpc(
            client,
            "rb7_get_finalization_fenced",
            {
                "p_job_id": job_id,
                "p_authority_generation": authority_generation,
                "p_operation_id": operation_id,
                "p_master_id": master_id,
                "p_user_id": user_id,
                "p_track_id": track_id,
                "p_event_type": event_type,
            },
        )
    except Exception as exc:
        return MasterFinalizationResult(
            status=MasterFinalizationStatus.ERROR,
            master_id=master_id,
            reason=f"{type(exc).__name__}: {exc}",
        )
    parsed = _parse_finalization(data)
    if parsed.status is MasterFinalizationStatus.SUCCESS:
        return parsed
    if (
        parsed.status is MasterFinalizationStatus.REJECTED
        and parsed.reason == "pending"
    ):
        return MasterFinalizationResult(
            status=MasterFinalizationStatus.UNKNOWN,
            master_id=master_id,
            reason="finalization has not been persisted yet",
        )
    return parsed


def insert_master_record(
    client: Client,
    record: dict[str, Any],
) -> dict[str, Any]:
    """Insert a new master record in `public.masters`.

    Always a plain INSERT, never an upsert: the worker writes with the
    service-role key, so an upsert keyed on ``id`` would let a colliding id
    overwrite another user's row. A duplicate primary key raises
    ``MasterRecordConflictError``; every other error propagates unchanged.
    An empty or ambiguous response is not a confirmation and never falls back
    to echoing the submitted record.
    """
    try:
        response = client.table("masters").insert(record).execute()
    except Exception as exc:
        if getattr(exc, "code", None) == _UNIQUE_VIOLATION:
            raise MasterRecordConflictError(
                "master id already exists; refusing to overwrite"
            ) from exc
        raise

    data = getattr(response, "data", None)
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
        row = dict(data[0])
        if row.get("id") == record.get("id"):
            return row
    raise MasterRecordUnconfirmedError(
        "master insert did not return exactly one confirmed row"
    )


def update_track_status(
    client: Client,
    track_id: str,
    status: str,
) -> None:
    """Update track status in `public.tracks` table."""
    try:
        client.table("tracks").update({"status": status}).eq("id", track_id).execute()
    except Exception as e:
        logger.warning(
            "Could not update track %s status to '%s': %s", track_id, status, e
        )


def log_track_event(
    client: Client,
    user_id: str,
    track_id: str,
    event_type: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Record an audit entry in `public.track_events`."""
    try:
        client.table("track_events").insert(
            {
                "user_id": user_id,
                "track_id": track_id,
                "event_type": event_type,
                "details": details or {},
            }
        ).execute()
    except Exception as e:
        logger.warning(
            "Could not log track event '%s' for track %s: %s",
            event_type,
            track_id,
            e,
        )
