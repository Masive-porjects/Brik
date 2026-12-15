# ruff: noqa: F811 -- pytest fixtures imported from the projects API tests
"""Brik IA routes (Bloque 5, R4/R6): the proposal is kept on the project.

Driven through the same fake Supabase client as the projects API tests, with
the project's DSP session replaced by an in-memory one, so the whole path
(flag → measure → keep in the document → decision → result → library) runs
end to end without audio, network or Postgres.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.api.project_dsp import _dsp_session
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import AnalysisResult, SessionData
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401

client = TestClient(app)

#: Brik IA and downloads are admin-only (S2/S3); these tests run as an admin.
pytestmark = pytest.mark.usefixtures("as_admin")


def _analysis(**overrides: Any) -> AnalysisResult:
    values: dict[str, Any] = dict(
        integrated_lufs=-16.0,
        true_peak_db=0.0,
        dynamic_range_db=12.0,
        spectral_centroid=3000.0,
        tempo_bpm=91.0,
        duration_seconds=30.0,
        sample_rate=44100,
        channels=2,
        detected_genre="hip_hop",
        genre_confidence=0.8,
        crest_factor_db=14.0,
    )
    values.update(overrides)
    return AnalysisResult(**values)


@pytest.fixture
def brik_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "brik_ai_recommend", True)
    monkeypatch.setattr(settings, "brik_ai_llm", False)


@pytest.fixture
def session_holder():
    holder: dict[str, SessionData] = {
        "session": SessionData(
            session_id="s1",
            owner_id="user-a",
            original_path="/missing/original.wav",
            analysis=_analysis(),
        )
    }
    app.dependency_overrides[_dsp_session] = lambda: holder["session"]
    yield holder
    app.dependency_overrides.pop(_dsp_session, None)


def _project(token: str = "tok_a") -> str:
    resp = client.post("/api/projects", json={"name": "P"}, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _create(pid: str, token: str = "tok_a") -> Any:
    return client.post(f"/api/projects/{pid}/brik/recommendation", headers=_auth(token))


def _stored_records(fake: _FakeClient, pid: str) -> list[dict[str, Any]]:
    rows = [r for r in fake.tables["project_documents"] if r["project_id"] == pid]
    assert len(rows) == 1
    return rows[0]["document_json"]["brik_recommendations"]


# ── Flags ──────────────────────────────────────────────────────────────────


def test_features_report_both_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "brik_ai_recommend", True)
    monkeypatch.setattr(settings, "brik_ai_llm", False)

    resp = client.get("/api/brik/features")

    assert resp.status_code == 200
    assert resp.json() == {
        "brik_ai_recommend": True,
        "brik_ai_llm": False,
        "master_genre_targets": False,
        "preview_30s": False,
    }


def test_project_routes_are_404_while_the_flag_is_off(
    fake_db: _FakeClient, session_holder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "brik_ai_recommend", False)
    pid = _project()

    assert _create(pid).status_code == 404
    assert client.get(f"/api/projects/{pid}/brik/recommendation", headers=_auth("tok_a")).status_code == 404
    assert fake_db.tables["project_documents"] == []


# ── Create and keep ─────────────────────────────────────────────────────────


def test_create_keeps_a_pending_proposal_in_the_project_document(
    fake_db: _FakeClient, session_holder, brik_on
) -> None:
    pid = _project()

    resp = _create(pid)

    assert resp.status_code == 201, resp.text
    record = resp.json()
    assert record["decision"] == "pending"
    assert record["result"] is None
    rec = record["recommendation"]
    assert rec["master"]["preset_id"] == "cinematico"
    assert rec["input"]["integrated_lufs"] == -16.0
    assert rec["input"]["spectrum_measured"] is False
    assert "peaks_over_zero" in [w["code"] for w in rec["warnings"]]
    stored = _stored_records(fake_db, pid)
    assert [r["id"] for r in stored] == [record["id"]]
    assert stored[0]["recommendation"] == rec
    assert session_holder["session"].verdict is not None


def test_create_without_analysis_is_409(fake_db: _FakeClient, session_holder, brik_on) -> None:
    session_holder["session"] = SessionData(session_id="s1", owner_id="user-a")
    pid = _project()

    resp = _create(pid)

    assert resp.status_code == 409
    assert fake_db.tables["project_documents"] == []


def test_latest_is_null_then_the_newest_proposal(
    fake_db: _FakeClient, session_holder, brik_on
) -> None:
    pid = _project()
    url = f"/api/projects/{pid}/brik/recommendation"
    assert client.get(url, headers=_auth("tok_a")).json() == {"record": None}

    first = _create(pid).json()
    second = _create(pid).json()

    latest = client.get(url, headers=_auth("tok_a")).json()["record"]
    assert latest["id"] == second["id"] != first["id"]
    assert len(_stored_records(fake_db, pid)) == 2


def test_the_project_keeps_the_last_twenty(fake_db: _FakeClient, session_holder, brik_on) -> None:
    pid = _project()
    ids = [_create(pid).json()["id"] for _ in range(21)]

    stored = _stored_records(fake_db, pid)

    assert [r["id"] for r in stored] == ids[1:]


def test_another_users_project_is_404(fake_db: _FakeClient, session_holder, brik_on) -> None:
    pid = _project("tok_a")
    record = _create(pid).json()

    url = f"/api/projects/{pid}/brik/recommendation"
    assert client.get(url, headers=_auth("tok_b")).status_code == 404
    patch = client.patch(f"{url}/{record['id']}", json={"decision": "discarded"}, headers=_auth("tok_b"))
    assert patch.status_code == 404
    assert _stored_records(fake_db, pid)[0]["decision"] == "pending"


# ── Decision and result ─────────────────────────────────────────────────────


def _patch(pid: str, rid: str, body: dict[str, Any]) -> Any:
    return client.patch(
        f"/api/projects/{pid}/brik/recommendation/{rid}", json=body, headers=_auth("tok_a")
    )


def test_approve_then_result_are_kept(fake_db: _FakeClient, session_holder, brik_on) -> None:
    pid = _project()
    rid = _create(pid).json()["id"]

    approved = _patch(pid, rid, {"decision": "approved"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["decision"] == "approved"
    assert approved.json()["decided_at"]

    result = {
        "preset_id": "cinematico",
        "source": "original",
        "integrated_lufs": -12.1,
        "true_peak_db": -1.2,
        "completed_at": "2026-12-06T12:00:00Z",
    }
    done = _patch(pid, rid, {"result": result})
    assert done.status_code == 200, done.text

    stored = _stored_records(fake_db, pid)[0]
    assert stored["decision"] == "approved"
    assert stored["result"]["integrated_lufs"] == -12.1
    assert stored["result"]["source"] == "original"


@pytest.mark.parametrize("decision", ["adjusted", "discarded"])
def test_adjust_and_discard_are_kept(
    fake_db: _FakeClient, session_holder, brik_on, decision: str
) -> None:
    pid = _project()
    rid = _create(pid).json()["id"]

    resp = _patch(pid, rid, {"decision": decision})

    assert resp.status_code == 200
    assert _stored_records(fake_db, pid)[0]["decision"] == decision


@pytest.mark.parametrize("decision", [None, "discarded"])
def test_a_result_needs_an_approved_or_adjusted_proposal(
    fake_db: _FakeClient, session_holder, brik_on, decision: str | None
) -> None:
    pid = _project()
    rid = _create(pid).json()["id"]
    if decision:
        _patch(pid, rid, {"decision": decision})

    resp = _patch(
        pid,
        rid,
        {"result": {"preset_id": "cinematico", "source": "original", "completed_at": "2026-12-06T12:00:00Z"}},
    )

    assert resp.status_code == 409
    assert _stored_records(fake_db, pid)[0]["result"] is None


def test_unknown_record_is_404_and_empty_patch_is_422(
    fake_db: _FakeClient, session_holder, brik_on
) -> None:
    pid = _project()
    rid = _create(pid).json()["id"]

    assert _patch(pid, "nope", {"decision": "approved"}).status_code == 404
    assert _patch(pid, rid, {}).status_code == 422
    assert _patch(pid, rid, {"decision": "pending"}).status_code == 422


# ── Document and library ────────────────────────────────────────────────────


def test_the_document_put_keeps_the_proposals(
    fake_db: _FakeClient, session_holder, brik_on
) -> None:
    pid = _project()
    rid = _create(pid).json()["id"]
    got = client.get(f"/api/projects/{pid}/document", headers=_auth("tok_a")).json()
    assert got["document"]["brik_recommendations"][0]["id"] == rid

    document = got["document"]
    document["master_intent"]["preset_id"] = "cinta"
    put = client.put(
        f"/api/projects/{pid}/document",
        json={"document": document, "expected_version": got["version"]},
        headers=_auth("tok_a"),
    )

    assert put.status_code == 200, put.text
    assert [r["id"] for r in _stored_records(fake_db, pid)] == [rid]


def test_the_library_shows_the_latest_proposal(
    fake_db: _FakeClient, session_holder, brik_on
) -> None:
    pid = _project()
    rid = _create(pid).json()["id"]
    _patch(pid, rid, {"decision": "approved"})
    _patch(
        pid,
        rid,
        {
            "result": {
                "preset_id": "cinematico",
                "source": "original",
                "integrated_lufs": -12.0,
                "completed_at": "2026-12-06T12:00:00Z",
            }
        },
    )

    body = client.get("/api/projects/library", headers=_auth("tok_a")).json()

    brik = body[0]["brik"]
    assert brik["decision"] == "approved"
    assert brik["preset_id"] == "cinematico"
    assert brik["preset_name"] == "Épico"
    assert brik["target_lufs_db"] == -12
    assert brik["result_lufs"] == -12.0


def test_a_project_without_proposals_lists_brik_null(fake_db: _FakeClient) -> None:
    _project()

    body = client.get("/api/projects/library", headers=_auth("tok_a")).json()

    assert body[0]["brik"] is None


def test_a_lost_race_is_retried_once_on_the_fresh_document(
    fake_db: _FakeClient, session_holder, brik_on, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A concurrent autosave between read and write must not lose either change."""
    from fastapi import HTTPException

    import audiomind.api.projects as projects_mod

    pid = _project()
    real_write = projects_mod._write_document
    calls = {"n": 0}

    def racing_write(client_, project_id, user_id, document, expected_version):
        calls["n"] += 1
        if calls["n"] == 1:
            # Someone else wrote the master intent first.
            other = projects_mod.default_document()
            other.master_intent.preset_id = "cinta"
            real_write(client_, project_id, user_id, other, expected_version)
            raise HTTPException(status_code=409, detail="conflict")
        return real_write(client_, project_id, user_id, document, expected_version)

    monkeypatch.setattr(projects_mod, "_write_document", racing_write)

    resp = _create(pid)

    assert resp.status_code == 201, resp.text
    assert calls["n"] == 2
    row = fake_db.tables["project_documents"][0]
    assert row["document_json"]["master_intent"]["preset_id"] == "cinta"
    assert [r["id"] for r in row["document_json"]["brik_recommendations"]] == [resp.json()["id"]]


