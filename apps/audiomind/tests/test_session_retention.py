"""R1.22b: the TTL janitor never deletes an owned session.

Retention rules pinned here:

* The idle TTL only prunes sessions explicitly marked ``is_demo`` that have
  no owner. Legacy rows (``owner_id`` NULL, not marked demo) and owned
  sessions without a confirmed original in R2 are skipped entirely: files,
  in-memory entry and durable row survive. (Owned sessions WITH a confirmed
  original only lose local files: ``test_original_r2_durability.py``.)
* ``save_sessions`` no longer turns "absent from the in-memory dict" into a
  delete. Only ids explicitly marked with ``mark_deleted`` reach
  ``delete_many``.
* ``delete_many`` only removes rows without an owner. An owned session is
  removed only through ``delete_owned`` with the matching owner.
"""
from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from audiomind import session_store
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import ProcessingStatus, SessionData
from audiomind.services import demo_guard
from audiomind.services import session_backend as sb
from audiomind.services.session_backend import FileSessionBackend

client = TestClient(app)

OWNER = "owner-a"
OTHER = "owner-b"


@pytest.fixture
def backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FileSessionBackend:
    """A real file backend in tmp, with fresh reconciliation state."""
    file_backend = FileSessionBackend(tmp_path / "sessions.json")
    monkeypatch.setattr(sb, "_backend", file_backend)
    monkeypatch.setattr(session_store, "_last_digests", {})
    monkeypatch.setattr(session_store, "_load_complete", True)
    if hasattr(session_store, "_last_owners"):
        monkeypatch.setattr(session_store, "_last_owners", {})
    if hasattr(session_store, "_pending_deletes"):
        monkeypatch.setattr(session_store, "_pending_deletes", set())
    return file_backend


