"""Bloque 5C E: container seconds per DSP job, per user, for beta pricing.

Every DSP job records how long it held the container (wall-clock seconds,
measured from the moment it got its DSP slot), its type (master, stems, mix,
album) and its owner. Recording never fails a job. The admin report adds the
month up per user and type. No plans are implemented: this only measures.
"""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.api import ab_review, batch
from audiomind.api.auth import UserContext, get_user_context
from audiomind.main import app
from audiomind.services import storage, usage_meter


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    objects: dict[str, bytes] = {}

    def put_bytes(key: str, data: bytes, content_type: str = "") -> str:
        objects[key] = data
        return key

    monkeypatch.setattr(storage, "put_bytes", put_bytes)
    monkeypatch.setattr(storage, "list_keys", lambda prefix="", **_k: sorted(k for k in objects if k.startswith(prefix)))
    monkeypatch.setattr(storage, "read_bytes", lambda key: objects[key])
    monkeypatch.setattr(usage_meter, "_r2_ready", lambda: True)
    monkeypatch.setattr(usage_meter, "_submit", lambda fn: fn())  # synchronous in tests
    return objects


def _clock(monkeypatch: pytest.MonkeyPatch, *ticks: float) -> None:
    values = iter(ticks)
    monkeypatch.setattr(usage_meter, "perf_counter", lambda: next(values))


