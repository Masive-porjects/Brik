"""Brik IA's deterministic recommendation rules (Bloque 5, R1).

Input: an already-measured :class:`AnalysisResult` and the routing
:class:`AudioVerdict` built from it (``analysis.verdict``). Output: a
:class:`BrikRecommendation` the user approves, adjusts or discards.

Like the verdict, this is a PURE function: no decode, no DSP, no I/O, no LLM.
Every number a user reads in a proposal is computed here, so the same audio
always gets the same proposal and every rule has a test.

The rules, in the order they run
--------------------------------
1. **Route** — taken from the verdict, never re-decided here: a raw mix is
   mixed first, a finished mix or a master goes straight to mastering.
2. **Preset** — the genre picks the preset designed for it
   (:data:`GENRE_PRESET`). Two overrides win over the genre:
   *already mastered* → ``natural`` (Crudo, the lightest chain), and a genre
   guess under :data:`LOW_GENRE_CONFIDENCE` → ``universal`` (Pulido).
3. **Loudness target** — the preset's own target. Every preset targets
   −12 to −14 LUFS, the range the streaming platforms normalize to, and the
   master's validation gate checks the master against that same target, so the
   proposal never asks for a level the gate would reject.
4. **Adjustments** — small deltas on top of the preset, each bounded by
   :data:`MAX_DELTA`: brightness from the high-band gaps, compression from the
   crest factor. Low and mid gaps are not moved on the master: the chain's
   reference EQ already corrects them, and the proposal says so.
5. **Mix** (route ``mix_then_master`` only) — the stem balance engine on, plus
   stem trims of at most :data:`MAX_STEM_TRIM_DB` for the gaps a stem can fix.
6. **Warnings** — what the user should read before approving.

All copy is neutral Spanish (no voseo), with decimal commas and the true minus
sign, because it is shown as is in the studio.
"""
from __future__ import annotations

from typing import Final

from audiomind.analysis.key import KeyEstimate
from audiomind.analysis.master_targets import master_target
from audiomind.analysis.tonal_balance import (
    TONE_THRESHOLD_DB,
    ToneDeviation,
    clear_imbalance,
    deviation_at,
    tonal_deviations,
)
from audiomind.models.audio import AnalysisResult, AudioVerdict
from audiomind.models.brik import (
    AdjustableParam,
    BrikRecommendation,
    Destination,
    MasterRecommendation,
    MixRecommendation,
    MixState,
    ParameterAdjustment,
    PresetId,
    RecommendationInput,
    RecommendationNote,
    RecommendationWarning,
    StemTrim,
    StemTrimKey,
    ToneReading,
)
from audiomind.processing.presets import PRESET_CHAINS

#: Genre (``analyzer._detect_genre`` ids) → the preset built for it. The
#: preset's own ``target_genres`` in ``PRESET_CHAINS`` back each pairing.
GENRE_PRESET: Final[dict[str, PresetId]] = {
    "hip_hop": "cinematico",
    "reggaeton": "fuego",
    "electronic": "empuje",
    "metal": "empuje",
    "pop": "claridad",
    "rock": "universal",
    "jazz": "cinta",
    "acoustic": "natural",
    "classical": "espacial",
    "other": "universal",
}

#: How each genre id is named in the copy.
GENRE_LABEL: Final[dict[str, str]] = {
    "hip_hop": "hip-hop",
    "reggaeton": "reguetón",
    "electronic": "electrónica",
    "metal": "metal",
    "pop": "pop",
    "rock": "rock",
    "jazz": "jazz",
    "acoustic": "acústica",
    "classical": "clásica",
}

#: Bloque 5B (IA3): under this genre confidence the genre is not asserted:
#: Pulido and neutral references, and the card offers a genre picker. The
#: analyzer's rule-based guesses sit at 0.6-0.85; jazz/acoustic/pop (0.6-0.7)
#: were the ones caught wrong on real songs (a phone-recorded trap vocal read
#: as jazz 70 %).
GENRE_CONFIDENT: Final = 0.75

