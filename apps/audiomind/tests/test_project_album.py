"""Bloque 3B B7: an album is one project, each track an original asset.

``/api/projects/{pid}/album/negotiate|process`` take ``asset_ids`` in album
order, prove every one is an original of THAT project owned by the caller
before opening anything, run the existing album pipeline on their sessions and
name each track by ``asset_id``: never a session id, key or local path.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import audiomind.api.batch as batch_mod
from audiomind.api import upload as upload_mod
from audiomind.main import app
from audiomind.services import object_keys
from tests.test_project_dsp import _env as _dsp_env  # noqa: F401  (autouse fixture)
from tests.test_project_sessions import _R2, ASSET, PROJECT, _seed, db, r2  # noqa: F401
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)

client = TestClient(app)

#: Brik IA and downloads are admin-only (S2/S3); these tests run as an admin.
pytestmark = pytest.mark.usefixtures("as_admin")

BASE = f"/api/projects/{PROJECT}/album"
ASSET_2 = "33333333-3333-4333-8333-333333333333"
OTHER_PROJECT = "44444444-4444-4444-8444-444444444444"


@pytest.fixture(autouse=True)
def _album_dsp(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Measurement and per-track mastering without real DSP."""
    monkeypatch.setattr(batch_mod, "_measure_input_lra", lambda _s: 6.0)

    def _master(session: Any, params: Any, out_path: str, *_source: Any) -> dict[str, Any]:
        Path(out_path).write_bytes(b"RIFF-album")
        return {"integrated_lufs": params.target_lufs_db, "lra": 6.0, "warnings": []}

    monkeypatch.setattr(batch_mod, "_run_track_processing", _master)

    async def _no_persist(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(batch_mod, "_persist_album_master_to_r2", _no_persist)
    yield


def _second_track(db: _FakeClient, *, project: str = PROJECT, owner: str = "user-a") -> None:  # noqa: F811
    db.tables["audio_assets"].append(
        {
            "id": ASSET_2,
            "project_id": project,
            "user_id": owner,
            "kind": "original",
            "r2_key": object_keys.project_asset_key(owner, project, "original", f"{ASSET_2}.wav"),
            "media_hash": "b" * 64,
            "original_filename": "toma2.wav",
            "created_at": "2026-12-02T00:00:00+00:00",
        }
    )


def _walk(node: Any) -> Iterator[tuple[str | None, Any]]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)
    else:
        yield None, node


def _project_session_ids() -> set[str]:
    return {s.session_id for s in upload_mod.sessions.values() if s.project_id == PROJECT}


@pytest.mark.parametrize("route", ["negotiate", "process"])
def test_album_by_asset_ids_owner_only(route: str, db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    _seed(db)
    _second_track(db)

    resp = client.post(f"{BASE}/{route}", headers=_auth("tok_a"), json={"asset_ids": [ASSET, ASSET_2]})

    assert resp.status_code == 200, resp.text
    assert [t["asset_id"] for t in resp.json()["tracks"]] == [ASSET, ASSET_2]
    assert len(_project_session_ids()) == 2


@pytest.mark.parametrize("route", ["negotiate", "process"])
def test_no_session_ids_in_response(route: str, db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    _seed(db)
    _second_track(db)

    resp = client.post(f"{BASE}/{route}", headers=_auth("tok_a"), json={"asset_ids": [ASSET, ASSET_2]})

    assert resp.status_code == 200, resp.text
    keys = {key for key, _v in _walk(resp.json()) if key}
    assert "session_id" not in keys and not any("r2_key" in k or k.endswith("_path") for k in keys)
    for sid in _project_session_ids():
        assert sid not in resp.text


def test_foreign_asset_in_list_is_404_and_processes_nothing(db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    _seed(db)
    _second_track(db, owner="user-b")

    resp = client.post(f"{BASE}/process", headers=_auth("tok_a"), json={"asset_ids": [ASSET, ASSET_2]})

    assert resp.status_code == 404, resp.text
    assert _project_session_ids() == set() and r2.downloads == []


def test_asset_of_another_project_is_404(db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    _seed(db)
    db.tables["projects"].append({"id": OTHER_PROJECT, "user_id": "user-a", "name": "Q"})
    _second_track(db, project=OTHER_PROJECT)

    resp = client.post(
        f"{BASE}/negotiate", headers=_auth("tok_a"), json={"asset_ids": [ASSET, ASSET_2]}
    )

    assert resp.status_code == 404, resp.text
    assert r2.downloads == []


@pytest.mark.parametrize("asset_ids", [[], [ASSET, ASSET]])
def test_duplicate_or_empty_asset_ids_is_422(asset_ids: list[str], db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    _seed(db)

    resp = client.post(f"{BASE}/negotiate", headers=_auth("tok_a"), json={"asset_ids": asset_ids})

    assert resp.status_code == 422, resp.text


def test_soft_deleted_project_is_404(db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    _seed(db)
    db.tables["projects"][0]["deleted_at"] = "2026-12-03T00:00:00+00:00"

    resp = client.post(f"{BASE}/negotiate", headers=_auth("tok_a"), json={"asset_ids": [ASSET]})

    assert resp.status_code == 404, resp.text


def test_foreign_project_is_404(db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    _seed(db)

    resp = client.post(f"{BASE}/negotiate", headers=_auth("tok_b"), json={"asset_ids": [ASSET]})

    assert resp.status_code == 404, resp.text


def test_download_a_track_of_the_album_by_asset(db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    """Bloque 3B S7: each mastered track downloads by its asset id, owner only."""
    _seed(db)
    _second_track(db)
    before = client.get(f"{BASE}/download/{ASSET_2}/wav", headers=_auth("tok_a"))
    client.post(f"{BASE}/process", headers=_auth("tok_a"), json={"asset_ids": [ASSET, ASSET_2]})

    track = client.get(f"{BASE}/download/{ASSET_2}/wav", headers=_auth("tok_a"))
    foreign = client.get(f"{BASE}/download/{ASSET_2}/wav", headers=_auth("tok_b"))

    assert before.status_code in (404, 409), before.text
    assert track.status_code == 200, track.text
    assert track.content == b"RIFF-album"
    assert foreign.status_code == 404
