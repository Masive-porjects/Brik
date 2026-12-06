"""Brik IA recommendation rules (Bloque 5, R1): one test per genre and case.

The rules are a pure function of an already-measured analysis and its verdict,
so every test builds the numbers directly and never decodes audio.
"""
import sys

sys.path.insert(0, "src")

import re

import pytest

from audiomind.analysis.analyzer import TARGET_BANDS_HZ, get_genre_target_profile
from audiomind.analysis.recommendation import (
    GENRE_PRESET,
    MAX_DELTA,
    MAX_STEM_TRIM_DB,
    build_recommendation,
    fmt,
)
from audiomind.analysis.verdict import build_verdict
from audiomind.models.audio import AnalysisResult
from audiomind.models.brik import BrikRecommendation
from audiomind.processing.presets import PRESET_CHAINS


def _analysis(
    *,
    genre: str = "pop",
    confidence: float = 0.8,
    crest: float = 14.0,
    lufs: float = -16.0,
    peak: float = -1.5,
    mastered: bool = False,
    mastered_conf: float = 0.0,
    duration: float = 180.0,
) -> AnalysisResult:
    return AnalysisResult(
        integrated_lufs=lufs,
        true_peak_db=peak,
        dynamic_range_db=12.0,
        spectral_centroid=3000.0,
        tempo_bpm=96.0,
        duration_seconds=duration,
        sample_rate=44100,
        channels=2,
        detected_genre=genre,
        genre_confidence=confidence,
        crest_factor_db=crest,
        is_already_mastered=mastered,
        mastering_confidence=mastered_conf,
    )


def _bands(genre: str, offsets: dict[int, float] | None = None) -> list[float]:
    """Band energies that sit exactly on the genre profile, moved by ``offsets``.

    ``offsets`` is in dB per band: negative = the band lacks energy.
    """
    profile = get_genre_target_profile(genre)
    offsets = offsets or {}
    return [
        -30.0 + target + offsets.get(band, 0.0)
        for band, target in zip(TARGET_BANDS_HZ, profile, strict=True)
    ]


def _recommend(analysis: AnalysisResult, bands: list[float] | None = None, **kw):
    verdict = build_verdict(analysis, bands)
    return build_recommendation(analysis, verdict, **kw)


# ── Preset by genre ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("genre", "preset"),
    [
        ("hip_hop", "cinematico"),
        ("reggaeton", "fuego"),
        ("electronic", "empuje"),
        ("metal", "empuje"),
        ("pop", "claridad"),
        ("rock", "universal"),
        ("jazz", "cinta"),
        ("acoustic", "natural"),
        ("classical", "espacial"),
        ("other", "universal"),
    ],
)
def test_each_genre_gets_the_preset_built_for_it(genre, preset):
    rec = _recommend(_analysis(genre=genre))
    assert rec.master.preset_id == preset
    assert rec.master.preset_name == PRESET_CHAINS[preset]["display_name"]
    assert rec.master.target_lufs_db == PRESET_CHAINS[preset]["target_lufs"]


def test_every_genre_the_analyzer_emits_is_mapped():
    analyzer_genres = {
        "metal", "hip_hop", "electronic", "reggaeton", "jazz",
        "classical", "acoustic", "pop", "rock", "other",
    }
    assert analyzer_genres == set(GENRE_PRESET)


def test_preset_explanation_names_the_genre_and_its_confidence():
    rec = _recommend(_analysis(genre="hip_hop", confidence=0.8))
    assert rec.master.preset_explanation == (
        "Proponemos Épico porque es el preset pensado para hip-hop "
        "(género detectado con 80 % de confianza)."
    )


def test_low_genre_confidence_falls_back_to_pulido_with_a_warning():
    rec = _recommend(_analysis(genre="hip_hop", confidence=0.4))
    assert rec.master.preset_id == "universal"
    codes = [w.code for w in rec.warnings]
    assert "low_genre_confidence" in codes
    warning = next(w for w in rec.warnings if w.code == "low_genre_confidence")
    assert "hip-hop" in warning.message and "40 %" in warning.message


# ── Loudness target (streaming) ─────────────────────────────────────────


@pytest.mark.parametrize("preset", sorted(PRESET_CHAINS))
def test_every_preset_target_is_inside_the_streaming_range(preset):
    assert -14.0 <= PRESET_CHAINS[preset]["target_lufs"] <= -12.0


