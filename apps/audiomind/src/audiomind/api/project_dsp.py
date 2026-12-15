"""Project-scoped DSP routes (docs/design/studio-projects-f2-f8-plan.md, B2).

Bloque 3B: "El Studio usa proyectos e IDs de asset: nada de session_id/trackId
ni r2_key en el cliente." These routes reach the caller's DSP session from
``{project_id}`` and the Bearer token, then call the existing mastering
handlers unchanged:

* ``GET /dsp`` only reads: it finds the session ``POST /session`` opened and
  answers 409 ``session_not_open`` when there is none. It never opens a
  session nor downloads anything;
* ``POST /dsp/process``, ``POST /dsp/reset``, ``POST /dsp/reference/{preset}``
  and ``GET /dsp/download/{fmt}`` use :func:`owned_project_session` (opened if
  needed) and wrap ``process_session``, ``reset_session_master``,
  ``render_reference`` and ``download_audio``.

Every session-shaped answer goes through :func:`project_dsp_state`, a
WHITELIST of fields: no session id, no object key, no local path, so a field
added to ``SessionData`` later stays private until it is listed here.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from audiomind.analysis.genre_choice import apply_genre_choice
from audiomind.api import mastering
from audiomind.api.admin_gate import require_full_access
from audiomind.api.auth import UserContext, get_user_context
from audiomind.api.license import require_license
from audiomind.api.project_sessions import find_project_session, owned_project_session
from audiomind.api.projects import _client_for, mutate_document
from audiomind.api.session_access import ensure_original_local
from audiomind.api.upload import sessions
from audiomind.models.audio import (
    AnalysisResult,
    AudioVerdict,
    MasteringParameters,
    MasteringReport,
    MasterResultMetrics,
    MasterSource,
    MixStatus,
    PresetMasterEntry,
    ReferenceComparison,
    SessionData,
    ValidationReport,
)
from audiomind.models.brik import GenreId
from audiomind.models.project_document import ProjectDocument
from audiomind.session_store import save_sessions

router = APIRouter(prefix="/projects", tags=["projects"])

SESSION_NOT_OPEN = "session_not_open"


class ProjectPresetMaster(BaseModel):
    """One preset's master, as the client sees it: no local path, no key."""

    preset_id: str
    source: MasterSource
    status: str
    progress: float
    error: str | None = None
    created_at: float | None = None
    master_result: MasterResultMetrics | None = None
    validation: ValidationReport | None = None


class ProjectDspState(BaseModel):
    """The DSP state of a project's session (whitelist; see module docstring)."""

    project_id: str
    asset_id: str | None
    status: str
    progress: float
    error: str | None
    original_filename: str | None
    reference_filename: str | None
    analysis: AnalysisResult | None
    verdict: AudioVerdict | None
    parameters: MasteringParameters
    master_result: MasterResultMetrics | None
    mastering_report: MasteringReport | None
    validation: ValidationReport | None
    reference_comparison: ReferenceComparison | None
    preset_masters: dict[str, ProjectPresetMaster]
    mix_status: MixStatus
    mix_analysis: dict[str, Any] | None
    change_report: dict[str, Any] | None
    has_original: bool
    has_master: bool
    has_mix: bool


class ProjectReferenceRender(BaseModel):
    """The Crudo reference render of a preset, without its local path."""

    source_preset_id: str
    target_lufs: float


def _private_key(key: str) -> bool:
    """Whether a free-form payload key must never reach a client."""
    return (
        key in {"session_id", "path", "r2_key"}
        or key.endswith(("_path", "_r2_key", "_dir"))
    )


def _scrub(payload: Any) -> Any:
    """A copy of a free-form payload without ids, keys or paths, at any depth."""
    if isinstance(payload, dict):
        return {
            k: _scrub(v)
            for k, v in payload.items()
            if not (isinstance(k, str) and _private_key(k))
        }
    if isinstance(payload, list):
        return [_scrub(item) for item in payload]
    return payload


def _preset_master(entry: PresetMasterEntry) -> ProjectPresetMaster:
    return ProjectPresetMaster(
        preset_id=entry.preset_id,
        source=entry.source,
        status=entry.status,
        progress=entry.progress,
        error=entry.error,
        created_at=entry.created_at,
        master_result=entry.master_result,
        validation=entry.validation,
    )


def project_dsp_state(session: SessionData) -> ProjectDspState:
    """The client view of a project session: the one sanitizer of every route."""
    has_master = bool(session.mastered_path or session.master_r2_key) or any(
        entry.status == "completed" for entry in session.preset_masters.values()
    )
    return ProjectDspState(
        project_id=str(session.project_id),
        asset_id=session.project_asset_id,
        status=session.status.value,
        progress=session.progress,
        error=session.error,
        original_filename=session.original_filename,
        reference_filename=session.reference_filename,
        analysis=session.analysis,
        verdict=session.verdict,
        parameters=session.parameters,
        master_result=session.master_result,
        mastering_report=session.mastering_report,
        validation=session.validation,
        reference_comparison=session.reference_comparison,
        preset_masters={
            preset_id: _preset_master(entry)
            for preset_id, entry in session.preset_masters.items()
        },
        mix_status=session.mix_status,
        mix_analysis=_scrub(session.mix_analysis),
        change_report=_scrub(session.change_report),
        has_original=bool(session.original_r2_key or session.original_path),
        has_master=has_master,
        has_mix=session.mix_status == "completed" and bool(session.mix_r2_key or session.mix_path),
    )


