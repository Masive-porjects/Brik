"""Phase 1 of docs/design/studio-projects.md: a DSP session bound to a project.

``POST /api/projects/{id}/session`` opens (or reuses) the backend DSP session
for the project's original asset WITHOUT the browser uploading the audio
again: the session points at the asset's R2 object and the backend downloads
it. Ownership comes from the project row; the response never names an R2 key.
"""

from __future__ import annotations

import io
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

import audiomind.api.project_sessions as project_sessions
from audiomind.api import upload as upload_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import ProcessingStatus
from audiomind.services import object_keys, storage
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)

client = TestClient(app)


@pytest.fixture
def db(fake_db: _FakeClient) -> _FakeClient:  # noqa: F811  (the shared fixture)
    return fake_db

PROJECT = "11111111-1111-4111-8111-111111111111"
ASSET = "22222222-2222-4222-8222-222222222222"
def _key() -> str:
    """The original's minted key (built after conftest installs the test secret)."""
    return object_keys.project_asset_key("user-a", PROJECT, "original", f"{ASSET}.wav")


def _wav_bytes() -> bytes:
    buffer = io.BytesIO()
    sf.write(buffer, np.zeros((4410, 2), dtype=np.float32), 44100, format="WAV")
    return buffer.getvalue()


class _R2:
    def __init__(self) -> None:
        self.downloads: list[str] = []
        self.fail = False

    def download_to(self, key: str, local_path: str) -> str:
        self.downloads.append(key)
        if self.fail:
            raise storage.StorageError("R2 unavailable")
        with open(local_path, "wb") as fh:
            fh.write(_wav_bytes())
        return local_path


