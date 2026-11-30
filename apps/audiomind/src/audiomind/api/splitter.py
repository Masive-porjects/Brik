"""Stem Splitter API endpoints.

POST /api/session/{id}/split  — run Demucs separation
GET  /api/session/{id}/stems  — list stem metadata
GET  /api/session/{id}/stem/{stem} — serve individual stem WAV
"""

import asyncio
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse

from audiomind.api.errors import public_error_detail
from audiomind.api.license import require_license
from audiomind.api.ownership import require_anonymous_operation, require_session_owner
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.processing.splitter import (
    STEM_NAMES,
    cancel_demucs_process,
    split_audio,
)
from audiomind.services import demo_guard

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/session/{session_id}/split")
async def split_session(
    session_id: str,
    model: str = "htdemucs",
    _: object = Depends(require_license),
    _owned: SessionData = Depends(require_session_owner),
    _anon: None = Depends(require_anonymous_operation("stem_split")),
) -> dict[str, Any]:
    """Run stem isolation (Demucs source separation) on a session's audio.

    Args:
        session_id: Session UUID.
        model: Demucs model — ``"htdemucs"`` (fast, 4 stems) or
            ``"htdemucs_ft"`` (higher quality, 4 stems).

    Returns metadata about the separated stems.
    """
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )

    try:
        # split_audio ejecuta Demucs (proceso hijo aislado por defecto) y
        # bloquea el thread caller. Se delega al pool de DSP para no
        # bloquear el event loop de FastAPI, igual que ya hacen /mix y
        # /process. demo_guard.DSP_THREAD_POOL es el mismo pool que usan
        # esas rutas, sin duplicar infraestructura.
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            demo_guard.DSP_THREAD_POOL,
            split_audio,
            session.original_path,
            settings.output_dir / session_id / "stems",
            model,
        )
        return {
            "session_id": session_id,
            "status": "completed",
            "stems": result["stems"],
            "sample_rate": result["sample_rate"],
            "duration_seconds": result["duration_seconds"],
        }
    except asyncio.CancelledError:
        # El cliente canceló la petición HTTP. Terminar el proceso Demucs si
        # sigue ejecutándose para no dejar procesos huérfanos consumiendo
        # CPU y memoria. Re-lanzar CancelledError para mantener la semántica
        # de cancelación de FastAPI.
        cancel_demucs_process(settings.output_dir / session_id / "stems")
        raise
    except TimeoutError as e:
        # Timeout del proceso Demucs: el proceso ya fue muerto por
        # _split_audio_isolated. Reportar 504 (Gateway Timeout) en lugar de
        # 500, pues es un timeout de operación pesada, no un error de
        # procesamiento. El cliente ve el detalle público; la causa queda en
        # los logs internos.
        logger.warning("Stem separation timed out: %s", e)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=public_error_detail(),
        ) from e
    except Exception as e:
        logger.exception("Stem separation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=public_error_detail(),
        ) from e


@router.get("/session/{session_id}/stems")
async def list_stems(
    session_id: str,
    _owned: SessionData = Depends(require_session_owner),
) -> dict[str, Any]:
    """List available stems for a session."""
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    stems_dir = settings.output_dir / session_id / "stems"
    if not stems_dir.exists():
        return {
            "session_id": session_id,
            "status": "not_split",
            "stems": {},
        }

    # Discover which stem files exist
    available: dict[str, str] = {}
    for name in STEM_NAMES:
        wav = stems_dir / f"{name}.wav"
        if wav.exists():
            available[name] = str(wav)

    return {
        "session_id": session_id,
        "status": "completed" if available else "not_split",
        "stems": available,
    }


@router.get("/session/{session_id}/stems-manifest")
async def stems_manifest(
    session_id: str,
    _owned: SessionData = Depends(require_session_owner),
) -> dict[str, Any]:
    """Manifest of available stems for a session.

    Returns exactly which stems (vocals, drums, bass, other) exist on disk
    for this session, plus a download URL for each available one. Frontends
    should consult this before attempting to load any stem, avoiding blind
    404s.
    """
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    stems_dir = settings.output_dir / session_id / "stems"
    available: dict[str, Any] = {}
    for name in STEM_NAMES:
        wav = stems_dir / f"{name}.wav"
        if wav.exists():
            available[name] = {
                "exists": True,
                "download_url": f"/api/session/{session_id}/stem/{name}",
                "format": "wav",
                "size_bytes": wav.stat().st_size,
            }
        else:
            available[name] = {
                "exists": False,
                "download_url": None,
                "format": "wav",
                "size_bytes": 0,
            }

    return {
        "session_id": session_id,
        "status": "completed" if any(v["exists"] for v in available.values()) else "not_split",
        "stems": available,
    }


@router.get("/session/{session_id}/stem/{stem_name}")
async def get_stem_audio(
    session_id: str,
    stem_name: str,
    _owned: SessionData = Depends(require_session_owner),
) -> FileResponse:
    """Serve an individual stem WAV file."""
    if stem_name not in STEM_NAMES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown stem '{stem_name}'. Choose from: {', '.join(STEM_NAMES)}",
        )

    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    stem_path = settings.output_dir / session_id / "stems" / f"{stem_name}.wav"
    if not stem_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Stem '{stem_name}' not found. Run /split first.",
        )

    return FileResponse(
        str(stem_path.resolve()),
        media_type="audio/wav",
        filename=f"{session_id}_{stem_name}.wav",
    )