#: Largest SAFE move a proposal makes on a mastering knob (Bloque 5B, IA4).
#: Moves are proportional to the measured deviation up to this cap, and the
#: explanation says when the cap held the move back.
MAX_DELTA: Final[dict[AdjustableParam, float]] = {
    "clarity_brightness_db": 3.0,
    "compression_ratio": 1.0,
    "transient_boost_db": 0.5,
}

#: Largest stem trim a proposal makes (the faders themselves allow ±6 dB).
MAX_STEM_TRIM_DB: Final = 3.0

#: A tonal move is this fraction of the measured deviation: half the gap is
#: audible and leaves the rest to the user's ear and the reference EQ.
TONE_STEP_RATIO: Final = 0.5

#: Compression ratio moved per dB of crest past the anchors below (16 dB → 0.5).
COMPRESSION_PER_CREST_DB: Final = 0.25
WIDE_CREST_ANCHOR_DB: Final = 14.0
SQUASHED_CREST_ANCHOR_DB: Final = 11.0

#: Recording-quality signals (IA2), in dB of deviation from released music.
BAND_LIMITED_AIR_DB: Final = -8.0
BAND_LIMITED_TOP_DB: Final = -12.0
EXTREME_BAND_DB: Final = 10.0
VERY_QUIET_LUFS: Final = -30.0

#: Crest (dB) at or above which the master gets a little more compression, and
#: at or below which (without the mastered flag) it gets a little less.
WIDE_CREST_DB: Final = 16.0
SQUASHED_CREST_DB: Final = 9.0

#: A sample peak at or above this level means the file touches full scale.
PEAK_WARNING_DB: Final = -0.1

#: The input is "louder than the target" past this margin (LU).
LOUDER_MARGIN_LU: Final = 1.0

#: Under this duration the measurement is less reliable.
SHORT_AUDIO_SECONDS: Final = 15.0

BRIGHTNESS_BANDS_HZ: Final = (6000, 10000)
LOW_BAND_HZ: Final = 150
MUD_BAND_HZ: Final = 400
PRESENCE_BAND_HZ: Final = 2500

#: How each band is named in the copy.
BAND_LABEL: Final[dict[int, str]] = {
    150: "los graves (150 Hz)",
    400: "los medios graves (400 Hz)",
    1000: "los medios (1 kHz)",
    2500: "la presencia (2,5 kHz)",
    6000: "los agudos (6 kHz)",
    10000: "el aire (10 kHz)",
}


# ── Formatting ──────────────────────────────────────────────────────────


def fmt(value: float, decimals: int = 1, *, signed: bool = False) -> str:
    """A number as the Spanish copy writes it: ``−1,5``, ``+2``, ``14,2``."""
    rounded = round(float(value), decimals)
    if rounded == 0:
        rounded = 0.0
    text = f"{abs(rounded):.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    text = text.replace(".", ",")
    if rounded < 0:
        return f"−{text}"
    if signed and rounded > 0:
        return f"+{text}"
    return text


def _percent(confidence: float) -> str:
    return f"{round(max(0.0, min(1.0, confidence)) * 100)} %"


def _genre_phrase(genre: str) -> str:
    label = GENRE_LABEL.get(genre)
    return f"de {label}" if label else "general"


# ── Rules ───────────────────────────────────────────────────────────────


def _proportional(deviation_db: float, cap: float) -> tuple[float, bool]:
    """The move for a deviation, and whether the safe cap held it back."""
    raw = abs(deviation_db) * TONE_STEP_RATIO
    return round(min(raw, cap), 1), raw > cap + 1e-9








