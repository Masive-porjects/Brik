"""Bloque 6 Q3: master targets by genre and destination, and a louder option.

The brief: "Objetivos por género y destino, con una opción "más fuerte" para
urbano (por ejemplo −9 a −8 LUFS) que preserve transitorios; true peak seguro
para códecs (usa compute_codec_safe_ceiling corregido)."

Behind ``MASTER_GENRE_TARGETS`` (off): with it off the proposal is exactly
today's (the preset's own target, streaming).
"""

from __future__ import annotations

import pytest

from audiomind.analysis.master_targets import (
    LOUD_LIMITING_BUDGET_DB,
    master_target,
)
from audiomind.analysis.recommendation import build_recommendation
from audiomind.analysis.verdict import build_verdict
from audiomind.config import settings
from audiomind.models.audio import AnalysisResult
from audiomind.processing.presets import PRESET_CHAINS


def _analysis(*, genre: str = "pop", lufs: float = -16.0, peak: float = -1.5) -> AnalysisResult:
    return AnalysisResult(
        integrated_lufs=lufs,
        true_peak_db=peak,
        dynamic_range_db=12.0,
        spectral_centroid=3000.0,
        tempo_bpm=96.0,
        duration_seconds=180.0,
        sample_rate=44100,
        channels=2,
        detected_genre=genre,
        genre_confidence=0.9,
        crest_factor_db=12.0,
    )


def _recommend(analysis: AnalysisResult, **kw):
    return build_recommendation(analysis, build_verdict(analysis, None), **kw)


@pytest.fixture
def targets_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "master_genre_targets", True)


def test_off_the_proposal_keeps_the_preset_target_and_ignores_the_new_options() -> None:
    assert settings.master_genre_targets is False
    analysis = _analysis(genre="classical")
    plain = _recommend(analysis)

    asked = _recommend(analysis, destination="club", louder=True)

    assert asked.master == plain.master
    preset = PRESET_CHAINS[plain.master.preset_id]
    assert plain.master.target_lufs_db == float(preset["target_lufs"])
    assert plain.master.destination == "streaming"


@pytest.mark.parametrize(
    ("genre", "target"),
    [("classical", -16.0), ("jazz", -14.0), ("acoustic", -14.0), ("rock", -13.0), ("hip_hop", -12.0)],
)
def test_streaming_targets_follow_the_genre(targets_on: None, genre: str, target: float) -> None:
    rec = _recommend(_analysis(genre=genre))

    assert rec.master.target_lufs_db == target
    assert rec.master.destination == "streaming"
    assert rec.master.limiter_ceiling_db == -1.0


def test_the_club_destination_is_louder_with_a_higher_ceiling(targets_on: None) -> None:
    rec = _recommend(_analysis(genre="electronic"), destination="club")

    assert rec.master.destination == "club"
    assert rec.master.target_lufs_db == -8.0
    assert rec.master.limiter_ceiling_db == -0.3
    assert "club" in rec.master.target_explanation.lower()


def test_louder_urban_gets_minus_eight_when_the_track_tolerates_it(targets_on: None) -> None:
    # Already loud with peak room: -8 needs little limiting.
    rec = _recommend(_analysis(genre="reggaeton", lufs=-9.5, peak=-2.0), louder=True)

    assert rec.master.target_lufs_db == -8.0
    text = rec.master.target_explanation
    assert "más fuerte" in text.lower()
    assert "−14" in text  # the platforms turn it down: said, not hidden


def test_louder_urban_steps_back_to_minus_nine_to_keep_the_transients(targets_on: None) -> None:
    # Estimated limiting = lift − peak room under the -1 dBTP ceiling.
    # At -8: (−8 + 13) − (−1 + 1.5) = 4.5 dB, over the 4 dB budget;
    # at -9: 4 − 0.5 = 3.5 dB, within it.
    analysis = _analysis(genre="hip_hop", lufs=-13.0, peak=-1.5)
    assert LOUD_LIMITING_BUDGET_DB == 4.0

    rec = _recommend(analysis, louder=True)

    assert rec.master.target_lufs_db == -9.0


def test_louder_urban_that_would_be_crushed_keeps_the_streaming_target(targets_on: None) -> None:
    # An unmastered mix: -20 LUFS with peaks at -1 dBTP needs 11+ dB of limiting.
    rec = _recommend(_analysis(genre="reggaeton", lufs=-20.0, peak=-1.0), louder=True)

    assert rec.master.target_lufs_db == -12.0
    assert "transitorios" in rec.master.target_explanation


def test_louder_is_only_for_urban_genres(targets_on: None) -> None:
    rec = _recommend(_analysis(genre="jazz", lufs=-9.0, peak=-3.0), louder=True)

    assert rec.master.target_lufs_db == -14.0
    assert "urban" in rec.master.target_explanation.lower()


def test_master_target_is_pure_and_names_its_reason() -> None:
    target = master_target("hip_hop", "streaming", louder=False, lufs=-16.0, peak_db=-1.0)

    assert target.target_lufs == -12.0
    assert target.ceiling_db == -1.0
    assert target.explanation


# ── the card asks for a destination or more loudness through the API ────────

from tests.test_brik_ai_api import brik_on, session_holder  # noqa: E402,F401
from tests.test_projects_api import _auth, fake_db  # noqa: E402,F401


@pytest.mark.usefixtures("as_admin")  # Brik IA routes are admin-only (S2)
def test_the_api_passes_the_destination_and_the_louder_option(
    targets_on: None, brik_on: None, session_holder, fake_db  # noqa: F811
) -> None:
    from fastapi.testclient import TestClient

    from audiomind.main import app

    session_holder["session"].analysis = _analysis(genre="reggaeton", lufs=-9.5, peak=-2.0)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}, headers=_auth("tok_a")).json()["id"]
    url = f"/api/projects/{pid}/brik/recommendation"

    louder = client.post(url, json={"louder": True}, headers=_auth("tok_a"))
    club = client.post(url, json={"destination": "club"}, headers=_auth("tok_a"))

    assert louder.status_code == 201, louder.text
    assert louder.json()["recommendation"]["master"]["target_lufs_db"] == -8.0
    assert club.json()["recommendation"]["master"]["destination"] == "club"
    assert club.json()["recommendation"]["master"]["target_lufs_db"] == -9.0


def test_the_features_route_tells_the_studio_whether_targets_are_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from audiomind.main import app

    client = TestClient(app)
    assert client.get("/api/brik/features").json()["master_genre_targets"] is False
    monkeypatch.setattr(settings, "master_genre_targets", True)
    assert client.get("/api/brik/features").json()["master_genre_targets"] is True
