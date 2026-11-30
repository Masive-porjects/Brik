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
  session state exactly like that endpoint does.

Failure semantics (documented contract):
- Guards fail fast (empty ``session_ids`` → 400, unknown session → 404,
  missing original file → 400) — structural problems, not per-track ones.
- Per-track measurement/processing failures NEVER abort the album: the
  affected track is marked (null metrics + error in ``warnings``,
  ``within_tolerance=False``) and the remaining tracks are processed. The
  warning is a stable string: the exception type and message go to the
  server log and are never published (P0-3.4.8), so a path, a provider body
  or a driver message cannot leak into the album report.
- All statements in English; report-facing warning strings follow the
  existing Spanish (neutral Latin American) convention of the engine/mastering
  surfaces.

Lightweight imports only: heavy DSP (librosa, the loudness meter, the
engine) is late-bound through lazy wrappers exactly like ``mastering.py``,
so FastAPI startup stays light (OOM mitigation).
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import statistics
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, Response

from audiomind.analysis.verdict import build_verdict
from audiomind.api.auth import UserContext, get_optional_user_context
from audiomind.api.license import require_license
from audiomind.api.mastering import (
    _dsp_executor,
    _master_result_from_engine,
    _mastering_report_from_engine,
)
from audiomind.api.ownership import require_anonymous_operation, require_owner
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import (
    AlbumNegotiateRequest,
    AlbumNegotiationResult,
    AlbumNegotiationTrack,
    AlbumProcessRequest,
    AlbumProcessResult,
    AlbumProcessTrack,
    AnalysisResult,
    AudioVerdict,
    MasteringParameters,
    ProcessingStatus,
    RouteId,
    SessionData,
)
from audiomind.processing.album import (
    ALBUM_LUFS_TOLERANCE_DB,
    DEFAULT_ALBUM_TARGET_LUFS_DB,
    negotiate_targets,
)
from audiomind.services import demo_guard, local_cleanup, storage
from audiomind.services.scratch import ScratchManager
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
# S4: mix-then-master route. Same lazy-wrapper contract as the master entry
# point so the route tests can monkeypatch this module's attribute.
build_mix: Callable[..., dict[str, Any]] = _lazy_dsp_call(
    "audiomind.processing.mix_engine", "build_mix"
)

router = APIRouter()

logger = logging.getLogger(__name__)

# ── Album registry (S5) ──────────────────────────────────────────────────
# In-memory, like the session store: the album report + final WAV paths live
# for the process lifetime. Bounded so a long-running box cannot grow without
# limit; the oldest album is evicted first.
_ALBUMS: dict[str, dict[str, Any]] = {}
_ALBUM_REGISTRY_LIMIT = 32


def _register_album(record: dict[str, Any]) -> None:
    """Store one processed album, evicting the oldest beyond the cap."""
    _ALBUMS[record["album_id"]] = record
    while len(_ALBUMS) > _ALBUM_REGISTRY_LIMIT:
        oldest = next(iter(_ALBUMS))
        _ALBUMS.pop(oldest, None)


def _album_report_payload(record: dict[str, Any]) -> dict[str, Any]:
    """Public JSON report of one album (no internal file paths)."""
    return {
        "album_id": record["album_id"],
        "target_base_lufs_db": record["target_base_lufs_db"],
        "lra_median_lu": record["lra_median_lu"],
        "tracks": record["tracks"],
    }


def _album_track_filename(index: int, track: dict[str, Any]) -> str:
    """Stable, ordered filename for the album ZIP (``01_<stem>.wav``)."""
    raw = track.get("original_filename") or track["session_id"]
    stem = Path(str(raw)).stem or track["session_id"]
    return f"{index:02d}_{stem}.wav"


async def _persist_album_master_to_r2(
    session: SessionData, path: str | Path
) -> None:
    """Record a durable R2 pointer for one album track's master.

    Same policy as the single-track twin in ``api/mastering.py``
    (``_persist_master_to_r2``), inlined here because this module must not
    import that async helper just for one call: the album master is already
    on disk, R2 is only the insurance that survives a Railway redeploy, and
    turning an R2 outage into a failed album request would throw away a
    finished batch. Never raises.

    The key is stamped on the session; the single ``save_sessions(sessions)``
    at the end of the request persists every track at once.
    """
    source = Path(path)
    if not source.exists():
        return
    key = storage.build_key(
        "masters", session.session_id, f"{session.session_id}_mastered.wav"
    )
    try:
        # Off the event loop: a blocking PUT would stall the single worker.
        await asyncio.to_thread(
            storage.upload_file, str(source), key, content_type="audio/wav"
        )
    except Exception as exc:
        logger.warning(
            "Album master %s for session %s was not persisted to R2 key %s: %s",
            source.name,
            session.session_id,
            key,
            exc,
        )
        return
    session.master_r2_key = key
    logger.info(
        "Album master for session %s persisted to R2 key %s",
        session.session_id,
        key,
    )


