"""Engineer mix (Bloque 6 Q2, behind ``settings.engineer_mix``).

The stem mix decides per stem from what it MEASURES, the way an engineer
would, and records every decision with a short Spanish reason for the user
(the Studio change list, C3). Each rule is a small pure function
(measure -> decide -> apply) that returns its decision record, or ``None`` /
nothing when it did nothing:

1. gain staging: the summed mix lands at the source's integrated loudness with
   the true peak at or under ``TRUE_PEAK_CEILING_DB`` (finding F3: the 1:1 sum
   ended ~6 dB under the source with one transient at full scale);
2. per-genre voice/instrumental and bass/drums targets;
3. subtractive EQ first (mud 200-400 Hz, harshness 2-5 kHz, measured against
   the shape of typical released music), then a moderate additive move;
4. a de-esser on the voice when its sibilance is measured;
5. sidechain kick -> bass for the genres that ask for it;
6. masking: a cut of the voice's presence band in "other", proportional to
   how often the two compete there;
7. bass and drums centred below ``MONO_BELOW_HZ`` (no widening anywhere:
   finding F1 is that the bench results already lose stereo correlation);
8. a soft glue on the mix bus (the bus profile, made gentler);
9. S12: when the separation bleeds (any audible stem at or over
   ``IMPERFECT_SEPARATION_PCT``), a conservative mix: the processed mix is
   blended with the level-matched original, more as the bleed grows, and no
   residue stem is ever boosted.

Decision records: ``{"stem", "action", "amount_db" | "value", "reason"}`` plus
``freq_hz`` for EQ moves. ``stem`` is a stem name or ``"mix"`` for the bus.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np
from scipy.signal import butter, sosfilt, sosfiltfilt, welch

from audiomind.analysis.tonal_balance import BANDS_HZ, TYPICAL_SHAPE_DB
from audiomind.processing.adaptive_comp import AdaptiveCompParams, AdaptiveCompressor
from audiomind.processing.deesser import DeesserParams, deesser
from audiomind.processing.dynamics import tempo_release_ms
from audiomind.processing.emphasis import CONFIDENCE_THRESHOLD
from audiomind.processing.loudness import match_lufs, measure_lufs
from audiomind.processing.magic_frequencies import apply_stem_eq
from audiomind.processing.separation_quality import (
    IMPERFECT_SEPARATION_PCT,
    imperfect_stems,
)
from audiomind.processing.truepeak import true_peak_limit

Decision = dict[str, Any]

# ── thresholds and caps ─────────────────────────────────────────────────────

#: Delivered true-peak ceiling of the mix (dBTP).
TRUE_PEAK_CEILING_DB = -1.0
#: Widest gain the staging may apply (dB), either way.
MAX_STAGE_GAIN_DB = 24.0
#: Loudness miss (LU) left after limiting that triggers one more pass.
STAGE_TOLERANCE_LU = 0.2

#: A stem quieter than this (LUFS) is treated as silent: nothing is decided.
SILENT_LUFS = -50.0
#: A vocal stem this far below the instrumental (LU) or closer is a voice;
#: further down it is a lead or pad leaking into "vocals" (bench run 1,
#: finding F7: voices sit at -2..+3 LU, leaking leads at -8..-14 LU).
VOICE_PRESENT_LU = -6.0

#: A band must stand out this much (dB) from the typical shape, relative to
#: its two neighbouring octaves, before the EQ touches it.
EXCESS_TOLERANCE_DB = 3.0
#: A band holding less than this share of the stem's power (dB) is a noise
#: floor or a leak tail: its shape says nothing and it is never EQ'd.
MIN_BAND_SHARE_DB = -30.0
#: Deepest subtractive cut (dB) and largest additive boost (dB).
MAX_CUT_DB = 4.0
MAX_BOOST_DB = 2.0
#: Measured bands (Hz) of the subtractive pass and of the additive one.
MUD_BAND_HZ = (200.0, 400.0)
HARSH_BAND_HZ = (2000.0, 5000.0)
PRESENCE_BAND_HZ = (2000.0, 5000.0)
#: Q of a cut at a measured resonance and of the broad presence boost.
CUT_Q = 1.4
BOOST_Q = 0.8

#: Sibilance ("eses") band and threshold: the 95th percentile of the per-frame
#: share of energy in this band, in dB, above which the voice is de-essed.
SIBILANCE_BAND_HZ = (5000.0, 9000.0)
SIBILANCE_THRESHOLD_DB = -10.0
#: De-esser depth range (dB) and the detector threshold the engineer uses
#: (lower than the master's -4 dB: a separated voice is exposed, not buried).
DEESSER_MIN_DB = 2.0
DEESSER_MAX_DB = 6.0
DEESSER_DETECTOR_DB = -12.0
#: The de-esser's own band (Hz), centred on the "eses" band: its parallel
#: band-pass shifts phase at the edges, so the edges sit outside the esses.
DEESSER_BAND_HZ = (4000.0, 10000.0)

#: Genres whose bass ducks under the kick (names the genre detector returns,
#: plus the labels a caller may pass explicitly).
SIDECHAIN_GENRES = frozenset({"hip_hop", "trap", "rap", "reggaeton", "electronic", "edm"})
#: The kick is the drums below this (Hz); ducking shallower than
#: ``MIN_DUCK_DB`` is not worth recording.
KICK_LOWPASS_HZ = 150.0
MIN_DUCK_DB = 0.5
#: The ducking threshold sits this far (dB) under the kick's peak level. It is
#: FIXED for the whole song: the adaptive (program-following) threshold would
#: keep ducking in the silence between kicks.
KICK_THRESHOLD_UNDER_PEAK_DB = 10.0
SIDECHAIN_RATIO = 4.0

#: Masking: "other" competes with the voice in a frame when its presence band
#: sits within ``MASKING_MARGIN_DB`` of the voice's. The cut is proportional to
#: the share of voiced frames where that happens, up to ``MAX_MASK_CUT_DB``;
#: under ``MIN_MASK_OVERLAP`` nothing is cut.
MASKING_MARGIN_DB = 6.0
MAX_MASK_CUT_DB = 4.0
MIN_MASK_OVERLAP = 0.2
MASK_CUT_HZ = 3150.0

#: Bass and drums are mono below this (Hz) when their lows are open in stereo
#: by more than ``LOW_SIDE_LIMIT_DB`` (side vs mid energy below the cutoff).
MONO_BELOW_HZ = 120
LOW_SIDE_LIMIT_DB = -20.0

#: Balance: corrections smaller than the tolerance are left alone, larger
#: ones are capped (well inside the +-6 dB fader band).
BALANCE_TOLERANCE_LU = 1.0
MAX_BALANCE_DB = 4.0

#: Per-genre targets (LU): ``vocal_lu`` = voice minus instrumental integrated
#: loudness, ``bass_lu`` = bass minus drums. Assumption, stated: the voice
#: values follow the bench (songs with a clear voice sit at -2..+3 LU); the
#: bass/drums values follow common practice (urban and electronic genres put
#: the bass level with or over the drums, acoustic styles keep it under).
GENRE_BALANCE_TARGETS: dict[str, dict[str, float]] = {
    "pop": {"vocal_lu": 1.0, "bass_lu": -2.0},
    "rock": {"vocal_lu": -1.0, "bass_lu": -3.0},
    "metal": {"vocal_lu": -2.0, "bass_lu": -3.0},
    "hip_hop": {"vocal_lu": 0.0, "bass_lu": 1.0},
    "trap": {"vocal_lu": 0.0, "bass_lu": 1.0},
    "rap": {"vocal_lu": 0.0, "bass_lu": 1.0},
    "reggaeton": {"vocal_lu": 0.0, "bass_lu": 0.0},
    "electronic": {"vocal_lu": -2.0, "bass_lu": 0.0},
    "edm": {"vocal_lu": -2.0, "bass_lu": 0.0},
    "jazz": {"vocal_lu": 0.0, "bass_lu": -2.0},
    "acoustic": {"vocal_lu": 1.0, "bass_lu": -4.0},
    "classical": {"vocal_lu": 0.0, "bass_lu": -4.0},
    "other": {"vocal_lu": 0.0, "bass_lu": -2.0},
}

#: Conservative mix (S12): share of the level-matched original blended in,
#: growing from ``MIN_BLEND`` at the threshold to ``MAX_BLEND`` at
#: ``FULL_BLEND_BLEED_PCT`` of bleed on the worst stem.
MIN_BLEND = 0.2
MAX_BLEND = 0.5
FULL_BLEND_BLEED_PCT = 30.0

#: Soft glue: the bus profile at a gentler ratio, no makeup (the staging sets
#: the level).
GLUE_RATIO = 1.5
MIN_GLUE_GR_DB = 0.1

_STEM_ES = {
    "vocals": "la voz",
    "drums": "la batería",
    "bass": "el bajo",
    "other": "otros instrumentos",
    "mix": "la mezcla",
}
_GENRE_ES = {
    "pop": "pop",
    "rock": "rock",
    "metal": "metal",
    "hip_hop": "hip hop",
    "trap": "trap",
    "rap": "rap",
    "reggaeton": "reguetón",
    "electronic": "electrónica",
    "edm": "electrónica",
    "jazz": "jazz",
    "acoustic": "música acústica",
    "classical": "música clásica",
    "other": "este estilo",
}


# ── small helpers ───────────────────────────────────────────────────────────


def _num(value: float) -> str:
    """One decimal with a decimal comma (user-facing Spanish)."""
    return f"{abs(value):.1f}".replace(".", ",")


def _signed(value: float) -> str:
    return ("+" if value >= 0 else "-") + _num(value)


def _decision(stem: str, action: str, reason: str, **fields: float | int) -> Decision:
    record: Decision = {"stem": stem, "action": action}
    record.update(fields)
    record["reason"] = reason
    return record


def _mono(audio: np.ndarray) -> np.ndarray:
    x = np.asarray(audio, dtype=np.float64)
    return x.mean(axis=0) if x.ndim == 2 else x


def _as_2d(audio: np.ndarray) -> np.ndarray:
    x = np.asarray(audio)
    return x[np.newaxis, :] if x.ndim == 1 else x


def _fit(audio: np.ndarray, channels: int, length: int) -> np.ndarray:
    """``audio`` as ``(channels, length)``: mono broadcast, padded or cropped."""
    x = _as_2d(audio).astype(np.float64)
    if x.shape[0] != channels:
        x = np.repeat(x.mean(axis=0, keepdims=True), channels, axis=0)
    if x.shape[1] < length:
        x = np.pad(x, ((0, 0), (0, length - x.shape[1])))
    return x[:, :length]


def _sum(stems: list[np.ndarray]) -> np.ndarray:
    channels = max(_as_2d(s).shape[0] for s in stems)
    length = max(_as_2d(s).shape[1] for s in stems)
    return np.asarray(sum(_fit(s, channels, length) for s in stems))


def _lufs(audio: np.ndarray, sr: int) -> float:
    return float(measure_lufs(_as_2d(audio), sr))


def _db(x: float) -> float:
    return float(10.0 * np.log10(max(x, 1e-20)))


def resolve_genre(genre: str | None, confidence: float | None) -> str:
    """The genre the targets follow: a known label trusted enough, else ``other``.

    Same trust rule as the emphasis stage (``CONFIDENCE_THRESHOLD``): ``None``
    confidence means the caller asserts the label.
    """
    if genre is None or genre not in GENRE_BALANCE_TARGETS:
        return "other"
    if confidence is not None and confidence < CONFIDENCE_THRESHOLD:
        return "other"
    return genre


# ── (3) EQ: subtractive first, then a moderate additive move ────────────────


def _typical_at(hz: float) -> float:
    return float(np.interp(np.log2(hz), np.log2(np.asarray(BANDS_HZ, float)), TYPICAL_SHAPE_DB))


def _band_density_db(psd: np.ndarray, freqs: np.ndarray, low: float, high: float) -> float:
    mask = (freqs >= low) & (freqs < high)
    if not np.any(mask):
        return -200.0
    return _db(float(np.mean(psd[mask])))


def _excess_db(psd: np.ndarray, freqs: np.ndarray, band: tuple[float, float]) -> float:
    """How far ``band`` stands out from its neighbouring octaves, against typical.

    Spectral density (the meter of ``tonal_balance.TYPICAL_SHAPE_DB``) of the
    band and of the octave below and above it, each minus the typical shape at
    its centre; the band's deviation minus the mean of the neighbours'. A local
    bump (resonance, mud) reads positive, a hole reads negative, a stem tilted
    as a whole reads ~0.
    """
    low, high = band
    neighbours = [(low / 2.0, low), (high, high * 2.0)]
    # The typical shape is 20*log10 of the RMS FFT magnitude per band, i.e. the
    # mean power density in dB: the same scale as 10*log10 of the mean PSD.
    devs = [
        _band_density_db(psd, freqs, lo, hi) - _typical_at(float(np.sqrt(lo * hi)))
        for lo, hi in [*neighbours, band]
    ]
    return float(devs[2] - 0.5 * (devs[0] + devs[1]))


def _band_share_db(psd: np.ndarray, freqs: np.ndarray, band: tuple[float, float]) -> float:
    mask = (freqs >= band[0]) & (freqs < band[1])
    return _db(float(psd[mask].sum()) / max(float(psd.sum()), 1e-30))


def _peak_hz(psd: np.ndarray, freqs: np.ndarray, band: tuple[float, float]) -> float:
    mask = (freqs >= band[0]) & (freqs <= band[1])
    return float(freqs[mask][int(np.argmax(psd[mask]))])


def _spectrum(audio: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray]:
    mono = _mono(audio)
    nperseg = int(min(8192, max(256, mono.shape[0])))
    freqs, psd = welch(mono, fs=sr, nperseg=nperseg)
    return np.asarray(psd), np.asarray(freqs)


def _audible(audio: np.ndarray, sr: int) -> bool:
    return _lufs(audio, sr) > SILENT_LUFS


def plan_eq(
    name: str, audio: np.ndarray, sr: int, *, residue: bool,
) -> tuple[list[dict[str, Any]], list[Decision]]:
    """EQ bands for one stem (cuts first, then boosts) and their decisions.

    Cuts: mud (200-400 Hz) and harshness (2-5 kHz) when they stand out by more
    than ``EXCESS_TOLERANCE_DB``, at the measured resonance, half the excess,
    capped at ``MAX_CUT_DB``. Boost: the voice's presence (2-5 kHz) when it is a
    hole of the same size, half the deficit, capped at ``MAX_BOOST_DB``; never
    on a residue stem.
    """
    if not _audible(audio, sr):
        return [], []
    psd, freqs = _spectrum(audio, sr)
    who = _STEM_ES.get(name, name)
    cuts: list[dict[str, Any]] = []
    boosts: list[dict[str, Any]] = []
    decisions: list[Decision] = []
    for band, label in ((MUD_BAND_HZ, "barro (200–400 Hz)"), (HARSH_BAND_HZ, "dureza (2–5 kHz)")):
        if _band_share_db(psd, freqs, band) < MIN_BAND_SHARE_DB:
            continue
        excess = _excess_db(psd, freqs, band)
        if excess <= EXCESS_TOLERANCE_DB:
            continue
        gain = -round(min(MAX_CUT_DB, 0.5 * excess), 1)
        hz = round(_peak_hz(psd, freqs, band))
        cuts.append({"type": "cut", "freq_hz": float(hz), "gain_db": gain, "q": CUT_Q,
                     "filter": "peak", "source": "engineer_mix: measured excess"})
        decisions.append(_decision(
            name, "eq_cut",
            f"Bajé {_num(gain)} dB en {hz} Hz: {who} tenía {label} por encima de lo típico.",
            amount_db=gain, freq_hz=hz,
        ))
    if name == "vocals" and not residue:
        deficit = -_excess_db(psd, freqs, PRESENCE_BAND_HZ)
        if deficit > EXCESS_TOLERANCE_DB:
            gain = round(min(MAX_BOOST_DB, 0.5 * deficit), 1)
            hz = round(float(np.sqrt(PRESENCE_BAND_HZ[0] * PRESENCE_BAND_HZ[1])))
            boosts.append({"type": "boost", "freq_hz": float(hz), "gain_db": gain, "q": BOOST_Q,
                           "filter": "peak", "source": "engineer_mix: measured deficit"})
            decisions.append(_decision(
                name, "eq_boost",
                f"Subí {_num(gain)} dB en {hz} Hz: a {who} le faltaba presencia (2–5 kHz) para entenderse.",
                amount_db=gain, freq_hz=hz,
            ))
    return cuts + boosts, decisions


def apply_eq(audio: np.ndarray, sr: int, bands: list[dict[str, Any]]) -> np.ndarray:
    """The stem EQ of the engine (``apply_stem_eq``); the same object when empty."""
    if not bands:
        return audio
    return np.asarray(apply_stem_eq(np.asarray(audio, dtype=np.float32), sr, bands))


# ── (4) de-esser ────────────────────────────────────────────────────────────


def _frame_powers(mono: np.ndarray, sr: int, band: tuple[float, float],
                  n_fft: int = 2048) -> tuple[np.ndarray, np.ndarray]:
    """Per-frame (band power, total power) on a Hann STFT, hop ``n_fft // 2``."""
    hop = n_fft // 2
    if mono.shape[0] < n_fft:
        mono = np.pad(mono, (0, n_fft - mono.shape[0]))
    frames = np.lib.stride_tricks.sliding_window_view(mono, n_fft)[::hop]
    power = np.abs(np.fft.rfft(frames * np.hanning(n_fft), axis=1)) ** 2
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    mask = (freqs >= band[0]) & (freqs < band[1])
    return power[:, mask].sum(axis=1), power.sum(axis=1)


