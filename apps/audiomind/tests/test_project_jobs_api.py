"""Bloque 3B B4: mix and agent jobs by project, polled without the session id.

``/api/projects/{pid}/jobs/*`` resolve the caller's project session, call the
existing session job handlers and stamp ``meta.project_id``; the list and the
status read only jobs of that project and owner, and never name the session.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import audiomind.api.jobs as jobs_api
import audiomind.api.project_jobs_api as project_jobs_api
from audiomind.api import admin_gate
from audiomind.main import app
from audiomind.services import job_store as job_store_mod
from audiomind.services.job_store import InMemoryJobStore, JobStatus
from tests.test_project_dsp import BASE, _open  # noqa: F401
from tests.test_project_dsp import _env as _dsp_env  # noqa: F401  (autouse fixture)
from tests.test_project_sessions import _R2, PROJECT, db, r2  # noqa: F401  (fixtures)
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)

client = TestClient(app)

SUBMIT_ROUTES = [
    f"{BASE}/jobs/session-mix",
    f"{BASE}/jobs/agent",
    f"{BASE}/jobs/agent/analyze",
]


@pytest.fixture(autouse=True)
def _jobs(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemoryJobStore]:
    """An in-memory job store; the background runners do nothing."""
    store = InMemoryJobStore()
    monkeypatch.setattr(job_store_mod, "_store", store)
    for name in ("run_mix_job", "run_agent_job", "run_analyze_job"):
        monkeypatch.setattr(jobs_api, name, lambda *_a, **_k: None)
    monkeypatch.setattr(jobs_api, "ensure_transport_available", lambda: None)
    yield store


def _set_admin(monkeypatch: pytest.MonkeyPatch, db: _FakeClient, admin: bool) -> None:  # noqa: F811
    """Make ``public.is_admin()`` answer ``admin`` for every caller of the fake."""

    def rpc(name: str) -> Any:
        assert name == "is_admin"
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=admin))

    monkeypatch.setattr(db, "rpc", rpc, raising=False)


@pytest.fixture
def admin(monkeypatch: pytest.MonkeyPatch, db: _FakeClient) -> None:  # noqa: F811
    """Every caller is an admin: the agent routes behave as before the gate (S2)."""
    _set_admin(monkeypatch, db, True)


@pytest.fixture
def common_user(monkeypatch: pytest.MonkeyPatch, db: _FakeClient) -> None:  # noqa: F811
    """Every caller is a common user (``is_admin()`` is false)."""
    _set_admin(monkeypatch, db, False)


ADMIN_REQUIRED = {
    "detail": {"code": "admin_required", "message": admin_gate.ADMIN_REQUIRED_MESSAGE}
}


def _walk_keys(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _walk_keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_keys(item)


def _walk_items(node: Any) -> Iterator[tuple[str | None, Any]]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from _walk_items(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_items(item)


@pytest.mark.parametrize("route", SUBMIT_ROUTES)
def test_submit_stamps_the_project_and_names_no_session(
    route: str, db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore, admin: None  # noqa: F811
) -> None:
    session = _open(db, r2)

    resp = client.post(route, headers=_auth("tok_a"), json={} if "analyze" not in route else None)

    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert "session_id" not in body and session.session_id not in resp.text
    assert body["poll_url"] == f"{BASE}/jobs/{body['job_id']}"
    record = _jobs.get(body["job_id"])
    assert record is not None
    assert record.meta["project_id"] == PROJECT and record.meta["user_id"]
    assert record.session_id == session.session_id


def test_jobs_list_only_this_project(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore  # noqa: F811
) -> None:
    _open(db, r2)
    mine = client.post(f"{BASE}/jobs/session-mix", headers=_auth("tok_a"), json={}).json()
    other_project = _jobs.create(
        "mix", meta={"user_id": _jobs.get(mine["job_id"]).meta["user_id"], "project_id": "x"}  # type: ignore[union-attr]
    )
    _jobs.create("mix", meta={"user_id": "someone-else", "project_id": PROJECT})

    listed = client.get(f"{BASE}/jobs", headers=_auth("tok_a"))
    assert listed.status_code == 200, listed.text
    assert [j["job_id"] for j in listed.json()] == [mine["job_id"]]
    assert other_project.job_id not in listed.text

    _jobs.update(mine["job_id"], status=JobStatus.COMPLETED)
    assert client.get(f"{BASE}/jobs?active=1", headers=_auth("tok_a")).json() == []


def test_job_status_has_no_session_id(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore  # noqa: F811
) -> None:
    session = _open(db, r2)
    job_id = client.post(f"{BASE}/jobs/session-mix", headers=_auth("tok_a"), json={}).json()[
        "job_id"
    ]

    resp = client.get(f"{BASE}/jobs/{job_id}", headers=_auth("tok_a"))

    assert resp.status_code == 200, resp.text
    assert resp.json()["job_id"] == job_id
    assert "session_id" not in set(_walk_keys(resp.json()))
    assert session.session_id not in resp.text


def test_job_of_another_project_or_owner_is_404(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore  # noqa: F811
) -> None:
    _open(db, r2)
    foreign = _jobs.create("mix", meta={"user_id": "someone-else", "project_id": PROJECT})
    unstamped = _jobs.create("mix")

    for job in (foreign, unstamped):
        resp = client.get(f"{BASE}/jobs/{job.job_id}", headers=_auth("tok_a"))
        assert resp.status_code == 404, resp.text


def test_foreign_project_is_404_on_every_route(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore, admin: None  # noqa: F811
) -> None:
    _open(db, r2)
    for route in SUBMIT_ROUTES:
        resp = client.post(route, headers=_auth("tok_b"), json={})
        assert resp.status_code == 404, (route, resp.text)
    assert client.get(f"{BASE}/jobs", headers=_auth("tok_b")).status_code == 404
    chat = client.post(f"{BASE}/agent/chat", headers=_auth("tok_b"), json={"message": "hola"})
    assert chat.status_code == 404
    assert _jobs._jobs == {}


def test_chat_by_project_uses_the_project_session(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch, admin: None  # noqa: F811
) -> None:
    session = _open(db, r2)
    seen: list[str] = []

    def _chat(request: Any, _ctx: Any) -> dict[str, Any]:
        seen.append(request.session_id)
        return {"reply": "ok", "escalation": None}

    monkeypatch.setattr(project_jobs_api, "chat_with_brik", _chat)

    resp = client.post(f"{BASE}/agent/chat", headers=_auth("tok_a"), json={"message": "hola"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["reply"] == "ok"
    assert seen == [session.session_id]


def test_agent_result_names_no_session_and_no_local_path(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore, admin: None  # noqa: F811
) -> None:
    """An agent job's result (Bloque 3B S5): no session id, no disk path, at any depth."""
    session = _open(db, r2)
    sid = session.session_id
    stems_dir = f"/app/outputs/{sid}/stems"
    record = _jobs.create(
        "agent",
        session_id=sid,
        meta={"user_id": session.owner_id, "project_id": PROJECT},
    )
    _jobs.update(
        record.job_id,
        status=JobStatus.COMPLETED,
        result={
            "session_id": sid,
            "diagnosis": "ok",
            "audio": {
                "mix": {"local_path": f"/app/outputs/{sid}/mix.wav", "url": None},
                "master": {"url": f"https://r2.test/{sid}/master.wav"},
            },
            "tools_executed": [
                {
                    "tool": "trigger_stem_separation",
                    "payload": {"stems": {"vocals": f"{stems_dir}/vocals.wav"}, "stems_dir": stems_dir},
                }
            ],
        },
    )

    resp = client.get(f"{BASE}/jobs/{record.job_id}", headers=_auth("tok_a"))

    assert resp.status_code == 200, resp.text
    assert "session_id" not in set(_walk_keys(resp.json()))
    assert f"/app/outputs/{sid}" not in resp.text
    assert "local_path" not in resp.text and "stems_dir" not in resp.text
    assert resp.json()["result"]["diagnosis"] == "ok"
    assert resp.json()["result"]["audio"]["master"]["url"] == f"https://r2.test/{sid}/master.wav"


