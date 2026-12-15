import asyncio
import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from audiomind.api.auth import UserContext, get_optional_user_context
from audiomind.api.ownership import require_owner
from audiomind.config import settings
from audiomind.middleware.body_limit import stream_upload_to
from audiomind.models.audio import (
    SESSION_RESPONSE_EXCLUDE,
    ProcessingStatus,
    SessionData,
)
from audiomind.services import (
    demo_guard,
    object_keys,
    r2_ledger,
    session_fencing,
    stage_metrics,
    storage,
)
from audiomind.services.audio_formats import (
    SUPPORTED_FORMATS_TEXT,
    AudioFormatError,
    content_type_for,
    is_supported,
    needs_transcode,
    normalize_upload,
)
from audiomind.session_store import (
    forget_session,
    load_sessions,
    persist_session_confirmed,
    save_sessions,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# Client-facing failure details. They say nothing about storage internals: a
# raw ``StorageError`` names the key, the bucket or the missing secret.
_EMPTY_UPLOAD_DETAIL = "The uploaded file is empty. Choose an audio file with content."
_R2_UPLOAD_FAILED_DETAIL = "The original could not be stored durably. Retry the upload."
_PERSIST_FAILED_DETAIL = "The upload could not be registered durably. Retry the upload."

# Session store — restored from disk so sessions survive restarts/redeploys
# when a persistent volume is mounted at /app/uploads.
sessions: dict[str, SessionData] = load_sessions()

# Strong references to background analysis tasks so they are never GC'd
_background_tasks: set[asyncio.Future[Any]] = set()


@router.post(
    "/upload",
    response_model=SessionData,
    response_model_exclude=SESSION_RESPONSE_EXCLUDE,
)
async def upload_audio(
    ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
    file: UploadFile = File(...),
) -> SessionData:
    """Upload an audio file for mastering analysis.

    Timed as the ``upload`` stage (preview-30s S13); the steps and their
    durability order are in :func:`_upload_audio`.
    """
    size_bytes = getattr(file, "size", None)  # set by the multipart parser
    with stage_metrics.stage("upload", size_bytes=size_bytes) as timed:
        session = await _upload_audio(ctx, file)
        timed.label(session_id=session.session_id)
    return session


async def _upload_audio(ctx: UserContext | None, file: UploadFile) -> SessionData:
    """Upload an audio file for mastering analysis.

    Auth is optional so the public demo keeps working anonymously. When the
    caller is signed in, the session records their id as ``owner_id``; private
    endpoints (SongStarter) use it to deny cross-user access.

    Durability order (Slice 2, do not reorder): validate -> stream -> transcode
    -> confirm the final local file is non-empty -> demo duration guard ->
    confirm the original in R2 -> persist the session with ``original_r2_key``
    -> only then schedule analysis. A rejection before the R2 write leaves no
    session, no row and no object behind.

    When R2 is NOT configured (local development) the upload is local-only:
    ``original_r2_key`` stays ``None`` and the session cannot survive a restart
    of a container without a persistent volume. With R2 configured, a failed
    or unconfirmed write is a clean 502 and nothing is kept.
    """
    # Validate file type against the shared upload policy.
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    suffix = Path(file.filename).suffix.lower()
    if not is_supported(suffix):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported format '{suffix}'. Supported: {SUPPORTED_FORMATS_TEXT}."
            ),
        )

    # Create session id and destination before streaming so a failed upload
    # can always clean up its own partial file.
    session_id = str(uuid.uuid4())
    raw_path = (settings.upload_dir / f"{session_id}{suffix}").resolve()

    # Stream to disk in bounded chunks: the file is never fully buffered in
    # memory and the exact file limit is enforced as the bytes arrive. The
    # helper removes the partial file on any failure (including cancellation).
    try:
        await stream_upload_to(file, raw_path)
    finally:
        await file.close()

    # Containers soundfile cannot read (M4A/AAC/WMA) are decoded once to WAV.
    # The decode is subprocess-bound, so it runs off the event loop.
    file_path = raw_path
    if needs_transcode(suffix):
        file_path = (settings.upload_dir / f"{session_id}.wav").resolve()
        try:
            file_path = await asyncio.to_thread(normalize_upload, raw_path, file_path)
        except AudioFormatError as exc:
            raw_path.unlink(missing_ok=True)
            file_path.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def _discard_local_files() -> None:
        raw_path.unlink(missing_ok=True)
        file_path.unlink(missing_ok=True)

    # The file the pipeline consumes must be complete before anything claims
    # it is durable: an empty original can never be one.
    if not file_path.exists() or file_path.stat().st_size <= 0:
        _discard_local_files()
        raise HTTPException(status_code=400, detail=_EMPTY_UPLOAD_DETAIL)

    # Demo duration guard: reject overlength uploads BEFORE any R2 write and
    # before any session exists, so a rejection leaves nothing to clean up in
    # the store or the bucket. Every accepted format is read by soundfile
    # (transcoded ones are already WAV), so the probe is a fast header read.
    # A failed probe never rejects — the defensive checks in /process and
    # /master catch it later (the backend is the authority in the end).
    if settings.demo_max_duration_seconds > 0.0:
        duration = demo_guard.probe_duration(file_path)
        if duration is not None and duration > settings.demo_max_duration_seconds:
            _discard_local_files()
            raise HTTPException(
                status_code=422,
                detail=demo_guard.demo_duration_message(
                    settings.demo_max_duration_seconds
                ),
            )

    owner_id = ctx.user_id if ctx else None
    is_demo = ctx is None
    original_r2_key = await _store_original(
        session_id, owner_id, is_demo, file_path, _discard_local_files
    )

    session = SessionData(
        session_id=session_id,
        owner_id=owner_id,
        is_demo=is_demo,
        status=ProcessingStatus.ANALYZING,
        original_path=str(file_path),
        original_filename=file.filename,
        original_r2_key=original_r2_key,
    )
    sessions[session_id] = session

    # Register the session durably BEFORE any analysis is scheduled. Only a
    # confirmed write of THIS session counts.
    if not persist_session_confirmed(sessions, session_id):
        _roll_back_unpersisted_upload(session_id, original_r2_key, _discard_local_files)
        raise HTTPException(status_code=503, detail=_PERSIST_FAILED_DETAIL)

    demo_guard.touch(session_id)

    # Auto-analyze the uploaded audio in the background so the upload
    # returns immediately and the event loop never blocks on librosa.
    loop = asyncio.get_running_loop()
    # The analysis only closes the state it started from: a master request,
    # a reset or a delete while it runs is newer and keeps its own status
    # (review #4, R4-10).
    token = session_fencing.snapshot(session)

    def _analyze() -> None:
        try:
            from audiomind.analysis.analyzer import analyze_audio

            with stage_metrics.stage("analysis", session_id=session_id):
                session.analysis = analyze_audio(str(file_path))
        except Exception:
            pass  # Analysis is optional on upload; process will do it if needed
        finally:
            with session_fencing.hold(token, session) as fence:
                if fence.entry and session.status == ProcessingStatus.ANALYZING:
                    session.status = ProcessingStatus.UPLOADED
            # Trigger pre-render of all presets once analysis is ready —
            # ONLY in the default "all" mode. Demo ("on_demand") uploads
            # finish with status "uploaded" and zero automatic preset DSP.
            # Lazy import to avoid circular dependency (mastering imports upload).
            if (
                session.analysis is not None
                and settings.prerender_mode == "all"
            ):
                try:
                    from audiomind.api.mastering import _prerender_all_presets
                    _prerender_all_presets(
                        session_id=session_id,
                        input_path=str(file_path),
                        analysis=session.analysis,
                        token=token,
                    )
                except Exception:
                    pass  # Pre-render is best-effort; never break upload
            # Persist analysis + status so a restart doesn't lose the work
            save_sessions(sessions)

    task = loop.run_in_executor(None, _analyze)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    return session


