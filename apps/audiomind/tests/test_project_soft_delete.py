"""Project soft delete (Bloque 3B, owner decision 8, plan unit B5).

Deleting a project hides it at once and physically deletes nothing:

* ``DELETE /projects/{id}`` proves ownership with the caller's token, then the
  SERVICE ROLE stamps ``deleted_at`` (the client roles cannot write that
  column once the pending trigger is applied);
* every route behind ``_get_owned_project`` answers 404 for a deleted project,
  and the list leaves it out;
* without the ``deleted_at`` column (migration not applied yet) the DELETE
  answers 503 and changes nothing, while the list keeps working.

The fake Supabase client is the one of ``test_projects_api.py``, viewed
through a per-role wrapper so the tests can tell which identity wrote what.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import audiomind.api.projects as projects_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.services import storage as storage_mod
from tests.test_projects_api import _FakeClient, _FakeTable

client = TestClient(app)

USER = "user"
SERVICE = "service"


class _ColumnMissingError(Exception):
    """What PostgREST answers when ``deleted_at`` does not exist (PGRST204)."""


class _RoleView:
    """One identity's view of the shared fake database.

    ``get_supabase_client(token)`` is the caller's RLS client and
    ``get_supabase_client()`` the service role. Every ``update`` is recorded
    with the role that issued it. Like the pending trigger, a client role that
    tries to write ``deleted_at`` is refused.
    """

    def __init__(self, store: _SoftDeleteDb, role: str) -> None:
        self._store = store
        self._role = role
        self.auth = store.auth

    def table(self, name: str) -> _FakeTable:
        table = _FakeTable(self._store, name)
        original_update = table.update
        store, role = self._store, self._role

        def update(patch: dict[str, Any]) -> _FakeTable:
            store.updates.append((role, name, dict(patch)))
            if "deleted_at" in patch:
                if role != SERVICE:
                    raise PermissionError("projects.deleted_at is written by the backend only")
                if not store.has_deleted_at_column:
                    raise _ColumnMissingError(
                        "Could not find the 'deleted_at' column of 'projects'"
                    )
            return original_update(patch)

        table.update = update  # type: ignore[method-assign]
        return table


class _SoftDeleteDb(_FakeClient):
    def __init__(self) -> None:
        super().__init__({"tok_a": "user-a", "tok_b": "user-b"})
        self.tables["project_documents"] = []
        self.updates: list[tuple[str, str, dict[str, Any]]] = []
        self.has_deleted_at_column = True


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> _SoftDeleteDb:
    fake = _SoftDeleteDb()

    def factory(token: str | None = None) -> _RoleView:
        return _RoleView(fake, USER if token else SERVICE)

    monkeypatch.setattr(projects_mod.supabase_client, "get_supabase_client", factory)
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "supabase_service_role_key", "service-role-for-tests")
    return fake


@pytest.fixture
def storage_deletes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every ``storage.delete_file`` call: soft delete must never make one."""
    calls: list[str] = []
    monkeypatch.setattr(storage_mod, "delete_file", lambda key, *a, **k: calls.append(key))
    return calls


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create(name: str, token: str = "tok_a") -> str:
    resp = client.post("/api/projects", json={"name": name}, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _project_row(db: _SoftDeleteDb, project_id: str) -> dict[str, Any]:
    return next(row for row in db.tables["projects"] if row["id"] == project_id)


# The asset download is admin-only (role gating S3): soft delete is checked past it.
@pytest.mark.usefixtures("as_admin")
def test_deleted_project_hidden_from_list_get_assets_session_media(
    db: _SoftDeleteDb, storage_deletes: list[str]
) -> None:
    gone = _create("Borrado")
    kept = _create("Vivo")
    db.tables["audio_assets"].append(
        {
            "id": "asset-1",
            "project_id": gone,
            "user_id": "user-a",
            "kind": "original",
            "r2_key": "scope/projects/x/original/asset-1.wav",
        }
    )

    resp = client.delete(f"/api/projects/{gone}", headers=_auth("tok_a"))

    assert resp.status_code == 204, resp.text
    assert resp.content == b""
    # Only the service role wrote deleted_at, once, on the project row.
    deleted_at_writes = [u for u in db.updates if "deleted_at" in u[2]]
    assert [(role, table) for role, table, _ in deleted_at_writes] == [(SERVICE, "projects")]
    assert _project_row(db, gone)["deleted_at"]
    assert "deleted_at" not in _project_row(db, kept)
    # Soft delete: the rows and the objects stay.
    assert len(db.tables["audio_assets"]) == 1
    assert storage_deletes == []

    listed = client.get("/api/projects", headers=_auth("tok_a")).json()
    assert [p["id"] for p in listed] == [kept]

    base = f"/api/projects/{gone}"
    for method, url in (
        ("get", base),
        ("get", f"{base}/assets"),
        ("get", f"{base}/assets/asset-1/download"),
        ("get", f"{base}/state"),
        ("get", f"{base}/document"),
        ("post", f"{base}/session"),
    ):
        answer = client.request(method, url, headers=_auth("tok_a"))
        assert answer.status_code == 404, (method, url, answer.text)

    # The live project is untouched.
    assert client.get(f"/api/projects/{kept}", headers=_auth("tok_a")).status_code == 200


def test_delete_other_users_project_404(
    db: _SoftDeleteDb, storage_deletes: list[str]
) -> None:
    project_id = _create("Solo A")

    resp = client.delete(f"/api/projects/{project_id}", headers=_auth("tok_b"))

    assert resp.status_code == 404
    assert "deleted_at" not in _project_row(db, project_id)
    assert [u for u in db.updates if "deleted_at" in u[2]] == []
    assert [p["id"] for p in client.get("/api/projects", headers=_auth("tok_a")).json()] == [
        project_id
    ]
    assert storage_deletes == []


def test_delete_twice_is_404_and_keeps_the_first_stamp(db: _SoftDeleteDb) -> None:
    project_id = _create("Dos veces")
    assert client.delete(f"/api/projects/{project_id}", headers=_auth("tok_a")).status_code == 204
    first_stamp = _project_row(db, project_id)["deleted_at"]

    again = client.delete(f"/api/projects/{project_id}", headers=_auth("tok_a"))

    assert again.status_code == 404
    assert _project_row(db, project_id)["deleted_at"] == first_stamp


def test_delete_without_column_is_503_and_list_still_works(
    db: _SoftDeleteDb, storage_deletes: list[str]
) -> None:
    db.has_deleted_at_column = False
    project_id = _create("Sin columna")

    resp = client.delete(f"/api/projects/{project_id}", headers=_auth("tok_a"))

    assert resp.status_code == 503
    assert resp.json()["detail"]
    assert "deleted_at" not in _project_row(db, project_id)
    assert storage_deletes == []
    listed = client.get("/api/projects", headers=_auth("tok_a"))
    assert listed.status_code == 200
    assert [p["id"] for p in listed.json()] == [project_id]


def test_delete_without_service_role_key_is_503_and_writes_nothing(
    db: _SoftDeleteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = _create("Sin service role")
    monkeypatch.setattr(settings, "supabase_service_role_key", "")

    resp = client.delete(f"/api/projects/{project_id}", headers=_auth("tok_a"))

    assert resp.status_code == 503
    assert "deleted_at" not in _project_row(db, project_id)
    assert [u for u in db.updates if "deleted_at" in u[2]] == []


def test_delete_requires_a_token(db: _SoftDeleteDb) -> None:
    project_id = _create("Anónimo")

    assert client.delete(f"/api/projects/{project_id}").status_code == 401
    assert "deleted_at" not in _project_row(db, project_id)