def measure_sibilance_db(audio: np.ndarray, sr: int) -> float:
    """95th percentile of the per-frame share of energy in the "eses" band (dB)."""
    band, total = _frame_powers(_mono(audio), sr, SIBILANCE_BAND_HZ)
    if total.size == 0 or float(total.max()) <= 0.0:
        return -200.0
    active = total > float(total.max()) * 1e-4  # within 40 dB of the loudest frame
    share = band[active] / total[active]
    return _db(float(np.percentile(share, 95.0)))


def deess_vocals(audio: np.ndarray, sr: int) -> tuple[np.ndarray, Decision | None]:
    """De-ess the voice by its measured sibilance (``deesser.deesser``)."""
    sibilance = measure_sibilance_db(audio, sr)
    if sibilance <= SIBILANCE_THRESHOLD_DB:
        return audio, None
    amount = float(np.clip(DEESSER_MIN_DB + 0.5 * (sibilance - SIBILANCE_THRESHOLD_DB),
                           DEESSER_MIN_DB, DEESSER_MAX_DB))
    params = DeesserParams(amount_db=amount, threshold_db=DEESSER_DETECTOR_DB,
                           band_low_hz=DEESSER_BAND_HZ[0], band_high_hz=DEESSER_BAND_HZ[1])
    out = np.asarray(deesser(audio, sr, params))
    if np.array_equal(out, audio):
        return audio, None
    amount_db = -round(amount, 1)
    return out, _decision(
        "vocals", "deesser",
        f"Puse un de-esser de hasta {_num(amount_db)} dB en la voz: tenía sibilancia marcada (eses fuertes).",
        amount_db=amount_db,
    )


