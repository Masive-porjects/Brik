"""preview-30s P2-U1: ``GET /session/{id}/download-url/wav`` (S8, S10).

The full master is delivered through a signed R2 URL instead of a 57 MB
stream through the container. These tests pin:

* the route is dark while ``AUDIOMIND_PREVIEW_30S`` is off (404);
* its authorization is exactly the one of ``/download``: a non-owner, a
  non-admin and a caller without the license get the same answer there;
* it signs the preset entry's own R2 key, as an attachment named like the
  ``/download`` file;
* a master with no durable key is uploaded first and its key stamped;
* an unknown preset is a 404 (same precedence as ``/download``);
* no R2, a failed upload or a failed signature is a 503 (the studio then
  falls back to ``/download``, which stays unchanged).

Isolation follows ``test_preview_slice.py`` and
``test_preset_master_source.py``: in-memory sessions, an in-memory bucket and
a stubbed ``storage.presigned_url``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.api import ab_review
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import PresetMasterEntry, SessionData
from audiomind.services import session_fencing, storage
from tests.test_session_fencing import FakeR2

client = TestClient(app, headers={"Authorization": "Bearer test-owner"})

K_FUEGO = "scope/sid/u-1/masters/fuego_mastered.wav"
MASTER_BYTES = b"RIFF-full-master-bytes"


class Signer:
    """Stub of ``storage.presigned_url`` that records what it signed."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = False

    def __call__(self, key: str, **kwargs: Any) -> str:
        if self.fail:
            raise storage.StorageError("presign failed")
        self.calls.append((key, kwargs))
        return f"https://r2.test/{key}?signed=1"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    sessions.clear()
    monkeypatch.setattr(settings, "preview_30s", True)
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    (tmp_path / "outputs").mkdir(parents=True, exist_ok=True)
    # The conftest world is "R2 not configured"; this route needs a bucket.
    for field, value in zip(
        ("r2_endpoint", "r2_access_key_id", "r2_secret_access_key", "r2_bucket"),
        ("https://acct.example", "id", "secret", "bucket"),
        strict=True,
    ):
        monkeypatch.setattr(settings, field, value)
    app.dependency_overrides[ab_review.caller_is_admin] = lambda: True
    yield
    app.dependency_overrides.pop(ab_review.caller_is_admin, None)
    sessions.clear()


@pytest.fixture(autouse=True)
def r2(monkeypatch: pytest.MonkeyPatch) -> FakeR2:
    fake = FakeR2()
    monkeypatch.setattr(storage, "upload_file", fake.upload_file)
    return fake


@pytest.fixture(autouse=True)
def signer(monkeypatch: pytest.MonkeyPatch) -> Signer:
    stub = Signer()
    monkeypatch.setattr(storage, "presigned_url", stub)
    return stub


def _register(
    tmp_path: Path, *, owner_id: str = DEV_USER_ID, r2_key: str | None = K_FUEGO
) -> str:
    sid = str(uuid.uuid4())
    master = tmp_path / "outputs" / f"{sid}_fuego_mastered.wav"
    master.write_bytes(MASTER_BYTES)
    sessions[sid] = SessionData(
        session_id=sid,
        owner_id=owner_id,
        original_filename="mi tema.wav",
    )
    sessions[sid].preset_masters["fuego"] = PresetMasterEntry(
        preset_id="fuego",
        output_path=str(master.resolve()),
        r2_key=r2_key,
        status="completed",
        progress=1.0,
    )
    return sid


def _url(sid: str, preset_id: str | None = "fuego") -> str:
    query = f"?preset_id={preset_id}" if preset_id else ""
    return f"/api/session/{sid}/download-url/wav{query}"


def _download(sid: str, preset_id: str = "fuego") -> str:
    return f"/api/session/{sid}/download/wav?preset_id={preset_id}"


# ── flag and guards ─────────────────────────────────────────────────────


