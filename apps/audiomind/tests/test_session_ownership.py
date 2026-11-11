"""Route-level session ownership and dependency-order regressions."""

from __future__ import annotations

import sys
import uuid
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, "src")

import pytest
from fastapi.testclient import TestClient

import audiomind.api.batch as batch_mod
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
    album_snapshot = dict(batch_mod._ALBUMS)
    upload_mod.sessions.clear()
    batch_mod._ALBUMS.clear()
    yield
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)
    batch_mod._ALBUMS.clear()
    batch_mod._ALBUMS.update(album_snapshot)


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


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/album/negotiate"),
        ("post", "/api/album/process"),
        ("get", "/api/album/album-a/report"),
        ("get", "/api/album/album-a/download"),
        ("post", "/api/session/{sid}/mix/preview"),
        ("get", "/api/session/{sid}/mix/preview/audio"),
        ("get", "/api/session/{sid}/mix/preview/original"),
    ],
)
def test_licensed_route_rejects_invalid_token_after_license_gate(
    auth, monkeypatch: pytest.MonkeyPatch, method: str, path: str
) -> None:
    monkeypatch.setattr(settings, "license_key", "valid-license")
    session_id = _session(None)
    resolved_path = path.format(sid=session_id)
    kwargs = {"json": {"session_ids": [session_id]}} if method == "post" and "album/" in path else {}

    response = client.request(
        method,
        resolved_path,
        headers={"Authorization": "Bearer expired-token"},
        **kwargs,
    )

    assert response.status_code == 403

    authenticated_license = client.request(
        method,
        resolved_path,
        headers={
            "Authorization": "Bearer expired-token",
            "X-License-Key": "valid-license",
        },
        **kwargs,
    )
    assert authenticated_license.status_code == 401


def test_get_session_does_not_require_license(auth, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _session(USER_A)
    monkeypatch.setattr(settings, "license_key", "valid-license")

    response = client.get(
        f"/api/session/{session_id}", headers=_headers("tok-a")
    )

    assert response.status_code == 200, response.text


def test_album_report_and_download_require_the_album_owner(auth) -> None:
    batch_mod._ALBUMS["owned-album"] = {
        "album_id": "owned-album",
        "owner_id": USER_A,
        "target_base_lufs_db": -14.0,
        "lra_median_lu": 4.0,
        "tracks": [],
        "files": [],
    }
    batch_mod._ALBUMS["anonymous-album"] = {
        "album_id": "anonymous-album",
        "owner_id": None,
        "target_base_lufs_db": -14.0,
        "lra_median_lu": None,
        "tracks": [],
        "files": [],
    }

    foreign_report = client.get(
        "/api/album/owned-album/report", headers=_headers("tok-b")
    )
    # Compare the same caller-supplied identifier in both states. The 404
    # detail intentionally echoes that identifier, so comparing different
    # album ids would test the request URL rather than resource existence.
    owned_record = batch_mod._ALBUMS.pop("owned-album")
    missing_report = client.get(
        "/api/album/owned-album/report", headers=_headers("tok-b")
    )
    batch_mod._ALBUMS["owned-album"] = owned_record
    anonymous_download = client.get(
        "/api/album/anonymous-album/download", headers=_headers("tok-a")
    )
    owner_report = client.get(
        "/api/album/owned-album/report", headers=_headers("tok-a")
    )
    anonymous_report = client.get("/api/album/anonymous-album/report")

    assert foreign_report.status_code == 404
    assert foreign_report.json() == missing_report.json()
    assert anonymous_download.status_code == 404
    assert owner_report.status_code == 200
    assert anonymous_report.status_code == 200
