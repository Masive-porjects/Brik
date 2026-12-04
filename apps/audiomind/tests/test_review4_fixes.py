"""Review #4 MEDIUM findings that need no owner decision (Bloque 3A, night queue 3).

* F1 (B2b R4-5): ``GET /prerender/{preset}`` takes the active generation; a
  ``POST /process`` still rendering can then publish nothing, so the session
  must not be left in ``processing``.
* F2 (B2b R4-7/8): the preset single-flight is keyed by the fence epoch and
  the source, so a request after a reset, or for the other source, never
  joins (and publishes) a render it did not ask for; requests that do share
  a flight upload its bytes once.
* F3 (B2b R4-10): the upload's background analysis sets ``uploaded`` only
  while the session is still the one it analyzed and still ``analyzing``; a
  master request that started meanwhile keeps its ``processing``.
* F4 (B2b R4-11): the demo prune fences the session off (``forget``) before
  it deletes its files and state, and a pre-render still running at prune
  time publishes nothing (no file, no cache entry). A reset does not fence
  the pre-render cache off: it renders the original, which a reset keeps.
* F5 (B2b U2): the upload rollback (``forget_session``, the only session
  delete outside the prune; there is no DELETE session route) fences the
  session off before it drops it, so no token taken earlier publishes.

Isolation follows ``test_session_fencing.py`` (two DSP slots, in-memory R2,
gated DSP fake that writes at the end).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException, UploadFile

import audiomind.api.mastering as mastering_mod
from audiomind.api.auth import DEV_USER_ID, UserContext
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.processing.presets import PRESET_CHAINS
from audiomind.services import demo_guard, session_fencing, storage
from tests.test_render_temp_paths import (
    _eventually,
    _parts,
    _uploaded,
    _with_completed_mix,
)
from tests.test_session_fencing import (
    _WAIT,
    FakeR2,
    GatedDsp,
    _analysis,
    _in_background,
    _process,
    _register,
    _wait,
    _wav_bytes,
    client,
)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    sessions.clear()
    mastering_mod._prerender_cache.clear()
    demo_guard.clear_flights()
    demo_guard.clear_activity()
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    monkeypatch.setattr(settings, "prebuilt_dir", tmp_path / "prebuilt")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    for name in ("outputs", "uploads", "prebuilt"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mastering_mod, "analyze_audio", lambda *_a, **_k: _analysis())
    previous_width = settings.max_concurrent_dsp
    settings.max_concurrent_dsp = 2
    demo_guard.reset_gate()
    yield
    settings.max_concurrent_dsp = previous_width
    demo_guard.reset_gate()
    demo_guard.clear_flights()
    demo_guard.clear_activity()
    sessions.clear()
    mastering_mod._prerender_cache.clear()


@pytest.fixture(autouse=True)
def r2(monkeypatch: pytest.MonkeyPatch) -> FakeR2:
    fake = FakeR2()
    monkeypatch.setattr(storage, "upload_file", fake.upload_file)
    monkeypatch.setattr(storage, "presigned_url", lambda key, **_k: f"https://r2.test/{key}")
    return fake


@pytest.fixture
def dsp(monkeypatch: pytest.MonkeyPatch) -> GatedDsp:
    fake = GatedDsp()
    monkeypatch.setattr(mastering_mod, "process_audio", fake)
    return fake


def _prerendered(sid: str, preset_id: str) -> Path:
    path = settings.output_dir / f"{sid}_{preset_id}_prerender.wav"
    path.write_bytes(_wav_bytes())
    mastering_mod._prerender_cache.setdefault(sid, {})[preset_id] = {
        "status": "completed",
        "output_path": str(path.resolve()),
        "master_result": None,
        "validation": None,
    }
    return path.resolve()


# ── F1 (B2b R4-5) GET /prerender must not leave the session processing ──


class TestPrerenderPlaybackPublishesACompletedMaster:
    def test_a_render_superseded_by_the_playback_leaves_a_completed_session(
        self, tmp_path: Path, dsp: GatedDsp
    ) -> None:
        sid = _register(tmp_path)
        prerendered = _prerendered(sid, "fuego")
        dsp.gate(0)

        pool, render = _in_background(lambda: _process(sid))
        _wait(dsp.entered[0])
        assert sessions[sid].status.value == "processing"
        played = client.get(f"/api/session/{sid}/prerender/fuego")
        assert played.status_code == 200, played.text
        dsp.release[0].set()
        late = render.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        assert session.mastered_path == str(prerendered)
        assert session.status.value == "completed", "the session stayed processing"
        assert session.progress == 1.0
        assert session.error is None


# ── F2 (B2b R4-7/8) single-flight keyed by epoch and source ─────────────


class TestPresetFlightKey:
    def test_a_request_after_a_reset_runs_its_own_render(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        dsp.gate(0)

        pool, before = _in_background(lambda: _process(sid, "fuego"))
        _wait(dsp.entered[0])
        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        after = _process(sid, "fuego")  # must not join the pre-reset flight
        assert after.status_code == 200, after.text
        dsp.release[0].set()
        assert before.result(timeout=_WAIT).status_code == 200
        pool.shutdown()

        session = sessions[sid]
        assert len(dsp.calls) == 2, "the post-reset request joined the old flight"
        assert Path(session.mastered_path).read_bytes() == b"RENDER-1"
        assert _uploaded(r2, session.master_r2_key) == b"RENDER-1"
        assert _parts() == []

    def test_a_mix_request_never_joins_an_original_flight(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sid = _register(tmp_path)
        _with_completed_mix(sid)
        inputs: list[str] = []

        def _spy(input_path: Any = None, **kwargs: Any) -> dict[str, Any]:
            inputs.append(str(input_path))
            return dsp(input_path=input_path, **kwargs)

        monkeypatch.setattr(mastering_mod, "process_audio", _spy)
        dsp.gate(0)

        url = f"/api/session/{sid}/process?preset_id=fuego"
        pool, original = _in_background(lambda: client.post(f"{url}&source=original", json={}))
        _wait(dsp.entered[0])
        mixed = client.post(f"{url}&source=mix", json={})
        assert mixed.status_code == 200, mixed.text
        dsp.release[0].set()
        assert original.result(timeout=_WAIT).status_code == 200
        pool.shutdown()

        session = sessions[sid]
        assert inputs == [session.original_path, session.mix_path]
        # The newest request (the mix one) is the active master, with its own
        # file and key; the late original render only fills its preset entry,
        # in its own file (entry fence), never the active bytes.
        assert session.mastered_path.endswith("_fuego_mix_mastered.wav")
        assert Path(session.mastered_path).read_bytes() == b"RENDER-1"
        assert _uploaded(r2, session.master_r2_key) == b"RENDER-1"
        entry = session.preset_masters["fuego"]
        assert entry.output_path != session.mastered_path
        assert Path(entry.output_path).read_bytes() == b"RENDER-0"
        assert _parts() == []

    def test_requests_that_share_a_flight_upload_it_once(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        dsp.gate(0)

        pool, first = _in_background(lambda: _process(sid, "fuego"))
        _wait(dsp.entered[0])
        joiner_pool, second = _in_background(lambda: _process(sid, "fuego"))
        _eventually(
            lambda: sum(mastering_mod._flight_waiters.values()) >= 2,
            "the second request never joined",
        )
        dsp.release[0].set()
        assert first.result(timeout=_WAIT).status_code == 200
        assert second.result(timeout=_WAIT).status_code == 200
        pool.shutdown()
        joiner_pool.shutdown()

        session = sessions[sid]
        entry = session.preset_masters["fuego"]
        assert len(dsp.calls) == 1
        assert len(r2.uploads) == 1, "the shared render was uploaded twice"
        assert session.master_r2_key == entry.r2_key == r2.keys[0]
        assert session.mastered_path == entry.output_path


# ── F3 (B2b R4-10) the upload analysis never overwrites a newer state ───


class TestUploadAnalysisKeepsNewerState:
    def test_a_master_started_during_the_analysis_stays_processing(
        self, dsp: GatedDsp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The upload runs on a loop of its own that stays open, so the
        background analysis really overlaps the master request (a TestClient
        upload would wait for it before returning)."""
        import audiomind.analysis.analyzer as analyzer
        import audiomind.api.upload as upload_mod

        monkeypatch.setattr(settings, "prerender_mode", "on_demand")
        entered, release = threading.Event(), threading.Event()

        def _slow_analysis(_path: Any) -> Any:
            entered.set()
            assert release.wait(_WAIT), "the test never released the analysis"
            return _analysis()

        saved = threading.Event()
        real_save = upload_mod.save_sessions

        def _spy_save(store: Any) -> None:
            try:
                real_save(store)
            finally:
                saved.set()

        monkeypatch.setattr(analyzer, "analyze_audio", _slow_analysis)
        monkeypatch.setattr(upload_mod, "save_sessions", _spy_save)
        dsp.gate(0)
        seen: dict[str, str] = {}

        def _while_the_analysis_runs(sid: str) -> None:
            _wait(entered)
            pool, render = _in_background(lambda: _process(sid))
            _wait(dsp.entered[0])
            assert sessions[sid].status.value == "processing"
            saved.clear()
            release.set()  # the analysis finishes while the master renders
            assert saved.wait(_WAIT), "the analysis never finished"
            seen["after_analysis"] = sessions[sid].status.value
            dsp.release[0].set()
            assert render.result(timeout=_WAIT).status_code == 200
            pool.shutdown()

        async def scenario() -> None:
            upload = UploadFile(file=BytesIO(_wav_bytes()), filename="tema.wav")
            session = await upload_mod.upload_audio(
                UserContext(user_id=DEV_USER_ID, token=None), upload
            )
            await asyncio.to_thread(_while_the_analysis_runs, session.session_id)

        asyncio.run(scenario())

        assert seen["after_analysis"] == "processing", "the analysis overwrote it"


