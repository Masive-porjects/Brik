"""Bloque 5C C1 "Lo que escuché": what Brik heard, confirmed or corrected.

The card shows the analysis FIRST (genre with confidence, BPM, key, the
instruments, recording quality, mixed/mastered) with "Es correcto" and
"Corregir". The proposal is computed from what the user confirmed and kept
on the project.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.analysis.key import KeyEstimate
from audiomind.config import settings
from audiomind.main import app
from tests.test_brik_5b_rules import _analysis, _recommend, _typical
from tests.test_brik_ai_api import (  # noqa: F401
    _stored_records,
    brik_on,
    session_holder,
)
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401

RAW = {"crest_factor_db": 17.4, "dynamic_range_db": 13.0}


# ── Rules ───────────────────────────────────────────────────────────────────


def test_the_heard_state_is_what_the_analysis_says() -> None:
    raw = _recommend(_analysis(**RAW), _typical())
    finished = _recommend(_analysis(), _typical())
    mastered = _recommend(_analysis(is_already_mastered=True), _typical())

    assert (raw.input.mix_state, raw.input.mix_state_source) == ("unmixed", "detected")
    assert finished.input.mix_state == "mixed"
    assert mastered.input.mix_state == "mastered"
    assert raw.input.detected_mix_state == "unmixed"


def test_marking_a_finished_mix_as_unmixed_mixes_first() -> None:
    rec = _recommend(_analysis(), _typical(), mix_state_override="unmixed")

    assert rec.route == "mix_then_master"
    assert rec.mix is not None
    assert (rec.input.mix_state, rec.input.mix_state_source) == ("unmixed", "user")
    assert rec.input.detected_mix_state == "mixed"
    assert rec.mix_reason is not None and rec.mix_reason.startswith("Lo marcaste como sin mezclar")


def test_marking_a_raw_take_as_mixed_masters_it_directly() -> None:
    rec = _recommend(_analysis(**RAW), _typical(), mix_state_override="mixed")

    assert rec.route == "master_only"
    assert rec.mix is None
    assert rec.input.mix_state == "mixed"


def test_marking_it_mastered_warns_and_holds_the_dynamics_moves() -> None:
    rec = _recommend(_analysis(), _typical(), mix_state_override="mastered")

    assert rec.route == "master_only"
    assert rec.input.already_mastered is True
    assert "already_mastered" in [w.code for w in rec.warnings]


def test_a_limited_recording_is_named_with_its_reasons() -> None:
    rec = _recommend(_analysis(), _typical({10000: -10.0, 15000: -16.0}))

    assert rec.input.recording_quality == "limited"
    assert any("8 kHz" in issue for issue in rec.input.recording_issues)
    assert _recommend(_analysis(), _typical()).input.recording_quality == "good"


def test_key_and_instruments_ride_along_when_known() -> None:
    rec = _recommend(
        _analysis(),
        _typical(),
        key=KeyEstimate(tonic="A", mode="minor", confidence=0.81),
        instruments=["drums", "bass", "vocals"],
    )

    assert (rec.input.key_tonic, rec.input.key_mode, rec.input.key_confidence) == ("A", "minor", 0.81)
    assert rec.input.instruments == ["drums", "bass", "vocals"]


# ── API ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def api(
    brik_on: None, session_holder: dict[str, Any], fake_db: _FakeClient, as_admin: None  # noqa: F811
) -> Any:
    """Brik IA routes are admin-only (S2): the caller is an admin."""
    from tests.test_brik_ai_api import _project

    return TestClient(app), _project(), fake_db


def test_correcting_creates_a_confirmed_proposal_and_keeps_the_state(api: Any) -> None:
    client, project_id, db = api

    response = client.post(
        f"/api/projects/{project_id}/brik/recommendation",
        json={"mix_state": "unmixed", "genre": "pop", "confirmed": True},
        headers=_auth("tok_a"),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["heard_confirmed_at"] is not None
    assert body["recommendation"]["input"]["mix_state"] == "unmixed"
    assert body["recommendation"]["route"] == "mix_then_master"
    # A later proposal without a body keeps the user's correction.
    again = client.post(f"/api/projects/{project_id}/brik/recommendation", headers=_auth("tok_a")).json()
    assert again["recommendation"]["input"]["mix_state"] == "unmixed"
    assert again["heard_confirmed_at"] is None
    # "auto" forgets it.
    auto = client.post(
        f"/api/projects/{project_id}/brik/recommendation",
        json={"mix_state": "auto"},
        headers=_auth("tok_a"),
    ).json()
    assert auto["recommendation"]["input"]["mix_state_source"] == "detected"


def test_es_correcto_confirms_the_proposal_on_the_project(api: Any) -> None:
    client, project_id, db = api
    created = client.post(f"/api/projects/{project_id}/brik/recommendation", headers=_auth("tok_a")).json()
    assert created["heard_confirmed_at"] is None

    response = client.patch(
        f"/api/projects/{project_id}/brik/recommendation/{created['id']}",
        json={"confirm_heard": True},
        headers=_auth("tok_a"),
    )

    assert response.status_code == 200
    assert response.json()["heard_confirmed_at"] is not None
    stored = _stored_records(db, project_id)[-1]
    assert stored["heard_confirmed_at"] is not None


def test_settings_flag_still_gates_the_routes(api: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    client, project_id, _db = api
    monkeypatch.setattr(settings, "brik_ai_recommend", False)

    assert client.post(f"/api/projects/{project_id}/brik/recommendation", json={"mix_state": "mixed"}, headers=_auth("tok_a")).status_code == 404
