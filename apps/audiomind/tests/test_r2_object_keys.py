"""R2 object keys and download URLs (R1.22k).

Session artifacts (masters, mixes, agent outputs, change reports) used to live
at keys built from the session id alone (``mixes/{sid}/{sid}_mix.wav``). With a
public bucket that made every user's audio reachable by anyone who knew a
session id. These tests pin the replacement contract:

* keys are ``{owner_id}/{session_id}/{uuid4}/...`` (``demo/`` for anonymous
  demo sessions), so they cannot be derived from the session id;
* the key that was written is stored and is the only one read back;
* no response ever carries a permanent public URL, only presigned URLs
  that expire in 15 minutes or less.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, "src")

import pytest

import audiomind.api.upload as upload_mod
from audiomind.api import batch, jobs, mastering
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.services import agent_jobs, mix_jobs, object_keys, storage

OWNER = "8b0d9c1e-1f2a-4b3c-9d4e-5f6a7b8c9d0e"
MAX_URL_SECONDS = 15 * 60
REPO = Path(__file__).resolve().parents[1]
#: SHA-256 of the production session id that scripts/master_probe.py used to
#: embed. Only the digest lives here, so this guard does not re-publish the id.
LEAKED_SESSION_ID_SHA256 = "c7055a5257a15818b7fb751ae6f6d2568320656acd4e4f4781a6b818b48e5182"
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every key written to R2; nothing reaches the network."""
    keys: list[str] = []

    def fake_upload(local_path: str, key: str, content_type: str = "audio/wav") -> str:
        keys.append(key)
        return key

    monkeypatch.setattr(storage, "upload_file", fake_upload)
    monkeypatch.setattr(
        storage, "presigned_url", lambda key, expires_in=MAX_URL_SECONDS: f"https://signed/{key}"
    )
    monkeypatch.setattr(mastering, "save_sessions", lambda *_a, **_k: None)
    snapshot = dict(upload_mod.sessions)
    yield keys
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


def _session(owner_id: str | None, *, is_demo: bool = False) -> SessionData:
    sid = str(uuid.uuid4())
    session = SessionData(session_id=sid, owner_id=owner_id, is_demo=is_demo)
    upload_mod.sessions[sid] = session
    return session


def _assert_unguessable(key: str, scope: str, session_id: str) -> None:
    parts = key.split("/")
    # Owner keys carry the opaque owner scope, never the id in clear (U2).
    expected = scope if scope in {"demo", "legacy"} else object_keys.owner_scope(scope)
    assert parts[0] == expected, key
    assert OWNER not in key, key
    assert parts[1] == session_id, key
    # The third segment is a fresh UUID4: unknowable from the session id.
    assert uuid.UUID(parts[2]).version == 4, key


def _wav(tmp_path: Path, name: str = "out.wav") -> str:
    path = tmp_path / name
    path.write_bytes(b"RIFF")
    return str(path)


# ── Every writer stamps an owner-scoped, unguessable key ──────────────────


def test_mix_delivery_key_is_owner_scoped_and_unguessable(captured, tmp_path) -> None:
    session = _session(OWNER)
    result = {"mix_path": _wav(tmp_path)}

    first = mix_jobs._deliver(dict(result), session.session_id)
    second = mix_jobs._deliver(dict(result), session.session_id)

    _assert_unguessable(first["r2_key"], OWNER, session.session_id)
    assert first["r2_key"] != second["r2_key"]
    assert captured == [first["r2_key"], second["r2_key"]]


def test_demo_session_keys_live_under_demo(captured, tmp_path) -> None:
    session = _session(None, is_demo=True)

    delivered = mix_jobs._deliver({"mix_path": _wav(tmp_path)}, session.session_id)

    _assert_unguessable(delivered["r2_key"], "demo", session.session_id)


def test_master_key_is_owner_scoped_and_stored_on_the_session(captured, tmp_path) -> None:
    session = _session(OWNER)

    key = asyncio.run(mastering._persist_master_to_r2(session, _wav(tmp_path)))

    assert key is not None
    _assert_unguessable(key, OWNER, session.session_id)
    assert session.master_r2_key == key == captured[-1]


