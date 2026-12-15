"""Bloque 3B B2: the Studio drives DSP by project, never by session id.

``/api/projects/{project_id}/dsp*`` reach the caller's project session
(``owned_project_session``) and call the existing mastering handlers. Every
response is a :class:`ProjectDspState` (or a sanitized render result): no
``session_id``, no R2 key, no local path. ``GET /dsp`` only reads: with no
session open it answers 409 ``session_not_open`` and opens nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import audiomind.api.mastering as mastering_mod
from audiomind.api import upload as upload_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import ProcessingStatus, SessionData
from audiomind.services import demo_guard, storage
from tests.test_project_sessions import (  # noqa: F401  (fixtures)
    _R2,
    ASSET,
    PROJECT,
    _key,
    _seed,
    db,
    r2,
)
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)
from tests.test_session_fencing import FakeR2, GatedDsp, _analysis

client = TestClient(app)

#: Brik IA and downloads are admin-only (S2/S3); these tests run as an admin.
pytestmark = pytest.mark.usefixtures("as_admin")

BASE = f"/api/projects/{PROJECT}"
PRESET = "fuego"

#: Every project DSP route, as ``(method, path)``.
ROUTES: list[tuple[str, str]] = [
    ("GET", f"{BASE}/dsp"),
    ("POST", f"{BASE}/dsp/process?preset_id={PRESET}&source=original"),
    ("POST", f"{BASE}/dsp/reference/{PRESET}"),
    ("GET", f"{BASE}/dsp/download/wav?preset_id={PRESET}"),
    ("POST", f"{BASE}/dsp/reset"),
]


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Fake DSP and R2 uploads, scratch dirs under ``tmp_path``."""
    mastering_mod._prerender_cache.clear()
    demo_guard.clear_flights()
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    monkeypatch.setattr(settings, "prebuilt_dir", tmp_path / "prebuilt")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    for name in ("outputs", "prebuilt"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mastering_mod, "analyze_audio", lambda *_a, **_k: _analysis())
    monkeypatch.setattr(mastering_mod, "process_audio", GatedDsp())
    fake = FakeR2()
    monkeypatch.setattr(storage, "upload_file", fake.upload_file)
    monkeypatch.setattr(storage, "presigned_url", lambda key, **_k: f"https://r2.test/{key}")
    before = set(upload_mod.sessions)
    yield
    for sid in set(upload_mod.sessions) - before:
        upload_mod.sessions.pop(sid, None)
    demo_guard.clear_flights()
    mastering_mod._prerender_cache.clear()


def _project_sessions() -> list[SessionData]:
    return [s for s in upload_mod.sessions.values() if s.project_id == PROJECT]


def _open(db: _FakeClient, r2: _R2) -> SessionData:  # noqa: F811
    """Seed user-a's project and open its session, analysis already done."""
    _seed(db)
    resp = client.post(f"{BASE}/session", headers=_auth("tok_a"))
    assert resp.status_code == 201, resp.text
    [session] = _project_sessions()
    session.analysis = _analysis()
    session.status = ProcessingStatus.UPLOADED
    return session


def _call(method: str, path: str, token: str = "tok_a") -> Any:
    body = {} if path.split("?")[0].endswith("/process") else None
    return client.request(method, path, headers=_auth(token), json=body)


