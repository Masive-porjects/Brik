"""Music information retrieval (MIR): key, chords and sections.

This module answers *what is this song*, not *how does it sound*. It is
deliberately independent from :func:`audiomind.analysis.analyzer.analyze_audio`:

* ``analyze_audio`` runs on every upload, on each of the four stems inside
  ``mix_engine``, inside every mastering job and in the agent loop. Adding
  CQT/CENS work there would tax all of those paths.
* MIR is enrichment, not a gating metric. A caller asks for it explicitly,
  which is why the public entry points live here and the HTTP surface is a
  single read-only route.

The methods are classical, deterministic and dependency-free beyond librosa:

* **key** — Krumhansl-Schmuckler profiles scored by Pearson correlation
  against a time-averaged chroma. Confidence is the margin over the runner-up,
  so an ambiguous aggregate (relative major/minor) honestly reports low
  confidence instead of inventing certainty.
* **chords** — 24 triad templates (12 major, 12 minor) scored by cosine
  similarity over beat-synchronous CENS, then majority-smoothed and merged.
* **sections** — Foote checkerboard novelty over a beat-synchronous
  self-similarity matrix, with short-run merging and a similarity-based label
  (so a repeated block gets its letter back).

Honest limitations, documented on purpose: triads only (no sevenths or
inversions), one global key per song (no modulations), and section roles are
an energy/position heuristic, not a trained classifier.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import librosa
import numpy as np

from audiomind.models.audio import (
    ChordSegment,
    MusicInfo,
    MusicKey,
    SongSection,
)

#: MIR sample rate. Chroma does not need the session rate: 22.05 kHz is
#: 4x cheaper than 96 kHz and loses nothing for pitch-class content.
SR = 22050
HOP = 512

_PITCH_NAMES: tuple[str, ...] = (
    "C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B",
)

#: Krumhansl-Schmuckler key profiles (Krumhansl 1990), C-rooted.
_KS_MAJOR = np.array(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
    dtype=np.float64,
)
_KS_MINOR = np.array(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
    dtype=np.float64,
)

_MAJOR_TRIAD = (0, 4, 7)
_MINOR_TRIAD = (0, 3, 7)

#: Allowed section roles, mirroring :class:`SongSection.role`.
SectionRole = Literal["intro", "verse", "chorus", "bridge", "outro", "section", "silence"]

#: Cosine similarity below which a segment is reported as "N" (no chord).
_MIN_CHORD_SIM = 0.40

#: Minimum run length (in beat segments) a section must have to survive.
_MIN_SECTION_RUN = 4

#: Cosine similarity above which two non-adjacent sections share a label.
_SECTION_LABEL_SIM = 0.90

#: Weight of the loudness row in the section feature matrix. Verses and
#: choruses usually differ in arrangement energy even when the harmony is
#: identical, and CENS alone is loudness-invariant (it normalizes every frame).
_ENERGY_WEIGHT = 0.5

#: Nov-2018 silence guard: below this peak amplitude the file is silent.
_SILENCE_PEAK = 1e-6


def _build_chord_templates() -> tuple[list[str], np.ndarray]:
    labels: list[str] = []
    rows: list[np.ndarray] = []
    for root in range(12):
        for quality, intervals in (("maj", _MAJOR_TRIAD), ("min", _MINOR_TRIAD)):
            vector = np.zeros(12, dtype=np.float64)
            for semitones in intervals:
                vector[(root + semitones) % 12] = 1.0
            vector /= np.linalg.norm(vector)
            labels.append(
                _PITCH_NAMES[root] if quality == "maj" else f"{_PITCH_NAMES[root]}m"
            )
            rows.append(vector)
    return labels, np.stack(rows)


_CHORD_LABELS, _CHORD_TEMPLATES = _build_chord_templates()


# ════════════════════════
# Small numeric helpers
# ════════════════════════


def _unknown_key() -> MusicKey:
    return MusicKey(key_name="unknown", tonic_pc=None, mode=None, confidence=0.0)


def _pearson(a: np.ndarray, b: np.ndarray) -> float:
    """Pearson correlation, 0.0 when either vector is constant."""
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    a = a - a.mean()
    b = b - b.mean()
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denominator < 1e-12:
        return 0.0
    return float(np.dot(a, b) / denominator)


def _rms_db(signal: np.ndarray) -> float:
    if signal.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(signal, dtype=np.float64))))
    return float(20.0 * np.log10(max(rms, 1e-12)))


def _normalize(values: np.ndarray) -> np.ndarray:
    low = float(np.min(values))
    high = float(np.max(values))
    if high - low < 1e-9:
        return np.zeros_like(values)
    return (values - low) / (high - low)


# ════════════════════════
# Beat / segmentation
# ════════════════════════


def _beat_track(y: np.ndarray, sr: int) -> tuple[float, np.ndarray]:
    """Return ``(tempo_bpm, beat_frames)`` tolerating librosa's array tempo."""
    tempo, beats = librosa.beat.beat_track(y=y, sr=sr, hop_length=HOP)
    tempo_values = np.asarray(tempo, dtype=np.float64).reshape(-1)
    tempo_bpm = float(tempo_values[0]) if tempo_values.size else 0.0
    return tempo_bpm, np.asarray(beats, dtype=int).reshape(-1)


