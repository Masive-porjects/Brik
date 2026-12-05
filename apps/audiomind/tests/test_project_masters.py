"""Bloque 3B B3, owner decision 3: only the chosen master is a durable asset.

``POST /projects/{id}/masters {preset_id, source}`` copies the open session's
render of that preset (a cache object) to the project layout
``{scope}/projects/{pid}/master/{source}/{preset_id}/{aid}.wav`` and upserts ONE
``audio_assets`` row per (original, preset, source), written by the service role only.
A render fenced off or replaced during the copy registers nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.api import upload as upload_mod
from audiomind.config import PRODUCTION_R2_BUCKET, settings
from audiomind.main import app
from audiomind.models.audio import PresetMasterEntry, ProcessingStatus, SessionData
from audiomind.services import object_keys, session_fencing, storage
from tests.test_asset_key_scope import _ColumnGrantClient
from tests.test_my_beats import FakeS3
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)

client = TestClient(app)

PROJECT = "11111111-1111-4111-8111-111111111111"
ASSET = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def r2(monkeypatch: pytest.MonkeyPatch) -> FakeS3:
    fake = FakeS3()
    monkeypatch.setattr(storage, "get_s3_client", lambda: fake)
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


def _seed(db: _FakeClient) -> SessionData:
    db.tables["projects"].append({"id": PROJECT, "user_id": "user-a", "name": "P"})
    original_key = object_keys.project_asset_key("user-a", PROJECT, "original", f"{ASSET}.wav")
    db.tables["audio_assets"].append(
        {
            "id": ASSET,
            "project_id": PROJECT,
            "user_id": "user-a",
            "kind": "original",
            "r2_key": original_key,
            "media_hash": "a" * 64,
        }
    )
    session = SessionData(
        session_id=str(uuid.uuid4()),
        owner_id="user-a",
        is_demo=False,
        status=ProcessingStatus.COMPLETED,
        original_filename="toma.wav",
        original_r2_key=original_key,
        project_id=PROJECT,
        project_asset_id=ASSET,
    )
    upload_mod.sessions[session.session_id] = session
    return session


def _render(
    r2: FakeS3, session: SessionData, preset_id: str, source: str = "original", data: bytes = b""
) -> str:
    """A finished preset render of ``session`` uploaded to its cache key."""
    key = object_keys.session_object_key(
        session.session_id, "user-a", False, "master", f"{preset_id}.wav"
    )
    r2.objects[key] = data or f"{preset_id}-{source}".encode()
    session.preset_masters[preset_id] = PresetMasterEntry(
        preset_id=preset_id, source=source, r2_key=key, status="completed"  # type: ignore[arg-type]
    )
    return key


def _choose(preset_id: str, source: str = "original", token: str = "tok_a") -> Any:
    return client.post(
        f"/api/projects/{PROJECT}/masters",
        json={"preset_id": preset_id, "source": source},
        headers=_auth(token),
    )


def _masters(db: _FakeClient) -> list[dict[str, Any]]:
    return [r for r in db.tables["audio_assets"] if r["kind"] == "master"]


def test_choose_creates_asset(db: _FakeClient, r2: FakeS3) -> None:
    session = _seed(db)
    _render(r2, session, "fuego", data=b"fuego-bytes")

    resp = _choose("fuego")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "master"
    assert (body["role"], body["preset_id"], body["source"]) == ("master", "fuego", "original")
    assert body["project_id"] == PROJECT and body["user_id"] == "user-a"
    [row] = _masters(db)
    assert row["id"] == body["id"]
    key = row["r2_key"]
    assert key.startswith(f"{object_keys.owner_scope('user-a')}/projects/{PROJECT}/master/original/fuego/")
    assert object_keys.parse_asset_key(key) == object_keys.AssetKeyInfo("master", "fuego", "original")
    assert r2.objects[key] == b"fuego-bytes"


def test_rechoose_same_preset_updates_same_row(db: _FakeClient, r2: FakeS3) -> None:
    session = _seed(db)
    _render(r2, session, "fuego", data=b"first")
    first = _choose("fuego")
    first_key = _masters(db)[0]["r2_key"]
    # The user tweaks the preset: a new render replaces the session entry.
    _render(r2, session, "fuego", data=b"second")
    second = _choose("fuego")

    assert first.status_code == 200 and second.status_code == 200, second.text
    assert first.json()["id"] == second.json()["id"]
    [row] = _masters(db)
    assert r2.objects[row["r2_key"]] == b"second"
    # Each choice lands on a new object: the first master's bytes are never overwritten.
    assert row["r2_key"] != first_key
    assert r2.objects[first_key] == b"first"
    # The key stays on the server (Bloque 3B S7).
    assert "r2_key" not in first.json() and "r2_key" not in second.json()


def test_stale_rechoose_keeps_the_previous_master_bytes_and_key(
    db: _FakeClient, r2: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _seed(db)
    _render(r2, session, "fuego", data=b"B1")
    first = _choose("fuego")
    assert first.status_code == 200, first.text
    k1 = _masters(db)[0]["r2_key"]
    _render(r2, session, "fuego", data=b"B2")
    real_copy = r2.copy_object

    def _copy_then_reset(**kwargs: Any) -> dict[str, Any]:
        result = real_copy(**kwargs)
        session_fencing.invalidate(session.session_id)
        return result

    monkeypatch.setattr(r2, "copy_object", _copy_then_reset)

    resp = _choose("fuego")

    assert resp.status_code == 409
    assert resp.json()["detail"] == "stale_render"
    [row] = _masters(db)
    assert row["r2_key"] == k1
    assert r2.objects[k1] == b"B1"


def test_other_preset_new_row(db: _FakeClient, r2: FakeS3) -> None:
    session = _seed(db)
    _render(r2, session, "fuego")
    fuego = _choose("fuego")
    _render(r2, session, "claridad")
    claridad = _choose("claridad")
    # Same preset mastered from the mix is a different durable master.
    _render(r2, session, "fuego", source="mix")
    fuego_mix = _choose("fuego", source="mix")

    ids = {fuego.json()["id"], claridad.json()["id"], fuego_mix.json()["id"]}
    assert len(ids) == 3
    rows = {(r["id"], r["r2_key"]) for r in _masters(db)}
    assert len(rows) == 3
    assert fuego_mix.json()["source"] == "mix"
    assert all(object_keys.belongs_to_owner(key, "user-a") for _id, key in rows)


def test_not_ready_render_is_409(db: _FakeClient, r2: FakeS3) -> None:
    session = _seed(db)
    session.preset_masters["fuego"] = PresetMasterEntry(preset_id="fuego", status="processing")
    _render(r2, session, "claridad", source="mix")

    assert _choose("fuego").json()["detail"] == "not_ready"
    assert _choose("claridad", source="original").status_code == 409
    assert _choose("cinta").status_code == 409
    assert _masters(db) == []


def test_copy_refused_on_prod_bucket_in_dev(
    db: _FakeClient, r2: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _seed(db)
    _render(r2, session, "fuego")
    before = set(r2.objects)
    monkeypatch.setattr(settings, "r2_bucket", PRODUCTION_R2_BUCKET)
    monkeypatch.setattr(settings, "environment", "development")

    resp = _choose("fuego")

    assert resp.status_code == 502
    assert set(r2.objects) == before
    assert _masters(db) == []


@pytest.mark.parametrize("how", ["reset", "replaced"])
def test_stale_fenced_render_not_registered(
    db: _FakeClient, r2: FakeS3, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    session = _seed(db)
    _render(r2, session, "fuego")
    real_copy = r2.copy_object

    def _copy_while_the_session_moves_on(**kwargs: Any) -> dict[str, Any]:
        result = real_copy(**kwargs)
        if how == "reset":
            session_fencing.invalidate(session.session_id)
        else:
            _render(r2, session, "fuego", data=b"newer")
        return result

    monkeypatch.setattr(r2, "copy_object", _copy_while_the_session_moves_on)

    resp = _choose("fuego")

    assert resp.status_code == 409
    assert resp.json()["detail"] == "stale_render"
    assert _masters(db) == []


def test_only_service_role_writes_the_row(
    db: _FakeClient, r2: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    import audiomind.api.projects as projects_mod

    tokens: list[str | None] = []

    def _factory(token: str | None = None) -> Any:
        tokens.append(token)
        return _ColumnGrantClient(db) if token else db

    monkeypatch.setattr(projects_mod.supabase_client, "get_supabase_client", _factory)
    session = _seed(db)
    _render(r2, session, "fuego")

    resp = _choose("fuego")

    assert resp.status_code == 200, resp.text
    assert None in tokens, "the row was never written with the service role"

    # Without a service-role key nothing is copied and nothing is written.
    db.tables["audio_assets"][:] = [r for r in db.tables["audio_assets"] if r["kind"] != "master"]
    r2.objects = {k: v for k, v in r2.objects.items() if "/master/original/" not in k}
    monkeypatch.setattr(settings, "supabase_service_role_key", "")

    refused = _choose("fuego")

    assert refused.status_code == 503
    assert _masters(db) == []
    assert not any("/master/original/" in k for k in r2.objects)


def test_foreign_or_deleted_project_is_404(db: _FakeClient, r2: FakeS3) -> None:
    session = _seed(db)
    _render(r2, session, "fuego")

    assert _choose("fuego", token="tok_b").status_code == 404
    db.tables["projects"][0]["deleted_at"] = "2026-12-01T00:00:00+00:00"
    assert _choose("fuego").status_code == 404
    assert _masters(db) == []


def test_bad_preset_id_is_422(db: _FakeClient, r2: FakeS3) -> None:
    _seed(db)

    assert _choose("../fuego").status_code == 422
    assert _choose("fuego", source="both").status_code == 422


def test_a_second_original_never_overwrites_the_first_originals_master(
    db: _FakeClient, r2: FakeS3
) -> None:
    """Review #5 HIGH: an album (or a project with an attached beat) has several
    originals; choosing the same preset on another original is another master."""
    first = _seed(db)
    _render(r2, first, "fuego", data=b"song-master")
    assert _choose("fuego").status_code == 200
    [song_row] = _masters(db)
    song_key = song_row["r2_key"]

    beat_asset = "33333333-3333-4333-8333-333333333333"
    beat_key = object_keys.project_asset_key("user-a", PROJECT, "original", f"{beat_asset}.wav")
    db.tables["audio_assets"].append(
        {
            "id": beat_asset,
            "project_id": PROJECT,
            "user_id": "user-a",
            "kind": "original",
            "r2_key": beat_key,
            "media_hash": "b" * 64,
        }
    )
    second = SessionData(
        session_id=str(uuid.uuid4()),
        owner_id="user-a",
        is_demo=False,
        status=ProcessingStatus.COMPLETED,
        original_filename="beat.wav",
        original_r2_key=beat_key,
        project_id=PROJECT,
        project_asset_id=beat_asset,
    )
    upload_mod.sessions[second.session_id] = second
    _render(r2, second, "fuego", data=b"beat-master")

    resp = _choose("fuego")

    assert resp.status_code == 200, resp.text
    masters = _masters(db)
    assert len(masters) == 2
    kept = next(r for r in masters if r["id"] == song_row["id"])
    assert kept["r2_key"] == song_key
    assert r2.objects[song_key] == b"song-master"
