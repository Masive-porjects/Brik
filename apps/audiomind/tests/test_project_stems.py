"""Bloque 3B S5: stems by project, played from signed URLs.

``POST /api/projects/{pid}/split`` separates the project's original, uploads
each stem to an owner-scoped key kept on the session, and answers the stem
names only (no paths, no keys, no session id). ``GET /media?kind=stem&stem=``
signs one of them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import audiomind.api.project_stems as project_stems
from audiomind.main import app
from audiomind.services import object_keys, storage
from tests.test_project_dsp import BASE, _open  # noqa: F401
from tests.test_project_dsp import _env as _dsp_env  # noqa: F401  (autouse fixture)
from tests.test_project_sessions import _R2, db, r2  # noqa: F401  (fixtures)
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)

client = TestClient(app)

STEMS = ("drums", "bass", "other", "vocals")


@pytest.fixture()
def uploads(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    stored: dict[str, bytes] = {}

    def _upload(local_path: str, key: str, content_type: str = "audio/wav") -> str:
        stored[key] = Path(local_path).read_bytes()
        return key

    def _split(input_path: Any, output_dir: Any = None, model: str = "htdemucs") -> dict[str, Any]:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        paths = {}
        for name in STEMS:
            (out / f"{name}.wav").write_bytes(f"RIFF-{name}".encode())
            paths[name] = str(out / f"{name}.wav")
        return {"stems": paths, "sample_rate": 44100, "duration_seconds": 3.0}

    monkeypatch.setattr(storage, "upload_file", _upload)
    monkeypatch.setattr(project_stems, "split_audio", _split)
    return stored


def test_split_uploads_owner_scoped_stems_and_names_no_path(
    db: _FakeClient, r2: _R2, uploads: dict[str, bytes]  # noqa: F811
) -> None:
    session = _open(db, r2)

    resp = client.post(f"{BASE}/split", headers=_auth("tok_a"))

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert sorted(body["stems"]) == sorted(STEMS)
    assert session.session_id not in resp.text
    assert "/" not in str(body["stems"]) and "r2_key" not in resp.text
    assert set(session.stem_r2_keys) == set(STEMS)
    for name, key in session.stem_r2_keys.items():
        assert object_keys.belongs_to_owner(key, session.owner_id)
        assert uploads[key] == f"RIFF-{name}".encode()


def test_stem_media_is_signed_once_split(
    db: _FakeClient, r2: _R2, uploads: dict[str, bytes]  # noqa: F811
) -> None:
    session = _open(db, r2)
    before = client.get(f"{BASE}/media?kind=stem&stem=vocals", headers=_auth("tok_a"))
    client.post(f"{BASE}/split", headers=_auth("tok_a"))

    after = client.get(f"{BASE}/media?kind=stem&stem=vocals", headers=_auth("tok_a"))
    unknown = client.get(f"{BASE}/media?kind=stem&stem=kazoo", headers=_auth("tok_a"))

    assert before.status_code == 409
    assert after.status_code == 200, after.text
    assert after.json()["url"].endswith(session.stem_r2_keys["vocals"])
    assert unknown.status_code == 422


def test_foreign_project_cannot_split(
    db: _FakeClient, r2: _R2, uploads: dict[str, bytes]  # noqa: F811
) -> None:
    _open(db, r2)

    resp = client.post(f"{BASE}/split", headers=_auth("tok_b"))

    assert resp.status_code == 404
    assert uploads == {}


def test_stem_list_names_the_published_stems_only(
    db: _FakeClient, r2: _R2, uploads: dict[str, bytes]  # noqa: F811
) -> None:
    _open(db, r2)
    before = client.get(f"{BASE}/stems", headers=_auth("tok_a"))
    client.post(f"{BASE}/split", headers=_auth("tok_a"))

    after = client.get(f"{BASE}/stems", headers=_auth("tok_a"))
    foreign = client.get(f"{BASE}/stems", headers=_auth("tok_b"))

    assert before.status_code == 200 and before.json() == {"stems": []}
    assert after.status_code == 200 and sorted(after.json()["stems"]) == sorted(STEMS)
    assert "/" not in after.text
    assert foreign.status_code == 404


def test_split_again_reuses_the_published_stems(
    db: _FakeClient, r2: _R2, uploads: dict[str, bytes]  # noqa: F811
) -> None:
    session = _open(db, r2)
    client.post(f"{BASE}/split", headers=_auth("tok_a"))
    first = dict(session.stem_r2_keys)
    uploads.clear()

    again = client.post(f"{BASE}/split", headers=_auth("tok_a"))

    assert again.status_code == 200
    assert sorted(again.json()["stems"]) == sorted(STEMS)
    assert session.stem_r2_keys == first
    assert uploads == {}
