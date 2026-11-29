"""Supabase client roles: user JWT stays scoped, admin never falls back to anon.

The production defect this pins is a silent credential downgrade: an endpoint
without a JWT used to receive a service_role (and then anon) client, so RLS
could never enforce ownership. The factory now has two explicit roles and the
sealed test harness must still be able to observe the delegation seam.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from audiomind.services import supabase_client as sb


def test_admin_key_never_uses_anon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sb.settings, "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(sb.settings, "supabase_service_role_key", "")
    monkeypatch.setattr(sb.settings, "supabase_anon_key", "anon-only")

    assert sb._admin_key() is None


def test_admin_key_uses_service_role(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sb.settings, "supabase_service_role_key", "service-role")

    assert sb._admin_key() == "service-role"


def test_user_client_without_token_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(
        sb, "get_supabase_client", lambda token=None: calls.append(token) or "client"
    )

    assert sb.get_user_supabase_client(None) is None
    assert sb.get_user_supabase_client("   ") is None
    assert calls == []


def test_user_client_delegates_with_trimmed_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(
        sb, "get_supabase_client", lambda token=None: seen.append(token) or "client"
    )

    assert sb.get_user_supabase_client("  jwt  ") == "client"
    assert seen == ["jwt"]


def test_admin_client_delegates_without_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(
        sb, "get_supabase_client", lambda token=None: seen.append(token) or "client"
    )

    assert sb.get_admin_supabase_client() == "client"
    assert seen == [None]


def test_user_client_uses_project_anon_key_and_bearer_jwt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    fake_client = object()

    def fake_create(url: str, key: str, options: Any = None) -> Any:
        seen.update(url=url, key=key, options=options)
        return fake_client

    monkeypatch.setattr(sb.settings, "supabase_anon_key", "anon-public-key")
    monkeypatch.setattr(sb.settings, "supabase_service_role_key", "service-role-key")
    monkeypatch.setattr(sb, "create_client", fake_create)

    assert (
        sb._create_user_client("https://example.supabase.co", "user-jwt")  # noqa: SLF001
        is fake_client
    )
    assert seen["url"] == "https://example.supabase.co"
    assert seen["key"] == "anon-public-key"
    assert seen["key"] != "user-jwt"
    assert seen["options"].headers["Authorization"] == "Bearer user-jwt"
    assert "apiKey" not in seen["options"].headers


def test_user_client_without_public_key_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sb.settings, "supabase_anon_key", "")
    monkeypatch.setattr(sb.settings, "supabase_service_role_key", "service-role-key")
    monkeypatch.setattr(
        sb,
        "create_client",
        lambda *_a, **_k: pytest.fail("user client must not use service_role"),
    )

    assert (
        sb._create_user_client("https://example.supabase.co", "user-jwt")  # noqa: SLF001
        is None
    )


def test_user_client_init_failure_does_not_log_jwt(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("user-jwt must not leak")

    monkeypatch.setattr(sb.settings, "supabase_anon_key", "anon-public-key")
    monkeypatch.setattr(sb, "create_client", boom)

    with caplog.at_level(logging.WARNING):
        assert (
            sb._create_user_client("https://example.supabase.co", "user-jwt")  # noqa: SLF001
            is None
        )

    assert "user-jwt" not in caplog.text


def test_admin_client_keeps_service_role_without_user_bearer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    fake_client = object()

    def fake_create(url: str, key: str, options: Any = None) -> Any:
        seen.update(url=url, key=key, options=options)
        return fake_client

    monkeypatch.setattr(sb, "create_client", fake_create)

    assert (
        sb._create_admin_client(  # noqa: SLF001
            "https://example.supabase.co", "service-role-key"
        )
        is fake_client
    )
    assert seen["key"] == "service-role-key"
    assert seen["options"] is None