def _segment_boundaries(
    y: np.ndarray, sr: int, n_frames: int
) -> tuple[np.ndarray, np.ndarray]:
    """Frame boundaries and their times for the analysis segments.

    Beat-synchronous when the tracker finds enough beats; otherwise fixed
    one-second blocks. The fallback is what keeps pads, drones and very short
    clips analyzable instead of returning nothing.
    """
    try:
        _, beats = _beat_track(y, sr)
        beats = beats[(beats > 0) & (beats < n_frames)]
    except Exception:  # noqa: BLE001 - librosa raises several types on tiny input
        beats = np.array([], dtype=int)

    if len(beats) >= 4:
        # The tracker can start emitting beats only once the loudest material
        # begins (a quiet intro has too little spectral flux). Extrapolate the
        # median period across the uncovered head and tail so the grid still
        # spans the whole track instead of collapsing the intro into one block.
        period = int(np.median(np.diff(beats)))
        if period > 0:
            head = np.arange(beats[0] - period, 0, -period)[::-1]
            tail = np.arange(beats[-1] + period, n_frames, period)
            beats = np.concatenate((head, beats, tail))
        bounds = np.concatenate(([0], beats, [n_frames]))
    else:
        step = max(1, int(round(1.0 * sr / HOP)))
        bounds = np.arange(0, n_frames + 1, step)
        if bounds.size == 0 or bounds[-1] != n_frames:
            bounds = np.append(bounds, n_frames)

    bounds = np.unique(bounds.astype(int))
    times = librosa.frames_to_time(bounds, sr=sr, hop_length=HOP)
    # Chroma frames can run past the signal (CQT padding). The track ends at
    # len(y)/sr, and every consumer reports times against that exact end.
    if times.size:
        times[-1] = len(y) / sr
    return bounds, times


def _segment_matrix(features: np.ndarray, bounds: np.ndarray) -> np.ndarray:
    """Median-pool ``features`` between boundaries and L2-normalize columns."""
    columns: list[np.ndarray] = []
    for start, end in zip(bounds[:-1], bounds[1:], strict=True):
        if end <= start:
            columns.append(np.zeros(features.shape[0], dtype=np.float64))
        else:
            columns.append(np.median(features[:, start:end], axis=1))
    matrix = np.stack(columns, axis=1) if columns else np.zeros((features.shape[0], 0))
    norms = np.linalg.norm(matrix, axis=0, keepdims=True)
    normalized: np.ndarray = matrix / np.maximum(norms, 1e-9)
    return normalized


# ════════════════════════
# Key
# ════════════════════════


def detect_key(chroma: np.ndarray) -> MusicKey:
    """Estimate one global key from a chromagram.

    Args:
        chroma: ``(12, n_frames)`` chromagram.

    Returns:
        A :class:`MusicKey`. ``key_name`` is ``"unknown"`` when the chroma is
        empty or flat, instead of guessing.
    """
    chroma = np.asarray(chroma, dtype=np.float64)
    if chroma.size == 0:
        return _unknown_key()

    profile = np.nan_to_num(chroma.mean(axis=1))
    if float(profile.sum()) <= 1e-9:
        return _unknown_key()

    scores: list[tuple[float, int, Literal["major", "minor"]]] = []
    for tonic in range(12):
        scores.append((_pearson(profile, np.roll(_KS_MAJOR, tonic)), tonic, "major"))
        scores.append((_pearson(profile, np.roll(_KS_MINOR, tonic)), tonic, "minor"))

    scores.sort(key=lambda item: item[0], reverse=True)
    best_r, tonic, mode = scores[0]
    runner_up_r = scores[1][0]

    if not np.isfinite(best_r):
        return _unknown_key()

    confidence = float(np.clip((best_r - runner_up_r) / 0.5, 0.0, 1.0))
    return MusicKey(
        key_name=f"{_PITCH_NAMES[tonic]} {mode}",
        tonic_pc=tonic,
        mode=mode,
        confidence=round(confidence, 3),
    )


