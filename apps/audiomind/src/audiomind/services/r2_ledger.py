"""Append-only ledger of R2 objects that need a retention decision.

Some objects lose their only reference without being deleted, on purpose:

* ``orphaned`` -- the upload confirmed the original in R2, then the session
  store refused the row, so the session was rolled back. Deleting the object
  in the request path would be irreversible on an ambiguous outcome (the row
  may have landed after all), so it is recorded here instead;
* ``superseded`` (Bloque 2 U4) -- a newer write replaced the key a session
  pointed at.

Retention (R1.20) reads this file to classify objects; nothing here deletes
anything. Each line is one JSON object::

    {"event": "orphaned", "key": "<full key>", "session_id": "...",
     "reason": "...", "at": "2026-12-03T10:00:00+00:00"}

The file holds FULL keys, which are secrets (R1.22k): it lives next to the
uploads on the server and is never served. Log lines about an entry carry
``storage.redact_key`` only.

Where it lives: ``settings.upload_dir / "r2_ledger.jsonl"``. On a container
without a persistent volume that directory is ephemeral, so the ledger is
lost on a restart like the local uploads are; retention must therefore treat
a missing ledger as "no evidence", never as "no orphans" (see backlog).
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from audiomind.config import settings
from audiomind.services import storage

logger = logging.getLogger(__name__)

LEDGER_FILENAME = "r2_ledger.jsonl"

#: Serializes appends from request threads and the janitor.
_lock = threading.Lock()


class LedgerError(RuntimeError):
    """The ledger could not be written, or read back as a whole."""


def ledger_path() -> Path:
    """Where the ledger lives (read at call time, so tests can redirect it)."""
    return settings.upload_dir / LEDGER_FILENAME


def record(event: str, key: str, **fields: Any) -> dict[str, Any]:
    """Append one ``event`` about ``key`` and return the written entry.

    ``fields`` are extra JSON-serializable attributes (``session_id``,
    ``reason``, ...). ``at`` is set here, in UTC. Raises :class:`LedgerError`
    when the line could not be written, so the caller can log the loss.
    """
    if not event or not key:
        raise LedgerError("a ledger entry needs an event and a key")
    entry: dict[str, Any] = {
        "event": event,
        "key": key,
        **fields,
        "at": datetime.now(UTC).isoformat(),
    }
    line = json.dumps(entry, ensure_ascii=False, sort_keys=True, default=str)
    path = ledger_path()
    with _lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()
        except OSError as exc:
            raise LedgerError(
                f"could not append a {event!r} entry for {storage.redact_key(key)}: {exc}"
            ) from exc
    logger.debug("R2 ledger %s entry for key %s", event, key)
    logger.info("R2 ledger: %s %s", event, storage.redact_key(key))
    return entry


def read() -> list[dict[str, Any]]:
    """Every entry, oldest first.

    A missing file is an empty ledger. An unreadable file or any line that is
    not a JSON object with ``event`` and ``key`` raises :class:`LedgerError`:
    a partial view would let retention misclassify an object it cannot see.
    """
    path = ledger_path()
    with _lock:
        if not path.exists():
            return []
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise LedgerError(f"R2 ledger {path} is unreadable: {exc}") from exc

    entries: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LedgerError(f"R2 ledger {path} line {number} is corrupt") from exc
        if not (
            isinstance(entry, dict)
            and isinstance(entry.get("event"), str)
            and isinstance(entry.get("key"), str)
        ):
            raise LedgerError(f"R2 ledger {path} line {number} is not a ledger entry")
        entries.append(entry)
    return entries


SUPERSEDED = "superseded"
ORPHANED = "orphaned"


def session_keys(session: Any) -> set[str]:
    """Every R2 key ``session`` currently points at.

    The same pointers retention reads (``services.retention``): the original,
    the master, the mix and every per-preset master. Read by duck typing so
    this module stays free of the session model.
    """
    keys: set[str] = set()
    for field in ("original_r2_key", "master_r2_key", "mix_r2_key"):
        value = getattr(session, field, None)
        if isinstance(value, str) and value:
            keys.add(value)
    presets = getattr(session, "preset_masters", None) or {}
    for entry in presets.values():
        value = getattr(entry, "r2_key", None)
        if isinstance(value, str) and value:
            keys.add(value)
    stems = getattr(session, "stem_r2_keys", None) or {}
    for value in stems.values():
        if isinstance(value, str) and value:
            keys.add(value)
    # Undo points (Bloque 6B S11): "Deshacer" restores these pointers, so the
    # objects they name are still in use. Snapshots are plain JSON dicts.
    for snapshot in (getattr(session, "brik_checkpoints", None) or {}).values():
        if not isinstance(snapshot, dict):
            continue
        for field in ("original_r2_key", "master_r2_key", "mix_r2_key"):
            value = snapshot.get(field)
            if isinstance(value, str) and value:
                keys.add(value)
        for entry in (snapshot.get("preset_masters") or {}).values():
            value = entry.get("r2_key") if isinstance(entry, dict) else None
            if isinstance(value, str) and value:
                keys.add(value)
    return keys


def record_superseded(
    session: Any,
    previous: Iterable[str | None],
    *,
    replaced_by: str | None,
    reason: str,
) -> list[str]:
    """Record each key in ``previous`` the session no longer points at.

    Call it AFTER the write, with the keys the replaced pointers held BEFORE
    it. A key still held by another pointer of the session (a second preset,
    the master mirror) is not superseded: it is still in use. ``replaced_by``
    is ``None`` when the pointer was dropped without a replacement (a reset,
    a failed upload that clears the stale pointer).

    Never raises: the write it describes already happened and the user's
    request must not fail over bookkeeping. A failure is logged at WARNING
    with the key redacted; returns the keys actually recorded.
    """
    recorded: list[str] = []
    try:
        still_held = session_keys(session)
        session_id = getattr(session, "session_id", None)
        seen: set[str] = set()
        for key in previous:
            if not key or key == replaced_by or key in still_held or key in seen:
                continue
            seen.add(key)
            try:
                record(
                    SUPERSEDED,
                    key,
                    replaced_by=replaced_by,
                    session_id=session_id,
                    reason=reason,
                )
            except Exception as exc:  # noqa: BLE001 -- bookkeeping never fails a request
                logger.warning(
                    "Could not record superseded key %s for session %s (%s): %s",
                    storage.redact_key(key),
                    session_id,
                    reason,
                    type(exc).__name__,
                )
                continue
            recorded.append(key)
    except Exception as exc:  # noqa: BLE001 -- bookkeeping never fails a request
        logger.warning(
            "Could not record superseded keys (%s): %s", reason, type(exc).__name__
        )
    return recorded
