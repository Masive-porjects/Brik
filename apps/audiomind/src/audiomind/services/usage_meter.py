"""Container seconds per DSP job (Bloque 5C, E: measuring for beta pricing).

Each DSP job, once it holds its DSP slot, is timed with :func:`metered` and
leaves one small JSON object in the environment's bucket::

    usage/<YYYY-MM>/<timestamp>_<id>.json
    {"kind": "master", "user_id": ..., "project_id": ..., "seconds": 12.3, "ok": true, "at": ...}

Why the bucket and not a table: develop and production share one Supabase
database (decision D5), so a migration would touch production; the bucket is
per environment (develop never writes the production bucket, D9). Nothing is
priced or limited here: it only measures.

Recording is best effort and off the job's path (a small background thread):
a slow or failing bucket never slows down or fails a master.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from time import perf_counter
from typing import Any, Literal, get_args

from audiomind.services import storage

logger = logging.getLogger(__name__)

UsageKind = Literal["master", "stems", "mix", "album"]
KINDS: tuple[str, ...] = get_args(UsageKind)
PREFIX = "usage"

_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="usage-meter")


class Meter:
    """Handle of one metered job: ``skip()`` when nothing ran (a cache hit)."""

    def __init__(self) -> None:
        self.skipped = False

    def skip(self) -> None:
        self.skipped = True


def _r2_ready() -> bool:
    from audiomind.config import settings

    return settings.r2_is_configured


def _submit(fn: Callable[[], None]) -> None:
    _writer.submit(fn)


def _write(entry: dict[str, Any]) -> None:
    if not _r2_ready():
        return
    at = entry["at"]
    key = f"{PREFIX}/{at[:7]}/{at.replace(':', '').replace('-', '')}_{entry['id']}.json"
    try:
        storage.put_bytes(key, json.dumps(entry).encode("utf-8"), content_type="application/json")
    except Exception:  # never let metering fail anything
        logger.warning("usage meter: could not record a %s job", entry["kind"], exc_info=True)


@contextmanager
def metered(
    kind: UsageKind,
    *,
    user_id: str | None,
    project_id: str | None = None,
    auto: bool = False,
) -> Iterator[Meter]:
    """Time the DSP work inside the block and record it under ``kind``.

    Enter it AFTER the DSP slot is held, so the queue wait is not counted.
    A job that raises is recorded with ``ok: false`` and the error goes on.
    ``auto``: work nobody asked for (the presets rendered on upload), which
    the report adds up apart.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown usage kind {kind!r}")
    meter = Meter()
    started = perf_counter()
    ok = True
    try:
        yield meter
    except BaseException:
        ok = False
        raise
    finally:
        if not meter.skipped:
            entry = {
                "id": uuid.uuid4().hex[:12],
                "kind": kind,
                "user_id": user_id,
                "project_id": project_id,
                "seconds": round(perf_counter() - started, 2),
                "ok": ok,
                "auto": auto,
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
            try:
                _submit(lambda: _write(entry))
            except Exception:
                logger.warning("usage meter: could not queue a record", exc_info=True)


def monthly_report(month: str) -> dict[str, Any]:
    """Jobs and container seconds per user and type for ``YYYY-MM``."""
    totals: dict[tuple[str | None, str], dict[str, Any]] = defaultdict(
        lambda: {"jobs": 0, "seconds": 0.0, "auto_jobs": 0, "auto_seconds": 0.0}
    )
    # Without R2 nothing was ever recorded (``_write`` skips): an empty month,
    # not a listing error (Bloque 6B S10).
    keys = storage.list_keys(f"{PREFIX}/{month}/") if _r2_ready() else []
    for key in keys:
        try:
            entry = json.loads(storage.read_bytes(key))
        except Exception:
            logger.warning("usage meter: unreadable record skipped")
            continue
        row = totals[(entry.get("user_id"), entry.get("kind", "?"))]
        seconds = float(entry.get("seconds") or 0.0)
        row["jobs"] += 1
        row["seconds"] += seconds
        if entry.get("auto"):
            row["auto_jobs"] += 1
            row["auto_seconds"] += seconds
    rows = [
        {
            "user_id": user,
            "kind": kind,
            "jobs": v["jobs"],
            "seconds": round(v["seconds"], 2),
            "auto_jobs": v["auto_jobs"],
            "auto_seconds": round(v["auto_seconds"], 2),
        }
        for (user, kind), v in sorted(totals.items(), key=lambda item: (str(item[0][0]), item[0][1]))
    ]
    return {
        "month": month,
        "rows": rows,
        "total_seconds": round(sum(r["seconds"] for r in rows), 2),
    }
