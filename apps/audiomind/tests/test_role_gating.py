"""Role gating (S2, S3): AI features and audio downloads are for admins only.

A common user uploads, gets the analysis and the diagnosis, masters and
listens. Every AI route and every download-only route answers 403
``admin_required`` to a signed-in non-admin; an admin keeps today's answer.
Playback routes and mix polling stay open to every owner.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from audiomind.api import ab_review, admin_gate
from audiomind.api.auth import UserContext, get_user_context
from audiomind.config import settings
from audiomind.main import app
from audiomind.services import job_store as job_store_mod
from audiomind.services import supabase_client
from audiomind.services.job_store import InMemoryJobStore

client = TestClient(app)

PID = "11111111-1111-4111-8111-111111111111"
SID = str(uuid.UUID(int=7))
JOB = str(uuid.UUID(int=9))
REC = "rec-1"
ASSET = "22222222-2222-4222-8222-222222222222"
AUTH = {"Authorization": "Bearer tok"}

ADMIN_REQUIRED = {
    "detail": {"code": "admin_required", "message": admin_gate.ADMIN_REQUIRED_MESSAGE}
}

#: Every route that only an admin reaches, as ``"METHOD /template"``.
GATED_ROUTES = {
    # S2: Brik IA recommendation (``GET /api/brik/features`` stays open).
    "POST /api/projects/{project_id}/brik/recommendation",
    "GET /api/projects/{project_id}/brik/recommendation",
    "PATCH /api/projects/{project_id}/brik/recommendation/{record_id}",
    "POST /api/projects/{project_id}/brik/recommendation/{record_id}/checkpoint",
    "POST /api/projects/{project_id}/brik/recommendation/{record_id}/undo",
    # S2: agent chat and RAG search.
    "POST /api/agent/chat",
    "POST /api/agent/rag/search",
    # S2: agent jobs by session.
    "POST /api/jobs/agent/{session_id}",
    "POST /api/jobs/agent/{session_id}/analyze",
    "GET /api/jobs/agent/{job_id}",
    "GET /api/jobs/agent/{job_id}/events",
    # S2: agent routes by project.
    "POST /api/projects/{project_id}/jobs/agent",
    "POST /api/projects/{project_id}/jobs/agent/analyze",
    "POST /api/projects/{project_id}/agent/chat",
    # S3: download-only routes.
    "GET /api/session/{session_id}/download/{format}",
    "GET /api/session/{session_id}/download-url/wav",
    "GET /api/session/{session_id}/raw",
    "GET /api/session/{session_id}/raw-mastered",
    "GET /api/projects/{project_id}/dsp/download/{fmt}",
    "GET /api/projects/{project_id}/download-url/wav",
    "GET /api/projects/{project_id}/album/download/{asset_id}/{fmt}",
    "GET /api/projects/{project_id}/media/download",
    "GET /api/projects/{project_id}/assets/{asset_id}/download",
    "GET /api/library/masters/download",
}

#: One concrete request per gated route: ``(key, method, path, json body)``.
REQUESTS: list[tuple[str, str, str, Any]] = [
    ("POST /api/projects/{project_id}/brik/recommendation", "POST",
     f"/api/projects/{PID}/brik/recommendation", None),
    ("GET /api/projects/{project_id}/brik/recommendation", "GET",
     f"/api/projects/{PID}/brik/recommendation", None),
    ("PATCH /api/projects/{project_id}/brik/recommendation/{record_id}", "PATCH",
     f"/api/projects/{PID}/brik/recommendation/{REC}", {"decision": "approved"}),
    ("POST /api/projects/{project_id}/brik/recommendation/{record_id}/checkpoint", "POST",
     f"/api/projects/{PID}/brik/recommendation/{REC}/checkpoint", None),
    ("POST /api/projects/{project_id}/brik/recommendation/{record_id}/undo", "POST",
     f"/api/projects/{PID}/brik/recommendation/{REC}/undo", None),
    ("POST /api/agent/chat", "POST", "/api/agent/chat", {"session_id": SID, "message": "hola"}),
    ("POST /api/agent/rag/search", "POST", "/api/agent/rag/search",
     {"query": "compresion de voces", "mode": "bm25"}),
    ("POST /api/jobs/agent/{session_id}", "POST", f"/api/jobs/agent/{SID}", {}),
    ("POST /api/jobs/agent/{session_id}/analyze", "POST", f"/api/jobs/agent/{SID}/analyze", None),
    ("GET /api/jobs/agent/{job_id}", "GET", f"/api/jobs/agent/{JOB}", None),
    ("GET /api/jobs/agent/{job_id}/events", "GET", f"/api/jobs/agent/{JOB}/events", None),
    ("POST /api/projects/{project_id}/jobs/agent", "POST", f"/api/projects/{PID}/jobs/agent", {}),
    ("POST /api/projects/{project_id}/jobs/agent/analyze", "POST",
     f"/api/projects/{PID}/jobs/agent/analyze", None),
    ("POST /api/projects/{project_id}/agent/chat", "POST",
     f"/api/projects/{PID}/agent/chat", {"message": "hola"}),
    ("GET /api/session/{session_id}/download/{format}", "GET", f"/api/session/{SID}/download/wav", None),
    ("GET /api/session/{session_id}/download-url/wav", "GET", f"/api/session/{SID}/download-url/wav", None),
    ("GET /api/session/{session_id}/raw", "GET", f"/api/session/{SID}/raw", None),
    ("GET /api/session/{session_id}/raw-mastered", "GET", f"/api/session/{SID}/raw-mastered", None),
    ("GET /api/projects/{project_id}/dsp/download/{fmt}", "GET",
     f"/api/projects/{PID}/dsp/download/wav", None),
    ("GET /api/projects/{project_id}/download-url/wav", "GET",
     f"/api/projects/{PID}/download-url/wav", None),
    ("GET /api/projects/{project_id}/album/download/{asset_id}/{fmt}", "GET",
     f"/api/projects/{PID}/album/download/{ASSET}/wav", None),
    ("GET /api/projects/{project_id}/media/download", "GET",
     f"/api/projects/{PID}/media/download?kind=original", None),
    ("GET /api/projects/{project_id}/assets/{asset_id}/download", "GET",
     f"/api/projects/{PID}/assets/{ASSET}/download", None),
    ("GET /api/library/masters/download", "GET",
     "/api/library/masters/download?path=u/t/m.wav&filename=m.wav", None),
]

#: Routes that must stay open to every owner (playback, mastering, mix).
OPEN_ROUTES = {
    "GET /api/brik/features",
    "GET /api/projects/{project_id}/media",
    "GET /api/projects/{project_id}/album/media/{asset_id}",
    "POST /api/projects/{project_id}/masters",
    "GET /api/projects/{project_id}/jobs/{job_id}",
    "POST /api/projects/{project_id}/jobs/session-mix",
    "POST /api/projects/{project_id}/dsp/process",
    "GET /api/session/{session_id}/audio/{audio_type}",
    "GET /api/session/{session_id}/audio/mix",
    "GET /api/session/{session_id}/stem/{stem_name}",
    "GET /api/session/{session_id}/stems-manifest",
    "GET /api/session/{session_id}/metrics",
    "POST /api/session/{session_id}/process",
    "POST /api/session/{session_id}/mix",
    "POST /api/jobs/mix/{session_id}",
    "GET /api/jobs/mix/{job_id}",
}


# ── fixtures ────────────────────────────────────────────────────────────


@pytest.fixture
def as_caller(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Sign in a caller who is (or is not) an admin; Brik IA on, no license."""
    monkeypatch.setattr(settings, "brik_ai_recommend", True)
    monkeypatch.setattr(settings, "license_key", "")

    def use(admin: bool) -> None:
        app.dependency_overrides[get_user_context] = lambda: UserContext(
            user_id="user-x", token="tok"
        )
        app.dependency_overrides[ab_review.caller_is_admin] = lambda: admin

    yield use
    app.dependency_overrides.pop(get_user_context, None)
    app.dependency_overrides.pop(ab_review.caller_is_admin, None)


