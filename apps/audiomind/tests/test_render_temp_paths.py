"""Renders write to a unique temporary file and are renamed under the fence.

Bloque 3A T3 (spec S3), review #4 findings R4-2 and R4-4. With
``max_concurrent_dsp > 1`` a stale render that already holds a DSP slot used
to write the shared ``{sid}_mastered.wav`` (or ``{sid}_mix.wav``) AFTER a newer
request had published it: the session pointed at the newer master while the
local file held the older bytes, and R2 held the newer ones. The pre-built and
pre-render copies wrote the same file with no slot at all.

Every render now lands on a temporary ``*.part.wav`` next to its destination,
and only the publisher the fence lets through renames it over the final file,
in the same fenced block that stamps the pointers. These tests run two DSP
slots and fakes that write their output at the END (after the gate), so the
stale render really finishes last.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

import audiomind.api.batch as batch_mod
import audiomind.api.mastering as mastering_mod
import audiomind.api.mix as mix_api
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import MasteringParameters
from audiomind.services import (
    demo_guard,
    mix_jobs,
    render_paths,
    session_fencing,
    storage,
)
from audiomind.services import job_store as job_store_mod
from audiomind.services.job_store import InMemoryJobStore, JobStatus
from tests.test_session_fencing import (
    _WAIT,
    FakeR2,
    GatedDsp,
    _analysis,
    _in_background,
    _ledger,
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


def _uploaded(r2: FakeR2, key: str | None) -> bytes:
    matches = [data for uploaded_key, data in r2.uploads if uploaded_key == key]
    assert matches, f"nothing was uploaded under {key!r}"
    return matches[-1]


def _parts() -> list[Path]:
    return sorted(p for p in settings.output_dir.rglob("*") if ".part" in p.name)


class GatedMix:
    """A ``build_mix`` fake: gated calls block, then write ``MIX-<n>`` at the end.

    It writes where the caller asks (``output_path``), like the real engine,
    and falls back to the historic fixed ``{sid}_mix.wav`` otherwise.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.entered: dict[int, threading.Event] = {}
        self.release: dict[int, threading.Event] = {}
        self.written: dict[int, threading.Event] = {}
        self._lock = threading.Lock()

    def gate(self, index: int) -> None:
        self.entered[index] = threading.Event()
        self.release[index] = threading.Event()
        self.written[index] = threading.Event()

    def __call__(
        self, session_id: str, *_a: Any, output_path: Any = None, **_k: Any
    ) -> dict[str, Any]:
        out = Path(output_path) if output_path else settings.output_dir / f"{session_id}_mix.wav"
        with self._lock:
            index = len(self.calls)
            self.calls.append(str(out))
        if index in self.release:
            self.entered[index].set()
            assert self.release[index].wait(_WAIT), "the test never released the mix"
        out.write_bytes(f"MIX-{index}".encode())
        if index in self.written:
            self.written[index].set()
        return {
            "mix_path": str(out),
            "analysis": {},
            "tag": f"MIX-{index}",
            "versions": {"principal": {"path": str(out), "trim_db": 0.0}},
        }


