"""Bloque 3B S2a: an ``audio_assets.r2_key`` is signed only inside its owner's scope.

RLS lets a user write any ``r2_key`` into their own ``audio_assets`` row, and
the backend signs and downloads those keys with service credentials. So every
reader checks, BEFORE signing or downloading, that the key lies in the opaque
HMAC scope (``object_keys.owner_scope``) of the asset's owner, and rejects any
other key: another user's scope, the demo/legacy scopes, or the unscoped
``projects/...`` layout minted before this block.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.main import app
from audiomind.services import object_keys
from audiomind.services import storage as storage_mod
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)

client = TestClient(app)


@pytest.fixture
def db(fake_db: _FakeClient) -> _FakeClient:  # noqa: F811  (the shared fixture)
    return fake_db


@pytest.fixture
def signed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every key the backend signs (GET) and stub the PUT signer."""
    keys: list[str] = []

    def _sign(key: str, **_kw: Any) -> str:
        keys.append(key)
        return f"https://r2.example/{key}?sig=get"

    monkeypatch.setattr(storage_mod, "presigned_url", _sign)
    monkeypatch.setattr(
        storage_mod, "presigned_put_url", lambda key, **_kw: f"https://r2.example/{key}?sig=put"
    )
    return keys


def _original(token: str = "tok_a") -> dict[str, Any]:
    pid = client.post("/api/projects", json={"name": "P"}, headers=_auth(token)).json()["id"]
    resp = client.post(
        f"/api/projects/{pid}/assets/presign",
        json={"kind": "original", "original_filename": "toma.wav", "content_type": "audio/wav"},
        headers=_auth(token),
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


def _download(asset: dict[str, Any], token: str = "tok_a") -> Any:
    return client.get(
        f"/api/projects/{asset['project_id']}/assets/{asset['asset_id']}/download",
        headers=_auth(token),
    )


def _rewrite_key(db: _FakeClient, asset_id: str, key: str) -> None:
    """What RLS allows a user to do to their own row."""
    row = next(r for r in db.tables["audio_assets"] if r["id"] == asset_id)
    row["r2_key"] = key


class TestOwnerScopeRule:
    def test_a_key_in_the_owners_scope_belongs_to_the_owner(self) -> None:
        key = object_keys.project_asset_key("user-a", "p1", "original", "a1.wav")
        assert key.startswith(object_keys.owner_scope("user-a") + "/projects/p1/")
        assert object_keys.belongs_to_owner(key, "user-a")

    @pytest.mark.parametrize(
        "key",
        [
            "projects/p1/original/a1.wav",  # pre-3B unscoped layout
            "demo/sid/uuid/masters/x.wav",
            "legacy/sid/uuid/masters/x.wav",
            "",
        ],
    )
    def test_any_other_key_does_not(self, key: str) -> None:
        assert not object_keys.belongs_to_owner(key, "user-a")

    def test_another_users_scope_does_not(self) -> None:
        foreign = object_keys.project_asset_key("user-b", "p1", "original", "a1.wav")
        assert not object_keys.belongs_to_owner(foreign, "user-a")

    def test_a_bare_scope_prefix_without_separator_does_not(self) -> None:
        scope = object_keys.owner_scope("user-a")
        assert not object_keys.belongs_to_owner(scope + "x/projects/p1/a.wav", "user-a")
        assert not object_keys.belongs_to_owner("x" + scope + "/projects/p1/a.wav", "user-a")

    def test_no_owner_never_matches(self) -> None:
        key = object_keys.project_asset_key("user-a", "p1", "original", "a1.wav")
        assert not object_keys.belongs_to_owner(key, None)
        assert not object_keys.belongs_to_owner(key, "")


def _stored_key(db: _FakeClient, asset: dict[str, Any]) -> str:
    row = next(r for r in db.tables["audio_assets"] if r["id"] == asset["asset_id"])
    return str(row["r2_key"])


class TestPresignMintsOwnerScopedKeys:
    def test_the_minted_key_lies_in_the_callers_scope(
        self, db: _FakeClient, signed: list[str]
    ) -> None:
        asset = _original("tok_a")
        scope = object_keys.owner_scope("user-a")
        assert "r2_key" not in asset  # the key stays on the server (Bloque 3B S7)
        assert _stored_key(db, asset) == (
            f"{scope}/projects/{asset['project_id']}/original/{asset['asset_id']}.wav"
        )
        assert asset["put_url"].startswith(f"https://r2.example/{scope}/projects/")


# The asset download is admin-only (role gating S3): the scope check runs past it.
@pytest.mark.usefixtures("as_admin")
class TestDownloadSignsOnlyOwnerScopedKeys:
    def test_the_owners_minted_key_is_signed(
        self, db: _FakeClient, signed: list[str]
    ) -> None:
        asset = _original()
        resp = _download(asset)
        assert resp.status_code == 200, resp.text
        assert signed == [_stored_key(db, asset)]

    @pytest.mark.parametrize("foreign", ["other_user", "unscoped", "demo"])
    def test_a_rewritten_key_is_404_and_never_signed(
        self, db: _FakeClient, signed: list[str], foreign: str
    ) -> None:
        asset = _original("tok_a")
        key = {
            "other_user": object_keys.project_asset_key("user-b", "pb", "original", "ab.wav"),
            "unscoped": f"projects/{asset['project_id']}/original/{asset['asset_id']}.wav",
            "demo": "demo/sid/uuid/masters/x.wav",
        }[foreign]
        _rewrite_key(db, asset["asset_id"], key)

        resp = _download(asset)

        assert resp.status_code == 404
        assert resp.json()["detail"] == "Archivo no encontrado."
        assert signed == [], "a key outside the owner's scope was signed"


# ── Bloque 3B S2b: only the service role writes ``r2_key`` ─────────────────


class _ColumnGrantClient:
    """A token-scoped client under the S2b migration: ``r2_key`` is not writable.

    Delegates everything to the shared fake, except that inserting or updating
    an ``audio_assets`` row with ``r2_key`` fails the way PostgREST does when
    the ``authenticated`` role lacks the column privilege.
    """

    def __init__(self, inner: _FakeClient) -> None:
        self._inner = inner
        self.auth = inner.auth

    def table(self, name: str) -> Any:
        table = self._inner.table(name)
        if name != "audio_assets":
            return table
        for op in ("insert", "update", "upsert"):
            original = getattr(table, op)

            def _guarded(payload: Any, *a: Any, _orig: Any = original, **k: Any) -> Any:
                if isinstance(payload, dict) and "r2_key" in payload:
                    raise RuntimeError("permission denied for table audio_assets (r2_key)")
                return _orig(payload, *a, **k)

            setattr(table, op, _guarded)
        return table


class TestOnlyTheServiceRoleWritesTheKey:
    @pytest.fixture
    def column_grant(
        self, db: _FakeClient, monkeypatch: pytest.MonkeyPatch
    ) -> list[str | None]:
        """Token clients lack the column privilege; the service client has it."""
        import audiomind.api.projects as projects_mod
        from audiomind.config import settings

        tokens: list[str | None] = []

        def _factory(token: str | None = None) -> Any:
            tokens.append(token)
            return _ColumnGrantClient(db) if token else db

        monkeypatch.setattr(projects_mod.supabase_client, "get_supabase_client", _factory)
        monkeypatch.setattr(settings, "supabase_service_role_key", "service-role-for-tests")
        return tokens

    def test_presign_registers_the_key_through_the_service_role(
        self, db: _FakeClient, signed: list[str], column_grant: list[str | None]
    ) -> None:
        asset = _original("tok_a")

        stored = next(r for r in db.tables["audio_assets"] if r["id"] == asset["asset_id"])
        assert stored["r2_key"].endswith(f"/original/{asset['asset_id']}.wav")
        assert stored["user_id"] == "user-a"
        assert None in column_grant, "the key was never written with the service role"

    def test_presign_still_checks_ownership_with_the_callers_token(
        self, db: _FakeClient, signed: list[str], column_grant: list[str | None]
    ) -> None:
        pid = client.post("/api/projects", json={"name": "P"}, headers=_auth("tok_a")).json()["id"]

        resp = client.post(
            f"/api/projects/{pid}/assets/presign",
            json={"kind": "original", "original_filename": "x.wav", "content_type": "audio/wav"},
            headers=_auth("tok_b"),
        )

        assert resp.status_code == 404
        assert db.tables["audio_assets"] == []

    def test_presign_without_a_service_role_key_writes_nothing(
        self,
        db: _FakeClient,
        signed: list[str],
        column_grant: list[str | None],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from audiomind.config import settings

        monkeypatch.setattr(settings, "supabase_service_role_key", "")
        pid = client.post("/api/projects", json={"name": "P"}, headers=_auth("tok_a")).json()["id"]

        resp = client.post(
            f"/api/projects/{pid}/assets/presign",
            json={"kind": "original", "original_filename": "x.wav", "content_type": "audio/wav"},
            headers=_auth("tok_a"),
        )

        assert resp.status_code == 503
        assert db.tables["audio_assets"] == []
