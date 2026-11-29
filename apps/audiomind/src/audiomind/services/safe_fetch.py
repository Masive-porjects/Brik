"""Shared server-side fetch boundary for client-supplied audio URLs.

This module is the only place in the backend that may turn a caller-provided
URL into a network request. It enforces an exact HTTPS origin allowlist built
from configured storage settings, validates every DNS answer before connecting
and pins the TCP connection to the validated address so a later DNS answer
cannot redirect the request. Redirects are disabled.
"""

from __future__ import annotations

import ipaddress
import socket
import time
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import httpx
from httpcore._backends.base import SOCKET_OPTION, NetworkStream
from httpcore._backends.sync import SyncBackend

from audiomind.config import settings

CONNECT_TIMEOUT_SECONDS = 5.0
READ_TIMEOUT_SECONDS = 60.0
WRITE_TIMEOUT_SECONDS = 10.0
POOL_TIMEOUT_SECONDS = 5.0
TOTAL_TIMEOUT_SECONDS = 180.0

_FORBIDDEN_IPV4_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "255.255.255.255/32",
    )
)
_FORBIDDEN_IPV6_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "::/128",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
        "2001:db8::/32",
    )
)

_ALLOWED_OPAQUE_CONTENT_TYPES = frozenset(
    {"application/octet-stream", "binary/octet-stream"}
)


class UnsafeURLError(ValueError):
    """A URL or response failed the shared fetch policy."""


@dataclass(frozen=True)
class SafeURL:
    """Validated URL plus the exact address the transport must use."""

    path: str
    query: str
    host: str
    port: int
    pinned_ip: str


def _has_control_char(value: str) -> bool:
    return any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # IPv4-mapped IPv6 is a common way to smuggle a private IPv4 destination
    # through an IPv6-looking address.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return True
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True
    networks = (
        _FORBIDDEN_IPV4_NETWORKS
        if isinstance(ip, ipaddress.IPv4Address)
        else _FORBIDDEN_IPV6_NETWORKS
    )
    return any(ip in network for network in networks)


def _configured_origins() -> frozenset[tuple[str, int]]:
    """Exact HTTPS origins derived from configured storage settings."""
    origins: set[tuple[str, int]] = set()
    for raw in (settings.supabase_url, settings.r2_public_url, settings.r2_endpoint):
        if not raw:
            continue
        parsed = urlsplit(raw.strip())
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            continue
        if parsed.username is not None or parsed.password is not None:
            continue
        try:
            port = parsed.port or 443
        except ValueError:
            continue
        origins.add((parsed.hostname.lower(), port))
    return frozenset(origins)


