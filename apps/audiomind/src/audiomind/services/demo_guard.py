"""Demo-mode runtime guards: single-flight DSP, global gate, session TTL.

Owns the module-level structures that enforce the client-demo constraints
without touching any DSP code:

* ``get_or_create_flight`` — one in-flight ``concurrent.futures.Future``
  per ``(session_id, preset_id)`` key, so concurrent
  ``/process?preset_id=X`` calls share the SAME heavy DSP job
  (single-flight: never two engines writing the same output file).
* ``gate`` + ``DSP_THREAD_POOL`` — a global semaphore and a thread pool
  sized by ``settings.max_concurrent_dsp`` (default 2 = the historic
  ``_dsp_executor`` width; the demo sets 1 so heavy DSP serializes on the
  1GB Railway box).
* ``touch`` / ``prune_expired_sessions`` — per-session activity timestamps
  and a tolerant TTL janitor (enabled only when
  ``session_ttl_minutes > 0``).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from audiomind.config import settings

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_flights: dict[tuple[str, str], Future[None]] = {}

# Heavy-DSP execution counter: incremented ONLY where the real pipeline
# runs (mastering._run_preset_job). Cache hits, pre-built copies, and
# pre-render-cache copies never call it, so it is the authoritative
# "DSP executions" meter for demo validation over the real HTTP path.
_dsp_executions: int = 0

_gate = threading.BoundedSemaphore(max(1, settings.max_concurrent_dsp))

# Dedicated pool for heavy DSP invocations (process_audio) that must be
# concurrency-limited. Analysis/reference/album work keeps the historic
# ``_dsp_executor`` in mastering.py.
# Max workers may be overridden via DJ_LIMIT_WORKERS env var, capped at 4
# to avoid overwhelming the single uvicorn worker on Railway free tier.
_dj_limit = os.getenv("DJ_LIMIT_WORKERS")
if _dj_limit is not None:
    _limit_workers = min(int(_dj_limit), 4)
else:
    _limit_workers = settings.max_concurrent_dsp
DSP_THREAD_POOL = ThreadPoolExecutor(
    max_workers=max(1, _limit_workers),
    thread_name_prefix="dsp-gated",
)

_activity: dict[str, float] = {}


class DemoDurationError(Exception):
    """Raised when a demo-mode duration limit is exceeded (→ HTTP 422)."""


# ── Single-flight map ─────────────────────────────────────────────────


def get_or_create_flight(
    session_id: str, preset_id: str, job_fn: Callable[[], None]
) -> Future[None]:
    """Return the in-flight Future for (session, preset), creating it once.

    The map is read AND written under ``_lock``, so concurrent ``/process``
    calls racing for the same key share one Future and one DSP job. The key
    is removed in the Future's done callback.

    ``job_fn`` is submitted to ``DSP_THREAD_POOL`` only when no Future
    exists yet.
    """
    with _lock:
        existing = _flights.get((session_id, preset_id))
        if existing is not None:
            return existing
        future = DSP_THREAD_POOL.submit(job_fn)
        _flights[(session_id, preset_id)] = future
    future.add_done_callback(lambda _f: _pop_flight(session_id, preset_id))
    return future


def _pop_flight(session_id: str, preset_id: str) -> None:
    """Remove a finished flight key (called from the Future callback)."""
    with _lock:
        _flights.pop((session_id, preset_id), None)


def clear_flights() -> None:
    """Forget all in-flight keys (tests). Never cancels running jobs."""
    with _lock:
        _flights.clear()


# ── Global DSP gate ────────────────────────────────────────────────────


def gate() -> threading.BoundedSemaphore:
    """The global DSP concurrency gate — use ``with demo_guard.gate():``."""
    return _gate


def reset_gate() -> None:
    """Rebuild gate + pool from the CURRENT settings value.

    Production reads the env at startup; tests that monkeypatch
    ``settings.max_concurrent_dsp`` after import call this to make the
    gate (and pool width) match.
    """
    global _gate, DSP_THREAD_POOL
    workers = max(1, settings.max_concurrent_dsp)
    _gate = threading.BoundedSemaphore(workers)
    DSP_THREAD_POOL = ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="dsp-gated"
    )


# ── DSP execution meter (demo validation) ─────────────────────────────


def record_dsp_execution() -> None:
    """Count one real heavy-DSP pipeline run (called by the job itself)."""
    global _dsp_executions
    with _lock:
        _dsp_executions += 1


def dsp_execution_count() -> int:
    """Current total of DSP pipelines executed since process start."""
    return _dsp_executions


def reset_dsp_count() -> None:
    """Forget the counter (tests / benchmark reset)."""
    global _dsp_executions
    with _lock:
        _dsp_executions = 0


# ── Demo duration probe / message ─────────────────────────────────────


def probe_duration(path: str | Path) -> float | None:
    """Header-only duration probe; None on any failure.

    WAV uses ``soundfile.info`` (header-only, fast); MP3 uses
    ``librosa.get_duration`` (audioread). A failed probe never rejects —
    the defensive ``/process`` and ``/master`` checks catch it later.
    """
    try:
        audio_path = Path(path)
        if audio_path.suffix.lower() == ".wav":
            import soundfile as sf

            return float(sf.info(str(audio_path)).duration)
        import librosa

        return float(librosa.get_duration(path=str(audio_path)))
    except Exception:
        return None


def demo_duration_message(limit_seconds: float) -> str:
    """Friendly 422 detail for demo duration rejection (es-AR microcopy).

    The numeric part is formatted as an integer when whole (60.0 → "60"),
    otherwise as-is (60.5 → "60.5").
    """
    if float(limit_seconds).is_integer():
        value = str(int(limit_seconds))
    else:
        value = str(limit_seconds)
    return f"Demo: carga hasta {value} segundos de audio."


def duration_over_limit(duration: float | None) -> bool:
    """True when a measured duration exceeds the configured demo limit."""
    limit = settings.demo_max_duration_seconds
    return limit > 0.0 and duration is not None and duration > limit


# ── Session activity / TTL pruning ────────────────────────────────────


def touch(session_id: str, now: float | None = None) -> None:
    """Record session activity so TTL pruning never deletes live work."""
    if settings.session_ttl_minutes <= 0:
        return
    _activity[session_id] = time.time() if now is None else now


def clear_activity() -> None:
    """Forget all activity timestamps (tests / manual reset)."""
    _activity.clear()


def prune_expired_sessions(now: float | None = None) -> list[str]:
    """Remove demo sessions idle longer than ``session_ttl_minutes``.

    Disabled by default (0 = never prune). Activity timestamps are
    process-local, so only sessions touched by this process are eligible.
    Sessions that are analyzing/processing (or have a preset currently
    processing) are never deleted. Sessions with audio path/key references are
    retained until durable ownership is known. TTL never deletes files from
    uploads/ or outputs/ because a filename glob is not ownership evidence.

    Returns the list of pruned session ids.
    """
    ttl_minutes = settings.session_ttl_minutes
    if ttl_minutes <= 0:
        return []
    from audiomind.api.mastering import _prerender_cache
    from audiomind.api.upload import sessions
    from audiomind.models.audio import ProcessingStatus
    from audiomind.session_store import save_sessions

    cutoff = (time.time() if now is None else now) - ttl_minutes * 60.0
    pruned: list[str] = []
    for session_id, last_activity in list(_activity.items()):
        if last_activity > cutoff:
            continue
        session = sessions.get(session_id)
        if session is None:
            continue
        # First, and fail-closed: an uninspectable session is protected here
        # instead of raising out of the loop below.
        if _session_has_asset_references(session):
            logger.info("Session TTL deferred code=LOCAL_ASSET_RETENTION_REQUIRED")
            continue
        if session.status in (
            ProcessingStatus.ANALYZING,
            ProcessingStatus.PROCESSING,
        ):
            continue  # never delete active work
        if any(
            entry.status == "processing" for entry in session.preset_masters.values()
        ):
            continue
        _clear_session_cache(session_id, _prerender_cache)
        sessions.pop(session_id, None)
        _activity.pop(session_id, None)
        pruned.append(session_id)
    if pruned:
        save_sessions(sessions)  # best-effort internally
    return pruned


def _clear_session_cache(
    session_id: str, prerender_cache: dict[str, dict[str, dict[str, Any]]]
) -> None:
    """Drop volatile cache state without deleting user audio files."""
    try:
        prerender_cache.pop(session_id, None)
    except Exception:
        pass


#: Known top-level fields that point at audio artifacts (local or durable).
_REFERENCE_FIELDS = (
    "original_path",
    "original_r2_key",
    "reference_path",
    "mastered_path",
    "master_r2_key",
    "mix_path",
    "mix_r2_key",
    "mix_preview_path",
    "mix_preview_source_path",
)

#: Any key ending like this, at any depth, is treated as an artifact reference.
_REFERENCE_SUFFIXES = ("_path", "r2_key")

#: Keys matched exactly (e.g. ``mix_analysis["versions"][name]["path"]``).
_REFERENCE_KEYS = frozenset({"path"})

#: Nesting beyond this cannot be inspected with certainty, so it protects.
_MAX_REFERENCE_DEPTH = 32


class _Uninspectable(Exception):
    """The session could not be inspected with certainty."""


def _session_has_asset_references(session: Any) -> bool:
    """Keep session metadata while it is the only route to audio artifacts.

    Fail-closed: any session that is not a known model, has a malformed
    structure, or raises while being inspected counts as referenced. An
    inspection error is never read as "no references".
    """
    try:
        return _inspect_session_references(session)
    except Exception:  # noqa: BLE001 -- uncertainty must protect, never prune
        logger.warning("Session TTL deferred code=SESSION_UNINSPECTABLE")
        return True


def _inspect_session_references(session: Any) -> bool:
    session_type = type(session)
    if not hasattr(session_type, "model_dump") or not hasattr(
        session_type, "model_fields"
    ):
        raise _Uninspectable("unknown session type")

    if any(getattr(session, name, None) for name in _REFERENCE_FIELDS):
        return True

    presets = getattr(session, "preset_masters", None)
    if not isinstance(presets, dict):
        raise _Uninspectable("preset_masters is not a mapping")
    for entry in presets.values():
        if getattr(entry, "output_path", None) or getattr(entry, "r2_key", None):
            return True

    # Catch-all: references nested in free-form fields (change_report,
    # mix_metadata, ...) or added to the model later.
    return _contains_reference(session.model_dump(mode="python"), depth=0)


def _contains_reference(value: Any, depth: int) -> bool:
    if depth > _MAX_REFERENCE_DEPTH:
        raise _Uninspectable("structure too deep")
    if isinstance(value, dict):
        for key, item in value.items():
            if (
                isinstance(key, str)
                and (key in _REFERENCE_KEYS or key.endswith(_REFERENCE_SUFFIXES))
                and item not in (None, "", [], {})
            ):
                return True
            if _contains_reference(item, depth + 1):
                return True
        return False
    if isinstance(value, (list, tuple, set)):
        return any(_contains_reference(item, depth + 1) for item in value)
    return False