async def _store_original(
    session_id: str,
    owner_id: str | None,
    is_demo: bool,
    file_path: Path,
    discard_local_files: Callable[[], None],
) -> str | None:
    """Store the final original in R2 and return its CONFIRMED key.

    ``None`` when R2 is not configured: the upload is then local-only by
    design (local development). With R2 configured, any failure -- including
    a missing key secret, which fails closed in ``object_keys`` -- removes the
    local files and raises a 502 whose detail names no storage internals.

    The key comes from ``object_keys`` (owner-scoped, unguessable); its
    filename is ``original{final suffix}``, never the client's filename.
    ``storage.upload_file`` returns only after ``head_object`` confirmed a
    non-empty object.
    """
    if not settings.r2_is_configured:
        return None
    key: str | None = None
    try:
        key = object_keys.session_object_key(
            session_id, owner_id, is_demo, "originals", f"original{file_path.suffix}"
        )
        # boto3 is blocking; keep it off the event loop.
        await asyncio.to_thread(
            storage.upload_file,
            str(file_path),
            key,
            content_type=content_type_for(file_path.suffix),
        )
    except Exception as exc:  # noqa: BLE001 - every storage failure is a 502 here
        logger.warning(
            "Original upload not confirmed code=R2_UPLOAD_FAILED session=%s key=%s "
            "error=%s",
            session_id,
            storage.redact_key(key),
            type(exc).__name__,
        )
        discard_local_files()
        raise HTTPException(status_code=502, detail=_R2_UPLOAD_FAILED_DETAIL) from exc
    return key


