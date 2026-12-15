"""Mastering API endpoints."""
import asyncio
import logging
import shutil
import threading
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import soundfile as sf
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from audiomind.api.admin_gate import require_full_access
from audiomind.api.license import require_license
from audiomind.api.session_access import OwnedSession, owned_session
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.middleware.body_limit import stream_upload_to
from audiomind.models.audio import (
    SESSION_RESPONSE_EXCLUDE,
    AnalysisResult,
    MasteringParameters,
    MasteringReport,
    MasterResultMetrics,
    MasterSource,
    PresetMasterEntry,
    ProcessingStatus,
    ReferenceComparison,
    ReferenceRenderResult,
    ReferenceUploadResult,
    SessionData,
    ValidationReport,
)

# Heavy DSP modules (librosa/pedalboard) are imported lazily inside the
# functions that use them so FastAPI startup stays light and fast on
# low-memory deployments (Railway 1GB) — see OOM/timeout mitigation.
from audiomind.processing.presets import PRESET_CHAINS
from audiomind.processing.validation import validate_master
from audiomind.services import (
    demo_guard,
    object_keys,
    r2_ledger,
    session_fencing,
    stage_metrics,
    storage,
    usage_meter,
)
from audiomind.services.render_paths import RenderTarget
from audiomind.services.session_fencing import FenceToken
from audiomind.session_store import save_sessions


# Lazy module-level names for the heavy DSP entry points.
#
# ``process_audio`` and ``analyze_audio`` ARE real module attributes,
# bound to thin wrappers that import the actual implementation on FIRST
# CALL. This keeps the historic namespace contract — call sites and tests
# reference ``mastering_mod.process_audio`` / ``analyze_audio``, and
# monkeypatched names at either level take effect:
#   * patching ``mastering_mod.process_audio`` replaces the wrapper itself,
#   * patching ``audiomind.analysis.analyzer.analyze_audio`` (the source
#     module) is seen by the stateless wrapper, which late-binds on every
#     call (importlib on an already-loaded module is a dict lookup).
# Importing this module still never pulls in librosa/pedalboard/engine —
# only an actual DSP call does (preserves the lazy-load OOM mitigation).
def _lazy_dsp_call(module_name: str, attr: str) -> Callable[..., Any]:
    """Return a wrapper that late-imports ``module_name.attr`` per call."""

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        import importlib

        impl = getattr(importlib.import_module(module_name), attr)
        return impl(*args, **kwargs)

    return wrapper


process_audio: Callable[..., dict[str, Any]] = _lazy_dsp_call(
    "audiomind.processing.engine", "process_audio"
)
analyze_audio: Callable[..., AnalysisResult | None] = _lazy_dsp_call(
    "audiomind.analysis.analyzer", "analyze_audio"
)
reference_target: Callable[..., dict[str, Any]] = _lazy_dsp_call(
    "audiomind.analysis.reference_compare", "reference_target"
)
clamp_reference_lufs: Callable[..., tuple[float, bool]] = _lazy_dsp_call(
    "audiomind.analysis.reference_compare", "clamp_reference_lufs"
)
compare_tracks: Callable[..., ReferenceComparison] = _lazy_dsp_call(
    "audiomind.analysis.reference_compare", "compare_tracks"
)

router = APIRouter()

logger = logging.getLogger(__name__)

# Thread pool for CPU-bound DSP — keeps the FastAPI event loop free
# so progress polling and other requests remain responsive during processing.
_dsp_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="dsp")

# Separate executor for pre-rendering all presets in parallel after upload.
# Uses 8 workers (one per preset) so all presets process concurrently.
# 1 worker: DSP jobs are heavy (librosa + pedalboard + 8x/16x oversampling)
# and Railway demos run on 1GB RAM — parallel presets risk OOM.
_prerender_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prerender")

# Engine's default proportional-processing intensity (see
# ``process_audio`` signature). The Layer 2 auto-retry scales it down once.
_BASE_INTENSITY_MULTIPLIER = 1.8

# ── Pre-render cache: stores results for all presets ────────────────
# Structure: {session_id: {preset_id: {"output_path", "master_result",
# "validation", "status", "progress", "error"}}}
# Status per preset: "pending" | "processing" | "completed" | "error"
_prerender_cache: dict[str, dict[str, dict[str, Any]]] = {}


def _build_preset_params(preset_id: str) -> MasteringParameters:
    """Build MasteringParameters from a PRESET_CHAINS entry for pre-rendering.

    Uses the preset's loudness/ceiling targets and character defaults.
    Custom user slider overrides are NOT applied — pre-render uses the
    canonical preset values so the result is always "factory default".
    """
    entry = PRESET_CHAINS[preset_id]
    comp = entry.get("compressor", {})
    return MasteringParameters(
        clarity_wet=0.15 if entry.get("eq_character") == "brillante" else 0.1,
        clarity_brightness_db=1.0 if entry.get("eq_character") == "brillante" else 0.5,
        compression_ratio=comp.get("ratio", 2.0),
        limiter_ceiling_db=entry.get("limiter_ceiling_db", -1.0),
        transient_boost_db=1.0 if entry.get("eq_character") == "punch" else 0.5,
        saturation_drive_db=entry.get("saturation", {}).get("drive_max", 0) if entry.get("saturation") else 0.0,
        saturation_warmth_db=1.0 if entry.get("saturation") else 0.0,
        # Declared stereo_width wins (espacial ships 1.4); the legacy
        # fallback (1.2 for spatial presets, 1.0 otherwise) keeps claridad
        # unchanged and gives cinematico (no spatial flag) width 1.0.
        stereo_width=entry.get("stereo_width", 1.2 if entry.get("spatial") else 1.0),
        haas_delay_ms=5.0 if entry.get("spatial") else 0.0,
        eq_bands=entry.get("eq_bands", []),
        output_bit_depth=24,
        target_lufs_db=entry.get("target_lufs"),
        tape_enabled=entry.get("saturation", {}).get("type") == "tape" if entry.get("saturation") else False,
    )


def _prerender_output_path(session_id: str, preset_id: str) -> Path:
    """The pre-render's own file for one preset of one upload."""
    return settings.output_dir / f"{session_id}_{preset_id}_prerender.wav"


def _prerender_single_preset(
    session_id: str,
    preset_id: str,
    input_path: str,
    analysis: AnalysisResult | None,
    token: FenceToken | None = None,
) -> None:
    """Process a single preset and store the result in _prerender_cache.

    Runs inside _prerender_executor — one thread per preset. ``token`` is the
    fence the pre-render was scheduled under: once the session is deleted or
    pruned it renders nothing and publishes nothing (``None``: unfenced).
    """
    if token is not None and not session_fencing.may_publish_cache(
        token, sessions.get(session_id)
    ):
        return  # deleted before this preset's turn came
    cache = _prerender_cache.get(session_id, {})
    entry = cache.get(preset_id, {})
    entry["status"] = "processing"
    entry["progress"] = 0.0

    # The cache is not session state: a reset keeps it (it renders the
    # original), only a delete or prune fences it off. It owns its own file,
    # never one a session publishes (the on-demand
    # ``{sid}_{preset}_mastered.wav`` can be the active master), and still
    # lands on a temp file first so a reader never sees half of it (Bloque 3A
    # S3). Adoption copies from it or points at it, under the fence.
    target = RenderTarget.for_final(_prerender_output_path(session_id, preset_id))
    try:
        params = _build_preset_params(preset_id)

        def update_progress(pct: float) -> None:
            entry["progress"] = max(0.0, min(1.0, pct))

        owner = sessions.get(session_id)
        with usage_meter.metered(
            "master",
            user_id=getattr(owner, "owner_id", None),
            project_id=getattr(owner, "project_id", None),
            auto=True,  # rendered on upload, before anyone asked
        ):
            result = process_audio(
                input_path=input_path,
                output_path=target.temp,
                params=params,
                analysis_result=analysis,
                intensity_multiplier=_BASE_INTENSITY_MULTIPLIER,
                progress_cb=update_progress,
            )
        published = target.published_path(result.get("output_path"))
        # A prune deletes the session's files after it forgets the fence, so
        # a file promoted here is either deleted by it or never promoted.
        with session_fencing.hold(token, sessions.get(session_id)) as fence:
            if not fence.cache:
                return  # pruned or deleted meanwhile: the temp is discarded
            target.promote()
            entry["output_path"] = str(published)
        entry["master_result"] = _master_result_from_engine(result)
        entry["progress"] = 1.0

        # Best-effort validation
        preset_entry = PRESET_CHAINS.get(preset_id)
        if preset_entry is not None:
            try:
                verdict = validate_master(
                    entry["master_result"], preset_entry, analysis
                )
                if verdict is not None:
                    entry["validation"] = ValidationReport(**verdict)
            except Exception:
                pass

        entry["status"] = "completed"
    except Exception as e:
        entry["status"] = "error"
        entry["error"] = str(e)
        entry["progress"] = 0.0
    finally:
        target.discard()


def _prerender_all_presets(
    session_id: str,
    input_path: str,
    analysis: AnalysisResult | None,
    token: FenceToken | None = None,
) -> None:
    """Launch pre-rendering of all presets in parallel (background task).

    Called after upload/analysis completes. Each preset runs in its own
    thread via _prerender_executor. Results are stored in _prerender_cache.
    ``token`` is a fence snapshot taken while the session was live.
    """
    if token is not None and not session_fencing.may_publish_cache(
        token, sessions.get(session_id)
    ):
        return  # deleted before scheduling: no cache for a gone session
    _prerender_cache[session_id] = {}
    for preset_id in PRESET_CHAINS:
        _prerender_cache[session_id][preset_id] = {
            "status": "pending",
            "progress": 0.0,
            "output_path": None,
            "master_result": None,
            "validation": None,
            "error": None,
        }
        _prerender_executor.submit(
            _prerender_single_preset,
            session_id,
            preset_id,
            input_path,
            analysis,
            token,
        )
_RETRY_INTENSITY_SCALE = 0.8


class StatelessMasterRequest(BaseModel):
    """Body for the stateless mastering endpoint (no session)."""

    audio_url: str
    settings: MasteringParameters


class MasterInput(NamedTuple):
    """The single audio file one ``/process`` run must consume.

    ``source`` is the resolved decision (``original`` | ``mix``) and
    ``input_path`` the file it points at. Every step of the run — the
    existence check, ``analyze_audio`` and the engine's ``input_path`` —
    reads this, so the delivered master always comes from the SELECTED
    input (feature ``odd/tasks/mix-master-flow.md``).

    ``mix_metadata`` carries the Mix→Master handshake metadata when
    ``source == "mix"``, enabling adaptive mastering based on the
    actual mix state (spatial width, side energy, stem LUFS, headroom).
    """

    source: MasterSource
    input_path: str
    mix_metadata: dict | None = None


def _mix_is_deliverable(session: SessionData) -> bool:
    """Whether a ``completed`` mix still has bytes we can master.

    Local file first (fast path, no network), otherwise the durable R2 key.

    Checking only ``mix_path`` used to be the whole test, and that is exactly
    why a redeployed container silently mastered the ORIGINAL instead of the
    delivered mix: the mix was fine and sitting in R2, the local copy was gone,
    and the user got a master of the wrong audio with no error at all.
    """
    if session.mix_path and Path(session.mix_path).exists():
        return True
    return bool(session.mix_r2_key)


