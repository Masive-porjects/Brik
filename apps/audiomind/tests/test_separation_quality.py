"""Bloque 6 S12: the separation bleed estimate and the imperfect-separation rule."""

from __future__ import annotations

import numpy as np

from audiomind.processing.separation_quality import (
    IMPERFECT_SEPARATION_PCT,
    bleed_estimate,
    imperfect_stems,
)

SR = 44100


def _sine(hz: float, seconds: float = 2.0, gain: float = 0.3) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return gain * np.sin(2 * np.pi * hz * t)


def test_bleed_is_near_zero_for_disjoint_stems_and_grows_with_leakage() -> None:
    low, high = _sine(100.0), _sine(5000.0)
    clean = bleed_estimate({"bass": low, "vocals": high}, SR)
    assert clean["overall_pct"] < 1.0
    leaky = bleed_estimate({"bass": low + 0.03 * high, "vocals": high}, SR)
    assert leaky["per_stem_pct"]["bass"] > clean["per_stem_pct"]["bass"]
    assert leaky["overall_pct"] > clean["overall_pct"]


def test_bleed_accepts_samples_by_channels_stereo_stems() -> None:
    voice = _sine(3000.0)
    residue = 0.01 * voice
    stems = {
        "vocals": np.stack([voice, voice], axis=1),
        "drums": np.stack([residue, residue], axis=1),
    }
    per_stem = bleed_estimate(stems, SR)["per_stem_pct"]
    assert per_stem["drums"] > 90.0
    assert per_stem["vocals"] < 1.0


def test_the_rule_flags_a_residue_stem_and_not_clean_stems() -> None:
    voice = _sine(3000.0)
    stems = {"vocals": voice, "bass": _sine(60.0), "drums": 0.01 * voice}
    per_stem = bleed_estimate(stems, SR)["per_stem_pct"]

    flagged = imperfect_stems(per_stem)

    assert list(flagged) == ["drums"]
    assert flagged["drums"] >= IMPERFECT_SEPARATION_PCT
    clean = {name: pct for name, pct in per_stem.items() if name != "drums"}
    assert imperfect_stems(clean) == {}


def test_the_threshold_is_three_percent_and_the_worst_stem_comes_first() -> None:
    assert IMPERFECT_SEPARATION_PCT == 3.0
    flagged = imperfect_stems({"drums": 2.99, "bass": 3.0, "other": 82.7})
    assert list(flagged) == ["other", "bass"]


def test_an_inaudible_stem_does_not_trigger_the_rule() -> None:
    flagged = imperfect_stems({"vocals": 4.74, "other": 1.0}, {"vocals": False, "other": True})
    assert flagged == {}
