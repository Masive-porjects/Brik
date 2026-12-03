"""Upload body limit (P0-3): early ASGI rejection + exact streaming writes.

The old handler already returned 413 for oversize files, but only AFTER
FastAPI buffered the whole multipart body. These tests therefore observe
*how much body was consumed* (direct ASGI harness) instead of only the
status code, plus the handler-side guarantees (exact limit, no partial
file, previous reference preserved) and the preserved HTTP contract
(detail text, CORS, non-upload paths).
"""

import io
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, "src")

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile as StarletteUploadFile

from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app

# Reference-upload size limits are exercised on an authenticated session after
# Phase 1; this module tests the limit, not guest policy.
client = TestClient(app, headers={"Authorization": "Bearer phase1-test"})

_BOUNDARY = "----bodylimitboundary"
_MIB = 1024 * 1024
_OVERHEAD = 64 * 1024


def _file_limit() -> int:
    """Spec: the exact per-file limit comes from the configured MB value."""
    return settings.max_file_size_mb * _MIB


def _body_limit() -> int:
    """Spec: the body gate allows the file limit plus multipart framing."""
    return _file_limit() + _OVERHEAD


@pytest.fixture(autouse=True)
def _fresh_store(monkeypatch):
    sessions.clear()
    monkeypatch.setattr(settings, "license_key", "")
    yield
    sessions.clear()


@pytest.fixture
def upload_dir(monkeypatch, tmp_path):
    target = tmp_path / "uploads"
    target.mkdir()
    monkeypatch.setattr(settings, "upload_dir", target)
    return target


def _tiny_wav_bytes(sr: int = 8000, duration: float = 0.1) -> bytes:
    t = np.linspace(0, duration, int(sr * duration), endpoint=False)
    buffer = io.BytesIO()
    sf.write(buffer, 0.1 * np.sin(2 * np.pi * 220 * t), sr, format="WAV")
    return buffer.getvalue()


def _multipart_body(filename: str, payload: bytes) -> bytes:
    head = (
        f"--{_BOUNDARY}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: audio/wav\r\n\r\n"
    ).encode("ascii")
    return head + payload + f"\r\n--{_BOUNDARY}--\r\n".encode("ascii")


def _http_scope(path: str, headers: dict[str, str]) -> dict:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in headers.items()
        ],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }


async def _call_app(scope: dict, receive) -> list[dict]:
    messages: list[dict] = []

    async def send(message: dict) -> None:
        messages.append(message)

    await app(scope, receive, send)
    return messages


def _make_session() -> str:
    response = client.post("/api/session/new", json={"name": "body-limit"})
    assert response.status_code == 200
    return response.json()["session_id"]


# ── Layer 1: early body gate (direct ASGI harness) ─────────────────────


async def test_declared_content_length_over_limit_returns_413_without_reading_body(
    monkeypatch,
):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    limit = _body_limit()
    scope = _http_scope(
        "/api/upload",
        {
            "content-length": str(limit + 1),
            "content-type": f"multipart/form-data; boundary={_BOUNDARY}",
        },
    )
    calls = 0

    async def receive():
        nonlocal calls
        calls += 1
        raise AssertionError(
            "the body must not be read when Content-Length is over the limit"
        )

    messages = await _call_app(scope, receive)

    assert calls == 0
    assert messages[0]["status"] == 413
    detail = json.loads(messages[1]["body"])["detail"]
    assert re.fullmatch(r"File too large \(\d+\.\dMB\)\. Maximum is 1MB\.", detail)


@pytest.mark.usefixtures("stub_r2_upload")
async def test_declared_content_length_at_limit_reaches_handler(
    monkeypatch, upload_dir
):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    limit = _body_limit()
    body = _multipart_body("tiny.wav", _tiny_wav_bytes())
    scope = _http_scope(
        "/api/upload",
        {
            "content-length": str(limit),
            "content-type": f"multipart/form-data; boundary={_BOUNDARY}",
        },
    )
    calls = 0

    async def receive():
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    messages = await _call_app(scope, receive)

    assert calls > 0
    assert messages[0]["status"] == 200


async def test_chunked_body_aborts_after_limit_bytes(monkeypatch):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    limit = _body_limit()
    chunk_size = 256 * 1024
    body = _multipart_body("big.wav", b"a" * (2 * _MIB))
    scope = _http_scope(
        "/api/upload",
        {
            "content-type": f"multipart/form-data; boundary={_BOUNDARY}",
            "transfer-encoding": "chunked",
        },
    )
    offset = 0
    delivered = 0

    async def receive():
        nonlocal offset, delivered
        if offset >= len(body):
            return {"type": "http.request", "body": b"", "more_body": False}
        piece = body[offset : offset + chunk_size]
        offset += len(piece)
        delivered += len(piece)
        return {"type": "http.request", "body": piece, "more_body": True}

    messages = await _call_app(scope, receive)

    assert messages[0]["status"] == 413
    assert delivered <= limit + chunk_size
    assert delivered < len(body)


async def test_lying_content_length_aborts_mid_stream(monkeypatch):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    limit = _body_limit()
    chunk_size = 256 * 1024
    body = _multipart_body("big.wav", b"a" * (2 * _MIB))
    scope = _http_scope(
        "/api/upload",
        {
            "content-length": "1024",
            "content-type": f"multipart/form-data; boundary={_BOUNDARY}",
        },
    )
    offset = 0
    delivered = 0

    async def receive():
        nonlocal offset, delivered
        if offset >= len(body):
            return {"type": "http.request", "body": b"", "more_body": False}
        piece = body[offset : offset + chunk_size]
        offset += len(piece)
        delivered += len(piece)
        return {"type": "http.request", "body": piece, "more_body": True}

    messages = await _call_app(scope, receive)

    assert messages[0]["status"] == 413
    assert delivered <= limit + chunk_size
    assert delivered < len(body)