async def _hydrate_mix_from_r2(session: SessionData) -> str | None:
    """Re-download the delivered mix from R2 when the local file is gone.

    Returns the local path of the rehydrated WAV, or ``None`` when the bytes
    cannot be recovered (no key recorded, object absent, R2 unreachable, or no
    credentials). Callers read ``None`` as "this mix is not deliverable" and
    keep the honest error -- never a silent fall back to the original.

    The download runs on a worker thread: it is network I/O, and blocking the
    event loop on it is the exact failure this whole async-job design exists
    to avoid. Deliberately NOT ``_dsp_executor``: a download must not occupy a
    slot reserved for CPU-bound DSP on a single-worker container.
    """
    key = session.mix_r2_key
    if not key:
        return None

    target = (settings.output_dir / f"{session.session_id}_mix_from_r2.wav").resolve()
    # Taken before the download: a reset or a newer mix published while the
    # bytes are in flight must win over this (older) copy (review #4).
    token = session_fencing.snapshot(session)
    try:
        settings.output_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(storage.download_to, key, str(target))
    except (storage.StorageError, OSError) as exc:
        logger.warning(
            "Could not rehydrate the mix for session %s from R2 key %s: %s",
            session.session_id,
            storage.redact_key(key),
            exc,
        )
        return None

    # An empty or truncated download would sail through exists() and then fail
    # deep inside the DSP chain with a confusing codec error. Refuse it here.
    try:
        size = target.stat().st_size
    except OSError as exc:  # pragma: no cover - stat on a just-written file
        logger.warning(
            "Rehydrated mix for %s is unreadable: %s", session.session_id, exc
        )
        return None
    if size <= 0:
        logger.warning(
            "R2 returned an empty mix for session %s (key %s)", session.session_id, storage.redact_key(key)
        )
        return None

    # Cache the recovered pointer so the next master run is a plain local read
    # and the session is self-healing across further requests, but only while
    # the session still names the key just fetched and no reset happened.
    with session_fencing.hold(token, session) as verdict:
        current = verdict.entry and session.mix_r2_key == key
        if current:
            session.mix_path = str(target)
    if not current:
        _log_fenced("mix rehydration", session)
        newer = session.mix_path
        return newer if newer and Path(newer).exists() else None
    save_sessions(sessions)
    logger.info(
        "Rehydrated mix for session %s from R2 key %s (%d bytes)",
        session.session_id,
        storage.redact_key(key),
        size,
    )
    return str(target)


def _publish_active(
    session: SessionData,
    token: FenceToken | None,
    *,
    promote: RenderTarget | None = None,
    **fields: Any,
) -> bool:
    """Set ACTIVE-master fields only while ``token`` still owns the session.

    The check and every assignment happen under the fence lock with no
    ``await`` in between, so a reset or a newer master request cannot land
    in the middle. Returns whether the fields were published.

    ``promote`` is the render these fields publish: its temp file is renamed
    over the final file in the same fenced block (Bloque 3A S3), so a render
    the fence rejects never touches the bytes of the current master. The
    caller discards the temp file of a rejected render.
    """
    with session_fencing.hold(token, session) as verdict:
        if not verdict.active:
            return False
        if promote is not None:
            promote.promote()
        for name, value in fields.items():
            setattr(session, name, value)
        return True


def _log_fenced(what: str, session: SessionData) -> None:
    logger.info(
        "Session %s moved on (reset, delete or a newer master request): "
        "the %s was not published",
        session.session_id,
        what,
    )


async def _persist_master_to_r2(
    session: SessionData,
    path: str | Path | None,
    *,
    preset_id: str | None = None,
    token: FenceToken | None = None,
    entry_path: str | None = None,
    entry_source: MasterSource | None = None,
    require_active_source: bool = False,
) -> str | None:
    """Upload a mastered WAV to R2 and record the durable key on the session.

    Returns the key on success and ``None`` on ANY failure. It never raises:
    the master already exists on the local disk, and R2 is only the insurance
    that survives a container redeploy. Turning an R2 outage into a failed
    mastering request would be a regression (the user already has the file),
    and silently swallowing it is the documented policy of the mix twin
    ``_record_mix_on_session``.

    Which pointers get stamped:

    * ``preset_id`` given → that entry's ``r2_key``, so a later
      ``?preset_id=`` lookup can re-hydrate.
    * always → ``session.master_r2_key``, because ``mastered_path`` is a
      SEPARATE pointer that must stay independently durable.

    When both point at the very file uploaded here (the preset on-demand
    path), this is ONE PUT and both keys point at it — two R2 writes for one
    object would be waste. ``output_path``/``mastered_path`` are never set
    here: the call sites own their naming.

    The PUT runs on a worker thread. Sites 2/3/5 are async and a blocking
    upload would stall the single event-loop worker of the container.

    Fencing (Bloque 2b): ``token`` is the publisher's fence, checked AFTER the
    upload, right before the stamp. ``master_r2_key`` needs the active fence
    (no reset/delete and no newer master request since the token); the preset
    entry's ``r2_key`` only needs the entry fence. A key nothing may point at
    is recorded in the ledger as superseded (``stale_fence``). ``None`` is the
    unfenced legacy caller.

    A FAILED upload clears the pointers it would have stamped (same fences):
    the old key names the PREVIOUS bytes, and re-hydrating it after a restart
    would silently serve the wrong master (review #3). The old key is recorded
    as superseded (``upload_failed``), mirroring ``api/mix.py``.

    ``entry_path``/``entry_source`` are the file and the source the publisher
    put in the preset entry (see :func:`_stamp_master_keys`).
    ``require_active_source`` is for a caller that uploads an ALREADY
    published master (see :func:`_stamp_master_keys`).
    """
    if not path:
        return None
    source = Path(path)
    if not source.exists():
        logger.warning(
            "Skipping the R2 upload of the master for session %s: %s is gone",
            session.session_id,
            source,
        )
        return None

    filename = (
        f"{preset_id}_mastered.wav" if preset_id else f"{session.session_id}_mastered.wav"
    )
    # Owner-scoped and unguessable (R1.22k); the stamped key is the only one
    # ever read back.
    try:
        # Inside the try: a missing key secret (fail-closed) must not break
        # the "never raises" contract after the DSP already finished.
        key = object_keys.session_object_key(
            session.session_id, session.owner_id, session.is_demo, "masters", filename
        )
        await asyncio.to_thread(
            storage.upload_file, str(source), key, content_type="audio/wav"
        )
    except Exception as exc:
        # Local pointers keep their values: the master is deliverable on THIS
        # container, and a redeploy may then lose it (an honest 404 later).
        logger.warning(
            "Master %s for session %s was not persisted to R2: %s",
            source.name,
            session.session_id,
            exc,
        )
        cleared = _stamp_master_keys(
            session,
            None,
            preset_id=preset_id,
            token=token,
            source=source,
            entry_path=entry_path,
            entry_source=entry_source,
            require_active_source=require_active_source,
        )
        if cleared and any(cleared):
            r2_ledger.record_superseded(
                session, cleared, replaced_by=None, reason="upload_failed"
            )
            save_sessions(sessions)
        return None

    previous = _stamp_master_keys(
        session,
        key,
        preset_id=preset_id,
        token=token,
        source=source,
        entry_path=entry_path,
        entry_source=entry_source,
        require_active_source=require_active_source,
    )
    if previous is None:
        _log_fenced("master upload", session)
        # Nothing points at the uploaded object: retention must see it.
        r2_ledger.record_superseded(
            session, [key], replaced_by=None, reason="stale_fence"
        )
        return None
    # The replaced objects stay in the bucket; retention needs them on record
    # (Bloque 2 U4). Never raises.
    r2_ledger.record_superseded(
        session, previous, replaced_by=key, reason="master_replaced"
    )
    save_sessions(sessions)
    logger.info("Master for session %s persisted to R2 key %s", session.session_id, storage.redact_key(key))
    return key


def _stamp_master_keys(
    session: SessionData,
    key: str | None,
    *,
    preset_id: str | None,
    token: FenceToken | None,
    source: Path | None = None,
    entry_path: str | None = None,
    entry_source: MasterSource | None = None,
    require_active_source: bool = False,
) -> list[str | None] | None:
    """Point the master pointers at ``key`` (``None`` clears them), fenced.

    ``master_r2_key`` needs the ACTIVE fence; the ``preset_id`` entry (only an
    entry that already exists: inventing a pending one would advertise a
    master the client never received) needs the entry fence. Returns the keys
    the stamped pointers held before, or ``None`` when the fence let nothing
    through. Never awaits.

    ``entry_path``, when given, is the file the publisher put in the entry: the
    entry is stamped only while it still names that file. The original and
    mix flights of one preset share the entry, so an upload finishing after
    the other source replaced it must leave the other key alone.
    ``entry_source``, when given, is the source the publisher recorded: the
    entry must still hold it too, because two sources can name one path (a
    re-hydrated file, a reused name) while their bytes differ.

    ``require_active_source`` is for a caller that uploads a master it did
    not just publish (the signed download): ``master_r2_key`` then follows
    ``source`` only while ``mastered_path`` still names that file. A newer
    master published during the upload by a request that acquired before the
    caller's snapshot shares its generation, so the fence alone would let the
    old bytes' key (or a clear after a failed upload) replace the newer
    master's key. Publishers set ``mastered_path`` themselves and keep the
    plain fence.
    """
    previous: list[str | None] = []
    stamped = False
    with session_fencing.hold(token, session) as verdict:
        entry = session.preset_masters.get(preset_id) if preset_id else None
        own_entry = (
            entry is not None
            and (entry_path is None or _same_path(entry.output_path, Path(entry_path)))
            and (entry_source is None or entry.source == entry_source)
        )
        if verdict.entry and entry is not None and own_entry:
            previous.append(entry.r2_key)
            entry.r2_key = key
            stamped = True
        source_still_active = (
            not require_active_source
            or (source is not None and _same_path(session.mastered_path, source))
        )
        if verdict.active and source_still_active:
            previous.append(session.master_r2_key)
            session.master_r2_key = key
            stamped = True
        elif (
            key is not None
            and preset_id
            and verdict.entry
            and own_entry
            and _is_active_file(session, preset_id, source)
        ):
            # The user switched back to this preset while its upload was in
            # flight (review #4, finding 3): the active master IS these bytes,
            # so its durable key follows, even though this request no longer
            # owns the active generation.
            previous.append(session.master_r2_key)
            session.master_r2_key = key
    return previous if stamped else None


def _is_active_file(session: SessionData, preset_id: str, source: Path | None) -> bool:
    """Whether the active master and the preset entry both point at ``source``."""
    entry = session.preset_masters.get(preset_id)
    if source is None or entry is None or not entry.output_path or not session.mastered_path:
        return False
    try:
        wanted = source.resolve()
        return (
            Path(entry.output_path).resolve() == wanted
            and Path(session.mastered_path).resolve() == wanted
        )
    except OSError:
        return False


def _master_hydration_target(
    session: SessionData, preset_id: str | None, source: MasterSource = "original"
) -> Path:
    """Deterministic local filename for a re-hydrated master (D4).

    Derived from the session id and the preset, never from the dead path
    string, so it matches the production naming
    (``{sid}_{preset_id}_mastered.wav`` / ``{sid}_mastered.wav``) instead of
    trying to revive a filename that may contain characters no session id has.
    A mix-source preset master gets the ``_mix`` suffix its render has: the
    two sources of one preset never re-hydrate over each other's bytes.
    """
    if preset_id:
        suffix = "_mix" if source == "mix" else ""
        name = f"{session.session_id}_{preset_id}{suffix}_mastered_from_r2.wav"
    else:
        name = f"{session.session_id}_mastered_from_r2.wav"
    return (settings.output_dir / name).resolve()


