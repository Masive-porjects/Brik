"""Contract-level tests for coordinated scratch cleanup (P0-3.4.10).

Five defects were confirmed by the read-only audit (P0-3.4.9) and closed here:

1. ``ScratchManager.job()`` is a ``@contextmanager``; a consumer that kept the
   manager as an object never entered the scope, so ``mark_persisted()`` and
   the exit-time cleanup never ran. Tested structurally over ``src/``.
2. ``ScratchManager`` exposes no ``get_execution``. The coordinator now takes
   the execution object it is handed and protects when nothing resolves.
3. ``evaluate_and_clean`` raised on an unusable manager, which turned a
   persisted production into a visible failure.
4. ``build_change_report`` shipped ``str(exc)`` (paths, decoder internals) to
   the client.
5. ``jobs.submit_master_job`` printed signed URLs and tracebacks to stdout.

The tests never touch R2, Supabase, Demucs or the DSP engine: they use the
real ``ScratchManager`` over ``tmp_path`` and monkeypatch the one collaborator
under test.
"""

from __future__ import annotations

import ast
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from job_store_fakes import ConfirmedWriteJobStore

import audiomind.api.jobs as jobs_mod
from audiomind.analysis import change_report as change_report_mod
from audiomind.api.errors import public_error_detail
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import ChangeReport
from audiomind.processing import agentic_loop as al
from audiomind.services import agent_jobs
from audiomind.services.local_cleanup import (
    LocalCleanupCoordinator,
    evaluate_and_clean,
)
from audiomind.services.scratch import ScratchManager

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "audiomind"

#: What an exception may carry and the client must never read.
_SECRET = (
    "https://acct.r2.cloudflarestorage.com/private-bucket/"
    "inputs/x.wav?X-Amz-Signature=deadbeef"
)

# Mastering mutations are authenticated after Phase 1; this module tests scratch
# cleanup, not guest policy, so it carries a verified dev identity.
client = TestClient(app, headers={"Authorization": "Bearer phase1-test"})


# ══ Fixtures ═════════════════════════════════════════════════════════════════


@pytest.fixture
def manager(tmp_path: Path) -> ScratchManager:
    """A real manager whose root is outside the checkout and outside uploads."""
    return ScratchManager(
        root=tmp_path / "scratch",
        quota_bytes=8 * 1024 * 1024,
        reservation_bytes=1024 * 1024,
        repository_root=tmp_path / "repo",
    )


def _set_owner_state(execution: Any, state: str, **extra: Any) -> None:
    """Rewrite the on-disk owner record the gates actually read."""
    owner_path = Path(execution.path) / ".scratch-owner.json"
    owner = json.loads(owner_path.read_text(encoding="utf-8"))
    owner["state"] = state
    owner.update(extra)
    owner_path.write_text(json.dumps(owner), encoding="utf-8")


# ══ 1. The real contract ═════════════════════════════════════════════════════


