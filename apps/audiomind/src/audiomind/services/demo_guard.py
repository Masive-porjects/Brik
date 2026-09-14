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

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from audiomind.config import settings

_lock = threading.RLock()
# Reentrant on purpose: ``get_or_create_flight`` books the demo slot
# (``reserve_dsp_slot``) INSIDE its own critical section so a fast pool
# worker can never consume a reservation (``record_dsp_execution``) before
# it exists — both functions acquire the same lock, and the submitting
# thread holds it until after the booking.
# Flight values are (future, session_epoch_at_accept): a flight created
# under a STALE session epoch (the session was reset while the job was
# queued/running) is replaced by the next request — its own epoch guard
# aborts the old closure before any DSP runs (see mastering.py).
_flights: dict[tuple[str, str], tuple[Future[None], int]] = {}

# Heavy-DSP execution counter: incremented ONLY where the real pipeline
# runs (mastering._run_preset_job). Cache hits, pre-built copies, and
# pre-render-cache copies never call it, so it is the authoritative
# "DSP executions" meter for demo validation over the real HTTP path.
_dsp_executions: int = 0

# Demo DSP budget: accepted-but-not-yet-executed background jobs/tracks.
# A NEW job reserves one slot at 202-accept time; the slot is consumed by
# ``record_dsp_execution`` (preset jobs) or released at DSP start / on an
# early epoch-guard abort (legacy + album jobs). Deduplicated single-flight
# requests never reserve. Exposed read-only via ``/api/demo/stats``.
_dsp_reserved: int = 0

_gate = threading.BoundedSemaphore(max(1, settings.max_concurrent_dsp))

# Dedicated pool for heavy DSP invocations (process_audio) that must be
# concurrency-limited. Analysis/reference/album work keeps the historic
# ``_dsp_executor`` in mastering.py.
DSP_THREAD_POOL = ThreadPoolExecutor(
    max_workers=max(1, settings.max_concurrent_dsp),
    thread_name_prefix="dsp-gated",
)

_activity: dict[str, float] = {}


class DemoDurationError(Exception):
    """Raised when a demo-mode duration limit is exceeded (→ HTTP 422)."""


# ── Single-flight map ─────────────────────────────────────────────────


def get_or_create_flight(
    session_id: str,
    preset_id: str,
    job_fn: Callable[[], None],
    epoch: int = 0,
) -> tuple[Future[None], bool]:
    """Return ``(future, created)`` for ``(session, preset)`` — single-flight.

    ``created`` is True ONLY for the caller that actually submitted the job
    (it must reserve the demo DSP slot exactly once); concurrent callers
    join the SAME future with ``created=False`` and must NOT reserve again.

    A flight still registered under a STALE ``epoch`` — the session was
    reset while its job was queued/running — is replaced by this call: the
    old closure aborts itself on the epoch guard before any DSP runs.

    Creating a flight books ONE demo DSP slot atomically (inside the same
    critical section that submits the job), so the job can never record an
    execution without a reservation to consume. The slot is consumed when
    the pipeline really runs (`record_dsp_execution`) and released on an
    early pre-DSP abort (`release_dsp_reservation`).

    The map is read AND written under ``_lock``, so concurrent ``/process``
    calls racing for the same key share one Future and one DSP job. The key
    is removed in the Future's done callback.
    """
    with _lock:
        existing = _flights.get((session_id, preset_id))
        if existing is not None and existing[1] == epoch:
            return existing[0], False
        future = DSP_THREAD_POOL.submit(job_fn)
        # Book the demo slot in the SAME critical section as the submit:
        # the pool worker may start ``job_fn`` immediately, and its
        # ``record_dsp_execution`` also takes ``_lock`` — so it cannot
        # consume the slot before this reservation exists (a job that
        # recorded before reserving would leak an unbalanced slot).
        reserve_dsp_slot()
        _flights[(session_id, preset_id)] = (future, epoch)
    future.add_done_callback(lambda _f: _pop_flight(session_id, preset_id, future))
    return future, True