# ── (5) sidechain kick -> bass ──────────────────────────────────────────────


def sidechain_bass(
    bass: np.ndarray, drums: np.ndarray, sr: int, *, genre: str, bpm: float | None,
) -> tuple[np.ndarray, Decision | None]:
    """Duck the bass under the kick (drums below 150 Hz) in genres that ask for it."""
    if genre not in SIDECHAIN_GENRES:
        return bass, None
    sos = butter(4, KICK_LOWPASS_HZ, btype="low", fs=sr, output="sos")
    kick = np.asarray(sosfilt(sos, _mono(drums)))
    length = _as_2d(bass).shape[1]
    kick = np.pad(kick, (0, max(0, length - kick.shape[0])))[:length]
    if _lufs(kick, sr) <= SILENT_LUFS or not _audible(bass, sr):
        return bass, None
    valid_bpm = bpm is not None and np.isfinite(bpm) and bpm > 0
    release = tempo_release_ms(float(bpm), 8) if valid_bpm and bpm is not None else 80.0
    threshold = _db(float(np.percentile(kick**2, 99.9))) - KICK_THRESHOLD_UNDER_PEAK_DB
    params = AdaptiveCompParams(
        threshold_offset_db=1.0, threshold_min_db=threshold - 0.01, threshold_max_db=threshold,
        ratio=SIDECHAIN_RATIO, attack_ms=2.0, release_ms=release, makeup_db=0.0,
    )
    out, diag = AdaptiveCompressor(sr, params).process_with_diagnostics(bass, sidechain=kick)
    depth = abs(float(diag["max_gr_db"]))
    if depth < MIN_DUCK_DB:
        return bass, None
    amount_db = -round(depth, 1)
    return np.asarray(out), _decision(
        "bass", "sidechain",
        f"El bajo baja hasta {_num(amount_db)} dB con cada golpe del bombo para que no choquen "
        f"en los graves, como pide el {_GENRE_ES.get(genre, genre)}.",
        amount_db=amount_db,
    )


