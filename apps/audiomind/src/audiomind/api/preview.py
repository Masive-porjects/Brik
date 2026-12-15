"""30-second preview slices (preview-30s S1, S2, S4).

A preview is an exact SLICE of audio that already exists on the whole
track: the uploaded original, or a preset master rendered on the full song.
It is never a render of the window alone, because the master chain measures
the whole buffer (input peak, match-EQ energies, integrated LUFS, crest
factor, limiter release): a window rendered on its own would not sound like
the master the user downloads. Serving a slice of the full render keeps the
preview and the delivery byte-for-byte consistent.

The route is dark (404) while ``settings.preview_30s`` is off.
"""

from __future__ import annotations

import io
from pathlib import Path

import soundfile as sf
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from audiomind.api.mastering import _resolve_master_file
from audiomind.api.session_access import OwnedSession
from audiomind.config import settings

#: Longest window a preview serves, in seconds.
PREVIEW_MAX_SECONDS = 30.0


def require_preview_feature() -> None:
    if not settings.preview_30s:
        raise HTTPException(status_code=404, detail="Preview is not enabled")


router = APIRouter(dependencies=[Depends(require_preview_feature)])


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
    label = preset_id or audio_type
    return Response(
        content=content,
        media_type="audio/wav",
        headers={
            "X-Preview-Start": f"{real_start:.3f}",
            "X-Preview-Duration": f"{real_duration:.3f}",
            "Content-Disposition": f'inline; filename="{session_id}_{label}_preview.wav"',
        },
    )
