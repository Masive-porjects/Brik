"""Project-scoped 30 s preview and signed delivery (preview-30s S14).

A signed-in upload is a PROJECT: the studio addresses it by ``{project_id}``
and the Bearer token, never by a session id. These routes are the project
twins of the session routes in :mod:`audiomind.api.preview` and
:mod:`audiomind.api.delivery`:

* ``GET  /projects/{id}/preview/{original|mastered}`` = ``GET /session/{id}/preview/...``
* ``POST /projects/{id}/preview/warm`` = ``POST /session/{id}/preview/warm``
* ``POST /projects/{id}/preview/render`` = ``POST /session/{id}/preview/render``
* ``GET  /projects/{id}/download-url/wav`` = ``GET /session/{id}/download-url/wav``

Each one reaches the caller's project session with the same dependency as
the other project DSP routes (``ProjectSession``: ``owned_project_session``,
404 for a project the caller does not own, then the original back on local
disk) and runs the SAME body as its session twin. The guards match the
project's own routes: warm needs the license like ``/dsp/process``; the
signed URL needs the admin gate and the license like ``/dsp/download/{fmt}``.
The preview flag is declared after ownership, so every route is dark (404)
while ``settings.preview_30s`` is off.
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from fastapi.responses import Response

from audiomind.api.admin_gate import require_full_access
from audiomind.api.delivery import DeliveryUrlOut, deliver_url
from audiomind.api.license import require_license
from audiomind.api.preview import (
    PREVIEW_MAX_SECONDS,
    RenderRequest,
    WarmRequest,
    WarmResponse,
    queue_warm,
    render_window,
    require_preview_feature,
    serve_preview,
)
from audiomind.api.project_dsp import ProjectSession

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("/{project_id}/preview/{audio_type}")
async def get_project_preview(
    project_id: str,
    session: ProjectSession,
    audio_type: str,
    _feature: None = Depends(require_preview_feature),
    preset_id: str | None = Query(default=None),
    start: float = Query(default=0.0, ge=0.0),
    duration: float = Query(default=PREVIEW_MAX_SECONDS, gt=0.0, le=PREVIEW_MAX_SECONDS),
) -> Response:
    """A 30 s slice of the project's original or of a preset master.

    The inline file is named after the project, never the session.
    """
    return await serve_preview(
        session, audio_type, preset_id, start, duration, file_prefix=project_id
    )


@router.post(
    "/{project_id}/preview/warm",
    status_code=202,
    response_model=WarmResponse,
)
async def warm_project_previews(
    project_id: str,
    body: WarmRequest,
    session: ProjectSession,
    background: BackgroundTasks,
    _feature: None = Depends(require_preview_feature),
    _: object = Depends(require_license),
) -> WarmResponse:
    """Queue the full-track masters behind the project's previews."""
    return await queue_warm(session, session.session_id, body, background)


@router.post("/{project_id}/preview/render")
async def render_project_preview(
    project_id: str,
    body: RenderRequest,
    session: ProjectSession,
    _feature: None = Depends(require_preview_feature),
    _: object = Depends(require_license),
) -> Response:
    """Master only the 30 s window of the project's audio with one preset.

    The inline file is named after the project, never the session.
    """
    return await render_window(session, body, file_prefix=project_id)


@router.get(
    "/{project_id}/download-url/wav",
    response_model=DeliveryUrlOut,
    dependencies=[Depends(require_full_access)],
)
async def project_download_url(
    project_id: str,
    session: ProjectSession,
    _feature: None = Depends(require_preview_feature),
    preset_id: str | None = Query(default=None),
    _: object = Depends(require_license),
) -> DeliveryUrlOut:
    """Sign a short-lived URL to the project's full WAV master."""
    return await deliver_url(session, preset_id)
