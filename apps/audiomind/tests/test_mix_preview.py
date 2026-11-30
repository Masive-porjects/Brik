"""Mix preview (short render before paying the full mix) — RED tests.

Contract (feature ``odd/tasks/mix-preview-album.md``, S1–S2):

* ``find_densest_window`` picks the highest-RMS ~20 s window of a mono signal.
* ``POST /api/session/{id}/mix/preview`` writes the window as a source WAV,
  runs ``build_mix`` on it under a derived id ``{sid}__preview`` (so the full
  ``{sid}_mix.wav`` is never touched), and persists the preview pointers on
  the session.
* ``GET /api/session/{id}/mix/preview/audio`` and ``.../original`` serve those
  WAVs (404 before the preview exists).

``split_audio`` (Demucs) is monkeypatched exactly like ``test_mix_engine``:
the routing contract is the engine, not the separator.
"""
import sys

sys.path.insert(0, "src")

import uuid
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

import audiomind.processing.mix_engine as mix_engine
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import ProcessingStatus, SessionData
from audiomind.processing.mix_preview import PREVIEW_SECONDS, find_densest_window

# Mix-preview mutations are authenticated after Phase 1; this module tests the
# preview contract, not guest policy, so it carries a verified dev identity.
client = TestClient(app, headers={"Authorization": "Bearer phase1-test"})

_SR = 44100
_STEM_SPECS = {
    "drums": (120.0, 0.75),
    "bass": (90.0, 1.0),
    "other": (330.0, 1.0),
    "vocals": (440.0, 1.25),
}


@pytest.fixture(autouse=True)
def _fresh_store(monkeypatch):
    sessions.clear()
    monkeypatch.setattr(settings, "license_key", "")
    yield
    sessions.clear()


def _write_tone(path: Path, hz: float, seconds: float, sr: int = _SR) -> None:
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False)
    sf.write(str(path), 0.25 * np.sin(2.0 * np.pi * hz * t), sr)


def _fake_split(input_path: str | Path, output_dir: str | Path | None = None,
                model: str = "htdemucs") -> dict:
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stems: dict[str, str] = {}
    for name, (hz, seconds) in _STEM_SPECS.items():
        stem_path = out / f"{name}.wav"
        _write_tone(stem_path, hz=hz, seconds=seconds)
        stems[name] = str(stem_path)
    return {
        "stems": stems,
        "sample_rate": _SR,
        "duration_seconds": 1.25,
        "stem_audio_dir": str(out),
    }


def _register_session(tmp_path: Path, samples: np.ndarray) -> str:
    session_id = str(uuid.uuid4())
    original_path = tmp_path / f"{session_id}_orig.wav"
    blocks = samples.T if samples.ndim == 2 else samples
    sf.write(str(original_path), blocks, _SR)
    sessions[session_id] = SessionData(
        session_id=session_id,
        owner_id=DEV_USER_ID,
        status=ProcessingStatus.UPLOADED,
        original_path=str(original_path),
        original_filename=original_path.name,
    )
    return session_id


def _loud_quiet_program(seconds: float = 6.0) -> np.ndarray:
    """Quiet bed with one clearly louder 2 s block at 3–5 s."""
    rng = np.random.default_rng(3)
    n = int(_SR * seconds)
    x = 0.02 * rng.standard_normal(n)
    start, end = int(_SR * 3), int(_SR * 5)
    x[start:end] = 0.5 * np.sin(2.0 * np.pi * 220 * np.arange(end - start) / _SR)
    return np.stack([x, x], axis=0)


# ── Pure window selection ──────────────────────────────────────────────


class TestFindDensestWindow:
    def test_picks_the_loud_region(self):
        mono = _loud_quiet_program(6.0)[0]
        start, end = find_densest_window(mono, _SR, seconds=2.0)
        assert start == pytest.approx(int(_SR * 3), abs=int(_SR * 0.5))
        assert end - start == int(_SR * 2)

    def test_short_track_uses_the_whole_file(self):
        mono = np.zeros(int(_SR * 1.5), dtype=np.float32)
        start, end = find_densest_window(mono, _SR, seconds=PREVIEW_SECONDS)
        assert (start, end) == (0, len(mono))

    def test_window_never_exceeds_the_signal(self):
        mono = np.ones(int(_SR * 25), dtype=np.float32)
        start, end = find_densest_window(mono, _SR, seconds=PREVIEW_SECONDS)
        assert end <= len(mono)
        assert end - start == int(PREVIEW_SECONDS * _SR)


# ── Route tests ─────────────────────────────────────────────────────────