@pytest.fixture
def r2(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> _R2:
    fake = _R2()
    monkeypatch.setattr(storage, "download_to", fake.download_to)
    monkeypatch.setattr(settings, "upload_dir", tmp_path)
    # Analysis is exercised on its own below; here it must not race the asserts.
    monkeypatch.setattr(project_sessions, "_schedule_analysis", lambda *_a: None)
    return fake


@pytest.fixture(autouse=True)
def _clean_sessions() -> Any:
    before = set(upload_mod.sessions)
    yield
    for sid in set(upload_mod.sessions) - before:
        upload_mod.sessions.pop(sid, None)


def _seed(db: _FakeClient, *, owner: str = "user-a", asset: dict[str, Any] | None = None) -> None:
    db.tables["projects"].append({"id": PROJECT, "user_id": owner, "name": "P"})
    row = {
        "id": ASSET,
        "project_id": PROJECT,
        "user_id": owner,
        "kind": "original",
        "r2_key": _key(),
        "media_hash": "a" * 64,
        "original_filename": "toma.wav",
        "created_at": "2026-12-01T00:00:00+00:00",
    }
    if asset:
        row.update(asset)
    db.tables["audio_assets"].append(row)


def _open(token: str = "tok_a") -> Any:
    return client.post(f"/api/projects/{PROJECT}/session", headers=_auth(token))


def test_the_owner_opens_a_session_on_the_project_original(db: _FakeClient, r2: _R2) -> None:
    _seed(db)

    resp = _open()

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["project_id"] == PROJECT
    assert body["asset_id"] == ASSET
    assert body["reused"] is False
    assert "r2_key" not in resp.text and _key() not in resp.text
    session = upload_mod.sessions[body["session_id"]]
    assert session.owner_id == "user-a"
    assert session.is_demo is False
    assert session.original_r2_key == _key()
    assert session.project_id == PROJECT
    assert session.project_asset_id == ASSET
    assert session.original_filename == "toma.wav"
    assert session.status == ProcessingStatus.ANALYZING
    assert session.original_path and open(session.original_path, "rb").read() == _wav_bytes()
    assert r2.downloads == [_key()]


def test_a_second_call_reuses_the_live_session(db: _FakeClient, r2: _R2) -> None:
    _seed(db)
    first = _open().json()

    resp = _open()

    assert resp.status_code == 200, resp.text
    assert resp.json()["session_id"] == first["session_id"]
    assert resp.json()["reused"] is True
    assert r2.downloads == [_key()]


def test_a_newer_original_opens_a_new_session(db: _FakeClient, r2: _R2) -> None:
    _seed(db)
    first = _open().json()
    newer = "33333333-3333-4333-8333-333333333333"
    db.tables["audio_assets"].append(
        dict(
            db.tables["audio_assets"][0],
            id=newer,
            r2_key=object_keys.project_asset_key("user-a", PROJECT, "original", f"{newer}.wav"),
            created_at="2026-12-02T00:00:00+00:00",
        )
    )

    resp = _open()

    assert resp.status_code == 201
    assert resp.json()["session_id"] != first["session_id"]
    assert resp.json()["asset_id"] == newer


def test_another_users_project_is_404_and_creates_nothing(db: _FakeClient, r2: _R2) -> None:
    _seed(db)
    before = set(upload_mod.sessions)

    resp = _open("tok_b")

    assert resp.status_code == 404
    assert set(upload_mod.sessions) == before
    assert r2.downloads == []


def test_a_project_without_an_original_is_409(db: _FakeClient, r2: _R2) -> None:
    db.tables["projects"].append({"id": PROJECT, "user_id": "user-a", "name": "P"})

    assert _open().status_code == 409
    assert r2.downloads == []


def test_an_original_whose_upload_was_never_confirmed_is_409(
    db: _FakeClient, r2: _R2
) -> None:
    _seed(db, asset={"media_hash": None})

    assert _open().status_code == 409
    assert r2.downloads == []


def test_an_unreachable_original_is_502_and_leaves_no_session(
    db: _FakeClient, r2: _R2, tmp_path: Any
) -> None:
    _seed(db)
    r2.fail = True
    before = set(upload_mod.sessions)

    resp = _open()

    assert resp.status_code == 502
    assert _key() not in resp.text
    assert set(upload_mod.sessions) == before
    assert list(tmp_path.iterdir()) == []


def test_an_unpersisted_session_is_503_and_rolled_back(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed(db)
    monkeypatch.setattr(project_sessions, "persist_session_confirmed", lambda *_a: False)
    before = set(upload_mod.sessions)

    resp = _open()

    assert resp.status_code == 503
    assert set(upload_mod.sessions) == before
    assert list(tmp_path.iterdir()) == []


def test_the_session_is_usable_by_its_owner_only(db: _FakeClient, r2: _R2) -> None:
    _seed(db)
    sid = _open().json()["session_id"]

    assert client.get(f"/api/session/{sid}", headers=_auth("tok_a")).status_code == 200
    assert client.get(f"/api/session/{sid}", headers=_auth("tok_b")).status_code == 404


def test_analysis_finishes_the_session_unless_it_was_reset(
    db: _FakeClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from audiomind.services import session_fencing

    fake = _R2()
    monkeypatch.setattr(storage, "download_to", fake.download_to)
    monkeypatch.setattr(settings, "upload_dir", tmp_path)
    monkeypatch.setattr(project_sessions, "_schedule_analysis", lambda *_a: None)
    _seed(db)
    session = upload_mod.sessions[_open().json()["session_id"]]
    token = session_fencing.snapshot(session)
    monkeypatch.setattr(project_sessions, "_analyze", lambda _path: "ANALYSIS")

    project_sessions._finish_analysis(session, token)

    assert session.status == ProcessingStatus.UPLOADED
    assert session.analysis == "ANALYSIS"

    session.status = ProcessingStatus.ANALYZING
    session.analysis = None
    session_fencing.invalidate(session.session_id)
    project_sessions._finish_analysis(session, token)

    assert session.status == ProcessingStatus.ANALYZING
    assert session.analysis is None


def test_an_asset_row_pointing_outside_its_project_is_409(db: _FakeClient, r2: _R2) -> None:
    # RLS lets a user write any r2_key into their own asset row; the session must
    # only ever read the key the presign minted for THIS project and asset.
    _seed(db, asset={"r2_key": "projects/someone-else/original/other.wav"})

    resp = _open()

    assert resp.status_code == 409
    assert r2.downloads == []


def test_an_unpersisted_session_is_forgotten_in_the_store_too(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A row may have landed despite the failed confirmation (timeout after the
    # commit): the rollback must delete it, as the upload rollback does.
    _seed(db)
    forgotten: list[str] = []

    def fake_forget(store: dict[str, Any], session_id: str) -> bool:
        forgotten.append(session_id)
        store.pop(session_id, None)
        return True

    monkeypatch.setattr(project_sessions, "persist_session_confirmed", lambda *_a: False)
    monkeypatch.setattr(project_sessions, "forget_session", fake_forget, raising=False)

    assert _open().status_code == 503
    assert len(forgotten) == 1


@pytest.mark.parametrize("foreign", ["other_user_same_layout", "unscoped_minted_layout"])
def test_an_original_key_outside_the_owners_scope_is_409(
    db: _FakeClient, r2: _R2, foreign: str
) -> None:
    # Bloque 3B S2a: the right project and asset in the key are not enough; the
    # key must lie in the HMAC scope of the asset's owner.
    key = {
        "other_user_same_layout": object_keys.project_asset_key(
            "user-b", PROJECT, "original", f"{ASSET}.wav"
        ),
        "unscoped_minted_layout": f"projects/{PROJECT}/original/{ASSET}.wav",
    }[foreign]
    _seed(db, asset={"r2_key": key})

    resp = _open()

    assert resp.status_code == 409
    assert r2.downloads == []
