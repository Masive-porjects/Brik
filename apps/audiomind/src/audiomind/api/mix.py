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
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, field_validator
from starlette.background import BackgroundTask

from audiomind.api.license import require_license
from audiomind.api.mastering import _hydrate_mix_from_r2
from audiomind.api.session_access import OwnedSession
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.processing.character import CHARACTER_PROFILE, is_known_profile
from audiomind.processing.mix_engine import build_mix
from audiomind.processing.splitter import STEM_NAMES
from audiomind.processing.stem_balance import TRIM_STEM_RANGE
from audiomind.services import (
    demo_guard,
    object_keys,
    r2_ledger,
    session_fencing,
    storage,
    usage_meter,
)
from audiomind.services.render_paths import RenderTarget
from audiomind.services.session_fencing import FenceToken
from audiomind.session_store import save_sessions

logger = logging.getLogger(__name__)

router = APIRouter()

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


async def _persist_mix_to_r2(
    session: SessionData,
    mix_path: str,
    *,
    token: FenceToken | None = None,
    publish: Callable[[], None] | None = None,
) -> str | None:
    """Store a delivered synchronous mix in R2 and point ``mix_r2_key`` at it.

    Best-effort, the same policy as the master twin
    (``mastering._persist_master_to_r2``): the mix is already on the local disk
    and delivered, and R2 is the insurance that survives a restart, so an R2
    failure never fails the request. It does clear ``mix_r2_key``, though: the
    old key points at an OLDER mix, and rehydrating it after a restart would
    silently serve the wrong audio. No durable copy means an honest 404 later.

    The key comes from ``object_keys`` (owner-scoped, unguessable) and is the
    only one read back (``_hydrate_mix_from_r2``).

    Fencing (Bloque 2b): every pointer write is checked against ``token``
    after the upload. A reset or delete since the token leaves the session
    alone and records the uploaded key as superseded (``stale_fence``); one
    that happened before the upload skips it. ``None`` is the unfenced legacy
    caller.

    ``publish`` runs in the same fenced block that stamps ``mix_r2_key``, only
    when the fence lets it through, so a mix's local pointers and its key are
    stamped together: the key always names the bytes ``mix_path`` holds
    (Bloque 3A S3). It must not await.
    """
    if token is not None and not session_fencing.may_publish_entry(token, session):
        logger.info(
            "Session %s moved on before the mix upload: nothing was uploaded",
            session.session_id,
        )
        return None
    key: str | None = None
    try:
        key = object_keys.session_object_key(
            session.session_id,
            session.owner_id,
            session.is_demo,
            "mixes",
            f"{session.session_id}_mix.wav",
        )
        await asyncio.to_thread(
            storage.upload_file, mix_path, key, content_type="audio/wav"
        )
    except Exception as exc:
        logger.warning(
            "Mix of session %s was not persisted to R2 key %s: %s",
            session.session_id,
            storage.redact_key(key),
            type(exc).__name__,
        )
        with session_fencing.hold(token, session) as fence:
            previous = session.mix_r2_key if fence.entry else None
            if fence.entry:
                if publish is not None:
                    publish()
                session.mix_r2_key = None
        # The stale mix stays in the bucket with nothing pointing at it.
        r2_ledger.record_superseded(
            session, [previous], replaced_by=None, reason="mix_upload_failed"
        )
        return None
    with session_fencing.hold(token, session) as fence:
        previous = session.mix_r2_key
        if fence.entry:
            if publish is not None:
                publish()
            session.mix_r2_key = key
    if not fence.entry:
        logger.info(
            "Session %s moved on: the mix upload %s was not published",
            session.session_id,
            storage.redact_key(key),
        )
        r2_ledger.record_superseded(
            session, [key], replaced_by=None, reason="stale_fence"
        )
        return None
    r2_ledger.record_superseded(
        session, [previous], replaced_by=key, reason="mix_replaced"
    )
    logger.info(
        "Mix of session %s persisted to R2 key %s",
        session.session_id,
        storage.redact_key(key),
    )
    return key


