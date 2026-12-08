"""Every write that replaces a stored R2 key records the old one (Bloque 2 U4).

Finding 6: a re-master, a re-mix or a reset leaves the previous object in the
bucket with nothing pointing at it. Retention can only reason about it if the
replacement is on record, so each replacing write appends a ``superseded``
entry to the R2 ledger with the previous key, its replacement (``None`` when
the pointer was dropped) and an ISO-8601 UTC date. Recording is bookkeeping:
a ledger failure never fails the user's request.

Hermetic: uploads are captured in memory, the ledger lives in ``tmp_path``
(``conftest._r2_ledger_never_leaves_tmp_path``), nothing reaches R2.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import audiomind.api.mix as mix_api
from audiomind.api import batch, mastering
from audiomind.api import upload as upload_mod
from audiomind.models.audio import PresetMasterEntry, SessionData
from audiomind.services import mix_jobs, r2_ledger, storage

OWNER = "owner-superseded-test"
OLD_MASTER = "a" * 32 + "/sid/old-uuid/masters/old_mastered.wav"
OLD_PRESET = "a" * 32 + "/sid/old-preset-uuid/masters/warm_mastered.wav"
OLD_MIX = "a" * 32 + "/sid/old-mix-uuid/mixes/old_mix.wav"


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Record every key written to R2; nothing reaches the network."""
    keys: list[str] = []

    def fake_upload(local_path: str, key: str, content_type: str = "audio/wav") -> str:
        keys.append(key)
        return key

    monkeypatch.setattr(storage, "upload_file", fake_upload)
    monkeypatch.setattr(mastering, "save_sessions", lambda *_a, **_k: None)
    monkeypatch.setattr("audiomind.session_store.save_sessions", lambda *_a, **_k: None)
    snapshot = dict(upload_mod.sessions)
    yield keys
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


def _session(**fields: Any) -> SessionData:
    sid = str(uuid.uuid4())
    session = SessionData(session_id=sid, owner_id=OWNER, **fields)
    upload_mod.sessions[sid] = session
    return session


def _wav(tmp_path: Path, name: str = "out.wav") -> str:
    path = tmp_path / name
    path.write_bytes(b"RIFF")
    return str(path)


def _superseded() -> list[dict[str, Any]]:
    return [e for e in r2_ledger.read() if e["event"] == "superseded"]


def _assert_dated(entry: dict[str, Any]) -> None:
    at = datetime.fromisoformat(entry["at"])
    assert at.tzinfo is not None
    assert at.utcoffset() == UTC.utcoffset(at)


# ── master re-process ──────────────────────────────────────────────────────


def test_master_reprocess_records_the_previous_master_key(captured, tmp_path) -> None:
    session = _session(master_r2_key=OLD_MASTER)

    new_key = asyncio.run(mastering._persist_master_to_r2(session, _wav(tmp_path)))

    assert new_key is not None and new_key != OLD_MASTER
    [entry] = _superseded()
    assert entry["key"] == OLD_MASTER
    assert entry["replaced_by"] == new_key
    assert entry["session_id"] == session.session_id
    assert entry["reason"] == "master_replaced"
    _assert_dated(entry)


def test_preset_reprocess_records_the_previous_preset_key(captured, tmp_path) -> None:
    session = _session(
        master_r2_key=OLD_PRESET,
        preset_masters={
            "warm": PresetMasterEntry(preset_id="warm", r2_key=OLD_PRESET),
        },
    )

    new_key = asyncio.run(
        mastering._persist_master_to_r2(session, _wav(tmp_path), preset_id="warm")
    )

    # The preset entry and master_r2_key pointed at the same object: one entry.
    [entry] = _superseded()
    assert entry["key"] == OLD_PRESET
    assert entry["replaced_by"] == new_key
    assert session.preset_masters["warm"].r2_key == new_key


def test_a_key_still_pointed_at_by_another_preset_is_not_superseded(
    captured, tmp_path
) -> None:
    # master_r2_key mirrors preset "warm"; re-mastering preset "bright"
    # replaces master_r2_key, but "warm" still points at the old object.
    session = _session(
        master_r2_key=OLD_PRESET,
        preset_masters={
            "warm": PresetMasterEntry(preset_id="warm", r2_key=OLD_PRESET),
            "bright": PresetMasterEntry(preset_id="bright", r2_key=None),
        },
    )

    asyncio.run(mastering._persist_master_to_r2(session, _wav(tmp_path), preset_id="bright"))

    assert _superseded() == []


def test_first_master_supersedes_nothing(captured, tmp_path) -> None:
    session = _session()

    asyncio.run(mastering._persist_master_to_r2(session, _wav(tmp_path)))

    assert _superseded() == []