@pytest.fixture
def jobs(monkeypatch: pytest.MonkeyPatch) -> InMemoryJobStore:
    store = InMemoryJobStore()
    monkeypatch.setattr(job_store_mod, "_store", store)
    return store


def _send(method: str, path: str, body: Any, headers: dict[str, str] | None = None) -> Any:
    return client.request(method, path, json=body, headers=headers or AUTH)


# ── the dependency ──────────────────────────────────────────────────────


def test_an_admin_passes_the_gate() -> None:
    assert admin_gate.require_full_access(admin=True) is None


def test_a_non_admin_is_refused_with_admin_required() -> None:
    with pytest.raises(HTTPException) as exc:
        admin_gate.require_full_access(admin=False)

    assert exc.value.status_code == 403
    assert exc.value.detail == ADMIN_REQUIRED["detail"]


class _Rpc:
    def __init__(self, data: Any) -> None:
        self.data = data

    def execute(self) -> Any:
        return self


class _Auth:
    def get_user(self, token: str) -> Any:
        return SimpleNamespace(user=SimpleNamespace(id="user-x"))


def _client_whose_rpc(answer: Any) -> Any:
    def rpc(name: str) -> _Rpc:
        assert name == "is_admin"
        if isinstance(answer, Exception):
            raise answer
        return _Rpc(answer)

    return SimpleNamespace(auth=_Auth(), rpc=rpc)