# ── F4 (B2b R4-11) the demo prune fences the session off first ──────────


def _trigger_prerender(sid: str) -> None:
    asyncio.run(mastering_mod.trigger_prerender(sid, sessions[sid], None))


def _drain_prerender() -> None:
    """The pre-render pool has one worker: a no-op job runs after every render."""
    mastering_mod._prerender_executor.submit(lambda: None).result(timeout=_WAIT)


class TestPruneFencesInFlightWork:
    def _idle_demo(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
        monkeypatch.setattr(settings, "session_ttl_minutes", 60)
        sid = _register(tmp_path, owner_id=None)
        sessions[sid].is_demo = True
        demo_guard.touch(sid, now=1000)
        return sid

    def test_the_prune_fences_the_session_off_before_it_deletes_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sid = self._idle_demo(tmp_path, monkeypatch)
        session = sessions[sid]
        token = session_fencing.snapshot(session)
        publishable_while_deleting: list[bool] = []
        real_remove = demo_guard._remove_session_files

        def _spy_remove(session_id: str, cache: Any) -> None:
            publishable_while_deleting.append(
                session_fencing.may_publish_entry(token, session)
            )
            real_remove(session_id, cache)

        monkeypatch.setattr(demo_guard, "_remove_session_files", _spy_remove)

        assert demo_guard.prune_expired_sessions(now=100000) == [sid]
        assert publishable_while_deleting == [False]
        assert sid not in sessions

    def test_a_prerender_running_at_prune_time_publishes_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dsp: GatedDsp
    ) -> None:
        sid = self._idle_demo(tmp_path, monkeypatch)
        dsp.gate(0)
        _trigger_prerender(sid)
        _wait(dsp.entered[0])

        assert demo_guard.prune_expired_sessions(now=100000) == [sid]
        dsp.release[0].set()
        _drain_prerender()

        assert list(settings.output_dir.glob(f"{sid}*")) == []
        assert sid not in mastering_mod._prerender_cache

    def test_a_reset_during_a_prerender_still_fills_the_cache(
        self, tmp_path: Path, dsp: GatedDsp
    ) -> None:
        sid = _register(tmp_path)
        dsp.gate(0)
        _trigger_prerender(sid)
        _wait(dsp.entered[0])

        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        dsp.release[0].set()
        _drain_prerender()

        first = next(iter(PRESET_CHAINS))
        entry = mastering_mod._prerender_cache[sid][first]
        assert entry["status"] == "completed"
        assert Path(entry["output_path"]).read_bytes() == b"RENDER-0"