# ── (6) masking ─────────────────────────────────────────────────────────────


def masking_overlap(vocals: np.ndarray, other: np.ndarray, sr: int) -> float:
    """Share of voiced frames where "other" competes in the voice's presence band."""
    v_mono, o_mono = _mono(vocals), _mono(other)
    length = min(v_mono.shape[0], o_mono.shape[0])
    v_band, v_total = _frame_powers(v_mono[:length], sr, PRESENCE_BAND_HZ)
    o_band, o_total = _frame_powers(o_mono[:length], sr, PRESENCE_BAND_HZ)
    if v_band.size == 0 or float(v_band.max()) <= 0.0:
        return 0.0
    # A presence band holding almost nothing of a stem is leakage, not a
    # competitor (same floor as the EQ's ``MIN_BAND_SHARE_DB``).
    for band, total in ((v_band, v_total), (o_band, o_total)):
        if _db(float(band.sum()) / max(float(total.sum()), 1e-30)) < MIN_BAND_SHARE_DB:
            return 0.0
    voiced = v_band > float(v_band.max()) * 1e-4
    if not np.any(voiced):
        return 0.0
    competes = o_band[voiced] >= v_band[voiced] * 10.0 ** (-MASKING_MARGIN_DB / 10.0)
    return float(np.mean(competes))