# ════════════════════════
# Chords
# ════════════════════════


def _majority_filter(labels: list[str]) -> list[str]:
    """Adopt a neighbour label when both neighbours agree and the centre differs."""
    if len(labels) < 3:
        return list(labels)
    filtered = list(labels)
    for index in range(1, len(labels) - 1):
        left, centre, right = labels[index - 1], labels[index], labels[index + 1]
        if left == right and centre != left:
            filtered[index] = left
    return filtered


def _merge_chord_runs(
    bounds: np.ndarray,
    times: np.ndarray,
    labels: list[str],
    confidences: list[float],
) -> list[ChordSegment]:
    segments: list[ChordSegment] = []
    start = 0
    for index in range(1, len(labels) + 1):
        if index == len(labels) or labels[index] != labels[start]:
            segments.append(
                ChordSegment(
                    start_s=round(float(times[start]), 3),
                    end_s=round(float(times[index]), 3),
                    label=labels[start],
                    confidence=round(float(np.mean(confidences[start:index])), 3),
                )
            )
            start = index
    return segments


def detect_chords(y: np.ndarray, sr: int, cens: np.ndarray) -> list[ChordSegment]:
    """Estimate chord segments from a CENS chromagram.

    Args:
        y: Mono signal, used only for beat tracking.
        sr: Sample rate of ``y``.
        cens: ``(12, n_frames)`` CENS chromagram.

    Returns:
        Contiguous, time-ordered :class:`ChordSegment` list. Triads only.
    """
    cens = np.asarray(cens, dtype=np.float64)
    n_frames = cens.shape[1] if cens.ndim == 2 else 0
    if n_frames == 0:
        return []

    bounds, times = _segment_boundaries(y, sr, n_frames)
    if len(bounds) < 2:
        return []

    labels: list[str] = []
    confidences: list[float] = []
    for start, end in zip(bounds[:-1], bounds[1:], strict=True):
        if end <= start:
            labels.append("N")
            confidences.append(0.0)
            continue
        vector = np.median(cens[:, start:end], axis=1)
        norm = float(np.linalg.norm(vector))
        if norm < 1e-9:
            labels.append("N")
            confidences.append(0.0)
            continue
        similarities = _CHORD_TEMPLATES @ (vector / norm)
        best = int(np.argmax(similarities))
        similarity = float(np.clip(similarities[best], 0.0, 1.0))
        labels.append(_CHORD_LABELS[best] if similarity >= _MIN_CHORD_SIM else "N")
        confidences.append(similarity)

    return _merge_chord_runs(bounds, times, _majority_filter(labels), confidences)


# ════════════════════════
# Sections
# ════════════════════════


def _section_features(y: np.ndarray, cens: np.ndarray) -> np.ndarray:
    """CENS plus a loudness row aligned to the same frame grid.

    The energy row is z-scored so a quiet block and a loud block with the same
    pitch content stop looking identical to the self-similarity matrix.
    """
    n_frames = cens.shape[1]
    energy = librosa.feature.rms(y=y, frame_length=2048, hop_length=HOP)[0]
    if energy.size < n_frames:
        energy = np.pad(energy, (0, n_frames - energy.size), mode="edge")
    else:
        energy = energy[:n_frames]

    energy_db = 20.0 * np.log10(np.maximum(energy, 1e-10))
    deviation = float(energy_db.std())
    energy_row = (energy_db - energy_db.mean()) / (deviation if deviation > 1e-9 else 1.0)
    return np.vstack([cens, _ENERGY_WEIGHT * energy_row[None, :]])


def _foote_novelty(ssm: np.ndarray, kernel_size: int = 8) -> np.ndarray:
    """Checkerboard-kernel novelty over a self-similarity matrix."""
    n = ssm.shape[0]
    half = kernel_size // 2
    if n < kernel_size:
        return np.zeros(n, dtype=np.float64)

    # Checkerboard: +1 on the diagonal quadrants (a block against itself,
    # which is similar) and -1 on the cross quadrants (before against after,
    # which differ at a boundary). This is what makes novelty peak exactly at
    # a change and stay near zero inside a block. The inverse kernel reports
    # block interiors as boundaries.
    kernel = np.zeros((kernel_size, kernel_size), dtype=np.float64)
    kernel[:half, :half] = 1.0
    kernel[half:, half:] = 1.0
    kernel[:half, half:] = -1.0
    kernel[half:, :half] = -1.0

    novelty = np.zeros(n, dtype=np.float64)
    for index in range(half, n - half):
        window = ssm[index - half : index + half, index - half : index + half]
        novelty[index] = float(np.sum(window * kernel))
    return _normalize(novelty)