# ── F5 (B2b U2) the upload rollback fences the session off ──────────────


class TestUploadRollbackFencesTheSessionOff:
    def test_a_token_taken_before_the_rollback_publishes_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import audiomind.api.upload as upload_mod

        taken: dict[str, Any] = {}

        def _a_job_started_then_the_persist_failed(
            store: dict[str, Any], session_id: str
        ) -> bool:
            taken["session"] = store[session_id]
            taken["token"] = session_fencing.snapshot(store[session_id])
            return False

        monkeypatch.setattr(
            upload_mod, "persist_session_confirmed", _a_job_started_then_the_persist_failed
        )
        upload = UploadFile(file=BytesIO(_wav_bytes()), filename="tema.wav")

        with pytest.raises(HTTPException) as failed:
            asyncio.run(
                upload_mod.upload_audio(UserContext(user_id=DEV_USER_ID, token=None), upload)
            )

        assert failed.value.status_code == 503
        token, session = taken["token"], taken["session"]
        assert token.session_id not in sessions
        assert not session_fencing.may_publish_entry(token, session)
        assert not session_fencing.may_publish_cache(token, session)


class TestPresetKeyStampFollowsItsOwnFile:
    """F2 follow-up: original and mix flights of one preset now run side by side.

    Both publish into the single ``preset_masters[preset]`` entry. An upload
    that finishes after the other source replaced the entry must not stamp
    its key onto an entry that now names the other source's file.
    """

    def test_an_upload_never_stamps_an_entry_that_names_another_file(
        self, tmp_path: Path
    ) -> None:
        from audiomind.models.audio import PresetMasterEntry, SessionData

        original = tmp_path / "s_fuego_mastered.wav"
        mix = tmp_path / "s_fuego_mix_mastered.wav"
        original.write_bytes(b"ORIGINAL")
        mix.write_bytes(b"MIX")
        session = SessionData(session_id="stamp-own-file", owner_id=DEV_USER_ID)
        session.preset_masters["fuego"] = PresetMasterEntry(
            preset_id="fuego",
            output_path=str(mix),
            r2_key="KEY-MIX",
            status="completed",
            source="mix",
        )
        session.mastered_path = str(mix)

        try:
            stamped = mastering_mod._stamp_master_keys(
                session,
                "KEY-ORIGINAL",
                preset_id="fuego",
                token=session_fencing.snapshot(session),
                source=original,
                entry_path=str(original),
            )
            assert session.preset_masters["fuego"].r2_key == "KEY-MIX", (
                "the original upload stamped the mix entry"
            )
            assert stamped is None or "KEY-MIX" not in stamped

            cleared = mastering_mod._stamp_master_keys(
                session,
                None,
                preset_id="fuego",
                token=session_fencing.snapshot(session),
                source=original,
                entry_path=str(original),
            )
            assert session.preset_masters["fuego"].r2_key == "KEY-MIX", (
                "a failed original upload cleared the mix entry's key"
            )
            assert cleared is None or "KEY-MIX" not in cleared
        finally:
            session_fencing.forget(session.session_id)