def masking_cut(overlap: float) -> tuple[dict[str, Any] | None, Decision | None]:
    """The presence cut on "other", proportional to the measured overlap."""
    if overlap < MIN_MASK_OVERLAP:
        return None, None
    gain = -round(min(MAX_MASK_CUT_DB, MAX_MASK_CUT_DB * overlap), 1)
    hz = round(MASK_CUT_HZ)
    band = {"type": "cut", "freq_hz": float(hz), "gain_db": gain, "q": 1.0,
            "filter": "peak", "source": "engineer_mix: masking"}
    return band, _decision(
        "other", "masking_cut",
        f"Bajé {_num(gain)} dB en {hz} Hz en otros instrumentos para abrirle espacio a la voz "
        f"(se pisaban el {round(overlap * 100)} % del tiempo).",
        amount_db=gain, freq_hz=hz,
    )


# ── (7) bass and kick centred ───────────────────────────────────────────────


def center_low_end(name: str, audio: np.ndarray, sr: int) -> tuple[np.ndarray, Decision | None]:
    """Fold bass/drums lows to mono below ``MONO_BELOW_HZ`` when they are open.

    Zero-phase low-pass of the side signal (``sosfiltfilt``), removed from it,
    so only the side below the cutoff goes; the mid is untouched.
    """
    x = np.asarray(audio)
    if name not in ("bass", "drums") or x.ndim != 2 or x.shape[0] != 2:
        return audio, None
    work = x.astype(np.float64)
    mid = 0.5 * (work[0] + work[1])
    side = 0.5 * (work[0] - work[1])
    sos = butter(4, MONO_BELOW_HZ, btype="low", fs=sr, output="sos")
    side_low = np.asarray(sosfiltfilt(sos, side))
    mid_low = np.asarray(sosfiltfilt(sos, mid))
    mid_power = float(np.mean(mid_low**2))
    if mid_power <= 0.0 or _db(float(np.mean(side_low**2)) / mid_power) <= LOW_SIDE_LIMIT_DB:
        return audio, None
    side = side - side_low
    out = np.stack([mid + side, mid - side]).astype(x.dtype)
    return out, _decision(
        name, "mono_low_end",
        f"Dejé {_STEM_ES[name]} al centro por debajo de {MONO_BELOW_HZ} Hz: sus graves estaban "
        "abiertos en estéreo y perdían fuerza.",
        value=MONO_BELOW_HZ,
    )