@pytest.fixture
def fresh_store(
    backend: FileSessionBackend, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[FileSessionBackend]:
    upload_dir = tmp_path / "uploads"
    output_dir = tmp_path / "outputs"
    upload_dir.mkdir()
    output_dir.mkdir()
    monkeypatch.setattr(settings, "upload_dir", upload_dir)
    monkeypatch.setattr(settings, "output_dir", output_dir)
    monkeypatch.setattr(settings, "session_ttl_minutes", 60)
    monkeypatch.setattr(settings, "license_key", "")
    sessions.clear()
    demo_guard.clear_activity()
    yield backend
    sessions.clear()
    demo_guard.clear_activity()


def _persisted(backend: FileSessionBackend) -> dict[str, SessionData]:
    loaded = backend.load_all()
    assert loaded is not None
    return loaded


def _idle_session(**fields: Any) -> tuple[str, Path]:
    """Register an idle session with an upload on disk and persist it."""
    sid = fields.pop("session_id", "sid-1")
    upload = settings.upload_dir / f"{sid}.wav"
    upload.write_bytes(b"RIFF")
    sessions[sid] = SessionData(
        session_id=sid,
        status=ProcessingStatus.UPLOADED,
        original_path=str(upload),
        **fields,
    )
    session_store.save_sessions(sessions)
    demo_guard.touch(sid, now=1000)
    return sid, upload


# ── (a)–(c) janitor ─────────────────────────────────────────────────────


class TestJanitorRetention:
    def test_a_owned_idle_session_is_left_intact(
        self, fresh_store: FileSessionBackend
    ) -> None:
        sid, upload = _idle_session(owner_id=OWNER, is_demo=False)

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert pruned == []
        assert upload.exists()
        assert sid in sessions
        assert sid in _persisted(fresh_store)

    def test_b_legacy_unowned_unmarked_session_is_kept(
        self, fresh_store: FileSessionBackend
    ) -> None:
        sid, upload = _idle_session(owner_id=None)

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert pruned == []
        assert upload.exists()
        assert sid in sessions
        assert sid in _persisted(fresh_store)

    def test_c_demo_idle_session_is_removed_completely(
        self, fresh_store: FileSessionBackend
    ) -> None:
        sid, upload = _idle_session(owner_id=None, is_demo=True)

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert pruned == [sid]
        assert not upload.exists()
        assert sid not in sessions
        assert sid not in _persisted(fresh_store)


# ── (d) save_sessions only deletes marked ids ───────────────────────────


class TestSaveSessionsDeletesOnlyMarked:
    def test_d_absent_from_dict_without_mark_is_not_deleted(
        self,
        backend: FileSessionBackend,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        store = {"a": SessionData(session_id="a"), "b": SessionData(session_id="b")}
        session_store.save_sessions(store)
        del store["b"]

        with caplog.at_level(logging.WARNING, logger="audiomind.session_store"):
            session_store.save_sessions(store)

        assert "b" in _persisted(backend)
        assert "b" in caplog.text

    def test_d_absent_from_dict_with_mark_is_deleted(
        self, backend: FileSessionBackend
    ) -> None:
        store = {"a": SessionData(session_id="a"), "b": SessionData(session_id="b")}
        session_store.save_sessions(store)
        del store["b"]

        session_store.mark_deleted("b")
        session_store.save_sessions(store)

        assert set(_persisted(backend)) == {"a"}


# ── (e)–(f) upload ──────────────────────────────────────────────────────


def _wav(path: Path, seconds: float) -> Path:
    sf.write(str(path), np.zeros((int(8000 * seconds), 2), dtype=np.float32), 8000)
    return path


def _upload(path: Path, headers: dict[str, str] | None = None) -> Any:
    with path.open("rb") as handle:
        return client.post(
            "/api/upload",
            files={"file": (path.name, handle, "audio/wav")},
            headers=headers or {},
        )


class TestUploadMarksDemo:
    def test_e_anonymous_upload_is_demo(
        self, fresh_store: FileSessionBackend, tmp_path: Path
    ) -> None:
        resp = _upload(_wav(tmp_path / "a.wav", 0.5))

        assert resp.status_code == 200
        assert sessions[resp.json()["session_id"]].is_demo is True

    def test_e_authenticated_upload_is_not_demo(
        self, fresh_store: FileSessionBackend, tmp_path: Path
    ) -> None:
        resp = _upload(
            _wav(tmp_path / "a.wav", 0.5), {"Authorization": "Bearer tok"}
        )

        assert resp.status_code == 200
        session = sessions[resp.json()["session_id"]]
        assert session.is_demo is False
        assert session.owner_id == DEV_USER_ID


class TestRejectedUploadCleanup:
    @pytest.fixture
    def spies(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> dict[str, list[tuple[Any, ...]]]:
        calls: dict[str, list[tuple[Any, ...]]] = {"owned": [], "marked": []}
        real_owned = session_store.delete_owned
        real_mark = session_store.mark_deleted

        def owned(sid: str, owner_id: str) -> bool:
            calls["owned"].append((sid, owner_id))
            return real_owned(sid, owner_id)

        def mark(sid: str) -> None:
            calls["marked"].append((sid,))
            real_mark(sid)

        monkeypatch.setattr(session_store, "delete_owned", owned)
        monkeypatch.setattr(session_store, "mark_deleted", mark)
        monkeypatch.setattr(settings, "demo_max_duration_seconds", 1.0)
        return calls

    # Slice 2 contract: the duration guard runs BEFORE the session exists
    # (and before any R2 write), so a rejected upload has nothing to delete.
    # These replaced the R1.22b checks that the cleanup of an already-created
    # session went through ``delete_owned`` / ``mark_deleted``.
    def test_f_authenticated_rejected_upload_creates_nothing(
        self,
        fresh_store: FileSessionBackend,
        tmp_path: Path,
        spies: dict[str, list[tuple[Any, ...]]],
    ) -> None:
        resp = _upload(
            _wav(tmp_path / "long.wav", 2.0), {"Authorization": "Bearer tok"}
        )

        assert resp.status_code == 422
        assert spies["owned"] == []
        assert spies["marked"] == []
        assert sessions == {}
        assert _persisted(fresh_store) == {}
        assert list(settings.upload_dir.iterdir()) == []

    def test_f_anonymous_rejected_upload_creates_nothing(
        self,
        fresh_store: FileSessionBackend,
        tmp_path: Path,
        spies: dict[str, list[tuple[Any, ...]]],
    ) -> None:
        resp = _upload(_wav(tmp_path / "long.wav", 2.0))

        assert resp.status_code == 422
        assert spies["owned"] == []
        assert spies["marked"] == []
        assert sessions == {}
        assert _persisted(fresh_store) == {}
        assert list(settings.upload_dir.iterdir()) == []


# ── (g) delete_owned ────────────────────────────────────────────────────


class TestDeleteOwned:
    def test_g_backend_delete_owned_with_other_owner_deletes_nothing(
        self, backend: FileSessionBackend
    ) -> None:
        backend.upsert_many(
            {"s": SessionData(session_id="s", owner_id=OWNER).model_dump(mode="json")}
        )

        assert backend.delete_owned("s", OTHER) is True
        assert "s" in _persisted(backend)

    def test_g_backend_delete_owned_with_matching_owner_deletes(
        self, backend: FileSessionBackend
    ) -> None:
        backend.upsert_many(
            {"s": SessionData(session_id="s", owner_id=OWNER).model_dump(mode="json")}
        )

        assert backend.delete_owned("s", OWNER) is True
        assert "s" not in _persisted(backend)

    def test_g_store_delete_owned_with_other_owner_deletes_nothing(
        self, backend: FileSessionBackend
    ) -> None:
        store = {"s": SessionData(session_id="s", owner_id=OWNER)}
        session_store.save_sessions(store)
        del store["s"]

        session_store.delete_owned("s", OTHER)
        session_store.save_sessions(store)

        assert "s" in _persisted(backend)


# ── (h) delete_many never removes an owned row ──────────────────────────


class TestDeleteManySkipsOwned:
    def test_h_backend_delete_many_skips_owned_ids(
        self, backend: FileSessionBackend
    ) -> None:
        backend.upsert_many(
            {
                "owned": SessionData(
                    session_id="owned", owner_id=OWNER
                ).model_dump(mode="json"),
                "demo": SessionData(session_id="demo", is_demo=True).model_dump(
                    mode="json"
                ),
            }
        )

        assert backend.delete_many(["owned", "demo"]) is True
        assert set(_persisted(backend)) == {"owned"}

    def test_h_marked_owned_session_is_logged_and_kept(
        self,
        backend: FileSessionBackend,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        store = {"owned": SessionData(session_id="owned", owner_id=OWNER)}
        session_store.save_sessions(store)
        del store["owned"]

        session_store.mark_deleted("owned")
        with caplog.at_level(logging.WARNING, logger="audiomind.session_store"):
            session_store.save_sessions(store)

        assert "owned" in _persisted(backend)
        assert any(
            r.levelno == logging.WARNING and "owned" in r.getMessage()
            for r in caplog.records
        )