def test_a_job_records_its_seconds_type_and_owner(bucket: dict[str, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    _clock(monkeypatch, 100.0, 112.345)

    with usage_meter.metered("master", user_id="u1", project_id="p1"):
        pass

    [(key, raw)] = bucket.items()
    assert key.startswith("usage/") and key.endswith(".json")
    entry = json.loads(raw)
    assert entry["kind"] == "master"
    assert entry["user_id"] == "u1"
    assert entry["project_id"] == "p1"
    assert entry["seconds"] == pytest.approx(12.35, abs=0.01)
    assert entry["ok"] is True


def test_a_failed_job_is_recorded_and_its_error_still_raised(bucket: dict[str, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    _clock(monkeypatch, 0.0, 3.0)

    with pytest.raises(RuntimeError), usage_meter.metered("mix", user_id="u1"):
        raise RuntimeError("boom")

    entry = json.loads(next(iter(bucket.values())))
    assert entry["ok"] is False
    assert entry["seconds"] == 3.0


def test_a_cache_hit_is_not_billed(bucket: dict[str, bytes]) -> None:
    with usage_meter.metered("stems", user_id="u1") as meter:
        meter.skip()

    assert bucket == {}


def test_recording_never_breaks_the_job(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_a: Any, **_k: Any) -> str:
        raise storage.StorageError("bucket down")

    monkeypatch.setattr(storage, "put_bytes", broken)
    monkeypatch.setattr(usage_meter, "_r2_ready", lambda: True)
    monkeypatch.setattr(usage_meter, "_submit", lambda fn: fn())

    with usage_meter.metered("album", user_id="u1"):
        result = 42

    assert result == 42


def test_only_the_four_types_exist() -> None:
    with pytest.raises(ValueError):
        with usage_meter.metered("render", user_id="u1"):  # type: ignore[arg-type]
            pass


def test_the_report_adds_up_per_user_and_type(bucket: dict[str, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    for kind, user, seconds in (("master", "u1", 10.0), ("master", "u1", 5.5), ("stems", "u1", 40.0), ("mix", "u2", 20.0)):
        _clock(monkeypatch, 0.0, seconds)
        with usage_meter.metered(kind, user_id=user):  # type: ignore[arg-type]
            pass
    month = next(iter(bucket)).split("/")[1]

    report = usage_meter.monthly_report(month)

    assert report["month"] == month
    rows = {(r["user_id"], r["kind"]): r for r in report["rows"]}
    assert rows[("u1", "master")] == {
        "user_id": "u1", "kind": "master", "jobs": 2, "seconds": 15.5, "auto_jobs": 0, "auto_seconds": 0.0
    }
    assert rows[("u1", "stems")]["seconds"] == 40.0
    assert rows[("u2", "mix")]["jobs"] == 1
    assert report["total_seconds"] == 75.5


def test_the_report_route_is_admin_only(bucket: dict[str, bytes]) -> None:
    client = TestClient(app)
    app.dependency_overrides[get_user_context] = lambda: UserContext(user_id="u1", token="t")
    try:
        app.dependency_overrides[ab_review.caller_is_admin] = lambda: False
        assert client.get("/api/admin/usage?month=2026-12").status_code == 403
        app.dependency_overrides[ab_review.caller_is_admin] = lambda: True
        ok = client.get("/api/admin/usage?month=2026-12")
        assert ok.status_code == 200
        assert ok.json()["month"] == "2026-12"
        assert client.get("/api/admin/usage?month=../x").status_code == 422
    finally:
        app.dependency_overrides.pop(get_user_context, None)
        app.dependency_overrides.pop(ab_review.caller_is_admin, None)


def test_the_admin_report_is_empty_not_500_without_r2(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bloque 6B S10: /admin/usage does not fail when R2 is not configured."""

    def unconfigured(*_a: Any, **_k: Any) -> list[str]:
        raise storage.StorageError("R2 is not configured")

    monkeypatch.setattr(usage_meter, "_r2_ready", lambda: False)
    monkeypatch.setattr(storage, "list_keys", unconfigured)
    client = TestClient(app)
    app.dependency_overrides[get_user_context] = lambda: UserContext(user_id="u1", token="t")
    app.dependency_overrides[ab_review.caller_is_admin] = lambda: True
    try:
        res = client.get("/api/admin/usage?month=2026-12")
    finally:
        app.dependency_overrides.pop(get_user_context, None)
        app.dependency_overrides.pop(ab_review.caller_is_admin, None)

    assert res.status_code == 200
    assert res.json() == {"month": "2026-12", "rows": [], "total_seconds": 0}


# --- Wiring: every DSP execution point records its job (Bloque 5C E). ---


SRC = Path(inspect.getfile(usage_meter)).parent.parent

# (file, function holding the DSP work, kind it records)
DSP_ENTRY_POINTS = [
    ("api/mastering.py", "_job", "master"),  # on-demand preset
    ("api/mastering.py", "_run_processing", "master"),  # legacy process
    ("api/mastering.py", "_prerender_single_preset", "master"),
    ("api/mastering.py", "_run_reference", "master"),
    ("api/mastering.py", "_run_pipeline", "master"),  # stateless
    ("services/project_jobs.py", "_execute_master", "master"),
    ("services/separate_jobs.py", "_execute", "stems"),
    ("api/splitter.py", "split_session", "stems"),
    ("api/project_stems.py", "split_project", "stems"),
    ("api/mix.py", "_run_mix", "mix"),
    ("services/mix_jobs.py", "_render_and_record", "mix"),
    ("services/project_jobs.py", "_execute_mix", "mix"),
    ("services/agent_jobs.py", "_execute", "mix"),  # the agent splits, mixes, masters
    ("api/batch.py", "_run_track_processing", "album"),
]


def _metered_kinds(path: str, func: str) -> list[str]:
    tree = ast.parse((SRC / path).read_text(encoding="utf-8"))
    kinds: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == func:
            for call in ast.walk(node):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "metered"
                    and call.args
                    and isinstance(call.args[0], ast.Constant)
                ):
                    kinds.append(call.args[0].value)
    return kinds


@pytest.mark.parametrize(("path", "func", "kind"), DSP_ENTRY_POINTS)
def test_each_dsp_entry_point_is_metered(path: str, func: str, kind: str) -> None:
    assert kind in _metered_kinds(path, func), f"{path}:{func} does not record a {kind} job"


def test_an_album_track_records_its_owner(bucket: dict[str, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(batch, "process_audio", lambda **_k: {"ok": True})
    session = SimpleNamespace(owner_id="u9", project_id="p9", original_path="in.wav", analysis=None)

    batch._run_track_processing(session, object(), Path("out.wav"))  # type: ignore[arg-type]

    entry = json.loads(next(iter(bucket.values())))
    assert (entry["kind"], entry["user_id"], entry["project_id"]) == ("album", "u9", "p9")


def test_automatic_prerenders_are_reported_apart(bucket: dict[str, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    """Review N3: the presets rendered on upload are masters nobody asked for."""
    _clock(monkeypatch, 0.0, 10.0, 0.0, 4.0)
    with usage_meter.metered("master", user_id="u1"):
        pass
    with usage_meter.metered("master", user_id="u1", auto=True):
        pass
    month = next(iter(bucket)).split("/")[1]

    [row] = usage_meter.monthly_report(month)["rows"]

    assert row == {"user_id": "u1", "kind": "master", "jobs": 2, "seconds": 14.0, "auto_jobs": 1, "auto_seconds": 4.0}


def test_the_upload_prerender_is_metered_as_automatic() -> None:
    tree = ast.parse((SRC / "api/mastering.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_prerender_single_preset")
    calls = [c for c in ast.walk(fn) if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "metered"]

    assert any(any(k.arg == "auto" and getattr(k.value, "value", None) is True for k in c.keywords) for c in calls)
