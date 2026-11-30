"""Phase D — album/EP batch mastering tests (P1-2).

Covers the new batch surface:

  1. ``negotiate_targets`` unit coverage (pure, tmp-free): median-relative
     slope math, clamping, None-LRA handling, default base, empty input —
     the identify-neutrality contract (same LRA everywhere → identical
     targets) included.
  2. ``POST /api/album/negotiate`` — measurement-only route: two real
     WAVs with genuinely different LRA negotiate targets in the expected
     direction; guards (empty / unknown session / missing file) fail fast;
     a corrupt track keeps the album alive with base target.
  3. ``POST /api/album/process`` — stubbed ``process_audio`` (the lazy
     slot in ``audiomind.api.batch``): happy path mutates the sessions
     like the single-track process endpoint; a failing track is marked in
     the report while the album completes; guards fail fast.

Route fixtures mirror ``test_reference_external.py`` (fresh store, real
WAV fixtures via ``soundfile``, stubbed DSP — no network).
"""
import io
import sys
import threading
import zipfile

sys.path.insert(0, "src")

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.processing.album import (
    ALBUM_LRA_SLOPE_DB_PER_LU,
    ALBUM_MAX_RELATIVE_OFFSET_DB,
    DEFAULT_ALBUM_TARGET_LUFS_DB,
    negotiate_targets,
)

# Album mutations are authenticated after Phase 1; this module tests DSP and
# durability, not guest policy, so it carries a verified dev identity.
client = TestClient(app, headers={"Authorization": "Bearer phase1-test"})

SR = 44100


@pytest.fixture(autouse=True)
def _fresh_store(monkeypatch):
    sessions.clear()
    # Force development mode so require_license allows all requests
    monkeypatch.setattr(settings, "license_key", "")
    import audiomind.api.batch as batch_mod

    batch_mod._ALBUMS.clear()
    yield
    sessions.clear()
    batch_mod._ALBUMS.clear()


# ── Synthetic fixtures ─────────────────────────────────────────────────


def _write_wav(path, samples, sr=SR, subtype="FLOAT") -> None:
    """Write samples (1D mono or (channels, samples)) as a WAV."""
    x = np.asarray(samples)
    blocks = x.T if x.ndim == 2 else x
    sf.write(str(path), blocks, sr, subtype=subtype)


def _dynamic_program() -> np.ndarray:
    """Wide dynamics: 16 alternating 0.5 s loud/quiet blocks (~17 LU).

    Loud blocks carry a 220 Hz sine + noise at 0.3, quiet blocks at 0.04.
    The ~18 dB contrast over 8 s produces an LRA clearly above the dense
    program's, so the negotiation offsets point in opposite directions.
    """
    rng = np.random.default_rng(11)
    n = SR * 8
    t = np.arange(n) / SR
    x = np.zeros(n)
    for i in range(16):
        s, e = i * SR // 2, (i + 1) * SR // 2
        amp = 0.30 if i % 2 == 0 else 0.04
        x[s:e] = amp * (
            np.sin(2 * np.pi * 220 * t[s:e]) + 0.6 * rng.standard_normal(e - s)
        )
    return np.stack([x, x])


def _dense_program() -> np.ndarray:
    """Dense/steady: loud noise with a slow ~2 dB swell (~5 LU)."""
    rng = np.random.default_rng(5)
    n = SR * 8
    t = np.arange(n) / SR
    mod = 0.75 + 0.25 * np.sin(2 * np.pi * 0.5 * t)
    x = 0.25 * mod * rng.standard_normal(n)
    return np.stack([x, x])


