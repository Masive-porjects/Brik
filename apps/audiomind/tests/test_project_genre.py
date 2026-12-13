# ruff: noqa: F811 -- pytest fixtures imported from the project session tests
"""The user edits the track's genre (owner, 2026-12-12: "EDITARLO y ya").

The detector is rule-based and sometimes calls an electronic track
reggaeton. The genre the user picks is kept on the project and replaces the
detected one in the session's analysis, so every DSP stage that reads the
genre (auto EQ, mix, verdict) follows the user. ``"auto"`` goes back to the
detector's guess.
"""

from __future__ import annotations

from typing import Any

import pytest

import audiomind.api.mastering as mastering_mod
from audiomind.analysis.genre_choice import apply_genre_choice
from audiomind.api.projects import read_document
from tests.test_project_dsp import (
    BASE,
    PRESET,
    _env,
    _open,
    _project_sessions,
    client,
)
from tests.test_project_sessions import _R2, PROJECT, db, r2  # noqa: F401  (fixtures)
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401
from tests.test_session_fencing import GatedDsp, _analysis

__all__ = ["_env", "fake_db", "r2"]


def _put_genre(genre: str, token: str = "tok_a") -> Any:
    return client.put(f"{BASE}/genre", headers=_auth(token), json={"genre": genre})


def test_the_user_genre_replaces_the_detected_one(db: _FakeClient, r2: _R2) -> None:
    session = _open(db, r2)

    resp = _put_genre("electronic")

    assert resp.status_code == 200, resp.text
    analysis = resp.json()["analysis"]
    assert analysis["detected_genre"] == "electronic"
    assert analysis["genre_source"] == "user"
    assert analysis["auto_genre"] == "other"
    assert session.analysis is not None and session.analysis.detected_genre == "electronic"
    assert session.user_genre == "electronic"
    assert read_document(db, PROJECT, "user-a").brik_genre == "electronic"


def test_auto_goes_back_to_the_detected_genre(db: _FakeClient, r2: _R2) -> None:
    session = _open(db, r2)
    _put_genre("electronic")

    resp = _put_genre("auto")

    assert resp.status_code == 200, resp.text
    analysis = resp.json()["analysis"]
    assert analysis["detected_genre"] == "other"
    assert analysis["genre_source"] == "detected"
    assert analysis["auto_genre"] is None
    assert session.user_genre is None
    assert read_document(db, PROJECT, "user-a").brik_genre is None


def test_an_unknown_genre_is_422(db: _FakeClient, r2: _R2) -> None:
    _open(db, r2)

    assert _put_genre("polka").status_code == 422


def test_another_users_project_is_404(db: _FakeClient, r2: _R2) -> None:
    _open(db, r2)

    assert _put_genre("electronic", token="tok_b").status_code == 404


@pytest.mark.usefixtures("as_admin")
def test_processing_uses_the_user_genre(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str | None] = []
    dsp = GatedDsp()

    def recording(*args: Any, **kwargs: Any) -> Any:
        analysis = kwargs.get("analysis_result")
        seen.append(analysis.detected_genre if analysis is not None else None)
        return dsp(*args, **kwargs)

    monkeypatch.setattr(mastering_mod, "process_audio", recording)
    _open(db, r2)
    _put_genre("electronic")

    resp = client.post(
        f"{BASE}/dsp/process?preset_id={PRESET}&source=original",
        headers=_auth("tok_a"),
        json={},
    )

    assert resp.status_code == 200, resp.text
    assert seen and set(seen) == {"electronic"}


def test_a_reopened_session_keeps_the_saved_genre(db: _FakeClient, r2: _R2) -> None:
    session = _open(db, r2)
    _put_genre("electronic")
    from audiomind.api import upload as upload_mod

    upload_mod.sessions.pop(session.session_id)

    resp = client.post(f"{BASE}/session", headers=_auth("tok_a"))

    assert resp.status_code == 201, resp.text
    [reopened] = _project_sessions()
    assert reopened.user_genre == "electronic"


def test_apply_genre_choice_keeps_and_restores_the_detector_guess() -> None:
    detected = _analysis().model_copy(update={"detected_genre": "reggaeton", "genre_confidence": 0.85})

    picked = apply_genre_choice(detected, "electronic")
    assert picked is not None
    assert (picked.detected_genre, picked.genre_confidence, picked.genre_source) == (
        "electronic",
        1.0,
        "user",
    )
    assert (picked.auto_genre, picked.auto_genre_confidence) == ("reggaeton", 0.85)

    changed = apply_genre_choice(picked, "rock")
    assert changed is not None
    assert (changed.detected_genre, changed.auto_genre) == ("rock", "reggaeton")

    restored = apply_genre_choice(changed, None)
    assert restored is not None
    assert (restored.detected_genre, restored.genre_confidence, restored.genre_source) == (
        "reggaeton",
        0.85,
        "detected",
    )
    assert restored.auto_genre is None
    assert apply_genre_choice(None, "rock") is None
    assert apply_genre_choice(detected, None) == detected
