"""Album/EP batch mastering endpoints (Phase D, P1-2).

Two additive routes under the ``/api`` prefix:

- ``POST /api/album/negotiate`` — measurement-only (no DSP): loads each
  session's original file, measures its EBU 3342-style LRA and negotiates
  one relative ``target_lufs_db`` per track against the album base.
- ``POST /api/album/process`` — masters each session IN ORDER toward its
  negotiated target by overriding ONLY ``MasteringParameters.target_lufs_db``
  on the existing single-track pipeline (``process_audio``). The DSP chain,
  engine, presets and neutral contract are untouched: this endpoint is
  purely additive — it computes numbers and feeds them through the exact
  path ``POST /api/session/{id}/process`` already uses, then replaces the
  session state exactly like that endpoint does. A track whose session holds
  a completed, deliverable mix is mastered FROM that mix (the same smart
  source resolution as the single-track ``/process``); every other track
  from its original, as before. Each track reports its ``source``.

Failure semantics (documented contract):
- Guards fail fast (empty ``session_ids`` → 400, unknown session → 404,
  missing original file → 400) — structural problems, not per-track ones.
- Per-track measurement/processing failures NEVER abort the album: the
  affected track is marked (null metrics + error in ``warnings``,
  ``within_tolerance=False``) and the remaining tracks are processed. The
  original exception type is preserved in the warning (``IOError``,
  ``InputQcError``, …) so callers can react without losing the reason.
- All statements in English; report-facing warning strings follow the
  existing Spanish (neutral Latin American) convention of the engine/mastering
  surfaces.

Lightweight imports only: heavy DSP (librosa, the loudness meter, the
engine) is late-bound through lazy wrappers exactly like ``mastering.py``,
so FastAPI startup stays light (OOM mitigation).
"""
from __future__ import annotations

import asyncio
import logging
import statistics
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from audiomind.api.auth import UserContext, get_optional_user_context
from audiomind.api.license import require_license
from audiomind.api.mastering import (
    MasterInput,
    _dsp_executor,
    _master_result_from_engine,
    _mastering_report_from_engine,
    _resolve_master_input,
)
from audiomind.api.ownership import require_owner
from audiomind.api.session_access import ensure_original_local
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import (
    AlbumNegotiateRequest,
    AlbumNegotiationResult,
    AlbumNegotiationTrack,
    AlbumProcessRequest,
    AlbumProcessResult,
    AlbumProcessTrack,
    MasteringParameters,
    ProcessingStatus,
    SessionData,
)
from audiomind.processing.album import (
    ALBUM_LUFS_TOLERANCE_DB,
    DEFAULT_ALBUM_TARGET_LUFS_DB,
    negotiate_targets,
)
from audiomind.services import (
    object_keys,
    r2_ledger,
    session_fencing,
    storage,
    usage_meter,
)
from audiomind.services.render_paths import RenderTarget
from audiomind.services.session_fencing import FenceToken
from audiomind.session_store import save_sessions


# Lazy module-level names for the heavy DSP entry points — same pattern as
# ``mastering.py``: the wrapper imports the real implementation on first
# call, and monkeypatching this module's attribute replaces the wrapper
# itself (the technique the route tests rely on).
def _lazy_dsp_call(module_name: str, attr: str) -> Callable[..., Any]:
    """Return a wrapper that late-imports ``module_name.attr`` per call."""

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        import importlib

        impl = getattr(importlib.import_module(module_name), attr)
        return impl(*args, **kwargs)

    return wrapper


# The aliases carry the REAL signatures of the targets (engine.process_audio
# returns ``dict[str, Any]``; loudness.measure_lra returns ``float``) so the
# wrappers stay honest for callers while still importing lazily.
process_audio: Callable[..., dict[str, Any]] = _lazy_dsp_call(
    "audiomind.processing.engine", "process_audio"
)
_load_audio = _lazy_dsp_call("librosa", "load")
measure_lra: Callable[..., float] = _lazy_dsp_call(
    "audiomind.processing.loudness", "measure_lra"
)
#: Analysis of a delivered mix (the session's analysis describes the original).
analyze_audio: Callable[..., Any] = _lazy_dsp_call(
    "audiomind.analysis.analyzer", "analyze_audio"
)

router = APIRouter()

logger = logging.getLogger(__name__)


