# ruff: noqa: F811 -- pytest fixtures imported from the project album and session tests
"""Album flow T3 (odd/tasks/album-flow-and-download-gating.md, S1 and S4).

S4: "que la IA analice cada canción o audio por separado". Each album track
answers its own analysis: true peak, genre and whether it needs a mix (the
verdict), after its in-flight analysis finished (the old negotiate read a
missing analysis while the background one was still running).
S1: "Uno solo para todo el álbum y deberá quedar guardado en su usuario". The
genre picked for the album project applies to every track's session.
"""

from __future__ import annotations

import threading
from typing import Any

from fastapi.testclient import TestClient

from audiomind.api import project_sessions
from audiomind.api import upload as upload_mod
from audiomind.main import app
from audiomind.models.audio import ProcessingStatus, SessionData
from tests.test_project_album import (  # noqa: F401  (fixtures and helpers)
    ASSET_2,
    BASE,
    _album_dsp,
    _second_track,
)
from tests.test_project_dsp import _env as _dsp_env  # noqa: F401  (autouse fixture)
from tests.test_project_sessions import _R2, ASSET, PROJECT, _seed, db, r2  # noqa: F401
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401
from tests.test_session_fencing import _analysis

client = TestClient(app)

__all__ = ["_album_dsp", "_dsp_env", "fake_db", "r2"]


def _open_album(db: _FakeClient) -> dict[str, SessionData]:
    """Seed a two-track album and open both sessions (analysis not run)."""
    _seed(db)
    _second_track(db)
    for asset in (ASSET, ASSET_2):
        resp = client.post(
            f"/api/projects/{PROJECT}/session", headers=_auth("tok_a"), json={"asset_id": asset}
        )
        assert resp.status_code == 201, resp.text
    return {
        str(s.project_asset_id): s
        for s in upload_mod.sessions.values()
        if s.project_id == PROJECT
    }


def _negotiate() -> Any:
    return client.post(
        f"{BASE}/negotiate", headers=_auth("tok_a"), json={"asset_ids": [ASSET, ASSET_2]}
    )


def _finish(session: SessionData, **analysis: Any) -> None:
    session.analysis = _analysis().model_copy(update=analysis)
    session.status = ProcessingStatus.UPLOADED


def test_negotiate_waits_for_an_analysis_in_flight(db: _FakeClient, r2: _R2) -> None:
    by_asset = _open_album(db)
    _finish(by_asset[ASSET])
    late = by_asset[ASSET_2]
    project_sessions._analyses_in_flight.add(late.session_id)

    def finish_late() -> None:
        _finish(late, integrated_lufs=-11.0)
        project_sessions._analyses_in_flight.discard(late.session_id)

    timer = threading.Timer(0.3, finish_late)
    timer.start()
    try:
        resp = _negotiate()
    finally:
        timer.cancel()
        project_sessions._analyses_in_flight.discard(late.session_id)

    assert resp.status_code == 200, resp.text
    tracks = resp.json()["tracks"]
    assert [t["input_lufs_db"] for t in tracks] == [-18.0, -11.0]
    assert all(t["analysis"] is not None for t in tracks)


def test_each_track_answers_its_own_analysis_and_verdict(db: _FakeClient, r2: _R2) -> None:
    by_asset = _open_album(db)
    # A dynamic raw take needs a mix; a squashed, already-mastered one does not.
    # Raw needs crest >= RAW_MIX_CREST_DB (16) AND wide dynamics (RAW_DYNAMICS_DB).
    _finish(by_asset[ASSET], crest_factor_db=18.0, dynamic_range_db=14.0, true_peak_dbtp=-3.2,
            detected_genre="rock", genre_confidence=0.7)
    _finish(by_asset[ASSET_2], crest_factor_db=7.0, true_peak_dbtp=-0.4, is_already_mastered=True,
            mastering_confidence=0.9, detected_genre="pop", genre_confidence=0.6)

    resp = _negotiate()

    assert resp.status_code == 200, resp.text
    first, second = (t["analysis"] for t in resp.json()["tracks"])
    assert first["true_peak_dbtp"] == -3.2
    assert first["genre"] == "rock"
    assert first["genre_source"] == "detected"
    assert first["needs_mix"] is True
    assert first["recommended_path"] == "mix_then_master"
    assert second["needs_mix"] is False
    assert second["recommended_path"] == "master_only"
    assert second["is_already_mastered"] is True


def test_a_track_without_analysis_answers_null_without_waiting(db: _FakeClient, r2: _R2) -> None:
    by_asset = _open_album(db)
    _finish(by_asset[ASSET])  # ASSET_2 stays ANALYZING with nothing in flight

    resp = _negotiate()

    assert resp.status_code == 200, resp.text
    assert [t["analysis"] is None for t in resp.json()["tracks"]] == [False, True]


def test_the_album_genre_applies_to_every_track(db: _FakeClient, r2: _R2) -> None:
    by_asset = _open_album(db)
    for session in by_asset.values():
        _finish(session, detected_genre="reggaeton", genre_confidence=0.85)

    resp = client.put(
        f"/api/projects/{PROJECT}/genre", headers=_auth("tok_a"), json={"genre": "electronic"}
    )
    assert resp.status_code == 200, resp.text

    for session in by_asset.values():
        assert session.user_genre == "electronic"
        assert session.analysis is not None
        assert session.analysis.detected_genre == "electronic"
    tracks = _negotiate().json()["tracks"]
    assert [t["analysis"]["genre"] for t in tracks] == ["electronic", "electronic"]
    assert [t["analysis"]["genre_source"] for t in tracks] == ["user", "user"]
    assert [t["analysis"]["auto_genre"] for t in tracks] == ["reggaeton", "reggaeton"]
