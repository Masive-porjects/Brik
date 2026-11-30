"""A/B ownership matrix for every session- and job-scoped route.

``session_id`` and ``job_id`` are identifiers, not credentials. For each route
the matrix checks five callers (D2):

* user A on A's resource            -> reaches the handler
* user B on A's resource            -> 404, nothing touched
* anonymous on A's resource         -> 404, nothing touched
* anonymous on a legacy unowned read/playback route -> reaches the handler
* anonymous on a legacy unowned mutation route      -> 404 (not allowlisted)
* user A on a legacy unowned one    -> 404 (no automatic claim)

"Reaches the handler" means the answer is not the ownership 404; the
handler may still refuse for its own reasons (no audio, unknown preset...).
Sessions carry no audio, so an allowed call never runs DSP.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import audiomind.api.agent as agent_mod
import audiomind.api.mastering as mastering_mod
import audiomind.api.upload as upload_mod
from audiomind.api.ownership import ANONYMOUS_OPERATION_DENIED
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import SessionData
from audiomind.services import job_store as job_store_mod
from audiomind.services import supabase_client
from audiomind.services.job_store import AuthorityToken, InMemoryJobStore, JobStatus

client = TestClient(app)

USER_A = "user-a"
USER_B = "user-b"
A = {"Authorization": "Bearer tok-a"}
B = {"Authorization": "Bearer tok-b"}
ANON: dict[str, str] = {}

SESSION_NOT_FOUND = "Session not found"


class _FakeAuth:
    def get_user(self, token: str) -> Any:
        user_id = {"tok-a": USER_A, "tok-b": USER_B}.get(token)
        if user_id is None:
            raise RuntimeError("invalid JWT")
        return SimpleNamespace(user=SimpleNamespace(id=user_id))


@pytest.fixture
def auth(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    fake = SimpleNamespace(auth=_FakeAuth())
    monkeypatch.setattr(supabase_client, "get_supabase_client", lambda *_a, **_k: fake)
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    store = InMemoryJobStore()
    monkeypatch.setattr(job_store_mod, "_store", store)
    snapshot = dict(upload_mod.sessions)
    upload_mod.sessions.clear()
    yield store
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


def _session(owner_id: str | None) -> str:
    session_id = str(uuid.uuid4())
    upload_mod.sessions[session_id] = SessionData(session_id=session_id, owner_id=owner_id)
    return session_id


#: (method, path template, request kwargs) for every ``{session_id}`` route.
SESSION_ROUTES: list[tuple[str, str, dict[str, Any]]] = [
    ("get", "/api/session/{sid}", {}),
    # mastering
    ("post", "/api/session/{sid}/process", {"json": {}}),
    ("post", "/api/session/{sid}/prerender", {}),
    ("get", "/api/session/{sid}/prerender/status", {}),
    ("get", "/api/session/{sid}/prerender/universal", {}),
    ("post", "/api/session/{sid}/reference/universal", {}),
    ("post", "/api/session/{sid}/reset", {}),
    ("get", "/api/session/{sid}/audio/reference/universal", {}),
    (
        "post",
        "/api/session/{sid}/reference-file",
        {"files": {"file": ("ref.txt", b"not audio", "text/plain")}},
    ),
    ("post", "/api/session/{sid}/compare-reference", {}),
    ("get", "/api/session/{sid}/audio/reference-file", {}),
    ("get", "/api/session/{sid}/audio/original", {}),
    ("get", "/api/session/{sid}/audio/mastered", {}),
    ("get", "/api/session/{sid}/metrics", {}),
    ("get", "/api/session/{sid}/raw", {}),
    ("get", "/api/session/{sid}/raw-mastered", {}),
    ("get", "/api/session/{sid}/download/wav", {}),
    # splitter
    ("post", "/api/session/{sid}/split", {}),
    ("get", "/api/session/{sid}/stems", {}),
    ("get", "/api/session/{sid}/stems-manifest", {}),
    ("get", "/api/session/{sid}/stem/vocals", {}),
    # music info
    ("get", "/api/session/{sid}/music-info", {}),
    # mix
    ("post", "/api/session/{sid}/mix", {}),
    ("get", "/api/session/{sid}/audio/mix", {}),
    ("post", "/api/session/{sid}/mix/preview", {}),
    ("get", "/api/session/{sid}/mix/preview/audio", {}),
    ("get", "/api/session/{sid}/mix/preview/original", {}),
    # async job submits
    ("post", "/api/jobs/mix/{sid}", {}),
    ("post", "/api/jobs/agent/{sid}", {}),
    ("post", "/api/jobs/agent/{sid}/analyze", {}),
]

#: Routes whose ownership 404 keeps a historic, route-specific detail.
_DETAIL_OVERRIDES = {
    "/api/session/{sid}/audio/mix": "Mix not found for this session",
}

#: Anonymous legacy sessions remain readable, but only the explicit
#: ``ANONYMOUS_OWNERLESS_MUTATIONS`` allowlist may write to them.
MUTATION_ROUTES = {
    (method, template) for method, template, _ in SESSION_ROUTES if method == "post"
}

DENIED = [
    pytest.param(USER_A, B, id="B-on-A"),
    pytest.param(USER_A, ANON, id="anon-on-A"),
    pytest.param(None, A, id="A-on-legacy"),
]
ALLOWED = [
    pytest.param(USER_A, A, id="A-on-A"),
    pytest.param(None, ANON, id="anon-on-legacy"),
]


def _call(method: str, path: str, headers: dict[str, str], kwargs: dict[str, Any]) -> Any:
    return client.request(method, path, headers=headers, **kwargs)


def _is_ownership_404(resp: Any, template: str) -> bool:
    detail = _DETAIL_OVERRIDES.get(template, SESSION_NOT_FOUND)
    if resp.status_code != 404:
        return False
    try:
        return bool(resp.json().get("detail") == detail)
    except ValueError:
        return False


@pytest.mark.parametrize(("method", "template", "kwargs"), SESSION_ROUTES)
@pytest.mark.parametrize(("owner", "headers"), DENIED)
def test_session_route_denies(
    auth: Any,
    method: str,
    template: str,
    kwargs: dict[str, Any],
    owner: str | None,
    headers: dict[str, str],
) -> None:
    sid = _session(owner)
    before = upload_mod.sessions[sid].model_dump()

    resp = _call(method, template.format(sid=sid), headers, kwargs)

    if headers == ANON:
        assert resp.status_code == 404, resp.text
        assert resp.json().get("detail") in {
            _DETAIL_OVERRIDES.get(template, SESSION_NOT_FOUND),
            ANONYMOUS_OPERATION_DENIED,
        }
    else:
        assert _is_ownership_404(resp, template), (resp.status_code, resp.text)
    # Nothing was mutated and no job was created for the denied caller.
    assert upload_mod.sessions[sid].model_dump() == before
    assert auth._jobs == {}


@pytest.mark.parametrize(("method", "template", "kwargs"), SESSION_ROUTES)
@pytest.mark.parametrize(("owner", "headers"), ALLOWED)
def test_session_route_allows(
    auth: Any,
    method: str,
    template: str,
    kwargs: dict[str, Any],
    owner: str | None,
    headers: dict[str, str],
    tmp_path: Path,
) -> None:
    sid = _session(owner)
    before = upload_mod.sessions[sid].model_dump()
    if template in _DETAIL_OVERRIDES:
        # The handler's own "no mix" 404 shares the ownership detail, so give
        # the owner a mix to tell "reached the handler" apart.
        mix = tmp_path / "mix.wav"
        mix.write_bytes(b"RIFF....WAVE")
        upload_mod.sessions[sid].mix_path = str(mix)

    resp = _call(method, template.format(sid=sid), headers, kwargs)

    if owner is None and headers == ANON and (method, template) in MUTATION_ROUTES:
        assert resp.status_code == 404, resp.text
        assert resp.json()["detail"] == ANONYMOUS_OPERATION_DENIED
        assert upload_mod.sessions[sid].model_dump() == before
        assert auth._jobs == {}
        return

    assert not _is_ownership_404(resp, template), (resp.status_code, resp.text)


def test_missing_and_foreign_sessions_answer_identically(auth: Any) -> None:
    foreign = _session(USER_A)
    for method, template, kwargs in SESSION_ROUTES:
        foreign_resp = _call(method, template.format(sid=foreign), B, kwargs)
        missing_resp = _call(method, template.format(sid=uuid.uuid4()), B, kwargs)
        assert foreign_resp.status_code == missing_resp.status_code == 404, template
        assert foreign_resp.json() == missing_resp.json(), template


def test_foreign_prerendered_master_is_not_served(auth: Any, tmp_path: Path) -> None:
    """The prerender cache is read before any session lookup on the old code."""
    sid = _session(USER_A)
    wav = tmp_path / "master.wav"
    wav.write_bytes(b"RIFF....WAVE")
    mastering_mod._prerender_cache[sid] = {
        "universal": {"status": "completed", "output_path": str(wav)}
    }
    try:
        foreign = client.get(f"/api/session/{sid}/prerender/universal", headers=B)
        status = client.get(f"/api/session/{sid}/prerender/status", headers=B)
        assert _is_ownership_404(foreign, "/api/session/{sid}/prerender/universal")
        assert _is_ownership_404(status, "/api/session/{sid}/prerender/status")
        assert upload_mod.sessions[sid].mastered_path is None
    finally:
        mastering_mod._prerender_cache.pop(sid, None)


# ── Agent chat (session id in the body) ────────────────────────────────


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch, auth: Any) -> dict[str, SessionData]:
    """Chat reads sessions from disk; serve the test pool and stop at the snapshot."""
    pool: dict[str, SessionData] = {}
    monkeypatch.setattr(agent_mod, "load_sessions", lambda: pool)

    def _reached(_sid: str) -> Any:
        raise HTTPException(status_code=418, detail="reached handler")

    monkeypatch.setattr(agent_mod, "_build_session_snapshot", _reached)
    return pool


def _chat_session(pool: dict[str, SessionData], owner: str | None) -> str:
    sid = str(uuid.uuid4())
    pool[sid] = SessionData(session_id=sid, owner_id=owner)
    return sid


@pytest.mark.parametrize(("owner", "headers"), DENIED)
def test_chat_denies(
    chat: dict[str, SessionData], owner: str | None, headers: dict[str, str]
) -> None:
    sid = _chat_session(chat, owner)
    resp = client.post(
        "/api/agent/chat", json={"session_id": sid, "message": "hola"}, headers=headers
    )
    assert resp.status_code == 404, resp.text
    # Either path is non-disclosing: ownership lookup or the anonymous
    # mutation allowlist answers before the handler runs.
    assert resp.json()["detail"] in {
        f"Sesión '{sid}' no encontrada.",
        ANONYMOUS_OPERATION_DENIED,
    }


@pytest.mark.parametrize(("owner", "headers"), ALLOWED)
def test_chat_allows(
    chat: dict[str, SessionData], owner: str | None, headers: dict[str, str]
) -> None:
    sid = _chat_session(chat, owner)
    resp = client.post(
        "/api/agent/chat", json={"session_id": sid, "message": "hola"}, headers=headers
    )
    if owner is None and headers == ANON:
        # Chat writes to the transcript and is not an allowlisted guest write.
        assert resp.status_code == 404, resp.text
        assert resp.json()["detail"] == ANONYMOUS_OPERATION_DENIED
    else:
        assert resp.status_code == 418, resp.text


# ── Job polls ──────────────────────────────────────────────────────────

#: (path template, kind, route-specific not-found detail)
JOB_ROUTES = [
    ("/api/jobs/master/{jid}", "master", "Mastering job '{jid}' not found"),
    ("/api/jobs/mix/{jid}", "mix", "Mix job '{jid}' not found"),
    ("/api/jobs/separate/{jid}", "separate", "Separate job '{jid}' not found"),
    ("/api/jobs/agent/{jid}", "agent", "Agent job '{jid}' not found"),
    ("/api/jobs/agent/{jid}/events", "agent", "Agent job '{jid}' not found"),
]


def _job(store: InMemoryJobStore, kind: str, meta: Any) -> str:
    created = store.create(kind, meta=meta if isinstance(meta, dict) else None)
    assert created.record is not None
    jid = created.record.job_id
    store.update(
        jid, token=AuthorityToken.from_record(created.record), status=JobStatus.COMPLETED
    )
    if not isinstance(meta, dict) and meta is not None:
        # An unreadable meta shape (only a corrupt row can produce it).
        store._jobs[jid] = store._jobs[jid].model_copy(update={"meta": meta})
    return jid


def _owner(owner: str | None) -> dict[str, Any]:
    return {"user_id": owner} if owner else {}


@pytest.mark.parametrize(("template", "kind", "detail"), JOB_ROUTES)
@pytest.mark.parametrize(("owner", "headers"), DENIED)
def test_job_route_denies(
    auth: InMemoryJobStore,
    template: str,
    kind: str,
    detail: str,
    owner: str | None,
    headers: dict[str, str],
) -> None:
    jid = _job(auth, kind, _owner(owner))
    resp = client.get(template.format(jid=jid), headers=headers)
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == detail.format(jid=jid)


@pytest.mark.parametrize(("template", "kind", "detail"), JOB_ROUTES)
@pytest.mark.parametrize(("owner", "headers"), ALLOWED)
def test_job_route_allows(
    auth: InMemoryJobStore,
    template: str,
    kind: str,
    detail: str,
    owner: str | None,
    headers: dict[str, str],
) -> None:
    jid = _job(auth, kind, _owner(owner))
    resp = client.get(template.format(jid=jid), headers=headers)
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize(("template", "kind", "detail"), JOB_ROUTES)
@pytest.mark.parametrize(
    "meta",
    [
        pytest.param({"user_id": ""}, id="empty-owner"),
        pytest.param({"user_id": 7}, id="non-string-owner"),
        pytest.param({"user_id": ["user-a"]}, id="list-owner"),
    ],
)
@pytest.mark.parametrize("headers", [A, ANON], ids=["A", "anon"])
def test_unreadable_job_owner_never_grants_access(
    auth: InMemoryJobStore,
    template: str,
    kind: str,
    detail: str,
    meta: Any,
    headers: dict[str, str],
) -> None:
    jid = _job(auth, kind, meta)
    resp = client.get(template.format(jid=jid), headers=headers)
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == detail.format(jid=jid)