def choose_preset(
    analysis: AnalysisResult, genre: str, *, confident: bool, chosen: bool = False
) -> tuple[PresetId, str]:
    """The preset and the sentence that explains it."""
    if analysis.is_already_mastered:
        return (
            "natural",
            "Proponemos Crudo porque el audio ya parece masterizado: es la cadena "
            "más suave y conserva la dinámica que ya tiene.",
        )
    if genre not in GENRE_PRESET or genre == "other" or not confident:
        return (
            "universal",
            "Proponemos Pulido, la cadena más equilibrada, porque no estamos seguros "
            "del género y no conviene darle un carácter que la canción no pide.",
        )
    preset_id = GENRE_PRESET[genre]
    name = PRESET_CHAINS[preset_id]["display_name"]
    if chosen:
        return (
            preset_id,
            f"Proponemos {name} porque es el preset pensado para "
            f"{GENRE_LABEL[genre]}, el género que elegiste.",
        )
    return (
        preset_id,
        f"Proponemos {name} porque es el preset pensado para {GENRE_LABEL[genre]} "
        f"(género detectado con {_percent(analysis.genre_confidence)} de confianza).",
    )


def _genre_targets_on() -> bool:
    from audiomind.config import settings  # lazy: the rules stay pure

    return bool(settings.master_genre_targets)


def _target_explanation(target: float) -> str:
    if target <= -14.0:
        return (
            f"Objetivo de {fmt(target)} LUFS para streaming: es el nivel al que "
            "Spotify y YouTube normalizan, así que más fuerte no sonaría mejor allí."
        )
    return (
        f"Objetivo de {fmt(target)} LUFS para streaming: un poco por encima de la "
        "normalización de las plataformas, para conservar pegada sin que lo bajen "
        "con distorsión."
    )


def _cap_sentence(capped: bool, cap: float, unit: str = "dB", where: str = "el master") -> str:
    if not capped:
        return ""
    return (
        f" Es el máximo seguro ({fmt(cap)} {unit}): la diferencia es mayor, y "
        f"corregirla entera en {where} suele sonar forzado."
    )


def _band_limited_air(deviations: list[ToneDeviation]) -> float | None:
    """The 10 kHz deviation when the recording has nothing above ~8 kHz
    (phone takes, heavily compressed files), else ``None``."""
    air = deviation_at(deviations, 10000)
    top = deviation_at(deviations, 15000)
    if air is None or top is None:
        return None
    if air <= BAND_LIMITED_AIR_DB and top <= BAND_LIMITED_TOP_DB:
        return air
    return None


def _brightness(deviations: list[ToneDeviation]) -> ParameterAdjustment | None:
    deviation = deviation_at(deviations, *BRIGHTNESS_BANDS_HZ)
    if deviation is None or abs(deviation) < TONE_THRESHOLD_DB:
        return None
    if deviation < 0 and _band_limited_air(deviations) is not None:
        # Bloque 5C A3: no content up there, so a boost only lifts hiss;
        # _band_limited_note says so on the card.
        return None
    cap = MAX_DELTA["clarity_brightness_db"]
    step, capped = _proportional(deviation, cap)
    if deviation < 0:
        return ParameterAdjustment(
            param="clarity_brightness_db",
            delta=step,
            capped=capped,
            explanation=(
                f"Subimos {fmt(step)} dB el brillo (8 kHz) porque a los agudos "
                f"(6-10 kHz) les faltan {fmt(abs(deviation))} dB frente a la música "
                f"publicada.{_cap_sentence(capped, cap)}"
            ),
        )
    return ParameterAdjustment(
        param="clarity_brightness_db",
        delta=-step,
        capped=capped,
        explanation=(
            f"Bajamos {fmt(step)} dB el brillo (8 kHz) porque los agudos (6-10 kHz) "
            f"están {fmt(deviation)} dB por encima de la música publicada y pueden "
            f"sonar ásperos.{_cap_sentence(capped, cap)}"
        ),
    )


