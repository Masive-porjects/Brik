"""Tonal balance against released music (Bloque 5B, IA1/IA2/IA4).

Why this exists
---------------
``verdict.compute_deficiencies`` compares the band meter's SHAPE (energy minus
its own mean) with the genre profiles, the same arithmetic the engine's Match
EQ uses. The meter reports the RMS of FFT bins inside each octave band, i.e. a
spectral *density*. Density falls with frequency for any real music (even pink
noise drops 3 dB per octave), while the profiles sit within a few dB of flat.
So every real song "lacks" 12-15 dB at 10 kHz and has 15-25 dB "too much" at
60-150 Hz, and every Brik proposal hit the same full step (+1.5 dB brightness,
+1.5 dB vocals) whatever the song. Measured on 20 real songs (owner library,
2026-12-06): brightness +1.5 on 20 of 20.

This module measures the same shape against :data:`TYPICAL_SHAPE_DB`, the
median shape of those 20 released/finished songs, so a deviation means "this
song differs from typical released music in this band". The engine's Match EQ
is not touched (that would change every master); only Brik's proposal reads
these numbers.

Assumption, stated: the baseline comes from one library (mostly urban, pop and
electronic). It is a calibration, not a universal truth; it is versioned with
the rules (``RULES_VERSION``) so it can be refit on a larger corpus.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

#: Bands of ``analyzer.TARGET_BANDS_HZ`` (same order).
BANDS_HZ: Final = (60, 150, 400, 1000, 2500, 6000, 10000, 15000)

#: Median band shape (dB, mean-subtracted ``analyze_band_energies``) of 20
#: finished songs. Index-aligned with :data:`BANDS_HZ`.
TYPICAL_SHAPE_DB: Final = (25.3, 16.6, 9.7, 3.2, -4.5, -10.5, -14.8, -22.3)

#: A band this far (dB) from typical released music is worth a move. The
#: spread between finished songs is 2-5 dB per band (interquartile range).
TONE_THRESHOLD_DB: Final = 3.0

#: A deviation this large in two bands or more is a clear imbalance (IA1).
CLEAR_IMBALANCE_DB: Final = 6.0

#: Bands judged for balance: 60 Hz is dominated by the arrangement (808s vs
#: acoustic), 15 kHz by the codec (MP3 cuts near 16 kHz). Neither proves a
#: mix problem on its own.
BALANCE_BANDS_HZ: Final = (150, 400, 1000, 2500, 6000, 10000)


@dataclass(frozen=True)
class ToneDeviation:
    band_hz: int
    #: Positive: more energy than typical released music; negative: less.
    deviation_db: float


def tonal_deviations(band_energies_db: list[float] | None) -> list[ToneDeviation]:
    """Per-band deviation from typical released music, or ``[]`` if unmeasured."""
    if not band_energies_db or len(band_energies_db) < len(BANDS_HZ):
        return []
    energies = [float(value) for value in band_energies_db[: len(BANDS_HZ)]]
    if max(energies) - min(energies) < 1e-6:
        return []  # silence or a flat floor: no shape to judge
    mean = sum(energies) / len(energies)
    # Both sides are shapes (mean-subtracted), so the baseline is centred too.
    typical_mean = sum(TYPICAL_SHAPE_DB) / len(TYPICAL_SHAPE_DB)
    return [
        ToneDeviation(
            band_hz=band,
            deviation_db=round((energy - mean) - (typical - typical_mean), 1),
        )
        for band, energy, typical in zip(BANDS_HZ, energies, TYPICAL_SHAPE_DB, strict=True)
    ]


def deviation_at(deviations: list[ToneDeviation], *bands: int) -> float | None:
    """Mean deviation over ``bands``, or ``None`` when unmeasured."""
    values = [d.deviation_db for d in deviations if d.band_hz in bands]
    if not values:
        return None
    return round(sum(values) / len(values), 1)


def clear_imbalance(deviations: list[ToneDeviation]) -> list[ToneDeviation]:
    """The balance bands past :data:`CLEAR_IMBALANCE_DB`, largest first; a clear
    imbalance needs two or more."""
    far = [
        d
        for d in deviations
        if d.band_hz in BALANCE_BANDS_HZ and abs(d.deviation_db) >= CLEAR_IMBALANCE_DB
    ]
    far.sort(key=lambda d: abs(d.deviation_db), reverse=True)
    return far if len(far) >= 2 else []