def _merge_short_runs(cuts: list[int], total: int, min_len: int) -> list[int]:
    """Drop cut points that would create a run shorter than ``min_len``."""
    ordered = sorted({cut for cut in cuts if 0 <= cut <= total})
    if not ordered or ordered[0] != 0:
        ordered.insert(0, 0)
    if ordered[-1] != total:
        ordered.append(total)

    merged = [ordered[0]]
    for cut in ordered[1:]:
        if cut - merged[-1] >= min_len:
            merged.append(cut)
    if merged[-1] != total:
        if total - merged[-1] < min_len and len(merged) > 1:
            merged[-1] = total
        else:
            merged.append(total)
    return merged


def _assign_roles(sections: list[SongSection], total_duration: float) -> list[SectionRole]:
    """Heuristic roles from energy and position.

    A chorus is a section within 1.5 dB of the loudest one, but only when the
    track has real dynamic range (>= 3 dB). Without that guard a flat song
    would label every section as a chorus. ``intro``/``outro`` apply only to a
    short *quiet* edge: a loud final block is a chorus, not an outro.
    """
    count = len(sections)
    if count == 1:
        return ["section"]

    energies = [section.energy_db for section in sections]
    peak = max(energies)
    dynamic = peak - min(energies)
    chorus_floor = peak - 1.5 if dynamic >= 3.0 else peak + 1.0  # unreachable when flat

    roles: list[SectionRole] = []
    for index, section in enumerate(sections):
        duration = section.end_s - section.start_s
        short_edge = count > 2 and duration <= 0.25 * max(total_duration, 1e-9)
        is_chorus = section.energy_db >= chorus_floor
        if index == 0 and short_edge and not is_chorus:
            roles.append("intro")
        elif index == count - 1 and short_edge and not is_chorus:
            roles.append("outro")
        elif is_chorus:
            roles.append("chorus")
        else:
            roles.append("verse")
    return roles


def _label_sections(matrix: np.ndarray, cuts: list[int]) -> list[str]:
    """Give repeated blocks the same letter via centroid cosine similarity."""
    labels: list[str] = []
    representatives: list[np.ndarray] = []
    for index in range(len(cuts) - 1):
        start, end = cuts[index], cuts[index + 1]
        centroid = matrix[:, start:end].mean(axis=1)
        norm = float(np.linalg.norm(centroid))
        centroid = centroid / norm if norm > 1e-9 else centroid

        assigned: str | None = None
        for label, representative in zip(labels, representatives, strict=True):
            if float(np.dot(centroid, representative)) >= _SECTION_LABEL_SIM:
                assigned = label
                break
        if assigned is None:
            assigned = chr(ord("A") + len(representatives))
            representatives.append(centroid)
        labels.append(assigned)
    return labels


def detect_sections(
    y: np.ndarray, sr: int, cens: np.ndarray, duration: float
) -> list[SongSection]:
    """Estimate structural sections from a CENS chromagram.

    Args:
        y: Mono signal, used for beat tracking and per-section energy.
        sr: Sample rate of ``y``.
        cens: ``(12, n_frames)`` CENS chromagram.
        duration: Track duration in seconds.

    Returns:
        Time-ordered :class:`SongSection` list covering ``[0, duration]``.
    """
    duration = max(float(duration), 0.0)
    cens = np.asarray(cens, dtype=np.float64)
    n_frames = cens.shape[1] if cens.ndim == 2 else 0

    if n_frames == 0 or duration <= 0.0:
        return [
            SongSection(
                start_s=0.0,
                end_s=round(duration, 3),
                label="A",
                role="section",
                energy_db=round(_rms_db(y), 1),
            )
        ]

    bounds, times = _segment_boundaries(y, sr, n_frames)
    if len(bounds) < 3:
        return [
            SongSection(
                start_s=0.0,
                end_s=round(duration, 3),
                label="A",
                role="section",
                energy_db=round(_rms_db(y), 1),
            )
        ]

    matrix = _segment_matrix(_section_features(y, cens), bounds)
    similarity = matrix.T @ matrix
    novelty = _foote_novelty(similarity)

    peaks = (
        librosa.util.peak_pick(
            novelty,
            pre_max=3,
            post_max=3,
            pre_avg=8,
            post_avg=8,
            delta=0.05,
            wait=4,
        )
        if novelty.size
        else np.array([], dtype=int)
    )

    total_segments = matrix.shape[1]
    cuts = _merge_short_runs(
        [0, *[int(peak) for peak in peaks], total_segments],
        total=total_segments,
        min_len=_MIN_SECTION_RUN,
    )
    if len(cuts) < 2:
        cuts = [0, total_segments]

    labels = _label_sections(matrix, cuts)

    sections: list[SongSection] = []
    for index in range(len(cuts) - 1):
        start_segment, end_segment = cuts[index], cuts[index + 1]
        start_s = round(float(times[start_segment]), 3)
        end_s = round(float(times[end_segment]), 3)
        start_sample = int(start_s * sr)
        end_sample = int(end_s * sr)
        sections.append(
            SongSection(
                start_s=start_s,
                end_s=end_s,
                label=labels[index],
                role="section",
                energy_db=round(_rms_db(y[start_sample:end_sample]), 1),
            )
        )

    for section, role in zip(sections, _assign_roles(sections, duration), strict=True):
        section.role = role

    return sections


