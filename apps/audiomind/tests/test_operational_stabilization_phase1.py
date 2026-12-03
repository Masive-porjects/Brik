"""Focused contracts for Phase 1 operational stabilization.

Covers the shared safe-fetch boundary, the explicit anonymous mutation
allowlist and production-only API documentation. No test in this module may
reach a real storage backend or a real DNS resolver.
"""

from __future__ import annotations

import socket
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import audiomind.main as main_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.services import safe_fetch, supabase_client
from audiomind.services.safe_fetch import (
    SafeURL,
    UnsafeURLError,
    fetch_bytes,
    validate_safe_url,
)

HOST = "storage.example.test"
PUBLIC_IP = "93.184.216.34"
TARGET = SafeURL(
    path="/audio/a.wav",
    query="sig=1",
    host=HOST,
    port=443,
    pinned_ip=PUBLIC_IP,
)


def _configure_storage_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "supabase_url", f"https://{HOST}")
    monkeypatch.setattr(settings, "r2_public_url", "")
    monkeypatch.setattr(settings, "r2_endpoint", "")


def _fake_dns(
    monkeypatch: pytest.MonkeyPatch, addresses: list[str]
) -> list[tuple[str, int]]:
    calls: list[tuple[str, int]] = []

    def _getaddrinfo(host: str, port: int, *_a: Any, **_k: Any) -> list[tuple[Any, ...]]:
        calls.append((host, port))
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
            for address in addresses
        ]

    monkeypatch.setattr(safe_fetch.socket, "getaddrinfo", _getaddrinfo)
    return calls


def _mock_fetch(
    monkeypatch: pytest.MonkeyPatch, handler: Any
) -> None:
    monkeypatch.setattr(
        safe_fetch, "_pinned_transport", lambda _ip: httpx.MockTransport(handler)
    )
    monkeypatch.setattr(safe_fetch, "validate_safe_url", lambda _url: TARGET)


def test_validates_and_pins_configured_https_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_storage_origin(monkeypatch)
    calls = _fake_dns(monkeypatch, [PUBLIC_IP])

    target = validate_safe_url(f"https://{HOST}/audio/a.wav?sig=1")

    assert target == TARGET
    assert calls == [(HOST, 443)]


@pytest.mark.parametrize(
    "url",
    [
        f"http://{HOST}/a.wav",
        "https://other.example.test/a.wav",
        f"https://user:pass@{HOST}/a.wav",
        f"https://{HOST}/a.wav#fragment",
        f"https://{HOST}:8443/a.wav",
    ],
)
def test_rejects_untrusted_url_shapes(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    _configure_storage_origin(monkeypatch)
    _fake_dns(monkeypatch, [PUBLIC_IP])

    with pytest.raises(UnsafeURLError):
        validate_safe_url(url)


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::ffff:127.0.0.1"]
)
def test_rejects_forbidden_dns_answers(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    _configure_storage_origin(monkeypatch)
    _fake_dns(monkeypatch, [address])

    with pytest.raises(UnsafeURLError, match="disallowed address"):
        validate_safe_url(f"https://{HOST}/a.wav")


def test_every_dns_answer_must_be_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_storage_origin(monkeypatch)
    _fake_dns(monkeypatch, [PUBLIC_IP, "192.168.1.10"])

    with pytest.raises(UnsafeURLError, match="disallowed address"):
        validate_safe_url(f"https://{HOST}/a.wav")


def test_localhost_is_rejected_even_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "supabase_url", "https://localhost")
    monkeypatch.setattr(settings, "r2_public_url", "")
    monkeypatch.setattr(settings, "r2_endpoint", "")
    _fake_dns(monkeypatch, ["127.0.0.1"])

    with pytest.raises(UnsafeURLError, match="disallowed address"):
        validate_safe_url("https://localhost/a.wav")


def test_fetch_uses_the_pinned_address_and_original_tls_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen["url_host"] = request.url.host
        seen["host_header"] = request.headers["host"]
        seen["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(
            200, headers={"content-type": "audio/wav"}, content=b"RIFF....WAVE"
        )

    _mock_fetch(monkeypatch, _handler)

    assert fetch_bytes(f"https://{HOST}/audio/a.wav?sig=1", max_bytes=100) == (
        b"RIFF....WAVE"
    )
    assert seen["url_host"] == PUBLIC_IP
    assert seen["host_header"] == HOST
    assert seen["sni"] == HOST


@pytest.mark.parametrize(
    ("status", "headers", "body"),
    [
        (302, {"location": "http://127.0.0.1/"}, b""),
        (500, {"content-type": "audio/wav"}, b"bad"),
        (200, {"content-type": "text/html"}, b"bad"),
        (200, {"content-type": "audio/wav", "content-length": "1000"}, b""),
        (200, {"content-type": "audio/wav"}, b"x" * 101),
    ],
)
def test_fetch_rejects_unsafe_responses(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    headers: dict[str, str],
    body: bytes,
) -> None:
    _mock_fetch(monkeypatch, lambda _request: httpx.Response(status, headers=headers, content=body))

    with pytest.raises(UnsafeURLError):
        fetch_bytes(f"https://{HOST}/audio/a.wav", max_bytes=100)


def test_fetch_fails_closed_if_pinning_cannot_be_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_storage_origin(monkeypatch)
    _fake_dns(monkeypatch, [PUBLIC_IP])
    monkeypatch.setattr(safe_fetch.httpx, "HTTPTransport", lambda **_k: object())

    with pytest.raises(UnsafeURLError, match="pinning"):
        fetch_bytes(f"https://{HOST}/audio/a.wav", max_bytes=100)


def test_storage_download_uses_the_shared_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def _fetch(url: str) -> bytes:
        seen.append(url)
        return b"RIFF"

    monkeypatch.setattr(supabase_client, "fetch_bytes", _fetch)

    assert supabase_client.download_storage_file(f"https://{HOST}/a.wav") == b"RIFF"
    assert seen == [f"https://{HOST}/a.wav"]


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ("production", (None, None, None)),
        ("development", ("/docs", "/redoc", "/openapi.json")),
        ("test", ("/docs", "/redoc", "/openapi.json")),
    ],
)
def test_api_docs_are_disabled_only_in_production(
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    expected: tuple[str | None, str | None, str | None],
) -> None:
    monkeypatch.setattr(main_mod.settings, "environment", environment)

    assert main_mod._api_docs_urls() == expected


def test_app_registers_docs_policy_at_startup() -> None:
    assert (app.docs_url, app.redoc_url, app.openapi_url) == main_mod._api_docs_urls()
    assert TestClient(app).get("/health").status_code == 200