class TestRealContract:
    def test_the_manager_exposes_no_get_execution(self):
        """Defect 2: the audit found ``get_execution`` never existed."""
        assert not hasattr(ScratchManager, "get_execution")
        assert not hasattr(ScratchManager.from_settings, "get_execution")

    def test_job_is_a_context_manager_yielding_the_execution(self, manager):
        with manager.job("contract") as execution:
            assert isinstance(execution.path, Path)
            assert execution.manager is manager
            assert callable(execution.mark_persisted)
            assert execution.cleanup_authorized is False

    def test_every_job_call_in_src_is_a_with_statement(self):
        """Defect 1: a ``job()`` kept as an object never enters the scope."""
        offenders: list[str] = []
        for module in SRC_ROOT.rglob("*.py"):
            tree = ast.parse(module.read_text(encoding="utf-8"))
            allowed = {
                id(item.context_expr)
                for node in ast.walk(tree)
                if isinstance(node, ast.With)
                for item in node.items
            }
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "job"
                    and id(node) not in allowed
                ):
                    offenders.append(
                        f"{module.relative_to(SRC_ROOT)}:{node.lineno}"
                    )
        assert offenders == [], (
            "ScratchManager.job() must always be used as a context manager: "
            + ", ".join(offenders)
        )

    def test_no_consumer_resolves_an_execution_by_id(self):
        """The fallback may exist inside the coordinator; consumers must not."""
        offenders: list[str] = []
        for module in SRC_ROOT.rglob("*.py"):
            if module.name == "local_cleanup.py":
                continue
            tree = ast.parse(module.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == "get_execution":
                    offenders.append(
                        f"{module.relative_to(SRC_ROOT)}:{node.lineno}"
                    )
                elif isinstance(node, ast.Name) and node.id == "get_execution":
                    offenders.append(
                        f"{module.relative_to(SRC_ROOT)}:{node.lineno}"
                    )
        assert offenders == []


# ══ 2. evaluate_and_clean uses the object it is handed ══════════════════════


class TestEvaluateAndClean:
    def test_while_the_execution_is_active_the_copy_is_protected(
        self, manager: ScratchManager, tmp_path: Path
    ):
        """Gate 6 reads the live owner state: ``active`` is not terminal."""
        with manager.job("active") as execution:
            local = execution.path / "copy.wav"
            local.write_bytes(b"RIFF")
            execution.mark_persisted()

            result = evaluate_and_clean(
                execution.manager, local, execution=execution
            )

            assert result["authorized"] is False
            assert result["action"] == "protected"
            assert result["protect_reason"]
            assert local.is_file()

        # The context manager owns the real delete on exit.
        assert not execution.path.exists()

    def test_an_authorized_terminal_execution_is_cleaned(
        self, manager: ScratchManager
    ):
        with manager.job("terminal") as execution:
            local = execution.path / "copy.wav"
            local.write_bytes(b"RIFF")
            execution.mark_persisted()
            # A finished job's owner record is terminal.
            _set_owner_state(execution, "cleanup_deferred")

            # Removal is directory-wide, so the evaluated path is the
            # execution directory itself.
            result = evaluate_and_clean(
                execution.manager, execution.path, execution=execution
            )

            assert result["authorized"] is True
            assert result["action"] == "cleaned"
            assert not execution.path.exists()

    def test_evaluating_one_file_never_removes_the_whole_directory(
        self, manager: ScratchManager
    ):
        """Block 3: the removal scope must equal the evaluated scope."""
        with manager.job("narrow") as execution:
            local = execution.path / "copy.wav"
            local.write_bytes(b"RIFF")
            sibling = execution.path / "unevaluated.wav"
            sibling.write_bytes(b"RIFF")
            execution.mark_persisted()
            _set_owner_state(execution, "cleanup_deferred")

            result = evaluate_and_clean(
                execution.manager, local, execution=execution
            )

            assert result["authorized"] is False
            assert result["action"] == "protected"
            assert local.is_file()
            assert sibling.is_file()

    def test_a_finished_execution_is_never_cleaned_by_the_coordinator(
        self, manager: ScratchManager
    ):
        """Once job() released the lease, consumers are unknown → protect."""
        with manager.job("finished") as execution:
            (execution.path / "result.wav").write_bytes(b"RIFF")
            # No persistence asserted: job() preserves the directory on exit.

        execution.mark_persisted()
        _set_owner_state(execution, "cleanup_deferred")
        result = evaluate_and_clean(
            execution.manager, execution.path, execution=execution
        )

        assert result["authorized"] is False
        assert "consumidores" in (result["protect_reason"] or "").lower()
        assert (execution.path / "result.wav").is_file()

    def test_a_failing_removal_is_deferred_and_never_raises(
        self, manager: ScratchManager, monkeypatch: pytest.MonkeyPatch
    ):
        """Defect 3: a cleanup failure must not fail a persisted result."""

        def exploding_removal(execution: Any) -> bool:
            raise RuntimeError(_SECRET)

        monkeypatch.setattr(manager, "_remove_owned_directory", exploding_removal)

        with manager.job("deferred") as execution:
            local = execution.path / "copy.wav"
            local.write_bytes(b"RIFF")
            execution.mark_persisted()
            _set_owner_state(execution, "cleanup_deferred")

            result = evaluate_and_clean(
                execution.manager, execution.path, execution=execution
            )

            assert result["authorized"] is True
            assert result["action"] == "cleanup_deferred"
            assert "path_removed" not in result["details"]
            assert execution.path.is_dir()

    def test_no_resolvable_execution_protects_instead_of_raising(
        self, manager: ScratchManager, tmp_path: Path
    ):
        local = manager.root / "orphan.wav"
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(b"RIFF")

        result = evaluate_and_clean(manager, local, execution_id="missing")

        assert result["authorized"] is False
        assert result["action"] == "protected"
        assert local.is_file()

    def test_an_unusable_manager_protects_instead_of_raising(self, tmp_path: Path):
        """Defect 3: ``evaluate_and_clean(None, ...)`` must not explode."""
        local = tmp_path / "copy.wav"
        local.write_bytes(b"RIFF")

        result = evaluate_and_clean(None, local)

        assert result["authorized"] is False
        assert result["action"] == "protected"
        assert local.is_file()

    def test_a_broken_ownership_check_protects_instead_of_raising(
        self, tmp_path: Path
    ):
        class BrokenManager:
            root = tmp_path

            def _has_ownership(self, execution: Any) -> bool:
                raise RuntimeError(_SECRET)

        local = tmp_path / "job-x" / "copy.wav"
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(b"RIFF")
        execution = type("Execution", (), {"path": local.parent})()

        result = evaluate_and_clean(
            BrokenManager(), local, execution=execution
        )

        assert result["authorized"] is False
        assert local.is_file()

    @pytest.mark.parametrize("state", ["UNKNOWN", "ERROR", "unknown", "error"])
    def test_unknown_and_error_states_never_authorize(
        self, manager: ScratchManager, state: str
    ):
        with manager.job(f"fail-close-{state}") as execution:
            local = execution.path / "copy.wav"
            local.write_bytes(b"RIFF")
            execution.mark_persisted()
            _set_owner_state(execution, state)

            evaluation = LocalCleanupCoordinator(
                execution.manager
            ).evaluate_cleanup(local, execution=execution)

            assert evaluation.authorized is False
            assert evaluation.protect_reason
            assert local.is_file()


# ══ 3. Persisted production is never a cleanup target ══════════════════════


class TestPersistedAssets:
    def test_an_upload_outside_scratch_is_protected(
        self, manager: ScratchManager, tmp_path: Path
    ):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        original = uploads / "client-original.wav"
        original.write_bytes(b"RIFF")

        result = evaluate_and_clean(manager, original)

        assert result["authorized"] is False
        assert original.is_file()

    def test_a_master_outside_scratch_is_protected(
        self, manager: ScratchManager, tmp_path: Path
    ):
        outputs = tmp_path / "outputs"
        outputs.mkdir()
        master = outputs / "master.wav"
        master.write_bytes(b"RIFF")

        result = evaluate_and_clean(manager, master)

        assert result["authorized"] is False
        assert master.is_file()

    def test_a_path_that_only_shares_the_prefix_is_protected(
        self, manager: ScratchManager, tmp_path: Path
    ):
        """``startswith`` would accept ``scratch-evil``; components must not."""
        sibling = tmp_path / "scratch-evil"
        sibling.mkdir()
        local = sibling / "copy.wav"
        local.write_bytes(b"RIFF")

        result = evaluate_and_clean(manager, local)

        assert result["authorized"] is False
        assert local.is_file()


# ══ 4. ChangeReport carries no exception text ══════════════════════════════


class TestChangeReportSanitization:
    def test_a_measurement_failure_reports_a_stable_message(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
    ):
        before = tmp_path / "before.wav"
        after = tmp_path / "after.wav"
        before.write_bytes(b"RIFF")
        after.write_bytes(b"RIFF")

        def exploding_measure(path: Path) -> tuple[list[float], float, float]:
            raise RuntimeError(_SECRET)

        monkeypatch.setattr(change_report_mod, "_measure_file", exploding_measure)

        with caplog.at_level(
            logging.WARNING, logger="audiomind.analysis.change_report"
        ):
            report = change_report_mod.build_change_report(
                input_path=before, output_path=after
            )

        assert isinstance(report, ChangeReport)
        assert report.status == "error"
        assert report.message == "The change report could not be measured"
        assert _SECRET not in (report.message or "")
        assert _SECRET not in report.model_dump_json()
        diagnostics = [record for record in caplog.records if record.exc_info]
        assert diagnostics, "the operator needs the traceback"
        assert _SECRET in str(diagnostics[0].exc_info[1])

    def test_the_module_never_interpolates_the_exception(self):
        tree = ast.parse(
            (SRC_ROOT / "analysis" / "change_report.py").read_text(
                encoding="utf-8"
            )
        )
        offenders = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"str", "repr", "format"}
            and any(
                isinstance(arg, ast.Name) and arg.id == "exc"
                for arg in node.args
            )
        ]
        assert offenders == []


