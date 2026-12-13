"""Mix and agent jobs by project, never by session id (Bloque 3B B4, ND8).

The Studio submits and polls jobs of a project without naming its DSP session:

* ``POST /api/projects/{pid}/jobs/session-mix`` / ``jobs/agent`` /
  ``jobs/agent/analyze`` resolve the caller's project session
  (``owned_project_session``) and call the existing session handlers
  (``api/jobs.py``), then stamp ``meta.user_id``/``meta.project_id`` on the job.
  ``jobs/session-mix?asset_id=`` mixes THAT original's session (an album
  track) instead of the newest original's.
* ``GET /api/projects/{pid}/jobs?active=1`` lists that project's jobs
  (``dsp_jobs.meta.project_id``) so a reloaded page can resume polling.
* ``GET /api/projects/{pid}/jobs/{job_id}`` is the job status without
  ``session_id``; 404 unless the job was submitted for this project by the caller.
* ``POST /api/projects/{pid}/agent/chat`` is Brik's chat by project.

The session-id routes under ``/api/jobs`` keep working for the guest demo.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from audiomind.api import ab_review
from audiomind.api import jobs as jobs_api
from audiomind.api.admin_gate import ensure_admin, require_full_access
from audiomind.api.agent import ChatRequest, ChatResponse, chat_with_brik
from audiomind.api.auth import UserContext, get_user_context
from audiomind.api.license import require_license
from audiomind.api.project_dsp import ProjectSession, _dsp_session
from audiomind.api.project_sessions import _owned_original, resolve_project_session
from audiomind.api.projects import _client_for, _get_owned_project
from audiomind.services.job_store import get_job_store, is_stale, public_view

router = APIRouter(prefix="/projects", tags=["projects"])

_JOB_NOT_FOUND = "Job not found"

#: Job kinds of the agent (Brik IA): their status is for admins only (S2).
_AGENT_KINDS = ("agent", "agent_analyze")


class ProjectJobOut(BaseModel):
    """One job of a project, as the list shows it."""

    job_id: str
    kind: str
    status: str


class ProjectChatRequest(BaseModel):
    """Brik's chat by project: ``ChatRequest`` without the session id."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(..., min_length=1, max_length=2000)
    history: list[dict[str, Any]] | None = None


_PRIVATE_KEYS = ("session_id", "stems_dir", "file_path", "local_path", "r2_key")


def _is_private_key(key: object) -> bool:
    """A session id, a disk path or a storage key (Bloque 3B F8): never shown by project."""
    return isinstance(key, str) and (
        key in _PRIVATE_KEYS or key.endswith("_path") or key.endswith("_r2_key")
    )


def _without_session(node: Any, session_id: str | None) -> Any:
    """``node`` without what a project client never sees, at any depth.

    A job runs on the project's session, so its result can name the session
    and the files on the container disk (an agent's tool log carries stem
    paths). By project the client gets neither, nor a storage key: entries named like the
    session id or a path are dropped, and so is any text naming the session
    (a disk path). A signed ``http(s)`` URL stays: its object key carries the
    session id, as every signed medium of the project does.
    """
    if isinstance(node, dict):
        return {
            k: _without_session(v, session_id)
            for k, v in node.items()
            if not _is_private_key(k) and not _names_session(v, session_id)
        }
    if isinstance(node, list):
        return [
            _without_session(item, session_id)
            for item in node
            if not _names_session(item, session_id)
        ]
    return node


def _names_session(value: Any, session_id: str | None) -> bool:
    return (
        bool(session_id)
        and isinstance(value, str)
        and str(session_id) in value
        and not value.startswith(("https://", "http://"))
    )


def _stamp(job_id: str, ctx: UserContext, project_id: str) -> None:
    """Tie the job to its project and owner (``dsp_jobs.meta``)."""
    get_job_store().update(job_id, meta={"user_id": ctx.user_id, "project_id": project_id})


def _submitted(body: dict[str, Any], project_id: str) -> dict[str, Any]:
    """The submit answer without the session id, polled by project."""
    job_id = body["job_id"]
    return {
        "job_id": job_id,
        "status": body["status"],
        "poll_url": f"/api/projects/{project_id}/jobs/{job_id}",
    }


