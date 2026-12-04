"""A delivered mix of a project session becomes a durable project asset (Bloque 3B B4).

The session mix (``mix_r2_key``) is cleared by a reset and lives in the session
layout; the E2E criterion ("recupera proyectos, original, mezclas y master
elegido") needs mixes to survive. So each mix that is published under the
fence is copied to ``{scope}/projects/{pid}/mix/{aid}.wav`` and registered as
one ``audio_assets`` row per job (ND4), written by the service role only.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.services import (
    mix_jobs,
    object_keys,
    project_assets,
    session_fencing,
    storage,
)

OWNER = "11111111-1111-4111-8111-111111111111"
PROJECT = "22222222-2222-4222-8222-222222222222"


class _Writer:
    """Service-role client double recording ``audio_assets`` upserts."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.calls = 0

    def table(self, name: str) -> _Writer:
        assert name == "audio_assets"
        return self

    def upsert(self, row: dict[str, Any], on_conflict: str = "") -> _Writer:
        assert on_conflict == "id"
        self.calls += 1
        self.rows[row["id"]] = dict(row)
        return self

    def execute(self) -> Any:
        return type("R", (), {"data": list(self.rows.values())})()


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    monkeypatch.setattr(settings, "output_dir", tmp_path)
    copies: list[tuple[str, str]] = []
    writer = _Writer()

    def _copy(src: str, dst: str) -> str:
        copies.append((src, dst))
        return dst

    monkeypatch.setattr(storage, "copy_object", _copy)
    monkeypatch.setattr(project_assets, "_service_writer", lambda: writer)
    monkeypatch.setattr("audiomind.session_store.save_sessions", lambda *_a: None)
    yield {"copies": copies, "writer": writer}
    sessions.clear()
    session_fencing.clear()


def _session(project_id: str | None = PROJECT) -> SessionData:
    sid = str(uuid.uuid4())
    session = SessionData(session_id=sid, owner_id=OWNER, project_id=project_id)
    sessions[sid] = session
    return session


def _mix_key(session: SessionData) -> str:
    return object_keys.key_for_session(session.session_id, "mixes", "mix.wav")


def _record(session: SessionData, key: str, job_id: str, token: Any = None) -> None:
    mix_jobs._record_mix_on_session(
        session.session_id,
        local_path=None,
        r2_key=key,
        analysis={},
        token=token if token is not None else session_fencing.snapshot(session),
        job_id=job_id,
    )


def test_delivered_mix_registers_one_asset(env: dict[str, Any]) -> None:
    session = _session()
    key = _mix_key(session)

    _record(session, key, "job-1")

    asset_id = project_assets.mix_asset_id("job-1")
    expected = object_keys.project_mix_key(OWNER, PROJECT, asset_id)
    assert env["copies"] == [(key, expected)]
    row = env["writer"].rows[asset_id]
    assert row["project_id"] == PROJECT and row["user_id"] == OWNER
    assert row["kind"] == "master" and row["r2_key"] == expected
    assert object_keys.parse_asset_key(expected).role == "mix"  # type: ignore[union-attr]
    assert session.mix_status == "completed"


def test_redelivery_is_idempotent(env: dict[str, Any]) -> None:
    session = _session()
    key = _mix_key(session)

    _record(session, key, "job-1")
    _record(session, key, "job-1")

    assert len(env["writer"].rows) == 1
    assert len({dst for _src, dst in env["copies"]}) == 1


def test_fenced_stale_mix_registers_nothing(env: dict[str, Any]) -> None:
    session = _session()
    token = session_fencing.snapshot(session)
    session_fencing.invalidate(session.session_id)  # a reset since the submit

    _record(session, _mix_key(session), "job-1", token=token)

    assert env["copies"] == [] and env["writer"].rows == {}


def test_session_without_project_registers_nothing(env: dict[str, Any]) -> None:
    session = _session(project_id=None)

    _record(session, _mix_key(session), "job-1")

    assert env["copies"] == [] and env["writer"].rows == {}
    assert session.mix_status == "completed"


def test_foreign_key_registers_nothing(env: dict[str, Any]) -> None:
    session = _session()
    foreign = object_keys.project_asset_key(
        "99999999-9999-4999-8999-999999999999", PROJECT, "mix", "x.wav"
    )

    _record(session, foreign, "job-1")

    assert env["copies"] == [] and env["writer"].rows == {}


def test_registration_failure_keeps_the_mix_job_done(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _session()

    def _boom(src: str, dst: str) -> str:
        raise storage.StorageError("R2 down")

    monkeypatch.setattr(storage, "copy_object", _boom)
    key = _mix_key(session)

    _record(session, key, "job-1")

    assert session.mix_status == "completed"
    assert session.mix_r2_key == key
    assert env["writer"].rows == {}


def test_agent_mix_registers_an_asset(env: dict[str, Any]) -> None:
    session = _session()
    key = _mix_key(session)

    asset_id = project_assets.register_session_mix(session.session_id, key, "agent:run-7")

    assert asset_id == project_assets.mix_asset_id("agent:run-7")
    assert env["writer"].rows[asset_id]["r2_key"] == object_keys.project_mix_key(
        OWNER, PROJECT, asset_id
    )