# ── (2) balance by genre ────────────────────────────────────────────────────


def voice_to_instrumental_lu(stems: Mapping[str, np.ndarray], sr: int) -> float | None:
    """Voice minus instrumental integrated loudness (LU); ``None`` without a voice."""
    voice = _lufs(stems["vocals"], sr)
    inst = _lufs(_sum([stems[n] for n in ("drums", "bass", "other") if n in stems]), sr)
    if voice <= SILENT_LUFS or inst <= SILENT_LUFS:
        return None
    ratio = voice - inst
    return ratio if ratio >= VOICE_PRESENT_LU else None


def _gain_decision(stem: str, gain: float, reason: str) -> Decision:
    return _decision(stem, "gain", reason, amount_db=gain)


def _correction(measured: float, target: float, residue: bool) -> float:
    miss = target - measured
    if abs(miss) <= BALANCE_TOLERANCE_LU:
        return 0.0
    gain = float(np.clip(miss, -MAX_BALANCE_DB, MAX_BALANCE_DB))
    if residue:
        gain = min(gain, 0.0)  # a residue stem is never raised
    return round(gain, 1)


def balance_gains(
    stems: Mapping[str, np.ndarray], sr: int, genre: str, *, residue: set[str],
) -> tuple[dict[str, float], list[Decision]]:
    """Gains (dB) that move bass/drums, then voice/instrumental, toward the genre."""
    target = GENRE_BALANCE_TARGETS.get(genre, GENRE_BALANCE_TARGETS["other"])
    where = _GENRE_ES.get(genre, genre)
    gains: dict[str, float] = {}
    decisions: list[Decision] = []
    bass, drums = _lufs(stems["bass"], sr), _lufs(stems["drums"], sr)
    # Residue drums are no reference for the bass (and a residue bass is not
    # raised: ``_correction``).
    if bass > SILENT_LUFS and drums > SILENT_LUFS and "drums" not in residue:
        gain = _correction(bass - drums, target["bass_lu"], "bass" in residue)
        if gain:
            gains["bass"] = gain
            verb = "Subí" if gain > 0 else "Bajé"
            decisions.append(_gain_decision(
                "bass", gain,
                f"{verb} el bajo {_num(gain)} dB: frente a la batería quedaba a "
                f"{_signed(bass - drums)} LU y en {where} suele ir a {_signed(target['bass_lu'])} LU.",
            ))
    balanced = apply_gains(stems, gains)
    ratio = voice_to_instrumental_lu(balanced, sr)
    if ratio is not None:
        gain = _correction(ratio, target["vocal_lu"], "vocals" in residue)
        if gain:
            gains["vocals"] = gain
            verb = "Subí" if gain > 0 else "Bajé"
            decisions.append(_gain_decision(
                "vocals", gain,
                f"{verb} la voz {_num(gain)} dB: frente al instrumental quedaba a {_signed(ratio)} LU "
                f"y en {where} suele ir a {_signed(target['vocal_lu'])} LU.",
            ))
    return gains, decisions