def _compression(analysis: AnalysisResult) -> ParameterAdjustment | None:
    crest = analysis.crest_factor_db or 0.0
    if crest <= 0.0 or analysis.is_already_mastered:
        return None
    cap = MAX_DELTA["compression_ratio"]
    if crest >= WIDE_CREST_DB:
        raw = (crest - WIDE_CREST_ANCHOR_DB) * COMPRESSION_PER_CREST_DB
        step, capped = round(min(raw, cap), 1), raw > cap + 1e-9
        return ParameterAdjustment(
            param="compression_ratio",
            delta=step,
            capped=capped,
            explanation=(
                f"Subimos {fmt(step)} la relación de compresión porque la dinámica "
                f"es muy amplia (factor de cresta de {fmt(crest)} dB): así el "
                "limitador trabaja menos y el resultado suena más estable."
                f"{_cap_sentence(capped, cap, 'de relación')}"
            ),
        )
    if crest <= SQUASHED_CREST_DB:
        raw = (SQUASHED_CREST_ANCHOR_DB - crest) * COMPRESSION_PER_CREST_DB
        step, capped = round(min(raw, cap), 1), raw > cap + 1e-9
        return ParameterAdjustment(
            param="compression_ratio",
            delta=-step,
            capped=capped,
            explanation=(
                f"Bajamos {fmt(step)} la relación de compresión porque la mezcla "
                f"ya llega muy comprimida (factor de cresta de {fmt(crest)} dB)."
                f"{_cap_sentence(capped, cap, 'de relación')}"
            ),
        )
    return None


def _band_limited_note(deviations: list[ToneDeviation]) -> RecommendationNote | None:
    """Why a band-limited take gets no brightness move (Bloque 5C A3)."""
    air = _band_limited_air(deviations)
    deviation = deviation_at(deviations, *BRIGHTNESS_BANDS_HZ)
    if air is None or deviation is None or deviation > -TONE_THRESHOLD_DB:
        return None
    return RecommendationNote(
        code="band_limited_no_brightness",
        explanation=(
            "No subimos el brillo: la grabación casi no tiene contenido por encima "
            f"de unos 8 kHz ({fmt(abs(air))} dB menos a 10 kHz que la música "
            "publicada) y subir esa zona solo levantaría ruido."
        ),
    )


def _master_notes(deviations: list[ToneDeviation], mixing: bool) -> list[RecommendationNote]:
    """Gaps the master does not move: the chain's reference EQ handles them."""
    band_limited = _band_limited_note(deviations)
    if mixing:
        return [band_limited] if band_limited else []
    notes: list[RecommendationNote] = [band_limited] if band_limited else []
    low = deviation_at(deviations, LOW_BAND_HZ)
    if low is not None and abs(low) >= TONE_THRESHOLD_DB:
        where = "por encima" if low > 0 else "por debajo"
        notes.append(
            RecommendationNote(
                code="low_end_reference_eq",
                explanation=(
                    f"Los graves están {fmt(abs(low))} dB {where} de la música "
                    "publicada; el EQ de referencia de la cadena los acerca, sin un "
                    "ajuste extra."
                ),
            )
        )
    mud = deviation_at(deviations, MUD_BAND_HZ)
    if mud is not None and mud >= TONE_THRESHOLD_DB:
        notes.append(
            RecommendationNote(
                code="mud_reference_eq",
                explanation=(
                    f"Hay {fmt(mud)} dB de más en los medios graves (400 Hz); el EQ "
                    "de referencia de la cadena lo limpia."
                ),
            )
        )
    return notes


def _stem_trims(deviations: list[ToneDeviation]) -> list[StemTrim]:
    trims: list[StemTrim] = []

    def add(stem: StemTrimKey, db: float, capped: bool, text: str) -> None:
        trims.append(
            StemTrim(
                stem=stem,
                db=round(db, 1),
                capped=capped,
                explanation=text + _cap_sentence(capped, MAX_STEM_TRIM_DB, where="la mezcla"),
            )
        )

    low = deviation_at(deviations, LOW_BAND_HZ)
    if low is not None and abs(low) >= TONE_THRESHOLD_DB:
        step, capped = _proportional(low, MAX_STEM_TRIM_DB)
        if low < 0:
            add(
                "bass_db",
                step,
                capped,
                f"Subimos {fmt(step)} dB el bajo porque a la mezcla le faltan "
                f"{fmt(abs(low))} dB de graves frente a la música publicada.",
            )
        else:
            add(
                "bass_db",
                -step,
                capped,
                f"Bajamos {fmt(step)} dB el bajo porque los graves sobran "
                f"{fmt(low)} dB frente a la música publicada y tapan el resto.",
            )

    mud = deviation_at(deviations, MUD_BAND_HZ)
    if mud is not None and mud >= TONE_THRESHOLD_DB:
        step, capped = _proportional(mud, MAX_STEM_TRIM_DB)
        add(
            "other_db",
            -step,
            capped,
            f"Bajamos {fmt(step)} dB los instrumentos porque hay {fmt(mud)} dB de "
            "más en los medios graves (400 Hz), lo que suele sonar embarrado.",
        )

    presence = deviation_at(deviations, PRESENCE_BAND_HZ)
    if presence is not None and presence <= -TONE_THRESHOLD_DB:
        step, capped = _proportional(presence, MAX_STEM_TRIM_DB)
        add(
            "vocals_db",
            step,
            capped,
            f"Subimos {fmt(step)} dB la voz porque falta presencia (2,5 kHz): "
            f"{fmt(abs(presence))} dB bajo la música publicada.",
        )
    return trims


