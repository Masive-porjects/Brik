"""Async mix job orchestration.

Separates *submitting* a mix from *running* it, so the HTTP response returns
immediately with a job id instead of holding a proxy connection open for the
whole DSP chain (the 502/504 that made long mixes unusable).

The work itself still runs in a ``BackgroundTasks`` entry. That is a
deliberate, bounded choice: the point of this module is the response, and the
*state* durability lives in ``job_store`` (Supabase), not in the task. If the
container dies mid-mix the row keeps its lease, the reader notices the lease
expired, and the job is reported as ``error`` instead of spinning forever.

Progress honesty
----------------
``progress`` here is REAL: ``build_mix`` takes a ``progress_cb`` and reports
``(percent, stage)`` at the boundaries of the DSP chain, and this module
forwards every report into the durable job record. Nothing is interpolated by
this layer -- the UI only shows a number the engine measured.

The chain's first step (Demucs stem separation) exposes no callback: it is a
single long native inference, so the engine honestly reports 0 % for that
stretch. The UI renders that gap as an indeterminate arc instead of a frozen
``0 %``. The upload to R2 is reported as its own ``upload`` stage at 99 %;
100 % is written only once the bytes exist in R2.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from audiomind.config import settings
from audiomind.processing.mix_engine import build_mix
from audiomind.services import (
    demo_guard,
    object_keys,
    project_assets,
    r2_ledger,
    session_fencing,
    storage,
    usage_meter,
)
from audiomind.services.job_store import JobRecord, JobStatus, get_job_store
from audiomind.services.render_paths import RenderTarget
from audiomind.services.session_fencing import FenceToken

logger = logging.getLogger(__name__)

#: Session fence captured at submit time, per job id, handed to the runner
#: (Bloque 2b). A reset or delete between submit and the end of the run then
#: keeps the mix from being published onto the session. Popped by the runner.
_submit_fences: dict[str, FenceToken] = {}
_submit_fences_lock = threading.Lock()


def _session_fence(session_id: str) -> FenceToken | None:
    """Snapshot the session's fence now; ``None`` when it is not in memory."""
    from audiomind.api.upload import sessions

    session = sessions.get(session_id)
    return session_fencing.snapshot(session) if session is not None else None

#: One heartbeat thread per running job would be wasteful; a single daemon
#: per process keeps every job's lease fresh while the DSP is in flight.

#: Progress reported while the chain is running. Not a guess at a percentage:
#: the job is genuinely not finished, so it reports nothing accomplished.
_RUNNING_PROGRESS = 0
_DONE_PROGRESS = 100


class MixJobOptions:
    """The validated mix options captured at submit time.

    Frozen at submit time on purpose: the job outlives the request, so it must
    not read from a Pydantic request model that is about to be freed.
    """

    __slots__ = (
        "dimension_enabled",
        "auto_balance",
        "stem_trims",
        "character",
        "character_seed",
    )

    def __init__(
        self,
        *,
        dimension_enabled: bool = True,
        auto_balance: bool = False,
        stem_trims: dict[str, float] | None = None,
        character: str | None = None,
        character_seed: int | None = None,
    ) -> None:
        self.dimension_enabled = dimension_enabled
        self.auto_balance = auto_balance
        self.stem_trims = dict(stem_trims) if stem_trims else None
        self.character = character
        self.character_seed = character_seed


def submit_mix_job(
    session_id: str,
    options: MixJobOptions,
    *,
    original_path: str,
) -> JobRecord:
    """Register a mix job and return it in ``processing`` state.

    The caller is responsible for having validated the session and its audio
    first; this function only records intent durably.
    """
    store = get_job_store()
    record = store.create("mix", session_id=session_id)
    token = _session_fence(session_id)
    if token is not None:
        with _submit_fences_lock:
            _submit_fences[record.job_id] = token
    logger.info("Mix job %s queued for session %s", record.job_id, session_id)
    return record


def run_mix_job(job_id: str, session_id: str, options: MixJobOptions) -> None:
    """Execute a submitted mix job. Runs as the background task.

    Never raises: a failure is recorded on the job so the poller learns about
    it, because an exception escaping into a BackgroundTask would be logged
    and dropped, leaving the client waiting on a job that already died.
    """
    store = get_job_store()
    stop = threading.Event()
    # The fence from submit time; a job run without a submit (tests, a retry)
    # fences from now on.
    with _submit_fences_lock:
        token = _submit_fences.pop(job_id, None)
    if token is None:
        token = _session_fence(session_id)
    store.update(job_id, progress=_RUNNING_PROGRESS, stage="split")
    heartbeat = threading.Thread(
        target=_heartbeat_loop, args=(store, job_id, stop), daemon=True
    )
    heartbeat.start()

    def _progress(pct: float, stage: str) -> None:
        """Forward DSP pipeline progress into the durable job record.

        Progress is UI feedback, never a reason to fail the job: a store
        write that fails here must not take down a mix whose bytes are
        already on their way to R2.
        """
        try:
            store.update(job_id, progress=int(round(pct)), stage=stage)
        except Exception:
            logger.warning("Progress update failed for job %s", job_id)

    try:
        _delivered = _execute(
            job_id, session_id, options, progress_cb=_progress, token=token
        )
        store.update(
            job_id,
            status=JobStatus.COMPLETED,
            progress=_DONE_PROGRESS,
            result=_delivered,
        )
        logger.info("Mix job %s completed", job_id)
    except Exception as exc:
        logger.exception("Mix job %s failed", job_id)
        _mark_mix_failed(session_id, token=token)
        store.update(
            job_id,
            status=JobStatus.ERROR,
            error=str(exc) or exc.__class__.__name__,
        )
    finally:
        stop.set()


