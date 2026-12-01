"""Tests for demo-mode session TTL pruning."""
import sys

sys.path.insert(0, "src")

import pytest

from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import PresetMasterEntry, ProcessingStatus, SessionData
from audiomind.services import demo_guard


@pytest.fixture(autouse=True)
def _fresh_store(monkeypatch):
    sessions.clear()
    demo_guard.clear_activity()
    monkeypatch.setattr(settings, "license_key", "")
    yield
    sessions.clear()
    demo_guard.clear_activity()


# ── TTL disabled ─────────────────────────────────────────────────────


class TestDemoTTLDisabled:
    def test_no_prune_when_disabled(self, monkeypatch):
        """session_ttl_minutes=0 -> prune returns [], nothing removed."""
        monkeypatch.setattr(settings, "session_ttl_minutes", 0)
        sessions["sid"] = SessionData(
            session_id="sid",
            status=ProcessingStatus.UPLOADED,
        )
        demo_guard.touch("sid", now=1000)
        pruned = demo_guard.prune_expired_sessions(now=999999)
        assert pruned == []
        assert "sid" in sessions


# ── TTL enabled ──────────────────────────────────────────────────────


class TestDemoTTLEnabled:
    def test_prunes_old_keeps_fresh(self, monkeypatch):
        """Old session pruned, fresh session kept."""
        monkeypatch.setattr(settings, "session_ttl_minutes", 60)

        sessions["old-sid"] = SessionData(
            session_id="old-sid",
            status=ProcessingStatus.UPLOADED,
        )
        sessions["fresh-sid"] = SessionData(
            session_id="fresh-sid",
            status=ProcessingStatus.UPLOADED,
        )
        demo_guard.touch("old-sid", now=1000)
        demo_guard.touch("fresh-sid", now=100000)

        # cutoff = 100000 - 3600 = 96400
        # old-sid: 1000 <= 96400 -> pruned
        # fresh-sid: 100000 > 96400 -> kept
        pruned = demo_guard.prune_expired_sessions(now=100000)
        assert "old-sid" in pruned
        assert "fresh-sid" not in pruned
        assert "old-sid" not in sessions
        assert "fresh-sid" in sessions

    def test_local_asset_reference_defers_pruning(self, monkeypatch):
        """TTL cannot orphan a source that is still local-only."""
        monkeypatch.setattr(settings, "session_ttl_minutes", 60)
        original = settings.upload_dir / "local-only-original.wav"
        original.write_bytes(b"original")
        sessions["local-only-sid"] = SessionData(
            session_id="local-only-sid",
            status=ProcessingStatus.UPLOADED,
            original_path=str(original),
        )
        demo_guard.touch("local-only-sid", now=1000)

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert "local-only-sid" not in pruned
        assert "local-only-sid" in sessions
        assert original.read_bytes() == b"original"

    def test_ttl_never_deletes_files_by_session_glob(self, monkeypatch):
        """A session-id filename match is not sufficient ownership proof."""
        monkeypatch.setattr(settings, "session_ttl_minutes", 60)
        upload = settings.upload_dir / "old-sid_orig.wav"
        output = settings.output_dir / "old-sid_mastered.wav"
        upload.write_bytes(b"unverified original")
        output.write_bytes(b"unverified deliverable")
        sessions["old-sid"] = SessionData(
            session_id="old-sid",
            status=ProcessingStatus.UPLOADED,
        )
        demo_guard.touch("old-sid", now=1000)

        demo_guard.prune_expired_sessions(now=100000)

        assert upload.read_bytes() == b"unverified original"
        assert output.read_bytes() == b"unverified deliverable"


# ── Processing session skipped ───────────────────────────────────────


class TestDemoTTLProcessingSkipped:
    def test_processing_session_not_pruned(self, monkeypatch):
        """Processing sessions are never pruned even if old."""
        monkeypatch.setattr(settings, "session_ttl_minutes", 60)
        sessions["proc-sid"] = SessionData(
            session_id="proc-sid",
            status=ProcessingStatus.PROCESSING,
        )
        demo_guard.touch("proc-sid", now=1000)

        pruned = demo_guard.prune_expired_sessions(now=100000)
        assert "proc-sid" not in pruned
        assert "proc-sid" in sessions


# ── Missing files tolerated ──────────────────────────────────────────


class TestDemoTTLMissingFiles:
    def test_missing_local_reference_keeps_session_for_recovery(self, monkeypatch):
        """A missing local path is not evidence that its session is disposable."""
        monkeypatch.setattr(settings, "session_ttl_minutes", 60)
        sessions["missing-sid"] = SessionData(
            session_id="missing-sid",
            status=ProcessingStatus.UPLOADED,
            original_path="/nonexistent/path/to/audio.wav",
        )
        demo_guard.touch("missing-sid", now=1000)

        pruned = demo_guard.prune_expired_sessions(now=100000)
        assert "missing-sid" not in pruned
        assert "missing-sid" in sessions


# ── Durable references (U1) ──────────────────────────────────────────


def _expire(session_id: str) -> None:
    demo_guard.touch(session_id, now=1000)