def test_project_job_names_no_storage_key(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore, admin: None  # noqa: F811
) -> None:
    """Bloque 3B F8: a project job's result carries no storage key, at any depth."""
    session = _open(db, r2)
    key = f"scope/projects/{PROJECT}/mix/m-1.wav"
    record = _jobs.create(
        "agent",
        session_id=session.session_id,
        meta={"user_id": session.owner_id, "project_id": PROJECT},
    )
    _jobs.update(
        record.job_id,
        status=JobStatus.COMPLETED,
        result={
            "r2_key": key,
            "audio": {"mix": {"r2_key": key, "url": "https://r2.test/signed-mix"}},
            "change_report": {"r2_key": key, "url": None},
            "master_r2_key": key,
        },
    )

    resp = client.get(f"{BASE}/jobs/{record.job_id}", headers=_auth("tok_a"))

    assert resp.status_code == 200, resp.text
    assert "r2_key" not in resp.text
    # The key is never a field of its own; a signed URL carries it in its path.
    assert key not in [v for _k, v in _walk_items(resp.json())]
    assert resp.json()["result"]["audio"]["mix"]["url"].startswith("https://")


# ── role gating (S2): agent routes are for admins, mix stays open ──────────

AGENT_ROUTES = [
    (f"{BASE}/jobs/agent", {}),
    (f"{BASE}/jobs/agent/analyze", None),
    (f"{BASE}/agent/chat", {"message": "hola"}),
]


@pytest.mark.parametrize(("route", "body"), AGENT_ROUTES)
def test_a_common_user_gets_admin_required_on_agent_routes(
    route: str, body: Any, db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore, common_user: None  # noqa: F811
) -> None:
    _open(db, r2)

    resp = client.post(route, headers=_auth("tok_a"), json=body)

    assert (resp.status_code, resp.json()) == (403, ADMIN_REQUIRED)
    assert _jobs._jobs == {}


@pytest.mark.parametrize("kind", ["agent", "agent_analyze"])
def test_a_common_user_cannot_poll_an_agent_job(
    kind: str, db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore, common_user: None  # noqa: F811
) -> None:
    session = _open(db, r2)
    record = _jobs.create(
        kind, session_id=session.session_id, meta={"user_id": session.owner_id, "project_id": PROJECT}
    )

    resp = client.get(f"{BASE}/jobs/{record.job_id}", headers=_auth("tok_a"))

    assert (resp.status_code, resp.json()) == (403, ADMIN_REQUIRED)


def test_a_common_user_still_submits_and_polls_the_mix(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore, common_user: None  # noqa: F811
) -> None:
    _open(db, r2)
    submitted = client.post(f"{BASE}/jobs/session-mix", headers=_auth("tok_a"), json={})
    assert submitted.status_code == 202, submitted.text

    resp = client.get(f"{BASE}/jobs/{submitted.json()['job_id']}", headers=_auth("tok_a"))

    assert resp.status_code == 200, resp.text
    assert resp.json()["kind"] == "mix"