@router.post("/{project_id}/jobs/session-mix", status_code=status.HTTP_202_ACCEPTED)
async def submit_project_mix(
    project_id: str,
    session: ProjectSession,
    background_tasks: BackgroundTasks,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    payload: jobs_api.MixJobRequest | None = None,
    asset_id: str | None = None,
    _: object = Depends(require_license),
) -> dict[str, Any]:
    """Queue the mix of the project's session (``POST /jobs/mix/{id}`` by project).

    ``asset_id`` names one original of the project (an album track, S5): the
    mix then runs on that original's session, with its original on local
    disk, instead of the newest original's. 404 for a foreign or unknown asset.
    """
    if asset_id is not None:
        client = _client_for(ctx)
        _owned_original(client, ctx, project_id, asset_id)
        session = await _dsp_session(
            await resolve_project_session(client, ctx, project_id, asset_id)
        )
    body = await jobs_api.submit_mix(
        session.session_id, session, background_tasks, payload, _=None
    )
    _stamp(body["job_id"], ctx, project_id)
    return _submitted(body, project_id)


@router.post(
    "/{project_id}/jobs/agent",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_full_access)],
)
async def submit_project_agent(
    project_id: str,
    session: ProjectSession,
    background_tasks: BackgroundTasks,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    payload: jobs_api.AgentRunRequest | None = None,
    _: object = Depends(require_license),
) -> dict[str, Any]:
    """Queue the Productor IA on the project's session."""
    body = await jobs_api.submit_agent(
        session.session_id, session, background_tasks, payload, _=None
    )
    _stamp(body["job_id"], ctx, project_id)
    return _submitted(body, project_id)


@router.post(
    "/{project_id}/jobs/agent/analyze",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_full_access)],
)
async def submit_project_agent_analyze(
    project_id: str,
    session: ProjectSession,
    background_tasks: BackgroundTasks,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    _: object = Depends(require_license),
) -> dict[str, Any]:
    """Brik's verdict and routes for the project's session."""
    body = await jobs_api.submit_agent_analyze(
        session.session_id, session, background_tasks, _=None
    )
    _stamp(body["job_id"], ctx, project_id)
    return _submitted(body, project_id)


@router.get("/{project_id}/jobs", response_model=list[ProjectJobOut])
def list_project_jobs(
    project_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    active: bool = Query(default=False),
) -> list[ProjectJobOut]:
    """The caller's jobs of this project, newest first (``active=1``: still running)."""
    _get_owned_project(_client_for(ctx), project_id, ctx.user_id)
    records = get_job_store().list_for_project(ctx.user_id, project_id, active_only=active)
    return [
        ProjectJobOut(
            job_id=record.job_id,
            kind=record.kind,
            status="error" if is_stale(record) else record.status.value,
        )
        for record in records
    ]


@router.get("/{project_id}/jobs/{job_id}")
def get_project_job(
    project_id: str,
    job_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
) -> dict[str, Any]:
    """Status and result of a job of this project, without ``session_id``."""
    _get_owned_project(_client_for(ctx), project_id, ctx.user_id)
    record = get_job_store().get(job_id)
    meta = record.meta if record is not None and isinstance(record.meta, dict) else {}
    if (
        record is None
        or meta.get("project_id") != project_id
        or meta.get("user_id") != ctx.user_id
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, _JOB_NOT_FOUND)
    if record.kind in _AGENT_KINDS:
        # Only agent jobs are gated: mix polling stays open to every owner, and
        # asking Supabase here keeps the is_admin round trip off every mix poll.
        ensure_admin(ab_review.caller_is_admin(ctx))
    view = public_view(record)
    if is_stale(record):
        view = {**view, "status": "error", "error": "The job was interrupted"}
    elif record.kind == "mix":
        view = {**view, **jobs_api._fresh_download(record)}
    elif record.kind in _AGENT_KINDS:
        view = {**view, **jobs_api._fresh_agent_assets(record)}
    return dict(_without_session(view, record.session_id))


@router.post(
    "/{project_id}/agent/chat",
    response_model=ChatResponse,
    dependencies=[Depends(require_full_access)],
)
async def chat_by_project(
    project_id: str,
    payload: ProjectChatRequest,
    session: ProjectSession,
    ctx: Annotated[UserContext, Depends(get_user_context)],
) -> ChatResponse:
    """Brik's chat on the project's session (``POST /agent/chat`` by project)."""
    request = ChatRequest(
        session_id=session.session_id, message=payload.message, history=payload.history
    )
    return await asyncio.to_thread(chat_with_brik, request, ctx)
