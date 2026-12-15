"""preview-30s T2: ``POST /session/{id}/preview/warm``.

The preset grid warms full-track masters in the background, one at a time,
in the order the studio asks (favourites first), so their 30 s slices can be
heard (S2, S5). Pinned here:

* the route is dark while ``AUDIOMIND_PREVIEW_30S`` is off;
* each requested preset gets a completed entry, in request order, and the
  ACTIVE master (what the user is listening to) never moves;
* the entry records the exact parameters it was rendered with (S4), and a
  later ``/process`` of that preset serves the SAME file with no new render,
  so the preview and the download are the same master;
* finished presets are skipped, unknown presets are refused, the demo
  duration guard applies, every warmed master is made durable in R2;
* a ``/process`` of the preset being warmed joins that render instead of
  starting a second one, and a reset stops the presets still queued.

Isolation follows ``test_preset_master_source.py`` (gated DSP fake, in-memory
R2).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import audiomind.api.mastering as mastering_mod
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import PresetMasterEntry, ProcessingStatus
from audiomind.services import demo_guard, storage
from tests.test_render_temp_paths import _uploaded
from tests.test_session_fencing import (
    _WAIT,
    FakeR2,
    GatedDsp,
    _analysis,
    _register,
    client,
)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    sessions.clear()
    mastering_mod._prerender_cache.clear()
    demo_guard.clear_flights()
    monkeypatch.setattr(settings, "preview_30s", True)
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


def _warm(sid: str, *items: tuple[str, dict[str, Any]]) -> Any:
    body = {"items": [{"preset_id": pid, "params": params} for pid, params in items]}
    return client.post(f"/api/session/{sid}/preview/warm", json=body)


def _in_thread(call: Any) -> tuple[threading.Thread, list[Any]]:
    out: list[Any] = []
    thread = threading.Thread(target=lambda: out.append(call()))
    thread.start()
    return thread, out


def test_warm_is_dark_while_the_flag_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dsp: GatedDsp
) -> None:
    monkeypatch.setattr(settings, "preview_30s", False)
    sid = _register(tmp_path)

    res = _warm(sid, ("fuego", {}))

    assert res.status_code == 404
    assert dsp.calls == []


def test_warm_renders_each_preset_in_order_without_moving_the_active_master(
    tmp_path: Path, dsp: GatedDsp
) -> None:
    sid = _register(tmp_path)

    res = _warm(sid, ("cinta", {}), ("fuego", {}))

    assert res.status_code == 202
    assert res.json() == {"queued": ["cinta", "fuego"], "ready": []}
    assert [Path(p).name.split("_")[1] for p in dsp.calls] == ["cinta", "fuego"]
    session = sessions[sid]
    for preset_id in ("cinta", "fuego"):
        entry = session.preset_masters[preset_id]
        assert entry.status == "completed"
        assert entry.progress == 1.0
        assert Path(entry.output_path or "").exists()
    assert session.mastered_path is None
    assert session.master_result is None
    assert session.status == ProcessingStatus.UPLOADED


def test_the_entry_records_the_parameters_it_was_rendered_with(
    tmp_path: Path, dsp: GatedDsp
) -> None:
    sid = _register(tmp_path)

    _warm(sid, ("fuego", {"target_lufs_db": -11.0, "limiter_ceiling_db": -0.8}))

    params = sessions[sid].preset_masters["fuego"].params
    assert params is not None
    assert params.target_lufs_db == -11.0
    assert params.limiter_ceiling_db == -0.8


def test_processing_a_warmed_preset_serves_the_same_master(
    tmp_path: Path, dsp: GatedDsp
) -> None:
    sid = _register(tmp_path)
    _warm(sid, ("fuego", {}))
    warmed = sessions[sid].preset_masters["fuego"].output_path

    res = client.post(f"/api/session/{sid}/process?preset_id=fuego", json={})

    assert res.status_code == 200
    assert len(dsp.calls) == 1
    assert sessions[sid].mastered_path == warmed


def test_finished_presets_are_skipped(tmp_path: Path, dsp: GatedDsp) -> None:
    sid = _register(tmp_path)
    done = settings.output_dir / f"{sid}_cinta_mastered.wav"
    done.write_bytes(b"DONE")
    sessions[sid].preset_masters["cinta"] = PresetMasterEntry(
        preset_id="cinta", output_path=str(done.resolve()), status="completed", progress=1.0
    )

    res = _warm(sid, ("cinta", {}), ("fuego", {}))

    assert res.json() == {"queued": ["fuego"], "ready": ["cinta"]}
    assert len(dsp.calls) == 1


def test_an_unknown_preset_is_refused_and_nothing_renders(
    tmp_path: Path, dsp: GatedDsp
) -> None:
    sid = _register(tmp_path)

    res = _warm(sid, ("fuego", {}), ("no-such-preset", {}))

    assert res.status_code == 422
    assert dsp.calls == []


def test_the_demo_duration_guard_applies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dsp: GatedDsp
) -> None:
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.1)
    sid = _register(tmp_path)

    res = _warm(sid, ("fuego", {}))

    assert res.status_code == 422
    assert dsp.calls == []


def test_warm_waits_until_the_analysis_is_done(tmp_path: Path, dsp: GatedDsp) -> None:
    # A master rendered without the analysis would be served by /process
    # forever after (CASE 2), so the warm-up refuses until it exists.
    sid = _register(tmp_path)
    sessions[sid].status = ProcessingStatus.ANALYZING

    res = _warm(sid, ("fuego", {}))

    assert res.status_code == 409
    assert dsp.calls == []
    assert "fuego" not in sessions[sid].preset_masters


def test_every_warmed_master_is_made_durable(
    tmp_path: Path, dsp: GatedDsp, r2: FakeR2
) -> None:
    sid = _register(tmp_path)

    _warm(sid, ("cinta", {}), ("fuego", {}))

    entries = sessions[sid].preset_masters
    assert _uploaded(r2, entries["cinta"].r2_key) == b"RENDER-0"
    assert _uploaded(r2, entries["fuego"].r2_key) == b"RENDER-1"
    assert sessions[sid].master_r2_key is None


def test_processing_the_preset_being_warmed_joins_its_render(
    tmp_path: Path, dsp: GatedDsp
) -> None:
    sid = _register(tmp_path)
    dsp.gate(0)
    warm, warm_out = _in_thread(lambda: _warm(sid, ("fuego", {})))
    assert dsp.entered[0].wait(_WAIT)

    process, process_out = _in_thread(
        lambda: client.post(f"/api/session/{sid}/process?preset_id=fuego", json={})
    )
    dsp.release[0].set()
    warm.join(_WAIT)
    process.join(_WAIT)

    assert warm_out[0].status_code == 202
    assert process_out[0].status_code == 200
    assert len(dsp.calls) == 1
    assert sessions[sid].mastered_path == sessions[sid].preset_masters["fuego"].output_path


def test_a_reset_stops_the_presets_still_queued(tmp_path: Path, dsp: GatedDsp) -> None:
    sid = _register(tmp_path)
    dsp.gate(0)
    warm, _ = _in_thread(lambda: _warm(sid, ("cinta", {}), ("fuego", {})))
    assert dsp.entered[0].wait(_WAIT)

    assert client.post(f"/api/session/{sid}/reset").status_code == 200
    dsp.release[0].set()
    warm.join(_WAIT)

    assert len(dsp.calls) == 1
    assert "fuego" not in sessions[sid].preset_masters
