"""Match EQ against released music, behind an off flag (Bloque 5C, B).

The band meter reports a spectral DENSITY, which falls with frequency for any
real music, while the genre profiles sit near flat. So the Match EQ reads every
song as "lacking" treble and boosts it. The correction measures the shape
against ``tonal_balance.TYPICAL_SHAPE_DB`` (the 5B baseline) instead of flat.

It ships OFF (``MATCH_EQ_RELEASED_BASELINE``) until the owner's blind A/B: the
default master must stay byte-for-byte what it was.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
import soundfile as sf

from audiomind import config
from audiomind.analysis.tonal_balance import TYPICAL_SHAPE_DB
from audiomind.models.audio import MasteringParameters
from audiomind.processing import engine


def _gains(plugins: list[Any]) -> dict[int, float]:
    return {int(round(p.cutoff_frequency_hz)): float(p.gain_db) for p in plugins}


@pytest.fixture
def typical_song(monkeypatch: pytest.MonkeyPatch) -> np.ndarray:
    """A song whose band shape IS typical released music."""
    monkeypatch.setattr(
        engine, "analyze_band_energies", lambda *_a, **_k: [v - 40.0 for v in TYPICAL_SHAPE_DB]
    )
    return np.zeros((2, 4410))


def test_the_flag_is_off_by_default() -> None:
    assert config.Settings.model_fields["match_eq_released_baseline"].default is False


def test_today_a_typical_released_song_gets_a_treble_boost(typical_song: np.ndarray) -> None:
    """The bias, pinned: flat-referenced, a finished song gets +2 dB at 10 kHz."""
    gains = _gains(engine.build_match_eq(typical_song, 44100, []))

    assert gains.get(10000, 0.0) >= 1.5


def test_against_released_music_a_typical_song_gets_no_treble_boost(
    typical_song: np.ndarray,
) -> None:
    gains = _gains(engine.build_match_eq(typical_song, 44100, [], released_baseline=True))

    assert gains.get(10000, 0.0) <= 0.5
    assert gains.get(15000, 0.0) <= 0.5
    # Only the genre profile's own flavour is left (universal: within ±2 dB).
    assert all(abs(g) <= 2.0 for g in gains.values())


def test_off_is_bit_identical_to_the_old_matcher() -> None:
    audio = np.random.default_rng(3).standard_normal((2, 44100)) * 0.1

    default = _gains(engine.build_match_eq(audio, 44100, []))
    off = _gains(engine.build_match_eq(audio, 44100, [], released_baseline=False))

    assert default == off


@pytest.mark.parametrize("flag", [False, True])
def test_process_audio_follows_the_setting(
    tmp_path, monkeypatch: pytest.MonkeyPatch, flag: bool
) -> None:
    seen: list[bool] = []
    real = engine.build_match_eq

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs.get("released_baseline", False))
        return real(*args, **kwargs)

    monkeypatch.setattr(engine, "build_match_eq", spy)
    monkeypatch.setattr(config.settings, "match_eq_released_baseline", flag)
    src = tmp_path / "in.wav"
    sr = 44100
    noise = np.random.default_rng(5).standard_normal(sr * 3) * 0.1
    sf.write(src, np.stack([noise, noise], axis=1), sr)

    result = engine.process_audio(src, tmp_path / "out.wav", MasteringParameters(target_lufs_db=-14.0))

    assert seen == [flag]
    assert result["match_eq_baseline"] == ("released" if flag else "flat")


def test_an_explicit_choice_wins_over_the_setting(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The A/B renders pick each side explicitly, whatever the deploy says."""
    monkeypatch.setattr(config.settings, "match_eq_released_baseline", False)
    src = tmp_path / "in.wav"
    sr = 44100
    noise = np.random.default_rng(6).standard_normal(sr * 3) * 0.1
    sf.write(src, np.stack([noise, noise], axis=1), sr)

    result = engine.process_audio(
        src, tmp_path / "out.wav", MasteringParameters(target_lufs_db=-14.0), released_baseline=True
    )

    assert result["match_eq_baseline"] == "released"
