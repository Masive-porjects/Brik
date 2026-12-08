"""Pre-delivery quality check of a master (Bloque 6 Q4).

Every master is checked before it is written: clipping, true peak over the
ceiling the master used, excessive change of spectral balance, extreme loss of
dynamics and two cheap estimates of audible artifacts. What is deterministic
and safe is corrected (clipped samples / a true peak over the ceiling: the
true-peak limiter runs again at that ceiling and the master is re-checked);
everything else leaves the sound untouched and is said to the user, in Spanish.

Every check is a small pure function returning ``(check, warning)``: the
structured record ``{"name", "passed", "value", "limit", "corrected"}`` and a
user-facing Spanish warning, or ``None`` when the check passed. The engine
only calls :func:`run_delivery_qc`, behind ``settings.delivery_qc``.

Estimated artifacts (documented choices, both deterministic and cheap):

* ``limiter_pinned``: share of the (non-quiet) 50 ms frames whose sample peak
  sits within :data:`LIMITER_PINNED_TOLERANCE_DB` of the ceiling. A limiter
  working through most of the song is where distortion and pumping are heard.
* ``hf_hash``: energy above 16 kHz (relative to the program loudness) rising
  far above the input's. New energy up there that the input did not have is
  the signature of aliasing / saturation hash.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from audiomind.analysis.analyzer import TARGET_BANDS_HZ, band_energies_dbfs
from audiomind.processing.loudness import integrated_loudness, true_peak_db
from audiomind.processing.truepeak import calculate_crest_factor, true_peak_limit

#: A sample at or over this magnitude is a clipped sample (full scale, with
#: the float rounding a 24-bit PCM writer cannot represent anyway).
CLIP_LEVEL = 0.9999

#: Measured true peak may exceed the ceiling by this much before the check
#: fails: the limiter oversamples 8x, the meter 4x, and 16-bit dither adds a
#: few LSB; anything beyond is a real overshoot.
TRUE_PEAK_TOLERANCE_DB = 0.1

#: Ceiling a passthrough (no limiter ran) is measured against: full scale.
PASSTHROUGH_CEILING_DB = 0.0

#: An octave band whose loudness-normalised level moved more than this
#: (either way) is an excessive change of spectral balance. 6 dB is a broad
#: EQ move on a whole octave: mastering EQ rarely goes past 3 dB.
SPECTRAL_MAX_DELTA_DB = 6.0

#: Bands quieter than this relative to the program loudness, in both input
#: and output, are inaudible and ignored (no noise-floor false alarms).
SPECTRAL_AUDIBLE_FLOOR_DB = -50.0

#: Analysis segment length (s) and maximum number of evenly spaced segments
#: the spectrum is averaged over: bounds memory and time on long songs.
SPECTRAL_SEGMENT_S = 5.0
SPECTRAL_MAX_SEGMENTS = 12

#: Crest factor (peak/RMS, dB) under which a master is crushed...
CREST_FLOOR_DB = 6.0
#: ...or the most crest a master may lose against its input.
CREST_MAX_DROP_DB = 10.0
#: A master is never blamed for less than this drop (an input that already
#: arrives squashed and is left alone passes).
CREST_MIN_BLAMED_DROP_DB = 1.0

#: Frame length (s) for the limiter activity estimate.
LIMITER_FRAME_S = 0.05
#: A frame peaking within this distance of the ceiling is "pinned".
LIMITER_PINNED_TOLERANCE_DB = 0.5
#: Frames quieter than ceiling minus this are not counted (intros, fades).
LIMITER_ACTIVE_RANGE_DB = 20.0
#: Share of active frames pinned at the ceiling above which the limiter is
#: estimated to be audible.
LIMITER_PINNED_MAX_FRACTION = 0.5

#: Lower edge (Hz) of the hash band; ``band_energies_dbfs`` takes a centre
#: frequency and spans centre/1.414 .. centre*1.414 (capped at Nyquist).
HF_HASH_LOW_HZ = 16000
_HF_HASH_CENTRE_HZ = int(round(HF_HASH_LOW_HZ * 1.414))
#: Rise (dB) of the >16 kHz share over the input's that fails the check.
HF_HASH_MAX_RISE_DB = 10.0
#: The >16 kHz share must also reach this level (relative to the program
#: loudness) to be audible at all; dither noise shaping stays far below.
HF_HASH_AUDIBLE_FLOOR_DB = -60.0


def _num(value: float, digits: int = 1) -> str:
    """Spanish number formatting, as ``shortfall_warning`` does."""
    return f"{value:.{digits}f}".replace(".", ",").replace("-", "−")


def _check(
    name: str, passed: bool, value: float | int | None, limit: float | int
) -> dict[str, Any]:
    return {
        "name": name,
        "passed": bool(passed),
        "value": value,
        "limit": limit,
        "corrected": False,
    }


def _as_2d(audio: np.ndarray) -> np.ndarray:
    x = np.asarray(audio)
    return x[np.newaxis, :] if x.ndim == 1 else x


def _band_label(freq_hz: int) -> str:
    if freq_hz < 1000:
        return f"{freq_hz} Hz"
    khz = freq_hz / 1000.0
    return f"{khz:g} kHz".replace(".", ",")


# ── clipping ────────────────────────────────────────────────────────────


def clipping_stats(audio: np.ndarray) -> tuple[int, int]:
    """Clipped samples (any channel) and the longest run of consecutive ones."""
    clipped = np.abs(_as_2d(audio)) >= CLIP_LEVEL
    count = int(clipped.sum())
    if count == 0:
        return 0, 0
    longest = 0
    for row in clipped:
        padded = np.concatenate(([False], row, [False])).astype(np.int8)
        edges = np.diff(padded)
        starts = np.flatnonzero(edges == 1)
        ends = np.flatnonzero(edges == -1)
        if starts.size:
            longest = max(longest, int((ends - starts).max()))
    return count, longest


def check_clipping(audio: np.ndarray) -> tuple[dict[str, Any], str | None]:
    count, longest = clipping_stats(audio)
    check = _check("clipping", count == 0, count, 0)
    if count == 0:
        return check, None
    return check, (
        f"El master tiene {count} muestras saturadas (hasta {longest} seguidas); "
        "puede oírse como un chasquido o distorsión."
    )


# ── true peak ───────────────────────────────────────────────────────────


def check_true_peak(
    audio: np.ndarray, sr: int, ceiling_db: float
) -> tuple[dict[str, Any], str | None]:
    tp = float(true_peak_db(audio, sr))
    passed = (not np.isfinite(tp)) or tp <= ceiling_db + TRUE_PEAK_TOLERANCE_DB
    value = round(tp, 2) if np.isfinite(tp) else None
    check = _check("true_peak", passed, value, round(float(ceiling_db), 2))
    if passed:
        return check, None
    return check, (
        f"El pico real del master quedó en {_num(tp, 2)} dBTP, por encima del "
        f"techo de {_num(ceiling_db, 2)} dBTP; puede distorsionar al convertirse "
        "a MP3/AAC en las plataformas."
    )


# ── spectral balance ────────────────────────────────────────────────────


def _segments(n: int, sr: int) -> list[slice]:
    """Evenly spaced analysis windows (the same ones for input and output)."""
    seg = int(SPECTRAL_SEGMENT_S * sr)
    if n <= seg:
        return [slice(0, n)]
    count = int(min(SPECTRAL_MAX_SEGMENTS, max(1, n // seg)))
    starts = np.linspace(0, n - seg, count).astype(int)
    return [slice(int(s), int(s) + seg) for s in starts]


def _band_profile(audio: np.ndarray, sr: int, bands_hz: list[int]) -> np.ndarray:
    """Band levels (dB), power-averaged over the analysis segments.

    Reuses the analyzer's ``band_energies_dbfs`` meter on bounded segments so a
    long song never needs one huge FFT.
    """
    mono = np.mean(_as_2d(audio), axis=0)
    powers = [
        10.0 ** (np.asarray(band_energies_dbfs(mono[s], sr, bands_hz)) / 10.0)
        for s in _segments(mono.shape[-1], sr)
    ]
    return np.asarray(10.0 * np.log10(np.mean(powers, axis=0)))


def _relative_profile(
    audio: np.ndarray, sr: int, bands_hz: list[int]
) -> np.ndarray | None:
    """Band levels relative to the integrated loudness (shape only)."""
    lufs = float(integrated_loudness(audio, sr))
    if not np.isfinite(lufs):
        return None
    return _band_profile(audio, sr, bands_hz) - lufs


def check_spectral_balance(
    reference: np.ndarray, master: np.ndarray, sr: int
) -> tuple[dict[str, Any], str | None]:
    bands = list(TARGET_BANDS_HZ)
    before = _relative_profile(reference, sr, bands)
    after = _relative_profile(master, sr, bands)
    if before is None or after is None:
        return _check("spectral_balance", True, None, SPECTRAL_MAX_DELTA_DB), None
    audible = np.maximum(before, after) >= SPECTRAL_AUDIBLE_FLOOR_DB
    delta = np.where(audible, after - before, 0.0)
    worst = int(np.argmax(np.abs(delta)))
    moved = float(delta[worst])
    passed = abs(moved) <= SPECTRAL_MAX_DELTA_DB
    check = _check(
        "spectral_balance", passed, round(abs(moved), 2), SPECTRAL_MAX_DELTA_DB
    )
    if passed:
        return check, None
    direction = "subió" if moved > 0 else "bajó"
    return check, (
        f"El balance tonal cambió mucho: la banda de {_band_label(bands[worst])} "
        f"{direction} {_num(abs(moved))} dB respecto al original (límite "
        f"{_num(SPECTRAL_MAX_DELTA_DB)} dB). Escúchalo antes de publicarlo."
    )


# ── dynamics ────────────────────────────────────────────────────────────


def crest_limit_db(input_crest_db: float) -> float:
    """Lowest crest factor the master may have for this input."""
    allowed = max(CREST_FLOOR_DB, input_crest_db - CREST_MAX_DROP_DB)
    return min(allowed, input_crest_db - CREST_MIN_BLAMED_DROP_DB)


def check_dynamics(
    reference: np.ndarray, master: np.ndarray
) -> tuple[dict[str, Any], str | None]:
    before = calculate_crest_factor(_as_2d(reference))
    after = calculate_crest_factor(_as_2d(master))
    limit = crest_limit_db(before)
    passed = after >= limit
    check = _check("dynamics", passed, round(after, 2), round(limit, 2))
    if passed:
        return check, None
    return check, (
        f"El master perdió mucha dinámica: el factor de cresta bajó de "
        f"{_num(before)} a {_num(after)} dB (mínimo aceptable {_num(limit)} dB). "
        "Puede sonar aplastado."
    )


# ── estimated artifacts ─────────────────────────────────────────────────


def check_limiter_pinned(
    audio: np.ndarray, sr: int, ceiling_db: float | None
) -> tuple[dict[str, Any], str | None]:
    if ceiling_db is None:  # no limiter ran: nothing to estimate
        return _check("limiter_pinned", True, None, LIMITER_PINNED_MAX_FRACTION), None
    x = np.abs(_as_2d(audio))
    frame = max(1, int(LIMITER_FRAME_S * sr))
    n_frames = x.shape[-1] // frame
    if n_frames == 0:
        return _check("limiter_pinned", True, 0.0, LIMITER_PINNED_MAX_FRACTION), None
    peaks = x[:, : n_frames * frame].reshape(x.shape[0], n_frames, frame).max(axis=(0, 2))
    peaks_db = 20.0 * np.log10(np.maximum(peaks, 1e-12))
    active = peaks_db >= ceiling_db - LIMITER_ACTIVE_RANGE_DB
    if not np.any(active):
        return _check("limiter_pinned", True, 0.0, LIMITER_PINNED_MAX_FRACTION), None
    pinned = peaks_db >= ceiling_db - LIMITER_PINNED_TOLERANCE_DB
    fraction = float(np.count_nonzero(pinned & active) / np.count_nonzero(active))
    passed = fraction <= LIMITER_PINNED_MAX_FRACTION
    check = _check(
        "limiter_pinned", passed, round(fraction, 3), LIMITER_PINNED_MAX_FRACTION
    )
    if passed:
        return check, None
    return check, (
        f"El limitador trabajó al tope en el {_num(fraction * 100, 0)} % del tema; "
        "puede oírse distorsión o bombeo."
    )


def _hf_share_db(audio: np.ndarray, sr: int) -> float | None:
    rel = _relative_profile(audio, sr, [_HF_HASH_CENTRE_HZ])
    return None if rel is None else float(rel[0])


def check_hf_hash(
    reference: np.ndarray, master: np.ndarray, sr: int
) -> tuple[dict[str, Any], str | None]:
    before = _hf_share_db(reference, sr)
    after = _hf_share_db(master, sr)
    if before is None or after is None or sr / 2.0 <= HF_HASH_LOW_HZ:
        return _check("hf_hash", True, None, HF_HASH_MAX_RISE_DB), None
    rise = after - before
    passed = rise <= HF_HASH_MAX_RISE_DB or after < HF_HASH_AUDIBLE_FLOOR_DB
    check = _check("hf_hash", passed, round(rise, 2), HF_HASH_MAX_RISE_DB)
    if passed:
        return check, None
    return check, (
        f"Apareció energía en los agudos extremos (sobre 16 kHz) {_num(rise)} dB "
        "por encima del original; puede oírse como aspereza o aliasing."
    )


# ── correction ──────────────────────────────────────────────────────────


def correct_peaks(audio: np.ndarray, sr: int, ceiling_db: float) -> np.ndarray:
    """Bring clipped samples / a true peak over ``ceiling_db`` back under it.

    Deterministic and safe: the chain's own true-peak limiter runs again at
    the same ceiling. On dense, heavily limited material that limiter can
    still overshoot its ceiling by a few tenths of a dB (measured on the
    bench signals); the residual is then removed with a plain gain trim,
    which lowers every true peak by exactly that amount.
    """
    limited = true_peak_limit(audio, sr, ceiling_db=ceiling_db)
    tp = float(true_peak_db(limited, sr))
    if np.isfinite(tp) and tp > ceiling_db:
        limited = limited * (10.0 ** ((ceiling_db - tp) / 20.0))
    return np.asarray(limited)


# ── the whole check ─────────────────────────────────────────────────────


def run_delivery_qc(
    reference: np.ndarray,
    master: np.ndarray,
    sr: int,
    ceiling_db: float | None,
) -> tuple[np.ndarray, dict[str, Any], list[str]]:
    """Check ``master`` against its ``reference`` (the input after any SRC).

    ``ceiling_db`` is the ceiling the master's limiter used; ``None`` means no
    limiter ran (transparent passthrough): it is then measured against full
    scale and never corrected (a passthrough must stay the user's samples).

    Returns the master to deliver (the same object unless a correction ran),
    the structured report and the Spanish warnings of what still fails.
    """
    limit_db = PASSTHROUGH_CEILING_DB if ceiling_db is None else float(ceiling_db)
    clip, clip_warning = check_clipping(master)
    peak, peak_warning = check_true_peak(master, sr, limit_db)

    if ceiling_db is not None and not (clip["passed"] and peak["passed"]):
        failed = {c["name"] for c in (clip, peak) if not c["passed"]}
        master = correct_peaks(master, sr, float(ceiling_db))
        clip, clip_warning = check_clipping(master)
        peak, peak_warning = check_true_peak(master, sr, limit_db)
        for check in (clip, peak):
            check["corrected"] = check["name"] in failed

    results = [
        (clip, clip_warning),
        (peak, peak_warning),
        check_spectral_balance(reference, master, sr),
        check_dynamics(reference, master),
        check_limiter_pinned(master, sr, ceiling_db),
        check_hf_hash(reference, master, sr),
    ]
    checks = [check for check, _ in results]
    warnings = [warning for _, warning in results if warning is not None]
    report = {"checks": checks, "passed": all(c["passed"] for c in checks)}
    return master, report, warnings
