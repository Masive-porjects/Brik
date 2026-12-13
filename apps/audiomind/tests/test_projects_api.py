"""Multi-tenant project document API: auth, CRUD, presigned upload, mix state.

The property under test is ownership. Every endpoint resolves the caller from
a Supabase token and only ever touches that user's rows. The suite therefore
drives the API through a FAKE Supabase client that both validates tokens
(``auth.get_user``) and stores rows, so "user B cannot read user A's project"
is exercised end to end rather than asserted against a stub that always agrees.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import audiomind.api.auth as auth_mod
import audiomind.api.projects as projects_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.services import object_keys
from audiomind.services import storage as storage_mod

client = TestClient(app)


# ── Fake Supabase client ───────────────────────────────────────────────────


class _FakeAuth:
    """Token → user resolver mirroring ``client.auth.get_user(token)``."""

    def __init__(self, users: dict[str, str]) -> None:
        self._users = users

    def get_user(self, token: str) -> Any:
        user_id = self._users.get(token)
        if user_id is None:
            raise RuntimeError("invalid JWT")
        return SimpleNamespace(user=SimpleNamespace(id=user_id))


class _FakeTable:
    """The slice of the PostgREST fluent builder the router actually uses."""

    def __init__(self, store: _FakeClient, name: str) -> None:
        self._store = store
        self._name = name
        self._op: str | None = None
        self._payload: dict[str, Any] | None = None
        self._patch: dict[str, Any] | None = None
        self._filters: list[tuple[str, Any]] = []
        self._limit: int | None = None
        self._on_conflict: str | None = None

    # builder
    def insert(self, payload: dict[str, Any]) -> _FakeTable:
        self._op, self._payload = "insert", payload
        return self

    def select(self, _cols: str = "*") -> _FakeTable:
        self._op = "select"
        return self

    def update(self, patch: dict[str, Any]) -> _FakeTable:
        self._op, self._patch = "update", patch
        return self

    def upsert(
        self, payload: dict[str, Any], on_conflict: str | None = None
    ) -> _FakeTable:
        self._op, self._payload, self._on_conflict = "upsert", payload, on_conflict
        return self

    def eq(self, column: str, value: Any) -> _FakeTable:
        self._filters.append((column, value))
        return self

    def limit(self, count: int) -> _FakeTable:
        self._limit = count
        return self

    # execution
    def execute(self) -> SimpleNamespace:
        rows = self._store.tables[self._name]
        if self._op == "insert":
            row = dict(self._payload or {})
            row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("created_at", "2026-10-08T00:00:00+00:00")
            row.setdefault("updated_at", row["created_at"])
            rows.append(row)
            return SimpleNamespace(data=[dict(row)])

        if self._op == "select":
            matched = self._match(rows)
            if self._limit is not None:
                matched = matched[: self._limit]
            return SimpleNamespace(data=[dict(r) for r in matched])

        if self._op == "update":
            matched = self._match(rows)
            for row in matched:
                row.update(self._patch or {})
            return SimpleNamespace(data=[dict(r) for r in matched])

        if self._op == "upsert":
            key = self._on_conflict
            payload = dict(self._payload or {})
            if key and payload.get(key) is not None:
                for row in rows:
                    if row.get(key) == payload[key]:
                        row.update(payload)
                        return SimpleNamespace(data=[dict(row)])
            payload.setdefault("id", str(uuid.uuid4()))
            rows.append(payload)
            return SimpleNamespace(data=[dict(payload)])

        return SimpleNamespace(data=[])

    def _match(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            row
            for row in rows
            if all(row.get(col) == val for col, val in self._filters)
        ]


class _FakeClient:
    """In-memory Supabase stand-in: token auth + three project tables."""

    def __init__(self, users: dict[str, str] | None = None) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {
            "projects": [],
            "audio_assets": [],
            "project_states": [],
            "project_documents": [],
        }
        self.auth = _FakeAuth(users or {})

    def table(self, name: str) -> _FakeTable:
        return _FakeTable(self, name)


@pytest.fixture
def fake_db(monkeypatch: pytest.MonkeyPatch) -> _FakeClient:
    """Install a fake Supabase client with two known users.

    ``tok_a`` → user-a, ``tok_b`` → user-b. Both the auth dependency and the
    CRUD endpoints read the factory through the module, so this single patch
    drives the whole request path.
    """
    fake = _FakeClient({"tok_a": "user-a", "tok_b": "user-b"})
    monkeypatch.setattr(
        projects_mod.supabase_client, "get_supabase_client", lambda *_a, **_k: fake
    )
    monkeypatch.setattr(settings, "license_key", "")
    # The presign writes the asset row with the service role (Bloque 3B S2b);
    # never depend on a developer .env for it.
    monkeypatch.setattr(settings, "supabase_service_role_key", "service-role-for-tests")
    return fake


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ── Auth unit ──────────────────────────────────────────────────────────────


class TestUserContext:
    def test_missing_header_is_401(self) -> None:
        with pytest.raises(HTTPException) as exc:
            auth_mod.get_user_context(authorization=None)
        assert exc.value.status_code == 401

    def test_malformed_header_is_401(self) -> None:
        with pytest.raises(HTTPException) as exc:
            auth_mod.get_user_context(authorization="Token abc")
        assert exc.value.status_code == 401

    def test_sealed_client_falls_back_to_dev_identity(self) -> None:
        """No Supabase (dev/test) → the fixed dev id, never a 500."""
        ctx = auth_mod.get_user_context(authorization="Bearer whatever")
        assert ctx.user_id == auth_mod.DEV_USER_ID
        assert ctx.token is None

    def test_valid_token_resolves_the_supabase_user(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeClient({"tok_a": "user-a"})
        monkeypatch.setattr(
            auth_mod.supabase_client, "get_supabase_client", lambda *_a, **_k: fake
        )
        ctx = auth_mod.get_user_context(authorization="Bearer tok_a")
        assert ctx.user_id == "user-a"
        assert ctx.token == "tok_a"

    def test_unresolvable_token_is_401(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeClient({})  # no token maps to a user
        monkeypatch.setattr(
            auth_mod.supabase_client, "get_supabase_client", lambda *_a, **_k: fake
        )
        with pytest.raises(HTTPException) as exc:
            auth_mod.get_user_context(authorization="Bearer bogus")
        assert exc.value.status_code == 401


# ── Projects ───────────────────────────────────────────────────────────────


class TestProjects:
    def test_create_returns_201_and_owns_the_row(self, fake_db: _FakeClient) -> None:
        resp = client.post(
            "/api/projects",
            json={"name": "Mi tema", "bpm": 120},
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["name"] == "Mi tema"
        assert body["bpm"] == 120
        assert body["user_id"] == "user-a"
        # The stored row is owned by the token's user.
        assert fake_db.tables["projects"][0]["user_id"] == "user-a"

    def test_list_is_scoped_to_the_caller(self, fake_db: _FakeClient) -> None:
        client.post("/api/projects", json={"name": "A1"}, headers=_auth("tok_a"))
        client.post("/api/projects", json={"name": "B1"}, headers=_auth("tok_b"))

        a_list = client.get("/api/projects", headers=_auth("tok_a")).json()
        b_list = client.get("/api/projects", headers=_auth("tok_b")).json()
        assert [p["name"] for p in a_list] == ["A1"]
        assert [p["name"] for p in b_list] == ["B1"]

    def test_get_theirs_works_theirs_is_404(self, fake_db: _FakeClient) -> None:
        created = client.post(
            "/api/projects", json={"name": "Solo A"}, headers=_auth("tok_a")
        ).json()
        url = f"/api/projects/{created['id']}"

        theirs = client.get(url, headers=_auth("tok_a"))
        assert theirs.status_code == 200
        # User B must not even learn the project exists.
        assert client.get(url, headers=_auth("tok_b")).status_code == 404

    def test_missing_token_is_401(self, fake_db: _FakeClient) -> None:
        assert client.get("/api/projects").status_code == 401


# ── Presigned direct-to-R2 upload ──────────────────────────────────────────


class TestPresignAssets:
    @pytest.fixture(autouse=True)
    def _stub_presign(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            storage_mod,
            "presigned_put_url",
            lambda key, **kw: f"https://r2.example/{key}?sig=put",
        )

    def _project(self, token: str = "tok_a") -> str:
        return client.post(
            "/api/projects", json={"name": "P"}, headers=_auth(token)
        ).json()["id"]

    def test_presign_registers_asset_and_returns_a_put_url(
        self, fake_db: _FakeClient
    ) -> None:
        pid = self._project()
        resp = client.post(
            f"/api/projects/{pid}/assets/presign",
            json={
                "kind": "original",
                "original_filename": "toma.wav",
                "content_type": "audio/wav",
            },
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        # Owner-scoped key (Bloque 3B S2a): ``{owner_scope}/projects/{pid}/...``.
        scope = object_keys.owner_scope("user-a")
        assert body["put_url"].startswith(f"https://r2.example/{scope}/projects/")
        # Bloque 3B S7 (F4): the client never gets a storage key.
        assert "r2_key" not in body
        # The row is already owned and parked in the store.
        stored = fake_db.tables["audio_assets"][0]
        assert stored["user_id"] == "user-a"
        assert stored["r2_key"].startswith(f"{scope}/projects/{pid}/original/")
        assert stored["r2_key"].endswith(".wav")
        assert body["put_url"].startswith(f"https://r2.example/{stored['r2_key']}")
        # Develop still has the legacy NOT NULL ``type`` column (Bloque 3A U2).
        assert stored["type"] == stored["kind"] == "original"

    def test_presign_on_a_foreign_project_is_404(self, fake_db: _FakeClient) -> None:
        pid = self._project("tok_a")
        resp = client.post(
            f"/api/projects/{pid}/assets/presign",
            json={"kind": "original", "content_type": "audio/wav"},
            headers=_auth("tok_b"),
        )
        assert resp.status_code == 404

    def test_stem_without_name_is_422(self, fake_db: _FakeClient) -> None:
        pid = self._project()
        resp = client.post(
            f"/api/projects/{pid}/assets/presign",
            json={"kind": "stem", "content_type": "audio/wav"},
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 422

    def test_complete_records_introspection(self, fake_db: _FakeClient) -> None:
        pid = self._project()
        asset = client.post(
            f"/api/projects/{pid}/assets/presign",
            json={"kind": "original", "content_type": "audio/wav"},
            headers=_auth("tok_a"),
        ).json()

        resp = client.patch(
            f"/api/projects/{pid}/assets/{asset['asset_id']}",
            json={
                "duration_seconds": 12.5,
                "sample_rate": 44100,
                "channels": 2,
                "format": "wav",
                "size_bytes": 1024,
                "media_hash": "abc123",
            },
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["duration_seconds"] == 12.5
        assert body["media_hash"] == "abc123"
        assert "r2_key" not in body
        listed = client.get(f"/api/projects/{pid}/assets", headers=_auth("tok_a"))
        assert listed.status_code == 200, listed.text
        assert listed.json() and all("r2_key" not in row for row in listed.json())

    def test_complete_on_foreign_asset_is_404(self, fake_db: _FakeClient) -> None:
        pid = self._project("tok_a")
        asset = client.post(
            f"/api/projects/{pid}/assets/presign",
            json={"kind": "original", "content_type": "audio/wav"},
            headers=_auth("tok_a"),
        ).json()
        resp = client.patch(
            f"/api/projects/{pid}/assets/{asset['asset_id']}",
            json={"duration_seconds": 1.0},
            headers=_auth("tok_b"),
        )
        assert resp.status_code == 404

    def test_list_assets_is_scoped(self, fake_db: _FakeClient) -> None:
        pid = self._project("tok_a")
        client.post(
            f"/api/projects/{pid}/assets/presign",
            json={"kind": "original", "content_type": "audio/wav"},
            headers=_auth("tok_a"),
        )
        mine = client.get(f"/api/projects/{pid}/assets", headers=_auth("tok_a"))
        theirs = client.get(f"/api/projects/{pid}/assets", headers=_auth("tok_b"))
        assert mine.status_code == 200 and len(mine.json()) == 1
        assert theirs.status_code == 404

    def test_assets_carry_the_role_parsed_from_the_key(self, fake_db: _FakeClient) -> None:
        """Bloque 3B B3 (ND2): role, preset and source come from the server-only key."""
        pid = self._project("tok_a")
        client.post(
            f"/api/projects/{pid}/assets/presign",
            json={"kind": "original", "content_type": "audio/wav"},
            headers=_auth("tok_a"),
        )
        master_id = str(uuid.uuid4())
        fake_db.tables["audio_assets"].append(
            {
                "id": master_id,
                "project_id": pid,
                "user_id": "user-a",
                "kind": "master",
                "r2_key": object_keys.project_master_key("user-a", pid, "mix", "fuego", master_id),
                "created_at": "2026-12-02T00:00:00+00:00",
            }
        )
        fake_db.tables["audio_assets"].append(
            {
                "id": str(uuid.uuid4()),
                "project_id": pid,
                "user_id": "user-a",
                "kind": "master",
                "r2_key": f"projects/{pid}/masters/legacy.wav",  # unscoped layout
                "created_at": "2026-12-03T00:00:00+00:00",
            }
        )

        rows = client.get(f"/api/projects/{pid}/assets", headers=_auth("tok_a")).json()

        assert [(r["role"], r["preset_id"], r["source"]) for r in rows] == [
            ("original", None, None),
            ("master", "fuego", "mix"),
            (None, None, None),
        ]


# ── Library (Bloque 4B U1) ─────────────────────────────────────────────────


class TestLibrary:
    """``GET /projects/library``: each live project with its files and draft."""

    def _asset(self, fake_db: _FakeClient, pid: str, user: str, kind: str, key: str, at: str) -> None:
        fake_db.tables["audio_assets"].append(
            {"id": str(uuid.uuid4()), "project_id": pid, "user_id": user, "kind": kind, "r2_key": key, "created_at": at}
        )

    def test_lists_projects_with_their_files_and_draft(self, fake_db: _FakeClient) -> None:
        old = client.post("/api/projects", json={"name": "Vieja"}, headers=_auth("tok_a")).json()["id"]
        new = client.post("/api/projects", json={"name": "Nueva"}, headers=_auth("tok_a")).json()["id"]
        fake_db.tables["projects"][0]["updated_at"] = "2026-12-01T00:00:00+00:00"
        fake_db.tables["projects"][1]["updated_at"] = "2026-12-05T00:00:00+00:00"
        self._asset(fake_db, new, "user-a", "original", object_keys.project_asset_key("user-a", new, "original", f"{uuid.uuid4()}.wav"), "2026-12-05T01:00:00+00:00")
        self._asset(fake_db, new, "user-a", "master", object_keys.project_master_key("user-a", new, "mix", "cinta", str(uuid.uuid4())), "2026-12-05T03:00:00+00:00")
        self._asset(fake_db, new, "user-a", "stem", object_keys.project_asset_key("user-a", new, "stems", "job1", "vocals.wav"), "2026-12-05T02:00:00+00:00")
        fake_db.tables["audio_assets"][-1]["stem_name"] = "vocals"
        fake_db.tables["project_documents"].append(
            {
                "id": "d1",
                "project_id": new,
                "user_id": "user-a",
                "updated_at": "2026-12-05T04:00:00+00:00",
                "document_json": {"master_intent": {"preset_id": "cinta"}},
            }
        )

        resp = client.get("/api/projects/library", headers=_auth("tok_a"))

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert [e["project"]["name"] for e in body] == ["Nueva", "Vieja"]
        newest = body[0]
        assert [(a["role"], a["preset_id"], a["source"]) for a in newest["assets"]] == [
            ("original", None, None),
            ("master", "cinta", "mix"),
        ]
        assert newest["draft"] == {"updated_at": "2026-12-05T04:00:00+00:00", "preset_id": "cinta"}
        assert body[1]["assets"] == [] and body[1]["draft"] is None
        assert old in {e["project"]["id"] for e in body}

    def test_is_scoped_to_the_caller_and_skips_deleted_projects(self, fake_db: _FakeClient) -> None:
        mine = client.post("/api/projects", json={"name": "Mía"}, headers=_auth("tok_a")).json()["id"]
        gone = client.post("/api/projects", json={"name": "Borrada"}, headers=_auth("tok_a")).json()["id"]
        theirs = client.post("/api/projects", json={"name": "Ajena"}, headers=_auth("tok_b")).json()["id"]
        fake_db.tables["projects"][1]["deleted_at"] = "2026-12-05T00:00:00+00:00"
        self._asset(fake_db, theirs, "user-b", "original", object_keys.project_asset_key("user-b", theirs, "original", f"{uuid.uuid4()}.wav"), "2026-12-05T00:00:00+00:00")

        body = client.get("/api/projects/library", headers=_auth("tok_a")).json()

        assert [e["project"]["id"] for e in body] == [mine]
        assert body[0]["assets"] == []
        assert gone not in {e["project"]["id"] for e in body}

    def test_missing_token_is_401(self, fake_db: _FakeClient) -> None:
        assert client.get("/api/projects/library").status_code == 401


# ── Asset download (presigned GET) ─────────────────────────────────────────


@pytest.mark.usefixtures("as_admin")
class TestAssetDownload:
    @pytest.fixture(autouse=True)
    def _stub_presign(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Se stubean ambas firmas: la de subida la usa `presign_asset` para
        # crear el asset, y la de bajada es la que ejercita el endpoint nuevo.
        monkeypatch.setattr(
            storage_mod,
            "presigned_put_url",
            lambda key, **kw: f"https://r2.example/{key}?sig=put",
        )
        monkeypatch.setattr(
            storage_mod,
            "presigned_url",
            lambda key, **kw: f"https://r2.example/{key}?sig=get",
        )

    def _project(self, token: str = "tok_a") -> str:
        return client.post(
            "/api/projects", json={"name": "P"}, headers=_auth(token)
        ).json()["id"]

    def _original(
        self, token: str = "tok_a", filename: str = "toma.wav"
    ) -> dict[str, Any]:
        pid = self._project(token)
        return client.post(
            f"/api/projects/{pid}/assets/presign",
            json={
                "kind": "original",
                "original_filename": filename,
                "content_type": "audio/wav",
            },
            headers=_auth(token),
        ).json()

    def test_download_signs_the_asset_and_keeps_the_original_name(
        self, fake_db: _FakeClient
    ) -> None:
        asset = self._original(filename="Toma con espacios & signos.wav")
        resp = client.get(
            f"/api/projects/{asset['project_id']}/assets/{asset['asset_id']}/download",
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["download_url"].startswith("https://r2.example/")
        assert "r2_key" not in body
        # El nombre original se devuelve tal cual (sin limpiar) para la UI.
        assert body["original_filename"] == "Toma con espacios & signos.wav"

    def test_download_of_a_foreign_asset_is_404(self, fake_db: _FakeClient) -> None:
        asset = self._original("tok_a")
        resp = client.get(
            f"/api/projects/{asset['project_id']}/assets/{asset['asset_id']}/download",
            headers=_auth("tok_b"),
        )
        # `detail` propio (no el "Not Found" del router) prueba que la ruta
        # existe y que el 404 es la respuesta de ownership, no un route miss.
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Proyecto no encontrado."

    def test_download_of_an_unknown_asset_is_404(self, fake_db: _FakeClient) -> None:
        pid = self._project()
        resp = client.get(
            f"/api/projects/{pid}/assets/{uuid.uuid4()}/download",
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Archivo no encontrado."


# ── Mix state ──────────────────────────────────────────────────────────────


class TestMixState:
    def _project(self, token: str = "tok_a") -> str:
        return client.post(
            "/api/projects", json={"name": "P"}, headers=_auth(token)
        ).json()["id"]

    def test_uninitialised_state_is_empty(self, fake_db: _FakeClient) -> None:
        pid = self._project()
        resp = client.get(f"/api/projects/{pid}/state", headers=_auth("tok_a"))
        assert resp.status_code == 200
        body = resp.json()
        assert body["state"] == {}
        assert body["undo_stack"] == []

    def test_upsert_then_read_round_trips(self, fake_db: _FakeClient) -> None:
        pid = self._project()
        state = {"faders": {"drums": -3.0, "vocals": 1.5}, "master": -1.0}
        up = client.patch(
            f"/api/projects/{pid}/state",
            json={"state": state, "undo_stack": [{"faders": {}}]},
            headers=_auth("tok_a"),
        )
        assert up.status_code == 200, up.text

        got = client.get(f"/api/projects/{pid}/state", headers=_auth("tok_a")).json()
        assert got["state"] == state
        assert len(got["undo_stack"]) == 1

    def test_upsert_replaces_not_appends(self, fake_db: _FakeClient) -> None:
        """project_id is the PK: a second autosave must not pile up a row."""
        pid = self._project()
        client.patch(
            f"/api/projects/{pid}/state",
            json={"state": {"master": -6.0}},
            headers=_auth("tok_a"),
        )
        client.patch(
            f"/api/projects/{pid}/state",
            json={"state": {"master": -2.0}},
            headers=_auth("tok_a"),
        )
        assert len(fake_db.tables["project_states"]) == 1
        got = client.get(f"/api/projects/{pid}/state", headers=_auth("tok_a")).json()
        assert got["state"]["master"] == -2.0

    def test_state_is_isolated_between_users(self, fake_db: _FakeClient) -> None:
        pid_a = self._project("tok_a")
        pid_b = self._project("tok_b")
        client.patch(
            f"/api/projects/{pid_a}/state",
            json={"state": {"master": -3.0}},
            headers=_auth("tok_a"),
        )
        # B sees their own empty state, never A's.
        got_b = client.get(
            f"/api/projects/{pid_b}/state", headers=_auth("tok_b")
        ).json()
        assert got_b["state"] == {}

    def test_foreign_state_upsert_is_404(self, fake_db: _FakeClient) -> None:
        pid = self._project("tok_a")
        resp = client.patch(
            f"/api/projects/{pid}/state",
            json={"state": {}},
            headers=_auth("tok_b"),
        )
        assert resp.status_code == 404


# ── Storage unit ───────────────────────────────────────────────────────────


class TestPresignedPutUrl:
    def test_put_url_is_signed_for_put_object(self, monkeypatch) -> None:
        calls: dict[str, Any] = {}

        def _fake_generate(operation: str, **params: Any) -> str:
            calls["operation"] = operation
            calls.update(params)
            return "https://r2.example/put-url"

        monkeypatch.setattr(
            storage_mod,
            "get_s3_client",
            lambda: SimpleNamespace(generate_presigned_url=_fake_generate),
        )
        monkeypatch.setattr(settings, "r2_bucket", "wave", raising=False)

        url = storage_mod.presigned_put_url(
            "projects/p1/original/a.wav", content_type="audio/wav", expires_in=60
        )
        assert url == "https://r2.example/put-url"
        assert calls["operation"] == "put_object"
        assert calls["Params"]["Key"] == "projects/p1/original/a.wav"
        assert calls["Params"]["ContentType"] == "audio/wav"
        assert calls["ExpiresIn"] == 60
