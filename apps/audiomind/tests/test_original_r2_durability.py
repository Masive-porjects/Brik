"""Originals in R2 (Slice 2, R1.23 / Bloque 2 U3).

Container local storage is not durable: a restart wipes ``uploads/`` and
``outputs/`` and the in-memory session dict. These tests pin the contract that
makes a signed-in user's session survive that:

* ``POST /api/upload`` stores the original in R2 under an ``object_keys`` key,
  confirms it, and only then persists the session with ``original_r2_key``;
* an R2 failure fails the upload cleanly (no session, no files), and a session
  store failure after a confirmed R2 write rolls the session back and records
  the object as an orphan in the R2 ledger (never deleted in the hot path);
* after a simulated restart the original, the master and the mix come back
  from R2 through the stored keys, and only after the ownership check;
* the idle janitor evicts the LOCAL cache of an owned session only when its
  original is confirmed in R2, and never touches the row or the object;
* ``original_r2_key`` never reaches a client.

R2 is an in-memory fake wired over the real ``storage`` module, and the
session backend is the file backend the harness pins into ``tmp_path``.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

import audiomind.api.mix as mix_mod
from audiomind import session_store
from audiomind.analysis import analyzer
from audiomind.api import mastering
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import SESSION_RESPONSE_EXCLUDE, SessionData
from audiomind.services import demo_guard, object_keys, r2_ledger, storage
from audiomind.services import session_backend as sb
from audiomind.services.storage import ExistsResult, ObjectPresence, StorageError

client = TestClient(app)

AUTH = {"Authorization": "Bearer tok"}
_SR = 8000


# ── Harness ─────────────────────────────────────────────────────────────


class FakeR2:
    """A dict-backed bucket over ``storage.upload_file/download_to/exists``."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.uploads: list[str] = []
        self.downloads: list[str] = []
        self.fail_upload = False
        self.presence_override: ObjectPresence | None = None

    def upload_file(
        self, local_path: str, key: str, content_type: str = "audio/wav"
    ) -> str:
        if self.fail_upload:
            raise StorageError(f"R2 upload failed for {storage.redact_key(key)}")
        data = Path(local_path).read_bytes()
        if not data:
            raise StorageError("R2 stored an empty object")
        self.objects[key] = data
        self.uploads.append(key)
        return key

    def download_to(self, key: str, local_path: str) -> str:
        self.downloads.append(key)
        if key not in self.objects:
            raise StorageError(f"R2 download failed for {storage.redact_key(key)}")
        Path(local_path).write_bytes(self.objects[key])
        return local_path

    def exists(self, key: str) -> ExistsResult:
        if self.presence_override is not None:
            return ExistsResult(self.presence_override, key)
        presence = ObjectPresence.PRESENT if key in self.objects else ObjectPresence.ABSENT
        return ExistsResult(presence, key)


def _configure_r2(monkeypatch: pytest.MonkeyPatch, configured: bool) -> None:
    values = ("https://acct.example", "id", "secret", "bucket") if configured else ("",) * 4
    for field, value in zip(
        ("r2_endpoint", "r2_access_key_id", "r2_secret_access_key", "r2_bucket"),
        values,
        strict=True,
    ):
        monkeypatch.setattr(settings, field, value)
    assert settings.r2_is_configured is configured


