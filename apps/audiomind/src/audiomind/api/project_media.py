"""Signed media and the chosen master of a project (Bloque 3B unit B3).

* ``GET  /api/projects/{project_id}/media`` -> ``{url, expires_in}``: a
  short-lived URL signed for R2 (never the API host), so the Studio players
  stop using blobs and re-sign on a 403 or on expiry. The key is resolved on
  the server, from an asset row (``asset_id``) or from the project's open DSP
  session (``kind=original|master|mix|reference``), and it is signed only when
  it lies in the caller's opaque scope (:func:`object_keys.belongs_to_owner`).
* ``POST /api/projects/{project_id}/masters`` ``{preset_id, source}`` ->
  ``AssetOut``: owner decision 3, only the chosen (consolidated or downloaded)
  master is a durable asset; every other preset render stays cache. Each
  choice copies the session's render server-side to a NEW object
  ``{scope}/projects/{pid}/master/{source}/{preset_id}/{choice_id}.wav``, then
  ONE ``audio_assets`` row per (original, preset, source) is upserted by the service role
  to point at it. The bytes a row points at are never overwritten.

Ownership is the project row read with the caller's token
(:func:`projects._get_owned_project`), so another user's project and a
soft-deleted one are both 404. These routes never open a DSP session: without
one the answer is 409 ``session_not_open``. Responses never carry a key.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from audiomind.api.admin_gate import require_full_access
from audiomind.api.auth import UserContext, get_user_context
from audiomind.api.mastering import _reference_output_path
from audiomind.api.project_sessions import _confirmed_original
from audiomind.api.projects import (
    AssetOut,
    _asset_out,
    _client_for,
    _data,
    _get_owned_asset,
    _get_owned_project,
    _key_writer,
)
from audiomind.api.stem_assets import stored_stem_keys
from audiomind.api.upload import sessions
from audiomind.models.audio import MasterSource, ProcessingStatus, SessionData
from audiomind.processing.presets import PRESET_CHAINS
from audiomind.processing.splitter import STEM_NAMES
from audiomind.services import object_keys, session_fencing, storage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["projects"])

MediaKind = Literal["original", "master", "mix", "reference", "stem"]

#: Same charset as a preset segment of an object key (no path tricks).
_PRESET_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"

#: uuid5 namespaces: a chosen master's asset id is a pure function of
#: (project, preset, source), and a reference cache key of (session, preset)
#: without the session id appearing in the key (it travels in signed URLs).
_MASTER_ASSET_NAMESPACE = uuid.UUID("6f1d3c1e-5b8a-4f0e-9a51-3b0f7f4d2c11")
_REFERENCE_NAMESPACE = uuid.UUID("0b6c2f7a-8d4e-4a37-b1c5-94e2d6a1f803")

_URL_EXPIRES_SECONDS = storage.MAX_PRESIGNED_READ_SECONDS

_PROJECT_NOT_FOUND = "Proyecto no encontrado."
_MEDIA_NOT_FOUND = "Archivo no encontrado."
_SIGN_FAILED = "No se pudo generar el enlace del audio. Prueba de nuevo."
_COPY_FAILED = "No se pudo guardar el master. Prueba de nuevo."
_REGISTER_FAILED = "No se pudo registrar el master."

#: Machine codes (409 ``detail``) the Studio branches on.
SESSION_NOT_OPEN = "session_not_open"
NOT_READY = "not_ready"
STALE_RENDER = "stale_render"


class MediaUrlOut(BaseModel):
    """A signed R2 URL. Re-ask the route on a 403 or before ``expires_in``."""

    url: str
    expires_in: int


class ChooseMasterIn(BaseModel):
    preset_id: str = Field(pattern=_PRESET_PATTERN)
    source: MasterSource = "original"


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _owned_project(client: Any, project_id: str, user_id: str) -> None:
    # Canonical form only: the id becomes a key segment (object_keys checks it).
    if not _is_uuid(project_id) or str(uuid.UUID(project_id)) != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _PROJECT_NOT_FOUND)
    _get_owned_project(client, project_id, user_id)


def _live_session(project_id: str, user_id: str) -> SessionData | None:
    """The caller's newest live session of the project, or None. Never opens one."""
    for session in reversed(list(sessions.values())):
        if (
            session.project_id == project_id
            and session.owner_id == user_id
            and session.status != ProcessingStatus.ERROR
        ):
            return session
    return None


