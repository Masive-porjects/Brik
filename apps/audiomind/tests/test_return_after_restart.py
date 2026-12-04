"""E2E (Bloque 3B T1): a user comes back days later, after a container restart,
and recovers projects, original, mixes and the chosen master.

Brief criterion (verbatim): "Test de extremo a extremo: un usuario que vuelve
días después, y tras un reinicio simulado del Container, recupera proyectos,
original, mezclas y master elegido."

Everything goes through the public HTTP interface of the project routes. One
in-memory bucket stands in for R2 (uploads, copies, downloads, signing), the
session backend is a file outside the container's disks, and the job store
plays ``dsp_jobs``. The restart wipes what a new container would not have:
the in-memory sessions, the fences, the open locks and the local disks
(``upload_dir``, ``output_dir``). Nothing in the flow depends on wall-clock
time, so "days later" is the restart plus a reload of every durable store.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import audiomind.api.mastering as mastering_mod
import audiomind.api.project_sessions as project_sessions
from audiomind.api import upload as upload_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import ProcessingStatus
from audiomind.services import (
    demo_guard,
    mix_jobs,
    object_keys,
    session_backend,
    session_fencing,
    storage,
)
from audiomind.services import job_store as job_store_mod
from audiomind.services.job_store import InMemoryJobStore
from audiomind.session_store import load_sessions
from tests.test_my_beats import FakeS3
from tests.test_project_sessions import ASSET, PROJECT, _key, _seed, _wav_bytes
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401  (fixture)
from tests.test_session_fencing import GatedDsp, _analysis

client = TestClient(app)

BASE = f"/api/projects/{PROJECT}"
PRESET = "fuego"


class _R2(FakeS3):
    """FakeS3 plus boto3's managed ``upload_file``."""

    def upload_file(self, local_path: str, bucket: str, key: str, **_: Any) -> None:
        self.put_object(Bucket=bucket, Key=key, Body=Path(local_path).read_bytes())