def test_the_route_is_dark_while_the_flag_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, signer: Signer
) -> None:
    monkeypatch.setattr(settings, "preview_30s", False)
    sid = _register(tmp_path)

    res = client.get(_url(sid))

    assert res.status_code == 404
    assert res.json() == {"detail": "Preview is not enabled"}
    assert signer.calls == []


def test_a_non_owner_is_refused_exactly_like_download(
    tmp_path: Path, signer: Signer
) -> None:
    sid = _register(tmp_path, owner_id="someone-else")

    res = client.get(_url(sid))
    legacy = client.get(_download(sid))

    assert res.status_code == 404
    assert (res.status_code, res.json()) == (legacy.status_code, legacy.json())
    assert signer.calls == []


def test_a_non_admin_is_refused_exactly_like_download(
    tmp_path: Path, signer: Signer
) -> None:
    app.dependency_overrides[ab_review.caller_is_admin] = lambda: False
    sid = _register(tmp_path)

    res = client.get(_url(sid))
    legacy = client.get(_download(sid))

    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "admin_required"
    assert (res.status_code, res.json()) == (legacy.status_code, legacy.json())
    assert signer.calls == []


def test_the_license_applies_like_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, signer: Signer
) -> None:
    monkeypatch.setattr(settings, "license_key", "lic-123")
    sid = _register(tmp_path)

    refused = client.get(_url(sid))
    legacy = client.get(_download(sid))
    allowed = client.get(_url(sid), headers={"X-License-Key": "lic-123"})

    assert refused.status_code == 403
    assert (refused.status_code, refused.json()) == (legacy.status_code, legacy.json())
    assert allowed.status_code == 200, allowed.text


# ── delivery ────────────────────────────────────────────────────────────


def test_it_signs_the_preset_entry_key_as_an_attachment(
    tmp_path: Path, r2: FakeR2, signer: Signer
) -> None:
    sid = _register(tmp_path)

    res = client.get(_url(sid))

    assert res.status_code == 200, res.text
    body = res.json()
    assert body == {
        "url": f"https://r2.test/{K_FUEGO}?signed=1",
        "filename": "Mi_temaMasterizado.wav",
        "expires_in": storage.MAX_PRESIGNED_READ_SECONDS,
        "size_bytes": len(MASTER_BYTES),
    }
    assert signer.calls == [
        (
            K_FUEGO,
            {
                "expires_in": storage.MAX_PRESIGNED_READ_SECONDS,
                "attachment_name": "Mi_temaMasterizado.wav",
            },
        )
    ]
    # The key already existed: nothing was uploaded again.
    assert r2.uploads == []


def test_a_master_without_a_durable_key_is_uploaded_first(
    tmp_path: Path, r2: FakeR2, signer: Signer
) -> None:
    sid = _register(tmp_path, r2_key=None)

    res = client.get(_url(sid))

    assert res.status_code == 200, res.text
    assert len(r2.uploads) == 1
    key, data = r2.uploads[0]
    assert data == MASTER_BYTES
    assert key.endswith("/masters/fuego_mastered.wav")
    # The entry now names the uploaded copy; the active master did not move.
    assert sessions[sid].preset_masters["fuego"].r2_key == key
    assert sessions[sid].master_r2_key is None
    assert sessions[sid].mastered_path is None
    assert signer.calls[0][0] == key
    assert res.json()["url"] == f"https://r2.test/{key}?signed=1"


def test_the_legacy_master_is_signed_and_persisted_without_a_preset(
    tmp_path: Path, r2: FakeR2, signer: Signer
) -> None:
    sid = _register(tmp_path)
    master = tmp_path / "outputs" / f"{sid}_mastered.wav"
    master.write_bytes(MASTER_BYTES)
    sessions[sid].mastered_path = str(master.resolve())

    res = client.get(_url(sid, preset_id=None))

    assert res.status_code == 200, res.text
    assert len(r2.uploads) == 1
    key = r2.uploads[0][0]
    assert sessions[sid].master_r2_key == key
    assert res.json()["url"] == f"https://r2.test/{key}?signed=1"