def test_album_master_replacement_records_the_previous_key(captured, tmp_path) -> None:
    session = _session(master_r2_key=OLD_MASTER)

    asyncio.run(batch._persist_album_master_to_r2(session, _wav(tmp_path)))

    [entry] = _superseded()
    assert entry["key"] == OLD_MASTER
    assert entry["replaced_by"] == session.master_r2_key == captured[-1]
    _assert_dated(entry)


# ── mix replacement ────────────────────────────────────────────────────────


def test_sync_mix_replacement_records_the_previous_mix_key(captured, tmp_path) -> None:
    session = _session(mix_r2_key=OLD_MIX)

    new_key = asyncio.run(mix_api._persist_mix_to_r2(session, _wav(tmp_path)))

    [entry] = _superseded()
    assert entry["key"] == OLD_MIX
    assert entry["replaced_by"] == new_key == session.mix_r2_key
    assert entry["reason"] == "mix_replaced"
    _assert_dated(entry)


def test_failed_sync_mix_upload_records_the_dropped_mix_key(
    monkeypatch: pytest.MonkeyPatch, captured, tmp_path
) -> None:
    def failing_upload(*_a: Any, **_k: Any) -> str:
        raise storage.StorageError("R2 down")

    monkeypatch.setattr(storage, "upload_file", failing_upload)
    session = _session(mix_r2_key=OLD_MIX)

    assert asyncio.run(mix_api._persist_mix_to_r2(session, _wav(tmp_path))) is None

    [entry] = _superseded()
    assert entry["key"] == OLD_MIX
    assert entry["replaced_by"] is None
    assert session.mix_r2_key is None


def test_mix_job_replacement_records_the_previous_mix_key(captured, tmp_path) -> None:
    session = _session(mix_r2_key=OLD_MIX)
    new_key = "a" * 32 + f"/{session.session_id}/new-uuid/mixes/new_mix.wav"

    mix_jobs._record_mix_on_session(
        session.session_id, local_path=None, r2_key=new_key, analysis={}
    )

    [entry] = _superseded()
    assert entry["key"] == OLD_MIX
    assert entry["replaced_by"] == new_key
    assert entry["session_id"] == session.session_id
    _assert_dated(entry)


# ── reset ──────────────────────────────────────────────────────────────────


def test_reset_records_every_dropped_master_key(captured) -> None:
    session = _session(
        master_r2_key=OLD_MASTER,
        preset_masters={
            "warm": PresetMasterEntry(preset_id="warm", r2_key=OLD_PRESET),
        },
    )

    asyncio.run(mastering.reset_session_master(session.session_id, session))

    entries = {e["key"]: e for e in _superseded()}
    assert set(entries) == {OLD_MASTER, OLD_PRESET}
    for entry in entries.values():
        assert entry["replaced_by"] is None
        assert entry["reason"] == "reset"
        assert entry["session_id"] == session.session_id
        _assert_dated(entry)


# ── a ledger failure never fails the request ───────────────────────────────


def test_ledger_failure_never_fails_the_write_and_logs_a_redacted_key(
    monkeypatch: pytest.MonkeyPatch, captured, tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    def broken_record(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise r2_ledger.LedgerError("disk full")

    monkeypatch.setattr(r2_ledger, "record", broken_record)
    session = _session(master_r2_key=OLD_MASTER)

    with caplog.at_level(logging.INFO):
        new_key = asyncio.run(mastering._persist_master_to_r2(session, _wav(tmp_path)))

    assert new_key is not None
    assert session.master_r2_key == new_key
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any(storage.redact_key(OLD_MASTER) in r.getMessage() for r in warnings)
    info_and_up = [r for r in caplog.records if r.levelno >= logging.INFO]
    assert all(OLD_MASTER not in r.getMessage() for r in info_and_up)


def test_unexpected_ledger_error_never_fails_a_reset(
    monkeypatch: pytest.MonkeyPatch, captured
) -> None:
    def broken_record(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(r2_ledger, "record", broken_record)
    session = _session(master_r2_key=OLD_MASTER)

    result = asyncio.run(mastering.reset_session_master(session.session_id, session))

    assert result.master_r2_key is None


def test_a_key_an_undo_checkpoint_still_holds_is_not_superseded() -> None:
    """Bloque 6B S11: "Deshacer" needs the previous master; it is still in use."""
    session = _session(
        master_r2_key="new/master.wav",
        brik_checkpoints={"rec1": {"master_r2_key": OLD_MASTER, "preset_masters": {"warm": {"r2_key": OLD_PRESET}}}},
    )

    assert {OLD_MASTER, OLD_PRESET} <= r2_ledger.session_keys(session)
    assert r2_ledger.record_superseded(
        session, [OLD_MASTER, OLD_PRESET, OLD_MIX], replaced_by="new/master.wav", reason="test"
    ) == [OLD_MIX]