def test_album_master_key_is_owner_scoped_and_stored_on_the_session(
    captured, tmp_path
) -> None:
    session = _session(OWNER)

    asyncio.run(batch._persist_album_master_to_r2(session, _wav(tmp_path)))

    assert session.master_r2_key == captured[-1]
    _assert_unguessable(captured[-1], OWNER, session.session_id)


@pytest.mark.parametrize("kind", ["mix", "master"])
def test_agent_output_key_is_owner_scoped(captured, tmp_path, kind: str) -> None:
    session = _session(OWNER)

    asset = agent_jobs._upload(kind, _wav(tmp_path, f"{kind}.wav"), session.session_id)

    assert asset is not None
    _assert_unguessable(asset["r2_key"], OWNER, session.session_id)


def test_no_writer_builds_a_key_from_the_session_id_alone() -> None:
    """The legacy prefixes must not come back through a new call site."""
    legacy = re.compile(r'build_key\(\s*"(mixes|masters|reports|originals)"')
    offenders = [
        f"{path.relative_to(REPO)}: {match.group(0)}"
        for path in (REPO / "src").rglob("*.py")
        for match in legacy.finditer(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


# ── No response carries a permanent public URL ────────────────────────────


@pytest.fixture
def public_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    """Even with a public bucket configured, only presigned URLs go out."""
    monkeypatch.setattr(settings, "r2_public_url", "https://pub-test.r2.dev")
    monkeypatch.setattr(
        storage,
        "presigned_url",
        lambda key, expires_in=MAX_URL_SECONDS: f"https://acct.r2.cloudflarestorage.com/{key}?X-Amz-Expires={expires_in}",
    )


def _completed(result: dict[str, Any]) -> Any:
    return SimpleNamespace(status="completed", result=result)


def _no_public_url(payload: Any) -> None:
    text = json.dumps(payload)
    assert "r2.dev" not in text
    assert "pub-test" not in text
    assert "r2.cloudflarestorage.com" in text


def test_mix_job_download_url_is_presigned(public_bucket) -> None:
    _no_public_url(jobs._fresh_download(_completed({"r2_key": "o/s/u/mix.wav"})))


def test_stem_job_urls_are_presigned(public_bucket) -> None:
    record = _completed({"stems": [{"name": "vocals", "r2_key": "o/s/u/vocals.wav"}]})
    _no_public_url(jobs._fresh_stem_urls(record))


def test_agent_job_urls_are_presigned(public_bucket) -> None:
    record = _completed({"audio": {"mix": {"r2_key": "o/s/u/mix.wav"}}})
    _no_public_url(jobs._fresh_agent_assets(record))


def test_storage_has_no_public_url_builder() -> None:
    assert not hasattr(storage, "public_url")


# ── Presigned URLs expire in 15 minutes or less ──────────────────────────


@pytest.mark.parametrize("requested", [None, 60, 3600, 86400])
def test_presigned_urls_never_outlive_fifteen_minutes(
    monkeypatch: pytest.MonkeyPatch, requested: int | None
) -> None:
    seen: list[int] = []

    class _Client:
        def generate_presigned_url(self, _op: str, **kwargs: Any) -> str:
            seen.append(kwargs["ExpiresIn"])
            return "https://signed"

    monkeypatch.setattr(storage, "get_s3_client", lambda: _Client())

    if requested is None:
        storage.presigned_url("k")
    else:
        storage.presigned_url("k", expires_in=requested)

    assert 0 < seen[0] <= MAX_URL_SECONDS


# ── No production bucket URL or object key in the repository ─────────────


def test_repository_carries_no_public_bucket_url_or_production_key() -> None:
    hits = []
    for root in ("src", "scripts"):
        for path in (REPO / root).rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            leaked = any(
                hashlib.sha256(m.encode()).hexdigest() == LEAKED_SESSION_ID_SHA256
                for m in _UUID.findall(text)
            )
            if "r2.dev" in text or leaked:
                hits.append(str(path.relative_to(REPO)))
    assert hits == []