async def _resolve_master_file(
    session: SessionData,
    preset_id: str | None,
    *,
    missing_detail: str,
    missing_status: int = 404,
) -> Path:
    """Return a local, readable path for the requested master.

    Every endpoint that serves a master routes through here, so the
    re-hydration logic exists once. Precedence is exactly what the endpoints
    implemented on their own: with a ``preset_id`` only that entry counts
    (an unknown preset never falls back to ``mastered_path``); without one,
    the legacy ``mastered_path`` pointer.

    A master whose local file vanished on a redeploy is re-downloaded from the
    durable R2 key (the master-side twin of ``_hydrate_mix_from_r2``), then
    the recovered pointer is cached on the session so the next request is a
    plain local read.

    ``missing_detail``/``missing_status`` keep each caller's existing answer
    for "this master never existed" (the wording and the status the endpoint
    already used). An EXISTING master that cannot be re-hydrated is a
    different failure — the resource is gone, the request is fine — so it is
    always a 404 naming the key and the real reason.
    """
    entry = session.preset_masters.get(preset_id) if preset_id else None
    if preset_id:
        pointer = entry.output_path if entry is not None else None
        key = entry.r2_key if entry is not None else None
        label = f"preset '{preset_id}'"
    else:
        pointer = session.mastered_path
        key = session.master_r2_key
        label = "master"

    if pointer and Path(pointer).exists():
        return Path(pointer)

    if not key:
        raise HTTPException(status_code=missing_status, detail=missing_detail)

    target = _master_hydration_target(
        session, preset_id, entry.source if entry is not None else "original"
    )
    # Taken before the download: a reset or a newer master published while
    # the bytes are in flight must win over this copy (review #4, finding 1).
    token = session_fencing.snapshot(session)
    try:
        settings.output_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(storage.download_to, key, str(target))
        size = target.stat().st_size
    except (storage.StorageError, OSError) as exc:
        logger.warning(
            "Could not rehydrate the %s of session %s from R2 key %s: %s",
            label,
            session.session_id,
            storage.redact_key(key),
            exc,
        )
        raise HTTPException(
            status_code=404,
            detail=(
                f"The {label} of session {session.session_id} is not recoverable: "
                "its local file is missing and its stored copy could not be "
                "downloaded. Re-run POST /session/{id}/process."
            ),
        ) from exc

    # An empty object would sail past the existence check and then fail deep
    # inside the codec, so it is treated as unrecoverable, never served.
    if size <= 0:
        logger.warning(
            "R2 returned an empty master for session %s (key %s)",
            session.session_id,
            storage.redact_key(key),
        )
        target.unlink(missing_ok=True)
        raise HTTPException(
            status_code=404,
            detail=(
                f"The {label} of session {session.session_id} is not recoverable: "
                "its local file is missing and its stored copy is empty. "
                "Re-run POST /session/{id}/process."
            ),
        )

    # Cache the recovered pointer so the next request is a plain local read,
    # only while the session still names the key just fetched and no reset
    # happened during the download. Otherwise this request is still answered
    # with the bytes it asked for, but the session keeps its newer state.
    with session_fencing.hold(token, session) as verdict:
        live = session.preset_masters.get(preset_id) if preset_id else None
        current_key = live.r2_key if preset_id and live is not None else (
            None if preset_id else session.master_r2_key
        )
        # The entry must still hold the source whose file was fetched.
        same_source = live is None or entry is None or live.source == entry.source
        current = verdict.entry and current_key == key and same_source
        if current:
            if live is not None:
                live.output_path = str(target)
            # ``mastered_path`` is repaired too when the key just fetched is
            # its OWN durable pointer (the preset paths stamp both from one
            # upload). Never otherwise: a different key means different bytes.
            if not preset_id or key == session.master_r2_key:
                session.mastered_path = str(target)
    if not current:
        _log_fenced(f"{label} rehydration", session)
        return target
    save_sessions(sessions)
    logger.info(
        "Rehydrated the %s of session %s from R2 key %s (%d bytes)",
        label,
        session.session_id,
        storage.redact_key(key),
        size,
    )
    return target


async def _resolve_master_input(
    session: SessionData, source: MasterSource | None
) -> MasterInput:
    """Resolve which file ``/process`` must master for this session.

    ``source=None`` (the default) is the SMART resolution: the mix wins
    only when it is genuinely deliverable -- ``mix_status == "completed"``
    AND its bytes are reachable (local file, or the durable R2 key that
    ``_hydrate_mix_from_r2`` can re-fetch). Otherwise the uploaded original.
    Any client that does not know about mixes (older builds) therefore keeps
    the historic behavior.

    An explicit ``source="mix"`` on a session that never completed a mix
    is a REQUEST error (400) with the real state in the message, not a
    silent fallback to the original: asking for the mix and getting the
    original back would be a lie.

    ``async`` because recovering a mix that only exists in R2 is a network
    round trip. Refusing instead would make every delivered mix unmasterable
    after a redeploy, which is precisely the deployment we run on.
    """
    if source is None:
        resolved: MasterSource = "original"
        if session.mix_status == "completed" and _mix_is_deliverable(session):
            resolved = "mix"
    else:
        resolved = source
        if resolved == "mix" and session.mix_status != "completed":
            raise HTTPException(
                status_code=400,
                detail=(
                    f"source='mix' requires a completed mix, but mix_status="
                    f"'{session.mix_status}'. Run POST /session/{{id}}/mix "
                    "first and wait for mix_status='completed'."
                ),
            )

    if resolved == "mix":
        local: str | None = (
            session.mix_path
            if session.mix_path and Path(session.mix_path).exists()
            else None
        )
        if local is None:
            # A ``completed`` mix whose local copy vanished (redeploy, cleaned
            # volume) is still recoverable from R2.
            local = await _hydrate_mix_from_r2(session)
        if local is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    "source='mix' but the mix is not recoverable "
                    f"(mix_status='{session.mix_status}', local file missing, "
                    f"R2 key {'present' if session.mix_r2_key else 'absent'}). "
                    "Re-run the mix."
                ),
            )
        return MasterInput(
            source="mix",
            input_path=local,
            mix_metadata=session.mix_metadata,
        )

    return MasterInput(source="original", input_path=str(session.original_path or ""))


def _master_result_from_engine(result: dict[str, Any]) -> MasterResultMetrics:
    """Map the engine result dict onto the response model.

    Uses ``.get()`` so partial/stubbed engine results never raise —
    missing keys simply stay null.
    """
    return MasterResultMetrics(
        integrated_lufs=result.get("integrated_lufs"),
        true_peak_db=result.get("true_peak_db"),
        crest_factor_db=result.get("crest_factor_db"),
        limiter_ceiling_db=result.get("limiter_ceiling_db"),
        duration_seconds=result.get("duration_seconds"),
        sample_rate=result.get("sample_rate"),
        output_bit_depth=result.get("output_bit_depth"),
        stereo_correlation=result.get("stereo_correlation"),
        lra=result.get("lra"),
    )


def _mastering_report_from_engine(result: dict[str, Any]) -> MasteringReport:
    """Build the delivery compliance report from an engine result dict.

    Same ``.get()`` discipline as ``_master_result_from_engine``: stubbed
    or partial engine results yield an all-null report, never a raise.
    """
    return MasteringReport(
        input_sr=result.get("input_sr"),
        output_sr=result.get("output_sr"),
        output_bit_depth=result.get("output_bit_depth"),
        lufs_i=result.get("integrated_lufs"),
        true_peak_dbtp=result.get("true_peak_db"),
        lra=result.get("lra"),
        crest_factor_db=result.get("crest_factor_db"),
        stereo_correlation=result.get("stereo_correlation"),
        target_lufs=result.get("target_lufs"),
        warnings=result.get("warnings", []),
        loudness_shortfall=result.get("loudness_shortfall"),
        delivery_qc=result.get("delivery_qc"),
        stereo_guard=result.get("stereo_guard"),
        reference_match=result.get("reference_match"),
    )


def _measure_master_file(path: Path) -> MasterResultMetrics:
    """Best-effort measured metrics for a cached/pre-built master.

    Reuses the project's existing BS.1770 LUFS meter plus the same
    sample-peak/crest math as ``analyze_audio`` — no new DSP work.
    Any failure (corrupt file, decode error) returns an all-null model;
    measurements must never break a cache-hit response.
    """
    try:
        from audiomind.processing.loudness import measure_lufs
        from audiomind.processing.spatial import measure_stereo_correlation

        audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
        mono = audio.mean(axis=1)
        lufs = measure_lufs(audio.T, sr)
        peak = float(np.max(np.abs(mono)))
        true_peak_db = 20 * np.log10(max(peak, 1e-10))
        rms = float(np.sqrt(np.mean(mono**2)))
        crest = 20 * np.log10(peak / rms) if rms > 0 else 0.0
        corr = (
            measure_stereo_correlation(audio.T)
            if audio.shape[1] == 2
            else None
        )
        return MasterResultMetrics(
            integrated_lufs=round(float(lufs), 1),
            true_peak_db=round(true_peak_db, 1),
            crest_factor_db=round(crest, 1),
            stereo_correlation=round(corr, 3) if corr is not None else None,
        )
    except Exception:
        return MasterResultMetrics()


def _resolve_preset_entry(preset_id: str | None) -> dict[str, Any] | None:
    """Active preset chain entry, or None when there is no preset target."""
    if preset_id and preset_id in PRESET_CHAINS:
        return PRESET_CHAINS[preset_id]
    return None


def _reference_output_path(session_id: str, preset_id: str) -> Path:
    """Session-scoped reference file, built like the mastered output path."""
    return (settings.output_dir / f"{session_id}_reference_{preset_id}.wav").resolve()


def _build_reference_params(preset_entry: dict[str, Any]) -> MasteringParameters:
    """Neutral-chain parameters for the Crudo reference render.

    Character comes from ``PRESET_CHAINS["natural"]`` — no EQ bands,
    gentle 1.1:1 compression, no saturation, no spatial processing.
    Loudness (``target_lufs_db`` + ``limiter_ceiling_db``) is overridden
    with the active preset's values so the reference lands at the same
    perceived loudness as the master: the ear judges character, not volume.
    """
    natural = PRESET_CHAINS["natural"]
    return MasteringParameters(
        clarity_wet=0.0,
        clarity_brightness_db=0.0,
        compression_ratio=natural["compressor"]["ratio"],
        limiter_ceiling_db=preset_entry.get("limiter_ceiling_db", -1.0),
        transient_boost_db=0.0,
        saturation_drive_db=0.0,
        saturation_warmth_db=0.0,
        stereo_width=1.0,
        haas_delay_ms=0.0,
        output_bit_depth=24,
        target_lufs_db=preset_entry.get("target_lufs"),
    )


def _lufs_distance(lufs: float | None, target: float) -> float:
    """Absolute distance to the LUFS target; unmeasurable never wins."""
    if lufs is None:
        return float("inf")
    return abs(lufs - target)


def _retry_once_on_lufs_miss(
    result: dict[str, Any],
    session: SessionData,
    params: MasteringParameters,
    output_path: Path,
    preset_entry: dict[str, Any],
    progress_cb: Callable[[float], None],
    master_input: MasterInput,
    analysis: AnalysisResult | None,
) -> tuple[dict[str, Any], bool]:
    """Single bounded auto-retry at reduced engine intensity.

    Trigger: a LUFS-miss issue on the first attempt. The retry writes to
    a sibling temp file (attempt 1 stays restorable) and the attempt
    closest to the preset LUFS target wins. Hard cap: ONE retry.
    Returns ``(final_result, retried)``.

    The retry re-reads the SAME selected input (and the same analysis) as
    the first attempt, so a mix master never falls back to the original.
    """
    target_lufs = preset_entry.get("target_lufs")
    if target_lufs is None:
        return result, False

    first_verdict = validate_master(
        _master_result_from_engine(result), preset_entry, analysis
    )
    if not any(
        issue["metric"] == "lufs" for issue in (first_verdict or {}).get("issues", [])
    ):
        return result, False

    first_miss = _lufs_distance(result.get("integrated_lufs"), target_lufs)
    retry_output = output_path.with_name(f"{output_path.stem}_retry.wav")
    try:
        retry_result = process_audio(
            input_path=master_input.input_path,
            output_path=retry_output,
            params=params,
            analysis_result=analysis,
            intensity_multiplier=_BASE_INTENSITY_MULTIPLIER * _RETRY_INTENSITY_SCALE,
            progress_cb=progress_cb,
            # Same mix handshake as attempt 1 (Bloque 5C A2): a winning retry
            # must not deliver a master that ignores the mix.
            mix_metadata=master_input.mix_metadata,
        )
    except Exception:
        # Retry failed — keep attempt 1; the one-retry cap is consumed.
        retry_output.unlink(missing_ok=True)
        return result, False

    retry_path = Path(retry_result.get("output_path", str(retry_output)))
    if _lufs_distance(retry_result.get("integrated_lufs"), target_lufs) < first_miss:
        # Retry wins → adopt it as the session master
        retry_path.replace(output_path)
        return {**retry_result, "output_path": str(output_path)}, True

    retry_path.unlink(missing_ok=True)
    return result, False


