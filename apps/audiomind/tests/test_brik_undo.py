"""Bloque 5C C2: "Deshacer" after an approved plan ran.

Before the plan runs, the studio asks for a checkpoint: the session's mix and
master pointers as they were. "Deshacer" puts them back (the objects were
never overwritten in place, so the previous bytes still exist), fences off
any render still in flight, and marks the proposal as undone. The checkpoint
lives on the session (server side), never in the project document, because it
holds object keys and local paths the client must not see.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.main import app
from audiomind.models.audio import MasteringParameters, MasterResultMetrics
from audiomind.services import session_fencing
from tests.test_brik_ai_api import (  # noqa: F401
    _create,
    _project,
    brik_on,
    session_holder,
)
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401

client = TestClient(app)

#: Brik IA and downloads are admin-only (S2/S3); these tests run as an admin.
pytestmark = pytest.mark.usefixtures("as_admin")


@pytest.fixture(autouse=True)
def _no_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    from audiomind.services import brik_undo

    monkeypatch.setattr(brik_undo, "save_sessions", lambda *_a, **_k: None)


def _url(pid: str, rid: str, action: str) -> str:
    return f"/api/projects/{pid}/brik/recommendation/{rid}/{action}"


def _metrics(lufs: float) -> MasterResultMetrics:
    return MasterResultMetrics(integrated_lufs=lufs, true_peak_db=-1.0)


def _run(pid: str, rid: str) -> None:
    for body in ({"decision": "approved"}, {"result": {"preset_id": "universal", "source": "mix", "integrated_lufs": -14.0, "true_peak_db": -1.0, "completed_at": "2026-12-06T12:00:00Z"}}):
        assert client.patch(f"/api/projects/{pid}/brik/recommendation/{rid}", json=body, headers=_auth("tok_a")).status_code == 200


@pytest.fixture
def ran(brik_on: None, session_holder: dict[str, Any], fake_db: _FakeClient) -> Any:  # noqa: F811
    """A project whose approved plan replaced an earlier mix and master."""
    session = session_holder["session"]
    session.mix_path, session.mix_r2_key, session.mix_status = "/old/mix.wav", "mix/old", "completed"
    session.mastered_path, session.master_r2_key = "/old/master.wav", "master/old"
    session.master_result = _metrics(-15.0)
    session.parameters = MasteringParameters(compression_ratio=2.5)
    pid = _project()
    rid = _create(pid).json()["id"]
    assert client.post(_url(pid, rid, "checkpoint"), headers=_auth("tok_a")).status_code == 204
    # The plan runs: new mix, new master.
    session.mix_path, session.mix_r2_key = "/new/mix.wav", "mix/new"
    session.mastered_path, session.master_r2_key = "/new/master.wav", "master/new"
    session.master_result = _metrics(-14.0)
    session.parameters = MasteringParameters(compression_ratio=4.0)
    _run(pid, rid)
    return pid, rid, session, fake_db


def test_undo_puts_back_the_previous_mix_and_master(ran: Any) -> None:
    pid, rid, session, _db = ran

    response = client.post(_url(pid, rid, "undo"), headers=_auth("tok_a"))

    assert response.status_code == 200
    body = response.json()
    assert body["record"]["undone_at"] is not None
    assert (session.mix_path, session.mix_r2_key) == ("/old/mix.wav", "mix/old")
    assert (session.mastered_path, session.master_r2_key) == ("/old/master.wav", "master/old")
    assert session.master_result is not None and session.master_result.integrated_lufs == -15.0
    assert session.parameters.compression_ratio == 2.5
    # The client sees the restored state, never a key or a path.
    assert body["state"]["master_result"]["integrated_lufs"] == -15.0
    assert "mix/old" not in response.text and "/old/" not in response.text


def test_undo_fences_off_renders_in_flight(ran: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    pid, rid, session, _db = ran
    fenced: list[str] = []
    monkeypatch.setattr(session_fencing, "invalidate", lambda sid: fenced.append(sid))

    client.post(_url(pid, rid, "undo"), headers=_auth("tok_a"))

    assert fenced == [session.session_id]


def test_undo_happens_once(ran: Any) -> None:
    pid, rid, _session, _db = ran

    assert client.post(_url(pid, rid, "undo"), headers=_auth("tok_a")).status_code == 200
    assert client.post(_url(pid, rid, "undo"), headers=_auth("tok_a")).status_code == 409


def test_nothing_to_undo_before_the_plan_finished(brik_on: None, session_holder: Any, fake_db: Any) -> None:  # noqa: F811
    pid = _project()
    rid = _create(pid).json()["id"]
    client.post(_url(pid, rid, "checkpoint"), headers=_auth("tok_a"))

    assert client.post(_url(pid, rid, "undo"), headers=_auth("tok_a")).status_code == 409


def test_no_checkpoint_no_undo(brik_on: None, session_holder: Any, fake_db: Any) -> None:  # noqa: F811
    pid = _project()
    rid = _create(pid).json()["id"]
    _run(pid, rid)

    assert client.post(_url(pid, rid, "undo"), headers=_auth("tok_a")).status_code == 409


def test_the_checkpoint_never_reaches_the_client(ran: Any) -> None:
    pid, _rid, _session, _db = ran

    latest = client.get(f"/api/projects/{pid}/brik/recommendation", headers=_auth("tok_a"))

    assert "mix/old" not in latest.text and "/old/" not in latest.text


def test_an_unknown_proposal_is_404(brik_on: None, session_holder: Any, fake_db: Any) -> None:  # noqa: F811
    pid = _project()

    assert client.post(_url(pid, "nope", "checkpoint"), headers=_auth("tok_a")).status_code == 404
    assert client.post(_url(pid, "nope", "undo"), headers=_auth("tok_a")).status_code == 404


def test_another_users_project_is_404(ran: Any) -> None:
    pid, rid, _session, _db = ran

    assert client.post(_url(pid, rid, "undo"), headers=_auth("tok_b")).status_code == 404


def test_a_retried_approval_keeps_the_first_checkpoint(
    brik_on: None, session_holder: Any, fake_db: Any  # noqa: F811
) -> None:
    """A failed run retried: the second checkpoint must not overwrite the true
    "before" with what the failed attempt left behind."""
    session = session_holder["session"]
    session.mix_r2_key = "mix/original"
    pid = _project()
    rid = _create(pid).json()["id"]
    client.post(_url(pid, rid, "checkpoint"), headers=_auth("tok_a"))
    session.mix_r2_key = "mix/half-run"  # the first attempt mixed, then failed
    client.post(_url(pid, rid, "checkpoint"), headers=_auth("tok_a"))
    session.mix_r2_key = "mix/new"
    _run(pid, rid)

    client.post(_url(pid, rid, "undo"), headers=_auth("tok_a"))

    assert session.mix_r2_key == "mix/original"


# --- Review B1: mix and master files have FIXED local names, rewritten in place.


def _same_file_plan(
    session_holder: dict[str, Any], tmp_path: Any, *, old_mix_key: str | None  # noqa: F811
) -> tuple[str, str, Any, Any, Any]:
    session = session_holder["session"]
    mix = tmp_path / f"{session.session_id}_mix.wav"
    master = tmp_path / f"{session.session_id}_mastered.wav"
    mix.write_bytes(b"old mix")
    master.write_bytes(b"old master")
    session.mix_path, session.mix_r2_key, session.mix_status = str(mix), old_mix_key, "completed"
    session.mastered_path, session.master_r2_key = str(master), "master/old"
    pid = _project()
    rid = _create(pid).json()["id"]
    assert client.post(_url(pid, rid, "checkpoint"), headers=_auth("tok_a")).status_code == 204
    # The plan rewrites the SAME files and uploads new objects.
    mix.write_bytes(b"plan mix")
    master.write_bytes(b"plan master")
    session.mix_r2_key, session.master_r2_key = "mix/new", "master/new"
    _run(pid, rid)
    return pid, rid, session, mix, master


def test_undo_never_serves_the_plans_bytes_under_the_old_pointers(
    brik_on: None, session_holder: dict[str, Any], fake_db: _FakeClient, tmp_path: Any  # noqa: F811
) -> None:
    pid, rid, session, mix, master = _same_file_plan(session_holder, tmp_path, old_mix_key="mix/old")

    assert client.post(_url(pid, rid, "undo"), headers=_auth("tok_a")).status_code == 200

    # The rewritten local copies are gone, so playback and download fetch the
    # restored objects from the bucket instead of the plan's bytes.
    assert (session.mix_r2_key, session.master_r2_key) == ("mix/old", "master/old")
    assert not mix.exists()
    assert not master.exists()


def test_undo_is_refused_when_the_previous_bytes_exist_nowhere(
    brik_on: None, session_holder: dict[str, Any], fake_db: _FakeClient, tmp_path: Any  # noqa: F811
) -> None:
    pid, rid, session, mix, master = _same_file_plan(session_holder, tmp_path, old_mix_key=None)

    response = client.post(_url(pid, rid, "undo"), headers=_auth("tok_a"))

    assert response.status_code == 409
    # Nothing changed: the plan's version stays, files and pointers.
    assert (session.mix_r2_key, session.master_r2_key) == ("mix/new", "master/new")
    assert mix.read_bytes() == b"plan mix"
    assert master.read_bytes() == b"plan master"
