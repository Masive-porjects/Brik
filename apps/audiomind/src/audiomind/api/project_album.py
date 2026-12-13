"""Album as one project, each track an original asset (Bloque 3B B7, decision 5).

``POST /api/projects/{pid}/album/negotiate`` and ``/album/process`` take the
tracks as ``asset_ids`` in album order. Every id must be a confirmed original
of THAT project owned by the caller: all of them are checked before any
session opens or any byte is fetched (404 for the whole request otherwise).
Then each asset's project session is resolved and the existing album pipeline
(``api/batch.py``) runs on them. Tracks are named by ``asset_id``: the
response carries no session id, key or local path.

The session-id routes ``/api/album/*`` stay as they are for the guest demo.

Album flow (odd/tasks/album-flow-and-download-gating.md, S4): a freshly
opened track is analyzed in the background, so both routes first wait for an
analysis still in flight; negotiate then answers each track's own analysis
(true peak, genre, and whether it needs a mix: :func:`build_verdict`).

Pre-listening (S6): ``GET /api/projects/{pid}/album/media/{asset_id}`` signs
a short-lived PLAYBACK URL of that track's album master, for every owner
(never an attachment: saving files stays admin-only, S2).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from audiomind.analysis.verdict import build_verdict
from audiomind.api import batch, mastering, project_sessions
from audiomind.api.admin_gate import require_full_access
from audiomind.api.auth import UserContext, get_user_context
from audiomind.api.license import require_license
from audiomind.api.project_media import NOT_READY, MediaUrlOut
from audiomind.api.project_sessions import (
    _owned_original,
    find_project_session,
    resolve_project_session,
)
from audiomind.api.projects import _client_for
from audiomind.api.upload import sessions
from audiomind.models.audio import (
    AlbumNegotiateRequest,
    AlbumProcessRequest,
    MasteringParameters,
    ProcessingStatus,
    SessionData,
)
from audiomind.services import object_keys, storage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["projects"])

_URL_EXPIRES_SECONDS = storage.MAX_PRESIGNED_READ_SECONDS
_MEDIA_NOT_FOUND = "Archivo no encontrado."
_SIGN_FAILED = "No se pudo generar el enlace del audio. Prueba de nuevo."


class ProjectAlbumRequest(BaseModel):
    """The album's tracks by asset id, in album order."""

    model_config = ConfigDict(extra="forbid")

    asset_ids: list[str] = Field(..., min_length=1)
    target_lufs_db: float | None = None

    @field_validator("asset_ids")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("asset_ids must not repeat a track")
        return value


class ProjectAlbumProcessRequest(ProjectAlbumRequest):
    parameters: MasteringParameters = MasteringParameters()
    #: The whole album's LRA median (from negotiate) when only part of the
    #: album is mastered: its offsets stay relative to the album.
    lra_median_lu: float | None = None


class AlbumTrackAnalysis(BaseModel):
    """What one album track sounds like and whether it needs a mix (S4)."""

    integrated_lufs: float
    true_peak_dbtp: float | None
    #: The genre in charge: the album's genre when the user picked one (S1).
    genre: str
    genre_source: Literal["detected", "user"]
    #: The detector's own guess while the album genre is in charge.
    auto_genre: str | None
    is_already_mastered: bool
    needs_mix: bool
    recommended_path: str


#: How long a request waits for a track's analysis still running.
_ANALYSIS_WAIT_SECONDS = 180.0
_ANALYSIS_POLL_SECONDS = 0.2


async def _await_analysis(session_id: str) -> None:
    """Wait while this track's background analysis is still running.

    Only an analysis actually in flight is awaited: a session with nothing
    running answers at once (its analysis then stays missing, never a hang).
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _ANALYSIS_WAIT_SECONDS
    while session_id in project_sessions._analyses_in_flight and loop.time() < deadline:
        await asyncio.sleep(_ANALYSIS_POLL_SECONDS)


def _band_energies(path: str, sample_rate: int) -> list[float] | None:
    """Per-band levels of the original: the same reading as the single-track verdict."""
    from audiomind.services.agent_jobs import _band_energies as read_bands

    return read_bands(path, sample_rate)


def _track_analysis(session_id: str) -> dict[str, Any] | None:
    """The track's analysis summary and verdict, or ``None`` when not measured.

    The verdict reads the original's spectrum like the single-track one
    (agent_jobs), so a clear tonal imbalance sends the track to mixing here
    too. An unreadable spectrum leaves the route to the loudness metrics.
    Decodes the file: run it off the event loop.
    """
    session = sessions.get(session_id)
    analysis = session.analysis if session is not None else None
    if session is None or analysis is None:
        return None
    path = session.original_path
    bands = _band_energies(path, analysis.sample_rate) if path and Path(path).exists() else None
    verdict = build_verdict(analysis, bands)
    return AlbumTrackAnalysis(
        integrated_lufs=analysis.integrated_lufs,
        true_peak_dbtp=analysis.true_peak_dbtp,
        genre=analysis.detected_genre,
        genre_source=analysis.genre_source,
        auto_genre=analysis.auto_genre,
        is_already_mastered=analysis.is_already_mastered,
        needs_mix=verdict.needs_mix,
        recommended_path=verdict.recommended_path,
    ).model_dump()


async def _sessions_by_asset(
    ctx: UserContext, project_id: str, asset_ids: list[str]
) -> dict[str, str]:
    """``{session_id: asset_id}`` in album order, after checking EVERY asset first."""
    client = _client_for(ctx)
    for asset_id in asset_ids:
        _owned_original(client, ctx, project_id, asset_id)
    by_session: dict[str, str] = {}
    for asset_id in asset_ids:
        session = await resolve_project_session(client, ctx, project_id, asset_id)
        by_session[session.session_id] = asset_id
    await asyncio.gather(*(_await_analysis(session_id) for session_id in by_session))
    return by_session


def _by_asset(result: Any, by_session: dict[str, str]) -> dict[str, Any]:
    """The album result with each track's ``session_id`` swapped for its ``asset_id``."""
    body: dict[str, Any] = result.model_dump()
    tracks = []
    for track in body.get("tracks", []):
        session_id = track.pop("session_id", None)
        tracks.append({"asset_id": by_session.get(str(session_id)), **track})
    body["tracks"] = tracks
    return body


