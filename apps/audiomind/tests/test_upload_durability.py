"""Durable original upload (P0.2.5.2): R2 pointer + confirmed session row.

``POST /api/upload`` now treats Cloudflare R2 as a hard dependency. A ``200``
means all four durability conditions held: the final local file is complete,
``storage.upload_file`` confirmed the object via ``head_object``, the session
carries ``original_r2_key``, and ``save_sessions`` returned ``True``.

The tests are grouped by the contract they pin:

* the durable happy path and the key shape (never the client filename);
* ``original_r2_key`` is persisted but never exposed on the four session
  surfaces;
* the 400 / 502 / 503 failure contract, including what survives a rollback;
* the concurrency guarantees (F1: pop + delete inside ``_save_lock``, H1:
  snapshot iteration) with barrier-driven interleavings, not sleeps.

No test reaches R2 or Supabase: ``stub_r2_upload`` replaces the write, and the
suite harness already seals ``get_s3_client`` and pins the session backend into
``tmp_path``.
"""

import asyncio
import io
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, "src")

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

import audiomind.analysis.analyzer as analyzer_mod
import audiomind.api.mastering as mastering_mod
import audiomind.api.upload as upload_mod
import audiomind.session_store as session_store
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import AnalysisResult, SessionData
from audiomind.services import storage
from audiomind.services.session_backend import FileSessionBackend
from audiomind.services.storage import StorageError

# Mastering mutations are authenticated after Phase 1; this module tests upload
# durability, not guest policy, so it carries a verified dev identity.
client = TestClient(app, headers={"Authorization": "Bearer phase1-test"})

_SR = 8000
_DURATION = 0.2

_EMPTY_DETAIL = "The uploaded file is empty. Choose an audio file with content."
_R2_DETAIL = "The original could not be stored durably. Retry the upload."
_PERSIST_DETAIL = "The upload could not be registered durably. Retry the upload."


def _wav_bytes(seconds: float = _DURATION) -> bytes:
    buf = io.BytesIO()
    sf.write(
        buf,
        np.zeros(int(_SR * seconds), dtype=np.float32),
        _SR,
        subtype="PCM_16",
        format="WAV",
    )
    return buf.getvalue()


def _upload(
    filename: str = "track.wav",
    data: bytes | None = None,
    content_type: str = "audio/wav",
):
    return client.post(
        "/api/upload",
        files={
            "file": (
                filename,
                _wav_bytes() if data is None else data,
                content_type,
            )
        },
    )


# ─────────────────────────────── isolation ─────────────────────────────────