def _pop_flight(session_id: str, preset_id: str, future: Future[None]) -> None:
    """Remove a finished flight key, but ONLY when it is still the SAME future.

    Identity check: a replaced (stale-epoch) flight never pops the newer
    entry registered under the same key.
    """
    with _lock:
        entry = _flights.get((session_id, preset_id))
        if entry is not None and entry[0] is future:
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
    """Count one real heavy-DSP pipeline run (called by the job itself).

    Consumes one demo budget reservation: every accepted NEW job reserved
    exactly one slot, and reaching the real pipeline means the slot is
    used. ``max(0, ...)`` keeps the counter sane if a caller ever
    over-releases.
    """
    global _dsp_executions, _dsp_reserved
    with _lock:
        _dsp_executions += 1
        _dsp_reserved = max(0, _dsp_reserved - 1)


def reserve_dsp_slot() -> None:
    """Book ONE demo DSP slot for a NEW accepted background job.

    Called only by the route that created a flight (``created=True``);
    joined single-flight requests never call it. The slot is consumed when
    the real pipeline runs (``record_dsp_execution``) and released on early
    aborts (epoch guard, see mastering.py).
    """
    global _dsp_reserved
    with _lock:
        _dsp_reserved += 1


def release_dsp_reservation(count: int = 1) -> None:
    """Return reserved slots that will never reach the DSP pipeline."""
    global _dsp_reserved
    with _lock:
        _dsp_reserved = max(0, _dsp_reserved - count)


def dsp_reserved_count() -> int:
    """Accepted-but-not-yet-executed DSP slots (pending demo budget)."""
    with _lock:
        return _dsp_reserved


def demo_budget_available() -> bool:
    """Demo budget gate checked before accepting a NEW background job.

    The demo enforces hard limits only on duration, file size and DSP
    concurrency (all validated before this call); there is no configured
    cap on TOTAL DSP executions, so this is trivially True today. A future
    cap can live here without touching any call site.
    """
    return True


def dsp_execution_count() -> int:
    """Current total of DSP pipelines executed since process start."""
    with _lock:
        return _dsp_executions


def reset_dsp_count() -> None:
    """Reset the execution AND reservation counters (benchmarks/tests)."""
    global _dsp_executions, _dsp_reserved
    with _lock:
        _dsp_executions = 0
        _dsp_reserved = 0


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

    Disabled by default (0 = never prune). Tolerant by design: missing
    files, partial sessions, lost caches and restart-emptied activity are
    all skipped; sessions that are analyzing/processing (or have a preset
    currently processing) are NEVER deleted. Only the session's own files
    under ``uploads/`` and ``outputs/`` are removed.

    Returns the list of pruned session ids.
    """
    ttl_minutes = settings.session_ttl_minutes
    if ttl_minutes <= 0:
        return []
    from audiomind.api.mastering import _prerender_cache
    from audiomind.api.upload import save_sessions, sessions
    from audiomind.models.audio import ProcessingStatus

    cutoff = (time.time() if now is None else now) - ttl_minutes * 60.0
    pruned: list[str] = []
    for session_id, last_activity in list(_activity.items()):
        if last_activity > cutoff:
            continue
        session = sessions.get(session_id)
        if session is None:
            continue
        if session.status in (
            ProcessingStatus.ANALYZING,
            ProcessingStatus.PROCESSING,
        ):
            continue  # never delete active work
        if any(
            entry.status == "processing"
            for entry in session.preset_masters.values()
        ):
            continue
        _remove_session_files(session_id, _prerender_cache)
        sessions.pop(session_id, None)
        _activity.pop(session_id, None)
        pruned.append(session_id)
    if pruned:
        save_sessions(sessions)  # best-effort internally
    return pruned


def _remove_session_files(
    session_id: str, prerender_cache: dict[str, dict[str, dict]]
) -> None:
    """Delete every file owned by the session (upload + output + cache)."""
    for pattern, directory in (
        (f"{session_id}*", settings.upload_dir),
        (f"{session_id}*.wav", settings.output_dir),
    ):
        for path in directory.glob(pattern):
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass  # tolerate transient locks / already-missing files
    try:
        prerender_cache.pop(session_id, None)
    except Exception:
        pass