def _resolve_sessions(
    session_ids: list[str], ctx: UserContext | None
) -> list[tuple[str, SessionData]]:
    """Guard: resolve session ids in album order; fail fast on structure.

    400 for an empty list, 404 for an unknown or foreign session (naming it),
    400 for a session whose original file is missing on disk (naming it).
    Every id is resolved and authorized before any audio path is checked.
    Only STRUCTURAL problems fail here — per-track measurement/processing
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
        require_owner(session.owner_id, ctx, f"Session '{sid}' not found.")
        resolved.append((sid, session))

    for sid, session in resolved:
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


async def _guard_demo_durations(
    resolved: list[tuple[str, SessionData]],
) -> None:
    """Reject tracks longer than the demo limit before paying for anything.

    Same policy as ``POST /api/session/{id}/mix`` and ``/process``: the demo
    box is sized for short material, so an over-long track is a 422, not a
    slow run that gets killed. Runs BEFORE the measurement pass (which decodes
    every file) and before any DSP, so a rejected album costs nothing.

    The duration comes from the upload-time analysis when it exists; the
    header-only probe is the fallback and runs off the event loop, because a
    container/audioread probe on a non-WAV can still take real time.
    """
    loop = asyncio.get_running_loop()
    for _sid, session in resolved:
        duration = (
            session.analysis.duration_seconds if session.analysis else None
        )
        if duration is None and session.original_path:
            duration = await loop.run_in_executor(
                _dsp_executor, demo_guard.probe_duration, session.original_path
            )
        if demo_guard.duration_over_limit(duration):
            raise HTTPException(
                status_code=422,
                detail=demo_guard.demo_duration_message(
                    settings.demo_max_duration_seconds
                ),
            )


async def _measure_and_negotiate(
    session_ids: list[str],
    base_lufs_db: float | None,
    ctx: UserContext | None,
    *,
    preserve_relative_dynamics: bool = True,
    max_offset_db: float | None = None,
) -> tuple[
    list[tuple[str, SessionData]],
    list[float | None],
    list[float | None],
    float,
    float | None,
    list[AnalysisResult | None],
]:
    """Shared measurement + negotiation pass for both album endpoints.

    Returns ``(resolved, lras, targets, base, median, analyses)``. Per-track
    failures never abort the album: an undecodable file contributes ``None``
    to ``lras``/``analyses`` (the negotiation then gives that track the album
    base unchanged and the verdict stays null).

    ``preserve_relative_dynamics`` / ``max_offset_db`` shape the negotiation
    exactly like ``negotiate_targets``; both endpoints pass them so the
    preview the Studio shows is the target the process will actually apply.
    """
    resolved = _resolve_sessions(session_ids, ctx)
    await _guard_demo_durations(resolved)
    loop = asyncio.get_running_loop()
    lras: list[float | None] = []
    analyses: list[AnalysisResult | None] = []
    for _sid, session in resolved:
        try:
            analysis = session.analysis
            if analysis is None:
                # S3: a session uploaded without a finished background
                # analysis is measured here, once, and reused by the
                # verdict. Never persisted: the negotiation stays a
                # measurement pass, not a state mutation.
                from audiomind.services.verdict_measure import analyze_original

                analysis = await loop.run_in_executor(
                    _dsp_executor, analyze_original, session
                )
            analyses.append(analysis)
        except Exception:
            analyses.append(None)
        try:
            lra = await loop.run_in_executor(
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
    targets = negotiate_targets(
        lras,
        base_lufs_db,
        preserve_relative_dynamics=preserve_relative_dynamics,
        max_offset_db=max_offset_db,
    )
    valid_lras = [lra for lra in lras if lra is not None]
    median = statistics.median(valid_lras) if valid_lras else None
    return resolved, lras, targets, base, median, analyses


async def _track_verdict(
    session: SessionData, analysis: AnalysisResult | None
) -> AudioVerdict | None:
    """Routing verdict for one album track, or ``None`` when unmeasurable.

    Reuses the analysis the negotiation already paid for; the per-band
    spectrum comes from that analysis when present, and from the shared
    ``measure_band_energies`` helper otherwise. The ROUTE never depends on the
    spectrum, so a spectrum failure only drops the deficiencies.

    The fallback measurement DECODES the file with librosa, so it runs on the
    analysis executor: doing it inline stalled the container's single event
    loop for the length of a full decode.
    """
    if analysis is None:
        return None
    try:
        bands = (
            list(analysis.band_energies_db)
            if analysis.band_energies_db
            else None
        )
        if bands is None:
            from audiomind.services.verdict_measure import measure_band_energies

            bands = await asyncio.get_running_loop().run_in_executor(
                _dsp_executor,
                measure_band_energies,
                str(session.original_path),
                analysis.sample_rate,
            )
        return build_verdict(analysis, bands)
    except Exception as exc:  # noqa: BLE001 -- the album must keep going
        logger.warning(
            "No se pudo derivar el veredicto de la sesión %s: %s",
            session.session_id,
            exc,
        )
        return None


@router.post("/album/negotiate", response_model=AlbumNegotiationResult)
async def negotiate_album_targets(
    req: AlbumNegotiateRequest,
    _: object = Depends(require_license),  # noqa: B008 — repo-wide FastAPI convention
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
    _anon: None = Depends(require_anonymous_operation("album_negotiate")),
) -> AlbumNegotiationResult:
    """Measure per-track loudness/LRA and negotiate relative album targets.

    Measurement-only: no DSP, no audio mutation, so the neutral contract
    is preserved by construction. A track whose file fails to load keeps
    its input metrics null and receives the album base unchanged — the
    negotiation never fails the whole album for one bad track.
    """
    resolved, lras, targets, base, median, analyses = await _measure_and_negotiate(
        req.session_ids,
        req.target_lufs_db,
        ctx,
        preserve_relative_dynamics=req.preserve_relative_dynamics,
        max_offset_db=req.max_gain_adjustment_db,
    )

    tracks: list[AlbumNegotiationTrack] = []
    for (sid, session), lra, target, analysis in zip(
        resolved, lras, targets, analyses, strict=True
    ):
        verdict = await _track_verdict(session, analysis)
        tracks.append(
            AlbumNegotiationTrack(
                session_id=sid,
                original_filename=session.original_filename,
                input_lufs_db=(
                    round(analysis.integrated_lufs, 1)
                    if analysis is not None
                    else None
                ),
                input_true_peak_dbtp=(
                    round(analysis.true_peak_db, 1)
                    if analysis is not None
                    else None
                ),
                input_lra_lu=round(lra, 2) if lra is not None else None,
                negotiated_target_lufs_db=target,
                offset_db=(
                    round(target - base, 1) if target is not None else None
                ),
                needs_mix=verdict.needs_mix if verdict else None,
                recommended_path=(
                    verdict.recommended_path if verdict else None
                ),
                confidence=verdict.confidence if verdict else None,
                reasoning_key=verdict.reasoning_key if verdict else None,
            )
        )

    return AlbumNegotiationResult(
        target_base_lufs_db=base,
        lra_median_lu=round(median, 2) if median is not None else None,
        tracks=tracks,
    )


def _params_update(req: AlbumProcessRequest) -> dict[str, Any]:
    """Flat delivery knobs of the request → ``MasteringParameters`` update.

    Only fields the client actually sent are included, so an omitted knob
    keeps the parameter object's pristine default (neutral = bypass).
    """
    update: dict[str, Any] = {}
    if req.platform_target is not None:
        update["platform_target"] = req.platform_target
    if req.processing_mode is not None:
        update["processing_mode"] = req.processing_mode
    if req.output_sr is not None:
        update["output_sr"] = req.output_sr
    if req.output_bit_depth is not None:
        update["output_bit_depth"] = req.output_bit_depth
    if req.strict_mode is not None:
        update["strict_mode"] = req.strict_mode
    return update


def _run_track_mix(session: SessionData) -> dict[str, Any]:
    """Run the mix engine on one track's original (S4 mix-then-master route).

    The derived id ``{sid}__album`` keeps the album mix from overwriting the
    session's own ``outputs/{sid}_mix.wav``; versions and creative variants
    are disabled because the album only needs the principal mix.
    """
    return build_mix(
        f"{session.session_id}__album",
        str(session.original_path),
        with_versions=False,
        creative_variants=0,
    )


def _run_track_processing(
    session: SessionData,
    params: MasteringParameters,
    output_path: Path,
    input_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run the existing single-track engine on the DSP executor.

    Only ``target_lufs_db`` (plus the flat delivery knobs the request asked
    for) is overridden per track — the rest of the parameters pass through
    unchanged, so the neutral contract and the DSP chain behave exactly as in
    ``POST /api/session/{id}/process``. ``input_path`` defaults to the
    session's original; the mix-then-master route passes the mixed WAV.
    """
    return process_audio(
        input_path=input_path or session.original_path,
        output_path=output_path,
        params=params,
        analysis_result=session.analysis,
    )