async def _persist_album_master_to_r2(
    session: SessionData, path: str | Path, *, token: FenceToken | None = None
) -> None:
    """Record a durable R2 pointer for one album track's master.

    Same policy as the single-track twin in ``api/mastering.py``
    (``_persist_master_to_r2``), inlined here because this module must not
    import that async helper just for one call: the album master is already
    on disk, R2 is only the insurance that survives a container redeploy, and
    turning an R2 outage into a failed album request would throw away a
    finished batch. Never raises.

    The key is stamped on the session; the single ``save_sessions(sessions)``
    at the end of the request persists every track at once.

    Fencing (Bloque 2b): ``master_r2_key`` is stamped only while ``token``
    still owns the session's active master (``None`` = unfenced legacy
    caller). A fenced-off upload is recorded in the ledger as superseded
    (``stale_fence``). A FAILED upload clears the old key, which names the
    previous bytes, and records it as superseded (``upload_failed``).
    """
    source = Path(path)
    if not source.exists():
        return
    try:
        # Inside the try: a missing key secret (fail-closed) must not fail a
        # finished album.
        key = object_keys.session_object_key(
            session.session_id,
            session.owner_id,
            session.is_demo,
            "masters",
            f"{session.session_id}_mastered.wav",
        )
        # Off the event loop: a blocking PUT would stall the single worker.
        await asyncio.to_thread(
            storage.upload_file, str(source), key, content_type="audio/wav"
        )
    except Exception as exc:
        logger.warning(
            "Album master %s for session %s was not persisted to R2: %s",
            source.name,
            session.session_id,
            exc,
        )
        with session_fencing.hold(token, session) as fence:
            stale = session.master_r2_key if fence.active else None
            if stale:
                session.master_r2_key = None
        if stale:
            r2_ledger.record_superseded(
                session, [stale], replaced_by=None, reason="upload_failed"
            )
        return
    with session_fencing.hold(token, session) as fence:
        previous = session.master_r2_key
        if fence.active:
            session.master_r2_key = key
    if not fence.active:
        logger.info(
            "Session %s moved on: the album master upload was not published",
            session.session_id,
        )
        r2_ledger.record_superseded(
            session, [key], replaced_by=None, reason="stale_fence"
        )
        return
    r2_ledger.record_superseded(
        session, [previous], replaced_by=key, reason="album_master_replaced"
    )
    logger.info(
        "Album master for session %s persisted to R2 key %s",
        session.session_id,
        storage.redact_key(key),
    )


def _resolve_sessions(
    session_ids: list[str], ctx: UserContext | None
) -> list[tuple[str, SessionData]]:
    """Guard: resolve session ids in album order; fail fast on structure.

    400 for an empty list, 404 for an unknown or foreign session (naming it),
    400 for a session whose original file is missing on disk (naming it).
    Every id is resolved and authorized before any audio path is checked.
    Only
    STRUCTURAL problems fail here — per-track measurement/processing
    failures are handled by the endpoints, never here.
    """
    if not session_ids:
        raise HTTPException(
            status_code=400,
            detail=(
                "session_ids must contain at least one session. Upload "
                "tracks first (POST /api/upload) and send their ids in "
                "album order."
            ),
        )
    resolved: list[tuple[str, SessionData]] = []
    for sid in session_ids:
        session = sessions.get(sid)
        if session is None:
            raise HTTPException(status_code=404, detail=f"Session '{sid}' not found.")
        require_owner(
            session.owner_id, ctx, f"Session '{sid}' not found.", is_demo=session.is_demo
        )
        resolved.append((sid, session))
    for sid, session in resolved:
        # After a container restart the original lives only in R2: bring it
        # back from the stored key, as session_for does for every other route.
        ensure_original_local(session)
        if not session.original_path or not Path(session.original_path).exists():
            raise HTTPException(
                status_code=400,
                detail=f"Session '{sid}' has no audio file on disk.",
            )
    return resolved


def _measure_input_lra(session: SessionData) -> float | None:
    """Load the original file and measure its EBU 3342-style LRA.

    Runs on the DSP executor (librosa load + the loudness meter are the
    heavy parts). Raises on undecodable files — callers catch per-track.
    """
    audio, sr = _load_audio(session.original_path, sr=None, mono=False)
    return measure_lra(audio, sr)


async def _measure_and_negotiate(
    session_ids: list[str],
    base_lufs_db: float | None,
    ctx: UserContext | None,
    median_lu: float | None = None,
) -> tuple[
    list[tuple[str, SessionData]],
    list[float | None],
    list[float | None],
    float,
    float | None,
]:
    """Shared measurement + negotiation pass for both album endpoints.

    Returns ``(resolved, lras, targets, base, median)``. Per-track load
    failures contribute None to ``lras`` (never aborting the album); the
    negotiation then gives those tracks the album base unchanged.
    ``median_lu`` (the album's LRA median, for a partial master) replaces the
    median of the measured tracks, and is the median returned.
    """
    resolved = _resolve_sessions(session_ids, ctx)
    lras: list[float | None] = []
    for _sid, session in resolved:
        try:
            lra = await asyncio.get_running_loop().run_in_executor(
                _dsp_executor, _measure_input_lra, session
            )
            lras.append(lra)
        except Exception:
            # Undecodable/corrupt file: keep the album alive, treat the
            # track as measurement-less (None LRA → base target).
            lras.append(None)
    base = (
        base_lufs_db
        if base_lufs_db is not None
        else DEFAULT_ALBUM_TARGET_LUFS_DB
    )
    targets = negotiate_targets(lras, base_lufs_db, median_lu)
    valid_lras = [lra for lra in lras if lra is not None]
    median = (
        median_lu
        if median_lu is not None and valid_lras
        else statistics.median(valid_lras) if valid_lras else None
    )
    return resolved, lras, targets, base, median