def _walk(node: Any, where: str = "$") -> Iterator[tuple[str, str | None, Any]]:
    """Yield ``(location, key, value)`` for every mapping entry and scalar."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield f"{where}.{key}", key, value
            yield from _walk(value, f"{where}.{key}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _walk(item, f"{where}[{index}]")
    else:
        yield where, None, node


def _leaks(payload: Any, session: SessionData, tmp_path: Path) -> list[str]:
    """Every session id, R2 key or local path found anywhere in ``payload``."""
    secrets = [session.session_id, _key(), str(tmp_path), str(tmp_path.resolve())]
    found: list[str] = []
    for where, key, value in _walk(payload):
        if key is not None and (
            key == "session_id" or "r2_key" in key or key.endswith("_path") or key == "path"
        ):
            found.append(f"key {where}")
        if isinstance(value, str) and any(s and s in value for s in secrets):
            found.append(f"value {where}={value!r}")
    return found


def test_routes_resolve_callers_project_session(db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    session = _open(db, r2)

    processed = _call("POST", f"{BASE}/dsp/process?preset_id={PRESET}&source=original")
    assert processed.status_code == 200, processed.text
    assert processed.json()["project_id"] == PROJECT
    assert processed.json()["preset_masters"][PRESET]["status"] == "completed"
    assert processed.json()["has_master"] is True
    assert session.preset_masters[PRESET].status == "completed"

    state = _call("GET", f"{BASE}/dsp")
    assert state.status_code == 200, state.text
    assert state.json()["asset_id"] == ASSET
    assert state.json()["has_original"] is True
    assert state.json()["has_master"] is True

    reference = _call("POST", f"{BASE}/dsp/reference/{PRESET}")
    assert reference.status_code == 200, reference.text
    assert reference.json()["source_preset_id"] == PRESET

    download = _call("GET", f"{BASE}/dsp/download/wav?preset_id={PRESET}")
    assert download.status_code == 200, download.text
    assert download.headers["content-type"] == "audio/wav"
    master_path = session.preset_masters[PRESET].output_path
    assert master_path is not None
    assert download.content == Path(master_path).read_bytes()

    reset = _call("POST", f"{BASE}/dsp/reset")
    assert reset.status_code == 200, reset.text
    assert reset.json()["status"] == ProcessingStatus.UPLOADED.value
    assert reset.json()["has_master"] is False
    assert session.preset_masters == {}

    # Every route worked on the single session of this project.
    assert _project_sessions() == [session]


def test_other_users_project_is_404_on_every_route(db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    session = _open(db, r2)

    for method, path in ROUTES:
        resp = _call(method, path, token="tok_b")
        assert resp.status_code == 404, (method, path, resp.text)

    assert _project_sessions() == [session]
    assert [s for s in upload_mod.sessions.values() if s.owner_id == "user-b"] == []
    assert session.preset_masters == {}


def test_state_has_no_session_id_paths_or_keys(
    db: _FakeClient, r2: _R2, tmp_path: Path  # noqa: F811
) -> None:
    session = _open(db, r2)
    leaks: dict[str, list[str]] = {}

    for method, path in ROUTES:
        resp = _call(method, path)
        assert resp.status_code == 200, (method, path, resp.text)
        if resp.headers["content-type"].startswith("application/json"):
            payload: Any = resp.json()
        else:
            # The streamed download: only its headers are text.
            payload = dict(resp.headers)
        if found := _leaks(payload, session, tmp_path):
            leaks[f"{method} {path}"] = found

    assert leaks == {}


def test_soft_deleted_project_is_404(db: _FakeClient, r2: _R2) -> None:  # noqa: F811
    session = _open(db, r2)
    db.tables["projects"][0]["deleted_at"] = "2026-12-03T00:00:00+00:00"

    for method, path in ROUTES:
        resp = _call(method, path)
        assert resp.status_code == 404, (method, path, resp.text)

    assert session.preset_masters == {}


def test_get_dsp_is_read_only_and_409_when_no_session_open(
    db: _FakeClient, r2: _R2  # noqa: F811
) -> None:
    _seed(db)

    resp = _call("GET", f"{BASE}/dsp")

    assert resp.status_code == 409, resp.text
    assert resp.json() == {"detail": "session_not_open"}
    assert _project_sessions() == []
    assert r2.downloads == []

    # Once the Studio opened the session, the same read answers its state.
    client.post(f"{BASE}/session", headers=_auth("tok_a"))
    downloads = list(r2.downloads)
    state = _call("GET", f"{BASE}/dsp")
    assert state.status_code == 200, state.text
    assert state.json()["project_id"] == PROJECT
    assert state.json()["has_master"] is False
    assert state.json()["has_mix"] is False
    assert r2.downloads == downloads
    assert len(_project_sessions()) == 1


# ── master-quality-pass S4: the reference to master against, by project ──


def _reference_wav() -> bytes:
    import io

    import numpy as np
    import soundfile as sf

    buf = io.BytesIO()
    tone = 0.1 * np.sin(2 * np.pi * 440 * np.arange(4410) / 44100)
    sf.write(buf, np.stack([tone, tone]).T, 44100, format="WAV", subtype="FLOAT")
    return buf.getvalue()


def test_reference_file_lands_on_the_callers_session_without_paths(
    db: _FakeClient, r2: _R2, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(settings, "upload_dir", tmp_path)
    session = _open(db, r2)
    resp = client.post(
        f"{BASE}/dsp/reference-file",
        headers=_auth("tok_a"),
        files={"file": ("my ref.wav", _reference_wav(), "audio/wav")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["reference_filename"] == "my ref.wav"
    assert session.reference_path and Path(session.reference_path).exists()
    assert _leaks(resp.json(), session, tmp_path) == []


def test_reference_file_of_another_users_project_is_404(
    db: _FakeClient, r2: _R2  # noqa: F811
) -> None:
    _open(db, r2)
    resp = client.post(
        f"{BASE}/dsp/reference-file",
        headers=_auth("tok_b"),
        files={"file": ("ref.wav", _reference_wav(), "audio/wav")},
    )
    assert resp.status_code == 404