def _stamp_cached_copy(
    session: SessionData,
    preset_id: str,
    params: MasteringParameters,
    *,
    mastered_path: str,
    entry_path: str | None,
    master_result: MasterResultMetrics | None,
    validation: ValidationReport | None,
) -> None:
    """Publish a pre-built or pre-rendered copy (caller holds the fence).

    Sets the active master and records the per-preset result so ?preset_id=
    lookups and the per-preset download/audio endpoints work for this
    session. Never awaits.
    """
    session.mastered_path = mastered_path
    session.parameters = params
    session.status = ProcessingStatus.COMPLETED
    session.progress = 1.0
    session.error = None
    session.master_result = master_result
    session.validation = validation
    session.preset_masters[preset_id] = PresetMasterEntry(
        preset_id=preset_id,
        # Both caches hold masters of the UPLOADED track.
        source="original",
        output_path=entry_path,
        master_result=master_result,
        validation=validation,
        status="completed",
        progress=1.0,
        created_at=time.time(),
    )


class _PresetRender(NamedTuple):
    """What one preset render produced, shared by every caller of the flight.

    The DSP thread fills the preset ENTRY itself (entry fence); the ACTIVE
    pointers are published by each awaiting request with its own token, so
    only the newest master request of the session makes it the active one.

    ``target`` is where the bytes are: the DSP thread renames its temp file
    over ``output_path`` when its entry fence lets it publish (``promoted``).
    When the preset file is the ACTIVE master and this render no longer owns
    the active generation, it is published under its own unique name instead,
    so the active bytes never change under a superseded render. When the entry
    fence rejects it (a reset since the flight started), the temp file waits
    for an awaiting request that still owns the session; the last one to leave
    (or the flight's done callback, when every waiter already left) removes
    whatever nobody promoted.
    """

    output_path: str
    master_result: MasterResultMetrics
    validation: ValidationReport | None
    mastering_report: MasteringReport
    params: MasteringParameters
    target: RenderTarget
    promoted: bool
    #: The input the render mastered; recorded in the preset entry.
    source: MasterSource = "original"


#: How many requests await each preset flight. The event loop joins and
#: leaves; the flight's done callback (a DSP thread) reads it, hence the lock.
_flight_waiters: dict[Any, int] = {}
#: Flights whose render one of the waiters already uploads (same lock).
_flight_uploads: set[Any] = set()
_flight_waiters_lock = threading.Lock()


def _same_path(pointer: str | None, path: Path) -> bool:
    """Whether the session pointer ``pointer`` names ``path``."""
    if not pointer:
        return False
    try:
        return Path(pointer).resolve() == path.resolve()
    except OSError:  # pragma: no cover - resolve() of a malformed pointer
        return False


async def _process_preset_on_demand(
    session: SessionData,
    session_id: str,
    params: MasteringParameters,
    preset_id: str,
    master_input: MasterInput,
    analysis: AnalysisResult | None,
    token: FenceToken | None = None,
) -> SessionData:
    """Run (or join) the single-flighted heavy DSP job for one preset.

    Single-flight contract for ``POST /session/{id}/process?preset_id=X``:

    * CASE 1 — nothing recorded yet: create the flight Future, submit the
      job to the gated pool, await it.
    * CASE 2 — preset already completed with an existing file: return the
      session state for that preset. NO DSP. Only valid for the ORIGINAL
      source, and only while the entry holds an original master: that cache
      holds masters of the uploaded track, so a mix master always runs the
      engine (see ``master_input``), and an entry the mix flight filled is
      never served for the original. The switch-back
      re-stamps ``master_r2_key`` from the entry's own key, so the durable
      pointer always names the bytes ``mastered_path`` serves.
    * CASE 3 — flight in progress for (session, preset): await the SAME
      Future; never a second heavy pipeline.
    * CASE 4 — flight in progress for a DIFFERENT preset: the new job
      queues on the global DSP gate and runs after the first finishes
      (``max_concurrent_dsp=1`` serializes). The HTTP call may wait —
      that is documented demo behavior, never a 500.

    Fencing (Bloque 2b): ``token`` is this request's active fence. When the
    session moved on while the job ran (a reset, a delete, a newer master
    request), the request still answers 200 with the CURRENT session, but
    publishes nothing: the newer state wins.

    Errors keep the legacy mapping: ``InputQcError`` → 422 (the session
    keeps its current state); anything else → 500 with the session marked
    ERROR (only while this request still owns the session).
    """
    # CASE 2 — already-mastered preset with a file on disk: serve it.
    entry = session.preset_masters.get(preset_id)
    if (
        master_input.source == "original"
        and entry is not None
        # The shared entry may hold the MIX master of this preset.
        and entry.source == "original"
        and entry.status == "completed"
        and entry.output_path
        and Path(entry.output_path).exists()
    ):
        previous_key = session.master_r2_key
        switched = _publish_active(
            session,
            token,
            mastered_path=entry.output_path,
            master_result=entry.master_result,
            validation=entry.validation,
            # The durable pointer follows the local one: the entry's key (or
            # none) names exactly these bytes; the previous key does not.
            master_r2_key=entry.r2_key,
            status=ProcessingStatus.COMPLETED,
            progress=1.0,
            error=None,
        )
        if switched:
            r2_ledger.record_superseded(
                session, [previous_key], replaced_by=entry.r2_key, reason="master_switched"
            )
            if previous_key != entry.r2_key:
                save_sessions(sessions)
        else:
            _log_fenced("preset switch", session)
        return session

    _publish_active(
        session, token, status=ProcessingStatus.PROCESSING, progress=0.0
    )
    future = _join_preset_flight(
        session, session_id, params, preset_id, master_input, analysis, token
    )
    finished: _PresetRender | None = None
    try:
        # S13: the render as this request waits for it (queue + DSP, or the
        # flight it joined); observation only, every error goes on unchanged.
        with stage_metrics.stage(
            "master.render",
            session_id=session_id,
            preset_id=preset_id,
            source=master_input.source,
        ):
            try:
                render: _PresetRender = await asyncio.wrap_future(future)
            except Exception as e:
                from audiomind.processing.engine import InputQcError

                if isinstance(e, InputQcError):
                    # Request rejection, not a processing failure: the session
                    # keeps its current state (mirrors the legacy path).
                    raise HTTPException(status_code=422, detail=str(e)) from e
                detail = f"Processing failed: {str(e)}"
                _publish_active(session, token, status=ProcessingStatus.ERROR, error=detail)
                raise HTTPException(status_code=500, detail=detail) from e

        finished = render
        published = _publish_preset_render(session, preset_id, render, token)
        # One upload per render, whoever of its waiters gets here first. The
        # others have all published (they resume together), so the upload's
        # stamp aligns ``master_r2_key`` for the active one (``_is_active_file``).
        uploader = _claim_flight_upload(future)
    finally:
        _leave_flight(future, finished)
    if not published:
        _log_fenced(f"preset '{preset_id}' master", session)
    save_sessions(sessions)

    # The job ran in a worker thread, so the durable R2 pointer is written
    # here, from async context. When this request published the render, the
    # preset entry and ``mastered_path`` share one file, so this single call
    # stamps BOTH keys from ONE upload. A request superseded by a newer master
    # request still makes its finished preset entry durable (entry fence); a
    # reset or delete stops it here, before any upload.
    current = session.preset_masters.get(preset_id)
    if (
        uploader
        and current is not None
        and current.output_path == render.output_path
        and current.source == render.source
    ):
        if token is None or session_fencing.may_publish_entry(token, session):
            await _persist_master_to_r2(
                session,
                render.output_path,
                preset_id=preset_id,
                token=token,
                entry_path=render.output_path,
                entry_source=render.source,
            )
    return session


def _join_preset_flight(
    session: SessionData,
    session_id: str,
    params: MasteringParameters,
    preset_id: str,
    master_input: MasterInput,
    analysis: AnalysisResult | None,
    token: FenceToken | None,
) -> Any:
    """Create or join the single-flighted render of one preset; count a waiter.

    CASE 1 / CASE 3 of :func:`_process_preset_on_demand`: the key carries the
    fence epoch and the source (review #4, R4-7/8), so a request after a reset
    never joins (and publishes) a render started before it, and a mix master
    never joins a master of the original, or vice versa. Only the flight that
    is created uses its ``params``, ``target`` and ``token``: a caller that
    joins shares the render already running. Every caller must leave with
    :func:`_leave_flight`.
    """
    # A mix master has its own preset file: flights of the two sources may
    # run side by side and must never rename over each other's bytes.
    suffix = "_mix" if master_input.source == "mix" else ""
    target = RenderTarget.for_final(
        settings.output_dir / f"{session_id}_{preset_id}{suffix}_mastered.wav"
    )

    def _job() -> _PresetRender:
        with demo_guard.gate(), usage_meter.metered(
            "master", user_id=session.owner_id, project_id=session.project_id
        ):
            return _run_preset_job(
                session=session,
                session_id=session_id,
                params=params,
                preset_id=preset_id,
                target=target,
                master_input=master_input,
                analysis=analysis,
                token=token,
            )

    epoch = (token if token is not None else session_fencing.snapshot(session)).epoch
    flight_key = f"{preset_id}:{master_input.source}:{epoch}"
    future = demo_guard.get_or_create_flight(session_id, flight_key, _job)
    with _flight_waiters_lock:
        _flight_waiters[future] = _flight_waiters.get(future, 0) + 1
    # Every waiter may be gone (cancelled requests) when the job finishes.
    future.add_done_callback(_discard_unwaited_render)
    return future


async def warm_preset_master(
    session: SessionData,
    session_id: str,
    params: MasteringParameters,
    preset_id: str,
    master_input: MasterInput,
    token: FenceToken,
) -> bool:
    """Render one preset's full master into its ENTRY only (preview-30s T2).

    The background twin of :func:`_process_preset_on_demand`: same flight
    (a ``/process`` of this preset joins it, and it joins a running one), but
    it never touches the active master: ``token`` must come from
    :func:`session_fencing.entry_only`. The finished entry is made durable in
    R2 like any preset master. Returns ``False`` once a reset or delete
    fenced the token off, so the caller stops its queue; a failed render
    returns ``True`` (the entry already says ``error``) and the queue goes on.
    """
    # ``session.analysis`` describes the uploaded original; a mix master is
    # analyzed by the job itself (``analysis=None``), as ``/process`` does.
    analysis = session.analysis if master_input.source == "original" else None
    future = _join_preset_flight(
        session, session_id, params, preset_id, master_input, analysis, token
    )
    finished: _PresetRender | None = None
    try:
        # S13: one ``preview.warm`` line per preset render; the failure stays
        # handled here (the entry already says ``error``), it is only recorded.
        with stage_metrics.stage(
            "preview.warm",
            session_id=session_id,
            preset_id=preset_id,
            source=master_input.source,
        ) as timed:
            try:
                render: _PresetRender = await asyncio.wrap_future(future)
            except Exception as exc:
                timed.fail(exc)
                logger.warning(
                    "Preview warm-up of preset %s failed for session %s: %s",
                    preset_id,
                    session_id,
                    exc,
                )
                return session_fencing.may_publish_entry(token, session)
        finished = render
        uploader = _claim_flight_upload(future)
    finally:
        _leave_flight(future, finished)
    if not session_fencing.may_publish_entry(token, session):
        return False
    save_sessions(sessions)
    current = session.preset_masters.get(preset_id)
    if (
        uploader
        and current is not None
        and current.output_path == render.output_path
        and current.source == render.source
    ):
        await _persist_master_to_r2(
            session,
            render.output_path,
            preset_id=preset_id,
            token=token,
            entry_path=render.output_path,
            entry_source=render.source,
        )
    return True


def _claim_flight_upload(future: Any) -> bool:
    """Whether this waiter uploads the flight's render (the first one does)."""
    with _flight_waiters_lock:
        if future in _flight_uploads:
            return False
        _flight_uploads.add(future)
        return True


def _leave_flight(future: Any, render: _PresetRender | None) -> None:
    """Forget one waiter of ``future``; the last one drops an unpromoted file.

    The temp file is still there only when the job's own fence rejected it
    and no awaiting request that owns the session promoted it.
    """
    with _flight_waiters_lock:
        remaining = _flight_waiters.get(future, 1) - 1
        if remaining > 0:
            _flight_waiters[future] = remaining
            return
        _flight_waiters.pop(future, None)
        _flight_uploads.discard(future)
    if render is not None:
        render.target.discard()


