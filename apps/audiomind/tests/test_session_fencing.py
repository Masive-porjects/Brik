"""Session fencing: a late render never publishes over newer session state.

Bloque 2b T2b (spec S2). A master or mix render runs off the request, and the
session can move on meanwhile: a newer master request, a reset, a delete, or
(defensively) a different owner behind the same id. These tests drive the
overlaps deterministically: the DSP fake blocks on an event, the test does the
competing action, then releases the render and checks what got published.

Isolation follows ``test_master_r2_durability.py``: call-time settings point
into ``tmp_path``, R2 is an in-memory fake over the real ``storage`` module,
and the R2 ledger is pinned into ``tmp_path`` by ``conftest.py``.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

import audiomind.api.batch as batch_mod
import audiomind.api.mastering as mastering_mod
import audiomind.api.mix as mix_api
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import AnalysisResult, PresetMasterEntry, SessionData
from audiomind.services import demo_guard, mix_jobs, r2_ledger, session_fencing, storage
from audiomind.services import job_store as job_store_mod
from audiomind.services.job_store import InMemoryJobStore, JobStatus

client = TestClient(app, headers={"Authorization": "Bearer test-owner"})

_SR = 8000
_WAIT = 10.0
K_FUEGO = "scope/sid/u-fuego/masters/fuego_mastered.wav"
K_CINTA = "scope/sid/u-cinta/masters/cinta_mastered.wav"
K_OLD = "scope/sid/u-old/masters/old_mastered.wav"


def _wav_bytes() -> bytes:
    t = np.linspace(0.0, 0.25, int(_SR * 0.25), endpoint=False)
    buf = BytesIO()
    sf.write(buf, 0.3 * np.sin(2.0 * np.pi * 440.0 * t), _SR, format="WAV")
    return buf.getvalue()


def _analysis() -> AnalysisResult:
    return AnalysisResult(
        integrated_lufs=-18.0,
        true_peak_db=-1.0,
        dynamic_range_db=8.0,
        spectral_centroid=2000.0,
        tempo_bpm=120.0,
        duration_seconds=0.25,
        sample_rate=_SR,
        channels=1,
    )


# ── Isolation ───────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    sessions.clear()
    mastering_mod._prerender_cache.clear()
    demo_guard.clear_flights()
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    monkeypatch.setattr(settings, "prebuilt_dir", tmp_path / "prebuilt")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    for name in ("outputs", "uploads"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mastering_mod, "analyze_audio", lambda *_a, **_k: _analysis())
    # Two DSP slots, so two renders of one session can really overlap.
    previous_width = settings.max_concurrent_dsp
    settings.max_concurrent_dsp = 2
    demo_guard.reset_gate()
    yield
    settings.max_concurrent_dsp = previous_width
    demo_guard.reset_gate()
    demo_guard.clear_flights()
    sessions.clear()
    mastering_mod._prerender_cache.clear()


class FakeR2:
    """In-memory bucket over ``storage.upload_file``; records what was PUT."""

    def __init__(self) -> None:
        self.uploads: list[tuple[str, bytes]] = []
        self.fail_upload = False
        self.on_upload: Callable[[str], None] | None = None

    def upload_file(self, local_path: str, key: str, content_type: str = "audio/wav") -> str:
        if self.fail_upload:
            raise storage.StorageError(f"R2 upload failed for {storage.redact_key(key)}")
        self.uploads.append((key, Path(local_path).read_bytes()))
        if self.on_upload is not None:
            self.on_upload(key)
        return key

    @property
    def keys(self) -> list[str]:
        return [key for key, _data in self.uploads]


@pytest.fixture(autouse=True)
def r2(monkeypatch: pytest.MonkeyPatch) -> FakeR2:
    fake = FakeR2()
    monkeypatch.setattr(storage, "upload_file", fake.upload_file)
    monkeypatch.setattr(storage, "presigned_url", lambda key, **_k: f"https://r2.test/{key}")
    return fake


class GatedDsp:
    """A ``process_audio`` fake whose chosen calls block until released.

    A gated call blocks FIRST and writes ``RENDER-<n>`` to its output path
    only when released, like the real engine (the WAV lands at the end of
    the chain). Writing before the gate hid the overwrite of a newer master's
    bytes by a late render (review #4, finding 9).
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.entered: dict[int, threading.Event] = {}
        self.release: dict[int, threading.Event] = {}
        self._lock = threading.Lock()

    def gate(self, index: int) -> None:
        self.entered[index] = threading.Event()
        self.release[index] = threading.Event()

    def __call__(self, input_path: Any = None, output_path: Any = None, params: Any = None, **_k: Any) -> dict[str, Any]:
        with self._lock:
            index = len(self.calls)
            self.calls.append(str(output_path))
        out = Path(output_path)
        if index in self.release:
            self.entered[index].set()
            assert self.release[index].wait(_WAIT), "the test never released the render"
        out.write_bytes(f"RENDER-{index}".encode())
        return {"output_path": str(out.resolve())}


@pytest.fixture
def dsp(monkeypatch: pytest.MonkeyPatch) -> GatedDsp:
    fake = GatedDsp()
    monkeypatch.setattr(mastering_mod, "process_audio", fake)
    return fake


def _register(tmp_path: Path, owner_id: str | None = DEV_USER_ID) -> str:
    sid = str(uuid.uuid4())
    original = tmp_path / f"{sid}_input.wav"
    original.write_bytes(_wav_bytes())
    sessions[sid] = SessionData(
        session_id=sid,
        owner_id=owner_id,
        original_path=str(original.resolve()),
        original_filename="mi_tema.wav",
        analysis=_analysis(),
    )
    return sid


def _completed_entry(sid: str, preset_id: str, r2_key: str | None) -> PresetMasterEntry:
    path = settings.output_dir / f"{sid}_{preset_id}_mastered.wav"
    path.write_bytes(f"CACHED-{preset_id}".encode())
    entry = PresetMasterEntry(
        preset_id=preset_id,
        output_path=str(path.resolve()),
        status="completed",
        progress=1.0,
        r2_key=r2_key,
    )
    sessions[sid].preset_masters[preset_id] = entry
    return entry


def _ledger(reason: str | None = None) -> list[dict[str, Any]]:
    return [e for e in r2_ledger.read() if reason is None or e.get("reason") == reason]


def _process(sid: str, preset_id: str | None = None) -> Any:
    url = f"/api/session/{sid}/process"
    if preset_id:
        url += f"?preset_id={preset_id}"
    return client.post(url, json={})


def _in_background(fn: Callable[[], Any]) -> tuple[ThreadPoolExecutor, Future[Any]]:
    pool = ThreadPoolExecutor(max_workers=1)
    return pool, pool.submit(fn)


def _wait(event: threading.Event) -> None:
    assert event.wait(_WAIT), "the render never started"


# ── The fencing service itself ──────────────────────────────────────────


class TestFenceTokens:
    def test_a_newer_acquire_fences_the_active_pointer_but_not_entries(self) -> None:
        session = SessionData(session_id=str(uuid.uuid4()), owner_id="user-a")
        first = session_fencing.acquire(session)
        second = session_fencing.acquire(session)

        assert not session_fencing.may_publish_active(first, session)
        assert session_fencing.may_publish_entry(first, session)
        assert session_fencing.may_publish_active(second, session)

    def test_snapshot_does_not_take_the_active_generation(self) -> None:
        session = SessionData(session_id=str(uuid.uuid4()), owner_id="user-a")
        active = session_fencing.acquire(session)
        background = session_fencing.snapshot(session)

        assert session_fencing.may_publish_active(active, session)
        assert session_fencing.may_publish_entry(background, session)

    def test_invalidate_and_forget_fence_every_earlier_token(self) -> None:
        session = SessionData(session_id=str(uuid.uuid4()), owner_id="user-a")
        before_reset = session_fencing.snapshot(session)
        session_fencing.invalidate(session.session_id)
        assert not session_fencing.may_publish_entry(before_reset, session)

        before_delete = session_fencing.acquire(session)
        session_fencing.forget(session.session_id)
        # A lookup after the delete starts a fresh epoch: the old token stays dead.
        session_fencing.snapshot(session)
        assert not session_fencing.may_publish_entry(before_delete, session)
        assert not session_fencing.may_publish_active(before_delete, session)


# ── S2.1 a cancelled or replaced job does not publish ───────────────────


class TestReplacedJobDoesNotPublish:
    def test_a_switch_back_during_a_render_keeps_the_switched_master(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        cinta = _completed_entry(sid, "cinta", K_CINTA)
        dsp.gate(0)

        pool, slow = _in_background(lambda: _process(sid, "fuego"))
        _wait(dsp.entered[0])
        switched = _process(sid, "cinta")  # CASE 2: no DSP, newest request
        assert switched.status_code == 200, switched.text
        dsp.release[0].set()
        late = slow.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        assert session.mastered_path == cinta.output_path
        assert session.master_r2_key == K_CINTA, "the late render overwrote master_r2_key"
        # The finished render still lands in its OWN preset entry (entry fence).
        fuego = session.preset_masters["fuego"]
        assert fuego.status == "completed"
        assert fuego.r2_key is not None and fuego.r2_key in r2.keys
        assert r2.keys == [fuego.r2_key], "only the preset entry may be uploaded"


# ── S2.2 two concurrent masters: only the current token publishes ───────


class TestConcurrentMasters:
    def test_two_sync_masters_only_the_newest_publishes(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        dsp.gate(0)

        pool, older = _in_background(lambda: _process(sid))
        _wait(dsp.entered[0])
        newer = _process(sid)  # renders RENDER-1 and publishes
        assert newer.status_code == 200, newer.text
        published_key = sessions[sid].master_r2_key
        dsp.release[0].set()
        late = older.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        assert r2.keys == [published_key], "the superseded render uploaded a master"
        assert session.master_r2_key == published_key
        assert r2.uploads[0][1] == b"RENDER-1"
        assert Path(session.mastered_path).read_bytes() == b"RENDER-1"
        assert session.status.value == "completed"

    def test_two_preset_masters_only_the_newest_is_active(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        dsp.gate(0)

        pool, older = _in_background(lambda: _process(sid, "fuego"))
        _wait(dsp.entered[0])
        newer = _process(sid, "cinta")
        assert newer.status_code == 200, newer.text
        dsp.release[0].set()
        late = older.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        cinta = session.preset_masters["cinta"]
        fuego = session.preset_masters["fuego"]
        assert session.mastered_path == cinta.output_path
        assert session.master_r2_key == cinta.r2_key
        assert fuego.status == "completed" and fuego.r2_key not in (None, cinta.r2_key)


# ── S2.3 reset with a job in flight ─────────────────────────────────────


class TestResetWithAJobInFlight:
    def test_a_preset_job_does_not_publish_after_the_reset(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        dsp.gate(0)

        pool, job = _in_background(lambda: _process(sid, "fuego"))
        _wait(dsp.entered[0])
        reset = client.post(f"/api/session/{sid}/reset")
        assert reset.status_code == 200, reset.text
        dsp.release[0].set()
        late = job.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        assert session.mastered_path is None
        assert session.master_r2_key is None
        assert session.preset_masters == {}
        assert session.status.value == "uploaded"
        assert r2.uploads == []

    def test_a_sync_master_does_not_publish_after_the_reset(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        dsp.gate(0)

        pool, job = _in_background(lambda: _process(sid))
        _wait(dsp.entered[0])
        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        dsp.release[0].set()
        late = job.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        assert session.mastered_path is None
        assert session.master_r2_key is None
        assert session.status.value == "uploaded"
        assert r2.uploads == []

    def test_a_reset_during_the_upload_leaves_the_key_on_record(
        self, tmp_path: Path, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        session = sessions[sid]
        session.master_r2_key = K_OLD
        master = settings.output_dir / f"{sid}_mastered.wav"
        master.write_bytes(b"MASTER")
        token = session_fencing.acquire(session)
        r2.on_upload = lambda _key: session_fencing.invalidate(sid)

        import asyncio

        key = asyncio.run(mastering_mod._persist_master_to_r2(session, master, token=token))

        assert key is None
        assert session.master_r2_key == K_OLD, "a fenced upload stamped the session"
        stale = _ledger("stale_fence")
        assert [e["key"] for e in stale] == r2.keys
        assert stale[0]["replaced_by"] is None

    def test_a_mix_job_does_not_publish_after_the_reset(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2
    ) -> None:
        store = InMemoryJobStore()
        monkeypatch.setattr(job_store_mod, "_store", store)
        sid = _register(tmp_path)
        entered, release = threading.Event(), threading.Event()

        def _blocking_mix(session_id: str, *_a: Any, **_k: Any) -> dict[str, Any]:
            out = settings.output_dir / f"{session_id}_mix.wav"
            out.write_bytes(b"MIX")
            entered.set()
            assert release.wait(_WAIT)
            return {"mix_path": str(out), "analysis": {}, "mix_status": "completed"}

        monkeypatch.setattr(mix_jobs, "build_mix", _blocking_mix)
        record = mix_jobs.submit_mix_job(sid, mix_jobs.MixJobOptions(), original_path="unused")
        runner = threading.Thread(
            target=mix_jobs.run_mix_job, args=(record.job_id, sid, mix_jobs.MixJobOptions())
        )
        runner.start()
        _wait(entered)
        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        release.set()
        runner.join(_WAIT)

        session = sessions[sid]
        assert session.mix_status == "none"
        assert session.mix_path is None
        assert session.mix_r2_key is None
        assert [e["key"] for e in _ledger("stale_fence")] == r2.keys
        assert store.get(record.job_id).status is JobStatus.COMPLETED

    def test_a_sync_mix_does_not_publish_after_the_reset(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        entered, release = threading.Event(), threading.Event()

        def _blocking_mix(session_id: str, *_a: Any, **_k: Any) -> dict[str, Any]:
            out = settings.output_dir / f"{session_id}_mix.wav"
            out.write_bytes(_wav_bytes())
            entered.set()
            assert release.wait(_WAIT)
            return {"mix_path": str(out), "analysis": {}}

        monkeypatch.setattr(mix_api, "build_mix", _blocking_mix)
        pool, job = _in_background(lambda: client.post(f"/api/session/{sid}/mix"))
        _wait(entered)
        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        release.set()
        late = job.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        assert session.mix_status == "none"
        assert session.mix_path is None
        assert session.mix_r2_key is None
        assert r2.uploads == []


# ── S2.4 a job never publishes into another user's session ──────────────


class TestOtherOwner:
    def test_a_token_of_owner_a_cannot_publish_into_owner_b(self, tmp_path: Path) -> None:
        sid = _register(tmp_path, owner_id="user-a")
        token = session_fencing.acquire(sessions[sid])
        intruded = SessionData(session_id=sid, owner_id="user-b")
        sessions[sid] = intruded

        assert not session_fencing.may_publish_active(token, intruded)
        assert not session_fencing.may_publish_entry(token, intruded)

    def test_a_mix_job_does_not_publish_into_another_owner(self, tmp_path: Path) -> None:
        sid = _register(tmp_path, owner_id="user-a")
        token = session_fencing.snapshot(sessions[sid])
        sessions[sid] = SessionData(session_id=sid, owner_id="user-b")
        mix = settings.output_dir / f"{sid}_mix.wav"
        mix.write_bytes(b"MIX")

        mix_jobs._record_mix_on_session(
            sid, local_path=str(mix), r2_key=K_OLD, analysis={}, token=token
        )

        other = sessions[sid]
        assert other.mix_r2_key is None and other.mix_path is None
        assert other.mix_status == "none"
        assert [e["key"] for e in _ledger("stale_fence")] == [K_OLD]

    def test_a_master_upload_does_not_publish_into_another_owner(
        self, tmp_path: Path, r2: FakeR2
    ) -> None:
        import asyncio

        sid = _register(tmp_path, owner_id="user-a")
        token = session_fencing.acquire(sessions[sid])
        other = SessionData(session_id=sid, owner_id="user-b")
        sessions[sid] = other
        master = settings.output_dir / f"{sid}_mastered.wav"
        master.write_bytes(b"MASTER")

        assert asyncio.run(mastering_mod._persist_master_to_r2(other, master, token=token)) is None
        assert other.master_r2_key is None
        assert [e["key"] for e in _ledger("stale_fence")] == r2.keys


# ── S2.5 master_r2_key stays aligned with the active preset ────────────


class TestMasterKeyAlignment:
    def test_switching_back_restamps_the_key_of_that_preset(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        fuego = _completed_entry(sid, "fuego", K_FUEGO)
        _completed_entry(sid, "cinta", K_CINTA)
        sessions[sid].mastered_path = fuego.output_path
        sessions[sid].master_r2_key = K_FUEGO

        assert _process(sid, "cinta").status_code == 200
        assert sessions[sid].master_r2_key == K_CINTA
        assert _process(sid, "fuego").status_code == 200
        assert sessions[sid].master_r2_key == K_FUEGO
        assert sessions[sid].mastered_path == fuego.output_path
        # Both keys are still held by their preset entries: nothing superseded.
        assert _ledger() == []
        assert dsp.calls == [] and r2.uploads == []

    def test_switching_back_to_a_preset_without_a_key_drops_the_stale_one(
        self, tmp_path: Path, dsp: GatedDsp
    ) -> None:
        sid = _register(tmp_path)
        cinta = _completed_entry(sid, "cinta", None)
        sessions[sid].mastered_path = str(settings.output_dir / f"{sid}_mastered.wav")
        sessions[sid].master_r2_key = K_OLD

        assert _process(sid, "cinta").status_code == 200

        assert sessions[sid].mastered_path == cinta.output_path
        assert sessions[sid].master_r2_key is None
        assert [(e["key"], e["reason"]) for e in _ledger()] == [(K_OLD, "master_switched")]

    def test_a_failed_reupload_clears_the_stale_master_key(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        sessions[sid].master_r2_key = K_OLD
        r2.fail_upload = True

        resp = _process(sid)

        assert resp.status_code == 200, resp.text
        assert sessions[sid].mastered_path and Path(sessions[sid].mastered_path).exists()
        assert sessions[sid].master_r2_key is None
        failed = _ledger("upload_failed")
        assert [(e["key"], e["replaced_by"]) for e in failed] == [(K_OLD, None)]

    def test_a_failed_preset_reupload_clears_both_stale_keys(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        entry = _completed_entry(sid, "fuego", K_FUEGO)
        Path(entry.output_path).unlink()  # forces a re-render of that preset
        sessions[sid].mastered_path = entry.output_path
        sessions[sid].master_r2_key = K_FUEGO
        r2.fail_upload = True

        resp = _process(sid, "fuego")

        assert resp.status_code == 200, resp.text
        session = sessions[sid]
        assert session.master_r2_key is None
        assert session.preset_masters["fuego"].r2_key is None
        assert [e["key"] for e in _ledger("upload_failed")] == [K_FUEGO]

    def test_a_failed_album_reupload_clears_the_stale_master_key(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        sessions[sid].master_r2_key = K_OLD
        _stub_album(monkeypatch)
        r2.fail_upload = True

        resp = client.post("/api/album/process", json={"session_ids": [sid]})

        assert resp.status_code == 200, resp.text
        assert sessions[sid].master_r2_key is None
        assert [e["key"] for e in _ledger("upload_failed")] == [K_OLD]


def _stub_album(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fake(input_path: Any = None, output_path: Any = None, params: Any = None, **_k: Any) -> dict[str, Any]:
        out = Path(output_path)
        out.write_bytes(b"ALBUM")
        return {"output_path": str(out.resolve()), "integrated_lufs": -14.0, "lra": 6.0}

    monkeypatch.setattr(batch_mod, "_measure_input_lra", lambda _s: 6.0)
    monkeypatch.setattr(batch_mod, "process_audio", _fake)


# ── Behaviors the fence must keep ───────────────────────────────────────


class TestUnfencedBehaviorStillWorks:
    def test_a_sync_master_still_publishes(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)

        resp = _process(sid)

        assert resp.status_code == 200, resp.text
        session = sessions[sid]
        assert session.status.value == "completed"
        assert session.mastered_path and Path(session.mastered_path).exists()
        assert r2.keys == [session.master_r2_key]
        assert resp.json()["mastered_path"] == session.mastered_path

    def test_prerender_still_fills_its_entries_after_a_reset(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        mastering_mod._prerender_cache[sid] = {
            "fuego": {"status": "pending", "progress": 0.0, "output_path": None}
        }

        mastering_mod._prerender_single_preset(
            sid, "fuego", sessions[sid].original_path, _analysis()
        )

        entry = mastering_mod._prerender_cache[sid]["fuego"]
        assert entry["status"] == "completed"
        served = client.get(f"/api/session/{sid}/prerender/fuego")
        assert served.status_code == 200
        assert sessions[sid].mastered_path == entry["output_path"]
        assert sessions[sid].master_r2_key == r2.keys[-1]

    def test_an_album_still_publishes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        _stub_album(monkeypatch)

        resp = client.post("/api/album/process", json={"session_ids": [sid]})

        assert resp.status_code == 200, resp.text
        session = sessions[sid]
        assert session.mastered_path.endswith(f"{sid}_album_mastered.wav")
        assert session.status.value == "completed"
        assert r2.keys == [session.master_r2_key]

    def test_a_mix_job_still_publishes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2
    ) -> None:
        monkeypatch.setattr(job_store_mod, "_store", InMemoryJobStore())
        sid = _register(tmp_path)

        def _mix(session_id: str, *_a: Any, **_k: Any) -> dict[str, Any]:
            out = settings.output_dir / f"{session_id}_mix.wav"
            out.write_bytes(b"MIX")
            return {"mix_path": str(out), "analysis": {}}

        monkeypatch.setattr(mix_jobs, "build_mix", _mix)
        record = mix_jobs.submit_mix_job(sid, mix_jobs.MixJobOptions(), original_path="unused")
        mix_jobs.run_mix_job(record.job_id, sid, mix_jobs.MixJobOptions())

        assert sessions[sid].mix_status == "completed"
        assert sessions[sid].mix_r2_key == r2.keys[-1]
        assert _ledger("stale_fence") == []


# ── Review #4 regressions ──────────────────────────────────────────────


def _download_then(monkeypatch: pytest.MonkeyPatch, during: Callable[[], None]) -> None:
    """A fake R2 download that lets ``during`` run while the bytes are in flight."""

    def fake(_key: str, local: str) -> str:
        Path(local).write_bytes(b"REHYDRATED-OLD-BYTES")
        during()
        return local

    monkeypatch.setattr(storage, "download_to", fake)


class TestRehydrationIsFenced:
    """Review #4 finding 1: rehydration wrote pointers after its download."""

    def test_a_reset_during_master_rehydration_does_not_restore_the_master(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sid = _register(tmp_path)
        session = sessions[sid]
        session.master_r2_key = K_OLD

        def reset() -> None:
            session_fencing.invalidate(sid)
            session.mastered_path = None
            session.master_r2_key = None

        _download_then(monkeypatch, reset)
        asyncio.run(mastering_mod._resolve_master_file(session, None, missing_detail="none"))

        assert session.mastered_path is None
        assert session.master_r2_key is None

    def test_a_master_published_during_rehydration_keeps_its_pointer(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sid = _register(tmp_path)
        session = sessions[sid]
        session.master_r2_key = K_OLD
        newer = settings.output_dir / f"{sid}_newer.wav"
        newer.write_bytes(b"NEW")

        def publish() -> None:
            session.mastered_path = str(newer)
            session.master_r2_key = K_FUEGO

        _download_then(monkeypatch, publish)
        asyncio.run(mastering_mod._resolve_master_file(session, None, missing_detail="none"))

        assert session.mastered_path == str(newer)
        assert session.master_r2_key == K_FUEGO

    def test_a_mix_published_during_mix_rehydration_is_not_replaced(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sid = _register(tmp_path)
        session = sessions[sid]
        session.mix_r2_key = K_OLD
        newer = settings.output_dir / f"{sid}_newer_mix.wav"
        newer.write_bytes(b"NEW-MIX")

        def publish() -> None:
            session.mix_path = str(newer)
            session.mix_r2_key = K_CINTA

        _download_then(monkeypatch, publish)
        result = asyncio.run(mastering_mod._hydrate_mix_from_r2(session))

        assert session.mix_path == str(newer)
        assert session.mix_r2_key == K_CINTA
        assert result != str((settings.output_dir / f"{sid}_mix_from_r2.wav").resolve())

    def test_rehydration_still_caches_the_pointer_when_nothing_changed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sid = _register(tmp_path)
        session = sessions[sid]
        session.master_r2_key = K_OLD
        _download_then(monkeypatch, lambda: None)

        target = asyncio.run(
            mastering_mod._resolve_master_file(session, None, missing_detail="none")
        )

        assert session.mastered_path == str(target)


class TestLateUploadAfterSwitchBack:
    """Review #4 finding 3: a switch-back during the preset's own upload left
    master_r2_key empty although the active master is that preset."""

    def test_the_late_upload_aligns_the_master_key_with_the_active_preset(
        self, tmp_path: Path
    ) -> None:
        sid = _register(tmp_path)
        session = sessions[sid]
        fuego = _completed_entry(sid, "fuego", None)
        token = session_fencing.acquire(session)  # the fuego request
        # The user switches to cinta and back to fuego while fuego uploads.
        session_fencing.acquire(session)
        session_fencing.acquire(session)
        session.mastered_path = fuego.output_path
        session.master_r2_key = None

        key = asyncio.run(
            mastering_mod._persist_master_to_r2(
                session, fuego.output_path, preset_id="fuego", token=token
            )
        )

        assert key is not None
        assert fuego.r2_key == key
        assert session.master_r2_key == key

    def test_the_late_upload_leaves_another_active_preset_alone(self, tmp_path: Path) -> None:
        sid = _register(tmp_path)
        session = sessions[sid]
        fuego = _completed_entry(sid, "fuego", None)
        cinta = _completed_entry(sid, "cinta", K_CINTA)
        token = session_fencing.acquire(session)
        session_fencing.acquire(session)
        session.mastered_path = cinta.output_path
        session.master_r2_key = K_CINTA

        key = asyncio.run(
            mastering_mod._persist_master_to_r2(
                session, fuego.output_path, preset_id="fuego", token=token
            )
        )

        assert fuego.r2_key == key
        assert session.master_r2_key == K_CINTA