@pytest.fixture(autouse=True)
def _isolated_upload(monkeypatch, tmp_path):
    """Own storage paths, no duration guard, no real analyzer, clean digests."""
    sessions.clear()
    for name in ("uploads", "outputs"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(settings, "prebuilt_dir", tmp_path / "prebuilt")
    monkeypatch.setattr(settings, "prerender_mode", "on_demand")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    monkeypatch.setattr(settings, "license_key", "")

    # The upload schedules background analysis; keep it a no-op so no test
    # depends on librosa and no thread keeps working after the assertions.
    monkeypatch.setattr(analyzer_mod, "analyze_audio", lambda _p: None)

    # Process-global write-behind state: start every test from a clean slate.
    monkeypatch.setattr(session_store, "_last_digests", {})
    monkeypatch.setattr(session_store, "_load_complete", True)
    yield
    sessions.clear()


def _analysis() -> AnalysisResult:
    return AnalysisResult(
        integrated_lufs=-18.0,
        true_peak_db=-1.0,
        dynamic_range_db=8.0,
        spectral_centroid=2000.0,
        tempo_bpm=120.0,
        duration_seconds=_DURATION,
        sample_rate=_SR,
        channels=1,
    )


def _stub_dsp(monkeypatch) -> None:
    """Replace the mastering chain: only serialization is under test."""

    def _fake_process(input_path=None, output_path=None, params=None, **_k):
        out = Path(output_path)
        out.write_bytes(b"FAKE-DSP-RESULT")
        return {"output_path": str(out.resolve())}

    monkeypatch.setattr(mastering_mod, "analyze_audio", lambda *_a, **_k: _analysis())
    monkeypatch.setattr(mastering_mod, "process_audio", _fake_process)


# ────────────────────────────── durable path ──────────────────────────────


def test_durable_upload_confirms_the_r2_pointer(stub_r2_upload):
    resp = _upload()
    assert resp.status_code == 200, resp.text

    sid = resp.json()["session_id"]
    session = sessions[sid]
    expected_key = f"originals/{sid}/{sid}.wav"

    assert session.original_r2_key == expected_key
    local = Path(session.original_path or "")
    assert local.exists() and local.stat().st_size > 0
    assert stub_r2_upload == [(session.original_path, expected_key, "audio/wav")]

    # The pointer is actually durable, not only in memory.
    reloaded = session_store.load_sessions()[sid]
    assert reloaded.original_r2_key == expected_key


def test_original_r2_key_is_serialized_by_model_dump():
    session = SessionData(
        session_id="sid-1", original_r2_key="originals/sid-1/sid-1.wav"
    )

    payload = session.model_dump(mode="json")

    assert payload["original_r2_key"] == "originals/sid-1/sid-1.wav"
    # Field(exclude=True) would silently drop it from persistence.
    assert SessionData.model_fields["original_r2_key"].exclude is not True


def test_original_r2_key_is_excluded_from_the_four_http_surfaces(
    monkeypatch, stub_r2_upload
):
    resp = _upload()
    assert resp.status_code == 200, resp.text
    sid = resp.json()["session_id"]

    assert "original_r2_key" not in resp.json()
    # Studio still consumes the local path, so it must stay.
    assert resp.json()["original_path"]

    got = client.get(f"/api/session/{sid}")
    assert got.status_code == 200, got.text
    assert "original_r2_key" not in got.json()

    _stub_dsp(monkeypatch)
    processed = client.post(f"/api/session/{sid}/process", json={})
    assert processed.status_code == 200, processed.text
    assert "original_r2_key" not in processed.json()

    reset = client.post(f"/api/session/{sid}/reset")
    assert reset.status_code == 200, reset.text
    assert "original_r2_key" not in reset.json()


def test_key_never_uses_the_client_filename(stub_r2_upload):
    resp = _upload(filename="My Track (final master).wav")
    assert resp.status_code == 200, resp.text

    sid = resp.json()["session_id"]
    key = sessions[sid].original_r2_key

    assert key == f"originals/{sid}/{sid}.wav"
    assert "My Track" not in key


def test_transcode_stores_the_final_wav_suffix(monkeypatch, stub_r2_upload):
    def _fake_normalize(source, target):
        Path(target).write_bytes(_wav_bytes())
        Path(source).unlink(missing_ok=True)
        return Path(target)

    monkeypatch.setattr(upload_mod, "normalize_upload", _fake_normalize)

    resp = _upload(filename="song.m4a", data=b"fake-m4a", content_type="audio/mp4")
    assert resp.status_code == 200, resp.text

    sid = resp.json()["session_id"]
    assert sessions[sid].original_r2_key == f"originals/{sid}/{sid}.wav"
    assert stub_r2_upload[0][1].endswith(".wav")
    assert stub_r2_upload[0][2] == "audio/wav"


def test_blocking_storage_call_runs_off_the_event_loop(monkeypatch, stub_r2_upload):
    offloaded = []
    real_to_thread = asyncio.to_thread

    async def _recording_to_thread(func, *args, **kwargs):
        offloaded.append(func)
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(upload_mod.asyncio, "to_thread", _recording_to_thread)

    resp = _upload()
    assert resp.status_code == 200, resp.text
    assert storage.upload_file in offloaded


def test_legacy_session_without_original_r2_key_still_works():
    sid = str(uuid.uuid4())
    sessions[sid] = SessionData(session_id=sid, owner_id=DEV_USER_ID)

    assert sessions[sid].original_r2_key is None
    got = client.get(f"/api/session/{sid}")
    assert got.status_code == 200, got.text
    assert "original_r2_key" not in got.json()

    assert session_store.save_sessions(sessions) is True
    reloaded = session_store.load_sessions()[sid]
    assert reloaded.original_r2_key is None


def test_concurrent_uploads_never_raise_runtime_error(stub_r2_upload):
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda _i: _upload(), range(6)))

    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
    assert len(sessions) == 6


# ────────────────────────────── HTTP failures ─────────────────────────────


def test_empty_file_is_rejected_with_400(stub_r2_upload):
    resp = client.post("/api/upload", files={"file": ("empty.wav", b"", "audio/wav")})

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == _EMPTY_DETAIL
    assert stub_r2_upload == []
    assert list(settings.upload_dir.glob("*")) == []
    assert sessions == {}


