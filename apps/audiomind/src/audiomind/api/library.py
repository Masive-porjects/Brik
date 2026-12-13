"""Library master download, signed by the backend (album-flow-and-download-gating S2).

"el usuario administrador permitirá descargar en todo lado, pero el usuario
normal no podrá descargar nada". The library's consolidated masters live in
Supabase Storage. The browser used to sign their download URL itself, so only
the UI kept a common user from downloading. ``GET /api/library/masters/download``
signs it here instead: after the admin gate, and only for a path inside the
caller's own folder (``{user_id}/...``, how the DSP worker stores masters).

``DELETE /api/library/tracks/{track_id}`` removes a library track for its
owner (every role): once the buckets refuse reads to non-admins
(``supabase/pending-migrations/20261213120000_storage_audio_admin_read_only.sql``)
the browser cannot remove the files itself.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel

from audiomind.api.admin_gate import require_full_access
from audiomind.api.auth import UserContext, get_user_context
from audiomind.config import settings
from audiomind.services import supabase_client

router = APIRouter(prefix="/library", tags=["library"])

logger = logging.getLogger(__name__)

#: An original kept in R2 is not in Supabase Storage.
_R2_PREFIX = "r2:"

#: A master path kept in the originals bucket carries this prefix.
_ORIGINALS_PREFIX = "audio-originals:"

#: Characters a stored master key never has; storage would reinterpret them.
_UNSAFE_KEY_CHARS = frozenset("%\\?#")

#: How long the signed download URL lives.
DOWNLOAD_TTL_SECONDS = 300

_NOT_FOUND = "Master no encontrado."
_UNAVAILABLE = "Las descargas de la biblioteca no están disponibles ahora."


class LibraryDownloadOut(BaseModel):
    url: str
    expires_in: int


def _service_client() -> Any:
    """Service-role client: storage is read here, never with the caller's key."""
    if not settings.supabase_service_role_key.strip():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNAVAILABLE)
    client = supabase_client.get_supabase_client()
    if client is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNAVAILABLE)
    return client


def _user_client(ctx: UserContext) -> Any:
    """The caller's own token: RLS shows only their rows."""
    client = supabase_client.get_supabase_client(ctx.token) if ctx.token else None
    if client is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNAVAILABLE)
    return client


def _owned_location(path: str, user_id: str) -> tuple[str, str]:
    """``(bucket, key)`` of a master path in the caller's own folder, else 404."""
    location = _location(path, user_id)
    if location is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND)
    return location


def _location(path: str, user_id: str) -> tuple[str, str] | None:
    """``(bucket, key)`` of a stored path in the caller's own folder, else ``None``."""
    bucket = settings.supabase_masters_bucket
    key = path
    if key.startswith(_ORIGINALS_PREFIX):
        bucket = settings.supabase_originals_bucket
        key = key[len(_ORIGINALS_PREFIX) :]
    # The storage client decodes percent-escapes and resolves ".." again
    # after this check: a key with any of these characters is never signed.
    if any(ch in key for ch in _UNSAFE_KEY_CHARS):
        return None
    parts = key.split("/")
    if len(parts) < 2 or parts[0] != user_id or any(p in ("", ".", "..") for p in parts):
        return None
    return bucket, key


def _signed_url(result: Any) -> str | None:
    if isinstance(result, dict):
        url = result.get("signedURL") or result.get("signedUrl")
        return url if isinstance(url, str) and url else None
    return None


@router.get(
    "/masters/download",
    response_model=LibraryDownloadOut,
    dependencies=[Depends(require_full_access)],
)
def download_library_master(
    ctx: Annotated[UserContext, Depends(get_user_context)],
    path: Annotated[str, Query(min_length=1, max_length=512)],
    filename: Annotated[str, Query(min_length=1, max_length=255)],
) -> LibraryDownloadOut:
    """A short-lived URL that downloads one of the caller's library masters."""
    bucket, key = _owned_location(path, ctx.user_id)
    try:
        result = _service_client().storage.from_(bucket).create_signed_url(
            key, DOWNLOAD_TTL_SECONDS, {"download": filename}
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - storage says the object is missing or unreachable
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND) from exc
    url = _signed_url(result)
    if url is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND)
    return LibraryDownloadOut(url=url, expires_in=DOWNLOAD_TTL_SECONDS)


def _rows(resp: Any) -> list[dict[str, Any]]:
    data = getattr(resp, "data", None) or []
    return [row for row in data if isinstance(row, dict)]


@router.delete("/tracks/{track_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_library_track(
    track_id: uuid.UUID,
    ctx: Annotated[UserContext, Depends(get_user_context)],
) -> Response:
    """Delete one of the caller's library tracks, its masters and its files.

    The caller's token reads the track and its masters (RLS: owner only, a
    foreign id is 404) and deletes the row (masters cascade). The files are
    removed afterwards with the service role, only inside the caller's own
    folder; a failed removal is logged and never resurrects the track.
    """
    user = _user_client(ctx)
    tid = str(track_id)
    tracks = _rows(user.table("tracks").select("id, storage_path").eq("id", tid).execute())
    if not tracks:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Canción no encontrada.")
    masters = _rows(user.table("masters").select("storage_path").eq("track_id", tid).execute())

    paths = [m.get("storage_path") for m in masters]
    original = tracks[0].get("storage_path")
    if isinstance(original, str) and not original.startswith(_R2_PREFIX):
        # A legacy original lives in the originals bucket, with or without the prefix.
        paths.append(original if original.startswith(_ORIGINALS_PREFIX) else _ORIGINALS_PREFIX + original)

    by_bucket: dict[str, list[str]] = {}
    for path in paths:
        location = _location(path, ctx.user_id) if isinstance(path, str) else None
        if location is None:
            continue
        by_bucket.setdefault(location[0], []).append(location[1])

    user.table("tracks").delete().eq("id", tid).execute()

    if by_bucket:
        try:
            storage = _service_client().storage
            for bucket, keys in by_bucket.items():
                storage.from_(bucket).remove(keys)
        except Exception:  # noqa: BLE001 - the row is gone; files are cleaned up best effort
            logger.warning("library delete: could not remove the files of track %s", tid, exc_info=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