def _fake_build_mix(session_id: str, input_path: str, **kwargs: Any) -> dict[str, Any]:
    out = Path(kwargs["output_path"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(_wav_bytes())
    return {"mix_path": str(out), "mix_metadata": {"stems": 4}}


@pytest.fixture()
def world(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake_db: _FakeClient  # noqa: F811
) -> Iterator[dict[str, Any]]:
    bucket = _R2()
    monkeypatch.setattr(storage, "get_s3_client", lambda: bucket)
    for name in ("uploads", "outputs", "prebuilt"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(settings, "prebuilt_dir", tmp_path / "prebuilt")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    monkeypatch.setattr(
        session_backend, "_backend", session_backend.FileSessionBackend(tmp_path / "sessions.json")
    )
    store = InMemoryJobStore()
    monkeypatch.setattr(job_store_mod, "_store", store)
    monkeypatch.setattr(mastering_mod, "analyze_audio", lambda *_a, **_k: _analysis())
    monkeypatch.setattr(mastering_mod, "process_audio", GatedDsp())
    monkeypatch.setattr(mix_jobs, "build_mix", _fake_build_mix)
    monkeypatch.setattr(project_sessions, "_schedule_analysis", lambda *_a: None)
    mastering_mod._prerender_cache.clear()
    demo_guard.clear_flights()
    before = set(upload_mod.sessions)
    yield {"bucket": bucket, "db": fake_db, "tmp": tmp_path}
    for sid in set(upload_mod.sessions) - before:
        upload_mod.sessions.pop(sid, None)
    session_fencing.clear()
    demo_guard.clear_flights()
    mastering_mod._prerender_cache.clear()


def _restart(tmp: Path) -> None:
    """What a new container has: only the durable stores (R2, Supabase, sessions table)."""
    upload_mod.sessions.clear()
    upload_mod.sessions.update(load_sessions())
    session_fencing.clear()
    demo_guard.clear_flights()
    mastering_mod._prerender_cache.clear()
    getattr(project_sessions, "_open_locks", {}).clear()
    for name in ("uploads", "outputs"):
        shutil.rmtree(tmp / name)
        (tmp / name).mkdir()


def _assets(token: str = "tok_a") -> list[dict[str, Any]]:
    resp = client.get(f"{BASE}/assets", headers=_auth(token))
    assert resp.status_code == 200, resp.text
    return list(resp.json())


def _work_session_before_the_restart(world: dict[str, Any]) -> dict[str, str]:
    bucket: _R2 = world["bucket"]
    _seed(world["db"])
    bucket.objects[_key()] = _wav_bytes()

    opened = client.post(f"{BASE}/session", headers=_auth("tok_a"))
    assert opened.status_code == 201, opened.text
    [session] = [s for s in upload_mod.sessions.values() if s.project_id == PROJECT]
    session.analysis = _analysis()
    session.status = ProcessingStatus.UPLOADED

    processed = client.post(
        f"{BASE}/dsp/process?preset_id={PRESET}&source=original", headers=_auth("tok_a"), json={}
    )
    assert processed.status_code == 200, processed.text
    assert session.preset_masters[PRESET].r2_key, "the preset render reached R2"

    chosen = client.post(
        f"{BASE}/masters", headers=_auth("tok_a"), json={"preset_id": PRESET, "source": "original"}
    )
    assert chosen.status_code == 200, chosen.text

    mixed = client.post(f"{BASE}/jobs/session-mix", headers=_auth("tok_a"), json={})
    assert mixed.status_code == 202, mixed.text
    job = client.get(f"{BASE}/jobs/{mixed.json()['job_id']}", headers=_auth("tok_a"))
    assert job.json()["status"] == "completed", job.text
    return {"session_id": session.session_id, "master_asset": chosen.json()["id"]}


def test_a_user_recovers_everything_after_a_container_restart(world: dict[str, Any]) -> None:
    before = _work_session_before_the_restart(world)
    roles_before = sorted(a["role"] for a in _assets())
    assert roles_before == ["master", "mix", "original"]

    _restart(world["tmp"])

    # Projects.
    listed = client.get("/api/projects", headers=_auth("tok_a"))
    assert listed.status_code == 200, listed.text
    assert [p["id"] for p in listed.json()] == [PROJECT]

    # Original, mix and the chosen master survive as assets.
    assets = {a["role"]: a for a in _assets()}
    assert set(assets) == {"original", "mix", "master"}
    assert assets["original"]["id"] == ASSET
    assert assets["master"]["id"] == before["master_asset"]
    assert (assets["master"]["preset_id"], assets["master"]["source"]) == (PRESET, "original")

    # Each one is playable: a signed R2 URL of a key in the user's own scope.
    bucket: _R2 = world["bucket"]
    for asset in assets.values():
        media = client.get(f"{BASE}/media?asset_id={asset['id']}", headers=_auth("tok_a"))
        assert media.status_code == 200, media.text
        signed_key = bucket.presigned[-1]
        assert object_keys.belongs_to_owner(signed_key, "user-a")
        assert bucket.objects[signed_key], "the signed object holds bytes"

    # The DSP session comes back (same session) with the preset it had
    # rendered, and mastering works again: the original is re-fetched from R2
    # the first time a DSP route needs it.
    reopened = client.post(f"{BASE}/session", headers=_auth("tok_a"))
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["reused"] is True
    state = client.get(f"{BASE}/dsp", headers=_auth("tok_a"))
    assert state.status_code == 200, state.text
    assert state.json()["preset_masters"][PRESET]["status"] == "completed"
    remastered = client.post(
        f"{BASE}/dsp/process?preset_id={PRESET}&source=original", headers=_auth("tok_a"), json={}
    )
    assert remastered.status_code == 200, remastered.text
    session = upload_mod.sessions[before["session_id"]]
    assert session.original_path and Path(session.original_path).exists()
    assert Path(session.original_path).read_bytes() == _wav_bytes()

    # Nothing in what the client got names the session.
    for resp_text in (listed.text, state.text, reopened.text):
        assert before["session_id"] not in resp_text

    # Another user sees none of it.
    assert client.get("/api/projects", headers=_auth("tok_b")).json() == []
    for path in (f"{BASE}/assets", f"{BASE}/media?asset_id={ASSET}", f"{BASE}/dsp"):
        assert client.get(path, headers=_auth("tok_b")).status_code == 404, path
    assert client.post(f"{BASE}/session", headers=_auth("tok_b")).status_code == 404


def test_a_deleted_project_is_gone_after_the_restart(world: dict[str, Any]) -> None:
    _work_session_before_the_restart(world)
    assert client.delete(BASE, headers=_auth("tok_a")).status_code == 204

    _restart(world["tmp"])

    assert client.get("/api/projects", headers=_auth("tok_a")).json() == []
    assert client.get(f"{BASE}/assets", headers=_auth("tok_a")).status_code == 404
    assert client.post(f"{BASE}/session", headers=_auth("tok_a")).status_code == 404