# ══ 5. Master job logs instead of printing ══════════════════════════════════


class TestMasterJobLogging:
    def test_a_failure_logs_the_traceback_and_prints_nothing(
        self, monkeypatch: pytest.MonkeyPatch, caplog, capsys
    ):
        def exploding_execute(payload: Any, job_id: str, **_kwargs: Any) -> Any:
            raise RuntimeError(_SECRET)

        # RB-6: the sync endpoint now requires a confirmed Job Store record
        # before it dispatches. Give it one so the exploding execute is reached.
        monkeypatch.setattr(jobs_mod, "get_job_store", ConfirmedWriteJobStore)
        # The secret is a sentinel URL, not a storage reference; SSRF policy is
        # covered separately.
        monkeypatch.setattr(jobs_mod, "validate_safe_url", lambda _url: None)
        monkeypatch.setattr(jobs_mod, "execute_master_job", exploding_execute)
        monkeypatch.setattr(settings, "license_key", "")

        with caplog.at_level(logging.ERROR, logger="audiomind.api.jobs"):
            response = client.post(
                "/api/jobs/master",
                json={
                    "track_id": "track-1",
                    "input_audio_url": _SECRET,
                },
            )

        assert response.status_code == 500
        assert response.json()["detail"] == public_error_detail()
        assert _SECRET not in response.text

        diagnostics = [record for record in caplog.records if record.exc_info]
        assert diagnostics, "the operator needs the traceback in the log"
        assert _SECRET in str(diagnostics[0].exc_info[1])

        stdout = capsys.readouterr().out
        assert _SECRET not in stdout
        assert "Traceback" not in stdout

    def test_the_module_does_not_print(self):
        tree = ast.parse(
            (SRC_ROOT / "api" / "jobs.py").read_text(encoding="utf-8")
        )
        prints = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "print"
        ]
        traceback_imports = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            and any(alias.name == "traceback" for alias in node.names)
        ]
        traceback_calls = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "traceback"
        ]
        assert prints == []
        assert traceback_imports == []
        assert traceback_calls == []