@pytest.mark.parametrize(
    "answer", [False, None, RuntimeError("supabase down")], ids=["rpc-false", "rpc-null", "rpc-error"]
)
def test_the_gate_asks_supabase_and_fails_closed(
    monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    fake = _client_whose_rpc(answer)
    monkeypatch.setattr(supabase_client, "get_supabase_client", lambda *_a, **_k: fake)

    response = client.post("/api/agent/chat", json={"session_id": SID, "message": "hola"}, headers=AUTH)

    assert (response.status_code, response.json()) == (403, ADMIN_REQUIRED)


def test_the_gate_lets_an_admin_through_on_the_rpc(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _client_whose_rpc(True)
    monkeypatch.setattr(supabase_client, "get_supabase_client", lambda *_a, **_k: fake)

    response = client.post("/api/agent/chat", json={"session_id": SID, "message": "hola"}, headers=AUTH)

    # Past the gate: today's answer for a session that does not exist.
    assert (response.status_code, response.json()) == (404, {"detail": "Session not found"})


# ── which routes are gated ──────────────────────────────────────────────


def _all_routes() -> dict[str, APIRoute]:
    from tests.test_route_ownership_inventory import _flatten

    found: dict[str, APIRoute] = {}
    for path, route in _flatten(list(app.routes)):
        for method in route.methods or ():
            found[f"{method} {path}"] = route
    return found


def _calls(route: APIRoute) -> set[str]:
    names: set[str] = set()
    pending = [route.dependant]
    while pending:
        dependant = pending.pop()
        names.add(getattr(dependant.call, "__name__", ""))
        pending.extend(dependant.dependencies)
    return names


ROUTES = _all_routes()


def test_exactly_the_ai_and_download_routes_carry_the_gate() -> None:
    gated = {key for key, route in ROUTES.items() if "require_full_access" in _calls(route)}

    assert gated == GATED_ROUTES


def test_playback_mastering_and_mix_routes_stay_open() -> None:
    assert sorted(OPEN_ROUTES - set(ROUTES)) == []
    assert sorted(OPEN_ROUTES & GATED_ROUTES) == []
    for key in OPEN_ROUTES:
        assert "caller_is_admin" not in _calls(ROUTES[key]), key


def test_every_gated_route_has_a_request_below() -> None:
    assert {key for key, *_ in REQUESTS} == GATED_ROUTES


# ── behaviour per route ─────────────────────────────────────────────────


@pytest.mark.parametrize(("key", "method", "path", "body"), REQUESTS, ids=[r[0] for r in REQUESTS])
def test_a_non_admin_gets_admin_required(
    key: str, method: str, path: str, body: Any, as_caller: Any, jobs: InMemoryJobStore
) -> None:
    as_caller(False)

    response = _send(method, path, body)

    assert (response.status_code, response.json()) == (403, ADMIN_REQUIRED)


@pytest.mark.parametrize(("key", "method", "path", "body"), REQUESTS, ids=[r[0] for r in REQUESTS])
def test_an_anonymous_caller_must_sign_in(
    key: str, method: str, path: str, body: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "brik_ai_recommend", True)

    response = client.request(method, path, json=body)

    assert response.status_code == 401, response.text


_UNKNOWN_SESSION_OR_JOB = [r for r in REQUESTS if "{session_id}" in r[0] or "{job_id}" in r[0]]


@pytest.mark.parametrize(
    ("key", "method", "path", "body"), _UNKNOWN_SESSION_OR_JOB, ids=[r[0] for r in _UNKNOWN_SESSION_OR_JOB]
)
def test_an_admin_gets_todays_answer(
    key: str, method: str, path: str, body: Any, as_caller: Any, jobs: InMemoryJobStore
) -> None:
    """Past the gate the route behaves as before: an unknown id is a 404."""
    as_caller(True)

    response = _send(method, path, body)

    assert response.status_code == 404, response.text


def test_a_feature_flag_that_is_off_still_answers_404_first(
    as_caller: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_caller(False)
    monkeypatch.setattr(settings, "brik_ai_recommend", False)

    response = client.get(f"/api/projects/{PID}/brik/recommendation", headers=AUTH)

    assert response.status_code == 404


def test_brik_features_stays_open_to_everyone() -> None:
    assert client.get("/api/brik/features").status_code == 200


def test_a_non_admin_still_polls_a_mix_job(as_caller: Any, jobs: InMemoryJobStore) -> None:
    as_caller(False)
    record = jobs.create("mix", meta={"user_id": "user-x"})

    response = client.get(f"/api/jobs/mix/{record.job_id}", headers=AUTH)

    assert response.status_code == 200, response.text
    assert response.json()["job_id"] == record.job_id