def _open_session(project_id: str, user_id: str) -> SessionData:
    """The caller's newest live session of the project. Read-only: never opens one."""
    session = _live_session(project_id, user_id)
    if session is None:
        raise HTTPException(status.HTTP_409_CONFLICT, SESSION_NOT_OPEN)
    return session


def _stem_key(
    client: Any, session: SessionData | None, project_id: str, user_id: str, stem: str | None
) -> str:
    """A stem's key: the open session's, else the durable asset of its original.

    A stem outlives the session (``api/stem_assets.py``): without one, the
    project's current original names which stored stems to sign. Nothing
    stored is ``not_ready`` with a session and ``session_not_open`` without.
    """
    if stem not in STEM_NAMES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Stem desconocido.")
    if session is not None and session.stem_r2_keys.get(stem):
        return session.stem_r2_keys[stem]
    if session is not None and session.project_asset_id:
        original_id = session.project_asset_id
    else:
        try:
            original_id = str(_confirmed_original(client, project_id, user_id)["id"])
        except HTTPException:
            original_id = ""
    stored = stored_stem_keys(project_id, user_id, original_id) if original_id else {}
    if stem in stored:
        return stored[stem]
    raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY if session else SESSION_NOT_OPEN)


def _ready_preset_key(session: SessionData, preset_id: str, source: str) -> str:
    """The R2 key of the session's render of ``preset_id`` from ``source``.

    409 ``not_ready`` while the render has no key yet, or while the entry
    holds the other source's master (both flights share one entry).
    """
    entry = session.preset_masters.get(preset_id)
    if entry is None or not entry.r2_key or entry.source != source:
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
    return entry.r2_key


async def _reference_key(session: SessionData, user_id: str, project_id: str, preset_id: str) -> str:
    """The R2 cache key of the session's Crudo reference, uploaded once (ND6)."""
    render_id = str(uuid.uuid5(_REFERENCE_NAMESPACE, f"{session.session_id}:{preset_id}"))
    try:
        key = object_keys.project_reference_key(user_id, project_id, preset_id, render_id)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _SIGN_FAILED) from exc
    presence = (await asyncio.to_thread(storage.exists, key)).presence
    if presence == storage.ObjectPresence.PRESENT:
        return key
    if presence == storage.ObjectPresence.UNKNOWN:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _SIGN_FAILED)
    local = _reference_output_path(session.session_id, preset_id)
    if not local.is_file() or local.stat().st_size <= 0:
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
    try:
        await asyncio.to_thread(storage.upload_file, str(local), key, "audio/wav")
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _SIGN_FAILED) from exc
    return key


async def _session_media_key(
    session: SessionData,
    user_id: str,
    project_id: str,
    kind: MediaKind,
    preset_id: str | None,
    source: str,
    stem: str | None = None,
) -> str:
    if kind == "stem":
        if stem not in STEM_NAMES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Stem desconocido.")
        stem_key = session.stem_r2_keys.get(stem)
        if not stem_key:
            raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
        return stem_key
    if kind == "original":
        if not session.original_r2_key:
            raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
        return session.original_r2_key
    if kind == "mix":
        if session.mix_status != "completed" or not session.mix_r2_key:
            raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
        return session.mix_r2_key
    if kind == "master" and preset_id is None:
        # The master rendered with the user's own parameters (no preset).
        if session.status != ProcessingStatus.COMPLETED or not session.master_r2_key:
            raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
        return session.master_r2_key
    if preset_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "preset_id es obligatorio.")
    if kind == "master":
        return _ready_preset_key(session, preset_id, source)
    if preset_id not in PRESET_CHAINS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Preset desconocido.")
    return await _reference_key(session, user_id, project_id, preset_id)