def _heartbeat_loop(store: Any, job_id: str, stop: threading.Event) -> None:
    """Refresh the job lease until the job finishes.

    The lease is what lets a reader tell "still running" from "the worker
    died". Without it, an OOM kill during a mix looks identical to a slow mix.
    """
    interval = max(5, settings.job_lease_seconds // 3)
    while not stop.wait(interval):
        store.heartbeat(job_id)


def _execute(
    job_id: str,
    session_id: str,
    options: MixJobOptions,
    *,
    progress_cb: Callable[[float, str], None] | None = None,
    token: FenceToken | None = None,
) -> dict[str, Any]:
    """Run the DSP chain on the gated pool, then upload the result.

    ``get_or_create_flight`` is reused so a double-click submits ONE DSP run
    instead of two: concurrent jobs for the same session share a single
    Future. Waiting on that Future is safe because a Starlette background task
    runs in its own threadpool, never in the (possibly single-worker) DSP
    pool -- otherwise the wait would deadlock against its own gate.

    Returns the deliverable payload (R2 key + download URL + analysis).

    The engine writes a unique temp file. It is uploaded as is (the key holds
    exactly this mix) and renamed over ``{id}_mix.wav`` only in the fenced
    publication (Bloque 3A S3); a mix the fence rejects never touches the
    published mix's bytes, and its temp file is removed.
    """
    render = RenderTarget.for_final(settings.output_dir / f"{session_id}_mix.wav")
    try:
        return _render_and_record(
            job_id, session_id, options, render, progress_cb=progress_cb, token=token
        )
    finally:
        render.discard()


def _render_and_record(
    job_id: str,
    session_id: str,
    options: MixJobOptions,
    render: RenderTarget,
    *,
    progress_cb: Callable[[float, str], None] | None,
    token: FenceToken | None,
) -> dict[str, Any]:
    """The body of :func:`_execute`: DSP into ``render.temp``, upload, publish."""
    outcome: dict[str, Any] = {}

    def _work() -> None:
        dimension_profiles: dict[str, dict[str, Any]] | None = (
            None if options.dimension_enabled else {}
        )
        from audiomind.api.upload import sessions
        
        owner = sessions.get(session_id)
        with usage_meter.metered(
            "mix",
            user_id=getattr(owner, "owner_id", None),
            project_id=getattr(owner, "project_id", None),
        ):
            outcome["result"] = build_mix(
                session_id,
                _original_path(session_id),
                dimension_profiles=dimension_profiles,
                auto_balance=options.auto_balance,
                stem_trims=options.stem_trims,
                progress_cb=progress_cb,
                character=options.character,
                character_seed=options.character_seed,
                output_path=render.temp,
            )

    future = demo_guard.get_or_create_flight(session_id, f"job:{job_id}", _work)
    future.result()  # re-raises whatever the DSP raised
    result = outcome.get("result")
    if not result:
        raise RuntimeError("Mix pipeline produced no result")
    # The R2 upload is a real wait after the DSP is done. Reporting it as its
    # own stage keeps the last seconds honest instead of leaving the ring at
    # the DSP's final checkpoint until the job flips to 100.
    if progress_cb is not None:
        progress_cb(99, "upload")
    rendered = result.get("mix_path")
    delivered = render.relocated(_deliver(result, session_id))
    _record_mix_on_session(
        session_id,
        local_path=str(render.published_path(rendered)) if rendered else None,
        r2_key=delivered["r2_key"],
        analysis=delivered["analysis"],
        token=token,
        promote=render,
        job_id=job_id,
    )
    return dict(delivered)


def _original_path(session_id: str) -> str:
    from audiomind.api.upload import sessions

    session = sessions.get(session_id)
    if not session or not session.original_path:
        raise RuntimeError(f"Session {session_id} has no audio to mix")
    if not Path(session.original_path).exists():
        raise RuntimeError(f"Audio for session {session_id} is missing on disk")
    return str(session.original_path)


def _deliver(result: dict[str, Any], session_id: str) -> dict[str, Any]:
    """Upload the mix to R2 and describe how to fetch it.

    The local ``mix_path`` is kept out of the job result on purpose: it is
    on the ephemeral container disk, so advertising it as the deliverable is how a
    completed job ends up pointing at a file that no longer exists.
    """
    local_path = result.get("mix_path")
    if not local_path:
        raise RuntimeError("Mix pipeline produced no output file")

    key = object_keys.key_for_session(session_id, "mixes", f"{session_id}_mix.wav")
    storage.upload_file(local_path, key, content_type="audio/wav")

    payload = {k: v for k, v in result.items() if k != "mix_path"}
    return {
        "r2_key": key,
        "download_url": storage.presigned_url(key),
        "content_type": "audio/wav",
        "analysis": payload,
        "mix_status": "completed",
    }


def _record_mix_on_session(
    session_id: str,
    *,
    local_path: str | None,
    r2_key: str,
    analysis: dict[str, Any],
    token: FenceToken | None = None,
    promote: RenderTarget | None = None,
    job_id: str | None = None,
) -> None:
    """Publish the delivered mix onto the session so mastering can consume it.

    This is the async twin of the writes at the end of the sync mix endpoint
    (``api/mix.py``). Without it the session keeps ``mix_status="processing"``
    forever: the client gate never opens, ``GET /audio/mix`` 404s, and
    ``_resolve_master_input`` silently falls back to mastering the ORIGINAL
    instead of the mix -- a wrong-output bug that reports no error.

    ``r2_key`` is the durable half. ``mix_path`` is a local path on the
    ephemeral container disk, so the key is what lets a redeployed container
    re-fetch the bytes.

    Never raises: the audio is already in R2 by the time this runs, so failing
    the job over session bookkeeping would throw away a finished mix. The key
    is in the job payload regardless, so the client can still fetch it.

    Fencing (Bloque 2b): ``token`` is the job's session fence. After a reset,
    a delete, or for a session of another owner behind the same id, nothing
    is written: the mix stays in the job payload only, and its key is
    recorded in the ledger as superseded (``stale_fence``) so retention sees
    an object no session points at. ``None`` is the unfenced legacy caller.

    ``promote`` is the render ``local_path`` publishes: its temp file is
    renamed over ``local_path`` in the same fenced block as the stamps
    (Bloque 3A S3). The caller removes it when the fence rejects it.

    ``job_id``: a mix published here for a project session is also copied into
    the project as a durable asset (Bloque 3B B4); a fenced-off mix is not.
    """
    try:
        from audiomind.api.upload import sessions
        from audiomind.session_store import save_sessions

        session = sessions.get(session_id)
        if session is None:
            logger.warning(
                "Mix for session %s was delivered but the session is gone", session_id
            )
            if token is not None:
                r2_ledger.record_superseded(
                    SimpleNamespace(session_id=session_id),
                    [r2_key],
                    replaced_by=None,
                    reason="stale_fence",
                )
            return
        with session_fencing.hold(token, session) as fence:
            previous = session.mix_r2_key
            if fence.entry:
                if promote is not None:
                    promote.promote()
                # Only record a local pointer that actually resolves. The
                # container can be replaced between the upload and this write,
                # and a dead path would send the resolver into a guaranteed 400
                # instead of falling back to R2.
                local_ok = bool(local_path and Path(local_path).exists())
                if local_ok:
                    session.mix_path = str(local_path)
                session.mix_r2_key = r2_key
                session.mix_metadata = analysis.get("mix_metadata")
                session.mix_analysis = {**analysis, "mix_status": "completed"}
                session.mix_status = "completed"
        if not fence.entry:
            logger.info(
                "Session %s moved on (reset, delete or another owner): the "
                "delivered mix %s was not published",
                session_id,
                storage.redact_key(r2_key),
            )
            r2_ledger.record_superseded(
                session, [r2_key], replaced_by=None, reason="stale_fence"
            )
            return
        # The previous mix stays in the bucket; retention needs it on record
        # (Bloque 2 U4). Never raises.
        r2_ledger.record_superseded(
            session, [previous], replaced_by=r2_key, reason="mix_replaced"
        )
        demo_guard.touch(session_id)
        save_sessions(sessions)
        if job_id is not None:
            project_assets.register_session_mix(session_id, r2_key, job_id)
        logger.info(
            "Session %s registered the delivered mix (r2_key=%s, local=%s)",
            session_id,
            storage.redact_key(r2_key),
            "yes" if session.mix_path else "no",
        )
    except Exception:
        logger.exception(
            "Mix for session %s is in R2 but could not be registered on the "
            "session; mastering will need source='mix' with a re-hydration",
            session_id,
        )


def _mark_mix_failed(session_id: str, *, token: FenceToken | None = None) -> None:
    """Record a failed mix on the session so the client gate stops waiting.

    ``mix_path`` / ``mix_analysis`` / ``mix_r2_key`` are intentionally left
    alone: they describe the last DELIVERED mix, which stays downloadable after
    a failed re-mix. Same contract as the sync endpoint's failure branch.

    Never raises -- it runs inside the job's own ``except``. A job fenced off
    by a reset or delete (``token``) leaves the session alone.
    """
    try:
        from audiomind.api.upload import sessions
        from audiomind.session_store import save_sessions

        session = sessions.get(session_id)
        if session is None:
            return
        with session_fencing.hold(token, session) as fence:
            if fence.entry:
                session.mix_status = "failed"
        if fence.entry:
            save_sessions(sessions)
    except Exception:
        logger.exception(
            "Could not mark the mix failed on session %s", session_id
        )
