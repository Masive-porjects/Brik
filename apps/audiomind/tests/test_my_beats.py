"""Bloque 3B unit B6: "Mis beats", a per-user collection of SongStarter beats.

A saved beat lives in R2 under the caller's opaque scope
(``{owner_scope}/beats/{beat_id}/beat.wav`` + ``beat.json``), never on the
container disk, so it survives a restart. Listing reads only the caller's
prefix, audio is served through a short-lived signed URL, delete writes a
tombstone (objects are kept: physical deletion stays OFF), and a beat can be
attached to a project as a confirmed ``kind='original'`` asset that opens a
DSP session.

The R2 stand-in is shaped like the boto3 client and installed behind
``storage.get_s3_client``, so the real storage helpers run end to end.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

import audiomind.api.project_sessions as project_sessions
from audiomind.api import upload as upload_mod
from audiomind.config import PRODUCTION_R2_BUCKET, settings
from audiomind.main import app
from audiomind.services import object_keys, storage
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)

client = TestClient(app)

PROJECT = "11111111-1111-4111-8111-111111111111"


# ── In-memory R2 shaped like the boto3 client ──────────────────────────────


class _NotFoundError(Exception):
    """A provider "no such key" error, shaped like botocore's ``ClientError``."""

    def __init__(self, key: str) -> None:
        super().__init__(f"NoSuchKey: {key}")
        self.response = {
            "Error": {"Code": "NoSuchKey", "Message": "stubbed"},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        }