def test_the_flag_is_checked_before_the_project_audio_is_touched(
    fake_db: _FakeClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "brik_ai_recommend", False)
    touched: list[bool] = []

    def session_that_downloads() -> SessionData:
        touched.append(True)
        raise AssertionError("the session must not be resolved while the flag is off")

    app.dependency_overrides[_dsp_session] = session_that_downloads
    try:
        pid = _project()
        assert _create(pid).status_code == 404
    finally:
        app.dependency_overrides.pop(_dsp_session, None)
    assert touched == []


def test_a_decision_with_a_result_cannot_change(
    fake_db: _FakeClient, session_holder, brik_on
) -> None:
    pid = _project()
    rid = _create(pid).json()["id"]
    _patch(pid, rid, {"decision": "approved"})
    _patch(
        pid,
        rid,
        {"result": {"preset_id": "cinematico", "source": "original", "completed_at": "2026-12-06T12:00:00Z"}},
    )

    resp = _patch(pid, rid, {"decision": "discarded"})

    assert resp.status_code == 409
    assert _stored_records(fake_db, pid)[0]["decision"] == "approved"


def test_a_result_keeps_the_ceiling_the_engine_applied() -> None:
    """Review N1 (5C C3): the change list shows the ceiling that ran, which
    the codec-safe rule can lower below the proposal's -1 dBTP."""
    from audiomind.models.brik import RecommendationResult

    kept = RecommendationResult.model_validate(
        {"preset_id": "universal", "source": "original", "limiter_ceiling_db": -1.6, "completed_at": "2026-12-06T12:00:00Z"}
    )
    older = RecommendationResult.model_validate(
        {"preset_id": "universal", "source": "original", "completed_at": "2026-12-06T12:00:00Z"}
    )

    assert kept.limiter_ceiling_db == -1.6
    assert older.limiter_ceiling_db is None
