"""R2 object keys never leave the server (Bloque 2 U1, review #2 finding 2).

An object key addresses audio in the bucket. Since R1.22k keys are
unguessable, so they must stay secret:

* no response to the client carries a key: no ``r2_key`` / ``*_r2_key`` field
  and no key value in an error detail (including the rehydration 404);
* INFO/WARNING/ERROR logs carry only :func:`storage.redact_key` (truncated and
  hashed); the full key is logged at DEBUG only;
* ``StorageError`` messages, which end up in logs and details, are redacted.
"""

from __future__ import annotations

import ast
import json
import sys
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, "src")

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import audiomind.api.upload as upload_mod
from audiomind.api import mastering
from audiomind.api.auth import DEV_USER_ID
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import PresetMasterEntry, SessionData
from audiomind.services import job_store as job_store_mod
from audiomind.services import storage

REPO = Path(__file__).resolve().parents[1]
client = TestClient(app, headers={"Authorization": "Bearer test-owner"})

MASTER_KEY = "scope-a/sid/0b5c3d1e-1111-4222-8333-944455556666/masters/x_mastered.wav"
MIX_KEY = "scope-a/sid/1b5c3d1e-1111-4222-8333-944455556666/mixes/x_mix.wav"
PRESET_KEY = "scope-a/sid/2b5c3d1e-1111-4222-8333-944455556666/masters/fuego_mastered.wav"
STEM_KEY = "scope-a/sid/3b5c3d1e-1111-4222-8333-944455556666/stems/vocals.wav"
REPORT_KEY = "scope-a/sid/4b5c3d1e-1111-4222-8333-944455556666/reports/change-report.json"
ALL_KEYS = (MASTER_KEY, MIX_KEY, PRESET_KEY, STEM_KEY, REPORT_KEY)


def _assert_no_key(payload: Any) -> None:
    text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
    assert "r2_key" not in text, text[:400]
    for key in ALL_KEYS:
        assert key not in text, text[:400]


@pytest.fixture
def owned_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(settings, "output_dir", tmp_path / "outputs")
    monkeypatch.setattr(mastering, "save_sessions", lambda *_a, **_k: None)
    monkeypatch.setattr(storage, "presigned_url", lambda key, **_k: "https://signed.example/x")
    sid = str(uuid.uuid4())
    session = SessionData(
        session_id=sid,
        owner_id=DEV_USER_ID,
        master_r2_key=MASTER_KEY,
        mix_r2_key=MIX_KEY,
        preset_masters={"fuego": PresetMasterEntry(preset_id="fuego", r2_key=PRESET_KEY)},
    )
    snapshot = dict(upload_mod.sessions)
    upload_mod.sessions[sid] = session
    yield session
    upload_mod.sessions.clear()
    upload_mod.sessions.update(snapshot)


# ── Responses ─────────────────────────────────────────────────────────────


def test_session_payload_carries_no_key(owned_session) -> None:
    response = client.get(f"/api/session/{owned_session.session_id}")
    assert response.status_code == 200, response.text
    _assert_no_key(response.text)


def test_every_route_returning_a_session_hides_its_keys() -> None:
    """A new route returning SessionData must not leak keys by default."""
    from audiomind.models.audio import SESSION_RESPONSE_EXCLUDE

    def walk(routes: list[Any]) -> list[APIRoute]:
        found: list[APIRoute] = []
        for r in routes:
            if hasattr(r, "original_router"):  # FastAPI >= 0.140 included router
                found.extend(walk(r.original_router.routes))
            elif isinstance(r, APIRoute):
                found.append(r)
        return found

    routes = [r for r in walk(app.routes) if r.response_model is SessionData]
    assert routes, "expected session routes"
    leaking = [r.path for r in routes if r.response_model_exclude != SESSION_RESPONSE_EXCLUDE]
    assert leaking == []


def test_reset_response_carries_no_key(owned_session) -> None:
    response = client.post(f"/api/session/{owned_session.session_id}/reset")
    assert response.status_code == 200, response.text
    _assert_no_key(response.text)


def test_rehydration_404_names_no_key(owned_session, monkeypatch) -> None:
    attempted: list[str] = []

    def broken_download(key: str, _target: str) -> None:
        attempted.append(key)
        raise storage.StorageError(f"R2 download failed for {key!r}: boom")

    monkeypatch.setattr(storage, "download_to", broken_download)
    response = client.get(f"/api/session/{owned_session.session_id}/download/wav")
    assert attempted == [MASTER_KEY], "the stored key must be the one rehydrated"
    assert response.status_code == 404, response.text
    _assert_no_key(response.text)