def _roll_back_unpersisted_upload(
    session_id: str,
    original_r2_key: str | None,
    discard_local_files: Callable[[], None],
) -> None:
    """Undo an upload whose session the store did not confirm.

    The session leaves memory and the backend together (``forget_session``).
    A confirmed R2 object is NOT deleted here: the outcome is ambiguous (the
    row may have landed after a timeout), and deleting bytes is irreversible.
    It is recorded in the R2 ledger as ``orphaned`` for retention instead.
    Local files are removed only when the rollback was confirmed; otherwise a
    surviving row may still point at them.

    The fence is forgotten FIRST, whatever the backend answers (the memory
    entry goes either way): nothing that captured a token before this point
    may publish into the dropped session (review #4, B2b U2).
    """
    session_fencing.forget(session_id)
    rolled_back = forget_session(sessions, session_id)
    if rolled_back:
        discard_local_files()
        logger.warning(
            "Upload not durable code=SESSION_PERSIST_FAILED session=%s rollback=confirmed",
            session_id,
        )
    else:
        logger.error(
            "Upload rollback unconfirmed code=SESSION_PERSIST_FAILED session=%s: "
            "the row may survive",
            session_id,
        )
    if original_r2_key is None:
        return
    try:
        r2_ledger.record(
            "orphaned",
            original_r2_key,
            session_id=session_id,
            reason=(
                "session persist failed after the R2 write; rollback "
                + ("confirmed" if rolled_back else "unconfirmed")
            ),
        )
        logger.warning(
            "Original %s of session %s kept in R2 and recorded as orphaned",
            storage.redact_key(original_r2_key),
            session_id,
        )
    except r2_ledger.LedgerError as exc:
        logger.debug("Unrecorded orphan for session %s is key %s", session_id, original_r2_key)
        logger.error(
            "Orphaned original %s of session %s could not be recorded: %s",
            storage.redact_key(original_r2_key),
            session_id,
            type(exc).__name__,
        )


@router.post("/session/new")
async def create_session(
    ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
    data: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Create a new processing session (used by SongStarter tests).

    Auth is optional to keep the legacy anonymous path working, but a signed-in
    caller owns the new session. SongStarter creates its working session here
    so the backend can verify ownership before generating or serving audio.
    """
    session_id = str(uuid.uuid4())
    sessions[session_id] = SessionData(
        session_id=session_id,
        owner_id=ctx.user_id if ctx else None,
        is_demo=ctx is None,
        status=ProcessingStatus.UPLOADED,
    )
    save_sessions(sessions)
    return {"session_id": session_id}


@router.get(
    "/session/{session_id}",
    response_model=SessionData,
    response_model_exclude=SESSION_RESPONSE_EXCLUDE,
)
async def get_session(
    session_id: str,
    ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
) -> SessionData:
    """Get session status and data."""
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    require_owner(session.owner_id, ctx, "Session not found", is_demo=session.is_demo)
    demo_guard.touch(session_id)
    return session
