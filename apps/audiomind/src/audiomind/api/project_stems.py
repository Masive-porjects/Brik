"""Stems by project (Bloque 3B S5).

``POST /api/projects/{pid}/split`` separates the caller's project original
with Demucs, uploads each stem to a fresh owner-scoped key kept on the
session (``stem_r2_keys``) and answers the stem names only: no local path,
no storage key, no session id. The Studio plays a stem through
``GET /api/projects/{pid}/media?kind=stem&stem=<name>``, a short-lived signed
URL. The session-id routes (``api/splitter.py``) stay for the guest demo.

Each stem is also kept as a durable project asset (``api/stem_assets.py``), so
a new session lists and plays the stems of its original without separating
again.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from audiomind.api.license import require_license
from audiomind.api.project_dsp import ProjectSession
from audiomind.api.stem_assets import persist_stem_assets, stored_stem_keys
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.processing.splitter import STEM_NAMES, split_audio
from audiomind.services import object_keys, storage, usage_meter
from audiomind.session_store import save_sessions

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectStemsOut(BaseModel):
    """The stems of a project already in storage, by name."""

    stems: list[str]


class ProjectSplitOut(BaseModel):
    """The separated stems of a project, by name."""

    status: Literal["completed"]
    stems: list[str]
    sample_rate: int | None = None
    duration_seconds: float | None = None


@router.post("/{project_id}/split", response_model=ProjectSplitOut)
async def split_project(
    project_id: str,
    session: ProjectSession,
    model: Literal["htdemucs", "htdemucs_ft"] = "htdemucs",
    _: object = Depends(require_license),
) -> ProjectSplitOut:
    """Separate the project's original into stems and keep them in R2.

    Idempotent: once every stem is stored, a new call answers them without
    running Demucs or uploading again. After an agent run, whose stems are
    already on disk, Demucs reuses its cache and only the upload happens.
    """
    if set(STEM_NAMES) <= set(session.stem_r2_keys):
        return ProjectSplitOut(status="completed", stems=sorted(session.stem_r2_keys))
    stored = await run_in_threadpool(_stored_stems, session)
    if set(STEM_NAMES) <= set(stored) | set(session.stem_r2_keys):
        # Separated in an earlier session of the same original: no Demucs.
        return ProjectSplitOut(status="completed", stems=sorted(set(stored) | set(session.stem_r2_keys)))
    if not session.original_path:
        raise HTTPException(status.HTTP_409_CONFLICT, "not_ready")
    try:
        with usage_meter.metered(
            "stems", user_id=session.owner_id, project_id=project_id
        ) as meter:
            result = await run_in_threadpool(
                split_audio,
                input_path=session.original_path,
                output_dir=settings.output_dir / session.session_id / "stems",
                model=model,
            )
            if isinstance(result, dict) and result.get("cache_hit"):
                meter.skip()  # nothing was separated
    except Exception as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "La separación en stems falló."
        ) from exc

    keys: dict[str, str] = {}
    try:
        for name, path in dict(result.get("stems") or {}).items():
            key = object_keys.session_object_key(
                session.session_id, session.owner_id, False, "stems", f"{name}.wav"
            )
            await run_in_threadpool(storage.upload_file, str(path), key)
            keys[str(name)] = key
    except storage.StorageError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "No se pudieron guardar los stems."
        ) from exc

    session.stem_r2_keys = keys
    save_sessions(sessions)
    if session.project_id and session.owner_id and session.project_asset_id:
        await run_in_threadpool(
            persist_stem_assets,
            session.project_id,
            session.owner_id,
            session.project_asset_id,
            session.original_filename,
            keys,
        )
    return ProjectSplitOut(
        status="completed",
        stems=sorted(keys),
        sample_rate=result.get("sample_rate"),
        duration_seconds=result.get("duration_seconds"),
    )


@router.get("/{project_id}/stems", response_model=ProjectStemsOut)
async def project_stems(project_id: str, session: ProjectSession) -> ProjectStemsOut:
    """Which stems of the project can be played (``/media?kind=stem``)."""
    stored = await run_in_threadpool(_stored_stems, session)
    return ProjectStemsOut(stems=sorted(set(session.stem_r2_keys) | set(stored)))


def _stored_stems(session: SessionData) -> dict[str, str]:
    """The durable stems of the session's original, by name (none without one)."""
    if not (session.project_id and session.owner_id and session.project_asset_id):
        return {}
    return stored_stem_keys(session.project_id, session.owner_id, session.project_asset_id)
