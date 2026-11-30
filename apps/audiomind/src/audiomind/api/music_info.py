"""Music information endpoint — key, chords and sections.

Read-only and opt-in by design:

* It never mutates the session and never runs inside ``analyze_audio``.
* The computation is CPU-bound (librosa CQT/CENS), so it is dispatched to a
  worker thread to keep the event loop free. It does not take a
  ``demo_guard`` DSP slot: MIR is an inspection, not a render.
* It does mark session activity (like ``GET /session/{id}``), so an open
  session is not reaped by TTL pruning while the user is reading it.
* ``analyze_music`` caches by ``(resolved_path, mtime_ns)``, so a UI that
  re-requests the same track does not re-run the transform.
"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from audiomind.analysis.mir import analyze_music
from audiomind.api.ownership import require_session_owner
from audiomind.api.upload import sessions
from audiomind.models.audio import MusicInfo, SessionData
from audiomind.services import demo_guard

router = APIRouter()


@router.get("/session/{session_id}/music-info", response_model=MusicInfo)
async def get_music_info(
    session_id: str,
    _owned: SessionData = Depends(require_session_owner),
) -> MusicInfo:
    """Return key, chords and sections for a session's original audio.

    Args:
        session_id: Session UUID created by ``POST /upload``.

    Returns:
        The MIR block for that session's original file.
    """
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if not session.original_path:
        raise HTTPException(
            status_code=404,
            detail="This session has no original audio to analyze.",
        )

    path = Path(session.original_path)
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail="The session's original audio is no longer available.",
        )

    demo_guard.touch(session_id)
    return await asyncio.to_thread(analyze_music, path)
