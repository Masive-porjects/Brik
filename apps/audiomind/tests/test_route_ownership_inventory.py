"""R1.22e: every route that takes a resource id is owned or explicitly public.

The inventory walks the live app, so a new route that accepts an id (path,
query or body parameter named ``id`` or ending in ``_id``/``_ids``) fails this
file until it is classified:

* ``OWNED``: the route checks the caller against the resource owner. The value
  names the mechanism. ``OWNED_SESSION`` means the ``owned_session``
  dependency and ``OWNED_AUTH_SESSION`` its variant that also requires a
  signed-in caller; both are verified structurally here and exercised by the
  cross A/B test below. ``OWNED_BODY_SESSION`` means the handler calls
  ``session_for`` on a session id carried in the body; the route must resolve
  the caller's identity, and the cross A/B test exercises it too. Any other
  value names the test file that proves ownership.
* ``PUBLIC_ALLOWLIST``: the id does not select user data. The value is the
  reason, and it is mandatory.

There is no third bucket: a route that is neither owned nor public fails.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel

import audiomind.api.upload as upload_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import SessionData
from audiomind.services import supabase_client

client = TestClient(app)

USER_A = "owner-a"
USER_B = "owner-b"

#: The dependency that loads a session and enforces its owner.
OWNED_SESSION = "owned_session"

#: Same check, but a signed-in caller is mandatory (no token -> 401).
OWNED_AUTH_SESSION = "authenticated_owned_session"

#: Mechanisms that are a FastAPI dependency, checked on the route itself.
_DEPENDENCY_MECHANISMS = {OWNED_SESSION, OWNED_AUTH_SESSION}

#: The handler calls ``session_for`` with a session id taken from the body.
OWNED_BODY_SESSION = "session_for"

#: Dependencies that resolve the caller's identity.
_IDENTITY = {"get_optional_user_context", "get_user_context"}

_SONGSTARTER = "tests/test_songstarter_security.py"
_JOBS = "tests/test_job_ownership.py"
_PROJECTS = "tests/test_projects_api.py"
_PROJECT_DSP = "tests/test_project_dsp.py"
_PROJECT_JOBS = "tests/test_project_jobs_api.py"
_PROJECT_PREVIEW = "tests/test_project_preview.py"

#: The dependency that reaches the caller's session of ``{project_id}``.
OWNED_PROJECT_SESSION = "owned_project_session"

#: Project routes that must resolve :data:`OWNED_PROJECT_SESSION`
#: (``GET /dsp`` only reads and finds the session without opening one).
_PROJECT_SESSION_ROUTES = {
    "POST /api/projects/{project_id}/dsp/process",
    "POST /api/projects/{project_id}/dsp/reset",
    "POST /api/projects/{project_id}/dsp/reference/{preset_id}",
    "POST /api/projects/{project_id}/dsp/reference-file",
    "GET /api/projects/{project_id}/dsp/download/{fmt}",
    "GET /api/projects/{project_id}/preview/{audio_type}",
    "POST /api/projects/{project_id}/preview/warm",
    "POST /api/projects/{project_id}/preview/render",
    "GET /api/projects/{project_id}/download-url/wav",
    "PUT /api/projects/{project_id}/genre",
    "POST /api/projects/{project_id}/jobs/session-mix",
    "POST /api/projects/{project_id}/jobs/agent",
    "POST /api/projects/{project_id}/jobs/agent/analyze",
    "POST /api/projects/{project_id}/agent/chat",
}

OWNED: dict[str, str] = {
    "GET /api/session/{session_id}": "tests/test_session_ownership.py",
    "POST /api/album/negotiate": "tests/test_session_ownership.py",
    "POST /api/album/process": "tests/test_session_ownership.py",
    "POST /api/session/{session_id}/beat/generate": _SONGSTARTER,
    "GET /api/session/{session_id}/beat/{beat_id}/audio": _SONGSTARTER,
    "POST /api/beat/save": _SONGSTARTER,
    "GET /api/beat/{beat_id}": _SONGSTARTER,
    "GET /api/beat/{beat_id}/audio": "tests/test_my_beats.py",
    "DELETE /api/beat/{beat_id}": _SONGSTARTER,
    "GET /api/jobs/master/{job_id}": _JOBS,
    "GET /api/jobs/mix/{job_id}": _JOBS,
    "GET /api/jobs/separate/{job_id}": _JOBS,
    "GET /api/jobs/agent/{job_id}": _JOBS,
    "GET /api/jobs/agent/{job_id}/events": _JOBS,
    "GET /api/projects/{project_id}": _PROJECTS,
    "DELETE /api/projects/{project_id}": "tests/test_project_soft_delete.py",
    "POST /api/projects/{project_id}/assets/from-beat": "tests/test_my_beats.py",
    "GET /api/projects/{project_id}/assets": _PROJECTS,
    "POST /api/projects/{project_id}/assets/presign": _PROJECTS,
    "PATCH /api/projects/{project_id}/assets/{asset_id}": _PROJECTS,
    "GET /api/projects/{project_id}/assets/{asset_id}/download": _PROJECTS,
    "GET /api/projects/{project_id}/document": "tests/test_project_documents.py",
    "PUT /api/projects/{project_id}/document": "tests/test_project_documents.py",
    "DELETE /api/projects/{project_id}/document": "tests/test_project_documents.py",
    "POST /api/projects/{project_id}/jobs/master": "tests/test_project_jobs.py",
    "POST /api/projects/{project_id}/jobs/mix": "tests/test_project_jobs.py",
    "POST /api/projects/{project_id}/session": "tests/test_project_sessions.py",
    "GET /api/projects/{project_id}/media": "tests/test_project_media.py",
    "GET /api/projects/{project_id}/media/download": "tests/test_project_media.py",
    "POST /api/projects/{project_id}/masters": "tests/test_project_masters.py",
    "GET /api/projects/{project_id}/dsp": _PROJECT_DSP,
    "PUT /api/projects/{project_id}/genre": "tests/test_project_genre.py",
    "POST /api/projects/{project_id}/jobs/session-mix": _PROJECT_JOBS,
    "POST /api/projects/{project_id}/jobs/agent": _PROJECT_JOBS,
    "POST /api/projects/{project_id}/jobs/agent/analyze": _PROJECT_JOBS,
    "GET /api/projects/{project_id}/jobs": _PROJECT_JOBS,
    "GET /api/projects/{project_id}/jobs/{job_id}": _PROJECT_JOBS,
    "POST /api/projects/{project_id}/agent/chat": _PROJECT_JOBS,
    "POST /api/projects/{project_id}/brik/recommendation": "tests/test_brik_ai_api.py",
    "GET /api/projects/{project_id}/brik/recommendation": "tests/test_brik_ai_api.py",
    "PATCH /api/projects/{project_id}/brik/recommendation/{record_id}": "tests/test_brik_ai_api.py",
    "POST /api/projects/{project_id}/brik/recommendation/{record_id}/checkpoint": "tests/test_brik_undo.py",
    "POST /api/projects/{project_id}/brik/recommendation/{record_id}/undo": "tests/test_brik_undo.py",
    "POST /api/projects/{project_id}/album/negotiate": "tests/test_project_album.py",
    "POST /api/projects/{project_id}/album/process": "tests/test_project_album.py",
    "GET /api/projects/{project_id}/album/download/{asset_id}/{fmt}": "tests/test_project_album.py",
    "GET /api/projects/{project_id}/album/media/{asset_id}": "tests/test_project_album_mix.py",
    # The caller's own token reads the track through RLS (foreign id -> 404).
    "DELETE /api/library/tracks/{track_id}": "tests/test_library_delete.py",
    "POST /api/projects/{project_id}/split": "tests/test_project_stems.py",
    "GET /api/projects/{project_id}/stems": "tests/test_project_stems.py",
    "POST /api/projects/{project_id}/dsp/process": _PROJECT_DSP,
    "POST /api/projects/{project_id}/dsp/reset": _PROJECT_DSP,
    "POST /api/projects/{project_id}/dsp/reference/{preset_id}": _PROJECT_DSP,
    "POST /api/projects/{project_id}/dsp/reference-file": _PROJECT_DSP,
    "GET /api/projects/{project_id}/dsp/download/{fmt}": _PROJECT_DSP,
    "GET /api/projects/{project_id}/preview/{audio_type}": _PROJECT_PREVIEW,
    "POST /api/projects/{project_id}/preview/warm": _PROJECT_PREVIEW,
    "POST /api/projects/{project_id}/preview/render": _PROJECT_PREVIEW,
    "GET /api/projects/{project_id}/download-url/wav": _PROJECT_PREVIEW,
    "POST /api/projects/{project_id}/separate": _PROJECTS,
    "GET /api/projects/{project_id}/state": _PROJECTS,
    "PATCH /api/projects/{project_id}/state": _PROJECTS,
    "POST /api/session/{session_id}/process": OWNED_SESSION,
    "POST /api/session/{session_id}/prerender": OWNED_SESSION,
    "GET /api/session/{session_id}/prerender/status": OWNED_SESSION,
    "GET /api/session/{session_id}/prerender/{preset_id}": OWNED_SESSION,
    "POST /api/session/{session_id}/reference/{preset_id}": OWNED_SESSION,
    "POST /api/session/{session_id}/reset": OWNED_SESSION,
    "GET /api/session/{session_id}/audio/reference/{preset_id}": OWNED_SESSION,
    "POST /api/session/{session_id}/reference-file": OWNED_SESSION,
    "POST /api/session/{session_id}/compare-reference": OWNED_SESSION,
    "GET /api/session/{session_id}/audio/reference-file": OWNED_SESSION,
    "GET /api/session/{session_id}/audio/{audio_type}": OWNED_SESSION,
    "GET /api/session/{session_id}/preview/{audio_type}": OWNED_SESSION,
    "POST /api/session/{session_id}/preview/warm": OWNED_SESSION,
    "POST /api/session/{session_id}/preview/render": OWNED_SESSION,
    "GET /api/session/{session_id}/download-url/wav": OWNED_SESSION,
    "GET /api/session/{session_id}/metrics": OWNED_SESSION,
    "GET /api/session/{session_id}/raw": OWNED_SESSION,
    "GET /api/session/{session_id}/raw-mastered": OWNED_SESSION,
    "GET /api/session/{session_id}/download/{format}": OWNED_SESSION,
    "POST /api/session/{session_id}/mix": OWNED_SESSION,
    "GET /api/session/{session_id}/audio/mix": OWNED_SESSION,
    "POST /api/session/{session_id}/split": OWNED_SESSION,
    "GET /api/session/{session_id}/stems": OWNED_SESSION,
    "GET /api/session/{session_id}/stems-manifest": OWNED_SESSION,
    "GET /api/session/{session_id}/stem/{stem_name}": OWNED_SESSION,
    "POST /api/agent/chat": OWNED_BODY_SESSION,
    "POST /api/jobs/mix/{session_id}": OWNED_AUTH_SESSION,
    "POST /api/jobs/agent/{session_id}": OWNED_AUTH_SESSION,
    "POST /api/jobs/agent/{session_id}/analyze": OWNED_AUTH_SESSION,
}

PUBLIC_ALLOWLIST: dict[str, str] = {
    "POST /api/agent/rag/search": (
        "book_ids select books of the shared, curated Knowledge Core "
        "(intelligence/rag); no user data is addressed by id. Admins only "
        "(require_full_access), like every AI route."
    ),
}

# ── route walking ───────────────────────────────────────────────────────


def _is_id(name: str) -> bool:
    return name == "id" or name.endswith("_id") or name.endswith("_ids")


def _flatten(routes: list[Any], prefix: str = "") -> Iterator[tuple[str, APIRoute]]:
    """Yield ``(full_path, route)``; FastAPI 0.143 keeps included routers nested."""
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from _flatten(
                included.routes, prefix + route.include_context.prefix
            )
        elif isinstance(route, APIRoute):
            yield prefix + route.path, route


def _walk(dependant: Dependant, ids: set[str], calls: set[str]) -> None:
    calls.add(getattr(dependant.call, "__name__", ""))
    for field in (*dependant.path_params, *dependant.query_params):
        if _is_id(field.name):
            ids.add(field.name)
    for field in dependant.body_params:
        annotation = field.field_info.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            ids.update(name for name in annotation.model_fields if _is_id(name))
        elif _is_id(field.name):
            ids.add(field.name)
    for sub in dependant.dependencies:
        _walk(sub, ids, calls)


def _id_routes() -> dict[str, set[str]]:
    """``"METHOD /path"`` -> names of the dependencies it resolves."""
    found: dict[str, set[str]] = {}
    for path, route in _flatten(list(app.routes)):
        ids: set[str] = set()
        calls: set[str] = set()
        _walk(route.dependant, ids, calls)
        if ids:
            for method in route.methods or ():
                found[f"{method} {path}"] = calls
    return found


ID_ROUTES = _id_routes()


# ── inventory ───────────────────────────────────────────────────────────


def test_every_id_route_is_classified() -> None:
    classified = set(OWNED) | set(PUBLIC_ALLOWLIST)
    assert sorted(set(ID_ROUTES) - classified) == []


def test_no_route_is_classified_twice() -> None:
    assert set(OWNED) & set(PUBLIC_ALLOWLIST) == set()


def test_no_stale_entries() -> None:
    classified = set(OWNED) | set(PUBLIC_ALLOWLIST)
    assert sorted(classified - set(ID_ROUTES)) == []


def test_every_public_route_has_a_reason() -> None:
    assert all(reason.strip() for reason in PUBLIC_ALLOWLIST.values())


def test_owned_evidence_files_exist() -> None:
    root = Path(__file__).resolve().parents[1]
    files = set(OWNED.values()) - _DEPENDENCY_MECHANISMS - {OWNED_BODY_SESSION}
    assert sorted(f for f in files if not (root / f).is_file()) == []


def test_owned_session_routes_resolve_the_dependency() -> None:
    missing = [
        key
        for key, mechanism in OWNED.items()
        if mechanism in _DEPENDENCY_MECHANISMS and mechanism not in ID_ROUTES[key]
    ]
    assert missing == []


def test_project_session_routes_resolve_the_dependency() -> None:
    missing = [
        key
        for key in sorted(_PROJECT_SESSION_ROUTES)
        if OWNED_PROJECT_SESSION not in ID_ROUTES.get(key, set())
    ]
    assert missing == []


def test_body_session_routes_resolve_the_caller() -> None:
    missing = [
        key
        for key, mechanism in OWNED.items()
        if mechanism == OWNED_BODY_SESSION and not (_IDENTITY & ID_ROUTES[key])
    ]
    assert missing == []


# ── cross A/B ───────────────────────────────────────────────────────────

#: Placeholder values for path parameters that are not the session id.
_PATH_FILL = {
    "preset_id": "universal",
    "audio_type": "original",
    "format": "wav",
    "stem_name": "vocals",
}


#: Request bodies for routes that take the session id in the body.
_BODIES: dict[str, Any] = {
    "POST /api/agent/chat": lambda sid: {"session_id": sid, "message": "hola"},
}


def _session_scoped(key: str) -> bool:
    return "{session_id}" in key or key in _BODIES


class _FakeAuth:
    def get_user(self, token: str) -> Any:
        user_id = {"tok-a": USER_A, "tok-b": USER_B}.get(token)
        if user_id is None:
            raise RuntimeError("invalid JWT")
        return SimpleNamespace(user=SimpleNamespace(id=user_id))


def _is_admin_rpc(name: str) -> Any:
    """Both users are admins, so the AI and download gates let them through and
    ownership alone decides who reaches the session (tests/test_role_gating.py
    covers the gate itself)."""
    assert name == "is_admin"
    return SimpleNamespace(execute=lambda: SimpleNamespace(data=True))


@pytest.fixture
def owned_by_a(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A session owned by user A, with two real users and no license gate."""
    fake = SimpleNamespace(auth=_FakeAuth(), rpc=_is_admin_rpc)
    monkeypatch.setattr(
        supabase_client, "get_supabase_client", lambda *_a, **_k: fake
    )
    monkeypatch.setattr(settings, "license_key", "")
    snapshot = dict(upload_mod.sessions)
    upload_mod.sessions.clear()
    session_id = str(uuid.uuid4())
    upload_mod.sessions[session_id] = SessionData(
        session_id=session_id, owner_id=USER_A
    )
    yield session_id
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


