# ruff: noqa: F811 -- pytest fixtures imported from the Brik AI and projects API tests
"""Bloque 5B — Brik IA rules after the owner's real-song test.

IA1 mix before master, IA2 recording quality, IA3 genre confidence and the
genre picker, IA4 proportional moves. The band fixtures marked "real" are the
measured ``analyze_band_energies`` of the owner's test songs (2026-12-06).
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.analysis.recommendation import build_recommendation
from audiomind.analysis.tonal_balance import (
    TYPICAL_SHAPE_DB,
    clear_imbalance,
    tonal_deviations,
)
from audiomind.analysis.verdict import build_verdict
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import AnalysisResult
from tests.test_brik_ai_api import (  # noqa: F401
    _stored_records,
    brik_on,
    session_holder,
)
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401

client = TestClient(app)

#: Agent chat and Brik IA are admin-only (S2); these tests run as an admin.
pytestmark = pytest.mark.usefixtures("as_admin")

#: Real measurements (owner test, 2026-12-06).
ATLANTA = [69.9, 62.6, 62.2, 56.6, 48.1, 41.6, 37.9, 29.9]  # mixed beat
TRAP = [73.3, 62.8, 57.1, 54.2, 42.3, 37.2, 34.4, 27.1]  # phone vocal, raw
PRUEBA = [72.5, 63.8, 55.4, 51.3, 43.1, 40.4, 34.5, 27.1]  # metal, unmixed


def _analysis(**overrides: Any) -> AnalysisResult:
    values: dict[str, Any] = dict(
        integrated_lufs=-15.0,
        true_peak_db=-1.0,
        dynamic_range_db=6.0,
        spectral_centroid=2500.0,
        tempo_bpm=95.0,
        duration_seconds=180.0,
        sample_rate=44100,
        channels=2,
        detected_genre="other",
        genre_confidence=0.3,
        crest_factor_db=14.0,
    )
    values.update(overrides)
    return AnalysisResult(**values)


def _typical(offsets: dict[int, float] | None = None) -> list[float]:
    offsets = dict(offsets or {})
    offsets[60] = offsets.get(60, 0.0) - sum(v for k, v in offsets.items() if k != 60)
    bands = (60, 150, 400, 1000, 2500, 6000, 10000, 15000)
    return [60.0 + t + offsets.get(b, 0.0) for b, t in zip(bands, TYPICAL_SHAPE_DB, strict=True)]


def _recommend(analysis: AnalysisResult, bands: list[float] | None, **kw: Any):
    return build_recommendation(
        analysis, build_verdict(analysis, bands), band_energies_db=bands, **kw
    )


# ── IA4: the measurement against released music ────────────────────────────


def test_typical_released_music_deviates_nowhere():
    assert all(d.deviation_db == 0.0 for d in tonal_deviations(_typical()))


def test_real_songs_no_longer_all_lack_highs():
    """Before 5B every real song read 13-14 dB short at 10 kHz."""
    for bands in (ATLANTA, TRAP, PRUEBA):
        air = next(d for d in tonal_deviations(bands) if d.band_hz == 10000)
        assert abs(air.deviation_db) < 3.0


def test_real_songs_get_no_brightness_move():
    for bands, crest, dr in ((ATLANTA, 17.3, 4.7), (TRAP, 17.4, 13.0), (PRUEBA, 16.8, 20.3)):
        rec = _recommend(_analysis(crest_factor_db=crest, dynamic_range_db=dr), bands)
        assert all(a.param != "clarity_brightness_db" for a in rec.master.adjustments)
        trims = rec.mix.stem_trims if rec.mix else []
        assert all(t.stem != "vocals_db" for t in trims)


def test_silence_or_no_measurement_has_no_deviations():
    assert tonal_deviations(None) == []
    assert tonal_deviations([-80.0] * 8) == []
    assert tonal_deviations([1.0, 2.0]) == []


def test_one_far_band_is_not_a_clear_imbalance():
    assert clear_imbalance(tonal_deviations(_typical({400: 7.0}))) == []
    assert len(clear_imbalance(tonal_deviations(_typical({400: 7.0, 2500: -7.0})))) == 2


# ── IA1: mix before master ──────────────────────────────────────────────────


def test_a_finished_beat_with_hard_drum_peaks_is_mastered_directly():
    """Atlanta: crest 17.3 dB but 4.7 dB between parts: a mixed beat."""
    rec = _recommend(_analysis(crest_factor_db=17.3, dynamic_range_db=4.7), ATLANTA)
    assert rec.route == "master_only"
    assert rec.mix is None and rec.mix_reason is None


@pytest.mark.parametrize(
    ("bands", "crest", "dr"), [(TRAP, 17.4, 13.0), (PRUEBA, 16.8, 20.3)]
)
def test_a_raw_take_is_mixed_first_with_the_measured_reason(bands, crest, dr):
    rec = _recommend(_analysis(crest_factor_db=crest, dynamic_range_db=dr), bands)
    assert rec.route == "mix_then_master"
    # Bloque 5C A4: the card title says it once; neither text repeats it.
    assert rec.summary.startswith("El plan: separar los stems")
    assert rec.mix_reason is not None
    assert rec.mix_reason.startswith("Lo que medimos: ")
    assert "necesita mezcla" not in rec.summary + rec.mix_reason
    assert "dB" in rec.mix_reason


def test_a_clear_tonal_imbalance_asks_for_a_mix_even_with_a_tight_crest():
    bands = _typical({150: 9.0, 400: 8.0, 10000: -7.0})
    rec = _recommend(_analysis(crest_factor_db=13.0), bands)
    assert rec.route == "mix_then_master"
    assert "sobran 9 dB" in (rec.mix_reason or "")


def test_an_already_mastered_track_is_never_sent_to_the_mix():
    bands = _typical({150: 9.0, 400: 8.0})
    rec = _recommend(_analysis(crest_factor_db=9.0, is_already_mastered=True), bands)
    assert rec.route == "master_only"


# ── IA2: recording quality ─────────────────────────────────────────────────


QUALITY = "La grabación limita el resultado: el master no puede recuperar lo que no se grabó"


def test_a_band_limited_recording_is_named_honestly():
    bands = _typical({10000: -10.0, 15000: -16.0})
    rec = _recommend(_analysis(), bands)
    warning = next(w for w in rec.warnings if w.code == "recording_quality")
    assert warning.message.startswith(QUALITY)
    assert "faltan los agudos desde unos 8 kHz" in warning.message


@pytest.mark.parametrize("mixing", [False, True])
def test_a_band_limited_recording_gets_no_brightness_and_says_why(mixing):
    """Bloque 5C A3: with nothing above ~8 kHz, raising the treble only lifts
    hiss, so no brightness move is proposed and the card says why."""
    bands = _typical({10000: -10.0, 15000: -16.0})
    analysis = _analysis(crest_factor_db=17.0, dynamic_range_db=14.0) if mixing else _analysis()
    rec = _recommend(analysis, bands)

    assert (rec.route == "mix_then_master") is mixing
    assert "clarity_brightness_db" not in [a.param for a in rec.master.adjustments]
    note = next(n for n in rec.master.notes if n.code == "band_limited_no_brightness")
    assert "No subimos el brillo" in note.explanation
    assert "ruido" in note.explanation


def test_a_full_band_recording_still_gets_its_brightness():
    rec = _recommend(_analysis(), _typical({6000: -6.0, 10000: -6.0}))
    assert "clarity_brightness_db" in [a.param for a in rec.master.adjustments]
    assert "band_limited_no_brightness" not in [n.code for n in rec.master.notes]


def test_a_very_quiet_recording_is_named_honestly():
    rec = _recommend(_analysis(integrated_lufs=-34.0), _typical())
    warning = next(w for w in rec.warnings if w.code == "recording_quality")
    assert "nivel es muy bajo" in warning.message


def test_a_normal_recording_gets_no_quality_warning():
    for bands in (ATLANTA, TRAP, PRUEBA, _typical()):
        rec = _recommend(_analysis(), bands)
        assert "recording_quality" not in [w.code for w in rec.warnings]


# ── IA3: genre confidence and the picker ───────────────────────────────────


def test_under_75_percent_the_genre_is_not_asserted():
    rec = _recommend(_analysis(detected_genre="jazz", genre_confidence=0.7), TRAP)
    assert rec.master.preset_id == "universal"
    assert rec.input.genre_confident is False
    warning = next(w for w in rec.warnings if w.code == "low_genre_confidence")
    assert warning.message.startswith("No estamos seguros del género")
    assert "jazz" in warning.message and "70 %" in warning.message
    assert "jazz" not in rec.master.preset_explanation


def test_at_75_percent_the_genre_is_followed():
    rec = _recommend(_analysis(detected_genre="metal", genre_confidence=0.75), PRUEBA)
    assert rec.master.preset_id == "empuje"
    assert rec.input.genre_confident is True


def test_a_picked_genre_recalculates_the_proposal():
    analysis = _analysis(detected_genre="jazz", genre_confidence=0.7)
    rec = _recommend(analysis, TRAP, genre_override="hip_hop")
    assert rec.master.preset_id == "cinematico"
    assert rec.input.genre == "hip_hop"
    assert rec.input.genre_source == "user"
    assert rec.input.detected_genre == "jazz"
    assert "el género que elegiste" in rec.master.preset_explanation
    assert "low_genre_confidence" not in [w.code for w in rec.warnings]


def test_the_picked_genre_is_kept_on_the_project_and_reused(
    fake_db: _FakeClient, session_holder, brik_on, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "brik_ai_llm", False)
    session_holder["session"].analysis = _analysis(detected_genre="jazz", genre_confidence=0.7)
    pid = client.post("/api/projects", json={"name": "P"}, headers=_auth("tok_a")).json()["id"]
    url = f"/api/projects/{pid}/brik/recommendation"

    picked = client.post(url, json={"genre": "hip_hop"}, headers=_auth("tok_a"))
    again = client.post(url, headers=_auth("tok_a"))

    assert picked.status_code == 201, picked.text
    assert picked.json()["recommendation"]["master"]["preset_id"] == "cinematico"
    assert again.json()["recommendation"]["input"]["genre"] == "hip_hop"
    rows = [r for r in fake_db.tables["project_documents"] if r["project_id"] == pid]
    assert rows[0]["document_json"]["brik_genre"] == "hip_hop"
    assert len(_stored_records(fake_db, pid)) == 2


def test_auto_forgets_the_picked_genre(
    fake_db: _FakeClient, session_holder, brik_on, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "brik_ai_llm", False)
    session_holder["session"].analysis = _analysis(detected_genre="jazz", genre_confidence=0.7)
    pid = client.post("/api/projects", json={"name": "P"}, headers=_auth("tok_a")).json()["id"]
    url = f"/api/projects/{pid}/brik/recommendation"

    client.post(url, json={"genre": "hip_hop"}, headers=_auth("tok_a"))
    auto = client.post(url, json={"genre": "auto"}, headers=_auth("tok_a"))
    again = client.post(url, headers=_auth("tok_a"))

    assert auto.status_code == 201, auto.text
    assert auto.json()["recommendation"]["input"]["genre_source"] == "detected"
    assert again.json()["recommendation"]["input"]["genre_source"] == "detected"
    rows = [r for r in fake_db.tables["project_documents"] if r["project_id"] == pid]
    assert rows[0]["document_json"]["brik_genre"] is None


def test_an_unknown_genre_is_422(fake_db: _FakeClient, session_holder, brik_on) -> None:
    pid = client.post("/api/projects", json={"name": "P"}, headers=_auth("tok_a")).json()["id"]
    resp = client.post(
        f"/api/projects/{pid}/brik/recommendation",
        json={"genre": "polka"},
        headers=_auth("tok_a"),
    )
    assert resp.status_code == 422
