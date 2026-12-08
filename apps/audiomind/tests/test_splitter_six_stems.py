"""Bloque 6, Q1: six stems (htdemucs_6s) behind the ``DEMUCS_6S`` flag.

With the flag off nothing changes: the product separates with ``htdemucs``.
With it on, the separation adds guitar and piano. Everything downstream (mix
engine, project stems, R2 keys) still reads the four canonical stems: the
canonical ``other`` becomes guitar + piano + the six-stem "other", so the mix
gets the same material, and the instruments are kept apart under
``instruments/`` for the stems panel.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from audiomind.config import settings
from audiomind.processing import splitter
from audiomind.processing.splitter import STEM_NAMES, split_audio

SR = 44100
SIX = ("vocals", "drums", "bass", "guitar", "piano", "other")


def _write(path: Path, value: float, n: int = 512) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.full((n, 2), value, dtype=np.float32), SR, subtype="FLOAT")


@pytest.fixture
def source(tmp_path: Path) -> Path:
    t = np.linspace(0, 0.05, int(SR * 0.05), endpoint=False)
    audio = np.stack([np.sin(2 * np.pi * 220 * t)] * 2, axis=1).astype(np.float32)
    path = tmp_path / "song.wav"
    sf.write(str(path), audio, SR, subtype="PCM_16")
    return path


@pytest.fixture
def fake_demucs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The child process: writes every stem the model has, returns the four."""
    models: list[str] = []

    def fake(input_path: Any, output_dir: Any, model: str) -> dict[str, Any]:
        models.append(model)
        target = Path(output_dir).resolve()
        names = SIX if model == splitter.SIX_STEM_MODEL else STEM_NAMES
        for i, name in enumerate(names):
            _write(target / f"{name}.wav", 0.01 * (i + 1))
        return {
            "stems": {n: str(target / f"{n}.wav") for n in STEM_NAMES},
            "sample_rate": SR,
            "duration_seconds": 0.01,
            "stem_audio_dir": str(target),
        }

    monkeypatch.setattr(splitter, "_split_audio_isolated", fake)
    return models


@pytest.fixture
def six_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "demucs_6s", True)


def test_the_flag_is_off_by_default_and_keeps_four_stems(
    fake_demucs: list[str], source: Path, tmp_path: Path
) -> None:
    assert settings.demucs_6s is False
    assert splitter.default_model() == "htdemucs"

    result = split_audio(source, output_dir=tmp_path / "stems")

    assert fake_demucs == ["htdemucs"]
    assert set(result["stems"]) == set(STEM_NAMES)
    assert "instrument_stems" not in result
    assert not (tmp_path / "stems" / "instruments").exists()


def test_with_the_flag_on_the_default_model_has_six_stems(six_on: None) -> None:
    assert splitter.default_model() == "htdemucs_6s"


def test_six_stems_fold_into_the_canonical_four(
    six_on: None, fake_demucs: list[str], source: Path, tmp_path: Path
) -> None:
    out = tmp_path / "stems"
    result = split_audio(source, output_dir=out)

    assert fake_demucs == ["htdemucs_6s"]
    assert set(result["stems"]) == set(STEM_NAMES)
    other, _ = sf.read(result["stems"]["other"], always_2d=True)
    # guitar 0.04 + piano 0.05 + six-stem other 0.06
    assert other[0, 0] == pytest.approx(0.15, abs=1e-6)
    vocals, _ = sf.read(result["stems"]["vocals"], always_2d=True)
    assert vocals[0, 0] == pytest.approx(0.01, abs=1e-6)  # untouched
    instruments = result["instrument_stems"]
    assert set(instruments) == {"guitar", "piano", "other"}
    rest, _ = sf.read(instruments["other"], always_2d=True)
    assert rest[0, 0] == pytest.approx(0.06, abs=1e-6)
    assert not (out / "guitar.wav").exists() and not (out / "piano.wav").exists()
    assert result["model"] == "htdemucs_6s"


def test_a_six_stem_split_is_reused_with_its_instruments(
    six_on: None, fake_demucs: list[str], source: Path, tmp_path: Path
) -> None:
    out = tmp_path / "stems"
    split_audio(source, output_dir=out)
    again = split_audio(source, output_dir=out)

    assert fake_demucs == ["htdemucs_6s"]
    assert again["cache_hit"] is True
    assert set(again["instrument_stems"]) == {"guitar", "piano", "other"}


def test_a_four_stem_cache_is_not_reused_once_the_flag_is_on(
    fake_demucs: list[str], source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "stems"
    split_audio(source, output_dir=out)
    monkeypatch.setattr(settings, "demucs_6s", True)

    split_audio(source, output_dir=out)

    assert fake_demucs == ["htdemucs", "htdemucs_6s"]


# ── the stems API lists the instruments only when they exist ────────────────


@pytest.fixture
def session_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(settings, "output_dir", tmp_path)
    return tmp_path / "s1" / "stems"


def _client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from audiomind.api import session_access
    from audiomind.main import app

    app.dependency_overrides[session_access.owned_session] = lambda: object()
    return TestClient(app)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    from audiomind.api import session_access
    from audiomind.main import app

    yield _client(monkeypatch)
    app.dependency_overrides.pop(session_access.owned_session, None)


def test_the_manifest_lists_guitar_and_piano_when_they_were_separated(
    session_dir: Path, client: TestClient
) -> None:
    for name in STEM_NAMES:
        _write(session_dir / f"{name}.wav", 0.1)
    plain = client.get("/api/session/s1/stems-manifest").json()["stems"]
    assert set(plain) == set(STEM_NAMES)

    for name in ("guitar", "piano", "other"):
        _write(session_dir / "instruments" / f"{name}.wav", 0.1)
    six = client.get("/api/session/s1/stems-manifest").json()["stems"]
    assert six["guitar"]["exists"] is True
    assert six["guitar"]["download_url"] == "/api/session/s1/stem/guitar"
    assert six["guitar"]["part_of"] == "other"
    assert six["piano"]["exists"] is True
    # "Otros" without guitar and piano: synths, keys, effects.
    assert six["rest"]["download_url"] == "/api/session/s1/stem/rest"
    assert "part_of" not in six["other"]  # the canonical stem the mix reads

    assert client.get("/api/session/s1/stem/guitar").status_code == 200
    assert client.get("/api/session/s1/stem/rest").status_code == 200


def test_an_instrument_that_was_not_separated_is_not_found(
    session_dir: Path, client: TestClient
) -> None:
    for name in STEM_NAMES:
        _write(session_dir / f"{name}.wav", 0.1)
    assert client.get("/api/session/s1/stem/guitar").status_code == 404
    assert client.get("/api/session/s1/stem/banjo").status_code == 400
