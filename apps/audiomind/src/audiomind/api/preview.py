"""30-second preview slices (preview-30s S1, S2, S4).

A preview is an exact SLICE of audio that already exists on the whole
track: the uploaded original, or a preset master rendered on the full song.
It is never a render of the window alone, because the master chain measures
the whole buffer (input peak, match-EQ energies, integrated LUFS, crest
factor, limiter release): a window rendered on its own would not sound like
the master the user downloads. Serving a slice of the full render keeps the
preview and the delivery byte-for-byte consistent.

``POST /session/{id}/preview/warm`` renders those full-track masters in the
background, one preset after another in the order the studio asks
(favourites first), into the preset entries only: the master the user is
listening to never moves. Each entry records the parameters it was rendered
with, and ``/process`` of a warmed preset serves that same file.

``POST /session/{id}/preview/render`` is the light trial of one preset: it
masters ONLY the 30 s window of the selected input (mix or original) with the
parameters the studio sends, and serves it. It is quick, and it never touches
the session's masters, but a window mastered alone measures its own peak, EQ
energies and loudness, so the full master can sound slightly different. The
full song is mastered only by ``/process`` ("Generar track completo").

Every route is dark (404) while ``settings.preview_30s`` is off.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
from pathlib import Path

import soundfile as sf
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from audiomind.api.license import require_license
from audiomind.api.mastering import (
    MasterInput,
    _resolve_master_file,
    _resolve_master_input,
    warm_preset_master,
)
from audiomind.api.session_access import OwnedSession
from audiomind.config import settings
from audiomind.models.audio import (
    MasteringParameters,
    MasterSource,
    ProcessingStatus,
    SessionData,
)
from audiomind.processing.loudness import measure_lufs
from audiomind.processing.presets import PRESET_CHAINS
from audiomind.services import demo_guard, session_fencing, stage_metrics
from audiomind.services.session_fencing import FenceToken

#: Longest window a preview serves, in seconds.
PREVIEW_MAX_SECONDS = 30.0


def require_preview_feature() -> None:
    """404 while the flag is off. Each route declares it AFTER its owned
    session, so ownership is answered first (the route inventory relies on it).
    """
    if not settings.preview_30s:
        raise HTTPException(status_code=404, detail="Preview is not enabled")


router = APIRouter()


def window_frames(
    total_frames: int, sample_rate: int, start_s: float, duration_s: float
) -> tuple[int, int]:
    """Clamp ``[start, start + duration)`` inside the track, in frames.

    A window that runs past the end is pulled back so it keeps its length;
    a track shorter than the window is served whole.
    """
    length = min(total_frames, round(duration_s * sample_rate))
    start = min(round(start_s * sample_rate), total_frames - length)
    return max(0, start), length


def slice_wav(path: Path, start_s: float, duration_s: float) -> tuple[bytes, float, float]:
    """Return a 16-bit WAV of the window plus its real start and duration (s)."""
    with sf.SoundFile(str(path)) as source:
        sample_rate = source.samplerate
        start, length = window_frames(source.frames, sample_rate, start_s, duration_s)
        source.seek(start)
        audio = source.read(length, dtype="float32", always_2d=True)
    buffer = io.BytesIO()
    sf.write(buffer, audio, sample_rate, format="WAV", subtype="PCM_16")
    return buffer.getvalue(), start / sample_rate, length / sample_rate


@router.get("/session/{session_id}/preview/{audio_type}")
async def get_preview(
    session_id: str,
    session: OwnedSession,
    audio_type: str,
    _feature: None = Depends(require_preview_feature),
    preset_id: str | None = Query(default=None),
    start: float = Query(default=0.0, ge=0.0),
    duration: float = Query(default=PREVIEW_MAX_SECONDS, gt=0.0, le=PREVIEW_MAX_SECONDS),
) -> Response:
    """Serve ``duration`` seconds from ``start`` of the original or a master.

    ``mastered`` follows ``/audio/mastered`` precedence: with ``preset_id``
    only that preset's file counts (re-hydrated from R2 when the container
    lost it); without it, the active master. The ``X-Preview-Start`` and
    ``X-Preview-Duration`` headers state the window actually served, so the
    studio can label it exactly.
    """
    return await serve_preview(
        session, audio_type, preset_id, start, duration, file_prefix=session_id
    )


async def serve_preview(
    session: SessionData,
    audio_type: str,
    preset_id: str | None,
    start: float,
    duration: float,
    *,
    file_prefix: str,
) -> Response:
    """The body of every preview slice route (session or project).

    ``file_prefix`` names the inline file: the session id on the session
    route, the project id on the project route (which never shows a session
    id to the client).
    """
    with stage_metrics.stage(
        "preview.slice",
        session_id=session.session_id,
        preset_id=preset_id,
        audio_type=audio_type,
    ) as timed:
        if audio_type == "original":
            if not session.original_path or not Path(session.original_path).exists():
                raise HTTPException(status_code=404, detail="Audio file not found")
            source = Path(session.original_path)
        elif audio_type == "mastered":
            source = await _resolve_master_file(
                session, preset_id, missing_detail="Audio file not found"
            )
        else:
            raise HTTPException(
                status_code=400, detail="audio_type must be 'original' or 'mastered'"
            )

        content, real_start, real_duration = slice_wav(source, start, duration)
        timed.label(size_bytes=len(content))
    label = preset_id or audio_type
    return Response(
        content=content,
        media_type="audio/wav",
        headers={
            "X-Preview-Start": f"{real_start:.3f}",
            "X-Preview-Duration": f"{real_duration:.3f}",
            "Content-Disposition": f'inline; filename="{file_prefix}_{label}_preview.wav"',
        },
    )


# ── Window render: one preset on the 30 s window only ─────────────────

#: Window renders kept per session (oldest removed first).
WINDOW_RENDERS_KEPT = 12


class RenderRequest(BaseModel):
    """One preset to try on a window, with the parameters ``/process`` would get."""

    preset_id: str
    params: MasteringParameters = Field(default_factory=MasteringParameters)
    start: float = Field(default=0.0, ge=0.0)
    duration: float = Field(default=PREVIEW_MAX_SECONDS, gt=0.0, le=PREVIEW_MAX_SECONDS)
    #: Same meaning as ``/process?source=``; omitted = the same smart choice.
    source: MasterSource | None = None


def _window_key(body: RenderRequest, input_path: Path, source: str) -> str:
    """Cache key: same input file, source, window and parameters = same render."""
    stat = input_path.stat()
    payload = json.dumps(
        {
            "preset": body.preset_id,
            "params": body.params.model_dump(mode="json"),
            "source": source,
            "input": [str(input_path), stat.st_size, stat.st_mtime_ns],
            "start": round(body.start, 3),
            "duration": round(body.duration, 3),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:24]


def _prune_window_renders(folder: Path, keep: int = WINDOW_RENDERS_KEPT) -> None:
    """Keep the ``keep`` newest renders of a session; never raises."""
    try:
        renders = sorted(folder.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in renders[keep:]:
            old.unlink(missing_ok=True)
            old.with_suffix(".json").unlink(missing_ok=True)
    except OSError:
        pass


def _render_window_file(
    input_path: Path,
    output: Path,
    params: MasteringParameters,
    analysis: object,
    start_s: float,
    duration_s: float,
) -> dict[str, float]:
    """Master the window ``[start, start + duration)`` of ``input_path`` alone.

    Writes ``output`` (float WAV) and returns the real window and the loudness
    of the original window and of its master, for the studio's level match.
    """
    from audiomind.processing.engine import process_audio  # heavy: lazy

    with sf.SoundFile(str(input_path)) as source:
        sample_rate = source.samplerate
        start, length = window_frames(source.frames, sample_rate, start_s, duration_s)
        source.seek(start)
        excerpt = source.read(length, dtype="float32", always_2d=True)

    work = output.with_name(f"{output.stem}.in.wav")
    temp = output.with_name(f"{output.stem}.tmp.wav")
    try:
        sf.write(str(work), excerpt, sample_rate, subtype="FLOAT")
        process_audio(
            input_path=work,
            output_path=temp,
            params=params,
            analysis_result=analysis,  # type: ignore[arg-type]
        )
        mastered, mastered_sr = sf.read(str(temp), dtype="float32", always_2d=True)
        temp.replace(output)
    finally:
        work.unlink(missing_ok=True)
        temp.unlink(missing_ok=True)

    return {
        "start": start / sample_rate,
        "duration": length / sample_rate,
        "original_lufs": float(measure_lufs(excerpt.T, sample_rate)),
        "lufs": float(measure_lufs(mastered.T, mastered_sr)),
    }


async def render_window(
    session: SessionData, body: RenderRequest, *, file_prefix: str
) -> Response:
    """The body of every window render route (session or project).

    Refused like warm-up: an unknown preset or a reference match is a 422, a
    track still being analyzed a 409, a missing input a 400, a strict-mode
    input QC rejection a 422. The render is cached per session by input,
    window and parameters, so asking again plays at once.
    """
    if body.preset_id not in PRESET_CHAINS:
        raise HTTPException(status_code=422, detail=f"Unknown preset: {body.preset_id}")
    if body.params.reference_match_enabled:
        raise HTTPException(
            status_code=422, detail="Reference match masters cannot be previewed"
        )
    if session.status == ProcessingStatus.ANALYZING:
        raise HTTPException(
            status_code=409, detail="The track is still being analyzed. Try again shortly."
        )

    master_input = await _resolve_master_input(session, body.source)
    if not master_input.input_path or not Path(master_input.input_path).exists():
        raise HTTPException(status_code=400, detail="No audio file found for this session")
    input_path = Path(master_input.input_path)
    # ``session.analysis`` describes the uploaded original only (see /process).
    analysis = session.analysis if master_input.source == "original" else None

    folder = settings.output_dir / "previews" / session.session_id
    key = _window_key(body, input_path, master_input.source)
    output = folder / f"{key}.wav"
    meta_path = output.with_suffix(".json")

    with stage_metrics.stage(
        "preview.render",
        session_id=session.session_id,
        preset_id=body.preset_id,
        source=master_input.source,
    ) as timed:
        meta: dict[str, float] | None = None
        if output.exists() and meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text())
                output.touch()
            except (OSError, ValueError):
                meta = None
        if meta is None:
            folder.mkdir(parents=True, exist_ok=True)

            def _run() -> dict[str, float]:
                with demo_guard.gate():
                    return _render_window_file(
                        input_path, output, body.params, analysis, body.start, body.duration
                    )

            try:
                meta = await asyncio.get_running_loop().run_in_executor(
                    demo_guard.DSP_THREAD_POOL, _run
                )
            except Exception as e:
                from audiomind.processing.engine import InputQcError

                if isinstance(e, InputQcError):
                    raise HTTPException(status_code=422, detail=str(e)) from e
                raise HTTPException(
                    status_code=500, detail=f"Preview render failed: {e}"
                ) from e
            try:
                meta_path.write_text(json.dumps(meta))
            except OSError:
                pass
            _prune_window_renders(folder)

        content, _, _ = slice_wav(output, 0.0, PREVIEW_MAX_SECONDS)
        timed.label(size_bytes=len(content))

    return Response(
        content=content,
        media_type="audio/wav",
        headers={
            "X-Preview-Start": f"{meta['start']:.3f}",
            "X-Preview-Duration": f"{meta['duration']:.3f}",
            "X-Preview-Lufs": f"{meta['lufs']:.2f}",
            "X-Preview-Original-Lufs": f"{meta['original_lufs']:.2f}",
            "Content-Disposition": (
                f'inline; filename="{file_prefix}_{body.preset_id}_preview.wav"'
            ),
        },
    )


@router.post("/session/{session_id}/preview/render")
async def render_preview(
    session_id: str,
    body: RenderRequest,
    session: OwnedSession,
    _feature: None = Depends(require_preview_feature),
    _: object = Depends(require_license),
) -> Response:
    """Master only the 30 s window with one preset and serve it (WAV).

    ``X-Preview-Lufs`` and ``X-Preview-Original-Lufs`` give the loudness of
    the mastered and the original window, for the studio's level match.
    """
    return await render_window(session, body, file_prefix=session_id)


class WarmItem(BaseModel):
    """One preset to warm, with the exact parameters ``/process`` would get."""

    preset_id: str
    params: MasteringParameters = Field(default_factory=MasteringParameters)


class WarmRequest(BaseModel):
    items: list[WarmItem] = Field(min_length=1, max_length=len(PRESET_CHAINS))
    #: Same meaning as ``/process?source=``; omitted = the same smart choice.
    source: MasterSource | None = None


class WarmResponse(BaseModel):
    #: Presets that will render, in order.
    queued: list[str]
    #: Presets whose full-track master already exists.
    ready: list[str]


def _is_ready(session: SessionData, preset_id: str, master_input: MasterInput) -> bool:
    entry = session.preset_masters.get(preset_id)
    return (
        entry is not None
        and entry.status == "completed"
        and entry.source == master_input.source
        and bool(entry.output_path)
        and Path(entry.output_path or "").exists()
    )


async def _run_warm_queue(
    session: SessionData,
    session_id: str,
    items: list[WarmItem],
    master_input: MasterInput,
    token: FenceToken,
) -> None:
    """Warm each preset in turn; a reset or delete stops the rest."""
    for item in items:
        warmed = await warm_preset_master(
            session, session_id, item.params, item.preset_id, master_input, token
        )
        if not warmed:
            return


@router.post(
    "/session/{session_id}/preview/warm",
    status_code=202,
    response_model=WarmResponse,
)
async def warm_previews(
    session_id: str,
    body: WarmRequest,
    session: OwnedSession,
    background: BackgroundTasks,
    _feature: None = Depends(require_preview_feature),
    _: object = Depends(require_license),
) -> WarmResponse:
    """Queue full-track masters of ``items`` so their previews can be heard.

    Refused like ``/process``: an unknown preset or a reference match (whose
    master is not a preset master) is a 422, a missing input a 400, an
    over-long demo track a 422. A track still being analyzed is a 409 (retry
    later). Duplicates keep their first position.
    """
    return await queue_warm(session, session_id, body, background)


async def queue_warm(
    session: SessionData,
    session_id: str,
    body: WarmRequest,
    background: BackgroundTasks,
) -> WarmResponse:
    """The body of every warm route (session or project): same refusals,
    same entry-only fence, same queue."""
    unknown = [item.preset_id for item in body.items if item.preset_id not in PRESET_CHAINS]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown presets: {', '.join(unknown)}")
    if any(item.params.reference_match_enabled for item in body.items):
        raise HTTPException(
            status_code=422, detail="Reference match masters cannot be previewed"
        )

    if session.status == ProcessingStatus.ANALYZING:
        # The job skips the analysis while it runs, and a master rendered
        # without it would then be served by /process for good (CASE 2).
        raise HTTPException(
            status_code=409, detail="The track is still being analyzed. Try again shortly."
        )

    master_input = await _resolve_master_input(session, body.source)
    if not master_input.input_path or not Path(master_input.input_path).exists():
        raise HTTPException(status_code=400, detail="No audio file found for this session")
    if demo_guard.duration_over_limit(
        session.analysis.duration_seconds if session.analysis else None
    ):
        raise HTTPException(
            status_code=422,
            detail=demo_guard.demo_duration_message(settings.demo_max_duration_seconds),
        )

    queued: list[WarmItem] = []
    ready: list[str] = []
    seen: set[str] = set()
    for item in body.items:
        if item.preset_id in seen:
            continue
        seen.add(item.preset_id)
        if _is_ready(session, item.preset_id, master_input):
            ready.append(item.preset_id)
        else:
            queued.append(item)

    if queued:
        token = session_fencing.entry_only(session)
        background.add_task(_run_warm_queue, session, session_id, queued, master_input, token)
    return WarmResponse(queued=[item.preset_id for item in queued], ready=ready)