def _quality_reasons(
    analysis: AnalysisResult, deviations: list[ToneDeviation]
) -> list[str]:
    """Signals that the RECORDING, not the mix, limits the result (IA2)."""
    reasons: list[str] = []
    air = _band_limited_air(deviations)
    if air is not None:
        reasons.append(
            f"faltan los agudos desde unos 8 kHz ({fmt(abs(air))} dB a 10 kHz), "
            "como en grabaciones de celular o archivos muy comprimidos"
        )
    extreme = [
        d
        for d in deviations
        if d.band_hz in (150, 400, 1000, 2500) and abs(d.deviation_db) >= EXTREME_BAND_DB
    ]
    if extreme:
        worst = max(extreme, key=lambda d: abs(d.deviation_db))
        side = "de más" if worst.deviation_db > 0 else "de menos"
        reasons.append(
            f"en {BAND_LABEL[worst.band_hz]} hay {fmt(abs(worst.deviation_db))} dB "
            f"{side}, un desequilibrio que suele venir de la toma"
        )
    if -70.0 < analysis.integrated_lufs < VERY_QUIET_LUFS:
        reasons.append(
            f"el nivel es muy bajo ({fmt(analysis.integrated_lufs)} LUFS) y al "
            "subirlo sube también el ruido de fondo"
        )
    return reasons


def _warnings(
    analysis: AnalysisResult,
    verdict: AudioVerdict,
    target: float,
    ceiling: float,
    stems_ready: bool,
    *,
    genre: str,
    confident: bool,
    chosen: bool,
    deviations: list[ToneDeviation],
) -> list[RecommendationWarning]:
    warnings: list[RecommendationWarning] = []
    if analysis.is_already_mastered:
        warnings.append(
            RecommendationWarning(
                code="already_mastered",
                message=(
                    "Este audio ya parece masterizado "
                    f"({_percent(analysis.mastering_confidence)} de confianza). "
                    "Masterizarlo otra vez puede quitarle dinámica: compara con el "
                    "volumen igualado antes de quedarte con el resultado."
                ),
            )
        )
    peak = shown_true_peak(analysis)
    if peak >= PEAK_WARNING_DB:
        warnings.append(
            RecommendationWarning(
                code="peaks_over_zero",
                message=(
                    f"Hay picos en {fmt(peak)} dBTP: la mezcla toca "
                    "0 dB y puede tener recorte digital. El limitador del master deja "
                    f"los picos en {fmt(ceiling)} dBTP."
                ),
            )
        )
    if analysis.integrated_lufs > target + LOUDER_MARGIN_LU:
        warnings.append(
            RecommendationWarning(
                code="louder_than_target",
                message=(
                    f"El audio ya suena a {fmt(analysis.integrated_lufs)} LUFS, más "
                    f"fuerte que el objetivo ({fmt(target)} LUFS). El master lo "
                    "bajará; con el volumen igualado vas a escuchar la diferencia "
                    "real."
                ),
            )
        )
    if not chosen and not confident:
        guess = (
            f" (parece {GENRE_LABEL[genre]}, con {_percent(analysis.genre_confidence)} "
            "de confianza)"
            if genre in GENRE_LABEL
            else ""
        )
        warnings.append(
            RecommendationWarning(
                code="low_genre_confidence",
                message=(
                    f"No estamos seguros del género{guess}: usamos Pulido y "
                    "referencias neutrales. Si lo sabes, elígelo y recalculamos la "
                    "propuesta."
                ),
            )
        )
    quality = _quality_reasons(analysis, deviations)
    if quality:
        message = (
            "La grabación limita el resultado: el master no puede recuperar lo que "
            "no se grabó. Medimos que " + "; ".join(quality) + "."
        )
        warnings.append(
            RecommendationWarning(code="recording_quality", message=message[:400])
        )
    if 0.0 < analysis.duration_seconds < SHORT_AUDIO_SECONDS:
        warnings.append(
            RecommendationWarning(
                code="short_audio",
                message=(
                    f"El audio dura {fmt(analysis.duration_seconds, 0)} s: con tan "
                    "poco material las mediciones son menos fiables."
                ),
            )
        )
    if verdict.reasoning_key == "unmeasurable":
        warnings.append(
            RecommendationWarning(
                code="unmeasurable",
                message=(
                    "No pudimos medir la dinámica del audio; la propuesta usa los "
                    "valores del preset sin ajustes."
                ),
            )
        )
    if verdict.recommended_path == "mix_then_master" and not stems_ready:
        warnings.append(
            RecommendationWarning(
                code="mix_needs_stems",
                message=(
                    "Para mezclar primero, Brik separa la canción en stems al "
                    "aprobar; ese paso tarda unos minutos."
                ),
            )
        )
    return warnings


