"""Checkpoint and "Deshacer" for an approved Brik plan (Bloque 5C, C2).

Before an approved plan runs, the studio asks for a checkpoint: the session's
mix and master pointers as they are. "Deshacer" puts them back. Nothing is
copied or deleted in the bucket: a new mix or master is always written to a
new object, so the previous bytes are still where the old pointers say.

The checkpoint lives on the SESSION (server side) because it holds object
keys and local paths; ``project_dsp_state`` keeps those from the client, and
the project document (which the client reads) never sees them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from audiomind.models.audio import SessionData
from audiomind.services import r2_ledger, session_fencing
from audiomind.session_store import save_sessions

#: What a plan can change and "Deshacer" restores.
CHECKPOINT_FIELDS: tuple[str, ...] = (
    "mix_path",
    "mix_r2_key",
    "mix_status",
    "mix_analysis",
    "mix_metadata",
    "mastered_path",
    "master_r2_key",
    "master_result",
    "mastering_report",
    "validation",
    "preset_masters",
    "parameters",
    "status",
)

#: Checkpoints kept per session (one per approved proposal, newest last).
CHECKPOINTS_KEPT = 5


class NoCheckpointError(LookupError):
    """There is no checkpoint for that proposal on this session."""


class NotRestorableError(NoCheckpointError):
    """The previous version's audio exists nowhere any more.

    The plan rewrote a local file in place (mix and master files have fixed
    names) and the previous version had no copy in the bucket.
    """


def take_checkpoint(session: SessionData, record_id: str) -> None:
    """Keep the session's mix and master pointers for ``record_id``.

    The FIRST checkpoint of a proposal wins: a retried approval (the first
    run failed halfway) must not replace the true "before" with what the
    failed attempt left behind.
    """
    if record_id in session.brik_checkpoints:
        return
    snapshot = session.model_dump(include=set(CHECKPOINT_FIELDS), mode="json")
    snapshot["taken_at"] = datetime.now(UTC).isoformat()
    kept = {k: v for k, v in session.brik_checkpoints.items() if k != record_id}
    kept[record_id] = snapshot
    session.brik_checkpoints = dict(list(kept.items())[-CHECKPOINTS_KEPT:])
    _save()


def restore_checkpoint(session: SessionData, record_id: str) -> None:
    """Put back what the session had before ``record_id``'s plan ran.

    Renders still in flight are fenced off FIRST (same order as the reset), so
    none of them can publish over the restored pointers. The pointers the
    plan wrote are recorded as superseded; their objects stay in the bucket.
    """
    snapshot = session.brik_checkpoints.get(record_id)
    if snapshot is None:
        raise NoCheckpointError(record_id)
    restored = type(session).model_validate(
        {**session.model_dump(), **{k: v for k, v in snapshot.items() if k in CHECKPOINT_FIELDS}}
    )
    # Checked before anything changes: a refused undo leaves the plan's version.
    stale = _rewritten_local_files(session, restored)
    session_fencing.invalidate(session.session_id)
    dropped = _keys(session) - _keys(restored)
    for field in CHECKPOINT_FIELDS:
        setattr(session, field, getattr(restored, field))
    session.progress = 0.0
    session.error = None
    del session.brik_checkpoints[record_id]
    # The rewritten local copies hold the plan's bytes under the restored
    # pointers: drop them, so playback and download fetch the restored objects
    # from the bucket (the master and mix routes re-hydrate a missing file).
    for path in stale:
        path.unlink(missing_ok=True)
    r2_ledger.record_superseded(session, sorted(dropped), replaced_by=None, reason="brik_undo")
    _save()


def _pointers(session: SessionData) -> list[tuple[str, str | None, str | None]]:
    """(slot, local path, bucket key) of every mix and master of the session."""
    out: list[tuple[str, str | None, str | None]] = [
        ("mix", session.mix_path, session.mix_r2_key),
        ("master", session.mastered_path, session.master_r2_key),
    ]
    for preset_id, entry in session.preset_masters.items():
        out.append((f"preset:{preset_id}", entry.output_path, entry.r2_key))
    return out


def _rewritten_local_files(current: SessionData, restored: SessionData) -> list[Path]:
    """Local files the plan rewrote in place under a pointer the undo restores.

    Raises :class:`NotRestorableError` when such a file's previous bytes have
    no copy in the bucket.
    """
    now = {slot: (path, key) for slot, path, key in _pointers(current)}
    stale: list[Path] = []
    for slot, path, key in _pointers(restored):
        if not path or slot not in now:
            continue
        now_path, now_key = now[slot]
        if now_path != path or now_key == key:
            continue  # another file, or the plan did not replace it
        if not key:
            raise NotRestorableError(slot)
        stale.append(Path(path))
    return stale


def _keys(session: SessionData) -> set[str]:
    keys: set[Any] = {session.master_r2_key, session.mix_r2_key}
    keys.update(entry.r2_key for entry in session.preset_masters.values())
    return {k for k in keys if k}


def _save() -> None:
    from audiomind.api.upload import sessions

    save_sessions(sessions)
