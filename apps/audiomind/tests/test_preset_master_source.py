"""Bloque 3B T10: ``PresetMasterEntry.source`` (``original | mix``).

The original-source and mix-source flights of one preset share the single
``session.preset_masters[preset_id]`` entry. The entry now records which
source its file is a master of, so:

* S1 -- sessions persisted before the field load as ``original``;
* S2 -- every publisher records the source of the master it publishes;
* S3 -- a reader serving a REQUESTED source never serves or reuses an entry
  of the other source (routes without a source parameter keep serving the
  entry, whatever its source, as they always did);
* S4 -- a late R2 upload stamps (or clears) the entry only while it still
  holds the publisher's source.

Isolation follows ``test_review4_fixes.py`` (two DSP slots, in-memory R2,
gated DSP fake that writes ``RENDER-<n>`` at the end).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import audiomind.api.mastering as mastering_mod
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import PresetMasterEntry, SessionData
from audiomind.services import demo_guard, session_fencing, storage
from audiomind.services.render_paths import RenderTarget
from tests.test_render_temp_paths import _uploaded, _with_completed_mix
from tests.test_session_fencing import (
    FakeR2,
    GatedDsp,
    _analysis,
    _register,
    _wav_bytes,
    client,
)

K_ORIGINAL = "scope/sid/u-orig/masters/fuego_mastered.wav"
K_MIX = "scope/sid/u-mix/masters/fuego_mastered.wav"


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


def _master(sid: str, source: str) -> Any:
    return client.post(
        f"/api/session/{sid}/process?preset_id=fuego&source={source}", json={}
    )


def _final(sid: str, source: str) -> Path:
    suffix = "_mix" if source == "mix" else ""
    return (settings.output_dir / f"{sid}_fuego{suffix}_mastered.wav").resolve()


def _mix_entry(sid: str, *, r2_key: str | None = K_MIX) -> PresetMasterEntry:
    mix = _final(sid, "mix")
    mix.write_bytes(b"MIX")
    entry = PresetMasterEntry(
        preset_id="fuego",
        output_path=str(mix),
        r2_key=r2_key,
        status="completed",
        progress=1.0,
        source="mix",
    )
    sessions[sid].preset_masters["fuego"] = entry
    return entry


# ── S1: persisted sessions load with a source ───────────────────────────


class TestPersistedSessions:
    def test_an_entry_saved_before_the_field_existed_loads_as_original(self) -> None:
        payload = {
            "session_id": "legacy",
            "preset_masters": {
                "fuego": {"preset_id": "fuego", "status": "completed", "r2_key": K_ORIGINAL}
            },
        }

        session = SessionData.model_validate(payload)

        assert session.preset_masters["fuego"].source == "original"
        assert session.preset_masters["fuego"].r2_key == K_ORIGINAL

    def test_a_mix_entry_survives_a_save_and_load(self) -> None:
        session = SessionData(session_id="roundtrip")
        session.preset_masters["fuego"] = PresetMasterEntry(preset_id="fuego", source="mix")

        loaded = SessionData.model_validate(session.model_dump(mode="json"))

        assert loaded.preset_masters["fuego"].source == "mix"


# ── S2: every publisher records its source ──────────────────────────────


class TestPublishersRecordTheirSource:
    @pytest.mark.parametrize("source", ["original", "mix"])
    def test_an_on_demand_render_records_its_source(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2, source: str
    ) -> None:
        sid = _register(tmp_path)
        _with_completed_mix(sid)

        resp = _master(sid, source)

        assert resp.status_code == 200, resp.text
        entry = sessions[sid].preset_masters["fuego"]
        assert entry.source == source
        assert entry.output_path == str(_final(sid, source))
        assert resp.json()["preset_masters"]["fuego"]["source"] == source
        assert _uploaded(r2, entry.r2_key) == b"RENDER-0"

    def _arrange_prebuilt(self, sid: str) -> None:
        (settings.prebuilt_dir / "mi_tema_fuego.wav").write_bytes(_wav_bytes())

    def _arrange_prerender(self, sid: str) -> None:
        prerendered = settings.output_dir / f"prerender_{sid}_fuego.wav"
        prerendered.write_bytes(_wav_bytes())
        mastering_mod._prerender_cache[sid] = {
            "fuego": {"status": "completed", "output_path": str(prerendered.resolve())}
        }

    @pytest.mark.parametrize("arrange", ["_arrange_prebuilt", "_arrange_prerender"])
    def test_a_cached_copy_over_a_mix_entry_records_original(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2, arrange: str
    ) -> None:
        sid = _register(tmp_path)
        _with_completed_mix(sid)
        _mix_entry(sid)
        getattr(self, arrange)(sid)

        resp = _master(sid, "original")

        assert resp.status_code == 200, resp.text
        assert dsp.calls == []
        entry = sessions[sid].preset_masters["fuego"]
        assert entry.source == "original"
        assert entry.r2_key == sessions[sid].master_r2_key
        assert _uploaded(r2, entry.r2_key) == _wav_bytes()

    def test_a_refilled_entry_takes_the_source_of_its_render(self, tmp_path: Path) -> None:
        sid = _register(tmp_path)
        session = sessions[sid]
        shared = settings.output_dir / f"{sid}_fuego_shared.wav"
        shared.write_bytes(b"MIX")
        session.preset_masters["fuego"] = PresetMasterEntry(
            preset_id="fuego", output_path=str(shared), status="completed", source="original"
        )
        render = mastering_mod._PresetRender(
            output_path=str(shared),
            master_result=mastering_mod.MasterResultMetrics(),
            validation=None,
            mastering_report=mastering_mod.MasteringReport(),
            params=mastering_mod.MasteringParameters(),
            target=RenderTarget.for_final(shared),
            promoted=True,
            source="mix",
        )

        published = mastering_mod._publish_preset_render(
            session, "fuego", render, session_fencing.acquire(session)
        )

        assert published
        assert session.preset_masters["fuego"].source == "mix"
        assert session.mastered_path == str(shared)


# ── S3: readers never serve the other source ────────────────────────────


class TestReadersHonourTheRequestedSource:
    def test_an_original_request_never_reuses_a_completed_mix_entry(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        _with_completed_mix(sid)
        assert _master(sid, "mix").status_code == 200  # RENDER-0, a mix master

        resp = _master(sid, "original")

        assert resp.status_code == 200, resp.text
        assert len(dsp.calls) == 2, "the original request was served the mix master"
        session = sessions[sid]
        entry = session.preset_masters["fuego"]
        assert entry.source == "original"
        assert entry.output_path == str(_final(sid, "original"))
        assert Path(session.mastered_path).read_bytes() == b"RENDER-1"
        assert _uploaded(r2, session.master_r2_key) == b"RENDER-1"

    def test_an_original_request_still_reuses_a_completed_original_entry(
        self, tmp_path: Path, dsp: GatedDsp
    ) -> None:
        sid = _register(tmp_path)
        assert _master(sid, "original").status_code == 200

        resp = _master(sid, "original")

        assert resp.status_code == 200, resp.text
        assert len(dsp.calls) == 1
        assert sessions[sid].preset_masters["fuego"].source == "original"

    def test_a_mix_render_never_inherits_the_original_key(
        self, tmp_path: Path, dsp: GatedDsp, r2: FakeR2
    ) -> None:
        sid = _register(tmp_path)
        _with_completed_mix(sid)
        assert _master(sid, "original").status_code == 200
        original_key = sessions[sid].preset_masters["fuego"].r2_key
        assert original_key
        seen: list[tuple[str, str | None]] = []

        def _entry_while_the_mix_uploads(_key: str) -> None:
            entry = sessions[sid].preset_masters["fuego"]
            seen.append((entry.source, entry.r2_key))

        r2.on_upload = _entry_while_the_mix_uploads

        resp = _master(sid, "mix")

        assert resp.status_code == 200, resp.text
        assert seen and seen[0][0] == "mix"
        assert seen[0][1] != original_key, (
            "the mix entry named the original's key: a re-hydration would serve "
            "the original master as the mix master"
        )
        entry = sessions[sid].preset_masters["fuego"]
        assert entry.source == "mix"
        assert _uploaded(r2, entry.r2_key) == b"RENDER-1"

    def test_rehydrating_a_mix_entry_never_overwrites_the_hydrated_original(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sid = _register(tmp_path)
        session = sessions[sid]
        hydrated_original = mastering_mod._master_hydration_target(session, "fuego")
        hydrated_original.write_bytes(b"ORIGINAL")
        session.mastered_path = str(hydrated_original)
        session.master_r2_key = K_ORIGINAL
        entry = _mix_entry(sid)
        Path(entry.output_path).unlink()  # lost with the container
        downloads: dict[str, str] = {}

        def _download(key: str, local: str) -> str:
            downloads[key] = local
            Path(local).write_bytes(b"MIX" if key == K_MIX else b"ORIGINAL")
            return local

        monkeypatch.setattr(storage, "download_to", _download)

        mix = client.get(f"/api/session/{sid}/audio/mastered?preset_id=fuego")
        active = client.get(f"/api/session/{sid}/audio/mastered")

        assert mix.status_code == 200 and mix.content == b"MIX"
        assert active.status_code == 200 and active.content == b"ORIGINAL", (
            "the mix re-hydration overwrote the active original master"
        )
        assert Path(downloads[K_MIX]) != hydrated_original
        assert session.mastered_path == str(hydrated_original)
        assert session.preset_masters["fuego"].output_path == downloads[K_MIX]

    @pytest.mark.parametrize(
        "route", ["/audio/mastered?preset_id=fuego", "/download/wav?preset_id=fuego"]
    )
    def test_preset_routes_without_a_source_serve_the_entry_whatever_its_source(
        self, tmp_path: Path, dsp: GatedDsp, route: str
    ) -> None:
        sid = _register(tmp_path)
        _with_completed_mix(sid)

        assert _master(sid, "mix").status_code == 200
        served_mix = client.get(f"/api/session/{sid}{route}")
        assert _master(sid, "original").status_code == 200
        served_original = client.get(f"/api/session/{sid}{route}")

        assert served_mix.status_code == 200 and served_mix.content == b"RENDER-0"
        assert served_original.status_code == 200 and served_original.content == b"RENDER-1"


# ── S4: the R2 stamp follows the entry's source ─────────────────────────


class TestR2StampFollowsTheSource:
    @staticmethod
    def _entry_of_the_other_source_at_the_same_path(tmp_path: Path) -> tuple[SessionData, Path]:
        shared = tmp_path / "s_fuego_mastered_from_r2.wav"
        shared.write_bytes(b"MIX")
        session = SessionData(session_id="stamp-source", owner_id=DEV_USER_ID)
        session.preset_masters["fuego"] = PresetMasterEntry(
            preset_id="fuego",
            output_path=str(shared),
            r2_key=K_MIX,
            status="completed",
            source="mix",
        )
        return session, shared

    def test_a_late_upload_never_stamps_an_entry_of_the_other_source(
        self, tmp_path: Path
    ) -> None:
        session, shared = self._entry_of_the_other_source_at_the_same_path(tmp_path)
        sessions[session.session_id] = session
        try:
            key = asyncio.run(
                mastering_mod._persist_master_to_r2(
                    session,
                    shared,
                    preset_id="fuego",
                    token=session_fencing.snapshot(session),
                    entry_path=str(shared),
                    entry_source="original",
                )
            )
            assert key is not None
            assert session.preset_masters["fuego"].r2_key == K_MIX, (
                "the original upload stamped the mix entry"
            )
        finally:
            session_fencing.forget(session.session_id)

    def test_a_late_failed_upload_never_clears_an_entry_of_the_other_source(
        self, tmp_path: Path, r2: FakeR2
    ) -> None:
        session, shared = self._entry_of_the_other_source_at_the_same_path(tmp_path)
        sessions[session.session_id] = session
        r2.fail_upload = True
        try:
            key = asyncio.run(
                mastering_mod._persist_master_to_r2(
                    session,
                    shared,
                    preset_id="fuego",
                    token=session_fencing.snapshot(session),
                    entry_path=str(shared),
                    entry_source="original",
                )
            )
            assert key is None
            assert session.preset_masters["fuego"].r2_key == K_MIX, (
                "the failed original upload cleared the mix entry's key"
            )
        finally:
            session_fencing.forget(session.session_id)

    def test_an_upload_still_stamps_an_entry_of_its_own_source(self, tmp_path: Path) -> None:
        session, shared = self._entry_of_the_other_source_at_the_same_path(tmp_path)
        sessions[session.session_id] = session
        try:
            key = asyncio.run(
                mastering_mod._persist_master_to_r2(
                    session,
                    shared,
                    preset_id="fuego",
                    token=session_fencing.snapshot(session),
                    entry_path=str(shared),
                    entry_source="mix",
                )
            )
            assert key is not None
            assert session.preset_masters["fuego"].r2_key == key
        finally:
            session_fencing.forget(session.session_id)