def _reset_store_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fresh write-behind state, as in a newly started process."""
    monkeypatch.setattr(session_store, "_last_digests", {})
    monkeypatch.setattr(session_store, "_last_owners", {})
    monkeypatch.setattr(session_store, "_pending_deletes", set())
    monkeypatch.setattr(session_store, "_load_complete", True)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    upload_dir = tmp_path / "uploads"
    output_dir = tmp_path / "outputs"
    upload_dir.mkdir()
    output_dir.mkdir()
    monkeypatch.setattr(settings, "upload_dir", upload_dir)
    monkeypatch.setattr(settings, "output_dir", output_dir)
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "prerender_mode", "on_demand")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    monkeypatch.setattr(settings, "prebuilt_dir", tmp_path / "prebuilt")

    def _no_analysis(_path: str) -> Any:
        raise RuntimeError("analysis is not under test here")

    monkeypatch.setattr(analyzer, "analyze_audio", _no_analysis)
    _reset_store_state(monkeypatch)
    sessions.clear()
    demo_guard.clear_activity()
    mastering._prerender_cache.clear()
    yield tmp_path
    sessions.clear()
    demo_guard.clear_activity()
    mastering._prerender_cache.clear()


@pytest.fixture
def r2(monkeypatch: pytest.MonkeyPatch) -> FakeR2:
    fake = FakeR2()
    _configure_r2(monkeypatch, True)
    monkeypatch.setattr(storage, "upload_file", fake.upload_file)
    monkeypatch.setattr(storage, "download_to", fake.download_to)
    monkeypatch.setattr(storage, "exists", fake.exists)
    return fake


def _wav_bytes(seconds: float = 0.25, hz: float = 440.0) -> bytes:
    t = np.linspace(0.0, seconds, int(_SR * seconds), endpoint=False)
    buf = BytesIO()
    sf.write(buf, 0.3 * np.sin(2.0 * np.pi * hz * t), _SR, subtype="PCM_16", format="WAV")
    return buf.getvalue()


def _upload(data: bytes, headers: dict[str, str] | None = None, name: str = "my song.wav") -> Any:
    return client.post(
        "/api/upload",
        files={"file": (name, data, "audio/wav")},
        headers=headers or {},
    )


def _wait_until_settled(session_id: str) -> None:
    """The upload schedules a background analysis; wait for it to finish."""
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        session = sessions.get(session_id)
        if session is not None and session.status.value == "uploaded":
            # Let the closure's final save run before the test moves on.
            time.sleep(0.05)
            return
        time.sleep(0.01)
    raise AssertionError("background analysis did not finish")


def _persisted() -> dict[str, SessionData]:
    loaded = sb.get_session_backend().load_all()
    assert loaded is not None
    return loaded


def _audio_files(directory: Path) -> list[Path]:
    return [p for p in directory.iterdir() if p.is_file() and p.suffix != ".jsonl"]


def _simulate_restart(monkeypatch: pytest.MonkeyPatch, env_root: Path) -> None:
    """Wipe the container disk and memory, then reload from the backend."""
    for directory in (env_root / "uploads", env_root / "outputs"):
        for path in directory.iterdir():
            if path.is_file():
                path.unlink()
    sessions.clear()
    mastering._prerender_cache.clear()
    demo_guard.clear_activity()
    _reset_store_state(monkeypatch)
    sessions.update(session_store.load_sessions())


# ── Upload: durable original ────────────────────────────────────────────


def test_upload_stores_the_original_in_r2_before_persisting_the_session(
    env: Path, r2: FakeR2
) -> None:
    data = _wav_bytes()
    resp = _upload(data, AUTH)

    assert resp.status_code == 200, resp.text
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    assert len(r2.uploads) == 1
    key = r2.uploads[0]
    parts = key.split("/")
    assert parts[0] == object_keys.owner_scope(DEV_USER_ID)
    assert parts[1] == sid
    assert parts[3:] == ["originals", "original.wav"]
    # The client filename never reaches the key.
    assert "my song" not in key
    assert r2.objects[key] == data
    assert sessions[sid].original_r2_key == key
    assert _persisted()[sid].original_r2_key == key


def test_demo_upload_original_lives_under_the_demo_scope(env: Path, r2: FakeR2) -> None:
    resp = _upload(_wav_bytes())

    assert resp.status_code == 200, resp.text
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    assert r2.uploads[0].split("/")[:2] == ["demo", sid]
    assert sessions[sid].original_r2_key == r2.uploads[0]


def test_without_r2_the_upload_is_local_only(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_r2(monkeypatch, False)
    calls: list[str] = []
    monkeypatch.setattr(
        storage, "upload_file", lambda *a, **k: calls.append("upload") or ""
    )

    resp = _upload(_wav_bytes(), AUTH)

    assert resp.status_code == 200, resp.text
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    assert calls == []
    assert sessions[sid].original_r2_key is None
    assert Path(str(sessions[sid].original_path)).exists()


def test_r2_down_on_upload_fails_cleanly(env: Path, r2: FakeR2) -> None:
    r2.fail_upload = True

    resp = _upload(_wav_bytes(), AUTH)

    assert resp.status_code == 502
    detail = resp.json()["detail"]
    assert "originals" not in detail and "key#" not in detail
    assert "bucket" not in detail.lower()
    assert sessions == {}
    assert _persisted() == {}
    assert _audio_files(env / "uploads") == []


def test_missing_key_secret_with_r2_fails_cleanly(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "object_key_secret", "")

    resp = _upload(_wav_bytes(), AUTH)

    assert resp.status_code == 502
    assert "SECRET" not in resp.json()["detail"]
    assert sessions == {}
    assert _persisted() == {}
    assert r2.objects == {}
    assert _audio_files(env / "uploads") == []


def test_empty_upload_is_rejected_before_r2(env: Path, r2: FakeR2) -> None:
    resp = _upload(b"", AUTH)

    assert resp.status_code == 400
    assert r2.uploads == []
    assert sessions == {}
    assert _persisted() == {}


def test_persist_failure_after_r2_rolls_back_and_records_an_orphan(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = sb.get_session_backend()
    monkeypatch.setattr(backend, "upsert_many", lambda rows: False)

    resp = _upload(_wav_bytes(), AUTH)

    assert resp.status_code == 503
    assert "key#" not in resp.json()["detail"]
    assert sessions == {}
    assert _persisted() == {}
    # The confirmed object is NOT deleted in the hot path ...
    assert len(r2.uploads) == 1
    key = r2.uploads[0]
    assert key in r2.objects
    # ... it is recorded for retention instead.
    entries = r2_ledger.read()
    assert len(entries) == 1
    entry = entries[0]
    assert entry["event"] == "orphaned"
    assert entry["key"] == key
    assert entry["session_id"] == key.split("/")[1]
    assert entry["reason"]
    assert entry["at"].endswith("+00:00")
    assert _audio_files(env / "uploads") == []


# ── Restart: everything comes back from R2 ──────────────────────────────


def _fake_build_mix(output: Path, data: bytes) -> Any:
    def build(session_id: str, input_path: str, **_kwargs: Any) -> dict[str, Any]:
        output.write_bytes(data)
        return {"mix_path": str(output), "tempo_bpm": 120.0}

    return build


def test_simulated_restart_recovers_original_master_and_mix(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = _wav_bytes(hz=440.0)
    master = _wav_bytes(hz=550.0)
    mix = _wav_bytes(hz=660.0)

    resp = _upload(original, AUTH)
    assert resp.status_code == 200, resp.text
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    session = sessions[sid]

    # Master pointer through the real persist helper.
    master_path = env / "outputs" / f"{sid}_mastered.wav"
    master_path.write_bytes(master)
    session.mastered_path = str(master_path)
    master_key = asyncio.run(mastering._persist_master_to_r2(session, master_path))
    assert master_key is not None

    # Mix pointer through the real synchronous mix endpoint.
    monkeypatch.setattr(
        mix_mod, "build_mix", _fake_build_mix(env / "outputs" / f"{sid}_mix.wav", mix)
    )
    mixed = client.post(f"/api/session/{sid}/mix", headers=AUTH)
    assert mixed.status_code == 200, mixed.text
    mix_key = sessions[sid].mix_r2_key
    assert mix_key is not None
    assert mix_key.split("/")[0] == object_keys.owner_scope(DEV_USER_ID)
    assert r2.objects[mix_key] == mix
    original_key = sessions[sid].original_r2_key
    session_store.save_sessions(sessions)

    _simulate_restart(monkeypatch, env)
    assert sid in sessions
    assert not Path(str(sessions[sid].original_path)).exists()

    # Ownership comes first: an anonymous caller gets nothing and costs no
    # download.
    denied = client.get(f"/api/session/{sid}/audio/original")
    assert denied.status_code in (401, 403, 404)
    assert r2.downloads == []

    got_original = client.get(f"/api/session/{sid}/audio/original", headers=AUTH)
    got_master = client.get(f"/api/session/{sid}/audio/mastered", headers=AUTH)
    got_mix = client.get(f"/api/session/{sid}/audio/mix", headers=AUTH)

    assert got_original.status_code == 200, got_original.text
    assert got_original.content == original
    assert got_master.status_code == 200, got_master.text
    assert got_master.content == master
    assert got_mix.status_code == 200, got_mix.text
    assert got_mix.content == mix
    # Every read used exactly the stored keys; none was rebuilt.
    assert set(r2.downloads) == {original_key, master_key, mix_key}
    # The rehydrated original is written under upload_dir, server-chosen.
    rehydrated = Path(str(sessions[sid].original_path))
    assert rehydrated.parent == (env / "uploads").resolve()
    assert rehydrated.read_bytes() == original


def test_rehydration_never_writes_to_the_persisted_path(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resp = _upload(_wav_bytes(), AUTH)
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    outside = tmp_path / "elsewhere" / "victim.wav"
    sessions[sid].original_path = str(outside)
    session_store.save_sessions(sessions)

    _simulate_restart(monkeypatch, env)
    got = client.get(f"/api/session/{sid}/audio/original", headers=AUTH)

    assert got.status_code == 200
    assert not outside.exists()
    assert Path(str(sessions[sid].original_path)).parent == (env / "uploads").resolve()


def test_failed_rehydration_is_not_fatal(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch
) -> None:
    resp = _upload(_wav_bytes(), AUTH)
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    r2.objects.clear()

    _simulate_restart(monkeypatch, env)
    got = client.get(f"/api/session/{sid}/audio/original", headers=AUTH)
    meta = client.get(f"/api/session/{sid}", headers=AUTH)

    assert got.status_code == 404
    assert meta.status_code == 200


def test_new_mix_without_r2_copy_drops_the_stale_mix_key(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch
) -> None:
    resp = _upload(_wav_bytes(), AUTH)
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    sessions[sid].mix_r2_key = "stale-key-of-an-older-mix"
    r2.fail_upload = True
    monkeypatch.setattr(
        mix_mod,
        "build_mix",
        _fake_build_mix(env / "outputs" / f"{sid}_mix.wav", _wav_bytes(hz=700.0)),
    )

    mixed = client.post(f"/api/session/{sid}/mix", headers=AUTH)

    assert mixed.status_code == 200
    assert sessions[sid].mix_r2_key is None


# ── Local cache eviction ────────────────────────────────────────────────


def _idle(sid: str) -> None:
    demo_guard.touch(sid, now=1000)


def test_owned_session_with_confirmed_original_is_evicted_locally(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "session_ttl_minutes", 60)
    resp = _upload(_wav_bytes(), AUTH)
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    local = Path(str(sessions[sid].original_path))
    key = sessions[sid].original_r2_key
    assert local.exists()
    _idle(sid)

    pruned = demo_guard.prune_expired_sessions(now=100000)

    assert pruned == []
    assert not local.exists()
    assert sid in sessions
    assert sid in _persisted()
    assert key in r2.objects
    # And the evicted original comes back on the next use.
    got = client.get(f"/api/session/{sid}/audio/original", headers=AUTH)
    assert got.status_code == 200


def test_owned_session_without_key_is_never_evicted(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_r2(monkeypatch, False)
    monkeypatch.setattr(settings, "session_ttl_minutes", 60)
    resp = _upload(_wav_bytes(), AUTH)
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    local = Path(str(sessions[sid].original_path))
    _idle(sid)

    demo_guard.prune_expired_sessions(now=100000)

    assert local.exists()
    assert sid in sessions
    assert sid in _persisted()


@pytest.mark.parametrize("presence", [ObjectPresence.ABSENT, ObjectPresence.UNKNOWN])
def test_owned_session_whose_object_is_not_confirmed_is_not_evicted(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch, presence: ObjectPresence
) -> None:
    monkeypatch.setattr(settings, "session_ttl_minutes", 60)
    resp = _upload(_wav_bytes(), AUTH)
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    local = Path(str(sessions[sid].original_path))
    r2.presence_override = presence
    _idle(sid)

    demo_guard.prune_expired_sessions(now=100000)

    assert local.exists()


def test_demo_session_is_still_pruned_completely(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "session_ttl_minutes", 60)
    resp = _upload(_wav_bytes())
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    key = sessions[sid].original_r2_key
    _idle(sid)

    pruned = demo_guard.prune_expired_sessions(now=100000)

    assert pruned == [sid]
    assert sid not in sessions
    assert sid not in _persisted()
    assert _audio_files(env / "uploads") == []
    # Object retention is U4's job; the janitor never deletes objects.
    assert key in r2.objects


# ── Never exposed ───────────────────────────────────────────────────────


def test_original_r2_key_never_reaches_a_session_response(env: Path, r2: FakeR2) -> None:
    assert SESSION_RESPONSE_EXCLUDE.get("original_r2_key") is True
    resp = _upload(_wav_bytes(), AUTH)
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    key = sessions[sid].original_r2_key
    assert key

    fetched = client.get(f"/api/session/{sid}", headers=AUTH)
    reset = client.post(f"/api/session/{sid}/reset", headers=AUTH)

    for response in (resp, fetched, reset):
        assert "original_r2_key" not in response.json()
        assert key not in response.text


# ── Ledger ──────────────────────────────────────────────────────────────


def test_ledger_round_trips_and_refuses_a_corrupt_file(env: Path) -> None:
    assert r2_ledger.read() == []
    r2_ledger.record("orphaned", "scope/sid/uuid/originals/original.wav", session_id="sid", reason="test")
    r2_ledger.record("superseded", "scope/sid/uuid/mixes/x.wav", session_id="sid")

    events = [entry["event"] for entry in r2_ledger.read()]
    assert events == ["orphaned", "superseded"]

    with r2_ledger.ledger_path().open("a", encoding="utf-8") as handle:
        handle.write("{not json\n")
    with pytest.raises(r2_ledger.LedgerError):
        r2_ledger.read()


def test_ledger_entries_are_json_lines(env: Path) -> None:
    r2_ledger.record("orphaned", "k", session_id="s", reason="r")
    lines = r2_ledger.ledger_path().read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["key"] for line in lines] == ["k"]


def test_album_route_rehydrates_the_original_after_a_restart(
    monkeypatch: pytest.MonkeyPatch, env: Path, r2: FakeR2
) -> None:
    """The album resolver reads sessions without session_for; it must still
    bring the original back from its stored key instead of answering 400."""
    from audiomind.api import batch
    from audiomind.api.auth import UserContext

    resp = _upload(_wav_bytes(), AUTH)
    assert resp.status_code == 200, resp.text
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    stored_key = sessions[sid].original_r2_key

    _simulate_restart(monkeypatch, env)
    resolved = batch._resolve_sessions([sid], UserContext(user_id=DEV_USER_ID, token="tok"))

    assert [s for s, _ in resolved] == [sid]
    assert Path(resolved[0][1].original_path or "").exists()
    assert r2.downloads == [stored_key]


# ── Review #3 regressions ───────────────────────────────────────────────


def test_eviction_never_removes_masters_or_mixes(
    env: Path, r2: FakeR2, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review #3 findings 1-2: a master or mix key can be stale (failed re-upload,
    preset switch-back), so "the key exists in R2" does not prove the local
    file is restorable. Only the original, written once, is evicted."""
    from audiomind.models.audio import PresetMasterEntry

    monkeypatch.setattr(settings, "session_ttl_minutes", 60)
    resp = _upload(_wav_bytes(), AUTH)
    sid = resp.json()["session_id"]
    _wait_until_settled(sid)
    session = sessions[sid]
    original = Path(str(session.original_path))
    stale = "scope/sid/uuid/masters/old_mastered.wav"
    r2.objects[stale] = b"old master bytes"
    files = {}
    for name in ("current_master", "preset_a", "mix"):
        path = env / "outputs" / f"{name}.wav"
        path.write_bytes(b"only local copy")
        files[name] = path
    session.mastered_path = str(files["current_master"])
    session.master_r2_key = stale
    session.preset_masters["a"] = PresetMasterEntry(
        preset_id="a", status="ready", output_path=str(files["preset_a"]), r2_key=stale
    )
    session.mix_path = str(files["mix"])
    session.mix_r2_key = stale
    _idle(sid)

    demo_guard.prune_expired_sessions(now=100000)

    assert not original.exists()
    assert all(path.exists() for path in files.values())