def apply_gains(stems: Mapping[str, np.ndarray], gains: Mapping[str, float]) -> dict[str, np.ndarray]:
    """Stems scaled by ``gains`` (dB); untouched stems are the same objects."""
    out = dict(stems)
    for name, gain in gains.items():
        audio = np.asarray(out[name])
        out[name] = (audio * (10.0 ** (gain / 20.0))).astype(audio.dtype)
    return out


# ── the per-stem chain ──────────────────────────────────────────────────────


def engineer_stems(
    stems: Mapping[str, np.ndarray],
    sr: int,
    *,
    genre: str | None,
    genre_confidence: float | None,
    presence: Mapping[str, bool],
    bleed_pct: Mapping[str, float],
    bpm: float | None,
) -> tuple[dict[str, np.ndarray], list[Decision]]:
    """Run rules 2-7 on the processed stems; returns new stems and decisions."""
    resolved = resolve_genre(genre, genre_confidence)
    residue = set(imperfect_stems(bleed_pct, presence))
    out = dict(stems)
    decisions: list[Decision] = []
    voice = presence.get("vocals", False) and voice_to_instrumental_lu(out, sr) is not None

    mask_band, mask_decision = None, None
    if voice and presence.get("other", False):
        mask_band, mask_decision = masking_cut(masking_overlap(out["vocals"], out["other"], sr))

    for name in out:
        if not presence.get(name, False):
            continue
        bands, eq_decisions = plan_eq(name, out[name], sr, residue=name in residue)
        if name == "other" and mask_band is not None and mask_decision is not None:
            cuts = [b for b in bands if b["gain_db"] < 0]
            bands = [*cuts, mask_band, *[b for b in bands if b["gain_db"] > 0]]
            eq_decisions.append(mask_decision)
        out[name] = apply_eq(out[name], sr, bands)
        decisions.extend(eq_decisions)

    if voice:
        out["vocals"], decision = deess_vocals(out["vocals"], sr)
        decisions.extend([decision] if decision else [])

    for name in ("bass", "drums"):
        if presence.get(name, False):
            out[name], decision = center_low_end(name, out[name], sr)
            decisions.extend([decision] if decision else [])

    if presence.get("bass", False) and presence.get("drums", False):
        out["bass"], decision = sidechain_bass(out["bass"], out["drums"], sr, genre=resolved, bpm=bpm)
        decisions.extend([decision] if decision else [])

    gains, gain_decisions = balance_gains(out, sr, resolved, residue=residue)
    out = apply_gains(out, gains)
    decisions.extend(gain_decisions)
    return out, decisions


# ── the bus ─────────────────────────────────────────────────────────────────


def soft_glue_profile(base: Mapping[str, Any]) -> dict[str, Any]:
    """The bus compressor profile made gentler: lower ratio, no makeup."""
    return {**base, "ratio": GLUE_RATIO, "makeup_db": 0.0}


def glue_decision(gr_db: float) -> Decision | None:
    if gr_db < MIN_GLUE_GR_DB:
        return None
    amount_db = -round(gr_db, 1)
    return _decision(
        "mix", "bus_glue",
        f"Pegamento suave en el bus de mezcla ({_num(GLUE_RATIO)}:1, {_num(amount_db)} dB de reducción "
        "media) para que los instrumentos suenen juntos.",
        amount_db=amount_db,
    )


def blend_weight(worst_bleed_pct: float) -> float:
    span = (worst_bleed_pct - IMPERFECT_SEPARATION_PCT) / (FULL_BLEND_BLEED_PCT - IMPERFECT_SEPARATION_PCT)
    return float(MIN_BLEND + float(np.clip(span, 0.0, 1.0)) * (MAX_BLEND - MIN_BLEND))


