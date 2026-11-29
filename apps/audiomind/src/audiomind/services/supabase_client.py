"""Supabase client integration for AudioMind worker and API.

Provides typed access to Supabase Storage and Postgres tables for
stateless DSP processing, decoupling the mastering engine from in-memory
sessions and enabling cloud-native workflow execution.
"""

from __future__ import annotations

import logging
from typing import Any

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


def create_or_update_master_record(
    client: Client,
    record: dict[str, Any],
) -> dict[str, Any]:
    """Insert or upsert a master record in `public.masters`."""
    response = client.table("masters").upsert(record).execute()
    if response.data and isinstance(response.data, list) and len(response.data) > 0:
        item = response.data[0]
        if isinstance(item, dict):
            return dict(item)
    return record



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