class _LeakyS3:
    """boto3 error texts embed the bucket, the key and the local path."""

    def __init__(self, key: str) -> None:
        self.text = f"Failed to upload /app/outputs/x.wav to bucket/{key}: denied"

    def upload_file(self, *_a: Any, **_k: Any) -> None:
        raise RuntimeError(self.text)

    def download_file(self, *_a: Any, **_k: Any) -> None:
        raise RuntimeError(self.text)

    def generate_presigned_url(self, *_a: Any, **_k: Any) -> str:
        raise RuntimeError(self.text)


def test_storage_errors_never_carry_the_full_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review #3 finding 3/5: StorageError text reaches job.error and WARNING logs."""
    key = "0123456789abcdef0123456789abcdef/sid/uuid/mixes/mix.wav"
    _configure_r2(monkeypatch, True)
    monkeypatch.setattr(storage, "get_s3_client", lambda: _LeakyS3(key))
    calls = (
        lambda: storage.upload_file(__file__, key),
        lambda: storage.download_to(key, "unused.wav"),
        lambda: storage.presigned_url(key),
    )
    for call in calls:
        with pytest.raises(StorageError) as caught:
            call()
        assert key not in str(caught.value)
        assert "bucket/" not in str(caught.value)


def test_empty_master_object_404_does_not_name_the_key(env: Path, r2: FakeR2) -> None:
    """Review #3 finding 4."""
    from fastapi import HTTPException

    key = "0123456789abcdef0123456789abcdef/s1/uuid/masters/s1_mastered.wav"
    r2.objects[key] = b""
    session = SessionData(session_id="s1", owner_id=DEV_USER_ID, master_r2_key=key)

    with pytest.raises(HTTPException) as caught:
        asyncio.run(mastering._resolve_master_file(session, None, missing_detail="none"))

    assert caught.value.status_code == 404
    assert key not in str(caught.value.detail)


def test_master_persistence_never_raises_without_the_key_secret(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review #3 finding 10: the documented "never raises" contract holds when
    R2 is configured but AUDIOMIND_OBJECT_KEY_SECRET is missing."""
    from audiomind.api import batch

    _configure_r2(monkeypatch, True)
    monkeypatch.setattr(settings, "object_key_secret", "")
    master = env / "outputs" / "m.wav"
    master.write_bytes(b"master")
    session = SessionData(session_id="s1", owner_id=DEV_USER_ID)

    assert asyncio.run(mastering._persist_master_to_r2(session, master)) is None
    asyncio.run(batch._persist_album_master_to_r2(session, master))
    assert session.master_r2_key is None
