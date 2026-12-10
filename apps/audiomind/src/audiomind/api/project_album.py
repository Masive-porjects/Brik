"""Album as one project, each track an original asset (Bloque 3B B7, decision 5).

``POST /api/projects/{pid}/album/negotiate`` and ``/album/process`` take the
tracks as ``asset_ids`` in album order. Every id must be a confirmed original
of THAT project owned by the caller: all of them are checked before any
session opens or any byte is fetched (404 for the whole request otherwise).
Then each asset's project session is resolved and the existing album pipeline
(``api/batch.py``) runs on them. Tracks are named by ``asset_id``: the
response carries no session id, key or local path.

The session-id routes ``/api/album/*`` stay as they are for the guest demo.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from audiomind.api import batch, mastering
from audiomind.api.admin_gate import require_full_access
from audiomind.api.auth import UserContext, get_user_context
from audiomind.api.license import require_license
from audiomind.api.project_sessions import _owned_original, resolve_project_session
from audiomind.api.projects import _client_for
from audiomind.models.audio import (
    AlbumNegotiateRequest,
    AlbumProcessRequest,
    MasteringParameters,
)

router = APIRouter(prefix="/projects", tags=["projects"])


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
    """Per-track loudness and negotiated album targets, by asset."""
    by_session = await _sessions_by_asset(ctx, project_id, req.asset_ids)
    result = await batch.negotiate_album_targets(
        AlbumNegotiateRequest(session_ids=list(by_session), target_lufs_db=req.target_lufs_db),
        _=None,
        ctx=ctx,
    )
    return _by_asset(result, by_session)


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