class TestCachedCopyUploadStampsOnlyItsOwnEntry:
    """U0: the pre-built and pre-render copies carry the 0db2eee protection.

    Both cache shortcuts publish an ORIGINAL-source entry and then upload the
    session copy. A mix flight of the same preset that replaces the entry while
    that upload is in flight owns the entry from then on: the late upload (or
    its failure) must leave the mix entry's key alone.
    """

    @staticmethod
    def _mix_takes_the_entry(sid: str) -> None:
        from audiomind.models.audio import PresetMasterEntry

        mix = settings.output_dir / f"{sid}_fuego_mix_mastered.wav"
        mix.write_bytes(b"MIX")
        sessions[sid].preset_masters["fuego"] = PresetMasterEntry(
            preset_id="fuego",
            output_path=str(mix.resolve()),
            r2_key="KEY-MIX",
            status="completed",
            progress=1.0,
            source="mix",
        )

    def _arrange_prebuilt(self, tmp_path: Path) -> str:
        sid = _register(tmp_path)
        (settings.prebuilt_dir / "mi_tema_fuego.wav").write_bytes(_wav_bytes())
        return sid

    def _arrange_prerender(self, tmp_path: Path) -> str:
        sid = _register(tmp_path)
        prerendered = settings.output_dir / f"prerender_{sid}_fuego.wav"
        prerendered.write_bytes(_wav_bytes())
        mastering_mod._prerender_cache[sid] = {
            "fuego": {"status": "completed", "output_path": str(prerendered.resolve())}
        }
        return sid

    @pytest.mark.parametrize("arrange", ["_arrange_prebuilt", "_arrange_prerender"])
    def test_a_late_upload_never_stamps_the_mix_entry(
        self, tmp_path: Path, r2: FakeR2, arrange: str
    ) -> None:
        sid = getattr(self, arrange)(tmp_path)
        r2.on_upload = lambda _key: self._mix_takes_the_entry(sid)

        resp = _process(sid, "fuego")

        assert resp.status_code == 200, resp.text
        assert r2.uploads, "the cached copy was never uploaded"
        assert sessions[sid].preset_masters["fuego"].r2_key == "KEY-MIX", (
            "the original copy's upload stamped the mix entry"
        )

    @pytest.mark.parametrize("arrange", ["_arrange_prebuilt", "_arrange_prerender"])
    def test_a_late_failed_upload_never_clears_the_mix_entry(
        self, tmp_path: Path, r2: FakeR2, arrange: str
    ) -> None:
        sid = getattr(self, arrange)(tmp_path)

        def _mix_then_fail(key: str) -> None:
            self._mix_takes_the_entry(sid)
            raise storage.StorageError(
                f"R2 upload failed for {storage.redact_key(key)}"
            )

        r2.on_upload = _mix_then_fail

        resp = _process(sid, "fuego")

        assert resp.status_code == 200, resp.text
        assert sessions[sid].preset_masters["fuego"].r2_key == "KEY-MIX", (
            "the original copy's failed upload cleared the mix entry's key"
        )

    @pytest.mark.parametrize("arrange", ["_arrange_prebuilt", "_arrange_prerender"])
    def test_an_undisturbed_upload_still_stamps_its_entry(
        self, tmp_path: Path, r2: FakeR2, arrange: str
    ) -> None:
        sid = getattr(self, arrange)(tmp_path)

        resp = _process(sid, "fuego")

        assert resp.status_code == 200, resp.text
        session = sessions[sid]
        assert session.preset_masters["fuego"].r2_key == session.master_r2_key
        assert (
            _uploaded(r2, session.master_r2_key)
            == Path(session.mastered_path).read_bytes()
        )