@router.post("/{project_id}/album/negotiate")
async def negotiate_project_album(
    project_id: str,
    req: ProjectAlbumRequest,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    _: object = Depends(require_license),
) -> dict[str, Any]:
    """Per-track loudness, analysis and verdict, and the album targets, by asset."""
    by_session = await _sessions_by_asset(ctx, project_id, req.asset_ids)
    result = await batch.negotiate_album_targets(
        AlbumNegotiateRequest(session_ids=list(by_session), target_lufs_db=req.target_lufs_db),
        _=None,
        ctx=ctx,
    )
    session_of = {asset_id: session_id for session_id, asset_id in by_session.items()}
    body = _by_asset(result, by_session)
    for track in body["tracks"]:
        track["analysis"] = await asyncio.to_thread(
            _track_analysis, session_of[track["asset_id"]]
        )
    return body


@router.post("/{project_id}/album/process")
async def process_project_album(
    project_id: str,
    req: ProjectAlbumProcessRequest,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    _: object = Depends(require_license),
) -> dict[str, Any]:
    """Master every track toward its negotiated target, by asset."""
    by_session = await _sessions_by_asset(ctx, project_id, req.asset_ids)
    result = await batch.process_album(
        AlbumProcessRequest(
            session_ids=list(by_session),
            target_lufs_db=req.target_lufs_db,
            parameters=req.parameters,
            lra_median_lu=req.lra_median_lu,
        ),
        _=None,
        ctx=ctx,
    )
    return _by_asset(result, by_session)


@router.get(
    "/{project_id}/album/download/{asset_id}/{fmt}",
    dependencies=[Depends(require_full_access)],
)
async def download_project_album_track(
    project_id: str,
    asset_id: str,
    fmt: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    _: object = Depends(require_license),
) -> FileResponse:
    """One mastered track of the album, by its asset id (Bloque 3B S7)."""
    client = _client_for(ctx)
    _owned_original(client, ctx, project_id, asset_id)
    session = await resolve_project_session(client, ctx, project_id, asset_id)
    return await mastering.download_audio(session.session_id, session, fmt, preset_id=None, _=None)


AlbumMediaKind = Literal["master", "mix", "original"]


def _album_media_key(session: SessionData, kind: AlbumMediaKind) -> str | None:
    """The stored key of one album track's medium, or ``None`` when not ready."""
    if kind == "mix":
        return session.mix_r2_key if session.mix_status == "completed" else None
    if kind == "original":
        return session.original_r2_key
    if session.status != ProcessingStatus.COMPLETED:
        return None
    return session.master_r2_key


@router.get("/{project_id}/album/media/{asset_id}", response_model=MediaUrlOut)
async def project_album_track_media(
    project_id: str,
    asset_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    _: object = Depends(require_license),
    kind: AlbumMediaKind = "master",
) -> MediaUrlOut:
    """A signed URL to PLAY one track's album master, mix or original (S6).

    ``kind`` picks the medium: the album ``master`` (default), the delivered
    ``mix`` or the uploaded ``original``, so every owner can compare them by
    ear (album-mix-master-steps S3). Listening is for everyone, so the URL is
    never an attachment (saving the file stays admin-only, S2). Read-only: it
    never opens a session; a medium not there yet is 409 ``not_ready``.
    """
    # ``_owned_original`` first (404 for a foreign or unknown project or
    # asset), then the track's live session, without opening one.
    session = find_project_session(_client_for(ctx), ctx, project_id, asset_id)
    key = _album_media_key(session, kind) if session is not None else None
    if not key:
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
    # Only a key in the caller's own scope is ever signed.
    if not object_keys.belongs_to_owner(key, ctx.user_id):
        logger.warning("Project %s album %s key is outside its owner's scope", project_id, kind)
        raise HTTPException(status.HTTP_404_NOT_FOUND, _MEDIA_NOT_FOUND)
    try:
        url = storage.presigned_url(key, expires_in=_URL_EXPIRES_SECONDS)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _SIGN_FAILED) from exc
    return MediaUrlOut(url=url, expires_in=_URL_EXPIRES_SECONDS)
