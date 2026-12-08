"""Stem Splitter API endpoints.

POST /api/session/{id}/split  — run Demucs separation
GET  /api/session/{id}/stems  — list stem metadata
GET  /api/session/{id}/stem/{stem} — serve individual stem WAV
"""

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from audiomind.api.license import require_license
from audiomind.api.session_access import OwnedSession
from audiomind.config import settings
from audiomind.processing.splitter import INSTRUMENTS_DIR, STEM_NAMES, split_audio
from audiomind.services import usage_meter

router = APIRouter()

#: Six-stem instruments as the API names them -> file in ``instruments/``.
#: ``rest`` is the six-stem "other" (synths, keys, effects); the canonical
#: ``other`` keeps guitar + piano + rest.
INSTRUMENT_FILES = {"guitar": "guitar.wav", "piano": "piano.wav", "rest": "other.wav"}


def _instrument_files(session_id: str) -> dict[str, Path]:
    folder = settings.output_dir / session_id / "stems" / INSTRUMENTS_DIR
    return {
        name: folder / file
        for name, file in INSTRUMENT_FILES.items()
        if (folder / file).is_file()
    }


@router.post("/session/{session_id}/split")
async def split_session(
    session_id: str,
    session: OwnedSession,
    model: str | None = None,
    _: object = Depends(require_license),
) -> dict[str, Any]:
    """Run stem isolation (Demucs source separation) on a session's audio.

    Args:
        session_id: Session UUID.
        model: Demucs model. Omitted = the product's (``DEMUCS_6S`` flag);
            ``"htdemucs"`` (fast, 4 stems) or ``"htdemucs_ft"`` (higher
            quality, 4 stems).

    Returns metadata about the separated stems.
    """

    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )

    try:
        with usage_meter.metered(
            "stems", user_id=session.owner_id, project_id=session.project_id
        ) as meter:
            result = split_audio(
                input_path=session.original_path,
                output_dir=settings.output_dir / session_id / "stems",
                model=model,
            )
            if isinstance(result, dict) and result.get("cache_hit"):
                meter.skip()  # nothing was separated
        answer = {
            "session_id": session_id,
            "status": "completed",
            "stems": result["stems"],
            "sample_rate": result["sample_rate"],
            "duration_seconds": result["duration_seconds"],
        }
        if result.get("instrument_stems"):
            answer["instruments"] = sorted(_instrument_files(session_id))
        return answer
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Stem separation failed: {str(e)}"
        ) from e


@router.get("/session/{session_id}/stems")
async def list_stems(session_id: str, session: OwnedSession) -> dict[str, Any]:
    """List available stems for a session."""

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
    session_id: str, session: OwnedSession
) -> dict[str, Any]:
    """Manifest of available stems for a session.

    Returns exactly which stems (vocals, drums, bass, other) exist on disk
    for this session, plus a download URL for each available one. Frontends
    should consult this before attempting to load any stem, avoiding blind
    404s.
    """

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
    # Six-stem separation (Bloque 6 Q1): guitar, piano and the rest of
    # "other", listed apart. They are PART of the canonical ``other``, which
    # stays the stem the mix reads.
    for name, wav in _instrument_files(session_id).items():
        available[name] = {
            "exists": True,
            "download_url": f"/api/session/{session_id}/stem/{name}",
            "format": "wav",
            "size_bytes": wav.stat().st_size,
            "part_of": "other",
        }

    return {
        "session_id": session_id,
        "status": "completed" if any(v["exists"] for v in available.values()) else "not_split",
        "stems": available,
    }


@router.get("/session/{session_id}/stem/{stem_name}")
async def get_stem_audio(
    session_id: str, session: OwnedSession, stem_name: str
) -> FileResponse:
    """Serve an individual stem WAV file (or a six-stem instrument)."""
    known = (*STEM_NAMES, *INSTRUMENT_FILES)
    if stem_name not in known:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown stem '{stem_name}'. Choose from: {', '.join(known)}",
        )

    if stem_name in INSTRUMENT_FILES:
        stem_path = _instrument_files(session_id).get(
            stem_name, Path("missing-instrument.wav")
        )
    else:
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
