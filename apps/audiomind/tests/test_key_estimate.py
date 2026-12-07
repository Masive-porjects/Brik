"""Cheap key estimate for "Lo que escuché" (Bloque 5C, C1).

One chroma pass over a minute of audio, matched against the Krumhansl key
profiles. It must name the key of a clear chord progression and say "not
sure" (``None``) when there is no tonal centre.
"""

from __future__ import annotations

import numpy as np
import soundfile as sf

from audiomind.analysis.key import estimate_key

SR = 22050


def _tone(freqs: list[float], seconds: float) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return sum(np.sin(2 * np.pi * f * t) for f in freqs) / len(freqs)


def _progression(path, chords: list[list[float]]) -> None:
    audio = np.concatenate([_tone(c, 2.0) for c in chords * 4]) * 0.3
    sf.write(path, audio, SR)


C4, D4, E4, F4, G4, A4, B4 = 261.63, 293.66, 329.63, 349.23, 392.0, 440.0, 493.88


def test_a_c_major_progression_is_c_major(tmp_path) -> None:
    path = tmp_path / "c.wav"
    _progression(path, [[C4, E4, G4], [F4, A4, C4 * 2], [G4, B4, D4 * 2], [C4, E4, G4]])

    key = estimate_key(path)

    assert key is not None
    assert (key.tonic, key.mode) == ("C", "major")
    assert 0.0 < key.confidence <= 1.0


def test_an_a_minor_progression_is_a_minor(tmp_path) -> None:
    path = tmp_path / "am.wav"
    _progression(path, [[A4 / 2, C4, E4], [D4, F4, A4], [E4, G4 * 1.0595, B4], [A4 / 2, C4, E4]])

    key = estimate_key(path)

    assert key is not None
    assert (key.tonic, key.mode) == ("A", "minor")


def test_noise_has_no_key(tmp_path) -> None:
    path = tmp_path / "noise.wav"
    sf.write(path, np.random.default_rng(1).standard_normal(SR * 8) * 0.1, SR)

    assert estimate_key(path) is None


def test_an_unreadable_file_has_no_key(tmp_path) -> None:
    path = tmp_path / "broken.wav"
    path.write_bytes(b"not audio")

    assert estimate_key(path) is None
