"""Stateless mastering jobs API router (Fase 6).

Provides endpoints to trigger background or synchronous DSP mastering jobs
that read from and write to Supabase Cloud Storage and PostgreSQL.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, field_validator

from audiomind.api.auth import UserContext, get_optional_user_context
from audiomind.api.errors import job_creation_unavailable, public_error_detail
from audiomind.api.license import require_license
from audiomind.api.ownership import (
    JobOwnerGuard,
    owner_meta,
    require_anonymous_operation,
    require_owner,
    require_session_owner,
)
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.processing.agentic_loop import (
    Decision,
    TransportUnavailableError,
)
from audiomind.processing.character import CHARACTER_PROFILE, is_known_profile
from audiomind.services import demo_guard, storage, supabase_client
from audiomind.services.agent_jobs import (
    ensure_transport_available,
    run_agent_job,
    run_analyze_job,
    submit_agent_job,
    submit_analyze_job,
)
from audiomind.services.dsp_worker import (
    MasterJobPayload,
    execute_master_job,
    finalize_master_job,
    get_job_status,
    run_async_master_job,
)
from audiomind.services.job_store import (
    JobCreateStatus,
    get_job_store,
    is_stale,
    public_view,
)
from audiomind.services.mix_jobs import MixJobOptions, run_mix_job, submit_mix_job
from audiomind.services.safe_fetch import UnsafeURLError, validate_safe_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/jobs", tags=["jobs"])

_TRACK_NOT_FOUND = "Track not found"


def _master_owner_unverifiable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=public_error_detail(),
    )


def _has_control_char(value: str) -> bool:
    """Whether ``value`` holds a C0 control character or DEL."""
    return any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)


def _authorize_master_payload(
    payload: MasterJobPayload, ctx: UserContext | None
) -> None:
    """Scope a stateless master job to the verified caller (D2).

    The worker reads ``tracks`` and Storage with the server Supabase client,
    so nothing downstream checks ownership: ``user_id``, ``track_id`` and
    ``input_storage_path`` in the body are client input.

    * ``user_id`` is replaced by the verified identity (``None`` when
      anonymous); the body value is never trusted.
    * ``input_storage_path`` must sit under the caller's own ``{user_id}/``
      prefix. An anonymous caller owns no prefix.
    * The track's recorded owner goes through :func:`require_owner`, the same
      rule as a session: owned tracks only for their owner, an unknown track
      only for an anonymous caller (whose job persists nothing to any account).
    * A lookup that fails is an unknown owner and fails closed (503).
    """
    payload.user_id = ctx.user_id if ctx is not None else None

    # The worker downloads ``input_audio_url or input_storage_path`` and reads
    # any non-http source as a path in the originals bucket, so a non-http
    # "URL" would skip the prefix check below. Its http check is exact
    # (case-sensitive, no strip): validate the raw string it will read, never
    # a normalized copy.
    url = payload.input_audio_url or ""
    if url:
        if _has_control_char(url) or not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=404, detail=_TRACK_NOT_FOUND)
        try:
            validate_safe_url(url)
        except UnsafeURLError as exc:
            logger.warning("Rejected unsafe master input URL: %s", exc)
            raise HTTPException(status_code=404, detail=_TRACK_NOT_FOUND) from exc

    path = payload.input_storage_path or ""
    if path:
        # Only the exact relative form is read verbatim: storage3 parses a
        # leading '//' as a URL host and drops it, and whitespace is kept.
        # URL parsers delete tab/newline/CR, so ".	." would become "..".
        if path != path.strip() or path.startswith("/") or _has_control_char(path):
            raise HTTPException(status_code=404, detail=_TRACK_NOT_FOUND)
        # The download strips everything before the first ':' and the storage
        # server may decode '%' or treat '\\' as a separator: the path checked
        # here must be the path that is read.
        if any(char in path for char in (":", "%", "\\")):
            raise HTTPException(status_code=404, detail=_TRACK_NOT_FOUND)
        segments = path.split("/")
        if len(segments) < 2 or any(seg in ("", ".", "..") for seg in segments):
            raise HTTPException(status_code=404, detail=_TRACK_NOT_FOUND)
        require_owner(segments[0], ctx, _TRACK_NOT_FOUND)

    client = supabase_client.get_admin_supabase_client()
    if client is None:
        # No tables to read. Neither can the worker: it persists nothing
        # without a client. Only an anonymous caller or the explicit dev
        # identity (no real token) may proceed; a real token whose owner
        # cannot be checked fails closed.
        if ctx is None or ctx.token is None:
            return
        raise _master_owner_unverifiable()
    try:
        res = (
            client.table("tracks")
            .select("user_id")
            .eq("id", payload.track_id)
            .maybe_single()
            .execute()
        )
    except Exception as exc:  # noqa: BLE001 -- an unknown owner fails closed
        logger.warning(
            "Track ownership lookup failed code=MASTER_OWNER_UNVERIFIABLE track=%s",
            payload.track_id,
        )
        raise _master_owner_unverifiable() from exc
    data = getattr(res, "data", None) if res is not None else None
    if data is None:
        require_owner(None, ctx, _TRACK_NOT_FOUND)
        return
    if not isinstance(data, dict):
        raise _master_owner_unverifiable()
    owner = data.get("user_id")
    if owner is None or not str(owner):
        # A track row always has an owner; one without is unreadable.
        raise HTTPException(status_code=404, detail=_TRACK_NOT_FOUND)
    require_owner(str(owner), ctx, _TRACK_NOT_FOUND)


@router.post(
    "/master",
    summary="Execute or enqueue a stateless mastering job",
    response_model=Any,
)
async def submit_master_job(
    payload: MasterJobPayload,
    background_tasks: BackgroundTasks,
    _: object = Depends(require_license),
    ctx: UserContext | None = Depends(get_optional_user_context),
    _anon: None = Depends(require_anonymous_operation("stateless_master_job")),
) -> Any:
    """Submit a stateless DSP mastering job.

    Consumes audio from Supabase Storage or signed URL, executes AudioMind's
    13-stage mastering pipeline, uploads the final master to 'audio-masters',
    and updates 'public.masters' in Supabase PostgreSQL.

    If `is_async=True`, queues the job for background execution and immediately
    returns `{ job_id, status: 'processing' }` with HTTP 202.
    If `is_async=False`, runs synchronously and returns the complete `MasterJobResult`.

    For the async path the job record is written to the job store BEFORE the
    task is queued. The client polls as soon as it gets the response, so
    queueing first would leave a window where a fast poll 404s on a job that
    exists but has not been registered yet.

    Ownership is checked before anything is created or executed: the body's
    ``user_id`` is replaced by the verified identity, and the track and
    storage path must belong to the caller (see ``_authorize_master_payload``).
    The job records its owner so only that caller can poll it.
    """
    _authorize_master_payload(payload, ctx)
    if payload.is_async:
        store = get_job_store()
        creation = store.create(
            "master", meta={"track_id": payload.track_id, **owner_meta(ctx)}
        )
        if (
            creation.status is not JobCreateStatus.WRITE_CONFIRMED
            or creation.record is None
        ):
            # Fail close: a creation that was not durably confirmed must never
            # be dispatched, and the client must never receive a job_id that is
            # not backed by a confirmed write. The store's diagnostics stay in
            # the server log: they can carry PostgREST text and internal URLs.
            raise job_creation_unavailable(creation, kind="master")
        record = creation.record
        token = creation.token
        if token is None or token.job_id != record.job_id:
            raise job_creation_unavailable(creation, kind="master")
        logger.info(
            "Mastering job %s queued for track %s",
            record.job_id,
            payload.track_id,
        )
        # The worker receives the exact authority issued by this confirmed
        # creation; it must never recover authority from a later read.
        background_tasks.add_task(
            run_async_master_job, payload, record.job_id, token=token
        )
        return {
            "job_id": record.job_id,
            "track_id": payload.track_id,
            "status": "processing",
            "message": "Mastering job queued in background",
        }

    # Synchronous execution. It still needs a confirmed Job Store record:
    # without one there is no accepted final write to observe before a master
    # may be published.
    store = get_job_store()
    creation = store.create(
        "master", meta={"track_id": payload.track_id, **owner_meta(ctx)}
    )
    if (
        creation.status is not JobCreateStatus.WRITE_CONFIRMED
        or creation.record is None
    ):
        raise job_creation_unavailable(creation, kind="master")
    job_id = creation.record.job_id
    token = creation.token
    if token is None or token.job_id != job_id:
        raise job_creation_unavailable(creation, kind="master")
    try:
        result = execute_master_job(payload, job_id=job_id, token=token)
        result = finalize_master_job(payload, result, job_id, token=token)
    except Exception as exc:  # noqa: BLE001 -- the HTTP error is the report
        # The traceback and the inputs stay in the log for the operator. Never
        # print them: stdout is the public access log, and the payload carries
        # a presigned ``input_audio_url``.
        logger.exception(
            "Mastering job failed code=MASTER_JOB_FAILED job=%s track=%s",
            job_id,
            payload.track_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=public_error_detail(),
        ) from exc

    if not result.success:
        reason = result.error or "Mastering pipeline failed"
        # A pipeline that reports `success=False` raised nothing, so there is no
        # traceback: the reason plus the fact that inputs were resolved ARE the
        # diagnosis. The values themselves are not logged (signed URL, storage
        # path); the client only ever sees the generic public detail.
        logger.error(
            "Mastering job reported failure code=MASTER_JOB_UNSUCCESSFUL job=%s "
            "track=%s has_audio_url=%s has_storage_path=%s reason=%s",
            job_id,
            payload.track_id,
            bool(payload.input_audio_url),
            bool(payload.input_storage_path),
            reason,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=public_error_detail(),
        )
    return result


@router.get(
    "/master/{job_id}",
    summary="Query status and result of a mastering job",
)
async def get_master_job(
    job_id: str,
    _owner: None = Depends(JobOwnerGuard("Mastering job '{job_id}' not found")),
) -> dict[str, Any]:
    """Retrieve the status and results of an asynchronous mastering job."""
    status_info = get_job_status(job_id)
    if not status_info:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Mastering job '{job_id}' not found",
        )
    return status_info


@router.get(
    "/health",
    summary="Health check for the worker DSP subsystem",
)
async def jobs_health() -> dict[str, str]:
    """Worker health status."""
    return {"status": "ok", "subsystem": "dsp-worker"}


# ── Mix jobs ────────────────────────────────────────────────────────────
# Same shape as the mastering jobs above (``/jobs/<kind>`` submit +
# ``/jobs/<kind>/{job_id}`` poll, statuses processing|completed|error) so the
# frontend has ONE polling client and one state machine for every job kind.


class MixJobRequest(BaseModel):
    """Optional body of ``POST /jobs/mix``.

    Mirrors the options of the blocking ``POST /session/{id}/mix`` so the
    exact same mix can be requested either way, and the async path is a
    drop-in replacement that no longer holds the connection open.
    """

    dimension_enabled: bool = True
    auto_balance: bool = False
    stem_trims: dict[str, float] | None = None
    character: str | None = None
    character_seed: int | None = None

    @field_validator("character")
    @classmethod
    def _validate_character(cls, value: str | None) -> str | None:
        """Strict contract, same as ``api.mix.MixRequest``: an unknown profile is
        a configuration bug, not a silent no-op, so it answers 422."""
        if value is None or is_known_profile(value):
            return value
        raise ValueError(
            f"character {value!r} not allowed; expected {CHARACTER_PROFILE!r}"
        )

    @field_validator("stem_trims")
    @classmethod
    def _validate_stem_trims(
        cls, value: dict[str, float] | None
    ) -> dict[str, float] | None:
        """Same strict contract as ``api.mix.MixRequest``: only the four
        ``{stem}_db`` keys inside the ±6 dB band, otherwise 422."""
        if value is None:
            return value
        from audiomind.api.mix import _STEM_TRIM_KEYS
        from audiomind.processing.stem_balance import TRIM_STEM_RANGE

        for key, db in value.items():
            if key not in _STEM_TRIM_KEYS:
                raise ValueError(
                    f"stem_trims key {key!r} not allowed; expected one of "
                    f"{', '.join(_STEM_TRIM_KEYS)}"
                )
            if not (TRIM_STEM_RANGE[0] <= db <= TRIM_STEM_RANGE[1]):
                raise ValueError(
                    f"stem_trims[{key}] must be in "
                    f"[{TRIM_STEM_RANGE[0]}, {TRIM_STEM_RANGE[1]}]"
                )
        return value


@router.post(
    "/mix/{session_id}",
    summary="Submit a mix job and return immediately (HTTP 202)",
    status_code=status.HTTP_202_ACCEPTED,
)
async def submit_mix(
    session_id: str,
    background_tasks: BackgroundTasks,
    payload: MixJobRequest | None = None,
    _: object = Depends(require_license),
    ctx: UserContext | None = Depends(get_optional_user_context),
    _owned: SessionData = Depends(require_session_owner),
    _anon: None = Depends(require_anonymous_operation("mix_job")),
) -> dict[str, Any]:
    """Queue the Mix Engine for a session and return a job id at once.

    This is the non-blocking twin of ``POST /api/session/{id}/mix``. The
    difference is not cosmetic: the blocking form holds the HTTP connection
    for the whole DSP chain, which is what an edge proxy answers with 502/504
    once the mix outlasts the proxy timeout. This returns in milliseconds and
    lets the client poll ``GET /jobs/mix/{job_id}`` for the real state.

    The heavy chain still runs in the same gated pool as the blocking
    endpoint, so the DSP concurrency policy is unchanged.
    """
    from audiomind.api.upload import sessions

    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )
    if demo_guard.duration_over_limit(
        session.analysis.duration_seconds if session.analysis else None
    ):
        raise HTTPException(
            status_code=422,
            detail=demo_guard.demo_duration_message(settings.demo_max_duration_seconds),
        )

    request = payload or MixJobRequest()
    options = MixJobOptions(
        dimension_enabled=request.dimension_enabled,
        auto_balance=request.auto_balance,
        stem_trims=request.stem_trims,
        character=request.character if request else None,
        character_seed=request.character_seed if request else None,
    )
    result = submit_mix_job(
        session_id,
        options,
        original_path=str(session.original_path),
        owner_user_id=ctx.user_id if ctx is not None else None,
    )
    if result.status is not JobCreateStatus.WRITE_CONFIRMED or result.record is None:
        # Fail close: only a durably confirmed creation may flip the session
        # to processing and dispatch the mix. Public detail stays generic.
        raise job_creation_unavailable(result, kind="mix")
    record = result.record
    token = result.token
    if token is None:
        raise job_creation_unavailable(result, kind="mix")

    # Mark the session as mixing BEFORE the task starts so a concurrent
    # GET /session/{id} never reports a running mix as absent.
    session.mix_status = "processing"
    background_tasks.add_task(
        run_mix_job, record.job_id, session_id, options, token=token
    )
    return {
        "job_id": record.job_id,
        "session_id": session_id,
        "status": record.status.value,
        "poll_url": f"/api/jobs/mix/{record.job_id}",
    }


@router.get(
    "/mix/{job_id}",
    summary="Query status and result of a mix job",
)
async def get_mix_job(
    job_id: str,
    _owner: None = Depends(JobOwnerGuard("Mix job '{job_id}' not found")),
) -> dict[str, Any]:
    """Report the state of a submitted mix job.

    A job whose worker died mid-mix is reported as ``error``: the worker is
    what normally writes the terminal state, so a dead worker would otherwise
    leave a ``processing`` row that the client polls forever. The lease is
    what makes that orphan detectable.
    """
    store = get_job_store()
    record = store.get(job_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Mix job '{job_id}' not found",
        )
    if is_stale(record):
        return {
            **public_view(record),
            "status": "error",
            "error": "The job was interrupted (the worker stopped before it finished)",
        }
    return {**public_view(record), **_fresh_download(record)}


def _fresh_download(record: Any) -> dict[str, Any]:
    """Re-sign the R2 URL on every read instead of persisting a dead one.

    The presigned URL minted when the job completed expires (1 h by
    default). If it were stored in the job row, any mix finished more than
    an hour ago would hand the client a 403 on a job that is perfectly
    valid — and there would be no way to recover it, because the only copy
    of the URL was the expired one. So the row keeps the stable ``r2_key``
    and the URL is minted per request:

    - ``r2_public_url`` configured → stable public URL, never expires.
    - otherwise → fresh presigned URL for the same key.
    """
    if getattr(record, "status", None) != "completed":
        return {}
    result = getattr(record, "result", None)
    if not isinstance(result, dict):
        return {}
    key = result.get("r2_key")
    if not key:
        # A completed row without a key has nothing to re-sign. Returning it
        # untouched is better than inventing a URL that 403s.
        return {}
    if settings.r2_public_url:
        url = f"{settings.r2_public_url.rstrip('/')}/{key}"
    else:
        try:
            url = storage.presigned_url(key)
        except storage.StorageError:
            # R2 unreachable right now: the row is still valid, we just
            # cannot sign for it. Better an absent URL the client can
            # re-request than a 500.
            logger.warning("Could not re-sign R2 url for %s", key, exc_info=True)
            return {}
    return {"result": {**result, "download_url": url}}


# ── Stem separation jobs ──────────────────────────────────────────────────
# Same /jobs/<kind>/{job_id} shape as mastering and mix so the frontend keeps
# one polling client and one state machine for every job kind.


#: Reported when a job outlived its lease. Same reason as the mix job: a
#: worker killed mid-Demucs cannot write the reason itself.
_STALE_SEPARATE_ERROR = (
    "The job was interrupted (the worker stopped before it finished)"
)


@router.get(
    "/separate/{job_id}",
    summary="Query status and result of a stem-separation job",
)
async def get_separate_job(
    job_id: str,
    _owner: None = Depends(JobOwnerGuard("Separate job '{job_id}' not found")),
) -> dict[str, Any]:
    """Report the state of a submitted separation job.

    A job whose worker died is reported as ``error`` via the lease, exactly
    like the mix job. On completion every stem gets a freshly minted download
    URL: the R2 presigned URL is never persisted, because any separation older
    than its expiry would otherwise hand the client a 403 on a valid job.
    """
    store = get_job_store()
    record = store.get(job_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Separate job '{job_id}' not found",
        )
    if is_stale(record):
        return {
            **public_view(record),
            "status": "error",
            "error": _STALE_SEPARATE_ERROR,
        }
    return {**public_view(record), **_fresh_stem_urls(record)}


def _fresh_stem_urls(record: Any) -> dict[str, Any]:
    """Re-sign each stem's R2 URL on read instead of persisting dead ones.

    The result's ``stems`` list holds the stable ``r2_key`` for every stem; a
    presigned URL minted at completion expires, so it is minted per request
    here (the same reasoning as ``_fresh_download`` for the mix job).
    """
    if getattr(record, "status", None) != "completed":
        return {}
    result = getattr(record, "result", None)
    if not isinstance(result, dict):
        return {}
    stems = result.get("stems")
    if not isinstance(stems, list):
        return {}

    signed: list[Any] = []
    for stem in stems:
        if not isinstance(stem, dict):
            signed.append(stem)
            continue
        key = stem.get("r2_key")
        if not key:
            signed.append(stem)
            continue
        try:
            if settings.r2_public_url:
                url = f"{settings.r2_public_url.rstrip('/')}/{key}"
            else:
                url = storage.presigned_url(key)
            signed.append({**stem, "download_url": url})
        except storage.StorageError:
            logger.warning("Could not re-sign stem url for %s", key, exc_info=True)
            signed.append(stem)
    return {"result": {**result, "stems": signed}}


# ── Agent jobs (Productor IA) ─────────────────────────────────────────────
# Same /jobs/<kind>/{job_id} shape as mastering, mix and stem separation so the
# frontend keeps one polling client and one state machine for every job kind.

#: Reported when an agent job outlived its lease. Same reason as the mix job: a
#: worker killed mid-run cannot write the reason itself.
_STALE_AGENT_ERROR = "The job was interrupted (the worker stopped before it finished)"


class AgentRunRequest(BaseModel):
    """Optional body of ``POST /jobs/agent/{session_id}``.

    ``prompt`` is the user's own words ("make the vocal sit forward"). It rides
    on the loop's first turn, so the diagnosis and the mix loop both see it.
    Omitted keeps the loop's default directive.

    ``decision`` is THE user's final word on the route, and it is the whole point
    of the analysis breakpoint: the analysis job proposes, the user decides, and
    the value comes back here. It is a closed literal, not a free string, because
    a typo that selects a nonexistent route means "the user chose one thing and
    the system ran another" -- a silent substitution is the one failure this
    control exists to prevent. Omitted keeps ``"auto"``: follow Brik's verdict,
    which is exactly the pre-feature behavior.

    ``extra="forbid"`` on purpose: a typo in a field name must be a 422 now, not
    a silently ignored instruction later.
    """

    model_config = ConfigDict(extra="forbid")

    prompt: str | None = None
    decision: Decision = "auto"


@router.post(
    "/agent/{session_id}",
    summary="Submit an agentic mix+master job and return immediately (202)",
    status_code=status.HTTP_202_ACCEPTED,
)
async def submit_agent(
    session_id: str,
    background_tasks: BackgroundTasks,
    payload: AgentRunRequest | None = None,
    _: object = Depends(require_license),
    ctx: UserContext | None = Depends(get_optional_user_context),
    _owned: SessionData = Depends(require_session_owner),
    _anon: None = Depends(require_anonymous_operation("agent_job")),
) -> dict[str, Any]:
    """Queue the Productor IA for a session and return a job id at once.

    Same contract as ``POST /jobs/mix/{id}``: the heavy chain does not hold the
    HTTP connection, which is what an edge proxy answers with 502/504 once a run
    outlasts the proxy timeout. A full run is Demucs plus the mix chain plus N
    LLM turns, so that timeout is not hypothetical.

    The transport is preflighted here: a deployment with no usable LLM
    credential gets a 503 now instead of a job that dies minutes later.
    """
    from audiomind.api.upload import sessions

    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )
    if demo_guard.duration_over_limit(
        session.analysis.duration_seconds if session.analysis else None
    ):
        raise HTTPException(
            status_code=422,
            detail=demo_guard.demo_duration_message(settings.demo_max_duration_seconds),
        )

    try:
        ensure_transport_available()
    except TransportUnavailableError as exc:
        logger.error("Agent transport unavailable: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=public_error_detail(),
        ) from exc

    request = payload or AgentRunRequest()
    result = submit_agent_job(
        session_id,
        prompt=request.prompt,
        owner_user_id=ctx.user_id if ctx is not None else None,
    )
    if result.status is not JobCreateStatus.WRITE_CONFIRMED or result.record is None:
        # Fail close: only a durably confirmed creation may dispatch the agent.
        raise job_creation_unavailable(result, kind="agent")
    token = result.token
    if token is None:
        raise job_creation_unavailable(result, kind="agent")
    background_tasks.add_task(
        run_agent_job,
        result.record.job_id,
        session_id,
        request.prompt,
        request.decision,
        token=token,
    )
    return {
        "job_id": result.record.job_id,
        "session_id": session_id,
        "status": result.record.status.value,
        "poll_url": f"/api/jobs/agent/{result.record.job_id}",
    }


@router.post(
    "/agent/{session_id}/analyze",
    summary="Analyze a session and return Brik's verdict + routes (202)",
    status_code=status.HTTP_202_ACCEPTED,
)
async def submit_agent_analyze(
    session_id: str,
    background_tasks: BackgroundTasks,
    _: object = Depends(require_license),
    ctx: UserContext | None = Depends(get_optional_user_context),
    _owned: SessionData = Depends(require_session_owner),
    _anon: None = Depends(require_anonymous_operation("agent_analyze_job")),
) -> dict[str, Any]:
    """The FIRST breakpoint: measure, judge, and ask the user which route to run.

    Marketing-wise this is "analizar y proponer"; technically it is the job that
    produces the :class:`AudioVerdict` and stops. It is deliberately NOT the full
    chain: the user has the last word on the route, so the chain may not start
    until they give it.

    Validation mirrors ``submit_agent`` exactly (404 no session, 400 no audio,
    503 no transport) -- a client that already polls the mix job should not learn
    a second error vocabulary for the same three failures.

    The duration gate is deliberately ABSENT here. It exists to cap the cost of
    the expensive chain; this job runs no Demucs and no render, so refusing to
    analyze a long file would block the user from being told anything about it at
    all. The gate stays where it belongs: on the job that actually costs minutes.
    """
    from audiomind.api.upload import sessions

    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )

    try:
        ensure_transport_available()
    except TransportUnavailableError as exc:
        logger.error("Agent analyze transport unavailable: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=public_error_detail(),
        ) from exc

    result = submit_analyze_job(
        session_id, owner_user_id=ctx.user_id if ctx is not None else None
    )
    if result.status is not JobCreateStatus.WRITE_CONFIRMED or result.record is None:
        # Fail close: only a durably confirmed creation may dispatch the
        # analysis job.
        raise job_creation_unavailable(result, kind="agent_analyze")
    token = result.token
    if token is None:
        raise job_creation_unavailable(result, kind="agent_analyze")
    background_tasks.add_task(
        run_analyze_job, result.record.job_id, session_id, token=token
    )
    return {
        "job_id": result.record.job_id,
        "session_id": session_id,
        "status": result.record.status.value,
        "poll_url": f"/api/jobs/agent/{result.record.job_id}",
    }


@router.get(
    "/agent/{job_id}",
    summary="Query status and result of an agentic mix+master job",
)
async def get_agent_job(
    job_id: str,
    _owner: None = Depends(JobOwnerGuard("Agent job '{job_id}' not found")),
) -> dict[str, Any]:
    """Report the state of a submitted agent job.

    A job whose worker died mid-run is reported as ``error`` via the lease,
    exactly like the mix job: otherwise a dead worker leaves a ``processing`` row
    that the client polls forever.

    On completion the audio URLs are re-minted here, never stored: a presigned
    URL minted at completion expires, and a stored one would hand the client a
    403 on a valid job an hour later.
    """
    store = get_job_store()
    record = store.get(job_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Agent job '{job_id}' not found",
        )
    if is_stale(record):
        return {
            **public_view(record),
            "status": "error",
            "error": _STALE_AGENT_ERROR,
        }
    return {**public_view(record), **_fresh_agent_assets(record)}


@router.get(
    "/agent/{job_id}/events",
    summary="Stream agent job state and completed stems as server-sent events",
)
def stream_agent_job(
    job_id: str,
    _owner: None = Depends(JobOwnerGuard("Agent job '{job_id}' not found")),
) -> StreamingResponse:
    """Stream durable job snapshots until the agent run reaches a terminal state.

    The job store remains the source of truth. This endpoint only adapts its
    snapshots to SSE; it does not add a second in-process event bus that could
    diverge across container restarts or replicas.
    """
    record = get_job_store().get(job_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Agent job '{job_id}' not found",
        )

    def events() -> Iterator[str]:
        last_payload: str | None = None
        last_heartbeat = time.monotonic()
        while True:
            current = get_job_store().get(job_id)
            if current is None:
                return

            if is_stale(current):
                payload = {
                    **public_view(current),
                    "status": "error",
                    "error": _STALE_AGENT_ERROR,
                }
            else:
                payload = {**public_view(current), **_fresh_agent_assets(current)}

            encoded = json.dumps(
                payload, ensure_ascii=False, separators=(",", ":"), default=str
            )
            if encoded != last_payload:
                yield f"event: status\ndata: {encoded}\n\n"
                last_payload = encoded
                last_heartbeat = time.monotonic()
            elif time.monotonic() - last_heartbeat >= 15:
                yield ": keep-alive\n\n"
                last_heartbeat = time.monotonic()

            if payload["status"] in {"completed", "error"}:
                return
            time.sleep(1)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


def _fresh_agent_assets(record: Any) -> dict[str, Any]:
    """Re-sign the agent's audio URLs on every read.

    Same reasoning as ``_fresh_download``: the row keeps the stable ``r2_key``
    and the URL is minted per request. An asset with no key (R2 was unconfigured
    when the job ran) passes through untouched, because its ``local_path`` is the
    honest answer.
    """
    if getattr(record, "status", None) != "completed":
        return {}
    result = getattr(record, "result", None)
    if not isinstance(result, dict):
        return {}
    audio = result.get("audio")
    if not isinstance(audio, dict):
        return {}

    refreshed: dict[str, Any] = {}
    for kind, asset in audio.items():
        if not isinstance(asset, dict) or not asset.get("r2_key"):
            refreshed[kind] = asset
            continue
        refreshed[kind] = {**asset, "url": _agent_url(asset["r2_key"])}
    return {"result": {**result, "audio": refreshed}}


def _agent_url(key: str) -> str | None:
    """Stable public URL when configured, fresh presigned URL otherwise."""
    if settings.r2_public_url:
        return f"{settings.r2_public_url.rstrip('/')}/{key}"
    try:
        return storage.presigned_url(key)
    except storage.StorageError:
        logger.warning("Could not re-sign agent url for %s", key, exc_info=True)
        return None