def _discard_unwaited_render(future: Any) -> None:
    """Done callback of a preset flight: no waiter left, no temp file left.

    Covers a job that finishes after every awaiting request was cancelled.
    While a waiter remains, it decides (:func:`_leave_flight`). A request that
    joins right after this removal finds neither the temp file nor a promoted
    render and publishes nothing (:func:`_publish_preset_render`).
    """
    if future.cancelled() or future.exception() is not None:
        return  # the job removed its temp file before raising
    with _flight_waiters_lock:
        if _flight_waiters.get(future):
            return
    future.result().target.discard()


def _publish_preset_render(
    session: SessionData,
    preset_id: str,
    render: _PresetRender,
    token: FenceToken | None,
) -> bool:
    """Make ``render`` the active master if ``token`` still owns the session.

    The entry is (re)filled too: a request that joined a flight started
    before a reset still owns the session, but the job's own entry write was
    fenced off by that reset. That job left its temp file unpromoted, so it is
    renamed over the preset file here, under this request's fence. A render
    whose bytes are neither promoted nor still in their temp file (removed
    after every waiter left) publishes nothing. Never awaits.
    """
    with session_fencing.hold(token, session) as verdict:
        if not verdict.active:
            return False
        if render.target.temp.exists():
            render.target.promote()
        elif not render.promoted:
            return False
        entry = session.preset_masters.get(preset_id)
        if (
            entry is None
            or entry.status != "completed"
            or entry.output_path != render.output_path
            or entry.source != render.source
        ):
            session.preset_masters[preset_id] = PresetMasterEntry(
                preset_id=preset_id,
                source=render.source,
                output_path=render.output_path,
                master_result=render.master_result,
                validation=render.validation,
                params=render.params,
                status="completed",
                progress=1.0,
                created_at=time.time(),
            )
        # Legacy pointers stay in sync so existing consumers keep working:
        # mastered_path is the "last processed / currently selected
        # available master" pointer.
        session.mastered_path = render.output_path
        session.master_result = render.master_result
        session.validation = render.validation
        session.mastering_report = render.mastering_report
        session.parameters = render.params
        session.status = ProcessingStatus.COMPLETED
        session.progress = 1.0
        session.error = None
        return True


def _run_preset_job(
    session: SessionData,
    session_id: str,
    params: MasteringParameters,
    preset_id: str,
    target: RenderTarget,
    master_input: MasterInput,
    analysis: AnalysisResult | None,
    token: FenceToken | None = None,
) -> _PresetRender:
    """Heavy DSP + bookkeeping for one preset (runs in a gated pool thread).

    Analysis is produced here when the upload-time background analysis is
    missing (the engine tolerates ``analysis_result=None`` with safe
    defaults, mirroring the legacy /process path). ``master_input`` decides
    WHICH file is read and analyzed, so the preset master is always a
    master of the selected source.

    Only the preset ENTRY is written here, under the entry fence of the
    request that started the flight (a reset or delete since then fences it
    off). The active pointers are published by the awaiting requests
    (:func:`_publish_preset_render`), each with its own token.

    The engine writes ``target.temp`` only; the rename over the preset file
    happens in the same fenced block as the entry stamp (Bloque 3A S3). A
    failed render removes its temp file before raising.
    """
    # Meter: this is the ONLY place the heavy pipeline runs, so the count
    # is the authoritative "DSP executions" evidence for demo validation.
    demo_guard.record_dsp_execution()
    if analysis is None and session.status != ProcessingStatus.ANALYZING:
        try:
            analysis = analyze_audio(master_input.input_path)
            if analysis is not None:
                # ``session.analysis`` describes the UPLOADED original and is
                # read by compare-reference / validation / metrics: a mix
                # master never overwrites it.
                if master_input.source == "original":
                    session.analysis = analysis
        except Exception:
            pass  # analysis is optional; the engine handles None safely

    dropped_key: str | None = None
    with session_fencing.hold(token, session) as verdict:
        if verdict.entry:
            entry = session.preset_masters.setdefault(
                preset_id, PresetMasterEntry(preset_id=preset_id, source=master_input.source)
            )
            entry.status = "processing"
            entry.progress = 0.0
            entry.error = None

    def update_progress(pct: float) -> None:
        value = max(0.0, min(1.0, pct))
        with session_fencing.hold(token, session) as verdict:
            if not verdict.entry:
                return
            session.progress = value
            current = session.preset_masters.get(preset_id)
            if current is not None:
                current.progress = value

    try:
        result = process_audio(
            input_path=master_input.input_path,
            output_path=target.temp,
            params=params,
            analysis_result=analysis,
            progress_cb=update_progress,
            mix_metadata=master_input.mix_metadata,
        )

        # ── Layer 2 gate: validate against the preset, with at most ONE
        # auto-retry at reduced intensity on LUFS misses (legacy semantics).
        preset_entry = PRESET_CHAINS[preset_id]
        retried = False
        try:
            result, retried = _retry_once_on_lufs_miss(
                result=result,
                session=session,
                params=params,
                output_path=target.temp,
                preset_entry=preset_entry,
                progress_cb=update_progress,
                master_input=master_input,
                analysis=analysis,
            )
        except Exception:
            retried = False

        master_result = _master_result_from_engine(result)
        validation: ValidationReport | None = None
        try:
            verdict_dict = validate_master(
                master_result, preset_entry, analysis
            )
            if verdict_dict is not None:
                if retried:
                    verdict_dict["retry_applied"] = True
                    verdict_dict["note"] = (
                        "Reintento automático con menor intensidad; "
                        "se conservó el intento más cercano al objetivo."
                    )
                validation = ValidationReport(**verdict_dict)
        except Exception:
            validation = None

        published = target.published_path(result.get("output_path"))
        # An engine that wrote a file of its own has nothing to promote.
        promoted = published != target.final
        with session_fencing.hold(token, session) as verdict:
            if verdict.entry:
                if (
                    not promoted
                    and not verdict.active
                    and _same_path(session.mastered_path, target.final)
                ):
                    # The preset file IS the active master and this render no
                    # longer owns the active generation: its bytes go to a
                    # file of its own (review of U3, blocker 1).
                    target = target.elsewhere()
                    published = target.final
                target.promote()
                promoted = True
                entry = session.preset_masters.setdefault(
                    preset_id, PresetMasterEntry(preset_id=preset_id)
                )
                if entry.source != master_input.source:
                    # The key names the OTHER source's bytes: re-hydrating it
                    # would serve them as this master. The upload that
                    # follows stamps this render's own key.
                    dropped_key = entry.r2_key
                    entry.r2_key = None
                    entry.source = master_input.source
                entry.output_path = str(published)
                entry.master_result = master_result
                entry.validation = validation
                entry.params = params
                entry.status = "completed"
                entry.progress = 1.0
                entry.created_at = time.time()
        render = _PresetRender(
            output_path=str(published),
            master_result=master_result,
            validation=validation,
            mastering_report=_mastering_report_from_engine(result),
            params=params,
            target=target,
            promoted=promoted,
            source=master_input.source,
        )
    except Exception as e:
        # The async wrapper maps InputQcError → 422 keeping the session
        # state untouched (REQUEST rejection); other failures are marked on
        # the per-preset entry here and on the session by the request that
        # still owns it (→ 500).
        from audiomind.processing.engine import InputQcError

        target.discard()
        if not isinstance(e, InputQcError):
            with session_fencing.hold(token, session) as verdict:
                failed = session.preset_masters.get(preset_id)
                if verdict.entry and failed is not None:
                    failed.status = "error"
                    failed.error = str(e)
                    failed.progress = 0.0
        raise

    if dropped_key is not None:
        # Unreferenced now (unless another pointer still holds it); retention
        # needs it on record (Bloque 2 U4). Never raises.
        r2_ledger.record_superseded(
            session, [dropped_key], replaced_by=None, reason="master_replaced"
        )
    demo_guard.touch(session_id)
    save_sessions(sessions)
    return render


