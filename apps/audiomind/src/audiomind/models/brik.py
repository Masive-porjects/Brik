"""Brik IA recommendation models (Bloque 5, "Brik IA recomienda, tú apruebas").

A recommendation is a PROPOSAL: it names a mastering preset, a few bounded
adjustments on top of it, an optional stem balance and the warnings the user
should read first. Every number in it comes from the deterministic rules in
``audiomind.analysis.recommendation``; an optional LLM may only rewrite the
``explanation`` / ``message`` strings (see ``services.brik_recommendation``).

Nothing here runs DSP. The studio applies a proposal only after the user
approves it, through the existing mix and master endpoints.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from audiomind.models.audio import Deficiency, RouteId

#: Version of the rule set that produced a proposal, stored with it so a saved
#: proposal can always be traced to the rules that wrote it.
RULES_VERSION = "brik-rules/2"

PresetId = Literal[
    "universal",
    "fuego",
    "claridad",
    "cinta",
    "natural",
    "espacial",
    "cinematico",
    "empuje",
]

#: Mastering knobs a proposal may move, as a DELTA on the preset's own value.
#: The studio adds the delta to its preset and clamps to the knob's range.
AdjustableParam = Literal[
    "clarity_brightness_db",
    "compression_ratio",
    "transient_boost_db",
]

StemTrimKey = Literal["drums_db", "bass_db", "other_db", "vocals_db"]

#: Genres the card's picker offers (Bloque 5B, IA3): the analyzer's ids.
GenreId = Literal[
    "hip_hop",
    "reggaeton",
    "electronic",
    "metal",
    "pop",
    "rock",
    "jazz",
    "acoustic",
    "classical",
    "other",
]

WarningCode = Literal[
    "already_mastered",
    "peaks_over_zero",
    "louder_than_target",
    "low_genre_confidence",
    "short_audio",
    "unmeasurable",
    "mix_needs_stems",
    "recording_quality",
]

#: "club" and "cd" only behind MASTER_GENRE_TARGETS (Bloque 6 Q3).
Destination = Literal["streaming", "club", "cd"]

TextSource = Literal["rules", "llm"]

#: Where the track is in production, as Brik heard it or the user corrected
#: it (Bloque 5C, C1): it decides whether the proposal mixes first.
MixState = Literal["unmixed", "mixed", "mastered"]

RecordingQuality = Literal["good", "limited"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToneReading(_Strict):
    """One band's deviation from typical released music (Bloque 5B, IA4)."""

    band_hz: int
    deviation_db: float


class RecommendationInput(_Strict):
    """What the rules read: the measured analysis, as the user can verify it."""

    genre: str
    genre_confidence: float
    #: Bloque 5B (IA3). Defaults keep records saved by brik-rules/1 loading.
    genre_confident: bool = True
    genre_source: Literal["detected", "user"] = "detected"
    detected_genre: str | None = None
    tempo_bpm: float
    integrated_lufs: float
    true_peak_db: float
    crest_factor_db: float
    dynamic_range_db: float
    already_mastered: bool
    duration_seconds: float
    stems_ready: bool
    spectrum_measured: bool
    deficiencies: list[Deficiency] = Field(default_factory=list)
    tone: list[ToneReading] = Field(default_factory=list)
    # ── "Lo que escuché" (Bloque 5C, C1). Defaults keep older records loading.
    mix_state: MixState = "mixed"
    mix_state_source: Literal["detected", "user"] = "detected"
    detected_mix_state: MixState | None = None
    #: Estimated key (``analysis.key``), or ``None`` when not tonal enough or
    #: the original was not on disk.
    key_tonic: str | None = Field(None, max_length=2)
    key_mode: Literal["major", "minor"] | None = None
    key_confidence: float | None = None
    recording_quality: RecordingQuality = "good"
    #: What limits the recording, in the card's words (empty when "good").
    recording_issues: list[str] = Field(default_factory=list)
    #: Instruments heard in the separated stems (``drums``, ``bass``,
    #: ``vocals``, ``other``); empty until the stems exist.
    instruments: list[str] = Field(default_factory=list)


class ParameterAdjustment(_Strict):
    """One knob moved by ``delta`` from the preset's value, and why."""

    param: AdjustableParam
    delta: float
    #: The safe cap held the move back (the explanation says so).
    capped: bool = False
    explanation: str = Field(..., max_length=400)


class StemTrim(_Strict):
    """One stem fader moved by ``db``, and why."""

    stem: StemTrimKey
    db: float = Field(..., ge=-6.0, le=6.0)
    capped: bool = False
    explanation: str = Field(..., max_length=400)


class RecommendationNote(_Strict):
    """A point the rules explain without moving any knob."""

    code: str
    explanation: str = Field(..., max_length=400)


class RecommendationWarning(_Strict):
    code: WarningCode
    message: str = Field(..., max_length=400)


class MasterRecommendation(_Strict):
    preset_id: PresetId
    preset_name: str
    destination: Destination = "streaming"
    target_lufs_db: float
    limiter_ceiling_db: float
    preset_explanation: str = Field(..., max_length=400)
    target_explanation: str = Field(..., max_length=400)
    adjustments: list[ParameterAdjustment] = Field(default_factory=list)
    notes: list[RecommendationNote] = Field(default_factory=list)


class MixRecommendation(_Strict):
    stems_ready: bool
    auto_balance: bool
    auto_balance_explanation: str = Field(..., max_length=400)
    stem_trims: list[StemTrim] = Field(default_factory=list)


class BrikRecommendation(_Strict):
    """The full proposal. ``mix`` is present only when the route mixes first."""

    rules_version: str = RULES_VERSION
    route: RouteId
    summary: str = Field(..., max_length=600)
    #: Route ``mix_then_master`` only: the measured reason (Bloque 5B, IA1).
    mix_reason: str | None = Field(None, max_length=400)
    input: RecommendationInput
    master: MasterRecommendation
    mix: MixRecommendation | None = None
    warnings: list[RecommendationWarning] = Field(default_factory=list)
    text_source: TextSource = "rules"


Decision = Literal["pending", "approved", "adjusted", "discarded"]


class RecommendationResult(_Strict):
    """What the DSP delivered after an approved or adjusted proposal."""

    preset_id: PresetId
    source: Literal["original", "mix"]
    integrated_lufs: float | None = None
    true_peak_db: float | None = None
    #: The ceiling the engine applied (the codec-safe rule can lower it below
    #: the proposal's); ``None`` on results saved before it was kept.
    limiter_ceiling_db: float | None = None
    completed_at: datetime


class BrikRecommendationRecord(_Strict):
    """A proposal as the project keeps it: input, values, text, decision, result."""

    id: str = Field(..., min_length=1, max_length=64)
    created_at: datetime
    recommendation: BrikRecommendation
    decision: Decision = "pending"
    decided_at: datetime | None = None
    result: RecommendationResult | None = None
    #: The user confirmed (or corrected) "Lo que escuché" (Bloque 5C, C1).
    heard_confirmed_at: datetime | None = None
    #: "Deshacer" put the project back as it was before this plan (5C, C2).
    undone_at: datetime | None = None
