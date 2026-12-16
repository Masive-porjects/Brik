"""preview-30s S14: the 30 s preview and the signed delivery, by project.

A signed-in upload is a project, so the studio reaches the preview through
``/api/projects/{project_id}/preview/*`` and ``/download-url/wav``, never by a
session id. Pinned here:

* the routes are dark (404) while ``AUDIOMIND_PREVIEW_30S`` is off;
* another user's project is refused exactly like the sibling project routes
  (404, nothing opened, nothing rendered), and so is an anonymous caller;
* the owner gets exact slices, named after the project (no session id);
* warm queues the preset, renders it into its entry only, then reports it
  ready;
* the signed URL has the guards of ``/dsp/download/{fmt}`` (admin gate and
  license) and signs the preset entry's own key;
* the session routes keep their behavior (S9).

Isolation follows ``test_project_dsp.py``: a fake project table, a fake R2
and a fake DSP.
"""

from __future__ import annotations

from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

import audiomind.api.mastering as mastering_mod
from audiomind.api import ab_review
from audiomind.api import upload as upload_mod
from audiomind.api.auth import DEV_USER_ID
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import PresetMasterEntry, ProcessingStatus, SessionData
from audiomind.services import demo_guard, storage
from tests.test_project_sessions import (  # noqa: F401  (fixtures)
    _R2,
    PROJECT,
    _seed,
    db,
    r2,
)
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)
from tests.test_session_fencing import FakeR2, GatedDsp, _analysis

client = TestClient(app)

BASE = f"/api/projects/{PROJECT}"
PRESET = "fuego"
_SR = 8000
ENTRY_KEY = "scope/project/masters/fuego_mastered.wav"

#: The three project twins, as ``(method, path)``.
ROUTES: list[tuple[str, str]] = [
    ("GET", f"{BASE}/preview/original"),
    ("POST", f"{BASE}/preview/warm"),
    ("GET", f"{BASE}/download-url/wav?preset_id={PRESET}"),
]

#: The sibling route whose guards the signed URL must match.
SIBLING_DOWNLOAD = f"{BASE}/dsp/download/wav?preset_id={PRESET}"


class _Signer:
    def __init__(self) -> None:
        self.keys: list[str] = []

    def __call__(self, key: str, **_kwargs: Any) -> str:
        self.keys.append(key)
        return f"https://r2.test/{key}?signed=1"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[_Signer]:
    mastering_mod._prerender_cache.clear()
    demo_guard.clear_flights()
    monkeypatch.setattr(settings, "preview_30s", True)
    monkeypatch.setattr(settings, "license_key", "")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    monkeypatch.setattr(settings, "prebuilt_dir", tmp_path / "prebuilt")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    for name in ("outputs", "prebuilt"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mastering_mod, "analyze_audio", lambda *_a, **_k: _analysis())
    monkeypatch.setattr(mastering_mod, "process_audio", GatedDsp())
    monkeypatch.setattr(storage, "upload_file", FakeR2().upload_file)
    signer = _Signer()
    monkeypatch.setattr(storage, "presigned_url", signer)
    app.dependency_overrides[ab_review.caller_is_admin] = lambda: True
    before = set(upload_mod.sessions)
    yield signer
    app.dependency_overrides.pop(ab_review.caller_is_admin, None)
    for sid in set(upload_mod.sessions) - before:
        upload_mod.sessions.pop(sid, None)
    demo_guard.clear_flights()
    mastering_mod._prerender_cache.clear()


def _project_sessions() -> list[SessionData]:
    return [s for s in upload_mod.sessions.values() if s.project_id == PROJECT]


def _ramp(seconds: float) -> np.ndarray:
    n = int(_SR * seconds)
    return (np.arange(n, dtype=np.float64) / n) * 0.5


def _open(db: _FakeClient, r2: _R2) -> SessionData:  # noqa: F811
    """Seed user-a's project and open its session, analysis already done."""
    _seed(db)
    resp = client.post(f"{BASE}/session", headers=_auth("tok_a"))
    assert resp.status_code == 201, resp.text
    [session] = _project_sessions()
    session.analysis = _analysis()
    session.status = ProcessingStatus.UPLOADED
    return session