@router.post("/album/negotiate", response_model=AlbumNegotiationResult)
async def negotiate_album_targets(
    req: AlbumNegotiateRequest,
    _: object = Depends(require_license),  # noqa: B008 — repo-wide FastAPI convention
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
) -> AlbumNegotiationResult:
    """Measure per-track loudness/LRA and negotiate relative album targets.

    Measurement-only: no DSP, no audio mutation, so the neutral contract
    is preserved by construction. A track whose file fails to load keeps
    its input metrics null and receives the album base unchanged — the
    negotiation never fails the whole album for one bad track.
    """
    resolved, lras, targets, base, median = await _measure_and_negotiate(
        req.session_ids, req.target_lufs_db, ctx
    )

    tracks: list[AlbumNegotiationTrack] = []
    for (sid, session), lra, target in zip(resolved, lras, targets, strict=True):
        analysis_lufs = (
            session.analysis.integrated_lufs if session.analysis is not None else None
        )
        tracks.append(
            AlbumNegotiationTrack(
                session_id=sid,
                original_filename=session.original_filename,
                input_lufs_db=(
                    round(analysis_lufs, 1)
                    if analysis_lufs is not None
                    else None
                ),
                input_lra_lu=round(lra, 2) if lra is not None else None,
                negotiated_target_lufs_db=target,
                offset_db=(
                    round(target - base, 1) if target is not None else None
                ),
            )
        )

    return AlbumNegotiationResult(
        target_base_lufs_db=base,
        lra_median_lu=round(median, 2) if median is not None else None,
        tracks=tracks,
    )


def _run_track_processing(
    session: SessionData,
    params: MasteringParameters,
    output_path: Path,
    master_input: MasterInput | None = None,
) -> dict[str, Any]:
    """Run the existing single-track engine on the DSP executor.

    Only ``target_lufs_db`` is overridden per track — the rest of the
    request parameters pass through unchanged, so the neutral contract and
    the DSP chain behave exactly as in ``POST /api/session/{id}/process``.

    A mix source is mastered like the single-track ``/process`` masters it:
    the mix is analyzed into a local (``session.analysis`` keeps describing
    the original) and its handshake metadata reaches the engine. The
    original source (or no ``master_input``) calls the engine exactly as before.
    """
    with usage_meter.metered(
        "album", user_id=session.owner_id, project_id=session.project_id
    ):
        if master_input is not None and master_input.source == "mix":
            return process_audio(
                input_path=master_input.input_path,
                output_path=output_path,
                params=params,
                analysis_result=analyze_audio(master_input.input_path),
                mix_metadata=master_input.mix_metadata,
            )
        return process_audio(
            input_path=session.original_path,
            output_path=output_path,
            params=params,
            analysis_result=session.analysis,
        )


def _publish_album_track(
    session: SessionData,
    params: MasteringParameters,
    render: RenderTarget,
    token: FenceToken,
    result: dict[str, Any],
) -> bool:
    """Replace semantics — mirrors POST /api/session/{id}/process.

    The rename over ``{sid}_album_mastered.wav`` and the stamps happen in one
    fenced block, only while ``token`` still owns the active master. Returns
    whether the track was published. Never awaits.
    """
    master_result = _master_result_from_engine(result)
    mastering_report = _mastering_report_from_engine(result)
    with session_fencing.hold(token, session) as fence:
        if not fence.active:
            return False
        render.promote()
        session.mastered_path = str(render.published_path(result.get("output_path")))
        session.parameters = params
        session.master_result = master_result
        session.mastering_report = mastering_report
        session.status = ProcessingStatus.COMPLETED
        session.progress = 1.0
        session.error = None
        return True