def test_unconfirmed_r2_write_returns_502_without_leaking_details(
    monkeypatch, stub_r2_upload
):
    def _boom(*_args, **_kwargs):
        raise StorageError("bucket=secret-bucket endpoint=https://internal.r2")

    monkeypatch.setattr(storage, "upload_file", _boom)

    resp = _upload()

    assert resp.status_code == 502, resp.text
    assert resp.json()["detail"] == _R2_DETAIL
    assert "secret-bucket" not in resp.text
    assert "internal.r2" not in resp.text
    assert sessions == {}
    assert list(settings.upload_dir.glob("*")) == []


def test_unconfirmed_persistence_returns_503_and_rolls_back(
    monkeypatch, stub_r2_upload
):
    monkeypatch.setattr(upload_mod, "save_sessions", lambda _sessions: False)

    resp = _upload()

    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"] == _PERSIST_DETAIL
    assert sessions == {}
    # The R2 object was confirmed and must survive the rollback.
    assert len(stub_r2_upload) == 1


def test_failed_persistence_never_deletes_the_r2_object(monkeypatch, stub_r2_upload):
    deleted: list[str] = []
    monkeypatch.setattr(storage, "delete_file", lambda key: deleted.append(key) or True)
    monkeypatch.setattr(upload_mod, "save_sessions", lambda _sessions: False)

    resp = _upload()

    assert resp.status_code == 503, resp.text
    assert deleted == []
    assert len(stub_r2_upload) == 1


def test_ambiguous_rollback_keeps_the_local_file(monkeypatch, stub_r2_upload):
    class _FailingDeleteBackend(FileSessionBackend):
        def delete_many(self, _ids):
            return False

    monkeypatch.setattr(
        session_store,
        "get_session_backend",
        lambda: _FailingDeleteBackend(Path("unused.json")),
    )
    monkeypatch.setattr(upload_mod, "save_sessions", lambda _sessions: False)
    deleted: list[str] = []
    monkeypatch.setattr(storage, "delete_file", lambda key: deleted.append(key) or True)

    resp = _upload()

    assert resp.status_code == 503, resp.text
    assert deleted == []
    files = list(settings.upload_dir.glob("*.wav"))
    assert len(files) == 1
    assert files[0].stat().st_size > 0


def test_analysis_is_not_scheduled_before_persistence_confirms(
    monkeypatch, stub_r2_upload
):
    class _TaskRecorder:
        def __init__(self) -> None:
            self.added: list[object] = []

        def add(self, task: object) -> None:
            self.added.append(task)

        def discard(self, _task: object) -> None:
            pass

    recorder = _TaskRecorder()
    monkeypatch.setattr(upload_mod, "_background_tasks", recorder)
    monkeypatch.setattr(upload_mod, "save_sessions", lambda _sessions: False)

    resp = _upload()

    assert resp.status_code == 503, resp.text
    assert recorder.added == []


# ───────────────────────── forget_session (F1 / C4) ───────────────────────


class _RecordingBackend(FileSessionBackend):
    """File backend stub that records writes and never touches disk."""

    def __init__(self, delete_ok: bool = True) -> None:
        super().__init__(Path("unused.json"))
        self.delete_ok = delete_ok
        self.deleted: list[list[str]] = []
        self.upserted: list[dict] = []

    def delete_many(self, session_ids):
        self.deleted.append(list(session_ids))
        return self.delete_ok

    def upsert_many(self, rows):
        self.upserted.append(dict(rows))
        return True


def _session() -> SessionData:
    sid = str(uuid.uuid4())
    return SessionData(session_id=sid)


def test_forget_session_pops_inside_the_lock_before_deleting(monkeypatch):
    session = _session()
    store = {session.session_id: session}
    seen: dict[str, object] = {}

    class _ProbeBackend(FileSessionBackend):
        def delete_many(self, _ids):
            seen["still_in_store"] = session.session_id in store
            seen["lock_held"] = session_store._save_lock.locked()
            return True

    monkeypatch.setattr(
        session_store,
        "get_session_backend",
        lambda: _ProbeBackend(Path("unused.json")),
    )

    assert session_store.forget_session(store, session.session_id) is True

    assert seen == {"still_in_store": False, "lock_held": True}
    assert session.session_id not in store