async def test_reference_file_path_rejects_oversized_content_length_early(
    monkeypatch,
):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    limit = _body_limit()
    scope = _http_scope(
        "/api/session/abc/reference-file",
        {
            "content-length": str(limit + 1),
            "content-type": f"multipart/form-data; boundary={_BOUNDARY}",
        },
    )
    calls = 0

    async def receive():
        nonlocal calls
        calls += 1
        raise AssertionError("the body must not be read for reference-file either")

    messages = await _call_app(scope, receive)

    assert calls == 0
    assert messages[0]["status"] == 413


# ── Layer 2: exact per-file limit and cleanup ──────────────────────────


def test_file_one_byte_over_limit_returns_413_and_leaves_no_partial(
    monkeypatch, upload_dir
):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    payload = b"x" * (_file_limit() + 1)
    before = set(upload_dir.iterdir())

    response = client.post(
        "/api/upload", files={"file": ("big.wav", payload, "audio/wav")}
    )

    assert response.status_code == 413
    assert response.json()["detail"] == "File too large (1.0MB). Maximum is 1MB."
    assert set(upload_dir.iterdir()) == before
    assert sessions == {}


def test_partial_file_removed_when_stream_fails_midway(monkeypatch, upload_dir):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    calls = {"n": 0}
    original_read = StarletteUploadFile.read

    async def failing_read(self, size=-1):
        calls["n"] += 1
        if calls["n"] == 1:
            return await original_read(self, size)
        raise OSError("simulated read failure")

    monkeypatch.setattr(StarletteUploadFile, "read", failing_read)
    before = set(upload_dir.iterdir())
    failing_client = TestClient(app, raise_server_exceptions=False)

    response = failing_client.post(
        "/api/upload", files={"file": ("broken.wav", b"x" * 512_000, "audio/wav")}
    )

    assert response.status_code == 500
    assert set(upload_dir.iterdir()) == before
    assert sessions == {}


@pytest.mark.usefixtures("stub_r2_upload")
def test_file_exactly_at_limit_is_accepted(monkeypatch, upload_dir):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    payload = b"x" * _file_limit()

    response = client.post(
        "/api/upload", files={"file": ("exact.wav", payload, "audio/wav")}
    )

    assert response.status_code == 200, response.text
    stored = upload_dir / f"{response.json()['session_id']}.wav"
    assert stored.exists()
    assert stored.stat().st_size == _file_limit()


def test_reference_file_over_limit_returns_413_and_leaves_no_partial(
    monkeypatch, upload_dir
):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    session_id = _make_session()
    payload = b"x" * (_file_limit() + 1)
    before = set(upload_dir.iterdir())

    response = client.post(
        f"/api/session/{session_id}/reference-file",
        files={"file": ("ref.wav", payload, "audio/wav")},
    )

    assert response.status_code == 413
    assert response.json()["detail"] == "File too large (1.0MB). Maximum is 1MB."
    assert set(upload_dir.iterdir()) == before
    assert sessions[session_id].reference_path is None


def test_reference_file_exactly_at_limit_is_accepted(monkeypatch, upload_dir):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    session_id = _make_session()
    payload = b"x" * _file_limit()

    response = client.post(
        f"/api/session/{session_id}/reference-file",
        files={"file": ("ref.wav", payload, "audio/wav")},
    )

    assert response.status_code == 200, response.text
    stored = Path(response.json()["reference_path"])
    assert stored.exists()
    assert stored.stat().st_size == _file_limit()


def test_failed_reference_upload_preserves_previous_reference(
    monkeypatch, upload_dir
):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    session_id = _make_session()

    first = client.post(
        f"/api/session/{session_id}/reference-file",
        files={"file": ("ref.wav", b"ORIGINAL", "audio/wav")},
    )
    assert first.status_code == 200, first.text
    previous_path = Path(first.json()["reference_path"])

    second = client.post(
        f"/api/session/{session_id}/reference-file",
        files={"file": ("ref.wav", b"x" * (_file_limit() + 1), "audio/wav")},
    )

    assert second.status_code == 413
    assert previous_path.read_bytes() == b"ORIGINAL"
    assert sessions[session_id].reference_filename == "ref.wav"


# ── Preserved HTTP contract ────────────────────────────────────────────


def test_early_413_detail_contract_preserved(monkeypatch, upload_dir):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    payload = b"x" * (2 * _MIB)

    response = client.post(
        "/api/upload", files={"file": ("huge.wav", payload, "audio/wav")}
    )

    assert response.status_code == 413
    assert re.fullmatch(
        r"File too large \(\d+\.\dMB\)\. Maximum is 1MB\.",
        response.json()["detail"],
    )


def test_cors_headers_present_on_early_413(monkeypatch, upload_dir):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)
    payload = b"x" * (2 * _MIB)

    response = client.post(
        "/api/upload",
        files={"file": ("huge.wav", payload, "audio/wav")},
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 413
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_non_upload_path_is_not_body_limited(monkeypatch):
    monkeypatch.setattr(settings, "max_file_size_mb", 1)

    response = client.post(
        "/api/session/new",
        content=b"x" * (2 * _MIB),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code != 413


def test_request_max_body_size_patch_is_gone():
    from starlette.requests import Request

    assert not hasattr(Request, "max_body_size")
    assert not hasattr(app.state, "max_body_size")


@pytest.mark.usefixtures("stub_r2_upload")
def test_small_wav_upload_still_works(upload_dir):
    response = client.post(
        "/api/upload",
        files={"file": ("small.wav", _tiny_wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["original_filename"] == "small.wav"
    assert (upload_dir / f"{data['session_id']}.wav").exists()
