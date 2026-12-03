"""Upload body limit: early ASGI gate plus exact streaming writer.

FastAPI parses the whole multipart body (``await request.form()``) before a
route handler runs, so a size check inside the handler always happens after
the bytes were received and spooled to disk. The middleware is the early
rejection layer: it refuses an oversized ``Content-Length`` without touching
``receive`` and aborts a chunked or lying body once the real byte count
crosses the limit. ``stream_upload_to`` adds the exact per-file limit on the
handler side and guarantees a failed upload leaves no partial file behind.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

from fastapi import HTTPException
from starlette.datastructures import Headers, UploadFile
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from audiomind.config import settings

MIB = 1024 * 1024

# Multipart framing (boundaries, part headers, trailing CRLF) is not part of
# the uploaded file. The body gate tolerates this overhead so a file exactly
# at the limit is never rejected by the transport layer; the handler enforces
# the exact file limit afterwards.
MULTIPART_OVERHEAD_BYTES = 64 * 1024

_UPLOAD_CHUNK_BYTES = MIB


def file_limit_bytes() -> int:
    """Maximum accepted size of a single uploaded file."""
    return settings.max_file_size_mb * MIB


def body_limit_bytes() -> int:
    """Maximum accepted size of the whole request body."""
    return file_limit_bytes() + MULTIPART_OVERHEAD_BYTES


def too_large_detail(size_bytes: int) -> str:
    """The 413 ``detail`` contract shared by every upload surface."""
    size_mb = size_bytes / MIB
    return f"File too large ({size_mb:.1f}MB). Maximum is {settings.max_file_size_mb}MB."


class BodySizeLimitMiddleware:
    """Reject oversized upload bodies before the app buffers them.

    The mid-stream abort raises ``HTTPException(413)`` instead of a private
    exception on purpose: FastAPI wraps any other exception raised while it
    parses the body into ``HTTPException(400, "There was an error parsing the
    body")`` (``fastapi/routing.py``), which would silently turn an oversize
    upload into a 400. FastAPI re-raises ``HTTPException`` untouched, and its
    JSON handler keeps the exact ``{"detail": ...}`` contract.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        path_patterns: Iterable[str],
        overhead_bytes: int = MULTIPART_OVERHEAD_BYTES,
    ) -> None:
        self.app = app
        self._patterns = tuple(re.compile(pattern) for pattern in path_patterns)
        self.overhead_bytes = overhead_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self._is_limited(scope):
            await self.app(scope, receive, send)
            return

        limit = file_limit_bytes() + self.overhead_bytes
        headers = Headers(scope=scope)
        declared = headers.get("content-length")
        chunked = "chunked" in (headers.get("transfer-encoding") or "").lower()
        if declared is not None and not chunked:
            try:
                declared_bytes = int(declared)
            except ValueError:
                declared_bytes = -1
            if declared_bytes > limit:
                await self._send_413(send, declared_bytes)
                return

        seen = 0

        async def counting_receive() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise HTTPException(
                        status_code=413,
                        detail=too_large_detail(seen),
                    )
            return message

        await self.app(scope, counting_receive, send)

    def _is_limited(self, scope: Scope) -> bool:
        if scope["type"] != "http" or scope.get("method") != "POST":
            return False
        path = scope.get("path", "")
        return any(pattern.search(path) for pattern in self._patterns)

    async def _send_413(self, send: Send, seen: int) -> None:
        body = json.dumps({"detail": too_large_detail(seen)}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


async def stream_upload_to(file: UploadFile, target: Path) -> int:
    """Stream ``file`` into ``target`` enforcing the exact file limit.

    Returns the number of bytes written. On any failure (limit exceeded,
    I/O error, cancellation) the partial ``target`` is removed before the
    exception propagates. The caller owns closing ``file``.
    """
    limit = file_limit_bytes()
    total = 0
    try:
        with target.open("wb") as out:
            while chunk := await file.read(_UPLOAD_CHUNK_BYTES):
                total += len(chunk)
                if total > limit:
                    raise HTTPException(
                        status_code=413,
                        detail=too_large_detail(total),
                    )
                out.write(chunk)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return total
