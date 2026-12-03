"""Route-level session ownership for the upload/session surface.

Slice 1 of the upload-foundation integration enforces ownership on
``GET /api/session/{id}`` only. The album and mix-preview ownership cases from
the source lineage arrive with the batch/mix commits, which are deliberately
out of this slice, so they are not exercised here.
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


def _session(owner_id: str | None) -> str:
    session_id = str(uuid.uuid4())
    upload_mod.sessions[session_id] = SessionData(session_id=session_id, owner_id=owner_id)
    return session_id


def test_get_session_is_available_to_its_owner_and_anonymous_owner(auth) -> None:
    owned = _session(USER_A)
    anonymous = _session(None)

    assert client.get(f"/api/session/{owned}", headers=_headers("tok-a")).status_code == 200
    assert client.get(f"/api/session/{anonymous}").status_code == 200


def test_get_session_hides_foreign_and_anonymous_sessions_from_authenticated_user(auth) -> None:
    foreign = _session(USER_A)
    anonymous = _session(None)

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
    session_id = _session(None)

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