def _eventually(check: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + _WAIT
    while not check():
        assert time.monotonic() < deadline, what
        time.sleep(0.01)


# ── 1. two overlapping sync masters (R4-2) ──────────────────────────────


class TestOverlappingSyncMasters:
    def test_the_stale_render_finishing_last_keeps_the_published_bytes(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        dsp.gate(0)

        pool, older = _in_background(lambda: _process(sid))
        _wait(dsp.entered[0])
        newer = _process(sid)  # RENDER-1, published while RENDER-0 still runs
        assert newer.status_code == 200, newer.text
        dsp.release[0].set()  # RENDER-0 is written now, after the publication
        late = older.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        assert Path(session.mastered_path).read_bytes() == b"RENDER-1"
        assert _uploaded(r2, session.master_r2_key) == b"RENDER-1"
        assert _parts() == []


# ── 2. a stale sync render vs a pre-built / pre-render copy (R4-4) ──────


class TestStaleRenderVersusCachedCopy:
    @pytest.mark.parametrize("cache", ["prebuilt", "prerender"])
    def test_the_copy_keeps_its_bytes_in_the_entry_and_the_active_master(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2, cache: str
    ) -> None:
        sid = _register(tmp_path)
        cached = _wav_bytes()
        if cache == "prebuilt":
            (settings.prebuilt_dir / "mi_tema_fuego.wav").write_bytes(cached)
        else:
            prerendered = settings.output_dir / f"{sid}_fuego_prerender.wav"
            prerendered.write_bytes(cached)
            mastering_mod._prerender_cache[sid] = {
                "fuego": {"status": "completed", "output_path": str(prerendered.resolve())}
            }
        dsp.gate(0)

        pool, stale = _in_background(lambda: _process(sid))
        _wait(dsp.entered[0])
        copied = _process(sid, "fuego")  # no DSP: the cached copy is published
        assert copied.status_code == 200, copied.text
        dsp.release[0].set()
        late = stale.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        session = sessions[sid]
        entry = session.preset_masters["fuego"]
        assert Path(session.mastered_path).read_bytes() == cached
        assert Path(entry.output_path).read_bytes() == cached
        assert _uploaded(r2, session.master_r2_key) == cached
        assert _uploaded(r2, entry.r2_key) == cached
        assert len(dsp.calls) == 1, "the copy must not run the engine"
        assert _parts() == []


# ── 3. two overlapping mixes ─────────────────────────────────────────────


class TestOverlappingMixes:
    def test_a_stale_sync_mix_never_overwrites_the_published_mix(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        mix = GatedMix()
        mix.gate(0)
        monkeypatch.setattr(mix_api, "build_mix", mix)

        pool, stale = _in_background(lambda: client.post(f"/api/session/{sid}/mix"))
        _wait(mix.entered[0])
        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        newer = client.post(f"/api/session/{sid}/mix")
        assert newer.status_code == 200, newer.text
        assert newer.content == b"MIX-1"
        mix.release[0].set()
        late = stale.result(timeout=_WAIT)
        pool.shutdown()

        # The stale request still answers with the mix it rendered.
        assert late.status_code == 200, late.text
        assert late.content == b"MIX-0"
        session = sessions[sid]
        final = (settings.output_dir / f"{sid}_mix.wav").resolve()
        assert session.mix_path == str(final)
        assert final.read_bytes() == b"MIX-1"
        assert _uploaded(r2, session.mix_r2_key) == b"MIX-1"
        assert session.mix_analysis["versions"]["principal"]["path"] == str(final)
        assert _parts() == []

    def test_a_stale_mix_job_never_overwrites_the_published_mix(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2
    ) -> None:
        store = InMemoryJobStore()
        monkeypatch.setattr(job_store_mod, "_store", store)
        sid = _register(tmp_path)
        mix = GatedMix()
        mix.gate(0)
        monkeypatch.setattr(mix_jobs, "build_mix", mix)
        options = mix_jobs.MixJobOptions()

        stale = mix_jobs.submit_mix_job(sid, options, original_path="unused")
        runner = threading.Thread(target=mix_jobs.run_mix_job, args=(stale.job_id, sid, options))
        runner.start()
        _wait(mix.entered[0])
        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        newer = mix_jobs.submit_mix_job(sid, options, original_path="unused")
        mix_jobs.run_mix_job(newer.job_id, sid, options)
        mix.release[0].set()
        runner.join(_WAIT)

        session = sessions[sid]
        final = (settings.output_dir / f"{sid}_mix.wav").resolve()
        assert session.mix_status == "completed"
        assert session.mix_path == str(final)
        assert final.read_bytes() == b"MIX-1"
        assert _uploaded(r2, session.mix_r2_key) == b"MIX-1"
        stale_keys = [e["key"] for e in _ledger("stale_fence")]
        assert len(stale_keys) == 1 and _uploaded(r2, stale_keys[0]) == b"MIX-0"
        assert store.get(stale.job_id).status is JobStatus.COMPLETED
        published = store.get(newer.job_id).result["analysis"]["versions"]["principal"]
        assert published["path"] == str(final)
        assert _parts() == []


# ── 4. album track, preset render, pre-render: temp then promote ────────


class TestHappyPathsRenderToATempFile:
    def test_a_preset_render_writes_a_temp_file_and_publishes_the_final_one(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)

        resp = _process(sid, "fuego")

        assert resp.status_code == 200, resp.text
        session = sessions[sid]
        final = (settings.output_dir / f"{sid}_fuego_mastered.wav").resolve()
        entry = session.preset_masters["fuego"]
        assert ".part" in Path(dsp.calls[0]).name
        assert Path(dsp.calls[0]).parent == final.parent
        assert entry.output_path == str(final) == session.mastered_path
        assert final.read_bytes() == b"RENDER-0"
        assert _uploaded(r2, session.master_r2_key) == b"RENDER-0"
        assert _parts() == []

    def test_an_album_track_writes_a_temp_file_and_publishes_the_final_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        written: list[Path] = []

        def _album(output_path: Any = None, **_k: Any) -> dict[str, Any]:
            out = Path(output_path)
            written.append(out)
            out.write_bytes(b"ALBUM")
            return {"output_path": str(out.resolve()), "integrated_lufs": -14.0, "lra": 6.0}

        monkeypatch.setattr(batch_mod, "_measure_input_lra", lambda _s: 6.0)
        monkeypatch.setattr(batch_mod, "process_audio", _album)

        resp = client.post("/api/album/process", json={"session_ids": [sid]})

        assert resp.status_code == 200, resp.text
        session = sessions[sid]
        final = (settings.output_dir / f"{sid}_album_mastered.wav").resolve()
        assert ".part" in written[0].name and written[0].parent == final.parent
        assert session.mastered_path == str(final)
        assert final.read_bytes() == b"ALBUM"
        assert _uploaded(r2, session.master_r2_key) == b"ALBUM"
        assert _parts() == []

    def test_a_prerender_writes_a_temp_file_and_publishes_the_final_one(
        self, tmp_path: Path, dsp: GatedDsp
    ) -> None:
        sid = _register(tmp_path)
        mastering_mod._prerender_cache[sid] = {
            "fuego": {"status": "pending", "progress": 0.0, "output_path": None}
        }

        mastering_mod._prerender_single_preset(
            sid, "fuego", sessions[sid].original_path, _analysis()
        )

        entry = mastering_mod._prerender_cache[sid]["fuego"]
        final = (settings.output_dir / f"{sid}_fuego_prerender.wav").resolve()
        assert entry["status"] == "completed"
        assert ".part" in Path(dsp.calls[0]).name
        assert entry["output_path"] == str(final)
        assert final.read_bytes() == b"RENDER-0"
        assert _parts() == []


class TestPresetFlightJoinedAfterAReset:
    def test_the_request_that_owns_the_session_promotes_the_fenced_job_render(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        """The job's own fence (pre-reset) rejects its render; a request that
        joined the flight after the reset still owns the session, so it
        renames the temp file and publishes it."""
        sid = _register(tmp_path)
        dsp.gate(0)

        pool, first = _in_background(lambda: _process(sid, "fuego"))
        _wait(dsp.entered[0])
        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        joiner_pool, joiner = _in_background(lambda: _process(sid, "fuego"))
        deadline = time.monotonic() + _WAIT
        while sum(mastering_mod._flight_waiters.values()) < 2:
            assert time.monotonic() < deadline, "the second request never joined"
            time.sleep(0.01)
        dsp.release[0].set()
        assert first.result(timeout=_WAIT).status_code == 200
        assert joiner.result(timeout=_WAIT).status_code == 200
        pool.shutdown()
        joiner_pool.shutdown()

        session = sessions[sid]
        final = (settings.output_dir / f"{sid}_fuego_mastered.wav").resolve()
        assert len(dsp.calls) == 1, "the joiner must not run a second render"
        assert session.mastered_path == str(final)
        assert session.preset_masters["fuego"].status == "completed"
        assert final.read_bytes() == b"RENDER-0"
        assert _uploaded(r2, session.master_r2_key) == b"RENDER-0"
        assert mastering_mod._flight_waiters == {}
        assert _parts() == []


# ── 5. a rejected render leaves no temporary file behind ────────────────


class TestRejectedRendersLeaveNoTempFile:
    @pytest.mark.parametrize("preset_id", [None, "fuego"])
    def test_a_master_rejected_by_a_reset(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2, preset_id: str | None
    ) -> None:
        sid = _register(tmp_path)
        dsp.gate(0)

        pool, job = _in_background(lambda: _process(sid, preset_id))
        _wait(dsp.entered[0])
        assert client.post(f"/api/session/{sid}/reset").status_code == 200
        dsp.release[0].set()
        late = job.result(timeout=_WAIT)
        pool.shutdown()

        assert late.status_code == 200, late.text
        assert sessions[sid].mastered_path is None
        assert r2.uploads == []
        assert ".part" in Path(dsp.calls[0]).name
        assert _parts() == []
        assert not list(settings.output_dir.glob("*_mastered.wav"))

    def test_a_rejected_temp_is_removed_even_when_the_engine_failed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sid = _register(tmp_path)

        def _half_written(output_path: Any = None, **_k: Any) -> dict[str, Any]:
            Path(output_path).write_bytes(b"HALF")
            raise RuntimeError("engine crashed mid-write")

        monkeypatch.setattr(mastering_mod, "process_audio", _half_written)

        resp = _process(sid)

        assert resp.status_code == 500, resp.text
        assert _parts() == []
        assert not (settings.output_dir / f"{sid}_mastered.wav").exists()


class TestRenderPathsHelper:
    def test_the_temp_target_is_unique_and_keeps_directory_and_suffix(
        self, tmp_path: Path
    ) -> None:
        final = tmp_path / "abc_mastered.wav"

        first = render_paths.RenderTarget.for_final(final)
        second = render_paths.RenderTarget.for_final(final)

        assert first.temp != second.temp
        assert first.temp.parent == final.parent
        assert first.temp.suffix == ".wav"
        assert first.temp.name.startswith("abc_mastered.") and ".part" in first.temp.name

    def test_promote_replaces_the_final_file_and_discard_is_best_effort(
        self, tmp_path: Path
    ) -> None:
        final = tmp_path / "abc_mastered.wav"
        final.write_bytes(b"OLD")
        target = render_paths.RenderTarget.for_final(final)
        target.temp.write_bytes(b"NEW")

        assert target.published_path(str(target.temp)) == final.resolve()
        target.promote()
        target.discard()  # nothing left to remove: no error

        assert final.read_bytes() == b"NEW"
        assert not target.temp.exists()


# ── Review of U3 (independent verifier) ──────────────────────────────────


def _with_completed_mix(sid: str) -> None:
    mix = settings.output_dir / f"{sid}_mix.wav"
    mix.write_bytes(_wav_bytes())
    sessions[sid].mix_path = str(mix.resolve())
    sessions[sid].mix_status = "completed"


class TestSupersededPresetJobKeepsTheActiveBytes:
    """Blocker 1: a preset job that lost the active generation must not
    rename over the preset file while that file IS the active master."""

    def test_a_superseded_mix_source_render_lands_beside_the_active_file(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        _with_completed_mix(sid)
        url = f"/api/session/{sid}/process?preset_id=fuego&source=mix"
        first = client.post(url, json={})  # RENDER-0 becomes the active master
        assert first.status_code == 200, first.text
        session = sessions[sid]
        active_path, active_key = session.mastered_path, session.master_r2_key
        assert Path(active_path).read_bytes() == b"RENDER-0"
        dsp.gate(1)

        pool, second = _in_background(lambda: client.post(url, json={}))
        _wait(dsp.entered[1])
        session_fencing.acquire(session)  # a newer master request takes over
        dsp.release[1].set()
        assert second.result(timeout=_WAIT).status_code == 200
        pool.shutdown()

        entry = session.preset_masters["fuego"]
        assert session.mastered_path == active_path
        assert Path(active_path).read_bytes() == b"RENDER-0", "the active bytes changed"
        assert session.master_r2_key == active_key
        assert _uploaded(r2, active_key) == b"RENDER-0"
        # The finished render still lands in its own entry, in its own file.
        assert entry.output_path != active_path
        assert Path(entry.output_path).read_bytes() == b"RENDER-1"
        assert _uploaded(r2, entry.r2_key) == b"RENDER-1"
        assert _parts() == []


class TestPrerenderHasItsOwnFile:
    """Blocker 2: the unfenced pre-render never renames over a file the
    session publishes."""

    def test_a_prerender_does_not_replace_the_active_preset_file(
        self, tmp_path: Path, dsp: GatedDsp
    ) -> None:
        sid = _register(tmp_path)
        assert _process(sid, "fuego").status_code == 200  # RENDER-0, active
        active_path = sessions[sid].mastered_path
        mastering_mod._prerender_cache[sid] = {
            "fuego": {"status": "pending", "progress": 0.0, "output_path": None}
        }

        mastering_mod._prerender_single_preset(
            sid, "fuego", sessions[sid].original_path, _analysis()
        )

        cached = mastering_mod._prerender_cache[sid]["fuego"]
        assert Path(active_path).read_bytes() == b"RENDER-0"
        assert cached["output_path"] != active_path
        assert Path(cached["output_path"]).read_bytes() == b"RENDER-1"


class TestOverlappingValidSyncMixes:
    """Blocker 3: the key stamped on the session names the bytes on disk."""

    def test_the_mix_key_names_the_published_bytes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        mix = GatedMix()
        monkeypatch.setattr(mix_api, "build_mix", mix)
        overlapped: list[int] = []

        def _second_mix_during_the_first_upload(_key: str) -> None:
            if not overlapped:
                overlapped.append(1)
                assert client.post(f"/api/session/{sid}/mix").status_code == 200

        r2.on_upload = _second_mix_during_the_first_upload

        assert client.post(f"/api/session/{sid}/mix").status_code == 200

        session = sessions[sid]
        on_disk = Path(session.mix_path).read_bytes()
        assert overlapped and len(mix.calls) == 2
        assert _uploaded(r2, session.mix_r2_key) == on_disk
        assert session.mix_analysis["tag"].encode() == on_disk
        loser = [key for key, _data in r2.uploads if key != session.mix_r2_key]
        assert [e["key"] for e in _ledger("mix_replaced")] == loser
        assert _parts() == []


class TestNoTempLeftWhenTheRequestIsGone:
    def test_a_fenced_preset_render_whose_waiters_were_all_cancelled(
        self, tmp_path: Path, dsp: GatedDsp
    ) -> None:
        """Blocker 4: nobody is left to promote or remove the temp file."""
        sid = _register(tmp_path)
        session = sessions[sid]
        dsp.gate(0)

        async def scenario() -> None:
            token = session_fencing.acquire(session)
            master_input = mastering_mod.MasterInput(
                source="original", input_path=str(session.original_path)
            )
            task = asyncio.create_task(
                mastering_mod._process_preset_on_demand(
                    session, sid, MasteringParameters(), "fuego", master_input,
                    _analysis(), token=token,
                )
            )
            await asyncio.to_thread(_wait, dsp.entered[0])
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            session_fencing.invalidate(sid)  # the job's own stamp is fenced off
            dsp.release[0].set()
            await asyncio.to_thread(
                _eventually, lambda: not demo_guard._flights, "the render never finished"
            )
            await asyncio.to_thread(
                _eventually, lambda: _parts() == [], "the temp file was left behind"
            )

        asyncio.run(scenario())

    def test_an_album_track_failing_after_the_render(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Blocker 5: an error between the render and the publication."""
        sid = _register(tmp_path)

        def _album(output_path: Any = None, **_k: Any) -> dict[str, Any]:
            Path(output_path).write_bytes(b"ALBUM")
            return {"output_path": str(Path(output_path).resolve()), "lra": 6.0}

        def _broken(_result: Any) -> Any:
            raise RuntimeError("metrics mapping failed")

        monkeypatch.setattr(batch_mod, "_measure_input_lra", lambda _s: 6.0)
        monkeypatch.setattr(batch_mod, "process_audio", _album)
        monkeypatch.setattr(batch_mod, "_master_result_from_engine", _broken)

        with pytest.raises(RuntimeError, match="metrics mapping failed"):
            client.post("/api/album/process", json={"session_ids": [sid]})

        assert _parts() == []

    def test_a_sync_mix_request_cancelled_while_the_mix_renders(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Blocker 5: the DSP writes its temp file after the request left."""
        sid = _register(tmp_path)
        mix = GatedMix()
        mix.gate(0)
        monkeypatch.setattr(mix_api, "build_mix", mix)

        async def scenario() -> None:
            task = asyncio.create_task(mix_api.mix_session(sid, sessions[sid], None, None))
            await asyncio.to_thread(_wait, mix.entered[0])
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            mix.release[0].set()
            await asyncio.to_thread(_wait, mix.written[0])
            await asyncio.to_thread(
                _eventually, lambda: _parts() == [], "the temp file was left behind"
            )

        asyncio.run(scenario())