class TestDemoTTLDurableReferences:
    """A session holding any durable reference is never pruned."""

    @pytest.fixture(autouse=True)
    def _ttl_on(self, monkeypatch):
        monkeypatch.setattr(settings, "session_ttl_minutes", 60)

    def test_mix_r2_key_alone_keeps_session(self):
        sessions["mix-sid"] = SessionData(
            session_id="mix-sid",
            status=ProcessingStatus.UPLOADED,
            mix_r2_key="mixes/mix-sid/mix-sid_mix.wav",
        )
        _expire("mix-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert "mix-sid" not in pruned
        assert sessions["mix-sid"].mix_r2_key == "mixes/mix-sid/mix-sid_mix.wav"

    def test_preset_master_r2_key_alone_keeps_session(self):
        sessions["preset-sid"] = SessionData(
            session_id="preset-sid",
            status=ProcessingStatus.UPLOADED,
            preset_masters={
                "fuego": PresetMasterEntry(
                    preset_id="fuego",
                    status="completed",
                    r2_key="masters/preset-sid/fuego_mastered.wav",
                )
            },
        )
        _expire("preset-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert "preset-sid" not in pruned
        assert (
            sessions["preset-sid"].preset_masters["fuego"].r2_key
            == "masters/preset-sid/fuego_mastered.wav"
        )

    def test_nested_r2_key_in_change_report_keeps_session(self):
        sessions["report-sid"] = SessionData(
            session_id="report-sid",
            status=ProcessingStatus.UPLOADED,
            change_report={"r2_key": "reports/report-sid/change-report.json"},
        )
        _expire("report-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert "report-sid" not in pruned
        assert "report-sid" in sessions

    def test_deeply_nested_unknown_reference_keeps_session(self):
        sessions["meta-sid"] = SessionData(
            session_id="meta-sid",
            status=ProcessingStatus.UPLOADED,
            mix_metadata={"exports": [{"stem_r2_key": "projects/p/stems/j/bass.wav"}]},
        )
        _expire("meta-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert "meta-sid" not in pruned
        assert "meta-sid" in sessions

    def test_bare_path_key_in_mix_versions_keeps_session(self):
        """A version file pointer is a reference even with no mix_path/mix_r2_key."""
        sessions["versions-sid"] = SessionData(
            session_id="versions-sid",
            status=ProcessingStatus.UPLOADED,
            mix_analysis={"versions": {"alt": {"path": "referencia/de/una/version.wav"}}},
        )
        assert sessions["versions-sid"].mix_path is None
        assert sessions["versions-sid"].mix_r2_key is None
        _expire("versions-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert "versions-sid" not in pruned
        assert "versions-sid" in sessions

    def test_key_merely_containing_path_is_not_a_reference(self):
        """Only the exact key "path" is added; "xpath" is not a file pointer."""
        sessions["xpath-sid"] = SessionData(
            session_id="xpath-sid",
            status=ProcessingStatus.UPLOADED,
            mix_analysis={"xpath": "/root/node"},
        )
        _expire("xpath-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert pruned == ["xpath-sid"]
        assert "xpath-sid" not in sessions


class TestDemoTTLFailClosed:
    """An uninspectable session is kept, never treated as reference-free."""

    @pytest.fixture(autouse=True)
    def _ttl_on(self, monkeypatch):
        monkeypatch.setattr(settings, "session_ttl_minutes", 60)

    def test_malformed_preset_masters_keeps_session(self):
        session = SessionData(session_id="bad-sid", status=ProcessingStatus.UPLOADED)
        object.__setattr__(session, "preset_masters", ["not", "a", "mapping"])
        sessions["bad-sid"] = session
        _expire("bad-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert "bad-sid" not in pruned
        assert "bad-sid" in sessions

    def test_entry_that_raises_on_inspection_keeps_session(self):
        class Exploding:
            status = "completed"

            def __getattr__(self, name):
                raise RuntimeError("cannot inspect")

        session = SessionData(session_id="boom-sid", status=ProcessingStatus.UPLOADED)
        object.__setattr__(session, "preset_masters", {"x": Exploding()})
        sessions["boom-sid"] = session
        _expire("boom-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert "boom-sid" not in pruned
        assert "boom-sid" in sessions

    def test_unknown_session_type_keeps_session(self):
        class Opaque:
            status = ProcessingStatus.UPLOADED
            preset_masters: dict = {}

        sessions["opaque-sid"] = Opaque()
        _expire("opaque-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert "opaque-sid" not in pruned
        assert "opaque-sid" in sessions


class _RecordingBackend:
    """In-memory SessionBackend that records every delete it is asked for."""

    def __init__(self, rows):
        self.rows = dict(rows)
        self.deleted: list[str] = []

    def load_all(self):
        return dict(self.rows)

    def upsert_many(self, rows):
        return True

    def delete_many(self, session_ids):
        ids = list(session_ids)
        self.deleted.extend(ids)
        for sid in ids:
            self.rows.pop(sid, None)
        return True


class TestDemoTTLPersistenceIntegration:
    """prune -> save_sessions must never ask the backend to delete a protected row."""

    def test_protected_rows_never_reach_delete_many(self, monkeypatch):
        from audiomind import session_store

        monkeypatch.setattr(settings, "session_ttl_minutes", 60)
        monkeypatch.setattr(session_store, "_last_digests", {})
        monkeypatch.setattr(session_store, "_load_complete", False)

        protected = SessionData(
            session_id="keep-sid",
            status=ProcessingStatus.UPLOADED,
            original_r2_key="originals/keep-sid/keep-sid.wav",
            mix_r2_key="mixes/keep-sid/keep-sid_mix.wav",
        )
        disposable = SessionData(session_id="drop-sid", status=ProcessingStatus.UPLOADED)
        backend = _RecordingBackend({"keep-sid": protected, "drop-sid": disposable})
        monkeypatch.setattr(session_store, "get_session_backend", lambda: backend)

        sessions.update(session_store.load_sessions())
        _expire("keep-sid")
        _expire("drop-sid")

        pruned = demo_guard.prune_expired_sessions(now=100000)

        assert pruned == ["drop-sid"]
        assert backend.deleted == ["drop-sid"]
        assert "keep-sid" in backend.rows
        assert backend.rows["keep-sid"].original_r2_key == "originals/keep-sid/keep-sid.wav"
