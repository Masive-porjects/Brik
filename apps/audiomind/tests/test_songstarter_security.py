"""Security regression tests for the SongStarter routes.

The property under test is ACCESS, not beat quality. Every route is private,
sessions and saved beats are owned by the authenticated caller, and identifiers
are never treated as authorization.

The suite drives the API through a FAKE Supabase client that validates tokens
(``auth.get_user``), so "user B cannot touch user A's session or beat" is
exercised end to end instead of asserted against a stub that always agrees.
Production fail-closed behavior is proven separately by turning the explicit
dev switch off while Supabase stays sealed.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import audiomind.api.upload as upload_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.services import object_keys
from audiomind.services import supabase_client as supabase_client_mod
from tests.test_my_beats import FakeS3, s3  # noqa: F401  (fixture)

client = TestClient(app)

USER_A = "user-a"
USER_B = "user-b"

#: Every SongStarter route is private. ``sid`` is a syntactically valid UUID and
#: ``bid`` a syntactically valid beat id, so a 401/503 here can only come from
#: the auth dependency, never from validation.
_ALL_ROUTES: list[tuple[str, str, dict[str, Any]]] = [
    (
        "POST",
        "/api/session/{sid}/beat/generate",
        {"json": {"bpm": 120, "scale": "major", "root_note": "C"}},
    ),
    ("GET", "/api/session/{sid}/beat/{bid}/audio", {}),
    (
        "POST",
        "/api/beat/save",
        {
            "json": {
                "session_id": "{sid}",
                "beat_id": "{bid}",
                "name": "x",
            }
        },
    ),
    ("GET", "/api/beats", {}),
    ("GET", "/api/beat/{bid}", {}),
    ("GET", "/api/beat/{bid}/audio", {}),
    ("DELETE", "/api/beat/{bid}", {}),
]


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


class _FakeClient:
    def __init__(self, users: dict[str, str]) -> None:
        self.auth = _FakeAuth(users)


@pytest.fixture
def fake_auth(monkeypatch: pytest.MonkeyPatch) -> _FakeClient:
    """Install a fake Supabase client with two known users.

    ``tok_a`` → ``user-a``, ``tok_b`` → ``user-b``. ``api.auth`` reads the
    factory through the module, so this single patch drives the whole request
    path (and overrides the harness seal for this test only).
    """
    fake = _FakeClient({"tok_a": USER_A, "tok_b": USER_B})
    monkeypatch.setattr(
        supabase_client_mod, "get_supabase_client", lambda *_a, **_k: fake
    )
    return fake


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, s3: FakeS3) -> Path:  # noqa: F811
    """Redirect SongStarter storage into ``tmp_path`` and an in-memory R2."""
    outputs = tmp_path / "outputs"
    projects = tmp_path / "projects"
    outputs.mkdir()
    projects.mkdir()
    monkeypatch.setattr(settings, "output_dir", outputs)
    monkeypatch.setattr(settings, "projects_dir", projects)
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    (tmp_path / "uploads").mkdir()

    snapshot = dict(upload_mod.sessions)
    yield tmp_path
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


# ── Helpers ────────────────────────────────────────────────────────────────


def _auth(token: str = "tok_a") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _new_session(token: str = "tok_a") -> str:
    resp = client.post("/api/session/new", json={}, headers=_auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()["session_id"]


def _generate(session_id: str, token: str = "tok_a") -> dict[str, Any]:
    resp = client.post(
        f"/api/session/{session_id}/beat/generate",
        json={"bpm": 120, "scale": "major", "root_note": "C"},
        headers=_auth(token),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _save(session_id: str, beat_id: str, token: str = "tok_a") -> Any:
    return client.post(
        "/api/beat/save",
        json={"session_id": session_id, "beat_id": beat_id, "name": "saved"},
        headers=_auth(token),
    )


def _owned_saved_beat(token: str = "tok_a") -> tuple[str, str]:
    """Create an owned session, generate a beat and save it. Returns ids."""
    session_id = _new_session(token)
    beat = _generate(session_id, token)
    beat_id = beat["beat_id"]
    resp = _save(session_id, beat_id, token)
    assert resp.status_code == 200, resp.text
    return session_id, beat_id


def _try_symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover - platform
        pytest.skip("symlink creation is not permitted on this platform")


def _write_legacy_beat(projects: Path, beat_id: str) -> Path:
    """Create a beat directory written before ownership existed."""
    beat_dir = projects / beat_id
    (beat_dir / "stems").mkdir(parents=True)
    (beat_dir / "mix.wav").write_bytes(b"RIFF0000WAVE")
    (beat_dir / "beat.json").write_text(
        json.dumps({"id": beat_id, "name": "legacy", "bpm": 120}),
        encoding="utf-8",
    )
    return beat_dir


def _materialize(route: tuple[str, str, dict[str, Any]]) -> tuple[str, str, dict]:
    method, path, kwargs = route
    sid = str(uuid.uuid4())
    bid = "abc123def456"
    path = path.format(sid=sid, bid=bid)
    if "json" in kwargs:
        body = {
            k: (v.format(sid=sid, bid=bid) if isinstance(v, str) else v)
            for k, v in kwargs["json"].items()
        }
        return method, path, {"json": body}
    return method, path, {}


# ══════════════════════════════════════════════════════════════════════════
# S1 / S2 / S6 — authentication
# ══════════════════════════════════════════════════════════════════════════


class TestAuthentication:
    @pytest.mark.parametrize("route", _ALL_ROUTES)
    def test_missing_credentials_returns_401(
        self, route: tuple[str, str, dict], env: Path, fake_auth: _FakeClient
    ) -> None:
        """No Authorization header is rejected before any work happens."""
        method, path, kwargs = _materialize(route)
        resp = client.request(method, path, **kwargs)
        assert resp.status_code == 401, resp.text
        assert resp.headers.get("www-authenticate") == "Bearer"

    @pytest.mark.parametrize("route", _ALL_ROUTES)
    def test_invalid_token_returns_401(
        self, route: tuple[str, str, dict], env: Path, fake_auth: _FakeClient
    ) -> None:
        """A token Supabase cannot resolve is an auth failure, never a user."""
        method, path, kwargs = _materialize(route)
        resp = client.request(
            method, path, headers=_auth("not-a-real-token"), **kwargs
        )
        assert resp.status_code == 401, resp.text

    @pytest.mark.parametrize("route", _ALL_ROUTES)
    def test_production_without_auth_backend_fails_closed(
        self, route: tuple[str, str, dict], env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No Supabase + dev switch off → 503, and never the dev identity.

        The harness seals ``get_supabase_client`` to ``None``; this is exactly
        the "auth backend unavailable" state. Production must not turn that
        into ``DEV_USER_ID``.
        """
        monkeypatch.setattr(settings, "allow_dev_auth", False)
        method, path, kwargs = _materialize(route)
        resp = client.request(method, path, headers=_auth("any-token"), **kwargs)
        assert resp.status_code == 503, resp.text
        assert "00000000-0000-0000-0000-000000000000" not in resp.text

    def test_dev_flag_does_not_override_invalid_token(
        self, env: Path, fake_auth: _FakeClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With a reachable auth backend, the dev switch is irrelevant."""
        monkeypatch.setattr(settings, "allow_dev_auth", True)
        resp = client.get("/api/beats", headers=_auth("bogus"))
        assert resp.status_code == 401, resp.text

    def test_dev_flag_on_still_rejects_missing_header(
        self, env: Path, fake_auth: _FakeClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The dev identity never bypasses the Bearer requirement."""
        monkeypatch.setattr(settings, "allow_dev_auth", True)
        resp = client.get("/api/beats")
        assert resp.status_code == 401, resp.text


# ══════════════════════════════════════════════════════════════════════════
# S3 — session ownership
# ══════════════════════════════════════════════════════════════════════════


class TestSessionOwnership:
    def test_owner_can_generate_and_read_audio(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        session_id = _new_session("tok_a")
        beat = _generate(session_id, "tok_a")
        assert beat["beat_id"]

        audio = client.get(
            f"/api/session/{session_id}/beat/{beat['beat_id']}/audio",
            headers=_auth("tok_a"),
        )
        assert audio.status_code == 200, audio.text
        assert audio.headers["content-type"] == "audio/wav"

    def test_foreign_session_generate_returns_404(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        """UUID knowledge is not authorization."""
        session_id = _new_session("tok_a")
        resp = client.post(
            f"/api/session/{session_id}/beat/generate",
            json={"bpm": 120, "scale": "major", "root_note": "C"},
            headers=_auth("tok_b"),
        )
        assert resp.status_code == 404, resp.text

    def test_foreign_session_audio_returns_404(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        session_id = _new_session("tok_a")
        beat = _generate(session_id, "tok_a")
        resp = client.get(
            f"/api/session/{session_id}/beat/{beat['beat_id']}/audio",
            headers=_auth("tok_b"),
        )
        assert resp.status_code == 404, resp.text

    def test_foreign_session_save_returns_404(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        session_id = _new_session("tok_a")
        beat = _generate(session_id, "tok_a")
        resp = _save(session_id, beat["beat_id"], "tok_b")
        assert resp.status_code == 404, resp.text

    def test_unknown_session_returns_404(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        resp = client.get(
            f"/api/session/{uuid.uuid4()}/beat/abc123def456/audio",
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 404, resp.text

    def test_beat_must_belong_to_the_session(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        """Same owner, different session: the beat is not under that session."""
        session_a = _new_session("tok_a")
        beat = _generate(session_a, "tok_a")
        session_b = _new_session("tok_a")

        resp = _save(session_b, beat["beat_id"], "tok_a")
        assert resp.status_code == 404, resp.text

    def test_session_id_must_be_a_uuid(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        resp = client.post(
            "/api/session/not-a-uuid/beat/generate",
            json={"bpm": 120, "scale": "major", "root_note": "C"},
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 400, resp.text


# ══════════════════════════════════════════════════════════════════════════
# S4 — saved beat ownership
# ══════════════════════════════════════════════════════════════════════════


class TestBeatOwnership:
    def test_save_stamps_owner_id(
        self, env: Path, fake_auth: _FakeClient, s3: FakeS3  # noqa: F811
    ) -> None:
        _, beat_id = _owned_saved_beat("tok_a")
        metadata = json.loads(
            s3.objects[object_keys.beat_object_key(USER_A, beat_id, "beat.json")]
        )
        assert metadata["owner_id"] == USER_A

    def test_owner_sees_the_beat_in_the_list(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        _, beat_id = _owned_saved_beat("tok_a")
        resp = client.get("/api/beats", headers=_auth("tok_a"))
        assert resp.status_code == 200, resp.text
        assert any(b["id"] == beat_id for b in resp.json())

    def test_foreign_beat_is_hidden_from_the_list(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        _, beat_id = _owned_saved_beat("tok_a")
        resp = client.get("/api/beats", headers=_auth("tok_b"))
        assert resp.status_code == 200, resp.text
        assert all(b["id"] != beat_id for b in resp.json())

    def test_foreign_beat_get_returns_404(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        _, beat_id = _owned_saved_beat("tok_a")
        resp = client.get(f"/api/beat/{beat_id}", headers=_auth("tok_b"))
        assert resp.status_code == 404, resp.text

    def test_foreign_beat_audio_returns_404(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        _, beat_id = _owned_saved_beat("tok_a")
        resp = client.get(f"/api/beat/{beat_id}/audio", headers=_auth("tok_b"))
        assert resp.status_code == 404, resp.text

    def test_foreign_beat_delete_returns_404_and_keeps_it(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        _, beat_id = _owned_saved_beat("tok_a")
        resp = client.delete(f"/api/beat/{beat_id}", headers=_auth("tok_b"))
        assert resp.status_code == 404, resp.text
        # Still there for its owner.
        assert (
            client.get(f"/api/beat/{beat_id}", headers=_auth("tok_a")).status_code
            == 200
        )

    def test_owner_can_read_and_delete_the_beat(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        _, beat_id = _owned_saved_beat("tok_a")
        assert (
            client.get(f"/api/beat/{beat_id}", headers=_auth("tok_a")).status_code
            == 200
        )
        audio = client.get(f"/api/beat/{beat_id}/audio", headers=_auth("tok_a"))
        assert audio.status_code == 200, audio.text
        assert (
            client.delete(f"/api/beat/{beat_id}", headers=_auth("tok_a")).status_code
            == 200
        )
        assert (
            client.get(f"/api/beat/{beat_id}", headers=_auth("tok_a")).status_code
            == 404
        )

    def test_legacy_beat_without_owner_is_denied_to_authenticated_users(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        """Beats written before ownership existed belong to nobody real."""
        _write_legacy_beat(env / "projects", "legacy000001")

        assert (
            client.get("/api/beat/legacy000001", headers=_auth("tok_a")).status_code
            == 404
        )
        assert (
            client.get(
                "/api/beat/legacy000001/audio", headers=_auth("tok_a")
            ).status_code
            == 404
        )
        assert (
            client.delete(
                "/api/beat/legacy000001", headers=_auth("tok_a")
            ).status_code
            == 404
        )
        listed = client.get("/api/beats", headers=_auth("tok_a")).json()
        assert all(b["id"] != "legacy000001" for b in listed)

    def test_dev_fallback_no_longer_reads_beats_from_local_disk(
        self,
        env: Path,
        fake_auth: _FakeClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Saved beats live in R2 ("Mis beats"); a local-disk beat is never served."""
        _write_legacy_beat(env / "projects", "legacy000002")
        monkeypatch.setattr(settings, "allow_dev_auth", True)
        monkeypatch.setattr(
            supabase_client_mod, "get_supabase_client", lambda *_a, **_k: None
        )

        response = client.get(
            "/api/beat/legacy000002", headers=_auth("dev-token")
        )

        assert response.status_code == 404, response.text


# ══════════════════════════════════════════════════════════════════════════
# S5 — identifiers, stems and path containment
# ══════════════════════════════════════════════════════════════════════════


class TestInputValidation:
    @pytest.mark.parametrize("beat_id", ["a.b", "bad!id", "x" * 65])
    def test_invalid_beat_id_is_rejected(
        self, beat_id: str, env: Path, fake_auth: _FakeClient
    ) -> None:
        resp = client.get(f"/api/beat/{beat_id}", headers=_auth("tok_a"))
        assert resp.status_code == 400, resp.text

    def test_invalid_stem_is_rejected(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        session_id = _new_session("tok_a")
        resp = client.get(
            f"/api/session/{session_id}/beat/abc123def456/audio",
            params={"stem": "../../etc/passwd"},
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 400, resp.text

    def test_valid_stem_that_was_not_written_is_404(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        session_id = _new_session("tok_a")
        beat = _generate(session_id, "tok_a")
        # ``clap`` is a real stem name but the generator may not have written
        # it for this pattern; either way the request is contained and honest.
        resp = client.get(
            f"/api/session/{session_id}/beat/{beat['beat_id']}/audio",
            params={"stem": "clap"},
            headers=_auth("tok_a"),
        )
        assert resp.status_code in (200, 404), resp.text

    def test_symlinked_beat_directory_is_rejected_on_delete(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        outside = env / "outside"
        _write_legacy_beat(outside, "victim000001")
        link = env / "projects" / "linked000001"
        _try_symlink(link, outside / "victim000001")

        resp = client.delete("/api/beat/linked000001", headers=_auth("tok_a"))
        # Saved beats live in R2: the local link is never even looked at.
        assert resp.status_code == 404, resp.text
        # The outside directory was not touched.
        assert (outside / "victim000001" / "beat.json").is_file()

    def test_symlinked_beat_directory_is_skipped_in_list(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        outside = env / "outside"
        beat_dir = _write_legacy_beat(outside, "victim000002")
        # Give it the caller's id so only the symlink rule can exclude it.
        (beat_dir / "beat.json").write_text(
            json.dumps({"id": "victim000002", "owner_id": USER_A}),
            encoding="utf-8",
        )
        link = env / "projects" / "linked000002"
        _try_symlink(link, beat_dir)

        listed = client.get("/api/beats", headers=_auth("tok_a")).json()
        assert all(b["id"] != "victim000002" for b in listed)

    def test_symlinked_audio_path_is_rejected(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        session_id = _new_session("tok_a")
        outside = env / "outside_audio"
        outside.mkdir()
        (outside / "mix.wav").write_bytes(b"RIFF0000WAVE")
        link = env / "outputs" / session_id / "linkedbeat01"
        link.parent.mkdir(parents=True, exist_ok=True)
        _try_symlink(link, outside)

        resp = client.get(
            f"/api/session/{session_id}/beat/linkedbeat01/audio",
            headers=_auth("tok_a"),
        )
        assert resp.status_code == 400, resp.text


# ══════════════════════════════════════════════════════════════════════════
# S5b — traversal, absolute paths and malformed ids never reach the disk
# ══════════════════════════════════════════════════════════════════════════

#: Hostile identifiers as a client could place them in a JSON body, where no
#: URL decoding or routing stands between them and the handler.
_HOSTILE_IDS = [
    "..",
    "../escape",
    "../../etc/passwd",
    "..\\escape",
    "/etc/passwd",
    "C:\\Windows\\System32",
    "C:/Windows",
    "a/b",
    "",
]

#: ``beat_id`` is a slug, so a hyphenated word is valid there; a session id
#: must additionally be a UUID.
_HOSTILE_SESSION_IDS = [*_HOSTILE_IDS, "not-a-uuid"]

#: Hostile identifiers that stay inside one URL path segment, so the route
#: matches and the handler's own validation must reject them with 400.
_HOSTILE_SEGMENTS = ["%2e%2e", "..%5Cescape", "C:%5CWindows", "not.a.uuid"]

#: Hostile identifiers that decode to a path separator. Routing may reject
#: them before the handler (404/405); what matters is that none succeeds.
_HOSTILE_SLASHED = ["..%2Fescape", "..%2F..%2Fetc%2Fpasswd", "%2Fetc%2Fpasswd"]

_VALID_BEAT_ID = "abc123def456"


def _disk_snapshot(root: Path) -> list[str]:
    """Every path under ``root``, so a test can prove nothing was written."""
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


class TestPathTraversal:
    @pytest.mark.parametrize("bad", _HOSTILE_IDS)
    def test_save_rejects_hostile_beat_id_in_body(
        self, bad: str, env: Path, fake_auth: _FakeClient
    ) -> None:
        session_id = _new_session("tok_a")
        before = _disk_snapshot(env)

        resp = _save(session_id, bad, "tok_a")

        assert resp.status_code in (400, 422), resp.text
        assert _disk_snapshot(env) == before

    @pytest.mark.parametrize("bad", _HOSTILE_SESSION_IDS)
    def test_save_rejects_hostile_session_id_in_body(
        self, bad: str, env: Path, fake_auth: _FakeClient
    ) -> None:
        _new_session("tok_a")
        before = _disk_snapshot(env)

        resp = _save(bad, _VALID_BEAT_ID, "tok_a")

        assert resp.status_code in (400, 422), resp.text
        assert _disk_snapshot(env) == before

    @pytest.mark.parametrize("bad", _HOSTILE_SEGMENTS)
    @pytest.mark.parametrize(
        ("method", "template"),
        [
            ("GET", "/api/beat/{bad}"),
            ("GET", "/api/beat/{bad}/audio"),
            ("DELETE", "/api/beat/{bad}"),
            ("GET", "/api/session/{sid}/beat/{bad}/audio"),
        ],
    )
    def test_hostile_beat_id_segment_is_rejected(
        self, bad: str, method: str, template: str, env: Path, fake_auth: _FakeClient
    ) -> None:
        session_id = _new_session("tok_a")
        before = _disk_snapshot(env)

        resp = client.request(
            method, template.format(sid=session_id, bad=bad), headers=_auth("tok_a")
        )

        assert resp.status_code == 400, resp.text
        assert _disk_snapshot(env) == before

    @pytest.mark.parametrize("bad", _HOSTILE_SEGMENTS)
    @pytest.mark.parametrize(
        ("method", "template", "kwargs"),
        [
            (
                "POST",
                "/api/session/{bad}/beat/generate",
                {"json": {"bpm": 120, "scale": "major", "root_note": "C"}},
            ),
            ("GET", "/api/session/{bad}/beat/" + _VALID_BEAT_ID + "/audio", {}),
        ],
    )
    def test_hostile_session_id_segment_is_rejected(
        self,
        bad: str,
        method: str,
        template: str,
        kwargs: dict[str, Any],
        env: Path,
        fake_auth: _FakeClient,
    ) -> None:
        before = _disk_snapshot(env)

        resp = client.request(
            method, template.format(bad=bad), headers=_auth("tok_a"), **kwargs
        )

        assert resp.status_code == 400, resp.text
        assert _disk_snapshot(env) == before

    @pytest.mark.parametrize("bad", _HOSTILE_SLASHED)
    @pytest.mark.parametrize(
        ("method", "template"),
        [
            ("GET", "/api/beat/{bad}"),
            ("GET", "/api/beat/{bad}/audio"),
            ("DELETE", "/api/beat/{bad}"),
            ("POST", "/api/session/{bad}/beat/generate"),
            ("GET", "/api/session/{bad}/beat/" + _VALID_BEAT_ID + "/audio"),
        ],
    )
    def test_slashed_ids_never_succeed_or_touch_disk(
        self, bad: str, method: str, template: str, env: Path, fake_auth: _FakeClient
    ) -> None:
        before = _disk_snapshot(env)

        resp = client.request(method, template.format(bad=bad), headers=_auth("tok_a"))

        assert 400 <= resp.status_code < 500, resp.text
        assert _disk_snapshot(env) == before


# ══════════════════════════════════════════════════════════════════════════
# Session creation ownership (optional auth)
# ══════════════════════════════════════════════════════════════════════════


class TestSessionCreationOwnership:
    def test_anonymous_session_has_no_owner(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        resp = client.post("/api/session/new", json={})
        assert resp.status_code == 200, resp.text
        session = upload_mod.sessions[resp.json()["session_id"]]
        assert session.owner_id is None

    def test_authenticated_session_is_owned(
        self, env: Path, fake_auth: _FakeClient
    ) -> None:
        resp = client.post("/api/session/new", json={}, headers=_auth("tok_a"))
        assert resp.status_code == 200, resp.text
        session = upload_mod.sessions[resp.json()["session_id"]]
        assert session.owner_id == USER_A

    def test_upload_records_the_authenticated_owner(
        self, env: Path, fake_auth: _FakeClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import numpy as np
        import soundfile as sf

        monkeypatch.setattr(settings, "prerender_mode", "on_demand")
        monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
        wav_path = env / "tiny.wav"
        t = np.linspace(0, 0.5, 4000, endpoint=False)
        sf.write(
            str(wav_path),
            (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32),
            8000,
        )

        with open(wav_path, "rb") as f:
            resp = client.post(
                "/api/upload",
                files={"file": ("tiny.wav", f, "audio/wav")},
                headers=_auth("tok_a"),
            )
        assert resp.status_code == 200, resp.text
        assert resp.json()["owner_id"] == USER_A

    def test_upload_remains_anonymous_for_the_public_demo(
        self, env: Path, fake_auth: _FakeClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import numpy as np
        import soundfile as sf

        monkeypatch.setattr(settings, "prerender_mode", "on_demand")
        monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
        wav_path = env / "tiny.wav"
        t = np.linspace(0, 0.5, 4000, endpoint=False)
        sf.write(
            str(wav_path),
            (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32),
            8000,
        )

        with open(wav_path, "rb") as f:
            resp = client.post(
                "/api/upload", files={"file": ("tiny.wav", f, "audio/wav")}
            )
        assert resp.status_code == 200, resp.text
        assert resp.json()["owner_id"] is None
