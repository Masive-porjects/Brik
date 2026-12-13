"""Bloque 3B B3: signed media URLs of a project (``GET /projects/{id}/media``).

The Studio players stop using blobs: they ask this route for a short-lived URL
signed for R2 and re-sign on a 403 or on expiry. The route resolves the key on
the server (an asset row, or the project's open DSP session), checks it lies in
the caller's opaque scope BEFORE signing, and never answers with a key.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from audiomind.api import mastering
from audiomind.api import upload as upload_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import PresetMasterEntry, ProcessingStatus, SessionData
from audiomind.services import object_keys, storage
from tests.test_my_beats import FakeS3
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)

client = TestClient(app)

PROJECT = "11111111-1111-4111-8111-111111111111"
ASSET = "22222222-2222-4222-8222-222222222222"


class R2(FakeS3):
    """The beats fake plus ``upload_file`` (the reference upload)."""

    def __init__(self) -> None:
        super().__init__()
        self.uploads: list[str] = []
        self.signed_params: list[dict[str, str]] = []

    def generate_presigned_url(
        self, op: str, Params: dict[str, str], ExpiresIn: int  # noqa: N803
    ) -> str:
        self.signed_params.append(dict(Params))
        return super().generate_presigned_url(op, Params, ExpiresIn)

    def upload_file(
        self, local_path: str, bucket: str, key: str, ExtraArgs: Any = None  # noqa: N803
    ) -> None:
        self.uploads.append(key)
        self.objects[key] = Path(local_path).read_bytes()


@pytest.fixture
def r2(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> R2:
    fake = R2()
    monkeypatch.setattr(storage, "get_s3_client", lambda: fake)
    monkeypatch.setattr(settings, "output_dir", tmp_path)
    return fake


@pytest.fixture
def db(fake_db: _FakeClient) -> _FakeClient:  # noqa: F811  (the shared fixture)
    return fake_db


@pytest.fixture(autouse=True)
def _clean_sessions() -> Iterator[None]:
    before = set(upload_mod.sessions)
    yield
    for sid in set(upload_mod.sessions) - before:
        upload_mod.sessions.pop(sid, None)


def _original_key(owner: str = "user-a") -> str:
    return object_keys.project_asset_key(owner, PROJECT, "original", f"{ASSET}.wav")


def _seed(db: _FakeClient, *, owner: str = "user-a", **project: Any) -> None:
    db.tables["projects"].append({"id": PROJECT, "user_id": owner, "name": "P", **project})
    db.tables["audio_assets"].append(
        {
            "id": ASSET,
            "project_id": PROJECT,
            "user_id": owner,
            "kind": "original",
            "r2_key": _original_key(owner),
            "media_hash": "a" * 64,
        }
    )


def _open_session(owner: str = "user-a", **fields: Any) -> SessionData:
    values: dict[str, Any] = {
        "session_id": str(uuid.uuid4()),
        "owner_id": owner,
        "is_demo": False,
        "status": ProcessingStatus.UPLOADED,
        "project_id": PROJECT,
        "project_asset_id": ASSET,
        "original_r2_key": _original_key(owner),
    }
    values.update(fields)
    session = SessionData(**values)
    upload_mod.sessions[session.session_id] = session
    return session


def _session_key(session: SessionData, kind: str = "master") -> str:
    return object_keys.session_object_key(
        session.session_id, session.owner_id, False, kind, f"{kind}.wav"
    )


def _media(token: str = "tok_a", **params: str) -> Any:
    return client.get(f"/api/projects/{PROJECT}/media", params=params, headers=_auth(token))


def _media_download(token: str = "tok_a", **params: str) -> Any:
    return client.get(
        f"/api/projects/{PROJECT}/media/download", params=params, headers=_auth(token)
    )


def test_signs_only_owner_scoped_keys(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    session = _open_session()
    master_key = _session_key(session)
    session.preset_masters["fuego"] = PresetMasterEntry(
        preset_id="fuego", source="original", r2_key=master_key, status="completed"
    )

    original = _media(kind="original")
    master = _media(kind="master", preset_id="fuego", source="original")
    by_asset = _media(asset_id=ASSET)

    assert original.status_code == 200, original.text
    assert master.status_code == 200, master.text
    assert by_asset.status_code == 200, by_asset.text
    assert r2.presigned == [_original_key(), master_key, _original_key()]

    # A key outside the caller's scope is never signed: a rewritten asset row
    # and a session pointing at another user's object both answer 404.
    r2.presigned.clear()
    db.tables["audio_assets"][0]["r2_key"] = _original_key("user-b")
    session.original_r2_key = _original_key("user-b")

    assert _media(asset_id=ASSET).status_code == 404
    assert _media(kind="original").status_code == 404
    assert r2.presigned == []


def test_preset_not_uploaded_is_409(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    session = _open_session()
    session.preset_masters["fuego"] = PresetMasterEntry(
        preset_id="fuego", source="original", status="processing"
    )

    rendering = _media(kind="master", preset_id="fuego")
    never_asked = _media(kind="master", preset_id="claridad")

    assert rendering.status_code == 409
    assert rendering.json()["detail"] == "not_ready"
    assert never_asked.status_code == 409
    assert never_asked.json()["detail"] == "not_ready"
    assert r2.presigned == []


def test_other_source_entry_is_409(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    session = _open_session()
    session.preset_masters["fuego"] = PresetMasterEntry(
        preset_id="fuego", source="mix", r2_key=_session_key(session), status="completed"
    )

    resp = _media(kind="master", preset_id="fuego", source="original")

    assert resp.status_code == 409
    assert resp.json()["detail"] == "not_ready"
    assert r2.presigned == []


def test_mix_is_signed_only_once_delivered(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    session = _open_session()
    mix_key = _session_key(session, "mix")

    assert _media(kind="mix").status_code == 409

    session.mix_r2_key = mix_key
    session.mix_status = "completed"
    resp = _media(kind="mix")

    assert resp.status_code == 200, resp.text
    assert r2.presigned == [mix_key]


def test_without_an_open_session_is_409(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    _open_session(owner="user-b")  # another user's session of the same project id

    resp = _media(kind="original")

    assert resp.status_code == 409
    assert resp.json()["detail"] == "session_not_open"
    assert r2.presigned == []


@pytest.mark.usefixtures("as_admin")
def test_download_signs_an_attachment_with_a_readable_name(db: _FakeClient, r2: R2) -> None:
    # A signed URL is cross-origin, so the browser ignores the <a download>
    # attribute: only the storage response header can make it save the file.
    _seed(db)
    session = _open_session()
    master_key = _session_key(session)
    session.preset_masters["fuego"] = PresetMasterEntry(
        preset_id="fuego", source="original", r2_key=master_key, status="completed"
    )
    session.stem_r2_keys = {"vocals": _session_key(session, "stems")}
    session.mix_status = "completed"
    session.mix_r2_key = _session_key(session, "mix")

    answers = [
        _media_download(kind="stem", stem="vocals"),
        _media_download(kind="master", preset_id="fuego"),
        _media_download(kind="mix"),
        _media_download(kind="original"),
        _media_download(asset_id=ASSET),
    ]

    assert [a.status_code for a in answers] == [200] * 5, [a.text for a in answers]
    assert [p.get("ResponseContentDisposition") for p in r2.signed_params] == [
        'attachment; filename="vocals.wav"',
        'attachment; filename="master_fuego.wav"',
        'attachment; filename="mix.wav"',
        'attachment; filename="original.wav"',
        'attachment; filename="original.wav"',
    ]


def test_playback_url_has_no_attachment_header(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    _open_session()

    assert _media(kind="original").status_code == 200
    assert _media(kind="original", download="false").status_code == 200
    assert all("ResponseContentDisposition" not in p for p in r2.signed_params)
    assert len(r2.signed_params) == 2


def test_the_playback_route_never_signs_an_attachment(db: _FakeClient, r2: R2) -> None:
    # Owner rule (2026-12-12): a common user listens but downloads nothing.
    # Saving a file goes through /media/download (admin only); the playback
    # route ignores a download flag instead of signing an attachment.
    _seed(db)
    _open_session()

    resp = _media(kind="original", download="true")

    assert resp.status_code == 200, resp.text
    assert [p.get("ResponseContentDisposition") for p in r2.signed_params] == [None]


def test_reference_uploaded_once_then_signed(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    session = _open_session()

    assert _media(kind="reference", preset_id="universal").status_code == 409

    local = mastering._reference_output_path(session.session_id, "universal")
    local.write_bytes(b"RIFF-reference")
    first = _media(kind="reference", preset_id="universal")
    second = _media(kind="reference", preset_id="universal")

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert len(r2.uploads) == 1
    key = r2.uploads[0]
    assert r2.objects[key] == b"RIFF-reference"
    assert object_keys.belongs_to_owner(key, "user-a")
    info = object_keys.parse_asset_key(key)
    assert info is not None and info.role == "reference" and info.preset_id == "universal"
    assert session.session_id not in key
    assert r2.presigned == [key, key]


def test_reference_of_an_unknown_preset_is_422(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    _open_session()

    assert _media(kind="reference", preset_id="../etc").status_code == 422
    assert _media(kind="reference", preset_id="nope").status_code == 422
    assert r2.uploads == [] and r2.presigned == []


def test_url_host_is_r2_not_api(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    _open_session()

    resp = _media(kind="original")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"url", "expires_in"}
    assert urlparse(body["url"]).hostname == "r2.test"
    assert 0 < body["expires_in"] <= storage.MAX_PRESIGNED_READ_SECONDS
    assert "r2_key" not in resp.text


def test_soft_deleted_project_is_404(db: _FakeClient, r2: R2) -> None:
    _seed(db, deleted_at="2026-12-01T00:00:00+00:00")
    _open_session()

    assert _media(kind="original").status_code == 404
    assert _media(asset_id=ASSET).status_code == 404
    assert r2.presigned == []


def test_foreign_project_is_404(db: _FakeClient, r2: R2) -> None:
    _seed(db)
    _open_session()

    assert _media("tok_b", kind="original").status_code == 404
    assert _media("tok_b", asset_id=ASSET).status_code == 404
    assert r2.presigned == []


def test_unknown_or_foreign_asset_is_404(db: _FakeClient, r2: R2) -> None:
    _seed(db)

    assert _media(asset_id=str(uuid.uuid4())).status_code == 404
    assert _media(asset_id="../x").status_code == 404
    assert r2.presigned == []


def test_master_without_preset_is_the_current_master(db: _FakeClient, r2: R2) -> None:
    """A master rendered with the user's own parameters (no preset) plays too."""
    _seed(db)
    session = _open_session()

    before = _media(kind="master")
    master_key = _session_key(session)
    session.master_r2_key = master_key
    session.status = ProcessingStatus.COMPLETED
    after = _media(kind="master")

    assert before.status_code == 409
    assert before.json()["detail"] == "not_ready"
    assert after.status_code == 200, after.text
    assert r2.presigned == [master_key]