def _raw_clicks_program(seconds: float = 6.0) -> np.ndarray:
    """Raw, unmixed material: sparse full-scale clicks over silence.

    Crest factor lands far above the 16 dB raw anchor, so ``build_verdict``
    routes it to ``mix_then_master`` deterministically.
    """
    n = SR * int(seconds)
    x = np.zeros(n)
    x[:: SR // 2] = 1.0
    return np.stack([x, x])


def _make_session(samples) -> str:
    """Create a session whose original file is a REAL WAV (measurable)."""
    resp = client.post("/api/session/new", json={})
    assert resp.status_code == 200
    session_id = resp.json()["session_id"]
    session = sessions[session_id]
    original = settings.upload_dir / f"{session_id}_orig.wav"
    _write_wav(original, samples)
    session.original_path = str(original.resolve())
    return session_id


def _stub_process_album(monkeypatch, captured=None, failing_session_id=None):
    """Stub the DSP pipeline; optionally capture call kwargs or fail one track.

    The fake lands on ``integrated_lufs = params.target_lufs_db + 0.4``
    (inside the ±1.5 dB tolerance) so per-track ``within_tolerance`` is
    exercised meaningfully against the negotiated target.
    """
    import audiomind.api.batch as batch_mod

    calls = {"n": 0}

    def _fake(input_path, output_path, params, **kwargs):
        calls["n"] += 1
        if captured is not None:
            captured["params"] = captured.get("params", []) + [params]
            captured["inputs"] = captured.get("inputs", []) + [str(input_path)]
            captured["output_paths"] = captured.get("output_paths", []) + [
                str(Path(output_path).name)
            ]
        if failing_session_id and Path(output_path).name.startswith(
            failing_session_id
        ):
            raise RuntimeError("boom: simulated track failure")
        target = params.target_lufs_db if params.target_lufs_db is not None else -14.0
        return {
            "output_path": str(Path(output_path).resolve()),
            "integrated_lufs": target + 0.4,
            "true_peak_db": -1.2,
            "crest_factor_db": 8.5,
            "lra": 7.0,
            "warnings": [],
        }

    monkeypatch.setattr(batch_mod, "process_audio", _fake)
    return calls


# ── negotiate_targets unit tests (pure, tmp-free) ───────────────────────


class TestNegotiateTargets:
    def test_all_equal_lra_gives_identical_base_targets(self):
        """Identify-neutrality: no dynamics spread → no relative offset."""
        targets = negotiate_targets([8.0, 8.0, 8.0], base_lufs_db=-14.0)
        assert targets == [-14.0, -14.0, -14.0]

    def test_above_median_gains_higher_target_than_below(self):
        """Slope math: median 9, track 12 → offset +0.75 → base + 0.8."""
        targets = negotiate_targets([9.0, 9.0, 12.0], base_lufs_db=-14.0)
        assert targets[0] == -14.0  # the median track keeps the base
        assert targets[1] == -14.0
        assert (12.0 - 9.0) * ALBUM_LRA_SLOPE_DB_PER_LU == pytest.approx(0.75)
        assert targets[2] == pytest.approx(-13.2)  # round(-13.25, 1)
        assert targets[2] - targets[0] == pytest.approx(0.8)
        assert targets[2] > targets[0]

    def test_offset_clamps_to_max_relative_offset(self):
        """LRA 20 vs median 9 → +2.75 unclamped, exactly +2.0 clamped."""
        targets = negotiate_targets([9.0, 9.0, 20.0], base_lufs_db=-14.0)
        assert targets[2] == pytest.approx(-14.0 + ALBUM_MAX_RELATIVE_OFFSET_DB)
        assert targets[2] != pytest.approx(-11.25)  # would be the unclamped 2.75

        low = negotiate_targets([9.0, 9.0, 0.0], base_lufs_db=-14.0)
        assert low[2] == pytest.approx(-14.0 - ALBUM_MAX_RELATIVE_OFFSET_DB)

    def test_none_lra_keeps_base_unchanged(self):
        targets = negotiate_targets([None, 5.0, 13.0], base_lufs_db=-14.0)
        assert targets[0] == -14.0
        assert targets[1] == pytest.approx(-15.0)  # (5-9)*0.25 = -1.0
        assert targets[2] == pytest.approx(-13.0)  # (13-9)*0.25 = +1.0

    def test_base_none_uses_default_album_target(self):
        targets = negotiate_targets([1.0, 9.0])
        assert targets[0] == pytest.approx(-15.0)
        assert targets[1] == pytest.approx(-13.0)
        # Proves the default base is DEFAULT_ALBUM_TARGET_LUFS_DB (-14.0)
        assert DEFAULT_ALBUM_TARGET_LUFS_DB == -14.0
        assert targets[0] == DEFAULT_ALBUM_TARGET_LUFS_DB - 1.0

    def test_empty_input_returns_empty(self):
        assert negotiate_targets([]) == []

    def test_all_none_lra_returns_all_base(self):
        assert negotiate_targets([None, None], base_lufs_db=-12.5) == [-12.5, -12.5]

    def test_targets_rounded_to_one_decimal(self):
        targets = negotiate_targets([5.0, 9.0, 12.05], base_lufs_db=-14.0)
        for t in targets:
            assert t == pytest.approx(round(t, 1))


# ── Route tests: POST /api/album/negotiate ──────────────────────────────


class TestNegotiateAlbumTargets:
    def test_two_tracks_negotiate_in_expected_direction(self):
        dyn_id = _make_session(_dynamic_program())
        dense_id = _make_session(_dense_program())

        resp = client.post(
            "/api/album/negotiate",
            json={"session_ids": [dyn_id, dense_id]},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["target_base_lufs_db"] == DEFAULT_ALBUM_TARGET_LUFS_DB
        dyn, dense = data["tracks"][0], data["tracks"][1]
        assert dyn["session_id"] == dyn_id
        assert dense["session_id"] == dense_id

        # Real measurement: the dynamic program has the bigger LRA.
        assert dyn["input_lra_lu"] is not None
        assert dense["input_lra_lu"] is not None
        assert dyn["input_lra_lu"] > dense["input_lra_lu"]
        assert data["lra_median_lu"] == pytest.approx(
            (dyn["input_lra_lu"] + dense["input_lra_lu"]) / 2, abs=0.01
        )

        # Negotiation direction: MORE dynamics → HIGHER target.
        base = data["target_base_lufs_db"]
        assert (
            dyn["negotiated_target_lufs_db"]
            > base
            > dense["negotiated_target_lufs_db"]
        )
        for track in (dyn, dense):
            target = track["negotiated_target_lufs_db"]
            offset = track["offset_db"]
            assert offset == pytest.approx(target - base, abs=0.01)
            assert abs(offset) <= ALBUM_MAX_RELATIVE_OFFSET_DB + 1e-9
            assert target == round(target, 1)  # one-decimal targets
        # Sessions created programmatically carry no analysis, so the
        # negotiation MEASURES the original: the metrics are reported (S3).
        assert dyn["input_lufs_db"] is not None
        assert dyn["input_true_peak_dbtp"] is not None
        assert dyn["original_filename"] is None

    def test_empty_session_ids_returns_400(self):
        resp = client.post("/api/album/negotiate", json={"session_ids": []})
        assert resp.status_code == 400
        assert "session_ids" in resp.json()["detail"]

    def test_unknown_session_returns_404(self):
        resp = client.post(
            "/api/album/negotiate", json={"session_ids": ["nope-123"]}
        )
        assert resp.status_code == 404
        assert "nope-123" in resp.json()["detail"]

    def test_missing_file_returns_400(self):
        session_id = _make_session(_dense_program())
        sessions[session_id].original_path = str(
            settings.upload_dir / "does-not-exist.wav"
        )
        resp = client.post(
            "/api/album/negotiate", json={"session_ids": [session_id]}
        )
        assert resp.status_code == 400
        assert "audio file" in resp.json()["detail"]

    def test_undecodable_track_keeps_album_alive(self):
        good_id = _make_session(_dynamic_program())
        bad_id = _make_session(_dense_program())
        # Replace the bad session's file with garbage that EXISTS on disk
        # (passes the guard; fails in the librosa load).
        bad_path = settings.upload_dir / f"{bad_id}_orig.wav"
        bad_path.write_bytes(b"this is not audio")
        sessions[bad_id].original_path = str(bad_path.resolve())

        resp = client.post(
            "/api/album/negotiate",
            json={"session_ids": [good_id, bad_id]},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        good, bad = data["tracks"][0], data["tracks"][1]
        assert good["input_lra_lu"] is not None
        # Unmeasurable track: base target, null metrics, album alive.
        assert bad["input_lra_lu"] is None
        assert bad["negotiated_target_lufs_db"] == data["target_base_lufs_db"]
        assert bad["offset_db"] == 0.0


class TestNegotiateVerdict:
    """S3 — the negotiation also decides mix-vs-master per track."""

    def test_raw_track_needs_mix_and_dense_track_needs_master(self):
        raw_id = _make_session(_raw_clicks_program())
        dense_id = _make_session(_dense_program())

        resp = client.post(
            "/api/album/negotiate",
            json={"session_ids": [raw_id, dense_id]},
        )
        assert resp.status_code == 200, resp.text
        raw, dense = resp.json()["tracks"]

        assert raw["needs_mix"] is True
        assert raw["recommended_path"] == "mix_then_master"
        assert raw["reasoning_key"] == "raw_mix_detected"
        assert raw["confidence"] is not None and raw["confidence"] > 0.5
        assert raw["input_true_peak_dbtp"] is not None

        assert dense["needs_mix"] is False
        assert dense["recommended_path"] == "master_only"

    def test_verdict_matches_build_verdict_on_the_measured_analysis(self):
        sid = _make_session(_raw_clicks_program())

        resp = client.post(
            "/api/album/negotiate", json={"session_ids": [sid]}
        )
        assert resp.status_code == 200, resp.text
        track = resp.json()["tracks"][0]

        from audiomind.analysis.analyzer import analyze_audio
        from audiomind.analysis.verdict import build_verdict

        analysis = analyze_audio(sessions[sid].original_path)
        expected = build_verdict(analysis, analysis.band_energies_db)

        assert track["needs_mix"] is expected.needs_mix
        assert track["recommended_path"] == expected.recommended_path
        assert track["reasoning_key"] == expected.reasoning_key
        assert track["confidence"] == pytest.approx(expected.confidence)
        assert track["input_lufs_db"] == pytest.approx(
            analysis.integrated_lufs, abs=0.1
        )

    def test_undecodable_track_has_null_verdict_and_album_alive(self):
        good_id = _make_session(_dense_program())
        bad_id = _make_session(_dense_program())
        bad_path = settings.upload_dir / f"{bad_id}_orig.wav"
        bad_path.write_bytes(b"this is not audio")
        sessions[bad_id].original_path = str(bad_path.resolve())

        resp = client.post(
            "/api/album/negotiate",
            json={"session_ids": [good_id, bad_id]},
        )
        assert resp.status_code == 200, resp.text
        good, bad = resp.json()["tracks"]
        assert good["needs_mix"] is not None
        assert bad["needs_mix"] is None
        assert bad["recommended_path"] is None
        assert bad["confidence"] is None


# ── Route tests: POST /api/album/process ────────────────────────────────
class TestProcessAlbum:
    def test_happy_path_mutates_sessions_and_reports_tolerance(self, monkeypatch, tmp_path):
        dyn_id = _make_session(_dynamic_program())
        dense_id = _make_session(_dense_program())
        captured = {}
        calls = _stub_process_album(monkeypatch, captured)

        resp = client.post(
            "/api/album/process",
            json={"session_ids": [dyn_id, dense_id]},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert calls["n"] == 2

        for sid, track in zip([dyn_id, dense_id], data["tracks"], strict=True):
            assert track["session_id"] == sid
            target = track["negotiated_target_lufs_db"]
            assert target is not None
            session = sessions[sid]
            # Session mutation mirrors POST /api/session/{id}/process.
            assert session.mastered_path is not None
            assert session.mastered_path.endswith(f"{sid}_album_mastered.wav")
            assert session.parameters.target_lufs_db == pytest.approx(target)
            assert session.master_result is not None
            assert session.mastering_report is not None
            assert session.status.value == "completed"
            assert session.error is None
            # Per-track metrics reflect the stub vs the negotiated target.
            assert track["output_lufs_db"] == pytest.approx(target + 0.4)
            assert track["lufs_deviation_db"] == pytest.approx(0.4)
            assert track["within_tolerance"] is True
            assert track["output_lra_lu"] == 7.0
            assert track["output_crest_db"] == 8.5
            assert track["output_true_peak_dbtp"] == -1.2

        # The negotiation flows through the stub: dynamic target > dense.
        assert (
            data["tracks"][0]["negotiated_target_lufs_db"]
            > data["tracks"][1]["negotiated_target_lufs_db"]
        )
        # The stubbed DSP received the negotiated per-track target.
        assert captured["params"][0].target_lufs_db == pytest.approx(
            data["tracks"][0]["negotiated_target_lufs_db"]
        )
        assert captured["params"][1].target_lufs_db == pytest.approx(
            data["tracks"][1]["negotiated_target_lufs_db"]
        )
        # Sessions were persisted exactly once (single save after all tracks).
        # The harness pins the session backend to this test's tmp_path.
        persisted = tmp_path / "sessions.json"
        assert persisted.exists()
        import audiomind.api.batch as batch_mod

        assert batch_mod._ALBUMS[data["album_id"]]["owner_id"] == DEV_USER_ID

    def test_failing_track_is_marked_and_album_continues(self, monkeypatch):
        good_id = _make_session(_dynamic_program())
        bad_id = _make_session(_dense_program())
        _stub_process_album(monkeypatch, failing_session_id=bad_id)

        resp = client.post(
            "/api/album/process",
            json={"session_ids": [good_id, bad_id]},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

        bad_track = data["tracks"][1]
        assert bad_track["session_id"] == bad_id
        assert bad_track["negotiated_target_lufs_db"] is not None
        assert bad_track["output_lufs_db"] is None
        assert bad_track["lufs_deviation_db"] is None
        assert bad_track["within_tolerance"] is False
        assert bad_track["warnings"] == ["the track could not be processed"]

        # The failing session is NOT mutated; the good one is.
        assert sessions[bad_id].mastered_path is None
        assert sessions[bad_id].status.value == "uploaded"
        assert sessions[good_id].mastered_path is not None
        assert sessions[good_id].status.value == "completed"
        assert data["tracks"][0]["within_tolerance"] is True

    def test_empty_session_ids_returns_400(self):
        resp = client.post("/api/album/process", json={"session_ids": []})
        assert resp.status_code == 400
        assert "session_ids" in resp.json()["detail"]

    def test_unknown_session_returns_404(self):
        resp = client.post(
            "/api/album/process", json={"session_ids": ["nope-123"]}
        )
        assert resp.status_code == 404
        assert "nope-123" in resp.json()["detail"]

    def test_missing_file_returns_400(self):
        session_id = _make_session(_dense_program())
        sessions[session_id].original_path = str(
            settings.upload_dir / "does-not-exist.wav"
        )
        resp = client.post(
            "/api/album/process", json={"session_ids": [session_id]}
        )
        assert resp.status_code == 400
        assert "audio file" in resp.json()["detail"]

    def test_explicit_parameters_and_album_base_pass_through(self, monkeypatch):
        """Custom album base + non-default parameters reach the stub."""
        sid = _make_session(_dynamic_program())
        captured = {}
        _stub_process_album(monkeypatch, captured)

        resp = client.post(
            "/api/album/process",
            json={
                "session_ids": [sid],
                "target_lufs_db": -16.0,
                "parameters": {
                    "limiter_ceiling_db": -0.5,
                    "saturation_drive_db": 2.0,
                },
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["target_base_lufs_db"] == -16.0
        track = data["tracks"][0]
        assert -16.0 <= track["negotiated_target_lufs_db"] <= -16.0 + 2.0
        params = captured["params"][0]
        assert params.limiter_ceiling_db == pytest.approx(-0.5)
        assert params.saturation_drive_db == pytest.approx(2.0)
        assert params.target_lufs_db == pytest.approx(
            track["negotiated_target_lufs_db"]
        )


# ── Negotiation options (S6) ────────────────────────────────────────────


class TestNegotiateTargetsOptions:
    def test_preserve_relative_dynamics_false_returns_base(self):
        lras = [10.0, 4.0, 7.0]
        assert negotiate_targets(
            lras, -14.0, preserve_relative_dynamics=False
        ) == [-14.0, -14.0, -14.0]

    def test_max_offset_db_clamps_the_relative_offset(self):
        lras = [20.0, 2.0]  # median 11 → ±2.25 before clamping
        assert negotiate_targets(lras, -14.0) == [-12.0, -16.0]
        assert negotiate_targets(lras, -14.0, max_offset_db=0.5) == [
            -13.5,
            -14.5,
        ]


# ── Routing (S4) ────────────────────────────────────────────────────────


class TestAlbumProcessRouting:
    def test_mix_track_runs_mix_then_master_and_marks_route(self, monkeypatch):
        raw_id = _make_session(_raw_clicks_program())
        dense_id = _make_session(_dense_program())
        captured: dict = {}
        _stub_process_album(monkeypatch, captured=captured)

        import audiomind.api.batch as batch_mod

        mix_calls: list[dict] = []

        def _fake_mix(session_id, input_path, **kwargs):
            mix_calls.append(
                {"session_id": session_id, "input_path": str(input_path)}
            )
            out = Path(settings.output_dir) / f"{session_id}_mix.wav"
            _write_wav(out, _dense_program())
            return {"mix_path": str(out), "mix_status": "completed"}

        monkeypatch.setattr(batch_mod, "build_mix", _fake_mix)

        resp = client.post(
            "/api/album/process",
            json={"session_ids": [raw_id, dense_id]},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["album_id"]
        raw, dense = data["tracks"]
        assert raw["route"] == "mix_then_master"
        assert dense["route"] == "master_only"
        assert len(mix_calls) == 1
        assert mix_calls[0]["session_id"] == f"{raw_id}__album"
        # The raw track's master input is the mixed WAV; the dense track's
        # input is the original.
        assert captured["inputs"][0].endswith(f"{raw_id}__album_mix.wav")
        assert captured["inputs"][1].endswith(f"{dense_id}_orig.wav")

    def test_mix_failure_marks_that_track_and_keeps_the_album(self, monkeypatch):
        raw_id = _make_session(_raw_clicks_program())
        dense_id = _make_session(_dense_program())
        captured: dict = {}
        _stub_process_album(monkeypatch, captured=captured)

        import audiomind.api.batch as batch_mod

        def _boom_mix(session_id, input_path, **kwargs):
            raise RuntimeError("demucs exploded")

        monkeypatch.setattr(batch_mod, "build_mix", _boom_mix)

        resp = client.post(
            "/api/album/process",
            json={"session_ids": [raw_id, dense_id]},
        )
        assert resp.status_code == 200, resp.text
        raw, dense = resp.json()["tracks"]
        assert raw["route"] == "mix_then_master"
        assert raw["within_tolerance"] is False
        assert raw["warnings"] == ["the track could not be processed"]
        assert dense["route"] == "master_only"
        assert dense["output_lufs_db"] is not None


# ── Request knobs (S6) ──────────────────────────────────────────────────


class TestAlbumProcessKnobs:
    def test_preserve_relative_dynamics_false_pins_every_track_to_base(
        self, monkeypatch
    ):
        a = _make_session(_dynamic_program())
        b = _make_session(_dense_program())
        captured: dict = {}
        _stub_process_album(monkeypatch, captured=captured)

        resp = client.post(
            "/api/album/process",
            json={
                "session_ids": [a, b],
                "target_lufs_db": -13.0,
                "preserve_relative_dynamics": False,
            },
        )
        assert resp.status_code == 200, resp.text
        targets = [p.target_lufs_db for p in captured["params"]]
        assert targets == [-13.0, -13.0]

    def test_max_gain_adjustment_clamps_offsets(self, monkeypatch):
        a = _make_session(_dynamic_program())
        b = _make_session(_dense_program())
        captured: dict = {}
        _stub_process_album(monkeypatch, captured=captured)

        resp = client.post(
            "/api/album/process",
            json={"session_ids": [a, b], "max_gain_adjustment_db": 0.2},
        )
        assert resp.status_code == 200, resp.text
        base = resp.json()["target_base_lufs_db"]
        for params in captured["params"]:
            assert abs(params.target_lufs_db - base) <= 0.2 + 1e-9

    def test_flat_delivery_fields_reach_the_parameters(self, monkeypatch):
        sid = _make_session(_dense_program())
        captured: dict = {}
        _stub_process_album(monkeypatch, captured=captured)

        resp = client.post(
            "/api/album/process",
            json={
                "session_ids": [sid],
                "platform_target": "spotify",
                "processing_mode": "transparent",
                "output_sr": 48000,
                "output_bit_depth": 16,
                "strict_mode": True,
            },
        )
        assert resp.status_code == 200, resp.text
        params = captured["params"][0]
        assert params.platform_target == "spotify"
        assert params.processing_mode == "transparent"
        assert params.output_sr == 48000
        assert params.output_bit_depth == 16
        assert params.strict_mode is True


# ── Download + report (S5) ──────────────────────────────────────────────


class TestAlbumDownloadAndReport:
    def test_download_zip_contains_final_wavs_and_report(self, monkeypatch):
        a = _make_session(_dense_program())
        b = _make_session(_dynamic_program())

        import audiomind.api.batch as batch_mod

        def _fake_process(input_path, output_path, params, **kwargs):
            _write_wav(output_path, _dense_program())
            return {
                "output_path": str(Path(output_path).resolve()),
                "integrated_lufs": (params.target_lufs_db or -14.0) + 0.3,
                "true_peak_db": -1.0,
                "crest_factor_db": 9.0,
                "lra": 6.0,
                "warnings": [],
            }

        monkeypatch.setattr(batch_mod, "process_audio", _fake_process)

        resp = client.post("/api/album/process", json={"session_ids": [a, b]})
        assert resp.status_code == 200, resp.text
        album_id = resp.json()["album_id"]

        report = client.get(f"/api/album/{album_id}/report")
        assert report.status_code == 200, report.text
        payload = report.json()
        assert payload["album_id"] == album_id
        assert len(payload["tracks"]) == 2
        assert "path" not in payload["tracks"][0]

        download = client.get(f"/api/album/{album_id}/download")
        assert download.status_code == 200, download.text
        assert download.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            names = archive.namelist()
            report_json = archive.read("album_report.json").decode("utf-8")
        assert len([n for n in names if n.endswith(".wav")]) == 2
        assert album_id in report_json

    def test_unknown_album_returns_404(self):
        assert client.get("/api/album/nope/report").status_code == 404
        assert client.get("/api/album/nope/download").status_code == 404


# ── Demo-guard integration (F-04) ───────────────────────────────────────


class TestAlbumDemoGuardIntegration:
    """The album surface must obey the SAME demo constraints as ``/process``.

    Every assertion here is behavioral: it drives the real HTTP route and
    checks WHERE the heavy work actually ran and WHICH guard recorded it,
    never a private flag that could drift from the real path.
    """

    @staticmethod
    def _stub_pipeline(monkeypatch, seen=None):
        """Stub the engine and optionally record the thread it ran on."""
        import audiomind.api.batch as batch_mod

        def _fake(input_path, output_path, params, **kwargs):
            if seen is not None:
                seen.setdefault("threads", []).append(
                    threading.current_thread().name
                )
            return {
                "output_path": str(Path(output_path).resolve()),
                "integrated_lufs": (params.target_lufs_db or -14.0) + 0.3,
                "true_peak_db": -1.0,
                "crest_factor_db": 9.0,
                "lra": 6.0,
                "warnings": [],
            }

        monkeypatch.setattr(batch_mod, "process_audio", _fake)

    def test_process_runs_inside_the_gated_pool(self, monkeypatch):
        """Heavy album DSP must run on ``demo_guard.DSP_THREAD_POOL``."""
        sid = _make_session(_dense_program())
        seen: dict = {}
        self._stub_pipeline(monkeypatch, seen)

        resp = client.post("/api/album/process", json={"session_ids": [sid]})

        assert resp.status_code == 200, resp.text
        assert seen["threads"], "the DSP pipeline never ran"
        assert seen["threads"][0].startswith("dsp-gated"), seen["threads"]

    def test_process_acquires_the_global_gate_once_per_track(self, monkeypatch):
        """One gate acquisition per track, not one per mix/master stage.

        The pair is deliberately ``mix_then_master`` + ``master_only``: two
        master-only tracks would also enter the gate twice under a per-stage
        implementation, so they cannot tell the two designs apart. Only a
        track with TWO heavy stages does — per-track gives 2, per-stage 3.
        """
        from audiomind.services import demo_guard

        sids = [
            _make_session(_raw_clicks_program()),
            _make_session(_dense_program()),
        ]
        self._stub_pipeline(monkeypatch)

        import audiomind.api.batch as batch_mod

        def _fake_mix(session_id, input_path, **kwargs):
            out = Path(settings.output_dir) / f"{session_id}_mix.wav"
            _write_wav(out, _dense_program())
            return {"mix_path": str(out), "mix_status": "completed"}

        monkeypatch.setattr(batch_mod, "build_mix", _fake_mix)

        class _SpyGate:
            def __init__(self) -> None:
                self.entered = 0
                self._lock = threading.Lock()

            def __enter__(self):
                with self._lock:
                    self.entered += 1
                return self

            def __exit__(self, *exc_info):
                return False

        spy = _SpyGate()
        monkeypatch.setattr(demo_guard, "gate", lambda: spy)

        resp = client.post("/api/album/process", json={"session_ids": sids})

        assert resp.status_code == 200, resp.text
        # Pin the routes the count depends on, so a routing change cannot
        # turn this test into a per-stage lookalike.
        raw, dense = resp.json()["tracks"]
        assert raw["route"] == "mix_then_master"
        assert dense["route"] == "master_only"
        assert spy.entered == 2

    def test_duration_over_the_demo_limit_is_rejected_before_dsp(
        self, monkeypatch
    ):
        """Both album routes fail fast like ``/mix`` and ``/process`` do."""
        from audiomind.services import demo_guard

        sid = _make_session(_dense_program())  # 8 s of audio
        monkeypatch.setattr(settings, "demo_max_duration_seconds", 1.0)
        seen: dict = {}
        self._stub_pipeline(monkeypatch, seen)

        expected = demo_guard.demo_duration_message(1.0)
        negotiate = client.post(
            "/api/album/negotiate", json={"session_ids": [sid]}
        )
        process = client.post("/api/album/process", json={"session_ids": [sid]})

        assert negotiate.status_code == 422, negotiate.text
        assert negotiate.json()["detail"] == expected
        assert process.status_code == 422, process.text
        assert process.json()["detail"] == expected
        assert "threads" not in seen, "DSP ran despite the duration rejection"

    def test_band_measurement_does_not_block_the_event_loop(self, monkeypatch):
        """The fallback spectrum decode must leave the event-loop thread."""
        from audiomind.models.audio import AnalysisResult
        from audiomind.services import verdict_measure

        sid = _make_session(_dense_program())
        # An analysis WITHOUT measured bands forces the fallback spectrum
        # measurement, which is the blocking librosa decode F-04 is about.
        sessions[sid].analysis = AnalysisResult(
            integrated_lufs=-14.0,
            true_peak_db=-1.0,
            dynamic_range_db=8.0,
            spectral_centroid=1200.0,
            tempo_bpm=120.0,
            duration_seconds=8.0,
            sample_rate=SR,
            channels=2,
        )
        seen: dict = {}

        def _fake_measure(path, sample_rate):
            seen["thread"] = threading.current_thread().name
            return [-30.0] * 8

        monkeypatch.setattr(
            verdict_measure, "measure_band_energies", _fake_measure
        )
        self._stub_pipeline(monkeypatch)

        resp = client.post("/api/album/process", json={"session_ids": [sid]})

        assert resp.status_code == 200, resp.text
        assert "thread" in seen, "the fallback spectrum measurement never ran"
        # ``_dsp_executor`` names its threads ``dsp_N``; the event-loop thread
        # is never one of them, and ``DSP_THREAD_POOL`` uses ``dsp-gated_N``.
        assert seen["thread"].startswith("dsp_"), seen["thread"]

    def test_process_counts_every_heavy_pipeline_run(self, monkeypatch):
        """The demo DSP meter must see album work like it sees ``/process``."""
        from audiomind.services import demo_guard

        sid = _make_session(_dense_program())
        self._stub_pipeline(monkeypatch)
        demo_guard.reset_dsp_count()
        try:
            resp = client.post(
                "/api/album/process", json={"session_ids": [sid]}
            )
            assert resp.status_code == 200, resp.text
            assert demo_guard.dsp_execution_count() == 1
        finally:
            demo_guard.reset_dsp_count()

    def test_process_touches_the_session_activity_clock(self, monkeypatch):
        """A processed album keeps its sessions alive for the TTL janitor."""
        from audiomind.services import demo_guard

        sid = _make_session(_dense_program())
        self._stub_pipeline(monkeypatch)
        monkeypatch.setattr(settings, "session_ttl_minutes", 30)
        demo_guard.clear_activity()
        try:
            resp = client.post(
                "/api/album/process", json={"session_ids": [sid]}
            )
            assert resp.status_code == 200, resp.text
            # ``_activity`` has no public getter and the TTL janitor is its
            # only consumer; asserting on the map is the only way to prove
            # the album kept the session alive.
            assert sid in demo_guard._activity
        finally:
            demo_guard.clear_activity()


@pytest.mark.parametrize("endpoint", ["negotiate", "process"])
@pytest.mark.parametrize("foreign_index", [0, 1, 2])
@pytest.mark.parametrize("bad_kind", ["foreign", "missing"])
def test_album_authorizes_every_session_before_audio_or_dsp(
    endpoint, foreign_index, bad_kind, monkeypatch
):
    """A foreign member rejects the album before any file or DSP work."""
    import audiomind.api.batch as batch_mod
    from audiomind.api.auth import UserContext, get_optional_user_context

    stored_ids = [_make_session(_dense_program()) for _ in range(3)]
    requested_ids = list(stored_ids)
    for session_id in stored_ids:
        sessions[session_id].owner_id = "owner-a"
    if bad_kind == "foreign":
        bad_session_id = requested_ids[foreign_index]
        sessions[bad_session_id].owner_id = "owner-b"
    else:
        bad_session_id = "unknown-session"
        requested_ids[foreign_index] = bad_session_id
    monkeypatch.setitem(
        app.dependency_overrides,
        get_optional_user_context,
        lambda: UserContext(user_id="owner-a", token="token-a"),
    )

    audio_path_checks: list[str] = []
    expected_paths = {sessions[sid].original_path for sid in stored_ids}
    original_exists = Path.exists

    def _track_audio_path_checks(path: Path) -> bool:
        if str(path) in expected_paths:
            audio_path_checks.append(str(path))
        return original_exists(path)

    monkeypatch.setattr(Path, "exists", _track_audio_path_checks)
    work: list[str] = []

    def _unexpected_work(*_args, **_kwargs):
        work.append("called")
        raise AssertionError("audio measurement or DSP ran before authorization")

    monkeypatch.setattr(batch_mod, "_load_audio", _unexpected_work)
    monkeypatch.setattr(batch_mod, "measure_lra", _unexpected_work)
    monkeypatch.setattr(batch_mod, "process_audio", _unexpected_work)
    monkeypatch.setattr(batch_mod, "build_mix", _unexpected_work)
    monkeypatch.setattr(batch_mod, "save_sessions", _unexpected_work)
    monkeypatch.setattr(batch_mod.demo_guard, "probe_duration", _unexpected_work)
    monkeypatch.setattr(batch_mod.demo_guard, "touch", _unexpected_work)
    monkeypatch.setattr(
        batch_mod.demo_guard, "record_dsp_execution", _unexpected_work
    )
    from audiomind.services import verdict_measure

    monkeypatch.setattr(verdict_measure, "analyze_original", _unexpected_work)
    before = {sid: sessions[sid].model_dump() for sid in stored_ids}

    response = client.post(
        f"/api/album/{endpoint}", json={"session_ids": requested_ids}
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == f"Session '{bad_session_id}' not found."
    assert audio_path_checks == []
    assert work == []
    assert {sid: sessions[sid].model_dump() for sid in stored_ids} == before
    assert batch_mod._ALBUMS == {}


def test_album_owner_is_backend_derived_and_request_owner_is_ignored(
    monkeypatch,
):
    import audiomind.api.batch as batch_mod
    from audiomind.api.auth import UserContext, get_optional_user_context

    session_id = _make_session(_dense_program())
    sessions[session_id].owner_id = "owner-a"
    monkeypatch.setitem(
        app.dependency_overrides,
        get_optional_user_context,
        lambda: UserContext(user_id="owner-a", token="token-a"),
    )
    _stub_process_album(monkeypatch)
    monkeypatch.setattr(batch_mod, "_load_audio", lambda *_args, **_kwargs: (None, 44100))
    monkeypatch.setattr(batch_mod, "measure_lra", lambda *_args, **_kwargs: 5.0)

    async def _no_verdict(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        batch_mod, "_track_verdict", _no_verdict,
    )
    from audiomind.services import verdict_measure

    monkeypatch.setattr(verdict_measure, "analyze_original", lambda *_args: None)

    response = client.post(
        "/api/album/process",
        json={"session_ids": [session_id], "owner_id": "owner-b"},
    )

    assert response.status_code == 200, response.text
    album_id = response.json()["album_id"]
    assert batch_mod._ALBUMS[album_id]["owner_id"] == "owner-a"