@router.post(
    "/session/{session_id}/process",
    response_model=SessionData,
    response_model_exclude=SESSION_RESPONSE_EXCLUDE,
)
async def process_session(
    session_id: str,
    params: MasteringParameters,
    session: OwnedSession,
    preset_id: str | None = Query(default=None, description="Preset ID for pre-built lookup"),
    source: MasterSource | None = Query(
        default=None,
        description=(
            "Which audio file to master: 'original' (uploaded track) or "
            "'mix' (Mix Engine output). Omitted = smart: 'mix' when the mix "
            "is completed and on disk, else 'original'."
        ),
    ),
    _: object = Depends(require_license),
) -> SessionData:
    """Process a session with the given mastering parameters.

    If ``preset_id`` is provided and a pre-built master exists for the
    uploaded track + preset, the cached WAV is served directly — no DSP
    pipeline runs. This makes the demo feel instant (~1–2s instead of
    ~44s for a 3-min track).

    ``source`` selects the file the whole chain consumes (existence check,
    analysis and DSP input), so the Mix → Master flow can master the
    delivered mix instead of always the upload:

    * omitted → smart default: the mix only when it is ``completed`` and
      its file exists, otherwise the original (unchanged for clients that
      never mix);
    * ``source=mix`` without a completed mix → 400 naming the real state
      (never a silent fallback to the original);
    * ``source=original`` → the historic behavior, bit-for-bit.

    The pre-built / pre-render caches hold masters of the UPLOADED track,
    so they are shortcuts for the original source only; a mix master
    always runs the engine. Response shape is unchanged.
    """

    # Which file this run consumes (raises 400 on source=mix without a
    # recoverable mix) — resolved before ANY read so the existence check,
    # the analysis and the engine all agree.
    master_input = await _resolve_master_input(session, source)

    if not master_input.input_path or not Path(master_input.input_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )

    # Demo duration guard (defensive, API layer only — DSP untouched):
    # the upload endpoint rejects overlength files first; this catches
    # sessions restored from disk, analyzed later, or created outside
    # /api/upload. Applies to preset AND no-preset paths alike.
    if demo_guard.duration_over_limit(
        session.analysis.duration_seconds if session.analysis else None
    ):
        raise HTTPException(
            status_code=422,
            detail=demo_guard.demo_duration_message(
                settings.demo_max_duration_seconds
            ),
        )

    # Reference match (master-quality-pass S4): measured BEFORE fencing, so a
    # request without a usable reference is refused without superseding the
    # session's current master. The reference's loudness (clamped) becomes the
    # target, and the cached preset renders are skipped: none of them was
    # mastered against this reference.
    reference_target_data: dict[str, Any] | None = None
    if params.reference_match_enabled:
        if not session.reference_path or not Path(session.reference_path).exists():
            raise HTTPException(
                status_code=400,
                detail=(
                    "Reference match needs an uploaded reference. "
                    "POST /session/{id}/reference-file first."
                ),
            )
        try:
            reference_target_data = await asyncio.get_running_loop().run_in_executor(
                _dsp_executor, reference_target, session.reference_path
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        reference_lufs, _ = clamp_reference_lufs(reference_target_data["lufs"])
        params = params.model_copy(update={"target_lufs_db": reference_lufs})
        preset_id = None

    # Fencing (Bloque 2b): this request is now the newest master request of
    # the session. Every ACTIVE-pointer write below is checked against this
    # token right before it lands, so an older request still rendering, or a
    # reset/delete arriving while THIS one renders, can never publish over
    # the newer state. A superseded request still answers 200 with the
    # current session; it just publishes nothing.
    token = session_fencing.acquire(session)

    # Analysis of the SELECTED input. ``session.analysis`` always describes
    # the UPLOADED original (compare-reference, validation and metrics read
    # it), so a mix run analyzes the mix into a LOCAL and leaves the session
    # field untouched. The original flow below is unchanged: it only fills
    # ``session.analysis`` when it is missing.
    selected_analysis: AnalysisResult | None = session.analysis
    if master_input.source == "mix":
        try:
            selected_analysis = await asyncio.get_running_loop().run_in_executor(
                _dsp_executor, analyze_audio, master_input.input_path
            )
        except Exception as e:
            detail = f"Analysis failed: {str(e)}"
            _publish_active(session, token, status=ProcessingStatus.ERROR, error=detail)
            raise HTTPException(status_code=500, detail=detail) from e

    output_path = settings.output_dir / f"{session_id}_mastered.wav"
    output_path = output_path.resolve()

    # ── Pre-built lookup: serve cached master instantly ────── */
    # Both cache shortcuts below are ORIGINAL-only: the pre-built WAV and
    # the pre-rendered presets are masters of the UPLOADED track, so
    # serving them for source=mix would return a master of the wrong file.
    original_source = master_input.source == "original"
    if preset_id and original_source:
        # Key by the ORIGINAL filename (e.g. "mi_tema_fuego.wav"), since the
        # stored file is renamed to the session id. Falls back to the stored
        # path stem for sessions created before original_filename existed
        # (``master_input.input_path`` IS the original path in this branch).
        original_stem = (
            Path(session.original_filename).stem
            if session.original_filename
            else Path(master_input.input_path).stem
        )
        prebuilt_file = settings.prebuilt_dir / f"{original_stem}_{preset_id}.wav"
        # A mastered WAV is always > 1 KiB; smaller files are broken stubs
        # and must never be served as a master.
        if prebuilt_file.exists() and prebuilt_file.stat().st_size > 1024:
            # Best-effort measurements on the cached file (nulls on failure)
            master_result = _measure_master_file(prebuilt_file)
            # Layer 2 verdict — cache hits are never reprocessed, so a
            # warning here only informs (retry_recommended, no auto-retry).
            validation = session.validation
            preset_entry = _resolve_preset_entry(preset_id)
            if preset_entry is not None:
                try:
                    verdict = validate_master(
                        master_result, preset_entry, session.analysis
                    )
                    if verdict is not None:
                        validation = ValidationReport(**verdict)
                except Exception:
                    validation = None  # never break a cache hit
            # Copy the pre-built master next to the session master, outside
            # the fence lock; only the rename over ``{sid}_mastered.wav`` runs
            # under it, with the stamps (Bloque 3A S3).
            copy = RenderTarget.for_final(output_path)
            try:
                shutil.copy2(prebuilt_file, copy.temp)
                with session_fencing.hold(token, session) as fence:
                    if fence.active:
                        copy.promote()
                        _stamp_cached_copy(
                            session,
                            preset_id,
                            params,
                            mastered_path=str(output_path),
                            entry_path=str(output_path),
                            master_result=master_result,
                            validation=validation,
                        )
            finally:
                copy.discard()
            if not fence.active:
                _log_fenced("pre-built master", session)
                return session
            save_sessions(sessions)
            # The entry and ``mastered_path`` are the SAME file (the copy
            # above), so one upload stamps both durable keys. A mix flight of
            # this preset may replace the entry while the upload runs: the
            # entry is stamped only while it still names this copy.
            await _persist_master_to_r2(
                session,
                output_path,
                preset_id=preset_id,
                token=token,
                entry_path=str(output_path),
                entry_source="original",
            )
            return session

    # ── Pre-render cache: serve dynamically pre-rendered master ── */
    if preset_id and original_source and session_id in _prerender_cache:
        entry = _prerender_cache[session_id].get(preset_id)
        if (
            entry
            and entry["status"] == "completed"
            and entry.get("output_path")
        ):
            # The file this request copies and names in the entry, read once:
            # the cache dict may change while the upload below is in flight.
            prerender_path: str = entry["output_path"]
            cached_path = Path(prerender_path)
            # A mastered WAV is always > 1 KiB; smaller files are broken
            # stubs and must never be served as a master.
            if cached_path.exists() and cached_path.stat().st_size > 1024:
                # Same split as the pre-built copy: copy outside the lock,
                # rename and stamp under it.
                copy = RenderTarget.for_final(output_path)
                try:
                    shutil.copy2(cached_path, copy.temp)
                    with session_fencing.hold(token, session) as fence:
                        if fence.active:
                            copy.promote()
                            # The entry points at the PRERENDER output file so
                            # ?preset_id= lookups work later; the legacy
                            # copy-to-{session_id}_mastered.wav + mastered_path
                            # behavior is unchanged.
                            _stamp_cached_copy(
                                session,
                                preset_id,
                                params,
                                mastered_path=str(output_path),
                                entry_path=prerender_path,
                                master_result=entry.get("master_result"),
                                validation=entry.get("validation"),
                            )
                finally:
                    copy.discard()
                if not fence.active:
                    _log_fenced("pre-rendered master", session)
                    return session
                save_sessions(sessions)
                # Durability is recorded for the SESSION copy (the prerender
                # artifact itself is shared by every session of that upload),
                # and the entry is pointed at that same key so a later
                # ?preset_id= lookup re-hydrates identical bytes. The entry
                # names the PRERENDER file, not the uploaded copy, so that is
                # the file it must still name when the upload lands: a mix
                # flight that replaced it meanwhile keeps its own key.
                await _persist_master_to_r2(
                    session,
                    output_path,
                    preset_id=preset_id,
                    token=token,
                    entry_path=prerender_path,
                    entry_source="original",
                )
                return session

    # ── Preset-aware on-demand processing (client demo mode) ──
    # Single-flight per (session, preset): concurrent /process calls for the
    # same preset share ONE heavy DSP job (never two engines writing the
    # same output file); calls for different presets queue on the global
    # DSP gate. HTTP calls may wait — that is documented demo behavior.
    if preset_id and preset_id in PRESET_CHAINS:
        return await _process_preset_on_demand(
            session=session,
            session_id=session_id,
            params=params,
            preset_id=preset_id,
            master_input=master_input,
            analysis=selected_analysis,
            token=token,
        )

    # Use background analysis if already done; skip re-analysis entirely
    # when it's still running (status == ANALYZING) to avoid double work.
    # The engine handles analysis_result=None gracefully with safe defaults.
    # Only the ORIGINAL source reaches here for analysis: a mix run already
    # analyzed the mix above (into ``selected_analysis``).
    if (
        master_input.source == "original"
        and not session.analysis
        and session.status != ProcessingStatus.ANALYZING
    ):
        _publish_active(session, token, status=ProcessingStatus.ANALYZING)
        try:
            session.analysis = await asyncio.get_running_loop().run_in_executor(
                _dsp_executor, analyze_audio, master_input.input_path
            )
            selected_analysis = session.analysis
        except Exception as e:
            detail = f"Analysis failed: {str(e)}"
            _publish_active(session, token, status=ProcessingStatus.ERROR, error=detail)
            raise HTTPException(status_code=500, detail=detail) from e

    # Process
    _publish_active(session, token, status=ProcessingStatus.PROCESSING, progress=0.0)

    def update_progress(pct: float) -> None:
        _publish_active(session, token, progress=max(0.0, min(1.0, pct)))

    def _run_processing() -> bool:
        """CPU-bound work executed in a thread so the event loop stays free.

        Returns whether the master was published. Every render of this
        endpoint publishes the SAME ``{session_id}_mastered.wav``, so a
        request that is already superseded when it gets a DSP slot does not
        render at all. One that is superseded WHILE it renders (another slot
        published meanwhile) wrote only its own temp file, which is renamed
        over the master in the fenced publication or removed (Bloque 3A S3).
        """
        with demo_guard.gate(), usage_meter.metered(
            "master", user_id=session.owner_id, project_id=session.project_id
        ) as meter:
            if not session_fencing.may_publish_active(token, session):
                meter.skip()  # superseded: nothing rendered
                return False
            render = RenderTarget.for_final(output_path)
            try:
                return _render_and_publish(render)
            finally:
                render.discard()

    def _render_and_publish(render: RenderTarget) -> bool:
        result = process_audio(
            input_path=master_input.input_path,
            output_path=render.temp,
            params=params,
            analysis_result=selected_analysis,
            progress_cb=update_progress,
            reference_target=reference_target_data,
        )
        published: dict[str, Any] = {
            "mastered_path": str(render.published_path(result.get("output_path")))
        }

        # ── Layer 2 gate: validate against the active preset, with at
        # most ONE auto-retry at reduced intensity on LUFS misses. All
        # best-effort: any failure here keeps validation null and never
        # breaks the response.
        preset_entry = _resolve_preset_entry(preset_id)
        if preset_entry is not None:
            retried = False
            try:
                result, retried = _retry_once_on_lufs_miss(
                    result=result,
                    session=session,
                    params=params,
                    output_path=render.temp,
                    preset_entry=preset_entry,
                    progress_cb=update_progress,
                    master_input=master_input,
                    analysis=selected_analysis,
                )
            except Exception:
                retried = False
            try:
                published["master_result"] = _master_result_from_engine(result)
                verdict = validate_master(
                    published["master_result"], preset_entry, selected_analysis
                )
                if verdict is not None:
                    if retried:
                        verdict["retry_applied"] = True
                        verdict["note"] = (
                            "Reintento automático con menor intensidad; "
                            "se conservó el intento más cercano al objetivo."
                        )
                    published["validation"] = ValidationReport(**verdict)
            except Exception:
                published["validation"] = None
        else:
            published["master_result"] = _master_result_from_engine(result)

        # Delivery compliance report (Compliance Phase 1) — same engine
        # result mapped onto the report model.
        published["mastering_report"] = _mastering_report_from_engine(result)

        published["parameters"] = params
        published["status"] = ProcessingStatus.COMPLETED
        published["progress"] = 1.0
        return _publish_active(session, token, promote=render, **published)

    # S13: the no-preset render (queue + DSP); observation only.
    with stage_metrics.stage(
        "master.render",
        session_id=session_id,
        preset_id=preset_id,
        source=master_input.source,
    ):
        try:
            was_published = await asyncio.get_running_loop().run_in_executor(
                demo_guard.DSP_THREAD_POOL, _run_processing
            )
        except Exception as e:
            from audiomind.processing.engine import InputQcError

            if isinstance(e, InputQcError):
                # Strict-mode input QC rejection — a REQUEST rejection, not a
                # processing failure: the session keeps its current state and
                # the client gets a 422 with the strict-mode reason. The
                # generic 500 below stays for real DSP failures.
                raise HTTPException(status_code=422, detail=str(e)) from e
            detail = f"Processing failed: {str(e)}"
            _publish_active(session, token, status=ProcessingStatus.ERROR, error=detail)
            raise HTTPException(status_code=500, detail=detail) from e

    if not was_published:
        _log_fenced("master", session)
        return session

    demo_guard.touch(session_id)
    save_sessions(sessions)
    # ``_run_processing`` is a worker thread, so the R2 pointer is written from
    # async context here. Upload failure never fails the request: the local
    # master is already written and deliverable on this container.
    await _persist_master_to_r2(session, session.mastered_path, token=token)
    return session


# ── Pre-render endpoints ────────────────────────────────────────────


@router.post("/session/{session_id}/prerender")
async def trigger_prerender(
    session_id: str,
    session: OwnedSession,
    _: object = Depends(require_license),
) -> dict[str, Any]:
    """Trigger background pre-rendering of all presets for this session.

    Launches 8 parallel DSP jobs (one per preset). Each preset's result
    is stored in _prerender_cache and can be served instantly when the
    user selects that preset via GET /prerender/{preset_id}.
    """

    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )
    # Taken before the analysis await: a prune meanwhile fences the renders off.
    token = session_fencing.snapshot(session)

    # If already pre-rendered, return current status
    if session_id in _prerender_cache:
        completed = sum(
            1 for v in _prerender_cache[session_id].values()
            if v["status"] == "completed"
        )
        return {
            "session_id": session_id,
            "status": "in_progress" if completed < len(PRESET_CHAINS) else "completed",
            "completed": completed,
            "total": len(PRESET_CHAINS),
        }

    # Reuse existing analysis; compute only when missing
    if not session.analysis and session.status != ProcessingStatus.ANALYZING:
        try:
            session.analysis = await asyncio.get_running_loop().run_in_executor(
                _dsp_executor, analyze_audio, session.original_path
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}") from e

    # Launch pre-render in background (non-blocking)
    _prerender_all_presets(
        session_id=session_id,
        input_path=session.original_path,
        analysis=session.analysis,
        token=token,
    )
    save_sessions(sessions)

    return {
        "session_id": session_id,
        "status": "in_progress",
        "completed": 0,
        "total": len(PRESET_CHAINS),
    }