def _mix_reason(
    analysis: AnalysisResult, verdict: AudioVerdict, deviations: list[ToneDeviation]
) -> str:
    """Why this track needs a mix before the master, with the measured numbers (IA1)."""
    reasons: list[str] = []
    crest = analysis.crest_factor_db or 0.0
    if verdict.reasoning_key == "unmeasurable":
        reasons.append("no pudimos medir su dinámica, y es más seguro mezclar primero")
    elif crest >= WIDE_CREST_DB and (analysis.dynamic_range_db or 0.0) >= 10.0:
        reasons.append(
            f"tiene la dinámica de una toma sin mezclar (picos {fmt(crest)} dB sobre "
            f"el promedio y {fmt(analysis.dynamic_range_db)} dB entre las partes "
            "fuertes y las suaves)"
        )
    far = clear_imbalance(deviations) or [
        d
        for d in sorted(deviations, key=lambda d: abs(d.deviation_db), reverse=True)
        if d.band_hz in BAND_LABEL and abs(d.deviation_db) >= TONE_THRESHOLD_DB
    ]
    for item in far[:2]:
        if item.deviation_db < 0:
            reasons.append(
                f"en {BAND_LABEL[item.band_hz]} faltan {fmt(abs(item.deviation_db))} dB"
            )
        else:
            reasons.append(
                f"en {BAND_LABEL[item.band_hz]} sobran {fmt(item.deviation_db)} dB"
            )
    if not reasons:
        reasons.append("el balance entre instrumentos todavía no está resuelto")
    # The card's title already says the track needs a mix first (Bloque 5C
    # A4): the reason gives only what was measured.
    return ("Lo que medimos: " + "; ".join(reasons) + ".")[:400]


def _marked_reason(reason: str, marked: MixState | None) -> str:
    if marked != "unmixed":
        return reason
    return ("Lo marcaste como sin mezclar. " + reason)[:400]


def _summary(route: str, preset_name: str, target: float, mixing: bool) -> str:
    if mixing:
        return (
            "El plan: separar los stems, ajustar la mezcla stem por stem y "
            f"masterizar con {preset_name} a {fmt(target)} LUFS."
        )
    if route == "master_only":
        return (
            "La mezcla ya está terminada: proponemos masterizarla directo con "
            f"{preset_name} a {fmt(target)} LUFS, sin tocar el balance."
        )
    return f"Proponemos masterizar con {preset_name} a {fmt(target)} LUFS."