def test_target_explanation_for_minus_14_cites_platform_normalization():
    rec = _recommend(_analysis(genre="rock"))
    assert rec.master.destination == "streaming"
    assert rec.master.target_explanation.startswith("Objetivo de −14 LUFS para streaming")


def test_target_explanation_for_a_louder_preset():
    rec = _recommend(_analysis(genre="reggaeton"))
    assert rec.master.target_lufs_db == -12
    assert rec.master.target_explanation.startswith("Objetivo de −12 LUFS para streaming")


# ── Already mastered ────────────────────────────────────────────────────


def test_already_mastered_gets_crudo_and_a_warning_and_no_compression_move():
    rec = _recommend(
        _analysis(genre="hip_hop", crest=8.0, lufs=-9.0, mastered=True, mastered_conf=0.9)
    )
    assert rec.route == "master_only"
    assert rec.master.preset_id == "natural"
    assert all(a.param != "compression_ratio" for a in rec.master.adjustments)
    codes = [w.code for w in rec.warnings]
    assert codes[0] == "already_mastered"
    assert "90 %" in rec.warnings[0].message
    assert "louder_than_target" in codes


# ── Peaks ───────────────────────────────────────────────────────────────


def test_peaks_at_zero_dbfs_warn_and_name_the_limiter_ceiling():
    rec = _recommend(_analysis(genre="pop", peak=0.0))
    warning = next(w for w in rec.warnings if w.code == "peaks_over_zero")
    ceiling = PRESET_CHAINS["claridad"]["limiter_ceiling_db"]
    assert warning.message == (
        "Hay picos en 0 dBTP: la mezcla toca 0 dB y puede tener recorte digital. "
        f"El limitador del master deja los picos en {fmt(ceiling)} dBTP."
    )


def test_peaks_below_full_scale_do_not_warn():
    rec = _recommend(_analysis(peak=-1.0))
    assert "peaks_over_zero" not in [w.code for w in rec.warnings]


# ── Spectral adjustments on the master ──────────────────────────────────


def test_missing_highs_raise_brightness_by_the_full_step():
    analysis = _analysis(genre="pop")
    rec = _recommend(analysis, _bands("pop", {10000: -4.0}))
    adj = next(a for a in rec.master.adjustments if a.param == "clarity_brightness_db")
    assert adj.delta == MAX_DELTA["clarity_brightness_db"] == 1.5
    assert adj.explanation.startswith("Subimos 1,5 dB el brillo (8 kHz)")
    assert "referencia de pop" in adj.explanation


def test_a_small_high_gap_moves_brightness_less():
    rec = _recommend(_analysis(genre="pop"), _bands("pop", {10000: -2.0}))  # gap ≈ 2.6 dB
    adj = next(a for a in rec.master.adjustments if a.param == "clarity_brightness_db")
    assert adj.delta == 1.0


def test_harsh_highs_lower_brightness():
    rec = _recommend(_analysis(genre="rock"), _bands("rock", {6000: +4.0}))
    adj = next(a for a in rec.master.adjustments if a.param == "clarity_brightness_db")
    assert adj.delta == -1.5
    assert adj.explanation.startswith("Bajamos 1,5 dB el brillo")


def test_flat_spectrum_moves_nothing():
    rec = _recommend(_analysis(genre="pop"), _bands("pop"))
    assert rec.master.adjustments == []
    assert rec.master.notes == []


def test_low_gap_on_master_only_route_is_a_note_not_a_knob():
    rec = _recommend(_analysis(genre="hip_hop", crest=14.0), _bands("hip_hop", {60: -4.0}))
    assert rec.route == "master_only"
    assert rec.mix is None
    assert all(a.param != "clarity_brightness_db" for a in rec.master.adjustments)
    note = next(n for n in rec.master.notes if n.code == "low_end_reference_eq")
    assert "por debajo" in note.explanation


# ── Dynamics ────────────────────────────────────────────────────────────


def test_squashed_mix_gets_less_compression():
    rec = _recommend(_analysis(crest=8.5))
    adj = next(a for a in rec.master.adjustments if a.param == "compression_ratio")
    assert adj.delta == -0.5
    assert "8,5 dB" in adj.explanation


def test_wide_dynamics_get_more_compression():
    rec = _recommend(_analysis(crest=18.0))
    adj = next(a for a in rec.master.adjustments if a.param == "compression_ratio")
    assert adj.delta == 0.5