@router.get(
    "/session/{session_id}/prerender/status",
    dependencies=[Depends(owned_session)],
)
async def prerender_status(session_id: str) -> dict[str, Any]:
    """Check which presets have been pre-rendered for this session.

    Returns a dict mapping preset_id -> {status, progress, ...}.
    """
    cache = _prerender_cache.get(session_id)
    if not cache:
        return {"session_id": session_id, "presets": {}, "status": "not_started"}

    presets = {}
    completed = 0
    errors = 0
    for preset_id, info in cache.items():
        presets[preset_id] = {
            "status": info["status"],
            "progress": info.get("progress", 0.0),
        }
        if info["status"] == "completed":
            completed += 1
        elif info["status"] == "error":
            errors += 1

    total = len(PRESET_CHAINS)
    overall = "completed" if completed == total else "in_progress"

    return {
        "session_id": session_id,
        "status": overall,
        "completed": completed,
        "errors": errors,
        "total": total,
        "presets": presets,
    }


@router.get("/session/{session_id}/prerender/{preset_id}")
async def get_prerendered(
    session_id: str, session: OwnedSession, preset_id: str
) -> FileResponse:
    """Serve a pre-rendered master for instant playback.

    If the preset is cached, returns the mastered file immediately.
    Falls back to processing on demand if not cached.
    """
    cache = _prerender_cache.get(session_id, {})
    entry = cache.get(preset_id)

    if entry and entry["status"] == "completed" and entry.get("output_path"):
        path = Path(entry["output_path"])
        if path.exists() and path.stat().st_size > 0:
            # Also update the session so the rest of the app sees it. This
            # request becomes the newest master request (fencing): a render
            # still in flight can no longer publish over it, so this request
            # also publishes the state that goes with its finished master. A
            # superseded ``POST /process`` publishes nothing, and without this
            # the session would stay ``processing`` (review #4, R4-5).
            token = session_fencing.acquire(session)
            _publish_active(
                session,
                token,
                mastered_path=str(path),
                master_result=entry.get("master_result"),
                validation=entry.get("validation"),
                status=ProcessingStatus.COMPLETED,
                progress=1.0,
                error=None,
            )
            # Keep the durable pointer in step with the pointer this
            # endpoint just published.
            await _persist_master_to_r2(session, path, token=token)
            return FileResponse(str(path), media_type="audio/wav", filename=path.name)

    raise HTTPException(
        status_code=404,
        detail=f"Preset '{preset_id}' not ready yet. Check GET /prerender/status.",
    )


@router.post(
    "/session/{session_id}/reference/{preset_id}",
    response_model=ReferenceRenderResult,
)
async def render_reference(
    session_id: str,
    session: OwnedSession,
    preset_id: str,
    _: object = Depends(require_license),
) -> ReferenceRenderResult:
    """Render the neutral Crudo reference for a fair loudness-matched A/B.

    Uses the "natural" chain character (no EQ bands, 1.1:1 compression,
    no saturation) but overrides ``target_lufs`` and ``limiter_ceiling_db``
    with the chosen preset's values, so the reference sits at the same
    perceived loudness as the master. Cached per session+preset: once
    ``{session_id}_reference_{preset_id}.wav`` exists it is returned
    immediately without re-rendering.
    """

    if preset_id not in PRESET_CHAINS:
        raise HTTPException(status_code=400, detail=f"Unknown preset '{preset_id}'")

    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(
            status_code=400, detail="No audio file found for this session"
        )

    preset_entry = PRESET_CHAINS[preset_id]
    output_path = _reference_output_path(session_id, preset_id)

    # ── Per session+preset cache hit: serve without re-rendering ──
    if output_path.exists() and output_path.stat().st_size > 0:
        return ReferenceRenderResult(
            reference_path=str(output_path),
            target_lufs=float(preset_entry["target_lufs"]),
            source_preset_id=preset_id,
        )

    # Reuse existing analysis; compute it only when missing and not
    # already running in the background — same policy as process_session.
    if not session.analysis and session.status != ProcessingStatus.ANALYZING:
        try:
            session.analysis = await asyncio.get_running_loop().run_in_executor(
                _dsp_executor, analyze_audio, session.original_path
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}") from e

    def _run_reference() -> None:
        """CPU-bound work executed in a thread so the event loop stays free."""
        with usage_meter.metered(
            "master", user_id=session.owner_id, project_id=session.project_id
        ):
            process_audio(
                input_path=session.original_path,
                output_path=output_path,
                params=_build_reference_params(preset_entry),
                analysis_result=session.analysis,
            )

    try:
        await asyncio.get_running_loop().run_in_executor(_dsp_executor, _run_reference)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Reference render failed: {str(e)}") from e

    return ReferenceRenderResult(
        reference_path=str(output_path),
        target_lufs=float(preset_entry["target_lufs"]),
        source_preset_id=preset_id,
    )


@router.post(
    "/session/{session_id}/reset",
    response_model=SessionData,
    response_model_exclude=SESSION_RESPONSE_EXCLUDE,
)
async def reset_session_master(session_id: str, session: OwnedSession) -> SessionData:
    """Revert the mastered state, leaving only the uploaded original.

    Clears every master pointer and per-preset output and returns the
    session to the pre-master state (``uploaded``). The rendered WAV files
    stay on disk, untracked by the session — a later preset selection
    re-masters normally. The durable Cloudflare R2 pointers are cleared too
    (``master_r2_key`` and every per-preset key), so a discarded master can
    never be re-hydrated from storage; the objects themselves are left alone
    (there is no lifecycle for them, same as the mixes). The uploaded
    original and its analysis are untouched.

    ``mix_status`` is cleared with the rest of the session state (``none``):
    the mix is not a master pointer, but a reset means "start over from my
    upload", so the client stops advertising a delivered mix and the
    default ``/process`` source goes back to the original. The already
    written ``mix_path`` / ``mix_analysis`` survive (the WAV stays
    downloadable from its stable URL); running the mix again re-marks the
    session as ``completed``.
    """

    # Fence off every render still in flight for this session (Bloque 2b):
    # none of them may publish a master, a preset entry or a mix after this.
    # It runs BEFORE the pointers are cleared, so a render that already got
    # through its fence check has finished stamping (the fence lock) and its
    # pointers are cleared below with the rest.
    session_fencing.invalidate(session_id)
    # Every master pointer the reset drops, recorded as superseded below
    # (Bloque 2 U4): the objects stay in the bucket with nothing pointing at
    # them.
    dropped: list[str | None] = [session.master_r2_key] + [
        entry.r2_key for entry in session.preset_masters.values()
    ]
    session.mastered_path = None
    # The durable R2 pointer goes with the local one: a reset means the user
    # discarded the master, so nothing must be able to re-hydrate it. The
    # per-preset keys are dropped by ``preset_masters = {}`` below.
    session.master_r2_key = None
    session.master_result = None
    session.mastering_report = None
    session.validation = None
    session.reference_path = None
    session.reference_filename = None
    session.reference_comparison = None
    session.preset_masters = {}
    session.mix_status = "none"
    session.status = ProcessingStatus.UPLOADED
    session.progress = 0.0
    session.error = None
    r2_ledger.record_superseded(session, dropped, replaced_by=None, reason="reset")
    save_sessions(sessions)
    return session


@router.get("/session/{session_id}/audio/reference/{preset_id}")
async def get_reference_audio(
    session_id: str, session: OwnedSession, preset_id: str
) -> FileResponse:
    """Serve the rendered Crudo reference WAV for playback."""

    if preset_id not in PRESET_CHAINS:
        raise HTTPException(status_code=400, detail=f"Unknown preset '{preset_id}'")

    path = _reference_output_path(session_id, preset_id)
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail="Reference not rendered yet. POST /session/{id}/reference/{preset} first.",
        )

    return FileResponse(str(path), media_type="audio/wav", filename=path.name)


# ── External reference (Phase C, P1-1) ─────────────────────────────────
# Distinct surface from the Crudo ``/reference/{preset_id}`` re-render:
# the user uploads a REAL mastered reference file and the comparison is
# pure measurement (spectral diff + loudness/brightness profile). No DSP
# runs — the neutral contract is preserved by construction. Routes live
# on the ``reference-file`` prefix so they never collide with the Crudo
# ``/reference/{preset_id}`` paths; the playback route below MUST stay
# registered before ``/audio/{audio_type}`` (literal beats parameter).


def _validate_reference_suffix(filename: str) -> str:
    """Validate the external reference file suffix.

    Same accepted formats as ``upload.upload_audio``; the size limit is
    enforced while streaming, not here, so no bytes are buffered just to
    validate them.
    """
    suffix = Path(filename).suffix.lower()
    if suffix not in (".wav", ".mp3"):
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format '{suffix}'. Only WAV and MP3 are supported.",
        )
    return suffix


@router.post(
    "/session/{session_id}/reference-file",
    response_model=ReferenceUploadResult,
)
async def upload_reference_file(
    session_id: str,
    session: OwnedSession,
    file: UploadFile = File(...),
    _: object = Depends(require_license),
) -> ReferenceUploadResult:
    """Upload an external mastered reference file for this session.

    REPLACE semantics: a second upload overwrites the previous reference
    and drops the stale comparison. The file lands in the upload dir as
    ``{session_id}_reference{suffix}`` and the session gains
    ``reference_path``/``reference_filename`` (the original uploaded
    name, mirroring ``original_filename``).
    """

    filename = file.filename
    if not filename:
        raise HTTPException(status_code=400, detail="No filename provided")
    suffix = _validate_reference_suffix(filename)

    reference_path = (
        settings.upload_dir / f"{session_id}_reference{suffix}"
    ).resolve()
    # Stage the stream and swap it in only after it is complete: a failed
    # upload must never destroy the reference that was already there.
    staging_path = reference_path.with_name(
        f"{reference_path.name}.{uuid.uuid4().hex}.part"
    )
    try:
        await stream_upload_to(file, staging_path)
        staging_path.replace(reference_path)
    finally:
        staging_path.unlink(missing_ok=True)
        await file.close()

    # Replace semantics: drop the stale comparison and remove the previous
    # reference file when the suffix changed (e.g. .wav -> .mp3).
    previous = session.reference_path
    if previous and Path(previous).resolve() != reference_path:
        Path(previous).unlink(missing_ok=True)
    session.reference_path = str(reference_path)
    session.reference_filename = filename
    session.reference_comparison = None
    save_sessions(sessions)

    return ReferenceUploadResult(
        reference_path=str(reference_path),
        reference_filename=filename,
    )


@router.post(
    "/session/{session_id}/compare-reference",
    response_model=ReferenceComparison,
)
async def compare_reference(
    session_id: str,
    session: OwnedSession,
    _: object = Depends(require_license),
) -> ReferenceComparison:
    """Compare the mastered output against the uploaded external reference.

    Pure measurement (spectral diff + loudness/brightness profile); no
    DSP runs. Cached per session like the Crudo reference render: once
    ``reference_comparison`` exists it is returned without re-measuring
    (re-uploading the reference clears the cache). Files that fail to
    decode surface as ``status="error"`` in the payload rather than a
    hard failure.
    """

    if not session.reference_path or not Path(session.reference_path).exists():
        raise HTTPException(
            status_code=400,
            detail=(
                "No reference file uploaded for this session. "
                "POST /session/{id}/reference-file first."
            ),
        )
    # Re-hydrates the master from R2 when a redeploy took the local file, so
    # the comparison view keeps working instead of asking for a re-master.
    master_file = await _resolve_master_file(
        session,
        None,
        missing_detail=(
            "No mastered audio available. POST /session/{id}/process first."
        ),
        # Historic status for "this session was never mastered": an actionable
        # request-state problem, not a missing resource.
        missing_status=400,
    )

    if session.reference_comparison is not None:
        return session.reference_comparison

    try:
        comparison = await asyncio.get_running_loop().run_in_executor(
            _dsp_executor, compare_tracks, str(master_file), session.reference_path
        )
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Reference comparison failed: {str(e)}"
        ) from e

    # The stored path is session-scoped; the payload carries the ORIGINAL
    # uploaded filename, mirroring ``original_filename``.
    comparison.reference_filename = session.reference_filename
    session.reference_comparison = comparison
    save_sessions(sessions)
    return comparison


