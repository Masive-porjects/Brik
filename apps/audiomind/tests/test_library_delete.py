"""Library track delete through the backend (album-flow-and-download-gating S2).

Once the storage buckets refuse reads to non-admins
(``supabase/pending-migrations/20261213120000_storage_audio_admin_read_only.sql``),
the browser can no longer remove a track's files: Supabase Storage needs read
access to remove. ``DELETE /api/library/tracks/{track_id}`` does it instead:
the caller's own token proves ownership through RLS, the service role removes
the files in the caller's own folder, and the caller's token deletes the row.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.api import library
from audiomind.api.auth import UserContext, get_user_context
from audiomind.main import app

client = TestClient(app)

USER = "user-a"
TRACK = "11111111-1111-4111-8111-111111111111"
OTHER_TRACK = "22222222-2222-4222-8222-222222222222"


class _Query:
    def __init__(self, db: _UserDb, table: str) -> None:
        self._db = db
        self._table = table
        self._filters: list[tuple[str, Any]] = []
        self._delete = False

    def select(self, *_cols: str) -> _Query:
        return self

    def delete(self) -> _Query:
        self._delete = True
        return self

    def eq(self, column: str, value: Any) -> _Query:
        self._filters.append((column, value))
        return self

    def execute(self) -> Any:
        rows = [r for r in self._db.visible(self._table) if all(r.get(c) == v for c, v in self._filters)]
        if self._delete:
            self._db.deleted.extend((self._table, r["id"]) for r in rows)
        return type("Resp", (), {"data": rows})()


class _UserDb:
    """The caller's token: RLS shows only the caller's own tracks and their masters."""

    def __init__(self) -> None:
        self.tracks = [
            {"id": TRACK, "user_id": USER, "storage_path": f"{USER}/{TRACK}/toma.wav"},
            {"id": OTHER_TRACK, "user_id": "user-b", "storage_path": f"user-b/{OTHER_TRACK}/x.wav"},
        ]
        self.masters = [
            {"id": "m1", "track_id": TRACK, "storage_path": f"{USER}/{TRACK}/master_1.wav"},
            {"id": "m2", "track_id": TRACK, "storage_path": f"audio-originals:{USER}/{TRACK}/master_2.wav"},
            {"id": "m3", "track_id": TRACK, "storage_path": "user-b/elsewhere/master_3.wav"},
            {"id": "m4", "track_id": OTHER_TRACK, "storage_path": f"user-b/{OTHER_TRACK}/m.wav"},
        ]
        self.deleted: list[tuple[str, str]] = []

    def visible(self, table: str) -> list[dict[str, Any]]:
        own = {t["id"] for t in self.tracks if t["user_id"] == USER}
        if table == "tracks":
            return [t for t in self.tracks if t["id"] in own]
        return [m for m in self.masters if m["track_id"] in own]

    def table(self, name: str) -> _Query:
        return _Query(self, name)


class _Storage:
    def __init__(self) -> None:
        self.removed: list[tuple[str, list[str]]] = []

    def from_(self, bucket: str) -> Any:
        storage = self

        class _Bucket:
            def remove(self, keys: list[str]) -> list[Any]:
                storage.removed.append((bucket, list(keys)))
                return []

        return _Bucket()


class _Service:
    def __init__(self) -> None:
        self.storage = _Storage()


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[_UserDb, _Service]]:
    db, service = _UserDb(), _Service()
    monkeypatch.setattr(library, "_user_client", lambda _ctx: db)
    monkeypatch.setattr(library, "_service_client", lambda: service)
    app.dependency_overrides[get_user_context] = lambda: UserContext(user_id=USER, token="tok")
    yield db, service
    app.dependency_overrides.pop(get_user_context, None)


def test_a_common_user_deletes_their_track_and_its_files(fakes: tuple[_UserDb, _Service]) -> None:
    db, service = fakes

    resp = client.delete(f"/api/library/tracks/{TRACK}")

    assert resp.status_code == 204, resp.text
    removed = {(bucket, key) for bucket, keys in service.storage.removed for key in keys}
    assert removed == {
        ("audio-masters", f"{USER}/{TRACK}/master_1.wav"),
        ("audio-originals", f"{USER}/{TRACK}/master_2.wav"),
        ("audio-originals", f"{USER}/{TRACK}/toma.wav"),
    }
    assert db.deleted == [("tracks", TRACK)]


def test_another_users_track_is_404_and_nothing_is_removed(fakes: tuple[_UserDb, _Service]) -> None:
    db, service = fakes

    resp = client.delete(f"/api/library/tracks/{OTHER_TRACK}")

    assert resp.status_code == 404, resp.text
    assert service.storage.removed == []
    assert db.deleted == []


def test_an_r2_original_is_not_removed_from_supabase(fakes: tuple[_UserDb, _Service]) -> None:
    db, service = fakes
    db.tracks[0]["storage_path"] = "r2:users/user-a/original.wav"
    db.masters = []

    resp = client.delete(f"/api/library/tracks/{TRACK}")

    assert resp.status_code == 204, resp.text
    assert service.storage.removed == []
    assert db.deleted == [("tracks", TRACK)]