def _call(key: str, session_id: str, token: str | None) -> tuple[int, Any]:
    method, template = key.split(" ", 1)
    path = template.replace("{session_id}", session_id)
    for name, value in _PATH_FILL.items():
        path = path.replace("{" + name + "}", value)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = _BODIES[key](session_id) if key in _BODIES else None
    response = client.request(method, path, headers=headers, json=body)
    try:
        detail = response.json()
    except ValueError:
        detail = response.text
    return response.status_code, detail


_CROSS_ROUTES = [
    key
    for key, mechanism in OWNED.items()
    if mechanism in _DEPENDENCY_MECHANISMS | {OWNED_BODY_SESSION}
]
assert all(_session_scoped(key) for key in _CROSS_ROUTES)

_AUTH_ROUTES = [k for k, m in OWNED.items() if m == OWNED_AUTH_SESSION]

#: Admin-only routes (AI, downloads): the gate needs a signed-in caller, so an
#: anonymous caller gets 401 before ownership is looked at.
_SIGN_IN_ROUTES = set(_AUTH_ROUTES) | {
    key for key in _CROSS_ROUTES if "require_full_access" in ID_ROUTES[key]
}


@pytest.mark.parametrize("key", _CROSS_ROUTES)
@pytest.mark.parametrize("intruder", ["tok-b", None], ids=["user-b", "anonymous"])
def test_only_the_owner_reaches_the_session(
    key: str, intruder: str | None, owned_by_a: str
) -> None:
    """B is told the session does not exist; an anonymous caller gets the same
    404, or a 401 where sign-in is mandatory. Either answer differs from what
    the owner gets on the same request."""
    intruder_status, intruder_detail = _call(key, owned_by_a, intruder)
    owner_status, owner_detail = _call(key, owned_by_a, "tok-a")

    expected = 401 if intruder is None and key in _SIGN_IN_ROUTES else 404
    assert intruder_status == expected, intruder_detail
    assert (owner_status, owner_detail) != (intruder_status, intruder_detail)


@pytest.mark.parametrize("key", _CROSS_ROUTES)
@pytest.mark.parametrize("caller", ["tok-a", None], ids=["user-a", "anonymous"])
def test_legacy_unowned_session_is_closed_on_every_route(
    key: str, caller: str | None, owned_by_a: str
) -> None:
    """A pre-ownership row (owner_id=None, is_demo=False) is nobody's demo:
    every session route hides it, from anonymous and signed-in callers alike."""
    legacy = str(uuid.uuid4())
    upload_mod.sessions[legacy] = SessionData(session_id=legacy)

    status, detail = _call(key, legacy, caller)

    if caller is None and key in _SIGN_IN_ROUTES:
        assert status == 401, detail
    else:
        assert (status, detail) == (404, {"detail": "Session not found"})


@pytest.mark.parametrize("key", _AUTH_ROUTES)
def test_a_license_alone_no_longer_queues_work(
    key: str, owned_by_a: str
) -> None:
    """Even an anonymous session cannot be queued without signing in."""
    anonymous_session = str(uuid.uuid4())
    upload_mod.sessions[anonymous_session] = SessionData(
        session_id=anonymous_session, is_demo=True
    )

    status, detail = _call(key, anonymous_session, None)

    assert status == 401, detail
