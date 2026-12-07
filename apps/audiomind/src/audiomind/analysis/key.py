"""A cheap key estimate (Bloque 5C, C1 "Lo que escuché").

One STFT chroma pass over at most a minute of audio (from 30 s in, where the
song has usually started), averaged, then correlated with the 24 rotations of
the Krumhansl-Kessler major and minor profiles. About a second of CPU for a
whole song, so it runs when the proposal is asked for, not at upload.

It is an ESTIMATE and the card says so: the user can correct it. When no key
stands out (noise, drums only, atonal material) it returns ``None`` instead of
a guess.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np

PITCHES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

# Krumhansl & Kessler (1982) probe-tone profiles, tonic first.
_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

#: Below this correlation with the best key, there is no clear tonal centre.
MIN_CORRELATION = 0.6
#: The best key must beat the runner-up (other than its relative) by this much.
MIN_MARGIN = 0.02

EXCERPT_OFFSET_S = 30.0
EXCERPT_SECONDS = 60.0
SR = 22050


@dataclass(frozen=True)
class KeyEstimate:
    tonic: str
    mode: Literal["major", "minor"]
    #: Correlation with the key profile, 0..1.
    confidence: float


def _chroma(path: Path) -> np.ndarray | None:
    import librosa

    try:
        duration = librosa.get_duration(path=str(path))
    except Exception:
        return None
    offset = EXCERPT_OFFSET_S if duration > EXCERPT_OFFSET_S + 20.0 else 0.0
    try:
        y, sr = librosa.load(str(path), sr=SR, mono=True, offset=offset, duration=EXCERPT_SECONDS)
    except Exception:
        return None
    if y.size < SR or not np.any(np.abs(y) > 1e-4):
        return None
    chroma = librosa.feature.chroma_stft(y=y, sr=sr)
    profile = chroma.mean(axis=1)
    return profile if np.ptp(profile) > 1e-9 else None


def key_from_chroma(profile: np.ndarray) -> KeyEstimate | None:
    """The best of the 24 keys for a 12-bin chroma profile, or ``None``."""
    scores: list[tuple[float, int, str]] = []
    for mode, template in (("major", _MAJOR), ("minor", _MINOR)):
        for tonic in range(12):
            r = float(np.corrcoef(profile, np.roll(template, tonic))[0, 1])
            scores.append((r, tonic, mode))
    scores.sort(reverse=True)
    best_r, tonic, mode = scores[0]
    # The relative key shares the notes; only an unrelated runner-up that is
    # nearly as good makes the estimate ambiguous.
    relative = (tonic + 9) % 12 if mode == "major" else (tonic + 3) % 12
    other_mode = "minor" if mode == "major" else "major"
    runner = next(r for r, t, m in scores[1:] if not (t == relative and m == other_mode))
    if not np.isfinite(best_r) or best_r < MIN_CORRELATION or best_r - runner < MIN_MARGIN:
        return None
    return KeyEstimate(tonic=PITCHES[tonic], mode=mode, confidence=round(best_r, 2))  # type: ignore[arg-type]


def estimate_key(path: str | Path) -> KeyEstimate | None:
    """The song's likely key, or ``None`` when unreadable or not tonal."""
    profile = _chroma(Path(path))
    return None if profile is None else key_from_chroma(profile)
