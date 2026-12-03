"""Fail-closed contract of ``api.auth`` on the routes this slice ships.

``api.auth`` has exactly one security-critical branch: when the Supabase
factory yields no client, the request may be attributed to the fixed dev
identity ONLY if ``settings.allow_dev_auth`` is explicitly true. Production
leaves that flag false, so an unvalidatable credential must be a 503 and never
a user.

The SongStarter suite covers the same branch through its own routes; those
routes belong to a different slice, so the property is pinned here on the
upload/session surface instead: ``POST /api/session/new``, ``GET
/api/session/{id}`` and ``POST /api/upload``.
"""

from __future__ import annotations

import struct
import sys
import uuid
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, "src")

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import audiomind.api.upload as upload_mod
from audiomind.api.auth import (
    DEV_USER_ID,
    get_optional_user_context,
    get_user_context,
)
from audiomind.config import settings
from audiomind.main import app
from audiomind.services import supabase_client

client = TestClient(app)
USER_A = "user-a"


class _FakeAuth:
    """Only ``tok-a`` resolves; anything else is an unresolvable JWT."""

    def get_user(self, token: str) -> Any:
        if token != "tok-a":
            raise RuntimeError("invalid JWT")
        return SimpleNamespace(user=SimpleNamespace(id=USER_A))


@pytest.fixture
def session_store() -> Any:
    snapshot = dict(upload_mod.sessions)
    upload_mod.sessions.clear()
    yield
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


@pytest.fixture
def sealed_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    """No auth backend at all: the exact "Supabase unavailable" state."""
    monkeypatch.setattr(supabase_client, "get_supabase_client", lambda *_a, **_k: None)


@pytest.fixture
def reachable_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = SimpleNamespace(auth=_FakeAuth())
    monkeypatch.setattr(
        supabase_client, "get_supabase_client", lambda *_a, **_k: fake
    )


def _headers(token: str = "tok-a") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _wav_bytes(sample_rate: int = 8000, frames: int = 80) -> bytes:
    """Minimal mono 16-bit PCM WAV, small enough for any body limit."""
    payload = b"\x00\x00" * frames
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(payload),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        len(payload),
    )
    return header + payload


# ── dependency unit contract ──────────────────────────────────────────────


def test_optional_auth_yields_none_without_a_header() -> None:
    assert get_optional_user_context(authorization=None) is None


def test_required_auth_rejects_a_missing_header_with_401() -> None:
    with pytest.raises(HTTPException) as raised:
        get_user_context(authorization=None)

    assert raised.value.status_code == 401
    assert raised.value.headers == {"WWW-Authenticate": "Bearer"}


def test_required_auth_rejects_a_malformed_header_with_401() -> None:
    with pytest.raises(HTTPException) as raised:
        get_user_context(authorization="Token abc")

    assert raised.value.status_code == 401


# ── production fail-closed ────────────────────────────────────────────────


def test_sealed_backend_fails_closed_with_503_on_session_route(
    session_store: Any, sealed_backend: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth", False)

    response = client.get(f"/api/session/{uuid.uuid4()}", headers=_headers())

    assert response.status_code == 503, response.text
    assert DEV_USER_ID not in response.text


def test_sealed_backend_fails_closed_with_503_on_upload_route(
    session_store: Any, sealed_backend: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth", False)

    response = client.post(
        "/api/upload",
        headers=_headers(),
        files={"file": ("tiny.wav", _wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 503, response.text
    assert DEV_USER_ID not in response.text


def test_sealed_backend_keeps_the_public_demo_anonymous(
    session_store: Any, sealed_backend: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No header means no credential to validate, so nothing fails closed."""
    monkeypatch.setattr(settings, "allow_dev_auth", False)

    created = client.post("/api/session/new", json={})

    assert created.status_code == 200, created.text
    session_id = created.json()["session_id"]
    assert upload_mod.sessions[session_id].owner_id is None


# ── explicit dev opt-in ───────────────────────────────────────────────────


def test_dev_flag_attributes_requests_to_the_dev_identity(
    session_store: Any, sealed_backend: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth", True)

    created = client.post("/api/session/new", json={}, headers=_headers("any-token"))

    assert created.status_code == 200, created.text
    session_id = created.json()["session_id"]
    assert upload_mod.sessions[session_id].owner_id == DEV_USER_ID


def test_dev_flag_does_not_bypass_an_unresolvable_token(
    session_store: Any, reachable_backend: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a reachable backend the flag is irrelevant: bad token stays 401."""
    monkeypatch.setattr(settings, "allow_dev_auth", True)

    response = client.get(
        f"/api/session/{uuid.uuid4()}", headers=_headers("bogus")
    )

    assert response.status_code == 401, response.text


def test_dev_flag_never_makes_a_headerless_request_authenticated(
    session_store: Any, reachable_backend: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth", True)

    created = client.post("/api/session/new", json={})

    assert created.status_code == 200, created.text
    session_id = created.json()["session_id"]
    assert upload_mod.sessions[session_id].owner_id is None


# ── reachable backend ─────────────────────────────────────────────────────


def test_resolved_token_owns_the_session_it_creates(
    session_store: Any, reachable_backend: None
) -> None:
    created = client.post("/api/session/new", json={}, headers=_headers())

    assert created.status_code == 200, created.text
    session_id = created.json()["session_id"]
    assert upload_mod.sessions[session_id].owner_id == USER_A