def _job(kind: str, session_id: str, result: dict[str, Any]) -> str:
    store = job_store_mod.get_job_store()
    record = store.create(kind, session_id=session_id, meta={"user_id": DEV_USER_ID})
    store.update(record.job_id, status=job_store_mod.JobStatus.COMPLETED, progress=100, result=result)
    return record.job_id


def test_mix_job_payload_carries_no_key(owned_session) -> None:
    job_id = _job("mix", owned_session.session_id, {"r2_key": MIX_KEY})
    response = client.get(f"/api/jobs/mix/{job_id}")
    assert response.status_code == 200, response.text
    assert response.json()["result"]["download_url"]
    _assert_no_key(response.text)


def test_separate_job_payload_carries_no_key(owned_session) -> None:
    job_id = _job(
        "separate",
        owned_session.session_id,
        {"stems": [{"name": "vocals", "r2_key": STEM_KEY}]},
    )
    response = client.get(f"/api/jobs/separate/{job_id}")
    assert response.status_code == 200, response.text
    assert response.json()["result"]["stems"][0]["download_url"]
    _assert_no_key(response.text)


def test_agent_job_payload_carries_no_key(owned_session) -> None:
    job_id = _job(
        "agent",
        owned_session.session_id,
        {
            "audio": {"mix": {"r2_key": MIX_KEY, "url": None, "durable": True}},
            "change_report": {"report": {}, "r2_key": REPORT_KEY, "url": None, "durable": True},
        },
    )
    response = client.get(f"/api/jobs/agent/{job_id}")
    assert response.status_code == 200, response.text
    assert response.json()["result"]["audio"]["mix"]["url"]
    _assert_no_key(response.text)


# ── Logs and errors ───────────────────────────────────────────────────────


def test_redact_key_hides_the_key_but_stays_correlatable() -> None:
    redacted = storage.redact_key(MASTER_KEY)
    assert MASTER_KEY not in redacted
    assert "scope-a" not in redacted and "0b5c3d1e" not in redacted
    assert redacted == storage.redact_key(MASTER_KEY)
    assert redacted != storage.redact_key(MIX_KEY)
    assert storage.redact_key(None) == storage.redact_key("") == "<no key>"


_LOG_LEVELS = {"info", "warning", "error", "exception", "critical"}


def _key_args(call: ast.Call) -> list[str]:
    """Bare key variables passed to a log call (not wrapped in redact_key)."""
    found: list[str] = []
    for arg in call.args[1:]:
        if isinstance(arg, ast.Call):
            continue  # redact_key(...) or any other transformation
        for node in ast.walk(arg):
            name = node.id if isinstance(node, ast.Name) else (
                node.attr if isinstance(node, ast.Attribute) else None
            )
            if name and "key" in name.lower() and "license" not in name.lower():
                found.append(name)
    return found


def test_no_info_or_warning_log_carries_a_raw_key() -> None:
    offenders = []
    for path in sorted((REPO / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _LOG_LEVELS
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in {"logger", "log", "_log", "LOGGER"}
                and _key_args(node)
            ):
                offenders.append(f"{path.relative_to(REPO)}:{node.lineno} {_key_args(node)}")
    assert offenders == []


class _Broken:
    def __getattr__(self, _name: str) -> Any:
        def fail(*_a: Any, **_k: Any) -> Any:
            raise RuntimeError("provider down")

        return fail


@pytest.mark.parametrize(
    "call",
    [
        lambda: storage.download_to(MASTER_KEY, "unused.wav"),
        lambda: storage.presigned_url(MASTER_KEY),
        lambda: storage.presigned_put_url(MASTER_KEY, "audio/wav"),
    ],
)
def test_storage_errors_do_not_carry_the_key(monkeypatch, call) -> None:
    monkeypatch.setattr(storage, "get_s3_client", lambda: _Broken())
    with pytest.raises(storage.StorageError) as info:
        call()
    assert MASTER_KEY not in str(info.value)


def test_upload_error_does_not_carry_the_key(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "get_s3_client", lambda: _Broken())
    local = tmp_path / "a.wav"
    local.write_bytes(b"RIFF")
    with pytest.raises(storage.StorageError) as info:
        storage.upload_file(str(local), MASTER_KEY)
    assert MASTER_KEY not in str(info.value)


def test_session_responses_hide_brik_checkpoints() -> None:
    """Bloque 5C C2: a checkpoint holds bucket keys and local paths."""
    from audiomind.models.audio import SESSION_RESPONSE_EXCLUDE

    session = SessionData(session_id="s1", brik_checkpoints={"rec": {"master_r2_key": "users/u/m.wav"}})

    assert "brik_checkpoints" not in session.model_dump(exclude=SESSION_RESPONSE_EXCLUDE)