def parallel_blend(
    bus: np.ndarray,
    source: np.ndarray | None,
    sr: int,
    bleed_pct: Mapping[str, float],
    presence: Mapping[str, bool],
) -> tuple[np.ndarray, Decision | None]:
    """S12: blend the level-matched original under a bleeding separation."""
    flagged = imperfect_stems(bleed_pct, presence)
    if not flagged or source is None:
        return bus, None
    x = np.asarray(bus)
    processed = x.astype(np.float64)
    original = _fit(source, processed.shape[0], processed.shape[1])
    bus_lufs, source_lufs = _lufs(processed, sr), _lufs(original, sr)
    if bus_lufs <= SILENT_LUFS or source_lufs <= SILENT_LUFS:
        return bus, None
    weight = round(blend_weight(max(flagged.values())), 2)
    matched = original * 10.0 ** ((bus_lufs - source_lufs) / 20.0)
    blended = (1.0 - weight) * processed + weight * matched
    blended *= 10.0 ** ((bus_lufs - _lufs(blended, sr)) / 20.0)  # same loudness
    worst = ", ".join(f"{_STEM_ES.get(n, n)} ({_num(p)} %)" for n, p in flagged.items())
    return blended.astype(x.dtype), _decision(
        "mix", "parallel_blend",
        f"La separación dejó sangrado en {worst}: mezclé un {round(weight * 100)} % del original "
        "en paralelo, una mezcla más conservadora para que no se oigan los artefactos.",
        value=weight,
    )


def stage_gain(bus: np.ndarray, sr: int, target_lufs: float) -> tuple[np.ndarray, float, Decision | None]:
    """Bring the bus to ``target_lufs`` with the true peak under the ceiling."""
    x = np.asarray(bus)
    if _lufs(x, sr) <= SILENT_LUFS:
        return bus, 0.0, None
    gain = match_lufs(x, sr, target_lufs, max_gain_db=MAX_STAGE_GAIN_DB, min_gain_db=-MAX_STAGE_GAIN_DB)
    out = true_peak_limit((x * 10.0 ** (gain / 20.0)).astype(x.dtype), sr, ceiling_db=TRUE_PEAK_CEILING_DB)
    miss = target_lufs - _lufs(out, sr)
    if abs(miss) > STAGE_TOLERANCE_LU and abs(gain + miss) <= MAX_STAGE_GAIN_DB:
        gain += miss
        out = true_peak_limit((x * 10.0 ** (gain / 20.0)).astype(x.dtype), sr,
                              ceiling_db=TRUE_PEAK_CEILING_DB)
    gain = round(float(gain), 1)
    if abs(gain) < 0.1:
        return out, gain, None
    return out, gain, _decision(
        "mix", "gain_staging",
        f"Ajusté el volumen de la mezcla {_signed(gain)} dB para dejarla al nivel del original "
        f"({_signed(target_lufs)} LUFS), con picos por debajo de {_signed(TRUE_PEAK_CEILING_DB)} dBTP.",
        amount_db=gain,
    )


def finish_bus(
    bus: np.ndarray,
    sr: int,
    source: np.ndarray | None,
    *,
    bleed_pct: Mapping[str, float],
    presence: Mapping[str, bool],
) -> tuple[np.ndarray, float, list[Decision]]:
    """Rules 9 then 1 on the glued bus: conservative blend, then gain staging.

    Returns the bus, the staging gain (dB, for the alternative versions) and
    the decisions. Without a readable source neither rule runs.
    """
    decisions: list[Decision] = []
    if source is None:
        return bus, 0.0, decisions
    bus, decision = parallel_blend(bus, source, sr, bleed_pct, presence)
    decisions.extend([decision] if decision else [])
    bus, gain, decision = stage_gain(bus, sr, _lufs(source, sr))
    decisions.extend([decision] if decision else [])
    return bus, gain, decisions


def stage_version(bus: np.ndarray, sr: int, gain_db: float) -> np.ndarray:
    """An alternative version staged like the principal: same gain, same ceiling."""
    x = np.asarray(bus)
    if gain_db == 0.0:
        return np.asarray(true_peak_limit(x, sr, ceiling_db=TRUE_PEAK_CEILING_DB))
    staged = (x * 10.0 ** (gain_db / 20.0)).astype(x.dtype)
    return np.asarray(true_peak_limit(staged, sr, ceiling_db=TRUE_PEAK_CEILING_DB))