# ════════════════════════
# Public entry points
# ════════════════════════


def _degenerate_info(
    signal: np.ndarray, duration: float, role: Literal["silence", "section"]
) -> MusicInfo:
    """Result for audio that cannot carry musical information."""
    return MusicInfo(
        key=_unknown_key(),
        chords=[],
        sections=[
            SongSection(
                start_s=0.0,
                end_s=round(duration, 3),
                label="A",
                role=role,
                energy_db=round(_rms_db(signal), 1),
            )
        ],
        tempo_bpm=0.0,
        duration_seconds=round(duration, 3),
    )


def analyze_music_signal(y: np.ndarray, sr: int = SR) -> MusicInfo:
    """Run the full MIR pass on an in-memory signal.

    Args:
        y: Mono (or multi-channel, mixed down) signal.
        sr: Sample rate of ``y``.

    Returns:
        A :class:`MusicInfo`. Silence returns an explicit ``unknown`` key, no
        chords and one ``silence`` section instead of fabricated values.
    """
    signal = np.asarray(y, dtype=np.float32)
    if signal.ndim > 1:
        signal = librosa.to_mono(signal)
    signal = np.nan_to_num(signal)
    sr = int(sr)
    duration = float(len(signal) / sr) if sr > 0 else 0.0

    if signal.size == 0 or float(np.max(np.abs(signal))) <= _SILENCE_PEAK:
        return _degenerate_info(signal, duration, "silence")

    # Sub-half-second audio has no stable chroma: the CQT warns and folds
    # octaves. Report the duration and stay honest about the rest.
    if len(signal) < int(0.5 * sr):
        return _degenerate_info(signal, duration, "section")

    try:
        chroma = librosa.feature.chroma_cqt(y=signal, sr=sr, hop_length=HOP)
        # librosa 1.0.0: chroma_cens(C=chroma) collapses the first three pitch
        # bins (verified against a pure C-major triad). Passing the signal
        # makes CENS build its own CQT and returns the correct [C, E, G].
        cens = librosa.feature.chroma_cens(
            y=signal, sr=sr, hop_length=HOP, win_len_smooth=9
        )
    except Exception:  # noqa: BLE001 - tiny or pathological input
        chroma = np.zeros((12, 0), dtype=np.float64)
        cens = np.zeros((12, 0), dtype=np.float64)

    try:
        tempo_bpm, _ = _beat_track(signal, sr)
    except Exception:  # noqa: BLE001
        tempo_bpm = 0.0

    return MusicInfo(
        key=detect_key(chroma),
        chords=detect_chords(signal, sr, cens),
        sections=detect_sections(signal, sr, cens, duration),
        tempo_bpm=round(tempo_bpm, 1),
        duration_seconds=round(duration, 3),
    )


def analyze_music(file_path: str | Path) -> MusicInfo:
    """Analyze an audio file. Cached by resolved path and mtime.

    The cache keeps repeated UI requests from re-running a CQT. It is bounded
    (16 entries) and keyed by ``st_mtime_ns`` so a replaced file misses.
    """
    path = Path(file_path)
    stat = path.stat()
    return _analyze_music_cached(str(path.resolve()), stat.st_mtime_ns)


@lru_cache(maxsize=16)
def _analyze_music_cached(resolved_path: str, _mtime_ns: int) -> MusicInfo:
    signal, sr = librosa.load(resolved_path, sr=SR, mono=True)
    return analyze_music_signal(signal, int(sr))