@router.get("/session/{session_id}/audio/reference-file")
async def get_reference_file_audio(
    session_id: str, session: OwnedSession
) -> FileResponse:
    """Serve the uploaded external reference file for playback."""

    if not session.reference_path or not Path(session.reference_path).exists():
        raise HTTPException(
            status_code=404,
            detail=(
                "No reference file uploaded for this session. "
                "POST /session/{id}/reference-file first."
            ),
        )

    path = Path(session.reference_path).resolve()
    media_type = "audio/mpeg" if path.suffix.lower() == ".mp3" else "audio/wav"
    return FileResponse(
        str(path),
        media_type=media_type,
        filename=session.reference_filename or path.name,
    )


@router.get("/session/{session_id}/audio/{audio_type}")
async def get_audio(
    session_id: str,
    session: OwnedSession,
    audio_type: str,
    preset_id: str | None = Query(default=None),
) -> FileResponse:
    """Serve audio file for playback.

    ``audio_type == "mastered"`` accepts an optional ``?preset_id=X`` to
    serve that preset's mastered file instead of the legacy
    ``mastered_path`` pointer; unknown presets / missing files → 404.
    A master whose local file was lost with the container is re-hydrated
    from its durable R2 pointer first, so playback survives a redeploy.
    """

    if audio_type == "original":
        path = session.original_path
        if not path or not Path(path).exists():
            raise HTTPException(status_code=404, detail="Audio file not found")
    elif audio_type == "mastered":
        path = str(
            await _resolve_master_file(
                session, preset_id, missing_detail="Audio file not found"
            )
        )
    else:
        raise HTTPException(
            status_code=400,
            detail="audio_type must be 'original' or 'mastered'",
        )

    return FileResponse(
        str(Path(path).resolve()),
        media_type="audio/wav",
        filename=f"{session_id}_{audio_type}.wav",
    )


@router.get("/session/{session_id}/metrics")
async def get_session_metrics(
    session_id: str, session: OwnedSession
) -> dict[str, Any]:
    """Full measurement bundle for the adaptive agent (metrics contract).

    Everything echoes the session's own measured values; nothing is
    synthesized here. The inspector block is measured on demand against the
    original file, using drum/vocal stems when the session carries them and
    both still exist. When the inspector cannot read the material the
    response degrades with ``profile: null`` and a reason instead of
    failing the whole contract.
    """

    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(status_code=404, detail="Audio file not found")

    if session.analysis is None:
        raise HTTPException(
            status_code=409, detail="Session analysis not available yet"
        )

    # Lazy import on purpose (same pattern as api/agent.py): the inspector
    # resolves disk paths at import time and must never take down the boot.
    from audiomind.analysis.inspector import inspect_input

    profile: dict[str, Any] | None = None
    profile_error: str | None = None
    try:
        # The wiring stays ready for stems-bearing sessions; SessionData does
        # not carry the field today (other session models in models/audio.py
        # do), so getattr keeps this read-only and honest instead of crashing.
        stems = {
            name: path
            for name, path in (getattr(session, "stems", {}) or {}).items()
            if name in ("drums", "vocals") and path and Path(path).exists()
        }
        profile = inspect_input(
            session.original_path, stems=stems or None
        ).model_dump()
    except Exception:
        logging.getLogger(__name__).warning(
            "inspector profile failed for session %s", session_id, exc_info=True
        )
        profile_error = "inspector profile unavailable"

    analysis = session.analysis
    return {
        "session_id": session_id,
        "loudness": {
            "integrated_lufs": analysis.integrated_lufs,
            "true_peak_db": analysis.true_peak_db,
            "dynamic_range_db": analysis.dynamic_range_db,
            "crest_factor_db": analysis.crest_factor_db,
            "standard": analysis.loudness_standard,
        },
        "spectral": {
            "bands_hz": analysis.bands_hz,
            "energies_db": analysis.band_energies_db,
            "centroid_hz": analysis.spectral_centroid,
        },
        "tempo": {"bpm": analysis.tempo_bpm},
        "genre": {
            "detected": analysis.detected_genre,
            "confidence": analysis.genre_confidence,
        },
        "state": {
            "is_already_mastered": analysis.is_already_mastered,
            "confidence": analysis.mastering_confidence,
        },
        "duration_seconds": analysis.duration_seconds,
        "sample_rate": analysis.sample_rate,
        "channels": analysis.channels,
        "profile": profile,
        "profile_error": profile_error,
    }


@router.get("/session/{session_id}/raw", dependencies=[Depends(require_full_access)])
async def get_raw_audio(session_id: str, session: OwnedSession) -> dict[str, Any]:
    """Return raw PCM audio data as JSON for Web Audio API.

    Returns:
    - samples: flat array of Float32 samples (interleaved L/R for stereo)
    - sampleRate: audio sample rate
    - channels: number of channels
    - duration: duration in seconds
    """

    if not session.original_path or not Path(session.original_path).exists():
        raise HTTPException(status_code=404, detail="Audio file not found")

    audio, sr = sf.read(session.original_path, dtype="float32")

    if audio.ndim == 1:
        audio = np.stack([audio, audio], axis=1)

    channels = audio.shape[1]
    duration = audio.shape[0] / sr

    return {
        "samples": audio.flatten().tolist(),
        "sampleRate": sr,
        "channels": channels,
        "duration": duration,
    }


@router.get("/session/{session_id}/raw-mastered", dependencies=[Depends(require_full_access)])
async def get_raw_mastered_audio(
    session_id: str,
    session: OwnedSession,
    preset_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return raw PCM audio data of the mastered version.

    ``?preset_id=X`` serves that preset's mastered file (404 when unknown
    or missing); the no-param legacy behavior reads ``mastered_path``. A
    master lost with the container is re-hydrated from R2 first, so the
    waveform comparison keeps working after a redeploy.
    """

    path = await _resolve_master_file(
        session, preset_id, missing_detail="No mastered audio available"
    )

    audio, sr = sf.read(path, dtype="float32")

    if audio.ndim == 1:
        audio = np.stack([audio, audio], axis=1)

    channels = audio.shape[1]
    duration = audio.shape[0] / sr

    return {
        "samples": audio.flatten().tolist(),
        "sampleRate": sr,
        "channels": channels,
        "duration": duration,
    }


@router.get("/session/{session_id}/download/{format}", dependencies=[Depends(require_full_access)])
async def download_audio(
    session_id: str,
    session: OwnedSession,
    format: str,
    preset_id: str | None = Query(default=None),
    _: object = Depends(require_license),
) -> FileResponse:
    """Download mastered audio in specified format.

    ``?preset_id=X`` downloads THAT preset's mastered file (same
    precedence as ``/audio/mastered``); no param keeps the legacy
    ``mastered_path`` behavior. MP3 conversion keeps using ffmpeg. A master
    lost with the container is re-hydrated from R2 first, so a master the
    user already paid for stays downloadable after a redeploy.
    """
    # S13: timed until the file is ready to stream (re-hydration, MP3
    # encode); the byte transfer runs after the response starts.
    with stage_metrics.stage(
        "download.stream", session_id=session_id, preset_id=preset_id, format=format
    ):
        return await _download_audio(session, format, preset_id)


async def _download_audio(
    session: SessionData, format: str, preset_id: str | None
) -> FileResponse:
    """The body of :func:`download_audio` (same answers, same errors)."""
    source = str(
        await _resolve_master_file(
            session,
            preset_id,
            missing_detail="No mastered audio available. Process first.",
        )
    )

    if format not in ("wav", "mp3"):
        raise HTTPException(status_code=400, detail="Format must be 'wav' or 'mp3'")

    # Name the download after the original upload: "beatRap.wav" → "BeatRapMasterizado.wav"
    if session.original_filename:
        stem = Path(session.original_filename).stem
        display_name = f"{stem[:1].upper()}{stem[1:]}Masterizado"
    else:
        display_name = "BrikMasterStudioFinal"

    if format == "mp3":
        import shutil
        import subprocess

        mp3_path = Path(source).with_suffix(".mp3")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            # Try common Windows install path
            for candidate in [
                r"C:\ffmpeg\bin\ffmpeg.exe",
                r"C:\ProgramData\chocolatey\bin\ffmpeg.exe",
            ]:
                if Path(candidate).exists():
                    ffmpeg = candidate
                    break
        if not ffmpeg:
            raise HTTPException(status_code=500, detail="ffmpeg not found. Install ffmpeg for MP3 support.")
        
        result = subprocess.run(
            [ffmpeg, "-i", source, "-codec:a", "libmp3lame", "-b:a", "320k", "-y", str(mp3_path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            raise HTTPException(status_code=500, detail=f"MP3 conversion failed: {result.stderr[-200:]}")
        
        return FileResponse(
            str(mp3_path),
            media_type="audio/mpeg",
            filename=f"{display_name}.mp3",
        )

    return FileResponse(
        source,
        media_type="audio/wav",
        filename=f"{display_name}.wav",
    )


# NOTE: `POST /session/new` and `GET /session/{session_id}` are served by
# api/upload.py and must NOT be re-declared here. Starlette matches routes in
# registration order and `upload_router` is included before `mastering_router`
# (see main.py), so a copy in this module would be unreachable at runtime while
# still emitting a "Duplicate Operation ID" warning on every OpenAPI build.
# Regression guard: tests/test_session_routes.py.


@router.post("/master")
async def master_stateless(
    req: StatelessMasterRequest,
    _: object = Depends(require_license),
) -> dict[str, Any]:
    """Stateless one-shot mastering from a signed audio URL.

    Downloads ``audio_url`` (no session, no upload), analyzes it and runs
    the DSP pipeline with the given settings in one synchronous-per-
    request flow. Returns the mastered output path and the measured
    metrics of the final master.

    This endpoint is deliberately parallel to the session-based flow: it
    shares the same engine, analysis and metrics mapping but keeps zero
    in-memory state on the server.
    """
    # Guard the URL scheme before touching the network.
    parsed = urllib.parse.urlparse(req.audio_url)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(
            status_code=400, detail="audio_url must be an http(s) URL"
        )

    # Download to a fresh upload-dir file. The suffix follows the URL when
    # recognizable (same pair as /api/upload); otherwise assume WAV.
    suffix = Path(parsed.path).suffix.lower()
    if suffix not in (".wav", ".mp3"):
        suffix = ".wav"
    input_path = (
        settings.upload_dir / f"stateless_{uuid.uuid4().hex}{suffix}"
    ).resolve()
    max_bytes = settings.max_file_size_mb * 1024 * 1024
    try:
        with urllib.request.urlopen(req.audio_url, timeout=60) as resp, open(
            input_path, "wb"
        ) as out:
            total = 0
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    input_path.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail=f"Audio too large (>{settings.max_file_size_mb}MB)",
                    )
                out.write(chunk)
    except HTTPException:
        raise
    except Exception as e:
        input_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=400, detail=f"Failed to download audio_url: {e}"
        ) from e

    output_path = (
        settings.output_dir / f"stateless_{uuid.uuid4().hex}_mastered.wav"
    ).resolve()

    def _run_pipeline() -> dict[str, Any]:
        """Analyze + process on the DSP executor; the event loop stays free."""
        # Stateless: no session, so no owner to record.
        with demo_guard.gate(), usage_meter.metered("master", user_id=None):
            analysis = analyze_audio(input_path)
            if demo_guard.duration_over_limit(
                getattr(analysis, "duration_seconds", None)
            ):
                # Demo duration limit — analyzed BEFORE any DSP runs.
                raise demo_guard.DemoDurationError(
                    demo_guard.demo_duration_message(
                        settings.demo_max_duration_seconds
                    )
                )
            return process_audio(
                input_path=input_path,
                output_path=output_path,
                params=req.settings,
                analysis_result=analysis,
            )

    try:
        result = await asyncio.get_running_loop().run_in_executor(
            demo_guard.DSP_THREAD_POOL, _run_pipeline
        )
    except demo_guard.DemoDurationError as e:
        input_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=str(e)) from e
    except Exception as e:
        input_path.unlink(missing_ok=True)
        from audiomind.processing.engine import InputQcError

        if isinstance(e, InputQcError):
            # Strict-mode input QC rejection: 422 (request rejection), not
            # the generic processing-failure 500 below.
            raise HTTPException(status_code=422, detail=str(e)) from e
        raise HTTPException(status_code=500, detail=f"Mastering failed: {e}") from e

    return {
        "audio": result.get("output_path", str(output_path)),
        "metrics": _master_result_from_engine(result),
        "mastering_report": _mastering_report_from_engine(result),
    }
