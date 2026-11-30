"""Mix Engine API endpoints (Paso 01 — per-stem routing).

``POST /api/session/{id}/mix`` — split the session audio into 4 stems,
route them at neutral 0 dB gains onto a stereo mono-compatible bus, write
``outputs/{id}_mix.wav`` and serve it. The JSON analysis payload
(per-stem analysis + full-mix ``tempo_bpm`` / ``genre`` /
``genre_confidence`` plus the resulting ``mix_status``) travels in the
``X-Mix-Result`` response header and is mirrored on the session
(``mix_path`` / ``mix_analysis`` / ``mix_status``). The mix is
recorded independently of the mastering pipeline: ``mastered_path`` is
never touched.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, field_validator

from audiomind.api.auth import UserContext, get_optional_user_context
from audiomind.api.errors import public_error_detail
from audiomind.api.license import require_license
from audiomind.api.ownership import (
    get_owned_session,
    require_anonymous_operation,
    require_owner,
    require_session_owner,
)
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.processing.character import CHARACTER_PROFILE, is_known_profile
from audiomind.processing.mix_engine import build_mix
from audiomind.processing.mix_preview import write_preview_source
from audiomind.processing.splitter import STEM_NAMES
from audiomind.processing.stem_balance import TRIM_STEM_RANGE
from audiomind.services import demo_guard, local_cleanup, storage
from audiomind.services.scratch import ScratchManager
from audiomind.session_store import save_sessions

router = APIRouter()

logger = logging.getLogger(__name__)

#: Claves de fader manual aceptadas por POST /mix — el mismo contrato del
#: mesh creativo (T1) y de los trims del bus (T2): ``{stem}_db``.
_STEM_TRIM_KEYS = tuple(f"{name}_db" for name in STEM_NAMES)


class MixRequest(BaseModel):
    """Optional body of ``POST /session/{id}/mix`` (v6).

    The spatial dimension stage (Paso 04: tempo delay + Schroeder reverb
    per stem) stays ENABLED by default — no body keeps the current
    behaviour. ``dimension_enabled=False`` routes the stems exactly like
    Paso 03 (no ``dimension_report`` in the payload).

    ``vocal_treatment`` is a DEPRECATED, accepted-and-ignored field. The
    adaptive vocal treatment it used to opt into was removed with the Vocal
    Chain module. It stays in the request body so an old client that still
    sends it gets ``200`` instead of a ``422`` validation error.

    ``auto_balance`` opts into the STEM AUTO-BALANCE (feature
    ``odd/tasks/mix-stem-balance.md``, T3–T5): default ``False`` keeps
    the exact previous payload (no ``balance_report`` key, bit-identical
    neutral); ``True`` measures integrated LUFS on the processed stems,
    resolves the genre target from the same emphasis weights and
    corrects ONLY the voice toward it (±6 dB fader band of T1),
    reporting what ran in ``balance_report``.

    ``stem_trims`` are the MANUAL stem faders (T5, human decides): an
    optional dict of ``{stem}_db`` gains in the ±6 dB band applied to
    the bus input AFTER the whole chain (T2) and AFTER any auto-balance —
    the engine proposes, the human decides, the manual fader stays
    visible/relative to the engine's result. ``None`` (default) or all
    zeros keep the exact previous payload (no ``trim_report`` key,
    bit-identical neutral). Keys outside ``drums_db | bass_db |
    other_db | vocals_db`` or values outside [-6.0, 6.0] → 422.

    ``character`` opts into the CHARACTER stage (P3, feature
    ``odd/tasks/character-integration.md``): ``None`` (default) keeps the
    exact previous render (no ``character_report`` key, bit-identical
    neutral). A known profile name applies that profile's texture to the
    PRINCIPAL render only — the alternative versions and the creative
    variants stay clean by construction. An unknown name is a configuration
    bug, not a silent no-op, so it answers 422.
    ``character_seed`` seeds the stochastic part (the bed); ``None`` uses
    the profile's default seed.
    """

    dimension_enabled: bool = True
    vocal_treatment: bool = False  # deprecated: accepted and ignored
    auto_balance: bool = False
    stem_trims: dict[str, float] | None = None
    character: str | None = None
    character_seed: int | None = None

    @field_validator("character")
    @classmethod
    def _validate_character(cls, value: str | None) -> str | None:
        """Perfil de carácter estricto: solo los perfiles conocidos. Un nombre
        mal escrito es un bug de configuración, no un no-op silencioso, así que
        responde 422 en lugar de renderizar un mix sin el carácter pedido."""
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
        """Faders manuales estrictos: solo las claves ``{stem}_db`` de
        STEM_NAMES, cada una dentro de la banda ±6 dB (T1). Un ``ValueError``
        aquí responde 422 automáticamente (contrato del endpoint)."""
        if value is None:
            return value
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


def _mix_kwargs(request: MixRequest | None) -> dict[str, Any]:
    """Optional-body kwargs shared by ``/mix`` and ``/mix/preview``.

    ``dimension_profiles`` keeps the v6 convention: ``None`` = enabled
    (default), ``{}`` = disabled. Every other knob mirrors the request.
    """
    return {
        "dimension_profiles": (
            None
            if (request is None or request.dimension_enabled)
            else {}
        ),
        "auto_balance": bool(request is not None and request.auto_balance),
        "stem_trims": request.stem_trims if request else None,
        "character": request.character if request else None,
        "character_seed": request.character_seed if request else None,
    }


#: Latest mix outcome per session id. Coalesced single-flight waiters all
#: await the SAME flight future, so they must read the SAME outcome container
#: that the flight's job wrote into — a per-request dict would stay empty in
#: every waiter but the leader.
_mixed_outcomes: dict[str, dict[str, Any]] = {}


@router.post("/session/{session_id}/mix")
async def mix_session(
    session_id: str,
    request: MixRequest | None = None,
    _: None = Depends(require_license),
    _owned: SessionData = Depends(require_session_owner),
    _anon: None = Depends(require_anonymous_operation("mix")),
) -> FileResponse:
    """Split a session's audio into stems and serve the mix.

    The heavy pipeline (``build_mix``) runs inside the gated DSP pool, so
    concurrent heavy jobs on a 1 GB demo box stay serialized. The result
    WAV is served with the JSON analysis in the ``X-Mix-Result`` header:
    ``{"analysis": {stem: {...}}, "tempo_bpm": ..., "genre": ...,
    "genre_confidence": ..., "sample_rate": ..., "duration_seconds": ...}``.
    An optional JSON body (``MixRequest``) toggles the spatial dimension
    stage: ``{"dimension_enabled": false}`` disables delay+reverb (Paso 03
    routing); no body or ``true`` keeps the default (dimension ON). The
    same body opts into the adaptive vocal treatment:
    ``{"vocal_treatment": true}`` adds ``vocal_treatment_report`` to the
    payload (default off keeps the previous payload).

    The same body opts into the stem auto-balance:
    ``{"auto_balance": true}`` measures the stems and corrects ONLY the
    voice toward the genre target, adding ``balance_report`` to the
    payload (default off keeps the previous payload, bit-identical).

    The same body also accepts the MANUAL stem faders (T5):
    ``{"stem_trims": {"drums_db": 2.0, "vocals_db": -1.5}}`` applies each
    gain to its stem at the bus input AFTER the chain and AFTER any
    auto-balance, adding ``trim_report`` (gains ≠ 0 + applied) to the
    payload. Validated strictly: only ``drums_db | bass_db | other_db |
    vocals_db`` keys inside ±6 dB, otherwise 422. Absent or all-zero
    trims keep the exact previous payload (no ``trim_report`` key).

    ``session.mix_status`` tracks the run: ``processing`` before the heavy
    pipeline, ``completed`` on success, ``failed`` on error (the previous
    ``mix_path`` / ``mix_analysis`` survive a failure — they describe the
    last delivered mix). It is also exposed in the ``X-Mix-Result`` header
    and by ``GET /session/{id}``, so the client never has to invent it.

    Durability contract (BRK-STORAGE P0.2.3): the run advances
    GENERATED → UPLOADING → UPLOADED → COMMITTED before the ``FileResponse``
    is returned. The generated mix is uploaded to R2 (``storage.upload_file``
    verifies the object) and the ``session.mix_r2_key`` pointer is persisted
    (confirmed through the session store) before the mix is declared
    ``completed`` and delivered. A failed upload or an unconfirmed persistence
    never delivers and leaves ``mix_status`` at ``failed``.
    """
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )

    # Defensive demo duration guard, same policy as /process: sessions
    # restored from disk or created outside /api/upload are caught here.
    if demo_guard.duration_over_limit(
        session.analysis.duration_seconds if session.analysis else None
    ):
        raise HTTPException(
            status_code=422,
            detail=demo_guard.demo_duration_message(
                settings.demo_max_duration_seconds
            ),
        )

    def _run_mix() -> None:
        with demo_guard.gate():
            # v6 — spatial dimension optional: None = enabled (default,
            # DIMENSION_PROFILES), {} = disabled (routing identical to
            # Paso 03, no dimension_report).
            _mixed_outcomes[session_id] = build_mix(
                session_id,
                str(session.original_path),
                **_mix_kwargs(request),
            )

    # The pipeline is about to run: publish the state BEFORE the heavy work
    # so a concurrent GET /session/{id} (or the client's own gate) sees
    # "processing" and never mistakes a running mix for a missing one. The
    # guards above are request rejections — they leave the state untouched.
    session.mix_status = "processing"
    save_sessions(sessions)

    # Single-flight per session: concurrent POST /mix calls for the same
    # session share ONE mix execution instead of racing to the same local
    # output + R2 key. In-process single-flight via ``demo_guard``; the
    # deployed topology is a single uvicorn worker with a global DSP gate,
    # so this is also the effective cross-request serialization for the
    # sync path.
    flight = demo_guard.get_or_create_flight(
        session_id, f"mix:{session_id}", _run_mix
    )
    try:
        await asyncio.get_running_loop().run_in_executor(None, flight.result)
        result = _mixed_outcomes.get(session_id)
        if not result or not result.get("mix_path"):
            raise RuntimeError("Mix pipeline produced no output file")
        mix_path = str(result["mix_path"])
        if not Path(mix_path).exists() or Path(mix_path).stat().st_size <= 0:
            raise RuntimeError(f"Mix output {mix_path} is missing or empty")
    except Exception as e:
        # The mix failed: the live state must say so (the previous
        # ``mix_path`` / ``mix_analysis``, if any, stay untouched — they
        # describe the last SUCCESSFUL mix and remain downloadable). The
        # client only ever sees the generic public detail (P0-3.4.8); the
        # full diagnostic goes to the internal log.
        logger.exception("Mix failed for session %s", session_id)
        session.mix_status = "failed"
        save_sessions(sessions)
        raise HTTPException(status_code=500, detail=public_error_detail()) from e

    # GENERATED → UPLOADING → UPLOADED: the mix bytes are generated and the
    # durable upload is confirmed (``storage.upload_file`` verifies via
    # ``head_object``).
    key = storage.build_key("mixes", session_id, f"{session_id}_mix.wav")
    try:
        storage.upload_file(mix_path, key, content_type="audio/wav")
    except Exception as e:
        logger.exception("Mix upload failed for session %s", session_id)
        session.mix_status = "failed"
        save_sessions(sessions)
        raise HTTPException(status_code=500, detail=public_error_detail()) from e

    # UPLOADED → COMMITTED: persist the durable pointer and only then deliver.
    # The session payload mirrors the header: analysis + full-mix fields +
    # the state this mix reached. ``mix_path`` stays a separate field (the
    # file pointer) and ``mix_status`` is ALSO a first-class session field,
    # so the live state survives a later failed re-mix: the stored
    # ``mix_analysis`` is the snapshot of the last DELIVERED mix.
    payload = {
        **{k: v for k, v in result.items() if k != "mix_path"},
        "mix_status": "completed",
    }
    # Persist mix_metadata for adaptive mastering (Mix→Master handshake)
    session.mix_r2_key = key
    session.mix_metadata = result.get("mix_metadata")
    session.mix_path = mix_path
    session.mix_analysis = payload
    session.mix_status = "completed"
    demo_guard.touch(session_id)
    if not save_sessions(sessions):
        # Upload confirmed but the durable reference did NOT: the mix is NOT
        # COMMITTED and must not be delivered.
        session.mix_status = "failed"
        save_sessions(sessions)
        raise HTTPException(
            status_code=500,
            detail=(
                "Mix durable registration failed; the uploaded bytes were not "
                "confirmed on the session. Retry the mix."
            ),
        )
    else:
        # After durable persistence (R2 upload + DB registration), the local
        # file in outputs/ is considered temporary. Coordinate safe cleanup
        # via the coordinator so that subsequent runs may clean the local copy
        # without touching the proven R2 original or any deliverables.
        #
        # ``job()`` is a @contextmanager: it yields the ScratchExecution that
        # carries ``mark_persisted``/``manager``.
        try:
            with ScratchManager.from_settings().job(session_id) as execution:
                execution.mark_persisted()
                local_cleanup.evaluate_and_clean(
                    execution.manager,
                    Path(session.mix_path),
                    execution=execution,
                )
        except Exception:  # noqa: BLE001 — cleanup is best-effort here
            # The mix IS durable: a scratch/quota failure must not turn it into
            # a visible error. The real reason stays in the log.
            logger.warning(
                "Local cleanup deferred code=MIX_LOCAL_CLEANUP_DEFERRED "
                "session=%s",
                session_id,
                exc_info=True,
            )

    return FileResponse(
        mix_path,
        media_type="audio/wav",
        filename=f"{session_id}_mix.wav",
        headers={"X-Mix-Result": json.dumps(payload, ensure_ascii=True)},
    )


@router.get("/session/{session_id}/audio/mix")
async def get_mix_audio(
    session_id: str,
    _: None = Depends(require_license),
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
) -> FileResponse:
    """Serve the persisted mix WAV (stable URL for player + download).

    The mix survives backend restarts like any persisted session: this GET
    reads ``session.mix_path`` first and, when the local file is gone (e.g. a
    redeploy wiped the ephemeral container disk), re-hydrates the bytes from
    the durable ``session.mix_r2_key`` through the mastering recovery helper.

    Ownership is resolved and checked BEFORE any file or R2 access: a caller
    only reaches their own mix (anonymous sessions with no owner stay
    accessible).

    ``X-Mix-Status`` reports the live mix state so a player can tell a delivered
    mix from a failed one without a second request to ``GET /session/{id}``.
    """
    from audiomind.api.mastering import _hydrate_mix_from_r2

    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Mix not found for this session")
    require_owner(session.owner_id, ctx, "Mix not found for this session")

    mix_path = session.mix_path
    if not mix_path or not Path(mix_path).exists():
        # Redeploy survival: the local pointer may be gone, the durable R2
        # key is the source of truth. No durable reference → honest 404.
        if not session.mix_r2_key:
            raise HTTPException(status_code=404, detail="Mix not found for this session")
        mix_path = await _hydrate_mix_from_r2(session)
        if not mix_path:
            raise HTTPException(status_code=404, detail="Mix not found for this session")

    return FileResponse(
        mix_path,
        media_type="audio/wav",
        filename=f"{session_id}_mix.wav",
        headers={"X-Mix-Status": session.mix_status},
    )


class MixPreviewResult(BaseModel):
    """Response of ``POST /session/{id}/mix/preview`` (S1).

    The URLs are backend-relative: the Studio prefixes them with ``API_BASE``
    and fetches them with the license headers, exactly like the mix player.
    """

    preview_mix_url: str
    preview_original_url: str
    window_start_seconds: float
    window_seconds: float
    duration_seconds: float
    mix_status: str


def _get_owned_session(
    session_id: str, ctx: UserContext | None
) -> SessionData:
    """Resolve and authorize a session before touching its files."""
    return get_owned_session(session_id, ctx, store=sessions)


@router.post(
    "/session/{session_id}/mix/preview", response_model=MixPreviewResult
)
async def preview_mix(
    session_id: str,
    request: MixRequest | None = None,
    _: None = Depends(require_license),
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
    _anon: None = Depends(require_anonymous_operation("mix_preview")),
) -> MixPreviewResult:
    """Render the densest ~20 s window through the mix pipeline (S1).

    Cheap A/B before paying the full mix: the window is written to a source
    WAV, ``build_mix`` runs on THAT window under a derived id
    (``{sid}__preview``), and both files are persisted on the session. The
    full ``mix_path`` / ``mix_analysis`` / ``mix_status`` are never touched —
    the preview is its own artifact.

    The optional body is the same ``MixRequest`` as ``/mix``, so the preview
    reflects the routing the user is about to pay for.
    """
    session = _get_owned_session(session_id, ctx)

    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )

    if demo_guard.duration_over_limit(
        session.analysis.duration_seconds if session.analysis else None
    ):
        raise HTTPException(
            status_code=422,
            detail=demo_guard.demo_duration_message(
                settings.demo_max_duration_seconds
            ),
        )

    preview_id = f"{session_id}__preview"

    def _run_preview() -> dict[str, Any]:
        with demo_guard.gate():
            source_path = (
                settings.output_dir / f"{preview_id}_source.wav"
            ).resolve()
            window = write_preview_source(
                str(session.original_path), source_path
            )
            result = build_mix(
                preview_id,
                str(source_path),
                with_versions=False,
                creative_variants=0,
                **_mix_kwargs(request),
            )
            return {
                "result": result,
                "source_path": str(source_path),
                "window": window,
            }

    session.mix_preview_status = "processing"
    save_sessions(sessions)

    try:
        outcome = await asyncio.get_running_loop().run_in_executor(
            demo_guard.DSP_THREAD_POOL, _run_preview
        )
    except Exception as e:
        logger.exception("Mix preview failed for session %s", session_id)
        session.mix_preview_status = "failed"
        save_sessions(sessions)
        raise HTTPException(
            status_code=500, detail=public_error_detail()
        ) from e

    window = outcome["window"]
    session.mix_preview_path = outcome["result"]["mix_path"]
    session.mix_preview_source_path = outcome["source_path"]
    session.mix_preview_window = window
    session.mix_preview_status = "completed"
    demo_guard.touch(session_id)
    save_sessions(sessions)

    return MixPreviewResult(
        preview_mix_url=f"/api/session/{session_id}/mix/preview/audio",
        preview_original_url=f"/api/session/{session_id}/mix/preview/original",
        window_start_seconds=float(window["start_seconds"]),
        window_seconds=float(window["duration_seconds"]),
        duration_seconds=float(window["duration_seconds"]),
        mix_status=session.mix_preview_status,
    )


@router.get("/session/{session_id}/mix/preview/audio")
async def get_mix_preview_audio(
    session_id: str,
    _: None = Depends(require_license),
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
) -> FileResponse:
    """Serve the persisted preview mix WAV (S2)."""
    session = _get_owned_session(session_id, ctx)
    if (
        not session.mix_preview_path
        or not Path(session.mix_preview_path).exists()
    ):
        raise HTTPException(
            status_code=404, detail="Mix preview not found for this session"
        )
    return FileResponse(
        session.mix_preview_path,
        media_type="audio/wav",
        filename=f"{session_id}_mix_preview.wav",
        headers={"X-Mix-Status": session.mix_preview_status},
    )


@router.get("/session/{session_id}/mix/preview/original")
async def get_mix_preview_original(
    session_id: str,
    _: None = Depends(require_license),
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
) -> FileResponse:
    """Serve the same window of the ORIGINAL, for the A/B (S2)."""
    session = _get_owned_session(session_id, ctx)
    if (
        not session.mix_preview_source_path
        or not Path(session.mix_preview_source_path).exists()
    ):
        raise HTTPException(
            status_code=404, detail="Mix preview not found for this session"
        )
    return FileResponse(
        session.mix_preview_source_path,
        media_type="audio/wav",
        filename=f"{session_id}_preview_original.wav",
    )