def test_forget_session_holds_the_lock_until_the_delete_finishes(monkeypatch):
    doomed = _session()
    kept = _session()
    store = {doomed.session_id: doomed, kept.session_id: kept}

    class _BlockingBackend(_RecordingBackend):
        def __init__(self) -> None:
            super().__init__()
            self.entered = threading.Event()
            self.release = threading.Event()

        def delete_many(self, session_ids):
            self.entered.set()
            assert self.release.wait(5), "test barrier timed out"
            return super().delete_many(session_ids)

    backend = _BlockingBackend()
    monkeypatch.setattr(session_store, "get_session_backend", lambda: backend)
    monkeypatch.setattr(session_store, "_last_digests", {})

    forgetter = threading.Thread(
        target=session_store.forget_session, args=(store, doomed.session_id)
    )
    forgetter.start()
    assert backend.entered.wait(5)

    saver = threading.Thread(target=session_store.save_sessions, args=(store,))
    saver.start()
    saver.join(timeout=0.2)
    # save_sessions cannot enter its critical section while forget holds it.
    assert saver.is_alive()

    backend.release.set()
    forgetter.join(timeout=5)
    saver.join(timeout=5)

    assert not forgetter.is_alive()
    assert not saver.is_alive()
    assert doomed.session_id not in backend.upserted
    assert backend.deleted == [[doomed.session_id]]


def test_forget_session_cannot_be_resurrected_by_a_later_save(monkeypatch):
    session = _session()
    store = {session.session_id: session}
    backend = _RecordingBackend()
    monkeypatch.setattr(session_store, "get_session_backend", lambda: backend)
    monkeypatch.setattr(
        session_store, "_last_digests", {session.session_id: "stale-digest"}
    )

    assert session_store.forget_session(store, session.session_id) is True
    assert session_store.save_sessions(store) is True

    assert backend.deleted == [[session.session_id]]
    assert backend.upserted == []
    assert session.session_id not in session_store._last_digests


def test_forget_session_is_idempotent(monkeypatch):
    backend = _RecordingBackend()
    monkeypatch.setattr(session_store, "get_session_backend", lambda: backend)
    monkeypatch.setattr(session_store, "_last_digests", {})

    assert session_store.forget_session({}, "missing") is True
    assert session_store.forget_session({}, "missing") is True

    assert backend.deleted == [["missing"], ["missing"]]


def test_forget_session_only_touches_the_target(monkeypatch):
    doomed, kept_a, kept_b = _session(), _session(), _session()
    store = {
        doomed.session_id: doomed,
        kept_a.session_id: kept_a,
        kept_b.session_id: kept_b,
    }
    backend = _RecordingBackend()
    monkeypatch.setattr(session_store, "get_session_backend", lambda: backend)
    monkeypatch.setattr(
        session_store,
        "_last_digests",
        {sid: f"digest-{sid}" for sid in store},
    )

    assert session_store.forget_session(store, doomed.session_id) is True

    assert set(store) == {kept_a.session_id, kept_b.session_id}
    assert set(session_store._last_digests) == {
        kept_a.session_id,
        kept_b.session_id,
    }
    assert backend.deleted == [[doomed.session_id]]


def test_forget_session_bypasses_the_incomplete_load_guard(monkeypatch):
    session = _session()
    store = {session.session_id: session}
    backend = _RecordingBackend()
    monkeypatch.setattr(session_store, "get_session_backend", lambda: backend)
    monkeypatch.setattr(session_store, "_last_digests", {session.session_id: "d"})
    monkeypatch.setattr(session_store, "_load_complete", False)

    assert session_store.forget_session(store, session.session_id) is True

    assert backend.deleted == [[session.session_id]]
    assert session.session_id not in session_store._last_digests


def test_forget_session_reports_backend_failure(monkeypatch):
    doomed, kept = _session(), _session()
    store = {doomed.session_id: doomed, kept.session_id: kept}
    backend = _RecordingBackend(delete_ok=False)
    monkeypatch.setattr(session_store, "get_session_backend", lambda: backend)
    monkeypatch.setattr(
        session_store,
        "_last_digests",
        {doomed.session_id: "d1", kept.session_id: "d2"},
    )

    assert session_store.forget_session(store, doomed.session_id) is False

    assert doomed.session_id not in store
    assert kept.session_id in store
    # An unconfirmed delete keeps the digest: the row may still exist.
    assert session_store._last_digests[doomed.session_id] == "d1"


def test_forget_session_does_not_deadlock_with_save(monkeypatch):
    for _ in range(10):
        session = _session()
        store = {session.session_id: session}
        backend = _RecordingBackend()
        monkeypatch.setattr(session_store, "get_session_backend", lambda b=backend: b)

        forgetter = threading.Thread(
            target=session_store.forget_session, args=(store, session.session_id)
        )
        saver = threading.Thread(target=session_store.save_sessions, args=(store,))
        forgetter.start()
        saver.start()
        forgetter.join(timeout=5)
        saver.join(timeout=5)

        assert not forgetter.is_alive()
        assert not saver.is_alive()
