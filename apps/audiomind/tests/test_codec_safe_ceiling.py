"""Codec-safe true-peak ceiling (Bloque 5C, A1).

Lossy encoders (AAC, Vorbis, MP3) overshoot the true peak of loud, squashed
masters. The ceiling must come down for LOUD targets (higher LUFS, e.g. -9)
with a low crest factor, and stay at the default for quieter targets. The
early return was inverted: loud targets skipped the protection and quiet
ones (-14) got it.
"""

from __future__ import annotations

import pytest

from audiomind.processing.truepeak import compute_codec_safe_ceiling


def test_a_loud_squashed_master_gets_codec_headroom() -> None:
    ceiling = compute_codec_safe_ceiling(target_lufs=-9.0, crest_factor_db=4.0)

    # 3 LU louder than -12 and 2 dB under the crest threshold: -1 - 1.0.
    assert ceiling == pytest.approx(-2.0)


def test_a_quiet_target_keeps_the_default_ceiling() -> None:
    assert compute_codec_safe_ceiling(target_lufs=-14.0, crest_factor_db=4.0) == -1.0


def test_a_dynamic_master_keeps_the_default_ceiling() -> None:
    assert compute_codec_safe_ceiling(target_lufs=-9.0, crest_factor_db=8.0) == -1.0


def test_louder_never_raises_the_ceiling() -> None:
    ceilings = [
        compute_codec_safe_ceiling(target_lufs=t, crest_factor_db=5.0)
        for t in (-12.0, -11.0, -10.0, -9.0, -8.0, -6.0)
    ]
    assert ceilings == sorted(ceilings, reverse=True)
    assert min(ceilings) >= -2.5


def test_the_user_ceiling_is_the_base() -> None:
    ceiling = compute_codec_safe_ceiling(
        target_lufs=-10.0, crest_factor_db=5.0, default_ceiling_db=-0.5
    )
    # 2 LU louder (0.6) + 1 dB under the crest threshold (0.15).
    assert ceiling == pytest.approx(-1.25)