@router.post("/session/{session_id}/mix")
async def mix_session(
    session_id: str,
    session: OwnedSession,
    request: MixRequest | None = None,
    _: None = Depends(require_license),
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
    """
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

    # The engine writes a unique temp file; only a publication the fence lets
    # through renames it over ``{id}_mix.wav`` (Bloque 3A S3), so a mix that
    # finishes after a reset never overwrites the published mix's bytes.
    render = RenderTarget.for_final(settings.output_dir / f"{session_id}_mix.wav")

    def _run_mix() -> dict[str, Any]:
        with demo_guard.gate(), usage_meter.metered(
            "mix", user_id=session.owner_id, project_id=session.project_id
        ):
            # v6 — spatial dimension optional: None = enabled (default,
            # DIMENSION_PROFILES), {} = disabled (routing identical to
            # Paso 03, no dimension_report).
            dimension_profiles: dict[str, dict[str, Any]] | None = (
                None
                if (request is None or request.dimension_enabled)
                else {}
            )
            return build_mix(
                session_id,
                str(session.original_path),
                dimension_profiles=dimension_profiles,
                auto_balance=bool(
                    request is not None and request.auto_balance
                ),
                stem_trims=request.stem_trims if request else None,
                character=request.character if request else None,
                character_seed=request.character_seed if request else None,
                output_path=render.temp,
            )

    # The pipeline is about to run: publish the state BEFORE the heavy work
    # so a concurrent GET /session/{id} (or the client's own gate) sees
    # "processing" and never mistakes a running mix for a missing one. The
    # guards above are request rejections — they leave the state untouched.
    session.mix_status = "processing"
    save_sessions(sessions)
    # Fencing (Bloque 2b): a reset or delete while the mix renders keeps its
    # result off the session. The request still answers with the rendered
    # mix (200); only the session state is left alone.
    token = session_fencing.snapshot(session)

    dsp = demo_guard.DSP_THREAD_POOL.submit(_run_mix)
    serves_temp = False
    try:
        response, serves_temp = await _publish_mix(session, session_id, render, dsp, token)
        return response
    finally:
        # Whatever was not promoted goes once the engine is done, also when
        # this request fails or is cancelled while the mix still renders. A
        # response served from the temp file removes it itself.
        if not serves_temp:
            render.discard_after(dsp)


async def _publish_mix(
    session: SessionData,
    session_id: str,
    render: RenderTarget,
    dsp: Future[dict[str, Any]],
    token: FenceToken,
) -> tuple[FileResponse, bool]:
    """Await the mix, upload its own bytes, then publish it under the fence.

    Returns the response and whether it streams the temp file (a mix the
    fence rejected), which the response then removes.
    """
    try:
        result: dict[str, Any] = await asyncio.wrap_future(dsp)
    except Exception as e:
        # The mix failed: the live state must say so (the previous
        # ``mix_path`` / ``mix_analysis``, if any, stay untouched — they
        # describe the last SUCCESSFUL mix and remain downloadable).
        with session_fencing.hold(token, session) as fence:
            if fence.entry:
                session.mix_status = "failed"
        if fence.entry:
            save_sessions(sessions)
        raise HTTPException(status_code=500, detail=f"Mix failed: {str(e)}") from e

    # What the engine wrote; the published result names the final file.
    rendered = str(result["mix_path"])
    result = render.relocated(result)
    # The session payload mirrors the header: analysis + full-mix fields +
    # the state this mix reached. ``mix_path`` stays a separate field (the
    # file pointer) and ``mix_status`` is ALSO a first-class session field,
    # so the live state survives a later failed re-mix: the stored
    # ``mix_analysis`` is the snapshot of the last DELIVERED mix.
    payload = {
        **{key: value for key, value in result.items() if key != "mix_path"},
        "mix_status": "completed",
    }
    published: list[bool] = []

    def _publish() -> None:
        # Runs under the fence lock, in the block that stamps ``mix_r2_key``:
        # the rename and every pointer of this mix land together. Persists
        # mix_metadata for adaptive mastering (Mix→Master handshake).
        render.promote()
        session.mix_metadata = result.get("mix_metadata")
        session.mix_path = result["mix_path"]
        session.mix_analysis = payload
        session.mix_status = "completed"
        published.append(True)

    # The upload reads this mix's OWN bytes (the temp file) before they are
    # published, so the key stamped with them names exactly them, even when
    # another mix of the session overlaps (review of U3, blocker 3).
    await _persist_mix_to_r2(session, rendered, token=token, publish=_publish)
    headers = {"X-Mix-Result": json.dumps(payload, ensure_ascii=True)}
    if published:
        demo_guard.touch(session_id)
        save_sessions(sessions)
        return FileResponse(
            str(result["mix_path"]),
            media_type="audio/wav",
            filename=f"{session_id}_mix.wav",
            headers=headers,
        ), False
    logger.info(
        "Session %s moved on while its mix rendered: the mix was not published",
        session_id,
    )
    # The request still gets the mix it rendered, from its own temp file,
    # which goes once the response is sent.
    return FileResponse(
        rendered,
        media_type="audio/wav",
        filename=f"{session_id}_mix.wav",
        headers=headers,
        background=BackgroundTask(render.discard),
    ), True


@router.get("/session/{session_id}/audio/mix")
async def get_mix_audio(
    session_id: str,
    session: OwnedSession,
    _: None = Depends(require_license),
) -> FileResponse:
    """Serve the persisted mix WAV (stable URL for player + download).

    The mix survives backend restarts like any persisted session: this
    GET reads ``session.mix_path`` directly instead of re-running
    ``build_mix``, so the frontend player/download can use a stable URL
    even after a page reload. ``X-Mix-Status`` reports the live mix state
    so a player can tell a delivered mix from a failed one without a
    second request to ``GET /session/{id}``.

    When the local file is gone (a restart, or the janitor's eviction of an
    owned session's cache), the mix is re-downloaded from the stored
    ``mix_r2_key``; no durable copy is an honest 404.
    """
    mix_path = session.mix_path
    if not mix_path or not Path(mix_path).exists():
        mix_path = await _hydrate_mix_from_r2(session)
        if not mix_path:
            raise HTTPException(
                status_code=404, detail="Mix not found for this session"
            )
    return FileResponse(
        mix_path,
        media_type="audio/wav",
        filename=f"{session_id}_mix.wav",
        headers={"X-Mix-Status": session.mix_status},
    )