class TestMixPreviewRoute:
    def test_preview_persists_window_and_does_not_touch_full_mix(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(mix_engine, "split_audio", _fake_split)
        session_id = _register_session(tmp_path, _loud_quiet_program(6.0))
        session = sessions[session_id]
        session.mix_path = str(tmp_path / "sentinel_full_mix.wav")

        resp = client.post(f"/api/session/{session_id}/mix/preview")
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["preview_mix_url"] == (
            f"/api/session/{session_id}/mix/preview/audio"
        )
        assert data["preview_original_url"] == (
            f"/api/session/{session_id}/mix/preview/original"
        )
        assert data["mix_status"] == "completed"
        # 6 s track < 20 s window → the whole file.
        assert data["window_start_seconds"] == 0.0
        assert data["window_seconds"] == pytest.approx(6.0, abs=0.05)
        assert data["duration_seconds"] == pytest.approx(6.0, abs=0.05)

        assert session.mix_preview_status == "completed"
        assert session.mix_preview_window is not None
        assert session.mix_preview_window["duration_seconds"] == pytest.approx(
            6.0, abs=0.05
        )
        assert session.mix_preview_path is not None
        assert session.mix_preview_path.endswith("__preview_mix.wav")
        assert Path(session.mix_preview_path).exists()
        assert session.mix_preview_source_path is not None
        assert session.mix_preview_source_path.endswith("__preview_source.wav")
        assert Path(session.mix_preview_source_path).exists()
        # The full mix pointer is untouched by construction.
        assert session.mix_path.endswith("sentinel_full_mix.wav")

    def test_preview_serves_both_wavs_and_404_before(self, tmp_path, monkeypatch):
        monkeypatch.setattr(mix_engine, "split_audio", _fake_split)
        session_id = _register_session(tmp_path, _loud_quiet_program(6.0))

        missing = client.get(f"/api/session/{session_id}/mix/preview/audio")
        assert missing.status_code == 404

        assert client.post(
            f"/api/session/{session_id}/mix/preview"
        ).status_code == 200

        for suffix in ("audio", "original"):
            resp = client.get(
                f"/api/session/{session_id}/mix/preview/{suffix}"
            )
            assert resp.status_code == 200, resp.text
            assert resp.headers["content-type"] == "audio/wav"
            assert len(resp.content) > 100

    def test_unknown_session_returns_404(self):
        resp = client.post("/api/session/does-not-exist/mix/preview")
        assert resp.status_code == 404

    def test_session_without_audio_returns_400(self, tmp_path):
        session_id = str(uuid.uuid4())
        sessions[session_id] = SessionData(
            session_id=session_id,
            owner_id=DEV_USER_ID,
            status=ProcessingStatus.UPLOADED,
            original_path=None,
        )
        resp = client.post(f"/api/session/{session_id}/mix/preview")
        assert resp.status_code == 400

    @pytest.mark.parametrize(
        "suffix", ["preview", "preview/audio", "preview/original"]
    )
    def test_foreign_session_preview_is_hidden_before_file_access(
        self, tmp_path, monkeypatch, suffix
    ):
        import audiomind.api.mix as mix_mod
        from audiomind.api.auth import UserContext, get_optional_user_context

        session_id = _register_session(tmp_path, _loud_quiet_program(6.0))
        session = sessions[session_id]
        session.owner_id = "owner-a"
        session.mix_preview_path = str(tmp_path / "preview.wav")
        session.mix_preview_source_path = str(tmp_path / "source.wav")
        monkeypatch.setitem(
            app.dependency_overrides,
            get_optional_user_context,
            lambda: UserContext(user_id="owner-b", token="token-b"),
        )
        target_paths = {
            session.original_path,
            session.mix_preview_path,
            session.mix_preview_source_path,
        }
        path_checks: list[str] = []
        original_exists = Path.exists

        def _track_exists(path: Path) -> bool:
            if str(path) in target_paths:
                path_checks.append(str(path))
            return original_exists(path)

        monkeypatch.setattr(Path, "exists", _track_exists)
        monkeypatch.setattr(
            mix_mod,
            "build_mix",
            lambda *_args, **_kwargs: pytest.fail("DSP ran before ownership"),
        )
        monkeypatch.setattr(
            mix_mod,
            "write_preview_source",
            lambda *_args, **_kwargs: pytest.fail(
                "audio read preceded ownership"
            ),
        )

        if suffix == "preview":
            response = client.post(f"/api/session/{session_id}/mix/{suffix}")
        else:
            response = client.get(f"/api/session/{session_id}/mix/{suffix}")

        assert response.status_code == 404, response.text
        assert path_checks == []