def validate_safe_url(url: str) -> SafeURL:
    """Validate ``url`` and return the exact destination to connect to."""
    if not isinstance(url, str) or not url or _has_control_char(url):
        raise UnsafeURLError("audio_url must be a supported HTTPS storage URL")
    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise UnsafeURLError("audio_url must use HTTPS")
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise UnsafeURLError("audio_url must not contain credentials or a fragment")
    host = parsed.hostname
    if not host:
        raise UnsafeURLError("audio_url has no hostname")
    try:
        port = parsed.port or 443
    except ValueError as exc:
        raise UnsafeURLError("audio_url has an invalid port") from exc
    if (host.lower(), port) not in _configured_origins():
        raise UnsafeURLError(
            "audio_url must use a configured HTTPS Supabase or R2 storage origin"
        )
    # IP literals cannot be authenticated against a configured hostname and
    # would bypass the DNS validation below.
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UnsafeURLError("audio_url must use a configured hostname")
    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeURLError("audio_url hostname could not be resolved") from exc
    if not answers:
        raise UnsafeURLError("audio_url hostname has no DNS answers")
    validated: list[str] = []
    for answer in answers:
        address = answer[4][0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise UnsafeURLError("audio_url DNS returned an invalid address") from exc
        if _is_forbidden_ip(ip):
            raise UnsafeURLError("audio_url DNS resolved to a disallowed address")
        validated.append(str(ip))
    return SafeURL(
        path=parsed.path,
        query=parsed.query,
        host=host,
        port=port,
        pinned_ip=validated[0],
    )


class _PinnedBackend(SyncBackend):
    """httpcore backend that connects only to the validated address."""

    def __init__(self, pinned_ip: str) -> None:
        self._pinned_ip = pinned_ip

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[SOCKET_OPTION] | None = None,
    ) -> NetworkStream:
        return super().connect_tcp(
            self._pinned_ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


def _pinned_transport(pinned_ip: str) -> httpx.HTTPTransport:
    # Fail closed if the installed httpx/httpcore no longer exposes the pool
    # hook that makes the validated address the only address we connect to.
    transport = httpx.HTTPTransport(retries=0, trust_env=False)
    pool = getattr(transport, "_pool", None)
    if (
        pool is None
        or not hasattr(pool, "_network_backend")
        or not hasattr(pool, "_retries")
    ):
        raise UnsafeURLError("safe DNS pinning is unavailable in this HTTP stack")
    backend = _PinnedBackend(pinned_ip)
    try:
        # httpcore's pool owns the backend used by every connection it opens.
        # Replacing it here makes DNS rebinding ineffective after validation.
        pool._network_backend = backend  # noqa: SLF001
        pool._retries = 0  # noqa: SLF001
    except (AttributeError, TypeError) as exc:
        raise UnsafeURLError("safe DNS pinning is unavailable in this HTTP stack") from exc
    if pool._network_backend is not backend or pool._retries != 0:  # noqa: SLF001
        raise UnsafeURLError("safe DNS pinning could not be verified")
    return transport


def _content_type_allowed(value: str) -> bool:
    content_type = value.split(";", 1)[0].strip().lower()
    return content_type.startswith("audio/") or content_type in _ALLOWED_OPAQUE_CONTENT_TYPES


def fetch_bytes(
    url: str,
    *,
    max_bytes: int | None = None,
    timeout: httpx.Timeout | None = None,
) -> bytes:
    """Fetch a validated storage URL as bounded audio bytes."""
    target = validate_safe_url(url)
    limit = settings.max_file_size_mb * 1024 * 1024 if max_bytes is None else max_bytes
    request_timeout = timeout or httpx.Timeout(
        connect=CONNECT_TIMEOUT_SECONDS,
        read=READ_TIMEOUT_SECONDS,
        write=WRITE_TIMEOUT_SECONDS,
        pool=POOL_TIMEOUT_SECONDS,
    )
    pinned_host = (
        f"[{target.pinned_ip}]" if ":" in target.pinned_ip else target.pinned_ip
    )
    pinned_url = urlunsplit(
        (
            "https",
            f"{pinned_host}:{target.port}",
            target.path,
            target.query,
            "",
        )
    )
    authority = (
        target.host if target.port == 443 else f"{target.host}:{target.port}"
    )
    started = time.monotonic()
    try:
        with httpx.Client(
            transport=_pinned_transport(target.pinned_ip),
            follow_redirects=False,
            trust_env=False,
            timeout=request_timeout,
        ) as client:
            with client.stream(
                "GET",
                pinned_url,
                headers={"Host": authority},
                extensions={"sni_hostname": target.host},
            ) as response:
                if not 200 <= response.status_code < 300:
                    raise UnsafeURLError("audio_url response was not successful")
                if not _content_type_allowed(response.headers.get("content-type", "")):
                    raise UnsafeURLError("audio_url response is not audio content")
                declared = response.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > limit:
                    raise UnsafeURLError("audio_url response exceeds the size limit")
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    total += len(chunk)
                    if total > limit:
                        raise UnsafeURLError("audio_url response exceeds the size limit")
                    if time.monotonic() - started > TOTAL_TIMEOUT_SECONDS:
                        raise UnsafeURLError("audio_url fetch timed out")
                    chunks.append(chunk)
                return b"".join(chunks)
    except UnsafeURLError:
        raise
    except httpx.TimeoutException as exc:
        raise UnsafeURLError("audio_url fetch timed out") from exc
    except httpx.HTTPError as exc:
        raise UnsafeURLError("audio_url fetch failed") from exc