class FakeS3:
    """Bucket-less object map with the boto3 calls the storage module makes."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}
        self.presigned: list[str] = []
        self.deleted: list[str] = []

    def _get(self, key: str) -> bytes:
        if key not in self.objects:
            raise _NotFoundError(key)
        return self.objects[key]

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs: Any) -> dict[str, Any]:  # noqa: N803
        self.objects[Key] = bytes(Body)
        self.content_types[Key] = str(kwargs.get("ContentType", ""))
        return {}

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        return {"ContentLength": len(self._get(Key))}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        data = self._get(Key)
        return {"Body": io.BytesIO(data), "ContentLength": len(data)}

    def copy_object(
        self, *, Bucket: str, Key: str, CopySource: dict[str, str], **_: Any  # noqa: N803
    ) -> dict[str, Any]:
        self.objects[Key] = self._get(CopySource["Key"])
        return {}

    def list_objects_v2(self, *, Bucket: str, Prefix: str, **_: Any) -> dict[str, Any]:  # noqa: N803
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        return {"Contents": [{"Key": k} for k in keys], "IsTruncated": False}

    def generate_presigned_url(
        self, op: str, Params: dict[str, str], ExpiresIn: int  # noqa: N803
    ) -> str:
        self.presigned.append(Params["Key"])
        return f"https://r2.test/{Params['Key']}?op={op}&exp={ExpiresIn}"

    def download_file(self, bucket: str, key: str, local_path: str) -> None:
        Path(local_path).write_bytes(self._get(key))

    def delete_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        self.deleted.append(Key)
        self.objects.pop(Key, None)
        return {}


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> FakeS3:
    fake = FakeS3()
    monkeypatch.setattr(storage, "get_s3_client", lambda: fake)
    return fake


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for name in ("outputs", "projects", "uploads"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(settings, "projects_dir", tmp_path / "projects")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(project_sessions, "_schedule_analysis", lambda *_a: None)
    snapshot = dict(upload_mod.sessions)
    yield tmp_path
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


# ── Helpers ────────────────────────────────────────────────────────────────


def _wav_bytes(seed: float = 0.1) -> bytes:
    buffer = io.BytesIO()
    sf.write(buffer, np.full((4410, 2), seed, dtype=np.float32), 44100, format="WAV")
    return buffer.getvalue()


def _generated_beat(env: Path, token: str, wav: bytes) -> tuple[str, str]:
    """An owned session with a generated beat on local disk. Returns ids."""
    resp = client.post("/api/session/new", json={}, headers=_auth(token))
    assert resp.status_code == 200, resp.text
    session_id = resp.json()["session_id"]
    beat_id = uuid.uuid4().hex[:12]
    beat_dir = env / "outputs" / session_id / beat_id
    beat_dir.mkdir(parents=True)
    (beat_dir / "mix.wav").write_bytes(wav)
    return session_id, beat_id


def _saved_beat(env: Path, token: str = "tok_a", wav: bytes | None = None) -> str:
    session_id, beat_id = _generated_beat(env, token, wav or _wav_bytes())
    resp = client.post(
        "/api/beat/save",
        json={
            "session_id": session_id,
            "beat_id": beat_id,
            "name": "Mi beat",
            "bpm": 96,
            "duration": 4.0,
        },
        headers=_auth(token),
    )
    assert resp.status_code == 200, resp.text
    return beat_id


def _beat_key(user_id: str, beat_id: str, filename: str) -> str:
    return f"{object_keys.owner_scope(user_id)}/beats/{beat_id}/{filename}"


# ── Persistence ────────────────────────────────────────────────────────────


def test_save_writes_wav_and_manifest_under_the_owner_scope(
    env: Path, s3: FakeS3, fake_db: _FakeClient  # noqa: F811
) -> None:
    wav = _wav_bytes()
    beat_id = _saved_beat(env, wav=wav)

    assert s3.objects[_beat_key("user-a", beat_id, "beat.wav")] == wav
    manifest = json.loads(s3.objects[_beat_key("user-a", beat_id, "beat.json")])
    assert manifest["id"] == beat_id
    assert manifest["owner_id"] == "user-a"
    assert manifest["name"] == "Mi beat"
    assert manifest["bpm"] == 96
    assert manifest["media_hash"] == hashlib.sha256(wav).hexdigest()
    assert manifest["size_bytes"] == len(wav)
    assert manifest["created_at"]
    assert manifest.get("deleted_at") is None
    # Nothing lands on the container disk any more.
    assert list((env / "projects").iterdir()) == []


def test_beat_survives_restart(env: Path, s3: FakeS3, fake_db: _FakeClient) -> None:  # noqa: F811
    beat_id = _saved_beat(env)
    # A restart loses the container disk and the in-memory sessions.
    shutil.rmtree(env / "outputs")
    shutil.rmtree(env / "projects")
    upload_mod.sessions.clear()

    listed = client.get("/api/beats", headers=_auth("tok_a"))
    loaded = client.get(f"/api/beat/{beat_id}", headers=_auth("tok_a"))
    audio = client.get(f"/api/beat/{beat_id}/audio", headers=_auth("tok_a"))

    assert listed.status_code == 200, listed.text
    assert [b["id"] for b in listed.json()] == [beat_id]
    assert loaded.status_code == 200 and loaded.json()["name"] == "Mi beat"
    assert audio.status_code == 200, audio.text


def test_saving_the_same_beat_twice_is_409(
    env: Path, s3: FakeS3, fake_db: _FakeClient  # noqa: F811
) -> None:
    session_id, beat_id = _generated_beat(env, "tok_a", _wav_bytes())
    body = {"session_id": session_id, "beat_id": beat_id}

    assert client.post("/api/beat/save", json=body, headers=_auth("tok_a")).status_code == 200
    assert client.post("/api/beat/save", json=body, headers=_auth("tok_a")).status_code == 409


def test_save_without_r2_is_503_and_writes_nothing(
    env: Path, fake_db: _FakeClient  # noqa: F811
) -> None:
    """The harness leaves R2 unconfigured: saving must fail loud, not fall back to disk."""
    session_id, beat_id = _generated_beat(env, "tok_a", _wav_bytes())

    resp = client.post(
        "/api/beat/save",
        json={"session_id": session_id, "beat_id": beat_id},
        headers=_auth("tok_a"),
    )

    assert resp.status_code == 503, resp.text
    assert list((env / "projects").iterdir()) == []


# ── Listing ────────────────────────────────────────────────────────────────


def test_list_only_own_scope(env: Path, s3: FakeS3, fake_db: _FakeClient) -> None:  # noqa: F811
    beat_a = _saved_beat(env, "tok_a")
    beat_b = _saved_beat(env, "tok_b")

    listed_a = client.get("/api/beats", headers=_auth("tok_a")).json()
    listed_b = client.get("/api/beats", headers=_auth("tok_b")).json()

    assert [b["id"] for b in listed_a] == [beat_a]
    assert [b["id"] for b in listed_b] == [beat_b]
    assert "r2_key" not in json.dumps(listed_a)
    assert client.get(f"/api/beat/{beat_b}", headers=_auth("tok_a")).status_code == 404


# ── Signed playback ────────────────────────────────────────────────────────


def test_audio_is_a_signed_url_of_the_callers_own_beat(
    env: Path, s3: FakeS3, fake_db: _FakeClient  # noqa: F811
) -> None:
    beat_id = _saved_beat(env)

    resp = client.get(f"/api/beat/{beat_id}/audio", headers=_auth("tok_a"))

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"url", "expires_in"}
    assert 0 < body["expires_in"] <= storage.MAX_PRESIGNED_READ_SECONDS
    assert s3.presigned == [_beat_key("user-a", beat_id, "beat.wav")]
    assert body["url"].startswith("https://r2.test/")


def test_audio_of_another_users_beat_is_404_and_signs_nothing(
    env: Path, s3: FakeS3, fake_db: _FakeClient  # noqa: F811
) -> None:
    beat_id = _saved_beat(env, "tok_a")

    resp = client.get(f"/api/beat/{beat_id}/audio", headers=_auth("tok_b"))

    assert resp.status_code == 404, resp.text
    assert s3.presigned == []


# ── Tombstone delete ───────────────────────────────────────────────────────


def test_deleted_beat_hidden_object_kept(
    env: Path, s3: FakeS3, fake_db: _FakeClient  # noqa: F811
) -> None:
    wav = _wav_bytes()
    beat_id = _saved_beat(env, wav=wav)

    resp = client.delete(f"/api/beat/{beat_id}", headers=_auth("tok_a"))

    assert resp.status_code == 200, resp.text
    assert client.get("/api/beats", headers=_auth("tok_a")).json() == []
    assert client.get(f"/api/beat/{beat_id}", headers=_auth("tok_a")).status_code == 404
    assert client.get(f"/api/beat/{beat_id}/audio", headers=_auth("tok_a")).status_code == 404
    assert client.delete(f"/api/beat/{beat_id}", headers=_auth("tok_a")).status_code == 404
    # Physical deletion stays OFF: both objects remain, the manifest is tombstoned.
    assert s3.deleted == []
    assert s3.objects[_beat_key("user-a", beat_id, "beat.wav")] == wav
    manifest = json.loads(s3.objects[_beat_key("user-a", beat_id, "beat.json")])
    assert manifest["deleted_at"]


def test_another_user_cannot_delete_the_beat(
    env: Path, s3: FakeS3, fake_db: _FakeClient  # noqa: F811
) -> None:
    beat_id = _saved_beat(env, "tok_a")

    assert client.delete(f"/api/beat/{beat_id}", headers=_auth("tok_b")).status_code == 404
    assert client.get(f"/api/beat/{beat_id}", headers=_auth("tok_a")).status_code == 200


# ── Attach to a project ────────────────────────────────────────────────────


def _project(db: _FakeClient, owner: str = "user-a") -> None:
    db.tables["projects"].append({"id": PROJECT, "user_id": owner, "name": "P"})


def _attach(beat_id: str, token: str = "tok_a") -> Any:
    return client.post(
        f"/api/projects/{PROJECT}/assets/from-beat",
        json={"beat_id": beat_id},
        headers=_auth(token),
    )


def test_attach_creates_original_and_session_opens(
    env: Path, s3: FakeS3, fake_db: _FakeClient  # noqa: F811
) -> None:
    wav = _wav_bytes()
    beat_id = _saved_beat(env, wav=wav)
    _project(fake_db)

    resp = _attach(beat_id)

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert "r2_key" not in body
    rows = fake_db.tables["audio_assets"]
    assert len(rows) == 1
    row = rows[0]
    asset_id = body["id"]
    assert row["id"] == asset_id
    assert row["kind"] == "original"
    assert row["project_id"] == PROJECT and row["user_id"] == "user-a"
    assert row["media_hash"] == hashlib.sha256(wav).hexdigest()
    expected_key = object_keys.project_asset_key("user-a", PROJECT, "original", f"{asset_id}.wav")
    assert row["r2_key"] == expected_key
    assert s3.objects[expected_key] == wav
    # The beat itself stays in "Mis beats".
    assert s3.objects[_beat_key("user-a", beat_id, "beat.wav")] == wav

    opened = client.post(f"/api/projects/{PROJECT}/session", headers=_auth("tok_a"))

    assert opened.status_code == 201, opened.text
    assert opened.json()["asset_id"] == asset_id


def test_attach_to_another_users_project_is_404_and_copies_nothing(
    env: Path, s3: FakeS3, fake_db: _FakeClient  # noqa: F811
) -> None:
    beat_id = _saved_beat(env, "tok_b")
    _project(fake_db, owner="user-a")
    before = dict(s3.objects)

    resp = _attach(beat_id, "tok_b")

    assert resp.status_code == 404, resp.text
    assert s3.objects == before
    assert fake_db.tables["audio_assets"] == []


def test_attach_of_a_foreign_or_deleted_beat_is_404(
    env: Path, s3: FakeS3, fake_db: _FakeClient  # noqa: F811
) -> None:
    foreign = _saved_beat(env, "tok_b")
    deleted = _saved_beat(env, "tok_a")
    client.delete(f"/api/beat/{deleted}", headers=_auth("tok_a"))
    _project(fake_db)

    assert _attach(foreign).status_code == 404
    assert _attach(deleted).status_code == 404
    assert fake_db.tables["audio_assets"] == []


def test_attach_without_service_role_is_503_and_copies_nothing(
    env: Path, s3: FakeS3, fake_db: _FakeClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    beat_id = _saved_beat(env)
    _project(fake_db)
    monkeypatch.setattr(settings, "supabase_service_role_key", "")
    before = dict(s3.objects)

    resp = _attach(beat_id)

    assert resp.status_code == 503, resp.text
    assert s3.objects == before
    assert fake_db.tables["audio_assets"] == []


# ── Guests ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("POST", "/api/beat/save", {"json": {"session_id": str(uuid.uuid4()), "beat_id": "abc"}}),
        ("GET", "/api/beats", {}),
        ("GET", "/api/beat/abc123def456/audio", {}),
        ("DELETE", "/api/beat/abc123def456", {}),
        ("POST", f"/api/projects/{PROJECT}/assets/from-beat", {"json": {"beat_id": "abc"}}),
    ],
)
def test_guest_is_401_on_every_persisting_beat_route(
    method: str,
    path: str,
    kwargs: dict[str, Any],
    env: Path,
    s3: FakeS3,
    fake_db: _FakeClient,  # noqa: F811
) -> None:
    resp = client.request(method, path, **kwargs)

    assert resp.status_code == 401, resp.text
    assert s3.objects == {}


# ── Storage helpers ────────────────────────────────────────────────────────


def test_new_write_helpers_refuse_the_production_bucket(
    s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    s3.objects["src"] = b"x"
    monkeypatch.setattr(settings, "r2_bucket", PRODUCTION_R2_BUCKET)
    monkeypatch.setattr(settings, "environment", "development")

    with pytest.raises(storage.StorageError):
        storage.put_bytes("dst", b"data")
    with pytest.raises(storage.StorageError):
        storage.copy_object("src", "dst")
    assert "dst" not in s3.objects


def test_read_bytes_distinguishes_a_missing_object(s3: FakeS3) -> None:
    s3.objects["here"] = b"abc"

    assert storage.read_bytes("here") == b"abc"
    with pytest.raises(storage.ObjectNotFoundError):
        storage.read_bytes("gone")
