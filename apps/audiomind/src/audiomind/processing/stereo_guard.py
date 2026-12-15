"""Stereo guard — keep the master's stereo image close to the input's.

Behind ``settings.master_stereo_guard`` (on by default). The quality bench
measured the Clarity side reverb (pedalboard's Freeverb on the SIDE channel)
collapsing the stereo correlation of 11 of 13 songs (0.86 -> 0.17): its wet
gain lifts the side about +6.6 dB over the mid, far above the "subtle" level
its ``wet_level`` suggests. Two bounds, both acting on the SIDE only, so the
mono fold-down (the mid) is never touched:

1. :func:`bound_side_rise` — the side reverb may raise the side RMS by at most
   ``SIDE_REVERB_MAX_RISE_DB``.
2. :func:`guard_correlation` — after every spatial stage, the master's
   correlation may not fall more than ``CORRELATION_MARGIN`` below the input's.
   The side is scaled down by the exact gain that lands on that floor.

The correlation is the windowed mean the bench and the delivery report use
(``spatial.measure_stereo_correlation``), computed in closed form for any side
gain from per-frame mid/side energies, so finding the gain costs one pass.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .spatial import (
    measure_stereo_correlation,
    mid_side_decode,
    mid_side_encode,
)

#: Most the Clarity side reverb may raise the side RMS (dB).
SIDE_REVERB_MAX_RISE_DB = 1.0
#: Most the master's correlation may fall below the input's.
CORRELATION_MARGIN = 0.15
#: Same framing as ``measure_stereo_correlation``.
FRAME_SIZE = 4096
HOP_SIZE = 1024


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if x.size else 0.0


def bound_side_rise(
    side_before: np.ndarray, side_after: np.ndarray, max_rise_db: float
) -> tuple[np.ndarray, float]:
    """Scale ``side_after`` so its RMS is at most ``max_rise_db`` over ``side_before``.

    Returns the (possibly same) array and the trim applied in dB (0.0 = none).
    A silent ``side_before`` has no level to bound against: nothing changes.
    """
    before, after = _rms(side_before), _rms(side_after)
    limit = before * 10.0 ** (max_rise_db / 20.0)
    if before <= 0.0 or after <= limit:
        return side_after, 0.0
    scale = limit / after
    return side_after * scale, float(20.0 * np.log10(scale))


def frame_stats(mid: np.ndarray, side: np.ndarray) -> tuple[np.ndarray, ...]:
    """Per-frame ``(M·M, S·S, M·S)`` with the bench meter's framing."""
    m = mid.astype(np.float64)
    s = side.astype(np.float64)
    n = m.shape[0]
    frame = max(64, min(FRAME_SIZE, n))
    starts = np.arange(0, n - frame + 1, HOP_SIZE)
    if starts.size == 0:
        starts = np.array([0])
        frame = n

    def _sums(x: np.ndarray) -> np.ndarray:
        cs = np.concatenate(([0.0], np.cumsum(x)))
        return np.asarray(cs[starts + frame] - cs[starts])

    return _sums(m * m), _sums(s * s), _sums(m * s)


def correlation_at_side_gain(stats: tuple[np.ndarray, ...], gain: float) -> float:
    """Windowed L/R correlation after scaling the side by ``gain``.

    With ``L = (M + gS)/√2`` and ``R = (M − gS)/√2`` per frame:
    ``L·R = (MM − g²SS)/2`` and ``|L|²|R|² = ((MM + g²SS)² − 4g²MS²)/4``.
    """
    mm, ss, ms = stats
    g2 = gain * gain
    dot = (mm - g2 * ss) / 2.0
    prod = ((mm + g2 * ss) ** 2 - 4.0 * g2 * ms**2) / 4.0
    norm = np.sqrt(np.maximum(prod, 0.0)) + 1e-10
    return float(np.mean(dot / norm))


def guard_correlation(
    audio: np.ndarray, input_correlation: float | None, margin: float
) -> tuple[np.ndarray, dict[str, Any] | None]:
    """Trim the side until the correlation is back to ``input − margin``.

    Returns the input object untouched (and no report) when the audio is not
    stereo, the input correlation is unknown, or the image is within margin.
    """
    if input_correlation is None or audio.ndim != 2 or audio.shape[0] != 2:
        return audio, None
    floor = input_correlation - margin
    mid, side = mid_side_encode(audio)
    stats = frame_stats(mid, side)
    current = correlation_at_side_gain(stats, 1.0)
    if current >= floor:
        return audio, None

    # Correlation falls as the side grows: bisect the gain in [0, 1].
    low, high = 0.0, 1.0
    for _ in range(40):
        gain = (low + high) / 2.0
        if correlation_at_side_gain(stats, gain) >= floor:
            low = gain
        else:
            high = gain
    gain = low
    out = mid_side_decode(mid, side * gain).astype(audio.dtype, copy=False)
    trim_db = float(20.0 * np.log10(gain)) if gain > 0.0 else -120.0
    output_correlation = measure_stereo_correlation(out)
    return out, {
        "input_correlation": round(float(input_correlation), 3),
        "correlation_before_guard": round(current, 3),
        "output_correlation": (
            None if output_correlation is None else round(output_correlation, 3)
        ),
        "side_trim_db": round(trim_db, 2),
    }
