"""Job reads are private to the job's owner (R1.22f).

Every ``GET /api/jobs/<kind>/{job_id}`` and the agent SSE stream require an
authenticated caller and answer 404 for a job that is not theirs. A job is
owned through ``meta["user_id"]`` (project jobs) or through the owner of its
session (session-scoped mix/agent jobs). A job with neither is unknown and
never readable. The stateless ``POST /api/jobs/master`` no longer exists.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import audiomind.api.upload as upload_mod
from audiomind.main import app
from audiomind.models.audio import SessionData
from audiomind.services import job_store as job_store_mod
from audiomind.services import supabase_client
from audiomind.services.job_store import JobStatus

client = TestClient(app)

#: Brik IA and downloads are admin-only (S2/S3); these tests run as an admin.
pytestmark = pytest.mark.usefixtures("as_admin")
USER_A = "owner-a"
USER_B = "owner-b"

#: (kind stored in the job row, GET path template)
_READ_ROUTES = [
    ("master", "/api/jobs/master/{job_id}"),
    ("mix", "/api/jobs/mix/{job_id}"),
    ("separate", "/api/jobs/separate/{job_id}"),
    ("agent", "/api/jobs/agent/{job_id}"),
    ("agent", "/api/jobs/agent/{job_id}/events"),
]


class _FakeAuth:
    def get_user(self, token: str) -> Any:
        user_id = {"tok-a": USER_A, "tok-b": USER_B}.get(token)
        if user_id is None:
            raise RuntimeError("invalid JWT")
        return SimpleNamespace(user=SimpleNamespace(id=user_id))


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch):
    """Two real users, an isolated job store and an isolated session pool."""
    fake = SimpleNamespace(auth=_FakeAuth())
    monkeypatch.setattr(supabase_client, "get_supabase_client", lambda *_a, **_k: fake)
    store = job_store_mod.InMemoryJobStore()
    previous = job_store_mod.get_job_store()
    job_store_mod.set_job_store(store)
    snapshot = dict(upload_mod.sessions)
    upload_mod.sessions.clear()
    yield store
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)
    job_store_mod.set_job_store(previous)


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _session(owner_id: str | None) -> str:
    session_id = str(uuid.uuid4())
    upload_mod.sessions[session_id] = SessionData(session_id=session_id, owner_id=owner_id)
    return session_id


def _terminal(store: Any, kind: str, **create: Any) -> str:
    """A finished job, so the SSE stream closes after one snapshot."""
    record = store.create(kind, **create)
    store.update(record.job_id, status=JobStatus.COMPLETED, progress=100)
    return record.job_id


def _project_job(store: Any, kind: str, owner: str) -> str:
    return _terminal(store, kind, meta={"user_id": owner, "project_id": "p1"})


def _session_job(store: Any, kind: str, owner: str | None) -> str:
    return _terminal(store, kind, session_id=_session(owner))


# ── The stateless submit is gone ──────────────────────────────────────────


@pytest.mark.parametrize("token", [None, "tok-a"])
def test_post_jobs_master_is_removed(env: Any, token: str | None) -> None:
    response = client.post(
        "/api/jobs/master",
        json={
            "track_id": str(uuid.uuid4()),
            "user_id": USER_B,
            "input_storage_path": f"{USER_B}/track/original.wav",
            "input_audio_url": "https://attacker.example/x.wav",
            "is_async": False,
        },
        headers=_headers(token) if token else {},
    )

    assert response.status_code in (404, 405), response.text
    # Nothing was registered or queued on the attacker's behalf.
    assert env._jobs == {}


# ── Authentication is mandatory ───────────────────────────────────────────


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_job_read_without_token_is_401(env: Any, kind: str, path: str) -> None:
    job_id = _project_job(env, kind, USER_A)

    response = client.get(path.format(job_id=job_id))

    assert response.status_code == 401, response.text


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_job_read_with_invalid_token_is_401(env: Any, kind: str, path: str) -> None:
    job_id = _project_job(env, kind, USER_A)

    response = client.get(path.format(job_id=job_id), headers=_headers("expired"))

    assert response.status_code == 401, response.text


# ── Ownership through meta["user_id"] (project jobs) ──────────────────────


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_owner_reads_their_project_job(env: Any, kind: str, path: str) -> None:
    job_id = _project_job(env, kind, USER_A)

    response = client.get(path.format(job_id=job_id), headers=_headers("tok-a"))

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_another_users_project_job_is_404(env: Any, kind: str, path: str) -> None:
    job_id = _project_job(env, kind, USER_A)

    response = client.get(path.format(job_id=job_id), headers=_headers("tok-b"))

    assert response.status_code == 404, response.text


# ── Ownership through the job's session (session-scoped jobs) ─────────────


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_session_owner_reads_the_job(env: Any, kind: str, path: str) -> None:
    job_id = _session_job(env, kind, USER_A)

    response = client.get(path.format(job_id=job_id), headers=_headers("tok-a"))

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_another_users_session_job_is_404(env: Any, kind: str, path: str) -> None:
    job_id = _session_job(env, kind, USER_A)

    response = client.get(path.format(job_id=job_id), headers=_headers("tok-b"))

    assert response.status_code == 404, response.text


# ── Unknown ownership is denied, never guessed ────────────────────────────


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_job_on_an_anonymous_session_is_404(env: Any, kind: str, path: str) -> None:
    job_id = _session_job(env, kind, None)

    response = client.get(path.format(job_id=job_id), headers=_headers("tok-a"))

    assert response.status_code == 404, response.text


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_job_without_any_owner_is_404(env: Any, kind: str, path: str) -> None:
    # The removed stateless submit wrote rows like this: only a track id.
    job_id = _terminal(env, kind, meta={"track_id": "t1"})

    response = client.get(path.format(job_id=job_id), headers=_headers("tok-a"))

    assert response.status_code == 404, response.text


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_job_whose_session_is_gone_is_404(env: Any, kind: str, path: str) -> None:
    job_id = _terminal(env, kind, session_id=str(uuid.uuid4()))

    response = client.get(path.format(job_id=job_id), headers=_headers("tok-a"))

    assert response.status_code == 404, response.text


@pytest.mark.parametrize(("kind", "path"), _READ_ROUTES)
def test_unknown_job_is_404(env: Any, kind: str, path: str) -> None:
    response = client.get(path.format(job_id="nope_123"), headers=_headers("tok-a"))

    assert response.status_code == 404, response.text
