"""Per-stage timing and outcome of the upload → preview → master → download flow.

preview-30s S13: "instrumentación básica de logs/métricas por etapa (tiempo de
subida, análisis IA, procesamiento 30s, render completo, descarga, errores por
código/tipo)". Each API stage is wrapped with :func:`stage`::

    with stage_metrics.stage("preview.slice", session_id=sid, preset_id=pid) as st:
        ...
        st.label(size_bytes=len(content))

and leaves ONE log line, a single-line JSON object after the ``stage`` prefix::

    stage {"duration_ms": 41.2, "error_type": null, "event": "stage", "outcome": "ok",
           "preset_id": "fuego", "session_id": "...", "stage": "preview.slice",
           "status_code": null, "size_bytes": 960044}

It also feeds a bounded in-memory aggregate per stage (count, errors by type
and by status code, p50/p95 of the last :data:`WINDOW` durations), read by the
admin-only ``GET /api/admin/stage-metrics``. The aggregate lives in the
process: a container restart resets it (``since`` says when it started).

Observation only. The original exception is always re-raised unchanged, a
failure of the metrics themselves is swallowed (debug log), and nothing here
touches the DSP. Only the labels in :data:`ALLOWED_LABELS` are logged, so a
caller can never leak a file name, an R2 key, a signed URL or a token by
passing it by mistake; an ``HTTPException`` contributes its status code and the
class of its cause, never its detail.
"""

from __future__ import annotations

import json
import logging
import math
import sys
import threading
from collections import Counter, deque
from datetime import UTC, datetime
from time import perf_counter
from types import TracebackType
from typing import Any

from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)

class _StderrHandler(logging.Handler):
    """Writes to the CURRENT ``sys.stderr`` (like ``logging.lastResort``)."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            sys.stderr.write(self.format(record) + "\n")
            sys.stderr.flush()
        except Exception:
            self.handleError(record)


# The app configures no logging, so the root logger only prints warnings:
# give the stage lines their own stderr handler (container logs, ``wrangler
# tail``). The record still propagates, so tests read it with ``caplog``.
if not logger.handlers:
    _handler = _StderrHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)

#: The stages the API instruments, in flow order (the report keeps it).
STAGES: tuple[str, ...] = (
    "upload",
    "analysis",
    "preview.slice",
    "preview.render",
    "preview.warm",
    "master.render",
    "download.stream",
    "download.url",
)

#: The only labels a stage line may carry. Anything else is dropped.
ALLOWED_LABELS = frozenset(
    {"session_id", "preset_id", "audio_type", "source", "format", "size_bytes"}
)

#: Durations kept per stage for p50/p95 (the oldest drop out).
WINDOW = 500

#: Distinct error types / status codes kept per stage; the rest count as "other".
_MAX_ERROR_KEYS = 32
_MAX_LABEL_CHARS = 64


class _Aggregate:
    """Rolling counters of one stage. Guarded by :data:`_lock`."""

    def __init__(self) -> None:
        self.count = 0
        self.errors = 0
        self.by_error_type: Counter[str] = Counter()
        self.by_status_code: Counter[str] = Counter()
        self.durations: deque[float] = deque(maxlen=WINDOW)


_lock = threading.Lock()
_aggregates: dict[str, _Aggregate] = {}
_since = datetime.now(UTC).isoformat(timespec="seconds")


def _bump(counter: Counter[str], name: str) -> None:
    if name in counter or len(counter) < _MAX_ERROR_KEYS:
        counter[name] += 1
    else:
        counter["other"] += 1


def _safe_labels(labels: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for name, value in labels.items():
        if name not in ALLOWED_LABELS or value is None:
            continue
        if isinstance(value, int | float) and not isinstance(value, bool):
            safe[name] = value
        else:
            safe[name] = str(value)[:_MAX_LABEL_CHARS]
    return safe


def _record(
    name: str, seconds: float, error: BaseException | None, labels: dict[str, Any]
) -> None:
    duration_ms = round(seconds * 1000.0, 1)
    error_type: str | None = None
    status_code: int | None = None
    cause: str | None = None
    if error is not None:
        error_type = type(error).__name__
        if isinstance(error, HTTPException):
            status_code = error.status_code
            if error.__cause__ is not None:
                cause = type(error.__cause__).__name__
    with _lock:
        aggregate = _aggregates.get(name)
        if aggregate is None:
            aggregate = _aggregates[name] = _Aggregate()
        aggregate.count += 1
        aggregate.durations.append(duration_ms)
        if error_type is not None:
            aggregate.errors += 1
            # A mapped error counts by what caused it (InputQcError, MemoryError).
            _bump(aggregate.by_error_type, cause or error_type)
            if status_code is not None:
                _bump(aggregate.by_status_code, str(status_code))
    payload: dict[str, Any] = {
        "event": "stage",
        "stage": name,
        "duration_ms": duration_ms,
        "outcome": "ok" if error is None else "error",
        "error_type": error_type,
        "status_code": status_code,
        **_safe_labels(labels),
    }
    if cause is not None:
        payload["cause"] = cause
    level = logging.INFO if error is None else logging.WARNING
    logger.log(level, "stage %s", json.dumps(payload, sort_keys=True, default=str))


class Stage:
    """One measured stage. Use it through :func:`stage` as a context manager."""

    def __init__(self, name: str, labels: dict[str, Any]) -> None:
        self.name = name
        self._labels = labels
        self._failure: BaseException | None = None
        self._started = 0.0

    def label(self, **labels: Any) -> None:
        """Add labels learnt inside the stage (a size, the session id)."""
        try:
            self._labels.update(labels)
        except Exception:  # pragma: no cover - never let metrics fail a call
            logger.debug("stage metrics: could not label %s", self.name, exc_info=True)

    def fail(self, error: BaseException) -> None:
        """Record a failure the caller handles itself (nothing is raised)."""
        self._failure = error

    def __enter__(self) -> Stage:
        self._started = perf_counter()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # Returns None: the caller's exception, if any, always goes on.
        try:
            _record(
                self.name,
                perf_counter() - self._started,
                exc if exc is not None else self._failure,
                self._labels,
            )
        except Exception:
            logger.debug("stage metrics: could not record %s", self.name, exc_info=True)


def stage(name: str, **labels: Any) -> Stage:
    """Measure the block as stage ``name``; see the module docstring."""
    return Stage(name, dict(labels))


def _percentile(ordered: list[float], pct: float) -> float | None:
    """Nearest-rank percentile of an ascending list (``None`` when empty)."""
    if not ordered:
        return None
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[rank - 1]


def snapshot() -> dict[str, Any]:
    """The aggregate of every stage, known stages first in flow order."""
    with _lock:
        rows = {
            name: (
                agg.count,
                agg.errors,
                dict(agg.by_error_type),
                dict(agg.by_status_code),
                sorted(agg.durations),
            )
            for name, agg in _aggregates.items()
        }
    names = list(STAGES) + sorted(set(rows) - set(STAGES))
    stages: list[dict[str, Any]] = []
    for name in names:
        count, errors, by_type, by_code, ordered = rows.get(name, (0, 0, {}, {}, []))
        stages.append(
            {
                "stage": name,
                "count": count,
                "errors": errors,
                "error_rate": round(errors / count, 4) if count else 0.0,
                "by_error_type": by_type,
                "by_status_code": by_code,
                "samples": len(ordered),
                "p50_ms": _percentile(ordered, 50),
                "p95_ms": _percentile(ordered, 95),
            }
        )
    return {"since": _since, "window": WINDOW, "stages": stages}


def reset() -> None:
    """Forget every sample (tests)."""
    with _lock:
        _aggregates.clear()
