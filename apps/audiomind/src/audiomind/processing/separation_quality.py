"""Separation quality: how much of each stem is residue of another (Bloque 6).

One implementation of the bleed estimate, shared by the quality bench
(``scripts/quality_bench.py``, ``scripts/stems_6s_eval.py``) and the engineer
mix (``processing/engineer_mix.py``), which prefers a conservative mix when the
separation is imperfect (S12: "Si la separación sale con mucho sangrado, Brik
debe detectarlo y preferir una mezcla más conservadora, explicándolo").
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np

#: A stem's energy in a time-frequency bin where another stem is this much
#: louder is counted as leaked (faint residue under a dominant source).
BLEED_MARGIN_DB = 15.0

#: Per-stem bleed (%) from which a separation counts as imperfect.
#: Calibration (bench run 1, 4-stem htdemucs, 13 songs, % of each stem's
#: energy in bins where another stem is >= 15 dB louder): healthy stems read
#: 0.02-2.5 %; stems that are mostly residue read far higher (a voice-only
#: track gives drums 57.7 %, bass 50.4 %, other 82.7 %; an instrumental's
#: vocal stem 4.74 %; one song's "other" 8.75 %). 3 % sits just above the
#: healthy range.
IMPERFECT_SEPARATION_PCT = 3.0


def _power_frames(mono: np.ndarray, start: int, count: int, n_fft: int, hop: int) -> np.ndarray:
    window = np.hanning(n_fft).astype(np.float32)
    frames = []
    for k in range(start, start + count):
        chunk = mono[k * hop : k * hop + n_fft]
        if chunk.shape[0] < n_fft:
            chunk = np.pad(chunk, (0, n_fft - chunk.shape[0]))
        frames.append(chunk * window)
    spectrum = np.fft.rfft(np.asarray(frames, dtype=np.float32), axis=1)
    return np.asarray((np.abs(spectrum) ** 2).astype(np.float32))


def bleed_estimate(stems: Mapping[str, np.ndarray], sr: int, n_fft: int = 2048) -> dict[str, Any]:
    """Share of each stem's energy that sits where another stem dominates.

    An estimate of separation artifacts: energy of stem *i* in time-frequency
    bins where some other stem is ``BLEED_MARGIN_DB`` louder is faint residue
    of that other source (bleed). Disjoint sources score ~0 %. Stems are mono
    arrays or ``(samples, channels)`` arrays (averaged); processed in blocks
    to bound memory.
    """
    del sr  # the estimate is scale-free; kept for a uniform signature
    hop = n_fft // 2
    monos = {
        name: (a.mean(axis=1) if a.ndim == 2 else a).astype(np.float32)
        for name, a in stems.items()
    }
    length = max(m.shape[0] for m in monos.values())
    n_frames = max(1, (length - n_fft) // hop + 1)
    margin = np.float32(10 ** (BLEED_MARGIN_DB / 10))
    leaked = dict.fromkeys(monos, 0.0)
    total = dict.fromkeys(monos, 0.0)
    for start in range(0, n_frames, 256):
        count = min(256, n_frames - start)
        power = {name: _power_frames(m, start, count, n_fft, hop) for name, m in monos.items()}
        for name, p in power.items():
            others = [q for other, q in power.items() if other != name]
            if not others:
                continue
            loudest_other = np.maximum.reduce(others)
            mask = loudest_other >= p * margin
            leaked[name] += float(p[mask].sum())
            total[name] += float(p.sum())
    per_stem = {
        name: round(100.0 * leaked[name] / total[name], 2) if total[name] > 0 else 0.0
        for name in monos
    }
    energy = sum(total.values())
    overall = 100.0 * sum(leaked.values()) / energy if energy > 0 else 0.0
    return {"per_stem_pct": per_stem, "overall_pct": round(overall, 2)}


def imperfect_stems(
    per_stem_pct: Mapping[str, float],
    presence: Mapping[str, bool] | None = None,
) -> dict[str, float]:
    """Stems whose bleed reaches ``IMPERFECT_SEPARATION_PCT``, worst first.

    A stem that is not audible (``presence[name] is False``) is left out: its
    residue cannot be heard, so it says nothing about what the mix would
    expose.
    """
    flagged = {
        name: float(pct)
        for name, pct in per_stem_pct.items()
        if float(pct) >= IMPERFECT_SEPARATION_PCT
        and (presence is None or presence.get(name, True))
    }
    return dict(sorted(flagged.items(), key=lambda item: -item[1]))