def test_an_unknown_preset_is_a_404_like_download(tmp_path: Path, signer: Signer) -> None:
    sid = _register(tmp_path)

    res = client.get(_url(sid, preset_id="nope"))
    legacy = client.get(_download(sid, preset_id="nope"))

    assert res.status_code == 404
    assert res.json() == {"detail": "No mastered audio available. Process first."}
    assert (res.status_code, res.json()) == (legacy.status_code, legacy.json())
    assert signer.calls == []


# ── R2 failures: 503, so the studio falls back to /download ─────────────


def test_a_failed_upload_is_a_503(tmp_path: Path, r2: FakeR2, signer: Signer) -> None:
    r2.fail_upload = True
    sid = _register(tmp_path, r2_key=None)

    res = client.get(_url(sid))

    assert res.status_code == 503
    assert "download/wav" in res.json()["detail"]
    assert sessions[sid].preset_masters["fuego"].r2_key is None
    assert signer.calls == []
    # The legacy route still serves the file.
    legacy = client.get(_download(sid))
    assert legacy.status_code == 200
    assert legacy.content == MASTER_BYTES


def test_r2_not_configured_is_a_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2, signer: Signer
) -> None:
    monkeypatch.setattr(settings, "r2_bucket", "")
    sid = _register(tmp_path)

    res = client.get(_url(sid))

    assert res.status_code == 503
    assert r2.uploads == []
    assert signer.calls == []


def test_a_failed_signature_is_a_503(tmp_path: Path, signer: Signer) -> None:
    signer.fail = True
    sid = _register(tmp_path)

    res = client.get(_url(sid))

    assert res.status_code == 503


# ── a newer master published during the legacy upload (verifier B1) ─────

def _legacy_session_mid_render(tmp_path: Path) -> tuple[str, Path]:
    """A legacy master without a durable key, while a /process that started
    BEFORE the delivery request renders a newer one (it holds the active
    generation the delivery snapshot then copies)."""
    sid = _register(tmp_path)
    old = tmp_path / "outputs" / f"{sid}_mastered.wav"
    old.write_bytes(b"OLD-MASTER")
    sessions[sid].mastered_path = str(old.resolve())
    session_fencing.acquire(sessions[sid])
    return sid, tmp_path / "outputs" / f"{sid}_new_mastered.wav"


def _publish_newer_master(sid: str, new: Path) -> None:
    new.write_bytes(b"NEW-MASTER")
    sessions[sid].mastered_path = str(new.resolve())
    sessions[sid].master_r2_key = "key-of-the-new-master"


def test_an_old_master_upload_never_takes_the_key_of_a_newer_master(
    tmp_path: Path, r2: FakeR2, signer: Signer
) -> None:
    sid, new = _legacy_session_mid_render(tmp_path)
    r2.on_upload = lambda _key: _publish_newer_master(sid, new)

    res = client.get(_url(sid, preset_id=None))

    assert sessions[sid].mastered_path == str(new.resolve())
    assert sessions[sid].master_r2_key == "key-of-the-new-master"
    # The old bytes are not the master any more: no URL for them; the studio
    # falls back to the streamed download, which serves the new master.
    assert res.status_code == 503
    assert signer.calls == []


def test_a_failed_old_master_upload_never_clears_the_key_of_a_newer_master(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, signer: Signer
) -> None:
    sid, new = _legacy_session_mid_render(tmp_path)

    def publish_then_fail(local_path: str, key: str, content_type: str = "audio/wav") -> str:
        _publish_newer_master(sid, new)
        raise storage.StorageError("R2 upload failed")

    monkeypatch.setattr(storage, "upload_file", publish_then_fail)

    res = client.get(_url(sid, preset_id=None))

    assert res.status_code == 503
    assert sessions[sid].master_r2_key == "key-of-the-new-master"