@router.post("/album/process", response_model=AlbumProcessResult)
async def process_album(
    req: AlbumProcessRequest,
    _: object = Depends(require_license),  # noqa: B008 — repo-wide FastAPI convention
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
) -> AlbumProcessResult:
    """Master a batch of sessions toward negotiated relative targets.

    Runs the EXISTING single-track pipeline once per session, IN ORDER,
    with ``target_lufs_db`` set to the negotiated value. Each successful
    track REPLACES its session state the same way the single-track process
    endpoint does (``mastered_path``, ``parameters``, ``master_result``,
    ``mastering_report``, ``status=completed``) and the album is persisted
    once after ALL tracks.

    A session with a completed, deliverable mix is mastered from that mix
    (``source: "mix"``); otherwise from its original (``source: "original"``).
    A completed mix whose bytes cannot be recovered fails that track (never
    a silent master of the original in its place).

    Per-track process failures (IOError, InputQcError, engine errors) are
    captured in the report — the track is marked with null metrics, the
    error in ``warnings`` and ``within_tolerance=False`` — and the album
    continues with the remaining tracks.
    """
    resolved, lras, targets, base, median = await _measure_and_negotiate(
        req.session_ids, req.target_lufs_db, ctx, req.lra_median_lu
    )

    tracks: list[AlbumProcessTrack] = []
    for (sid, session), _lra, target in zip(
        resolved, lras, targets, strict=True
    ):
        params = req.parameters.model_copy(update={"target_lufs_db": target})
        try:
            # Same smart resolution as the single-track /process: the mix
            # wins only when it is completed and its bytes are reachable.
            master_input = await _resolve_master_input(session, None)
        except HTTPException as e:
            tracks.append(
                AlbumProcessTrack(
                    session_id=sid,
                    original_filename=session.original_filename,
                    negotiated_target_lufs_db=target,
                    within_tolerance=False,
                    warnings=[f"{type(e).__name__}: {e.detail}"],
                    source="mix",
                )
            )
            continue
        # The engine writes a temp file next to the album master; only the
        # publication below renames it over ``{sid}_album_mastered.wav``,
        # under the fence (Bloque 3A S3).
        render = RenderTarget.for_final(
            settings.output_dir / f"{sid}_album_mastered.wav"
        )
        # This track's request is now the newest master request of its
        # session (fencing): a reset, a delete or a newer master request
        # while it renders keeps its result from being published.
        token = session_fencing.acquire(session)
        dsp = _dsp_executor.submit(
            _run_track_processing, session, params, render.temp, master_input
        )
        try:
            try:
                result = await asyncio.wrap_future(dsp)
            except Exception as e:
                # Preserve the failure (type + message, e.g. IOError,
                # InputQcError) and keep mastering the rest of the album.
                tracks.append(
                    AlbumProcessTrack(
                        session_id=sid,
                        original_filename=session.original_filename,
                        negotiated_target_lufs_db=target,
                        within_tolerance=False,
                        warnings=[f"{type(e).__name__}: {e}"],
                        source=master_input.source,
                    )
                )
                continue
            published = _publish_album_track(session, params, render, token, result)
        finally:
            # Whatever was not promoted goes, also when this request errors
            # or is cancelled while the engine still writes.
            render.discard_after(dsp)

        if published:
            # Durability: ``outputs/`` is on the ephemeral container disk, so
            # the album master needs its R2 pointer exactly like the
            # single-track path. Failure is never fatal — the local master
            # stays valid on this container.
            await _persist_album_master_to_r2(
                session, str(session.mastered_path), token=token
            )
        else:
            # The track report below still describes this render; the
            # session keeps the newer state and its bytes.
            logger.info(
                "Session %s moved on while its album track rendered: the "
                "master was not published",
                sid,
            )

        output_lufs = result.get("integrated_lufs")
        deviation = (
            round(float(output_lufs) - target, 1)
            if output_lufs is not None and target is not None
            else None
        )
        warnings: list[str] = []
        within = True
        if deviation is not None and abs(deviation) > ALBUM_LUFS_TOLERANCE_DB:
            within = False
            direction = "más alto" if deviation > 0 else "más bajo"
            warnings.append(
                f"El master quedó {abs(deviation):.1f} LUFS {direction} "
                f"que el objetivo del álbum ({target:g} LUFS)"
            )
        # Carry the engine's own delivery warnings (Spanish, neutral Latin American).
        warnings.extend(result.get("warnings", []) or [])

        tracks.append(
            AlbumProcessTrack(
                session_id=sid,
                original_filename=session.original_filename,
                negotiated_target_lufs_db=target,
                output_lufs_db=output_lufs,
                output_lra_lu=result.get("lra"),
                output_crest_db=result.get("crest_factor_db"),
                output_true_peak_dbtp=result.get("true_peak_db"),
                lufs_deviation_db=deviation,
                within_tolerance=within,
                warnings=warnings,
                source=master_input.source,
                mastering_report=_mastering_report_from_engine(result),
            )
        )

    # Single persistence point after ALL tracks (one disk write per album).
    save_sessions(sessions)

    return AlbumProcessResult(
        target_base_lufs_db=base,
        lra_median_lu=round(median, 2) if median is not None else None,
        tracks=tracks,
    )