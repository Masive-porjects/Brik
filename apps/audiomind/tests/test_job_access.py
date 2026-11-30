"""Jobs are bound to their verified owner at creation and polled only by them.

``job_id`` is not a credential. The submit routes write the caller's verified
identity as ``meta.user_id`` in the same ``create`` that makes the row, and
the poll routes answer 404 to anyone else (D2). Anonymous job submission is not
on the guest-operation allowlist, so it fails closed before any row is created.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from job_store_fakes import ConfirmedWriteJobStore

import audiomind.api.jobs as jobs_mod
import audiomind.api.upload as upload_mod
from audiomind.api.ownership import ANONYMOUS_OPERATION_DENIED
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import SessionData
from audiomind.services import job_store as job_store_mod
from audiomind.services import supabase_client

client = TestClient(app)

USER_A = "user-a"
USER_B = "user-b"
A = {"Authorization": "Bearer tok-a"}
B = {"Authorization": "Bearer tok-b"}


class _FakeAuth:
    def get_user(self, token: str) -> Any:
        user_id = {"tok-a": USER_A, "tok-b": USER_B}.get(token)
        if user_id is None:
            raise RuntimeError("invalid JWT")
        return SimpleNamespace(user=SimpleNamespace(id=user_id))


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ConfirmedWriteJobStore:
    fake = SimpleNamespace(auth=_FakeAuth())
    monkeypatch.setattr(supabase_client, "get_supabase_client", lambda *_a, **_k: fake)
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    store = ConfirmedWriteJobStore()
    monkeypatch.setattr(job_store_mod, "_store", store)
    # Dispatch is not under test: never run DSP or an LLM here.
    for name in ("run_mix_job", "run_agent_job", "run_analyze_job"):
        monkeypatch.setattr(jobs_mod, name, lambda *_a, **_k: None)
    monkeypatch.setattr(jobs_mod, "ensure_transport_available", lambda: None)
    snapshot = dict(upload_mod.sessions)
    upload_mod.sessions.clear()
    yield store
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


def _session(owner: str | None, tmp_path: Path) -> str:
    sid = str(uuid.uuid4())
    audio = tmp_path / f"{sid}.wav"
    audio.write_bytes(b"RIFF....WAVE")
    upload_mod.sessions[sid] = SessionData(
        session_id=sid, owner_id=owner, original_path=str(audio)
    )
    return sid


SUBMITS = [
    ("/api/jobs/mix/{sid}", "/api/jobs/mix/{jid}"),
    ("/api/jobs/agent/{sid}", "/api/jobs/agent/{jid}"),
    ("/api/jobs/agent/{sid}/analyze", "/api/jobs/agent/{jid}"),
]


@pytest.mark.parametrize(("submit", "poll"), SUBMITS)
def test_authenticated_submit_binds_the_verified_owner(
    env: ConfirmedWriteJobStore, tmp_path: Path, submit: str, poll: str
) -> None:
    sid = _session(USER_A, tmp_path)

    resp = client.post(submit.format(sid=sid), headers=A)

    assert resp.status_code == 202, resp.text
    jid = resp.json()["job_id"]
    record = env.get(jid)
    assert record is not None
    assert record.meta.get("user_id") == USER_A
    assert client.get(poll.format(jid=jid), headers=A).status_code == 200
    assert client.get(poll.format(jid=jid), headers=B).status_code == 404
    assert client.get(poll.format(jid=jid)).status_code == 404


@pytest.mark.parametrize(("submit", "_poll"), SUBMITS)
def test_anonymous_submit_is_denied(
    env: ConfirmedWriteJobStore, tmp_path: Path, submit: str, _poll: str
) -> None:
    sid = _session(None, tmp_path)

    resp = client.post(submit.format(sid=sid))

    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == ANONYMOUS_OPERATION_DENIED
    assert env._jobs == {}


@pytest.mark.parametrize(("submit", "_poll"), SUBMITS)
def test_foreign_session_submit_creates_no_job(
    env: ConfirmedWriteJobStore, tmp_path: Path, submit: str, _poll: str
) -> None:
    sid = _session(USER_A, tmp_path)

    resp = client.post(submit.format(sid=sid), headers=B)

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Session not found"
    assert env._jobs == {}
    assert upload_mod.sessions[sid].mix_status == "none"


def test_unknown_job_is_404_for_everyone(env: ConfirmedWriteJobStore) -> None:
    for headers in (A, {}):
        resp = client.get("/api/jobs/mix/mix_missing", headers=headers)
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Mix job 'mix_missing' not found"