def _name_base(kind: str, preset_id: object, stem: str | None) -> str:
    """The readable part of a downloaded file's name: the stem, or the kind
    with its preset (``master_fuego``)."""
    if kind == "stem" and stem:
        return stem
    if kind in ("master", "reference") and isinstance(preset_id, str) and preset_id:
        return f"{kind}_{preset_id}"
    return kind


def _download_name(base: str, key: str) -> str:
    """``base`` plus the key's audio extension, ASCII only: safe in a header."""
    suffix = PurePosixPath(key).suffix.lower()
    ext = suffix if re.fullmatch(r"\.[a-z0-9]{1,5}", suffix) else ".wav"
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", base) or "audio"
    return f"{clean}{ext}"


@router.get("/{project_id}/media", response_model=MediaUrlOut)
async def project_media(
    project_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    kind: MediaKind = "original",
    preset_id: Annotated[str | None, Query(pattern=_PRESET_PATTERN)] = None,
    source: MasterSource = "original",
    asset_id: str | None = None,
    stem: str | None = None,
) -> MediaUrlOut:
    """Sign a short-lived R2 URL to PLAY one medium of a project the caller owns.

    ``asset_id`` names a durable asset of the project (``kind`` is then
    ignored). Without it the key comes from the project's open session:
    ``original``, the ``master`` of ``preset_id`` rendered from ``source``,
    the delivered ``mix``, or the Crudo ``reference`` of ``preset_id``.
    Open to every owner: listening is for everyone. Saving the file is
    :func:`project_media_download`, for admins only (role gating S3).
    """
    return await _sign_media(
        project_id, ctx, kind, preset_id, source, asset_id, stem, download=False
    )


@router.get(
    "/{project_id}/media/download",
    response_model=MediaUrlOut,
    dependencies=[Depends(require_full_access)],
)
async def project_media_download(
    project_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    kind: MediaKind = "original",
    preset_id: Annotated[str | None, Query(pattern=_PRESET_PATTERN)] = None,
    source: MasterSource = "original",
    asset_id: str | None = None,
    stem: str | None = None,
) -> MediaUrlOut:
    """The same medium signed as an attachment, so the browser saves it.

    Admins only (owner rule 2026-12-12: a common user listens but downloads
    nothing, single tracks and albums alike). The readable file name comes
    from the medium (``vocals.wav``, ``master_fuego.wav``...).
    """
    return await _sign_media(
        project_id, ctx, kind, preset_id, source, asset_id, stem, download=True
    )


async def _sign_media(
    project_id: str,
    ctx: UserContext,
    kind: MediaKind,
    preset_id: str | None,
    source: MasterSource,
    asset_id: str | None,
    stem: str | None,
    *,
    download: bool,
) -> MediaUrlOut:
    """Resolve the medium's key, check its owner scope and sign it."""
    client = _client_for(ctx)
    _owned_project(client, project_id, ctx.user_id)
    if asset_id is not None:
        if not _is_uuid(asset_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, _MEDIA_NOT_FOUND)
        asset = _get_owned_asset(client, project_id, asset_id, ctx.user_id)
        key = str(asset.get("r2_key") or "")
        base = _name_base(str(asset.get("kind") or "audio"), asset.get("preset_id"), None)
    else:
        base = _name_base(kind, preset_id, stem)
        if kind == "stem":
            key = await asyncio.to_thread(
                _stem_key, client, _live_session(project_id, ctx.user_id), project_id,
                ctx.user_id, stem,
            )
        else:
            session = _open_session(project_id, ctx.user_id)
            key = await _session_media_key(
                session, ctx.user_id, project_id, kind, preset_id, source, stem
            )
    # RLS lets a user write any key into their own rows, and a session may
    # point anywhere: only a key in the caller's own scope is ever signed.
    if not object_keys.belongs_to_owner(key, ctx.user_id):
        if key:
            logger.warning("Project %s media key is outside its owner's scope", project_id)
        raise HTTPException(status.HTTP_404_NOT_FOUND, _MEDIA_NOT_FOUND)
    try:
        url = storage.presigned_url(
            key,
            expires_in=_URL_EXPIRES_SECONDS,
            attachment_name=_download_name(base, key) if download else None,
        )
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _SIGN_FAILED) from exc
    return MediaUrlOut(url=url, expires_in=_URL_EXPIRES_SECONDS)


