"""preview-30s P3 (S13): per-stage logs and metrics of the new flow.

"instrumentación básica de logs/métricas por etapa (tiempo de subida, análisis
IA, procesamiento 30s, render completo, descarga, errores por código/tipo)".
These tests pin:

* a stage leaves ONE JSON log line with its duration and outcome;
* an error is recorded (type, status code) and re-raised unchanged;
* a failure of the metrics never breaks the measured call;
* the aggregate is bounded and reports p50/p95;
* no file name, key, URL, token or email reaches the log;
* ``GET /api/admin/stage-metrics`` is admin only;
* a real ``GET /preview/original`` records a ``preview.slice`` stage.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi import HTTPException
from fastapi.testclient import TestClient

from audiomind.api import ab_review
from audiomind.api.auth import DEV_USER_ID, UserContext, get_user_context
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import SessionData
from audiomind.services import stage_metrics

_LOGGER = stage_metrics.logger.name
_SR = 8000


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    stage_metrics.reset()
    yield
    stage_metrics.reset()


def _clock(monkeypatch: pytest.MonkeyPatch, *ticks: float) -> None:
    values = iter(ticks)
    monkeypatch.setattr(stage_metrics, "perf_counter", lambda: next(values))


def _lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    found = []
    for record in caplog.records:
        if record.name != _LOGGER:
            continue
        message = record.getMessage()
        assert message.startswith("stage "), message
        found.append(json.loads(message[len("stage ") :]))
    return found


def _row(name: str) -> dict[str, Any]:
    return next(r for r in stage_metrics.snapshot()["stages"] if r["stage"] == name)


# ── one line per stage ───────────────────────────────────────────────────


def test_a_successful_stage_logs_one_line_with_its_duration(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)
    _clock(monkeypatch, 10.0, 10.25)

    with stage_metrics.stage("upload", size_bytes=1234) as timed:
        timed.label(session_id="sid-1")

    (line,) = _lines(caplog)
    assert line == {
        "event": "stage",
        "stage": "upload",
        "duration_ms": 250.0,
        "outcome": "ok",
        "error_type": None,
        "status_code": None,
        "session_id": "sid-1",
        "size_bytes": 1234,
    }
    row = _row("upload")
    assert (row["count"], row["errors"], row["p50_ms"]) == (1, 0, 250.0)


def test_an_http_exception_is_reraised_unchanged_with_its_status_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)
    original = HTTPException(status_code=422, detail="Track too long")

    with pytest.raises(HTTPException) as info:
        with stage_metrics.stage("master.render", session_id="sid-2", preset_id="fuego"):
            raise original

    assert info.value is original
    assert (info.value.status_code, info.value.detail) == (422, "Track too long")
    (line,) = _lines(caplog)
    assert line["outcome"] == "error"
    assert line["error_type"] == "HTTPException"
    assert line["status_code"] == 422
    assert line["preset_id"] == "fuego"
    row = _row("master.render")
    assert row["errors"] == 1
    assert row["by_status_code"] == {"422": 1}
    assert row["by_error_type"] == {"HTTPException": 1}


def test_an_http_exception_records_the_class_of_its_cause(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)

    with pytest.raises(HTTPException):
        with stage_metrics.stage("master.render"):
            try:
                raise MemoryError("dsp")
            except MemoryError as exc:
                raise HTTPException(status_code=500, detail="Processing failed") from exc

    (line,) = _lines(caplog)
    assert (line["status_code"], line["cause"]) == (500, "MemoryError")
    assert _row("master.render")["by_error_type"] == {"MemoryError": 1}


def test_a_generic_exception_is_reraised_and_recorded_with_its_type(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)
    original = ValueError("bad window")

    with pytest.raises(ValueError) as info:
        with stage_metrics.stage("preview.slice"):
            raise original

    assert info.value is original
    (line,) = _lines(caplog)
    assert (line["outcome"], line["error_type"], line["status_code"]) == (
        "error",
        "ValueError",
        None,
    )
    assert _row("preview.slice")["by_error_type"] == {"ValueError": 1}


def test_a_handled_failure_is_recorded_without_raising(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)

    with stage_metrics.stage("preview.warm", preset_id="vinilo") as timed:
        timed.fail(RuntimeError("render failed"))

    (line,) = _lines(caplog)
    assert (line["outcome"], line["error_type"]) == ("error", "RuntimeError")
    assert _row("preview.warm")["errors"] == 1


# ── metrics never change behaviour ───────────────────────────────────────


def test_a_metrics_failure_never_breaks_the_wrapped_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("metrics down")

    monkeypatch.setattr(stage_metrics, "_record", broken)

    with stage_metrics.stage("upload") as timed:
        timed.label(size_bytes=1)
        result = 42
    assert result == 42

    # The caller's own error still wins over the metrics error.
    with pytest.raises(KeyError):
        with stage_metrics.stage("upload"):
            raise KeyError("caller")


# ── the aggregate ────────────────────────────────────────────────────────


def test_the_aggregate_is_bounded_and_reports_p50_and_p95(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger=_LOGGER)  # skip 600 info lines
    total = stage_metrics.WINDOW + 100
    for ms in range(1, total + 1):
        stage_metrics._record("download.url", ms / 1000.0, None, {})

    row = _row("download.url")
    assert row["count"] == total
    assert row["samples"] == stage_metrics.WINDOW
    # The window keeps the last 500 samples: 101 ms .. 600 ms (nearest rank).
    assert row["p50_ms"] == 350.0
    assert row["p95_ms"] == 575.0


def test_error_keys_are_bounded(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.CRITICAL, logger=_LOGGER)
    extra = 8
    for i in range(stage_metrics._MAX_ERROR_KEYS + extra):
        error_class = type(f"Error{i}", (Exception,), {})
        stage_metrics._record("analysis", 0.01, error_class(), {})

    by_type = _row("analysis")["by_error_type"]
    assert len(by_type) == stage_metrics._MAX_ERROR_KEYS + 1
    assert by_type["other"] == extra


def test_the_report_lists_every_stage_in_flow_order() -> None:
    report = stage_metrics.snapshot()

    assert report["window"] == stage_metrics.WINDOW
    assert report["since"]
    assert [r["stage"] for r in report["stages"]] == list(stage_metrics.STAGES)
    assert all(r["count"] == 0 and r["p95_ms"] is None for r in report["stages"])


# ── nothing sensitive reaches the log ────────────────────────────────────


def test_no_forbidden_field_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)
    secrets = {
        "filename": "mi_tema_secreto.wav",
        "r2_key": "masters/scope-a/0b5c3d1e/master.wav",
        "url": "https://r2.example/master.wav?X-Amz-Signature=abc",
        "token": "Bearer eyJhbGciOi",
        "email": "owner@example.com",
    }

    with pytest.raises(HTTPException):
        with stage_metrics.stage("download.url", session_id="sid-3", **secrets):
            raise HTTPException(status_code=503, detail=secrets["url"])

    (record,) = [r for r in caplog.records if r.name == _LOGGER]
    message = record.getMessage()
    for value in secrets.values():
        assert value not in message
    (line,) = _lines(caplog)
    fixed = {"event", "stage", "duration_ms", "outcome", "error_type", "status_code"}
    assert set(line) <= fixed | stage_metrics.ALLOWED_LABELS | {"cause"}


# ── the admin report ─────────────────────────────────────────────────────


def test_the_stage_report_is_admin_only() -> None:
    client = TestClient(app)
    with stage_metrics.stage("upload"):
        pass

    assert client.get("/api/admin/stage-metrics").status_code == 401
    app.dependency_overrides[get_user_context] = lambda: UserContext(user_id="u1", token="t")
    try:
        app.dependency_overrides[ab_review.caller_is_admin] = lambda: False
        assert client.get("/api/admin/stage-metrics").status_code == 403
        app.dependency_overrides[ab_review.caller_is_admin] = lambda: True
        ok = client.get("/api/admin/stage-metrics")
    finally:
        app.dependency_overrides.pop(get_user_context, None)
        app.dependency_overrides.pop(ab_review.caller_is_admin, None)

    assert ok.status_code == 200
    stages = {r["stage"]: r for r in ok.json()["stages"]}
    assert stages["upload"]["count"] == 1
    assert set(stage_metrics.STAGES) <= set(stages)


# ── a real route ─────────────────────────────────────────────────────────


@pytest.fixture
def preview_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    sessions.clear()
    monkeypatch.setattr(settings, "preview_30s", True)
    yield
    sessions.clear()


def test_the_original_preview_records_a_preview_slice_stage(
    tmp_path: Path, preview_on: None, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)
    sid = str(uuid.uuid4())
    original = tmp_path / f"{sid}_input.wav"
    sf.write(str(original), np.linspace(0.0, 0.5, _SR * 40), _SR, subtype="FLOAT")
    sessions[sid] = SessionData(
        session_id=sid,
        owner_id=DEV_USER_ID,
        original_path=str(original.resolve()),
        original_filename="mi_tema.wav",
    )
    client = TestClient(app, headers={"Authorization": "Bearer test-owner"})

    res = client.get(f"/api/session/{sid}/preview/original?start=5")

    assert res.status_code == 200
    (line,) = [entry for entry in _lines(caplog) if entry["stage"] == "preview.slice"]
    assert line["outcome"] == "ok"
    assert line["session_id"] == sid
    assert line["audio_type"] == "original"
    assert line["size_bytes"] == len(res.content)
    assert "mi_tema" not in json.dumps(line)
    assert _row("preview.slice")["count"] == 1