# ── Mix route ───────────────────────────────────────────────────────────


def test_raw_mix_proposes_mixing_first_with_bounded_stem_trims():
    analysis = _analysis(genre="pop", crest=19.0)
    bands = _bands("pop", {60: -5.0, 400: +4.0, 2500: -3.0})
    rec = _recommend(analysis, bands, stems_ready=True)
    assert rec.route == "mix_then_master"
    assert rec.mix is not None
    assert rec.mix.auto_balance is True
    trims = {t.stem: t for t in rec.mix.stem_trims}
    assert trims["bass_db"].db == 1.5
    assert trims["other_db"].db == -1.5
    assert trims["vocals_db"].db == 1.5
    assert all(abs(t.db) <= MAX_STEM_TRIM_DB for t in rec.mix.stem_trims)
    assert trims["bass_db"].explanation.startswith("Subimos 1,5 dB el bajo")
    assert rec.summary.startswith("La canción viene sin mezclar")
    assert "mix_needs_stems" not in [w.code for w in rec.warnings]


def test_raw_mix_without_stems_warns_that_approval_separates_them():
    rec = _recommend(_analysis(crest=19.0), stems_ready=False)
    assert rec.mix is not None and rec.mix.stems_ready is False
    assert "mix_needs_stems" in [w.code for w in rec.warnings]


# ── Other cases ─────────────────────────────────────────────────────────


def test_short_audio_warns():
    rec = _recommend(_analysis(duration=10.0))
    warning = next(w for w in rec.warnings if w.code == "short_audio")
    assert "10 s" in warning.message


def test_unmeasurable_dynamics_move_no_knob():
    rec = _recommend(_analysis(crest=0.0), _bands("pop", {10000: -5.0}))
    assert rec.master.adjustments == []
    assert "unmeasurable" in [w.code for w in rec.warnings]


def test_same_input_same_proposal():
    analysis = _analysis(genre="electronic", crest=17.0)
    bands = _bands("electronic", {15000: -4.0})
    assert _recommend(analysis, bands) == _recommend(analysis, bands)


def test_proposal_round_trips_through_json():
    rec = _recommend(_analysis(crest=19.0), _bands("pop", {60: -4.0}))
    assert BrikRecommendation.model_validate_json(rec.model_dump_json()) == rec


def test_all_copy_is_neutral_spanish_without_voseo():
    rec = _recommend(
        _analysis(genre="hip_hop", crest=19.0, peak=0.0, lufs=-8.0, duration=10.0),
        _bands("hip_hop", {60: -5.0, 400: 4.0, 2500: -3.0, 10000: -4.0}),
    )
    texts = [rec.summary, rec.master.preset_explanation, rec.master.target_explanation]
    texts += [a.explanation for a in rec.master.adjustments]
    texts += [n.explanation for n in rec.master.notes]
    texts += [w.message for w in rec.warnings]
    if rec.mix:
        texts.append(rec.mix.auto_balance_explanation)
        texts += [t.explanation for t in rec.mix.stem_trims]
    voseo = re.compile(r"\b(querés|podés|tenés|sabés|hacé|elegí|probá|reformulás|vos)\b", re.I)
    for text in texts:
        assert not voseo.search(text), text
        assert not re.search(r"\d\.\d", text), f"decimal point instead of comma: {text}"


@pytest.mark.parametrize(
    ("value", "kwargs", "expected"),
    [
        (1.5, {}, "1,5"),
        (-14.0, {}, "−14"),
        (2.0, {"signed": True}, "+2"),
        (-0.04, {}, "0"),
        (14.25, {}, "14,2"),
    ],
)
def test_fmt_writes_numbers_as_the_spanish_copy_does(value, kwargs, expected):
    assert fmt(value, **kwargs) == expected


def test_without_a_clear_genre_the_reference_reads_as_the_general_one() -> None:
    """Found on the 210 s test audio: "la referencia de referencia"."""
    rec = _recommend(
        _analysis(genre="other", confidence=0.3),
        _bands("other", {6000: -6.0, 10000: -6.0, 15000: -6.0, 60: 6.0, 150: 6.0}),
    )

    texts = [a.explanation for a in rec.master.adjustments] + [
        n.explanation for n in rec.master.notes
    ]
    assert texts
    assert all("referencia de referencia" not in t for t in texts)
    assert any("referencia general" in t for t in texts)
