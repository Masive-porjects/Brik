"""DSP session bound to a project (docs/design/studio-projects.md, phase 1).

``POST /api/projects/{project_id}/session`` gives the Studio a backend DSP
session for the project's original asset without uploading the audio again:

* ownership comes from the project row (the caller's token, RLS), so another
  user's project answers 404 exactly like one that does not exist;
* the source is the original asset named in the optional body
  ``{"asset_id": ...}`` (an album's track), else the newest ``kind='original'``
  asset; either way its upload must be confirmed (``media_hash`` set by
  ``PATCH /projects/{id}/assets/{aid}``). An asset id that is not an original of
  THIS project owned by the caller answers 404;
* the session's ``original_r2_key`` IS that asset's key: the backend downloads
  the object once (:func:`ensure_original_local`) and every later rehydration
  reads the same object, so R2 never holds a second copy;
* a live session for the same project, owner and original is reused; one
  still ``ANALYZING`` with no analysis running (the container restarted
  mid-analysis) gets its analysis scheduled again;
* the response carries the project and asset ids only: never the session id
  (Bloque 3B: the Studio names projects and assets, not sessions) nor a key.

:func:`resolve_project_session` is the reusable core and
:func:`owned_project_session` the FastAPI dependency that project-scoped routes
use to reach the caller's session from ``{project_id}`` and the Bearer token.

Nothing here deletes R2 objects: the asset's object belongs to the project.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel

from audiomind.analysis.genre_choice import apply_genre_choice
from audiomind.api.auth import UserContext, get_user_context
from audiomind.api.projects import _client_for, _get_owned_project, read_document
from audiomind.api.session_access import ensure_original_local
from audiomind.api.upload import sessions
from audiomind.models.audio import ProcessingStatus, SessionData
from audiomind.services import object_keys, session_fencing, storage
from audiomind.services.project_jobs import _resolve_original_asset
from audiomind.session_store import (
    forget_session,
    persist_session_confirmed,
    save_sessions,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["projects"])

#: One lock per project, so two concurrent opens create a single session.
_open_locks: dict[str, asyncio.Lock] = {}

#: Background analyses, kept referenced until they finish.
_background_tasks: set[asyncio.Future[Any]] = set()

#: Session ids whose background analysis has not finished yet.
_analyses_in_flight: set[str] = set()

_NO_ORIGINAL_DETAIL = "El proyecto no tiene un audio original listo."
_ASSET_NOT_FOUND_DETAIL = "Audio no encontrado."
_PROJECT_NOT_FOUND_DETAIL = "Proyecto no encontrado."
_ORIGINAL_UNAVAILABLE_DETAIL = "No se pudo recuperar el audio original del proyecto."
_PERSIST_FAILED_DETAIL = "No se pudo guardar la sesión. Prueba de nuevo."


class ProjectSessionIn(BaseModel):
    """Optional body: which original of the project to open (album tracks)."""

    asset_id: str | None = None


class ProjectSessionOut(BaseModel):
    """The DSP session of a project. Project and asset ids only: no session id, no key."""

    project_id: str
    asset_id: str
    status: str
    reused: bool


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _confirmed_original(
    client: Any, project_id: str, user_id: str, asset_id: str | None = None
) -> dict[str, Any]:
    """The chosen (else the newest) original with a confirmed upload.

    A chosen id that is not an original of this project owned by the caller is
    404, the same answer whether it exists elsewhere or not at all. No original,
    or one whose upload was never confirmed, is 409.
    """
    if asset_id is not None and not _is_uuid(asset_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, _ASSET_NOT_FOUND_DETAIL)
    try:
        asset = _resolve_original_asset(client, project_id, user_id, asset_id)
    except ValueError as exc:
        if asset_id is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, _ASSET_NOT_FOUND_DETAIL) from exc
        raise HTTPException(status.HTTP_409_CONFLICT, _NO_ORIGINAL_DETAIL) from exc
    if not asset.get("r2_key") or not asset.get("media_hash"):
        raise HTTPException(status.HTTP_409_CONFLICT, _NO_ORIGINAL_DETAIL)
    # RLS lets a user write any ``r2_key`` into their own row. Only the key the
    # presign minted for this project and asset, in the owner's HMAC scope, is
    # ever read with the service credentials (Bloque 3B S2a):
    # ``{owner_scope}/projects/{project_id}/original/{asset_id}.{ext}``.
    try:
        minted = object_keys.project_asset_key(
            user_id, project_id, "original", f"{asset.get('id', '')}."
        )
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _ORIGINAL_UNAVAILABLE_DETAIL) from exc
    if not str(asset["r2_key"]).startswith(minted):
        logger.warning("Project %s original asset has a foreign key; refusing it", project_id)
        raise HTTPException(status.HTTP_409_CONFLICT, _NO_ORIGINAL_DETAIL)
    return asset


def _live_session(project_id: str, user_id: str, key: str) -> SessionData | None:
    """A reusable session of this project, owner and original, if any."""
    for session in sessions.values():
        if (
            session.project_id == project_id
            and session.owner_id == user_id
            and session.original_r2_key == key
            and session.status != ProcessingStatus.ERROR
        ):
            return session
    return None


def _out(session: SessionData, *, reused: bool) -> ProjectSessionOut:
    return ProjectSessionOut(
        project_id=str(session.project_id),
        asset_id=str(session.project_asset_id),
        status=session.status.value,
        reused=reused,
    )


def _discard_local(session: SessionData) -> None:
    session_fencing.forget(session.session_id)
    if session.original_path:
        Path(session.original_path).unlink(missing_ok=True)


def _roll_back_unpersisted(session: SessionData) -> None:
    """Undo a session the store did not confirm: memory and durable row together.

    Same contract as the upload rollback: the row may have landed after a
    timeout, so it is deleted through ``forget_session``; the local copy is
    removed only when that rollback was confirmed. The R2 object belongs to
    the project and is never touched.
    """
    if forget_session(sessions, session.session_id):
        _discard_local(session)
    else:
        logger.warning("Rollback of project session %s was not confirmed", session.session_id)


def _analyze(path: str) -> Any:
    from audiomind.analysis.analyzer import analyze_audio

    return analyze_audio(path)


def _finish_analysis(session: SessionData, token: session_fencing.FenceToken) -> None:
    """Analyze the original and publish it unless the session moved on.

    Runs off the event loop. The result lands only while the fence token is
    current (no reset or delete since the session opened) and the session is
    still ``ANALYZING``, so a late analysis never overwrites newer state.
    """
    try:
        analysis = _analyze(str(session.original_path))
    except Exception:
        logger.warning("Analysis of project session %s failed", session.session_id)
        analysis = None
    with session_fencing.hold(token, session) as verdict:
        if not (verdict.entry and session.status == ProcessingStatus.ANALYZING):
            return
        # A fresh analysis is the detector's: the user's genre, if any, goes on top.
        session.analysis = (
            apply_genre_choice(analysis, session.user_genre) if session.user_genre else analysis
        )
        session.status = ProcessingStatus.UPLOADED
    save_sessions(sessions)


def _saved_genre(client: Any, ctx: UserContext, project_id: str) -> str | None:
    """The genre the user picked for the project, or ``None`` (follow the detector).

    A document that cannot be read never blocks opening the session: the
    analysis then follows the detector until the user picks again.
    """
    try:
        return read_document(client, project_id, ctx.user_id).brik_genre
    except Exception:
        logger.warning("Could not read the saved genre of project %s", project_id)
        return None


def _schedule_analysis(session: SessionData) -> None:
    token = session_fencing.snapshot(session)
    session_id = session.session_id
    _analyses_in_flight.add(session_id)
    task = asyncio.get_running_loop().run_in_executor(None, _finish_analysis, session, token)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    task.add_done_callback(lambda _task: _analyses_in_flight.discard(session_id))


async def _resume_stalled_analysis(session: SessionData) -> None:
    """Analyze again a reused session left ``ANALYZING`` with nothing running.

    In-flight analyses live in memory only, so after a container restart a
    session restored from the store would wait forever. Its local original may
    be gone too: it comes back from the asset's own object first (502 if not).
    """
    if session.status != ProcessingStatus.ANALYZING:
        return
    if session.session_id in _analyses_in_flight:
        return
    if not await asyncio.to_thread(ensure_original_local, session):
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _ORIGINAL_UNAVAILABLE_DETAIL)
    _schedule_analysis(session)


def _owned_original(
    client: Any, ctx: UserContext, project_id: str, asset_id: str | None
) -> dict[str, Any]:
    """The project's confirmed original, after proving the caller owns the project.

    404 for a malformed, foreign, missing or soft-deleted project (or a foreign
    asset id); 409 when there is no confirmed original. Database reads only.
    """
    if not _is_uuid(project_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, _PROJECT_NOT_FOUND_DETAIL)
    _get_owned_project(client, project_id, ctx.user_id)
    return _confirmed_original(client, project_id, ctx.user_id, asset_id)


def find_project_session(
    client: Any, ctx: UserContext, project_id: str, asset_id: str | None = None
) -> SessionData | None:
    """The session :func:`resolve_project_session` would reuse, or ``None``.

    Read-only: same ownership answers (404/409) as opening one, but it never
    creates a session, schedules an analysis or downloads the original.
    """
    asset = _owned_original(client, ctx, project_id, asset_id)
    return _live_session(project_id, ctx.user_id, str(asset["r2_key"]))


async def _resolve(
    client: Any, ctx: UserContext, project_id: str, asset_id: str | None
) -> tuple[SessionData, bool]:
    """The caller's session on the project's original, and whether it was reused."""
    asset = _owned_original(client, ctx, project_id, asset_id)
    key = str(asset["r2_key"])

    lock = _open_locks.setdefault(project_id, asyncio.Lock())
    async with lock:
        live = _live_session(project_id, ctx.user_id, key)
        if live is not None:
            await _resume_stalled_analysis(live)
            return live, True

        session = SessionData(
            session_id=str(uuid.uuid4()),
            owner_id=ctx.user_id,
            is_demo=False,
            status=ProcessingStatus.ANALYZING,
            original_filename=asset.get("original_filename"),
            original_r2_key=key,
            project_id=project_id,
            project_asset_id=str(asset.get("id", "")),
        )
        session.user_genre = _saved_genre(client, ctx, project_id)
        # Downloads the asset's own object; never writes to R2.
        if not await asyncio.to_thread(ensure_original_local, session):
            _discard_local(session)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, _ORIGINAL_UNAVAILABLE_DETAIL)

        sessions[session.session_id] = session
        if not persist_session_confirmed(sessions, session.session_id):
            _roll_back_unpersisted(session)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _PERSIST_FAILED_DETAIL)

        _schedule_analysis(session)
        return session, False


async def resolve_project_session(
    client: Any, ctx: UserContext, project_id: str, asset_id: str | None = None
) -> SessionData:
    """Open or reuse the caller's DSP session on a project original.

    ``asset_id`` picks the original (album tracks); ``None`` means the newest.
    Raises 404 for a project or asset the caller does not own, 409 when there is
    no confirmed original (or its key is not the minted one), 502 when R2 cannot
    serve it and 503 when the session cannot be persisted.
    """
    session, _reused = await _resolve(client, ctx, project_id, asset_id)
    return session


async def owned_project_session(
    project_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
) -> SessionData:
    """Dependency: the caller's session of ``{project_id}`` (Bearer), opened if needed.

    Another user's project, or one that does not exist, is 404. The route never
    takes a session id from the client.
    """
    return await resolve_project_session(_client_for(ctx), ctx, project_id)


@router.post("/{project_id}/session", response_model=ProjectSessionOut)
async def open_project_session(
    project_id: str,
    response: Response,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    body: ProjectSessionIn | None = None,
) -> ProjectSessionOut:
    """Open (201) or reuse (200) the DSP session of a project the caller owns."""
    asset_id = body.asset_id if body is not None else None
    session, reused = await _resolve(_client_for(ctx), ctx, project_id, asset_id)
    response.status_code = status.HTTP_200_OK if reused else status.HTTP_201_CREATED
    return _out(session, reused=reused)