def _run_track_unit(
    session: SessionData,
    params: MasteringParameters,
    output_path: Path,
    source_path: str | Path,
    needs_mix: bool,
) -> dict[str, Any]:
    """Run one album track's heavy DSP as a SINGLE gated unit.

    Runs on ``demo_guard.DSP_THREAD_POOL`` and acquires ``demo_guard.gate()``
    INSIDE the worker, mirroring the mix preview: the event loop must never
    block waiting for the semaphore. One acquisition covers mix + master
    because releasing it between the two stages would let another track start
    its htdemucs run right there, which is exactly the peak the demo box is
    sized against.

    ``record_dsp_execution`` is called once per heavy pipeline (mix and/or
    master), the same granularity ``_run_preset_job`` uses.
    """
    with demo_guard.gate():
        if needs_mix:
            demo_guard.record_dsp_execution()
            source_path = _run_track_mix(session)["mix_path"]
        demo_guard.record_dsp_execution()
        return _run_track_processing(session, params, output_path, source_path)


@router.post("/album/process", response_model=AlbumProcessResult)
async def process_album(
    req: AlbumProcessRequest,
    _: object = Depends(require_license),  # noqa: B008 — repo-wide FastAPI convention
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
    _anon: None = Depends(require_anonymous_operation("album_process")),
) -> AlbumProcessResult:
    """Master a batch of sessions toward negotiated relative targets.

    Each track is ROUTED by its verdict (S4): a track that needs a mix runs
    the mix engine first and masters the mixed WAV; every other track masters
    the original. Both routes feed the EXISTING single-track pipeline, so the
    DSP chain and the neutral contract are untouched. Each successful track
    REPLACES its session state the same way the single-track process endpoint
    does and the album is persisted once after ALL tracks.

    Per-track failures (mix errors, IOError, InputQcError, engine errors) are
    captured in the report — the track is marked with null metrics, the error
    in ``warnings`` and ``within_tolerance=False`` — and the album continues
    with the remaining tracks.
    """
    resolved, lras, targets, base, median, analyses = await _measure_and_negotiate(
        req.session_ids,
        req.target_lufs_db,
        ctx,
        preserve_relative_dynamics=req.preserve_relative_dynamics,
        max_offset_db=req.max_gain_adjustment_db,
    )
    album_id = uuid.uuid4().hex
    flat_update = _params_update(req)
    loop = asyncio.get_running_loop()

    tracks: list[AlbumProcessTrack] = []
    files: list[dict[str, Any]] = []
    for index, ((sid, session), _lra, target, analysis) in enumerate(
        zip(resolved, lras, targets, analyses, strict=True), start=1
    ):
        verdict = await _track_verdict(session, analysis)
        needs_mix = bool(verdict and verdict.needs_mix)
        route: RouteId = "mix_then_master" if needs_mix else "master_only"

        params = req.parameters.model_copy(
            update={"target_lufs_db": target, **flat_update}
        )
        output_path = (
            settings.output_dir / f"{sid}_album_mastered.wav"
        ).resolve()
        source_path: str | Path = session.original_path  # type: ignore[assignment]
        try:
            # One gated unit per track: gate + meter live INSIDE the worker
            # (see ``_run_track_unit``), so the event loop never blocks.
            result = await loop.run_in_executor(
                demo_guard.DSP_THREAD_POOL,
                _run_track_unit,
                session,
                params,
                output_path,
                source_path,
                needs_mix,
            )
        except Exception:
            # P0-3.4.8: the public album report must not carry exception
            # text (paths, provider internals). The full diagnostic keeps
            # going to the internal log; the client gets a stable warning.
            logger.exception("Album track %s failed", sid)
            tracks.append(
                AlbumProcessTrack(
                    session_id=sid,
                    original_filename=session.original_filename,
                    negotiated_target_lufs_db=target,
                    within_tolerance=False,
                    warnings=["the track could not be processed"],
                    route=route,
                )
            )
            continue

        # Replace semantics — mirrors POST /api/session/{id}/process.
        session.mastered_path = result.get("output_path") or str(output_path)
        session.parameters = params
        session.master_result = _master_result_from_engine(result)
        session.mastering_report = _mastering_report_from_engine(result)
        session.status = ProcessingStatus.COMPLETED
        session.progress = 1.0
        session.error = None
        demo_guard.touch(sid)
        # Durability: ``outputs/`` is ephemeral on Railway, so the album master
        # needs its R2 pointer exactly like the single-track path. Failure is
        # never fatal — the local master stays valid on this container.
        await _persist_album_master_to_r2(session, session.mastered_path)
        # After durable persistence (R2 upload + DB registration), the local
        # file in outputs/ is considered temporary. Coordinate safe cleanup
        # via the coordinator so that subsequent runs may clean the local copy
        # without touching the proven R2 original or any deliverables.
        #
        # ``job()`` is a @contextmanager: it yields the ScratchExecution that
        # carries ``mark_persisted``/``manager``.
        try:
            with ScratchManager.from_settings().job(session.session_id) as execution:
                execution.mark_persisted()
                local_cleanup.evaluate_and_clean(
                    execution.manager,
                    Path(session.mastered_path),
                    execution=execution,
                )
        except Exception:  # noqa: BLE001 — cleanup is best-effort here
            # The album master IS durable: a scratch/quota failure must not
            # fail the track. The real reason stays in the log.
            logger.warning(
                "Local cleanup deferred code=BATCH_LOCAL_CLEANUP_DEFERRED "
                "session=%s",
                session.session_id,
                exc_info=True,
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

        track = AlbumProcessTrack(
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
            route=route,
        )
        tracks.append(track)
        files.append(
            {
                "track_number": index,
                "filename": _album_track_filename(index, track.model_dump()),
                "path": str(Path(session.mastered_path)),
            }
        )

    # Single persistence point after ALL tracks (one disk write per album).
    # Off the event loop: the backend write is a network round-trip and the
    # digest bookkeeping inside ``save_sessions`` is lock-protected. The
    # snapshot keeps iteration safe if the store changes concurrently.
    await asyncio.to_thread(save_sessions, dict(sessions))

    lra_median = round(median, 2) if median is not None else None
    _register_album(
        {
            "album_id": album_id,
            "owner_id": ctx.user_id if ctx is not None else None,
            "target_base_lufs_db": base,
            "lra_median_lu": lra_median,
            "tracks": [track.model_dump(mode="json") for track in tracks],
            "files": files,
        }
    )

    return AlbumProcessResult(
        album_id=album_id,
        target_base_lufs_db=base,
        lra_median_lu=lra_median,
        tracks=tracks,
    )


@router.get("/album/{album_id}/report")
async def get_album_report(
    album_id: str,
    _: object = Depends(require_license),  # noqa: B008 — repo-wide FastAPI convention
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
) -> JSONResponse:
    """JSON report of a processed album (S5). Unknown id → 404."""
    record = _ALBUMS.get(album_id)
    if record is None:
        raise HTTPException(
            status_code=404, detail=f"Album '{album_id}' not found."
        )
    require_owner(record.get("owner_id"), ctx, f"Album '{album_id}' not found.")
    return JSONResponse(_album_report_payload(record))


@router.get("/album/{album_id}/download")
async def download_album(
    album_id: str,
    _: object = Depends(require_license),  # noqa: B008 — repo-wide FastAPI convention
    ctx: UserContext | None = Depends(get_optional_user_context),  # noqa: B008
) -> Response:
    """ZIP with the album's final WAVs plus ``album_report.json`` (S5).

    Built server-side so the Studio downloads one file instead of zipping
    blobs in the browser. Tracks that failed processing are absent from the
    archive but still listed in the report.
    """
    record = _ALBUMS.get(album_id)
    if record is None:
        raise HTTPException(
            status_code=404, detail=f"Album '{album_id}' not found."
        )
    require_owner(record.get("owner_id"), ctx, f"Album '{album_id}' not found.")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for entry in record["files"]:
            path = Path(entry["path"])
            if path.exists():
                archive.write(path, arcname=entry["filename"])
        archive.writestr(
            "album_report.json",
            json.dumps(
                _album_report_payload(record), ensure_ascii=False, indent=2
            ),
        )

    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="album_{album_id}.zip"'
            )
        },
    )
