"""Bloque 6 Q3: the +6 dB loudness lift cap, adaptive behind a flag.

The brief: "Revisa el tope actual de +6 dB de subida: permite más cuando la
pista lo tolera sin aplastarla, y explícalo en la UI."

A track "tolerates" more lift when its recurring peaks (not one isolated
transient) still sit well under the ceiling: the extra gain then costs at
most a few dB of limiting on those peaks. With the flag
``MASTER_ADAPTIVE_LIFT`` off nothing changes.
"""

from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from audiomind.config import settings
from audiomind.models.audio import MasteringParameters
from audiomind.processing.engine import (
    BASE_LIFT_DB,
    MAX_LIFT_DB,
    lift_cap_db,
    process_audio,
    target_lufs,
)

SR = 44100


def _tone(seconds: float, peak: float) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    wave = np.sin(2 * np.pi * 220 * t) * peak
    return np.stack([wave, wave])


def _hits(seconds: float) -> np.ndarray:
    """Quiet program plus full-scale hits every half second."""
    program = np.random.default_rng(7).standard_normal(int(SR * seconds)) * 0.01
    for start in range(0, len(program), SR // 2):
        program[start : start + 64] = 0.95
    return np.stack([program, program])


@pytest.fixture
def adaptive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "master_adaptive_lift", True)


def test_the_flag_is_off_and_the_cap_stays_six() -> None:
    assert settings.master_adaptive_lift is False
    assert BASE_LIFT_DB == 6.0
    assert lift_cap_db(_tone(4, 0.03), SR, ceiling_db=-1.0) == 6.0


def test_a_track_with_headroom_in_its_peaks_gets_more_lift(adaptive: None) -> None:
    # Peaks at about -30 dBFS: 12 dB of lift still leaves them far under -1 dBTP.
    assert lift_cap_db(_tone(4, 0.03), SR, ceiling_db=-1.0) == MAX_LIFT_DB == 12.0


def test_recurring_peaks_near_the_ceiling_keep_the_six(adaptive: None) -> None:
    assert lift_cap_db(_hits(4), SR, ceiling_db=-1.0) == 6.0


def test_one_isolated_transient_does_not_block_the_lift(adaptive: None) -> None:
    audio = _tone(8, 0.05)
    audio[:, SR * 4 : SR * 4 + 32] = 0.99  # one click

    cap = lift_cap_db(audio, SR, ceiling_db=-1.0)

    # Body peaks at -26 dBFS: up to 3 dB of limiting on them allows the max.
    assert cap > BASE_LIFT_DB


def test_the_cap_is_what_the_peaks_tolerate_in_between(adaptive: None) -> None:
    # Body peaks at -12 dBFS, ceiling -1 dBTP, 3 dB of limiting budget: 14 dB
    # would be allowed by the peaks alone, the hard maximum is 12; at -8 dBFS
    # the peaks allow 10.
    assert lift_cap_db(_tone(4, 10 ** (-8 / 20)), SR, ceiling_db=-1.0) == pytest.approx(10.0, abs=0.1)


def test_target_lufs_honours_the_given_cap() -> None:
    quiet = _tone(2, 0.003)
    info: dict[str, float] = {}

    target_lufs(quiet, SR, -14.0, report=info, max_gain_db=10.0)

    assert info["gain_applied_db"] == 10.0
    assert info["gain_cap_db"] == 10.0


def _quiet_song_with_a_click(path) -> None:
    rng = np.random.default_rng(3)
    body = rng.standard_normal((SR * 8, 2)) * 0.02
    body[SR * 4 : SR * 4 + 32] = 0.99
    sf.write(path, body, SR)


def test_off_a_quiet_song_with_a_click_stays_capped(tmp_path) -> None:
    src = tmp_path / "mix.wav"
    _quiet_song_with_a_click(src)

    result = process_audio(src, tmp_path / "out.wav", MasteringParameters(target_lufs_db=-14.0))

    assert result["loudness_shortfall"]["reason"] == "gain_capped"
    assert result["loudness_shortfall"]["gain_applied_db"] == 6.0
    assert not any("tope habitual" in w for w in result["warnings"])


def test_on_the_same_song_is_lifted_further_and_says_why(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    src = tmp_path / "mix.wav"
    _quiet_song_with_a_click(src)
    off = process_audio(src, tmp_path / "off.wav", MasteringParameters(target_lufs_db=-14.0))
    monkeypatch.setattr(settings, "master_adaptive_lift", True)

    result = process_audio(src, tmp_path / "on.wav", MasteringParameters(target_lufs_db=-14.0))

    assert result["integrated_lufs"] > off["integrated_lufs"] + 2.0
    lift = result["loudness_lift"]
    assert lift["gain_applied_db"] > BASE_LIFT_DB
    assert lift["cap_db"] <= MAX_LIFT_DB
    assert any("tope habitual" in w for w in result["warnings"])