async def _dsp_session(
    session: Annotated[SessionData, Depends(owned_project_session)],
) -> SessionData:
    """The caller's project session with its original on local disk.

    Same contract as ``session_for`` on the session-id routes: a reused session
    whose local copy died with the container gets it back from the asset's
    own object before the handler reads it.
    """
    await asyncio.to_thread(ensure_original_local, session)
    return session


ProjectSession = Annotated[SessionData, Depends(_dsp_session)]


@router.get("/{project_id}/dsp", response_model=ProjectDspState)
def get_project_dsp(
    project_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
) -> ProjectDspState:
    """The DSP state of the project's open session. Read-only: 409 when none is open."""
    session = find_project_session(_client_for(ctx), ctx, project_id)
    if session is None:
        raise HTTPException(status.HTTP_409_CONFLICT, SESSION_NOT_OPEN)
    return project_dsp_state(session)


@router.post("/{project_id}/dsp/process", response_model=ProjectDspState)
async def process_project(
    project_id: str,
    params: MasteringParameters,
    session: ProjectSession,
    preset_id: str | None = Query(default=None),
    source: MasterSource | None = Query(default=None),
    _: object = Depends(require_license),
) -> ProjectDspState:
    """Master the project's audio: ``POST /session/{id}/process`` by project."""
    result = await mastering.process_session(
        session.session_id, params, session, preset_id=preset_id, source=source, _=None
    )
    return project_dsp_state(result)


@router.post("/{project_id}/dsp/reference-file", response_model=ProjectDspState)
async def upload_project_reference(
    project_id: str,
    session: ProjectSession,
    file: UploadFile = File(...),
    _: object = Depends(require_license),
) -> ProjectDspState:
    """Upload the reference to master against (master-quality-pass S4).

    ``POST /session/{id}/reference-file`` by project. The file stays on the
    container's disk like the session reference (a redeploy asks for it again);
    the response names it by its uploaded filename only, never by path.
    """
    await mastering.upload_reference_file(session.session_id, session, file, _=None)
    return project_dsp_state(session)


@router.post("/{project_id}/dsp/reset", response_model=ProjectDspState)
async def reset_project(project_id: str, session: ProjectSession) -> ProjectDspState:
    """Drop the project's masters: ``POST /session/{id}/reset`` by project."""
    result = await mastering.reset_session_master(session.session_id, session)
    return project_dsp_state(result)


@router.post("/{project_id}/dsp/reference/{preset_id}", response_model=ProjectReferenceRender)
async def render_project_reference(
    project_id: str,
    preset_id: str,
    session: ProjectSession,
    _: object = Depends(require_license),
) -> ProjectReferenceRender:
    """Render the Crudo reference of a preset: ``POST /session/{id}/reference/{preset}``."""
    result = await mastering.render_reference(session.session_id, session, preset_id, _=None)
    return ProjectReferenceRender(
        source_preset_id=result.source_preset_id, target_lufs=result.target_lufs
    )


@router.get("/{project_id}/dsp/download/{fmt}", dependencies=[Depends(require_full_access)])
async def download_project(
    project_id: str,
    fmt: str,
    session: ProjectSession,
    preset_id: str | None = Query(default=None),
    _: object = Depends(require_license),
) -> FileResponse:
    """Download the master as a streamed file: ``GET /session/{id}/download/{fmt}``."""
    return await mastering.download_audio(
        session.session_id, session, fmt, preset_id=preset_id, _=None
    )


class ProjectGenreIn(BaseModel):
    """The genre the user picked, or ``"auto"`` to follow the detector again."""

    genre: GenreId | Literal["auto"]


@router.put("/{project_id}/genre", response_model=ProjectDspState)
def set_project_genre(
    project_id: str,
    payload: ProjectGenreIn,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[SessionData, Depends(owned_project_session)],
) -> ProjectDspState:
    """Keep the user's genre on the project and apply it to the open session.

    The detector can mislabel a track; the picked genre replaces it in the
    session's analysis, so the auto EQ, the mix and the verdict follow it. It is
    the same project field the Brik IA card writes (``brik_genre``), so both
    pickers share one choice and a reopened session applies it again. An album
    is one project with a session per track: the genre is the album's, so
    every open session of the project takes it (owner, 2026-12-12).
    """
    picked: str | None = None if payload.genre == "auto" else payload.genre

    def keep(document: ProjectDocument) -> ProjectDocument:
        document.brik_genre = picked
        document.updated_by = "user"
        return document

    mutate_document(_client_for(ctx), project_id, ctx.user_id, keep)
    for track in [session, *_other_project_sessions(session, ctx.user_id)]:
        track.user_genre = picked
        track.analysis = apply_genre_choice(track.analysis, picked)
    save_sessions(sessions)
    return project_dsp_state(session)


def _other_project_sessions(session: SessionData, user_id: str) -> list[SessionData]:
    """The caller's other open sessions of the same project (album tracks)."""
    return [
        other
        for other in sessions.values()
        if other is not session
        and other.project_id == session.project_id
        and other.owner_id == user_id
    ]
