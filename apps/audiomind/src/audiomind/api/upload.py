import asyncio
import logging
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from audiomind.api.auth import UserContext, get_optional_user_context
from audiomind.api.ownership import require_anonymous_operation, require_owner
from audiomind.config import settings
from audiomind.middleware.body_limit import stream_upload_to
from audiomind.models.audio import ProcessingStatus, SessionData
from audiomind.services import demo_guard, local_cleanup, storage
from audiomind.services.audio_formats import (
    SUPPORTED_FORMATS_TEXT,
    AudioFormatError,
    content_type_for,
    is_supported,
    needs_transcode,
    normalize_upload,
)
from audiomind.services.scratch import ScratchManager
from audiomind.session_store import forget_session, load_sessions, save_sessions

logger = logging.getLogger(__name__)

router = APIRouter()

# Client-facing failure messages. They deliberately say nothing about the
# storage internals: a raw ``StorageError`` names the bucket/endpoint.
_EMPTY_UPLOAD_DETAIL = "The uploaded file is empty. Choose an audio file with content."
_R2_UPLOAD_FAILED_DETAIL = "The original could not be stored durably. Retry the upload."
_PERSIST_FAILED_DETAIL = "The upload could not be registered durably. Retry the upload."

# Session store — restored from the local mirror at startup; the in-process
# dict is the read source and a write-behind digest persists to Postgres
# (file fallback). Requires a single uvicorn process. No Railway volume.
sessions: dict[str, SessionData] = load_sessions()

# Strong references to background analysis tasks so they are never GC'd
_background_tasks: set[asyncio.Future[Any]] = set()


