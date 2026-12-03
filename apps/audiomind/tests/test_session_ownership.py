"""Route-level session ownership for the upload/session surface.

Covers ``GET /api/session/{id}`` (R1.22) and the album endpoints
``POST /api/album/negotiate`` and ``POST /api/album/process`` (R1.22d). The
album report/download and mix-preview cases from the source lineage target
endpoints that do not exist on develop, so they are not exercised here.
"""

from __future__ import annotations

import sys
import uuid
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, "src")

import pytest
from fastapi.testclient import TestClient

import audiomind.api.upload as upload_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import SessionData
from audiomind.services import supabase_client

client = TestClient(app)
USER_A = "owner-a"
USER_B = "owner-b"


class _FakeAuth:
    def get_user(self, token: str) -> Any:
        user_id = {"tok-a": USER_A, "tok-b": USER_B}.get(token)
        if user_id is None:
            raise RuntimeError("invalid JWT")
        return SimpleNamespace(user=SimpleNamespace(id=user_id))


@pytest.fixture
def auth(monkeypatch: pytest.MonkeyPatch):
    fake = SimpleNamespace(auth=_FakeAuth())
    monkeypatch.setattr(supabase_client, "get_supabase_client", lambda *_a, **_k: fake)
    monkeypatch.setattr(settings, "license_key", "")
    snapshot = dict(upload_mod.sessions)
    upload_mod.sessions.clear()
    yield
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _session(owner_id: str | None, *, is_demo: bool = False) -> str:
    session_id = str(uuid.uuid4())
    upload_mod.sessions[session_id] = SessionData(
        session_id=session_id, owner_id=owner_id, is_demo=is_demo
    )
    return session_id


def test_get_session_is_available_to_its_owner_and_anonymous_owner(auth) -> None:
    owned = _session(USER_A)
    anonymous = _session(None, is_demo=True)

    assert client.get(f"/api/session/{owned}", headers=_headers("tok-a")).status_code == 200
    assert client.get(f"/api/session/{anonymous}").status_code == 200


def test_get_session_hides_foreign_and_anonymous_sessions_from_authenticated_user(auth) -> None:
    foreign = _session(USER_A)
    anonymous = _session(None, is_demo=True)

    foreign_response = client.get(f"/api/session/{foreign}", headers=_headers("tok-b"))
    anonymous_response = client.get(
        f"/api/session/{anonymous}", headers=_headers("tok-a")
    )
    missing_response = client.get(
        f"/api/session/{uuid.uuid4()}", headers=_headers("tok-a")
    )

    assert foreign_response.status_code == 404
    assert anonymous_response.status_code == 404
    assert foreign_response.json() == missing_response.json()


def test_get_session_rejects_invalid_supplied_token(auth) -> None:
    session_id = _session(None, is_demo=True)

    response = client.get(
        f"/api/session/{session_id}", headers=_headers("expired-token")
    )

    assert response.status_code == 401


def test_get_session_does_not_require_license(auth, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _session(USER_A)
    monkeypatch.setattr(settings, "license_key", "valid-license")

    response = client.get(
        f"/api/session/{session_id}", headers=_headers("tok-a")
    )

    assert response.status_code == 200, response.text


# ── Album endpoints (R1.22d) ──────────────────────────────────────────────

_ALBUM_ROUTES = ["/api/album/negotiate", "/api/album/process"]
_NO_AUDIO = "has no audio file on disk"


@pytest.mark.parametrize("path", _ALBUM_ROUTES)
def test_album_rejects_another_users_session_as_not_found(auth, path: str) -> None:
    foreign = _session(USER_A)

    response = client.post(
        path, json={"session_ids": [foreign]}, headers=_headers("tok-b")
    )

    assert response.status_code == 404, response.text
    assert foreign in response.json()["detail"]


@pytest.mark.parametrize("path", _ALBUM_ROUTES)
def test_album_authorizes_every_session_before_touching_any(auth, path: str) -> None:
    own = _session(USER_B)
    foreign = _session(USER_A)
    before = upload_mod.sessions[foreign].model_copy(deep=True)

    response = client.post(
        path, json={"session_ids": [own, foreign]}, headers=_headers("tok-b")
    )

    # A foreign id anywhere in the album is a 404, raised before the disk
    # check that would otherwise answer 400 for the caller's own track.
    assert response.status_code == 404, response.text
    assert upload_mod.sessions[foreign] == before


@pytest.mark.parametrize("path", _ALBUM_ROUTES)
def test_album_lets_the_owner_reach_the_structural_checks(auth, path: str) -> None:
    own = _session(USER_A)

    response = client.post(
        path, json={"session_ids": [own]}, headers=_headers("tok-a")
    )

    # Ownership passed; the next guard is the missing audio file.
    assert response.status_code == 400, response.text
    assert _NO_AUDIO in response.json()["detail"]


@pytest.mark.parametrize("path", _ALBUM_ROUTES)
def test_album_keeps_anonymous_sessions_anonymous(auth, path: str) -> None:
    owned = _session(USER_A)
    anonymous = _session(None, is_demo=True)

    anon_on_owned = client.post(path, json={"session_ids": [owned]})
    anon_on_anon = client.post(path, json={"session_ids": [anonymous]})
    user_on_anon = client.post(
        path, json={"session_ids": [anonymous]}, headers=_headers("tok-a")
    )

    assert anon_on_owned.status_code == 404, anon_on_owned.text
    assert anon_on_anon.status_code == 400, anon_on_anon.text
    assert _NO_AUDIO in anon_on_anon.json()["detail"]
    assert user_on_anon.status_code == 404, user_on_anon.text


@pytest.mark.parametrize("path", _ALBUM_ROUTES)
def test_album_rejects_an_invalid_token(auth, path: str) -> None:
    owned = _session(USER_A)

    response = client.post(
        path, json={"session_ids": [owned]}, headers=_headers("expired-token")
    )

    assert response.status_code == 401, response.text


# ── Legacy unowned sessions (R1.22j) ──────────────────────────────────────
# A row persisted before ownership existed loads as owner_id=None and
# is_demo=False. It is not a demo session: nobody may reach it.


def test_legacy_unowned_session_is_hidden_from_everyone(auth) -> None:
    legacy = _session(None)

    anonymous = client.get(f"/api/session/{legacy}")
    signed_in = client.get(f"/api/session/{legacy}", headers=_headers("tok-a"))

    assert anonymous.status_code == 404, anonymous.text
    assert anonymous.json()["detail"] == "Session not found"
    assert signed_in.status_code == 404, signed_in.text


def test_demo_session_stays_open_to_anonymous_callers(auth) -> None:
    demo = _session(None, is_demo=True)

    assert client.get(f"/api/session/{demo}").status_code == 200


@pytest.mark.parametrize("path", _ALBUM_ROUTES)
def test_album_rejects_legacy_unowned_sessions(auth, path: str) -> None:
    legacy = _session(None)

    anonymous = client.post(path, json={"session_ids": [legacy]})
    signed_in = client.post(
        path, json={"session_ids": [legacy]}, headers=_headers("tok-a")
    )

    assert anonymous.status_code == 404, anonymous.text
    assert signed_in.status_code == 404, signed_in.text