def _with_preset_master(session: SessionData, tmp_path: Path) -> Path:
    """Give the session a completed ``fuego`` master on disk (a real WAV)."""
    master = tmp_path / "outputs" / "fuego_master.wav"
    sf.write(str(master), _ramp(60.0), _SR, subtype="FLOAT")
    session.preset_masters[PRESET] = PresetMasterEntry(
        preset_id=PRESET,
        output_path=str(master.resolve()),
        r2_key=ENTRY_KEY,
        status="completed",
        progress=1.0,
    )
    return master


def _call(method: str, path: str, token: str | None = "tok_a", **headers: str) -> Any:
    body = {"items": [{"preset_id": PRESET, "params": {}}]} if path.endswith("/warm") else None
    sent = {**(_auth(token) if token else {}), **headers}
    return client.request(method, path, headers=sent, json=body)


def test_the_routes_are_dark_while_the_flag_is_off(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    session = _open(db, r2)
    monkeypatch.setattr(settings, "preview_30s", False)

    for method, path in ROUTES:
        resp = _call(method, path)
        assert resp.status_code == 404, (method, path, resp.text)

    assert session.preset_masters == {}


def test_another_users_project_is_refused_like_the_sibling_routes(
    db: _FakeClient, r2: _R2  # noqa: F811
) -> None:
    session = _open(db, r2)
    sibling = _call("POST", f"{BASE}/dsp/process?preset_id={PRESET}", token="tok_b")
    assert sibling.status_code == 404

    for method, path in ROUTES:
        resp = _call(method, path, token="tok_b")
        assert (resp.status_code, resp.json()) == (sibling.status_code, sibling.json()), path
        anonymous = _call(method, path, token=None)
        assert anonymous.status_code == 401, (path, anonymous.text)

    assert _project_sessions() == [session]
    assert [s for s in upload_mod.sessions.values() if s.owner_id == "user-b"] == []
    assert session.preset_masters == {}


def test_the_owner_gets_exact_slices_named_after_the_project(
    db: _FakeClient, r2: _R2, tmp_path: Path  # noqa: F811
) -> None:
    session = _open(db, r2)
    master = _with_preset_master(session, tmp_path)

    original = _call("GET", f"{BASE}/preview/original")
    assert original.status_code == 200, original.text
    assert original.headers["content-type"] == "audio/wav"
    assert float(original.headers["X-Preview-Start"]) == 0.0

    mastered = _call("GET", f"{BASE}/preview/mastered?preset_id={PRESET}&start=10&duration=5")
    assert mastered.status_code == 200, mastered.text
    assert mastered.headers["X-Preview-Start"] == "10.000"
    assert mastered.headers["X-Preview-Duration"] == "5.000"
    audio, sr = sf.read(BytesIO(mastered.content), dtype="float64")
    expected = sf.read(str(master), dtype="float64")[0][10 * _SR : 15 * _SR]
    assert sr == _SR
    np.testing.assert_allclose(audio, expected, atol=1.0 / 32768.0)

    for resp in (original, mastered):
        disposition = resp.headers["content-disposition"]
        assert PROJECT in disposition
        assert session.session_id not in str(dict(resp.headers))

    unrendered = _call("GET", f"{BASE}/preview/mastered?preset_id=brutal")
    assert unrendered.status_code == 404


def test_warm_queues_the_preset_then_reports_it_ready(
    db: _FakeClient, r2: _R2  # noqa: F811
) -> None:
    session = _open(db, r2)

    first = _call("POST", f"{BASE}/preview/warm")
    assert first.status_code == 202, first.text
    assert first.json() == {"queued": [PRESET], "ready": []}
    entry = session.preset_masters[PRESET]
    assert entry.status == "completed"
    # The warm-up never moves the active master.
    assert session.mastered_path is None
    assert session.master_r2_key is None

    second = _call("POST", f"{BASE}/preview/warm")
    assert second.status_code == 202, second.text
    assert second.json() == {"queued": [], "ready": [PRESET]}

    unknown = client.post(
        f"{BASE}/preview/warm",
        headers=_auth("tok_a"),
        json={"items": [{"preset_id": "nope", "params": {}}]},
    )
    assert unknown.status_code == 422


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    """The conftest world has no R2; the signed URL needs one."""
    for field, value in zip(
        ("r2_endpoint", "r2_access_key_id", "r2_secret_access_key", "r2_bucket"),
        ("https://acct.example", "id", "secret", "bucket"),
        strict=True,
    ):
        monkeypatch.setattr(settings, field, value)


@pytest.mark.usefixtures("bucket")
def test_the_signed_url_signs_the_preset_entry_key(
    db: _FakeClient, r2: _R2, tmp_path: Path, _env: _Signer  # noqa: F811
) -> None:
    session = _open(db, r2)
    master = _with_preset_master(session, tmp_path)

    resp = _call("GET", f"{BASE}/download-url/wav?preset_id={PRESET}")

    assert resp.status_code == 200, resp.text
    assert _env.keys == [ENTRY_KEY]
    assert resp.json()["size_bytes"] == master.stat().st_size
    assert session.session_id not in resp.text


@pytest.mark.usefixtures("bucket")
def test_the_signed_url_has_the_guards_of_the_project_download(
    db: _FakeClient, r2: _R2, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    session = _open(db, r2)
    _with_preset_master(session, tmp_path)
    url = f"{BASE}/download-url/wav?preset_id={PRESET}"

    # A signed-in non-admin: the admin gate (role gating S3).
    app.dependency_overrides[ab_review.caller_is_admin] = lambda: False
    gated, sibling = _call("GET", url), _call("GET", SIBLING_DOWNLOAD)
    assert gated.status_code == 403
    assert (gated.status_code, gated.json()) == (sibling.status_code, sibling.json())
    app.dependency_overrides[ab_review.caller_is_admin] = lambda: True

    # An admin without the license.
    monkeypatch.setattr(settings, "license_key", "lic-123")
    unlicensed, sibling = _call("GET", url), _call("GET", SIBLING_DOWNLOAD)
    assert unlicensed.status_code == 403
    assert (unlicensed.status_code, unlicensed.json()) == (sibling.status_code, sibling.json())
    licensed = _call("GET", url, **{"X-License-Key": "lic-123"})
    assert licensed.status_code == 200, licensed.text


def test_the_owner_renders_a_window_named_after_the_project(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The light trial masters only the window of the project's audio."""
    from audiomind.processing import engine

    session = _open(db, r2)
    seen: list[int] = []

    def half_gain(input_path: Any, output_path: Any, params: Any, **_: Any) -> dict:
        audio, sr = sf.read(str(input_path), dtype="float32", always_2d=True)
        seen.append(audio.shape[0])
        sf.write(str(output_path), audio * 0.5, sr, subtype="FLOAT")
        return {}

    monkeypatch.setattr(engine, "process_audio", half_gain)

    resp = client.post(
        f"{BASE}/preview/render",
        json={"preset_id": PRESET, "params": {}, "start": 0, "duration": 30},
        headers=_auth("tok_a"),
    )

    assert resp.status_code == 200, resp.text
    assert PROJECT in resp.headers["content-disposition"]
    assert session.session_id not in resp.headers["content-disposition"]
    assert seen and seen[0] <= 30 * _SR
    assert session.preset_masters == {}


def test_another_user_cannot_render_the_project_window(
    db: _FakeClient, r2: _R2  # noqa: F811
) -> None:
    _open(db, r2)

    resp = client.post(
        f"{BASE}/preview/render",
        json={"preset_id": PRESET, "params": {}},
        headers=_auth("tok_b"),
    )

    assert resp.status_code == 404


def test_warm_needs_the_license(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    session = _open(db, r2)
    monkeypatch.setattr(settings, "license_key", "lic-123")

    resp = _call("POST", f"{BASE}/preview/warm")

    assert resp.status_code == 403
    assert session.preset_masters == {}


def test_the_session_routes_keep_their_behavior(tmp_path: Path) -> None:
    """S9: the session slice is still named after the session id."""
    sid = "33333333-3333-4333-8333-333333333333"
    original = tmp_path / "input.wav"
    sf.write(str(original), _ramp(5.0), _SR, subtype="FLOAT")
    upload_mod.sessions[sid] = SessionData(
        session_id=sid,
        owner_id=DEV_USER_ID,
        original_path=str(original.resolve()),
    )

    resp = client.get(
        f"/api/session/{sid}/preview/original",
        headers={"Authorization": "Bearer test-owner"},
    )

    assert resp.status_code == 200, resp.text
    assert f'filename="{sid}_original_preview.wav"' in resp.headers["content-disposition"]