def _still_current(
    token: session_fencing.FenceToken, session: SessionData, preset_id: str, key: str, source: str
) -> bool:
    """Whether the copied render is still the session's entry (no reset, delete or re-render)."""
    with session_fencing.hold(token, session) as verdict:
        entry = session.preset_masters.get(preset_id)
        return (
            verdict.entry
            and sessions.get(session.session_id) is session
            and entry is not None
            and entry.r2_key == key
            and entry.source == source
        )


@router.post("/{project_id}/masters", response_model=AssetOut)
async def choose_master(
    project_id: str,
    body: ChooseMasterIn,
    ctx: Annotated[UserContext, Depends(get_user_context)],
) -> AssetOut:
    """Keep the session's render of ``preset_id`` from ``source`` as a durable master.

    Re-choosing the same (original, preset, source) keeps the same row and
    points it at a new object; another original, preset or source is another
    row, so a project with several originals (an album, an attached beat)
    never overwrites one original's chosen master with another's. A render fenced off
    (reset, deleted session) or replaced while it was being copied registers
    nothing (409 ``stale_render``): the row keeps its previous key and bytes,
    and the fresh copy is left unreferenced for retention.
    """
    client = _client_for(ctx)
    _owned_project(client, project_id, ctx.user_id)
    session = _open_session(project_id, ctx.user_id)
    source_key = _ready_preset_key(session, body.preset_id, body.source)
    if not object_keys.belongs_to_owner(source_key, ctx.user_id):
        logger.warning("Project %s render key is outside its owner's scope", project_id)
        raise HTTPException(status.HTTP_404_NOT_FOUND, _MEDIA_NOT_FOUND)
    # 503 before any byte moves when the service role is unavailable.
    writer = _key_writer()
    token = session_fencing.snapshot(session)

    asset_id = str(
        uuid.uuid5(
            _MASTER_ASSET_NAMESPACE,
            f"{project_id}:{session.project_asset_id}:{body.preset_id}:{body.source}",
        )
    )
    try:
        dest_key = object_keys.project_master_key(
            ctx.user_id, project_id, body.source, body.preset_id, str(uuid.uuid4())
        )
        await asyncio.to_thread(storage.copy_object, source_key, dest_key)
    except storage.StorageError as exc:
        logger.warning("Copy of a chosen master of project %s failed: %s", project_id, exc)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _COPY_FAILED) from exc

    if not _still_current(token, session, body.preset_id, source_key, body.source):
        logger.info("Chosen master of project %s went stale during the copy", project_id)
        raise HTTPException(status.HTTP_409_CONFLICT, STALE_RENDER)

    row = {
        "id": asset_id,
        "project_id": project_id,
        "user_id": ctx.user_id,
        "kind": "master",
        # Develop keeps a legacy NOT NULL ``type`` column; it mirrors ``kind``.
        "type": "master",
        "r2_key": dest_key,
        "original_filename": session.original_filename,
        "format": "wav",
    }
    resp = writer.table("audio_assets").upsert(row, on_conflict="id").execute()
    rows = _data(resp)
    if not rows:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _REGISTER_FAILED)
    return _asset_out(rows[0])