def detected_mix_state(analysis: AnalysisResult, verdict: AudioVerdict) -> MixState:
    """Where the track is, as the analysis heard it (Bloque 5C, C1)."""
    if analysis.is_already_mastered:
        return "mastered"
    return "unmixed" if verdict.recommended_path == "mix_then_master" else "mixed"


def _as_marked(
    analysis: AnalysisResult, verdict: AudioVerdict, state: MixState
) -> tuple[AnalysisResult, AudioVerdict]:
    """The analysis and verdict as the user's correction says (C1): the rules
    then run unchanged on what the user confirmed."""
    route = "mix_then_master" if state == "unmixed" else "master_only"
    reason = {
        "unmixed": "raw_mix_detected",
        "mixed": "finished_mix_detected",
        "mastered": "already_mastered",
    }[state]
    verdict_update: dict[str, object] = {
        "needs_mix": state == "unmixed",
        "recommended_path": route,
    }
    if verdict.reasoning_key != "unmeasurable":
        verdict_update["reasoning_key"] = reason
    return (
        analysis.model_copy(update={"is_already_mastered": state == "mastered"}),
        verdict.model_copy(update=verdict_update),
    )


def shown_true_peak(analysis: AnalysisResult) -> float:
    """The peak a user reads: the real true peak, else (analyses stored before
    it existed) the stored sample peak. The rules that DECIDE keep reading
    ``analysis.true_peak_db`` (see its note in ``models.audio``)."""
    if analysis.true_peak_dbtp is not None:
        return float(analysis.true_peak_dbtp)
    return float(analysis.true_peak_db)