# ══ 6. A cleanup failure never fails a durable upload ═════════════════════


class TestUploadCleanupIsBestEffort:
    def test_the_upload_still_answers_200_when_cleanup_explodes(
        self, monkeypatch: pytest.MonkeyPatch, stub_r2_upload, caplog, tmp_path
    ):
        """Defect 3 at the HTTP boundary: the original is already durable."""
        import io

        import numpy as np
        import soundfile as sf

        import audiomind.analysis.analyzer as analyzer_mod
        import audiomind.api.upload as upload_mod
        from audiomind.models.audio import SessionData

        monkeypatch.setattr(settings, "license_key", "")
        monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
        monkeypatch.setattr(analyzer_mod, "analyze_audio", lambda _p: None)

        def exploding_cleanup(*args: Any, **kwargs: Any) -> dict[str, Any]:
            raise RuntimeError(_SECRET)

        monkeypatch.setattr(upload_mod.local_cleanup, "evaluate_and_clean", exploding_cleanup)

        buffer = io.BytesIO()
        sf.write(
            buffer,
            np.zeros(4410, dtype=np.float32),
            44100,
            subtype="PCM_16",
            format="WAV",
        )

        with caplog.at_level(logging.WARNING, logger="audiomind.api.upload"):
            response = client.post(
                "/api/upload",
                files={"file": ("track.wav", buffer.getvalue(), "audio/wav")},
            )

        assert response.status_code == 200
        body = response.json()
        session_id = body["session_id"]
        assert _SECRET not in response.text
        assert stub_r2_upload, "the original must still reach durable storage"
        session = upload_mod.sessions[session_id]
        assert isinstance(session, SessionData)
        assert Path(session.original_path).is_file()
        assert "UPLOAD_LOCAL_CLEANUP_DEFERRED" in caplog.text


# ══ 7. Public payloads carry no absolute locations ═════════════════════════

_LOCATION_KEYS = {
    "source_path",
    "master_path",
    "active_master_path",
    "stems_dir",
    "input_path",
    "mix_path",
    "file_path",
}


def _location_free(payload: dict[str, Any]) -> bool:
    return not (_LOCATION_KEYS & set(payload))


class TestPublicPayloads:
    def test_agent_result_strips_every_location_key(self):
        state = al.AgentState(session_id="t", input_path=Path("/tmp/original.wav"))
        state.tool_log = [
            al.ToolResult(
                ok=True,
                tool="send_to_master",
                detail="listo",
                payload={
                    "source_path": "/tmp/original.wav",
                    "master_path": "/tmp/master.wav",
                    "active_master_path": "/tmp/master.wav",
                    "integrated_lufs": -14.0,
                },
            ),
            al.ToolResult(
                ok=True,
                tool="trigger_stem_separation",
                detail="listo",
                payload={
                    "stems": ["vocals.wav"],
                    "stems_dir": "/tmp/stems",
                    "seconds": 1.0,
                },
            ),
        ]

        result = agent_jobs.build_agent_result(state, {"mix": None, "master": None})

        for entry in result["tools_executed"]:
            assert _location_free(entry["payload"]), entry
        # Functional data survives the projection.
        assert result["tools_executed"][0]["payload"]["integrated_lufs"] == -14.0
        assert result["tools_executed"][1]["payload"]["stems"] == ["vocals.wav"]

    def test_analyze_result_strips_every_location_key(self):
        state = al.AgentState(session_id="t", input_path=Path("/tmp/original.wav"))
        state.tool_log = [
            al.ToolResult(
                ok=True,
                tool="analyze_original_audio",
                detail="",
                payload={"input_path": "/tmp/original.wav", "integrated_lufs": -9.5},
            )
        ]

        result = agent_jobs.build_analyze_result(state, {"mix": None, "master": None})

        assert _location_free(result["tools_executed"][0]["payload"])
        assert (
            result["tools_executed"][0]["payload"]["integrated_lufs"] == -9.5
        )
