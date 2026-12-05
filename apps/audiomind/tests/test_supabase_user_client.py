"""A user's Supabase client sends a project key as ``apikey``, never the user token.

Bloque 4A: Supabase develop (created 2026-12-04) signs user access tokens with
its new asymmetric keys (ES256). ``create_client(url, token)`` put that token in
the ``apikey`` header, which the Supabase gateway only accepts for project keys:
``/auth/v1/user`` answered "Invalid API key", ``get_user_context`` turned it into
401 "Token inválido o expirado." and every authenticated route of develop was
unusable. Production still issues HS256 tokens, which the gateway happened to
accept as an apikey, so it never showed there.

The user token belongs in ``Authorization`` only: that is what PostgREST and
Storage read to apply RLS as the user.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from types import ModuleType
from typing import Any

import pytest

from audiomind.config import settings
from audiomind.services import supabase_client as _sealed_module


def _real_factory_module() -> ModuleType:
    """A private copy of the real module: conftest seals the shared one.

    Building a client opens no connection, so the copy exercises the real
    factory and the real ``create_client`` without unsealing the suite.
    """
    origin = _sealed_module.__file__
    assert origin is not None
    spec = importlib.util.spec_from_file_location("_supabase_client_under_test", origin)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


supabase_client = _real_factory_module()

# Fake keys shaped like the real ones; building a client sends nothing anywhere.
ANON = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYW5vbiJ9.anon-signature"
SERVICE = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.service-signature"
USER_TOKEN = "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEifQ.user-signature"


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "supabase_url", "https://develop-ref.supabase.co")
    monkeypatch.setattr(settings, "supabase_service_role_key", SERVICE)
    monkeypatch.setattr(settings, "supabase_anon_key", ANON)
    monkeypatch.setattr(supabase_client, "_default_client", None)
    yield


def _rest_headers(client: object) -> Any:
    return client.postgrest.session.headers  # type: ignore[attr-defined]  # case-insensitive


def test_user_client_uses_the_anon_key_as_apikey(configured: None) -> None:
    client = supabase_client.get_supabase_client(USER_TOKEN)

    assert client is not None
    headers = _rest_headers(client)
    assert headers["apikey"] == ANON
    assert headers["Authorization"] == f"Bearer {USER_TOKEN}"


def test_user_client_falls_back_to_the_service_key_as_apikey(
    configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "supabase_anon_key", "")

    client = supabase_client.get_supabase_client(USER_TOKEN)

    assert client is not None
    headers = _rest_headers(client)
    assert headers["apikey"] == SERVICE
    assert headers["Authorization"] == f"Bearer {USER_TOKEN}"


def test_the_user_token_is_never_the_apikey(configured: None) -> None:
    client = supabase_client.get_supabase_client(USER_TOKEN)

    assert client is not None
    assert client.supabase_key != USER_TOKEN
    assert client.storage.session.headers["Authorization"] == f"Bearer {USER_TOKEN}"


def test_user_client_without_project_keys_is_unavailable(
    configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "supabase_anon_key", "")
    monkeypatch.setattr(settings, "supabase_service_role_key", "")

    assert supabase_client.get_supabase_client(USER_TOKEN) is None


def test_default_client_still_runs_as_the_service_role(configured: None) -> None:
    client = supabase_client.get_supabase_client()

    assert client is not None
    headers = _rest_headers(client)
    assert headers["apikey"] == SERVICE
    assert headers["Authorization"] == f"Bearer {SERVICE}"