@router.post(
    "/upload",
    response_model=SessionData,
    response_model_exclude={"original_r2_key"},
)
async def upload_audio(
    ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
    file: UploadFile = File(...),
    _anon: None = Depends(require_anonymous_operation("upload_session")),
) -> SessionData:
    """Upload an audio file for mastering analysis.

    Auth is optional so the public demo keeps working anonymously. When the
    caller is signed in, the session records their id as ``owner_id``; private
    endpoints (SongStarter) use it to deny cross-user access.

    Durability order (do not reorder): validate → stream → transcode → confirm
    the final local file → confirm the R2 object → register the session
    durably → only then schedule analysis/pre-render. ``200`` means all four
    durability conditions held.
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
        total = await stream_upload_to(file, raw_path)
    finally:
        await file.close()

    # An empty upload can never be a durable original: reject it before any
    # transcode, R2 call or session row exists.
    if total <= 0:
        raw_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=_EMPTY_UPLOAD_DETAIL)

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
            # P0-3.4.8: ``AudioFormatError`` is a controlled domain error.
            # ``audio_formats`` builds its message from the refused format
            # alone and logs ffmpeg's own text, so echoing it tells the client
            # which format failed and why without leaking a driver message, an
            # absolute path or a traceback.
            logger.warning("Audio format rejected: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

    # The file the pipeline will consume must be complete BEFORE we claim
    # durability: uploading a truncated/empty file and recording it as the
    # durable original would be a lie the backend cannot detect later.
    if not file_path.exists() or file_path.stat().st_size <= 0:
        raw_path.unlink(missing_ok=True)
        file_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=_EMPTY_UPLOAD_DETAIL)

    # Demo duration guard: reject overlength uploads BEFORE the R2 write and
    # BEFORE any session exists, so a rejected upload cannot leave an orphaned
    # object behind. Every accepted format is read by soundfile (transcoded
    # ones are already WAV), so the probe is a fast header read. A failed
    # probe never rejects — the defensive checks in /process and /master catch
    # it later (the backend is the authority in the end).
    if settings.demo_max_duration_seconds > 0.0:
        duration = demo_guard.probe_duration(file_path)
        if duration is not None and duration > settings.demo_max_duration_seconds:
            raw_path.unlink(missing_ok=True)
            file_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=422,
                detail=demo_guard.demo_duration_message(
                    settings.demo_max_duration_seconds
                ),
            )

    # Durable original: R2 comes FIRST. If the session row later turns out to
    # be ambiguous, the object it points at is already proven to exist. The
    # suffix is the FINAL pipeline file (WAV after a transcode), and the key
    # never uses the client-supplied filename: two clients can send the same
    # name, and only the session id keeps them apart.
    r2_key = storage.build_key(
        "originals", session_id, f"{session_id}{file_path.suffix}"
    )
    try:
        # boto3 is blocking; run it off the event loop.
        await asyncio.to_thread(
            storage.upload_file,
            str(file_path),
            r2_key,
            content_type=content_type_for(file_path.suffix),
        )
    except Exception as exc:  # noqa: BLE001 - every storage failure is a 502 here
        # ``upload_file`` only returns after ``head_object`` confirms a
        # non-empty object, so reaching here means the object is NOT durable.
        logger.warning(
            "Original upload not confirmed code=R2_UPLOAD_FAILED session=%s "
            "key=%s error=%s",
            session_id,
            r2_key,
            type(exc).__name__,
        )
        raw_path.unlink(missing_ok=True)
        file_path.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail=_R2_UPLOAD_FAILED_DETAIL) from exc

    # Create session data
    session = SessionData(
        session_id=session_id,
        owner_id=ctx.user_id if ctx else None,
        status=ProcessingStatus.UPLOADED,
        original_path=str(file_path),
        original_filename=file.filename,
        original_r2_key=r2_key,
    )
    sessions[session_id] = session
    demo_guard.touch(session_id)

    # Register the session durably BEFORE any analysis or pre-render is
    # scheduled: those consume CPU and write outputs that would be orphaned by
    # an unregistered session. ``save_sessions`` only returns ``True`` once the
    # backend CONFIRMED the write.
    session.status = ProcessingStatus.ANALYZING
    if not save_sessions(sessions):
        # The upload was confirmed in R2 but the durable reference was NOT.
        # Roll the in-memory row back so the endpoint does not report a session
        # that cannot be reloaded.
        rolled_back = forget_session(sessions, session_id)
        if rolled_back:
            logger.warning(
                "Upload not durable code=SESSION_PERSIST_FAILED session=%s "
                "rollback=confirmed",
                session_id,
            )
        else:
            logger.error(
                "Upload rollback unconfirmed code=SESSION_PERSIST_FAILED "
                "session=%s: the row may survive with a confirmed R2 object",
                session_id,
            )
        # Keep BOTH artifacts: a surviving row may still reference them, and
        # deleting bytes whose ownership is ambiguous is not recoverable.
        raise HTTPException(status_code=503, detail=_PERSIST_FAILED_DETAIL)
    else:
        # After durable persistence (R2 upload + DB registration), the local
        # file in uploads/ is considered temporary. Coordinate safe cleanup
        # via the coordinator so that subsequent runs may clean the local copy
        # without touching the proven R2 original or any deliverables.
        #
        # ``job()`` is a @contextmanager: it yields the ScratchExecution that
        # carries ``mark_persisted``/``manager``. Using its return value as an
        # object would fail before any cleanup decision is made.
        try:
            with ScratchManager.from_settings().job(session_id) as execution:
                execution.mark_persisted()
                local_cleanup.evaluate_and_clean(
                    execution.manager,
                    file_path,
                    execution=execution,
                )
        except Exception:  # noqa: BLE001 — cleanup is best-effort here
            # The upload IS durable: a scratch/quota failure must not turn it
            # into a visible error. The real reason stays in the log.
            logger.warning(
                "Local cleanup deferred code=UPLOAD_LOCAL_CLEANUP_DEFERRED "
                "session=%s",
                session_id,
                exc_info=True,
            )

    # Auto-analyze the uploaded audio in the background so the upload
    # returns immediately and the event loop never blocks on librosa.
    loop = asyncio.get_running_loop()

    def _analyze() -> None:
        try:
            from audiomind.analysis.analyzer import analyze_audio

            session.analysis = analyze_audio(str(file_path))
        except Exception:
            pass  # Analysis is optional on upload; process will do it if needed
        finally:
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
                    )
                except Exception:
                    pass  # Pre-render is best-effort; never break upload
            # Persist analysis + status so a restart doesn't lose the work
            save_sessions(sessions)

    task = loop.run_in_executor(None, _analyze)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    return session


@router.post("/session/new")
async def create_session(
    ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
    data: dict[str, Any] | None = None,
    _anon: None = Depends(require_anonymous_operation("create_session")),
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
        status=ProcessingStatus.UPLOADED,
    )
    save_sessions(sessions)
    return {"session_id": session_id}


@router.get(
    "/session/{session_id}",
    response_model=SessionData,
    response_model_exclude={"original_r2_key"},
)
async def get_session(
    session_id: str,
    ctx: Annotated[UserContext | None, Depends(get_optional_user_context)],
) -> SessionData:
    """Get session status and data."""
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    require_owner(session.owner_id, ctx, "Session not found")
    demo_guard.touch(session_id)
    return session
