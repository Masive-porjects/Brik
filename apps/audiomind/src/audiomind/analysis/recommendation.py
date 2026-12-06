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

from audiomind.models.audio import AnalysisResult, AudioVerdict, Deficiency
from audiomind.models.brik import (
    AdjustableParam,
    BrikRecommendation,
    MasterRecommendation,
    MixRecommendation,
    ParameterAdjustment,
    PresetId,
    RecommendationInput,
    RecommendationNote,
    RecommendationWarning,
    StemTrim,
    StemTrimKey,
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

#: Under this genre confidence the genre is not followed: Pulido, the neutral
#: preset, is safer than a character preset built for the wrong style. Same
#: threshold the mix emphasis uses (``emphasis.CONFIDENCE_THRESHOLD``).
LOW_GENRE_CONFIDENCE: Final = 0.5

#: Largest move any single proposal makes on a mastering knob.
MAX_DELTA: Final[dict[AdjustableParam, float]] = {
    "clarity_brightness_db": 1.5,
    "compression_ratio": 0.5,
    "transient_boost_db": 0.5,
}

#: Largest stem trim a proposal makes (the faders themselves allow ±6 dB).
MAX_STEM_TRIM_DB: Final = 1.5

#: A band gap at or above this many dB moves the knob by the full step; a
#: smaller (but reported) gap moves it by :data:`SMALL_STEP_RATIO` of it.
FULL_STEP_GAP_DB: Final = 3.0
SMALL_STEP_RATIO: Final = 2.0 / 3.0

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

HIGH_BANDS_HZ: Final = (6000, 10000, 15000)
LOW_BANDS_HZ: Final = (60, 150)
MUD_BAND_HZ: Final = 400
PRESENCE_BAND_HZ: Final = 2500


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
    return f"de {label}" if label else "de referencia"


# ── Rules ───────────────────────────────────────────────────────────────


def _largest_gap(deficiencies: list[Deficiency], bands: tuple[int, ...]) -> Deficiency | None:
    """The biggest reported gap among ``bands`` (``deficiencies`` is pre-sorted)."""
    for item in deficiencies:
        if item.band_hz in bands:
            return item
    return None


def _gap(deficiencies: list[Deficiency], band: int) -> Deficiency | None:
    return _largest_gap(deficiencies, (band,))


def _step(gap_db: float, full_step: float) -> float:
    """The move for a gap: the full step from :data:`FULL_STEP_GAP_DB` on."""
    if abs(gap_db) >= FULL_STEP_GAP_DB:
        return full_step
    return round(full_step * SMALL_STEP_RATIO, 1)


def choose_preset(analysis: AnalysisResult) -> tuple[PresetId, str]:
    """The preset and the sentence that explains it."""
    genre = analysis.detected_genre or "other"
    if analysis.is_already_mastered:
        return (
            "natural",
            "Proponemos Crudo porque el audio ya parece masterizado: es la cadena "
            "más suave y conserva la dinámica que ya tiene.",
        )
    if genre not in GENRE_PRESET or genre == "other" or (
        analysis.genre_confidence < LOW_GENRE_CONFIDENCE
    ):
        return (
            "universal",
            "Proponemos Pulido, la cadena más equilibrada, porque no hay un género "
            "claro que pida otro carácter.",
        )
    preset_id = GENRE_PRESET[genre]
    name = PRESET_CHAINS[preset_id]["display_name"]
    return (
        preset_id,
        f"Proponemos {name} porque es el preset pensado para {GENRE_LABEL[genre]} "
        f"(género detectado con {_percent(analysis.genre_confidence)} de confianza).",
    )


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


def _brightness(deficiencies: list[Deficiency], genre: str) -> ParameterAdjustment | None:
    gap = _largest_gap(deficiencies, HIGH_BANDS_HZ)
    if gap is None:
        return None
    step = _step(gap.delta_db, MAX_DELTA["clarity_brightness_db"])
    reference = _genre_phrase(genre)
    if gap.direction == "lacks":
        return ParameterAdjustment(
            param="clarity_brightness_db",
            delta=step,
            explanation=(
                f"Subimos {fmt(step)} dB el brillo (8 kHz) porque a la mezcla le "
                f"faltan {fmt(abs(gap.delta_db))} dB de agudos frente a la "
                f"referencia {reference}."
            ),
        )
    return ParameterAdjustment(
        param="clarity_brightness_db",
        delta=-step,
        explanation=(
            f"Bajamos {fmt(step)} dB el brillo (8 kHz) porque los agudos están "
            f"{fmt(abs(gap.delta_db))} dB por encima de la referencia {reference} "
            "y pueden sonar ásperos."
        ),
    )


def _compression(analysis: AnalysisResult) -> ParameterAdjustment | None:
    crest = analysis.crest_factor_db or 0.0
    if crest <= 0.0 or analysis.is_already_mastered:
        return None
    step = MAX_DELTA["compression_ratio"]
    if crest >= WIDE_CREST_DB:
        return ParameterAdjustment(
            param="compression_ratio",
            delta=step,
            explanation=(
                f"Subimos {fmt(step)} la relación de compresión porque la dinámica "
                f"es muy amplia (factor de cresta de {fmt(crest)} dB): así el "
                "limitador trabaja menos y el resultado suena más estable."
            ),
        )
    if crest <= SQUASHED_CREST_DB:
        return ParameterAdjustment(
            param="compression_ratio",
            delta=-step,
            explanation=(
                f"Bajamos {fmt(step)} la relación de compresión porque la mezcla "
                f"ya llega muy comprimida (factor de cresta de {fmt(crest)} dB)."
            ),
        )
    return None


def _master_notes(
    deficiencies: list[Deficiency], genre: str, mixing: bool
) -> list[RecommendationNote]:
    """Gaps the master does not move: the chain's reference EQ handles them."""
    if mixing:
        return []
    notes: list[RecommendationNote] = []
    low = _largest_gap(deficiencies, LOW_BANDS_HZ)
    if low is not None:
        where = "por debajo" if low.direction == "lacks" else "por encima"
        notes.append(
            RecommendationNote(
                code="low_end_reference_eq",
                explanation=(
                    f"Los graves están {fmt(abs(low.delta_db))} dB {where} de la "
                    f"referencia {_genre_phrase(genre)}; el EQ de referencia de la "
                    "cadena ya los corrige, sin un ajuste extra."
                ),
            )
        )
    mud = _gap(deficiencies, MUD_BAND_HZ)
    if mud is not None and mud.direction == "excess":
        notes.append(
            RecommendationNote(
                code="mud_reference_eq",
                explanation=(
                    f"Hay {fmt(abs(mud.delta_db))} dB de más en los medios graves "
                    "(400 Hz); el EQ de referencia de la cadena lo limpia."
                ),
            )
        )
    return notes


def _stem_trims(deficiencies: list[Deficiency]) -> list[StemTrim]:
    trims: list[StemTrim] = []

    def add(stem: StemTrimKey, db: float, text: str) -> None:
        trims.append(StemTrim(stem=stem, db=round(db, 1), explanation=text))

    low = _largest_gap(deficiencies, LOW_BANDS_HZ)
    if low is not None:
        step = _step(low.delta_db, MAX_STEM_TRIM_DB)
        if low.direction == "lacks":
            add(
                "bass_db",
                step,
                f"Subimos {fmt(step)} dB el bajo porque a la mezcla le faltan "
                f"{fmt(abs(low.delta_db))} dB de graves.",
            )
        else:
            add(
                "bass_db",
                -step,
                f"Bajamos {fmt(step)} dB el bajo porque los graves sobran "
                f"{fmt(abs(low.delta_db))} dB y tapan el resto.",
            )

    mud = _gap(deficiencies, MUD_BAND_HZ)
    if mud is not None and mud.direction == "excess":
        step = _step(mud.delta_db, MAX_STEM_TRIM_DB)
        add(
            "other_db",
            -step,
            f"Bajamos {fmt(step)} dB los instrumentos porque hay "
            f"{fmt(abs(mud.delta_db))} dB de más en los medios graves (400 Hz), "
            "lo que suele sonar embarrado.",
        )

    presence = _gap(deficiencies, PRESENCE_BAND_HZ)
    if presence is not None and presence.direction == "lacks":
        step = _step(presence.delta_db, MAX_STEM_TRIM_DB)
        add(
            "vocals_db",
            step,
            f"Subimos {fmt(step)} dB la voz porque falta presencia (2,5 kHz): "
            f"{fmt(abs(presence.delta_db))} dB bajo la referencia.",
        )
    return trims


def _warnings(
    analysis: AnalysisResult,
    verdict: AudioVerdict,
    target: float,
    ceiling: float,
    stems_ready: bool,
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
    if analysis.true_peak_db >= PEAK_WARNING_DB:
        warnings.append(
            RecommendationWarning(
                code="peaks_over_zero",
                message=(
                    f"Hay picos en {fmt(analysis.true_peak_db)} dBFS: la mezcla toca "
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
    genre = analysis.detected_genre or "other"
    if (
        not analysis.is_already_mastered
        and genre in GENRE_LABEL
        and analysis.genre_confidence < LOW_GENRE_CONFIDENCE
    ):
        warnings.append(
            RecommendationWarning(
                code="low_genre_confidence",
                message=(
                    f"El género parece {GENRE_LABEL[genre]}, pero solo con "
                    f"{_percent(analysis.genre_confidence)} de confianza; por eso "
                    "proponemos Pulido, el preset más neutro."
                ),
            )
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


def _summary(route: str, preset_name: str, target: float, mixing: bool) -> str:
    if mixing:
        return (
            "La canción viene sin mezclar: proponemos separarla en stems, "
            f"balancearla y después masterizarla con {preset_name} a "
            f"{fmt(target)} LUFS."
        )
    if route == "master_only":
        return (
            "La mezcla ya está terminada: proponemos masterizarla directo con "
            f"{preset_name} a {fmt(target)} LUFS, sin tocar el balance."
        )
    return f"Proponemos masterizar con {preset_name} a {fmt(target)} LUFS."


def build_recommendation(
    analysis: AnalysisResult,
    verdict: AudioVerdict,
    *,
    stems_ready: bool = False,
    spectrum_measured: bool | None = None,
) -> BrikRecommendation:
    """The proposal for one measured track. Pure; see the module docstring.

    Args:
        analysis: The track's measured analysis.
        verdict: ``build_verdict(analysis, bands)``; its ``deficiencies`` drive
            the spectral rules (empty when the spectrum was not measured).
        stems_ready: Whether the project already has its stems separated.
        spectrum_measured: Whether ``verdict.deficiencies`` comes from a real
            spectrum measurement. Defaults to "there is at least one gap".
    """
    genre = analysis.detected_genre or "other"
    deficiencies = list(verdict.deficiencies)
    mixing = verdict.recommended_path == "mix_then_master"
    measurable = verdict.reasoning_key != "unmeasurable"

    preset_id, preset_explanation = choose_preset(analysis)
    chain = PRESET_CHAINS[preset_id]
    target = float(chain["target_lufs"])
    ceiling = float(chain.get("limiter_ceiling_db", -1.0))

    adjustments: list[ParameterAdjustment] = []
    if measurable:
        for rule in (_brightness(deficiencies, genre), _compression(analysis)):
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
            stem_trims=_stem_trims(deficiencies) if measurable else [],
        )

    return BrikRecommendation(
        route=verdict.recommended_path,
        summary=_summary(verdict.recommended_path, chain["display_name"], target, mixing),
        input=RecommendationInput(
            genre=genre,
            genre_confidence=round(float(analysis.genre_confidence), 2),
            tempo_bpm=round(float(analysis.tempo_bpm), 1),
            integrated_lufs=round(float(analysis.integrated_lufs), 1),
            true_peak_db=round(float(analysis.true_peak_db), 1),
            crest_factor_db=round(float(analysis.crest_factor_db), 1),
            dynamic_range_db=round(float(analysis.dynamic_range_db), 1),
            already_mastered=bool(analysis.is_already_mastered),
            duration_seconds=round(float(analysis.duration_seconds), 1),
            stems_ready=stems_ready,
            spectrum_measured=(
                bool(deficiencies) if spectrum_measured is None else spectrum_measured
            ),
            deficiencies=deficiencies,
        ),
        master=MasterRecommendation(
            preset_id=preset_id,
            preset_name=chain["display_name"],
            target_lufs_db=target,
            limiter_ceiling_db=ceiling,
            preset_explanation=preset_explanation,
            target_explanation=_target_explanation(target),
            adjustments=adjustments,
            notes=_master_notes(deficiencies, genre, mixing) if measurable else [],
        ),
        mix=mix,
        warnings=_warnings(analysis, verdict, target, ceiling, stems_ready),
    )