def build_recommendation(
    analysis: AnalysisResult,
    verdict: AudioVerdict,
    *,
    stems_ready: bool = False,
    spectrum_measured: bool | None = None,
    band_energies_db: list[float] | None = None,
    genre_override: str | None = None,
    mix_state_override: MixState | None = None,
    key: KeyEstimate | None = None,
    instruments: list[str] | None = None,
    destination: Destination | None = None,
    louder: bool = False,
) -> BrikRecommendation:
    """The proposal for one measured track. Pure; see the module docstring.

    Args:
        analysis: The track's measured analysis.
        verdict: ``build_verdict(analysis, bands)``: the route. Its
            genre-relative ``deficiencies`` are shown, not used for the moves.
        stems_ready: Whether the project already has its stems separated.
        spectrum_measured: Whether the spectrum was measured. Defaults to
            "``band_energies_db`` was given".
        band_energies_db: ``analyze_band_energies`` of the original; drives the
            tonal moves through ``tonal_balance`` (Bloque 5B, IA4).
        genre_override: A genre the user picked in the card (IA3). It is
            trusted as confident, and the analysis' guess is kept beside it.
        mix_state_override: "Corregir" in "Lo que escuché" (Bloque 5C, C1):
            the user says the track is unmixed, mixed or already mastered,
            and the route follows it.
        key: The estimated key (``analysis.key``), shown, never acted on.
        instruments: The stems that carry sound, once separated.
        destination: Where the master goes (Bloque 6 Q3); read only with
            ``MASTER_GENRE_TARGETS`` on. ``None`` is streaming.
        louder: The "más fuerte" option for urban genres (Bloque 6 Q3); read
            only with ``MASTER_GENRE_TARGETS`` on.
    """
    heard_state = detected_mix_state(analysis, verdict)
    if mix_state_override is not None:
        analysis, verdict = _as_marked(analysis, verdict, mix_state_override)
    # A genre the user picked in the console replaces ``detected_genre``; the
    # card still shows what the detector heard (``auto_genre``).
    detected = (
        analysis.auto_genre if analysis.genre_source == "user" else analysis.detected_genre
    ) or "other"
    chosen = genre_override is not None
    genre: str = genre_override if genre_override is not None else detected
    confident = chosen or analysis.genre_confidence >= GENRE_CONFIDENT
    mixing = verdict.recommended_path == "mix_then_master"
    measurable = verdict.reasoning_key != "unmeasurable"
    deviations = tonal_deviations(band_energies_db) if measurable else []

    preset_id, preset_explanation = choose_preset(
        analysis, genre, confident=confident, chosen=chosen
    )
    chain = PRESET_CHAINS[preset_id]
    target = float(chain["target_lufs"])
    ceiling = float(chain.get("limiter_ceiling_db", -1.0))
    target_text = _target_explanation(target)
    goes_to: Destination = "streaming"
    if _genre_targets_on() and measurable:
        goes_to = destination or "streaming"
        # An already-mastered track keeps the light preset's target unless
        # the user asks for another destination or for more loudness.
        if goes_to != "streaming" or louder or not analysis.is_already_mastered:
            chosen_target = master_target(
                genre if confident else "other",
                goes_to,
                louder=louder,
                lufs=float(analysis.integrated_lufs),
                peak_db=float(analysis.true_peak_db),
                fallback=target,
            )
            target = chosen_target.target_lufs
            ceiling = chosen_target.ceiling_db
            target_text = chosen_target.explanation

    quality = _quality_reasons(analysis, deviations)
    adjustments: list[ParameterAdjustment] = []
    if measurable:
        for rule in (_brightness(deviations), _compression(analysis)):
            if rule is not None:
                adjustments.append(rule)

    mix = None
    if mixing:
        mix = MixRecommendation(
            stems_ready=stems_ready,
            auto_balance=True,
            auto_balance_explanation=(
                "Activamos el balance automático: Brik mide la voz frente a la base "
                "rítmica y la ajusta como máximo 6 dB."
            ),
            stem_trims=_stem_trims(deviations),
        )

    return BrikRecommendation(
        route=verdict.recommended_path,
        summary=_summary(verdict.recommended_path, chain["display_name"], target, mixing),
        mix_reason=_marked_reason(
            _mix_reason(analysis, verdict, deviations), mix_state_override
        )
        if mixing
        else None,
        input=RecommendationInput(
            genre=genre,
            genre_confidence=round(float(analysis.genre_confidence), 2),
            genre_confident=confident,
            genre_source="user" if chosen else "detected",
            detected_genre=detected,
            tempo_bpm=round(float(analysis.tempo_bpm), 1),
            integrated_lufs=round(float(analysis.integrated_lufs), 1),
            true_peak_db=round(shown_true_peak(analysis), 1),
            crest_factor_db=round(float(analysis.crest_factor_db), 1),
            dynamic_range_db=round(float(analysis.dynamic_range_db), 1),
            already_mastered=bool(analysis.is_already_mastered),
            duration_seconds=round(float(analysis.duration_seconds), 1),
            stems_ready=stems_ready,
            spectrum_measured=(
                bool(deviations) if spectrum_measured is None else spectrum_measured
            ),
            deficiencies=list(verdict.deficiencies),
            tone=[
                ToneReading(band_hz=d.band_hz, deviation_db=d.deviation_db)
                for d in deviations
            ],
            mix_state=mix_state_override or heard_state,
            mix_state_source="user" if mix_state_override else "detected",
            detected_mix_state=heard_state,
            key_tonic=key.tonic if key else None,
            key_mode=key.mode if key else None,
            key_confidence=key.confidence if key else None,
            recording_quality="limited" if quality else "good",
            recording_issues=[issue[:200] for issue in quality],
            instruments=list(instruments or []),
        ),
        master=MasterRecommendation(
            preset_id=preset_id,
            preset_name=chain["display_name"],
            destination=goes_to,
            target_lufs_db=target,
            limiter_ceiling_db=ceiling,
            preset_explanation=preset_explanation,
            target_explanation=target_text,
            adjustments=adjustments,
            notes=_master_notes(deviations, mixing) if measurable else [],
        ),
        mix=mix,
        warnings=_warnings(
            analysis,
            verdict,
            target,
            ceiling,
            stems_ready,
            genre=genre,
            confident=confident,
            chosen=chosen,
            deviations=deviations,
        ),
    )
