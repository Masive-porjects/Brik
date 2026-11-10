"""Short mix preview — pick the densest window instead of paying the full mix.

The full ``build_mix`` pipeline (Demucs split + routing + analysis) is the
expensive part of a mix. Before committing to it, the Studio offers a cheap
A/B: the ~20 s passage with the highest RMS is rendered through the SAME
pipeline and compared against the same window of the original.

This module owns only the windowing decision and the source WAV write. It is
deliberately free of FastAPI and of the mix engine so the selection is a pure,
unit-testable function of the audio.

The window is written to a DERIVED session id (``{sid}__preview``) by the API
layer, so the preview can never overwrite ``outputs/{sid}_mix.wav``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

#: Default preview length. Long enough to judge balance, short enough that the
#: Demucs split stays cheap compared with the full track.
PREVIEW_SECONDS = 20.0

#: How far apart candidate window starts are evaluated (seconds). Half a
#: second is finer than any musical passage the preview needs to find.
_WINDOW_HOP_SECONDS = 0.5


def find_densest_window(
    mono: np.ndarray, sr: int, seconds: float = PREVIEW_SECONDS
) -> tuple[int, int]:
    """Return ``(start_sample, end_sample)`` of the highest-RMS window.

    Energy is summed over every candidate start (hop = 0.5 s) with a
    cumulative-sum trick, so the choice is exact for that hop and linear in
    the signal length. A signal shorter than the window uses the whole file,
    and the window never exceeds the signal.

    Args:
        mono: 1-D mono signal.
        sr: Sample rate in Hz.
        seconds: Desired window length.

    Returns:
        Half-open ``[start, end)`` sample indices.
    """
    samples = np.asarray(mono, dtype=np.float64).reshape(-1)
    total = int(samples.size)
    win = max(1, int(round(seconds * sr)))
    if total <= win:
        return 0, total

    energy = np.concatenate(([0.0], np.cumsum(np.square(samples))))
    hop = max(1, int(round(_WINDOW_HOP_SECONDS * sr)))
    starts = np.arange(0, total - win + 1, hop)
    if starts.size == 0:
        return 0, win
    sums = energy[starts + win] - energy[starts]
    best = int(starts[int(np.argmax(sums))])
    return best, best + win


def write_preview_source(
    input_path: str | Path,
    output_path: str | Path,
    seconds: float = PREVIEW_SECONDS,
) -> dict[str, Any]:
    """Write the densest ``seconds`` window of ``input_path`` as a 24-bit WAV.

    Decodes once with librosa, keeps the ORIGINAL channel layout (the mix
    engine needs the real stereo image), and reports the chosen window in
    seconds so the client can show it and A/B the same region.

    Returns:
        ``{"start_seconds": float, "duration_seconds": float}``.
    """
    import librosa
    import soundfile as sf

    y, sr = librosa.load(str(input_path), sr=None, mono=False)
    sr = int(sr)
    mono = librosa.to_mono(y) if y.ndim > 1 else np.asarray(y)
    start, end = find_densest_window(mono, sr, seconds=seconds)

    segment = y[..., start:end] if y.ndim > 1 else y[start:end]
    blocks = segment.T if segment.ndim > 1 else segment
    sf.write(str(output_path), blocks, sr, subtype="PCM_24")

    return {
        "start_seconds": round(start / sr, 3),
        "duration_seconds": round((end - start) / sr, 3),
    }
