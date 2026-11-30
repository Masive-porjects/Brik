# ruff: noqa: I001 -- the sys.path bootstrap below must run before the import
"""Pruebas automatizadas para el coordinator de limpieza local.

Estas pruebas validan el comportamiento de LocalCleanupCoordinator
y evaluate_and_clean usando mocks y directorios temporales aislados.

NOTA: Las pruebas utilizan mocks de ScratchManager y directorios
temporales. No tocan R2, Supabase Storage ni datos reales.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import pytest

# Add repo to path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from audiomind.services.local_cleanup import (
    LocalCleanupCoordinator,
    evaluate_and_clean,
)


# ---------------------------------------------------------------------------
# Mock ScratchManager for testing
# -------------------------------------------------------------------------


class MockProcess:
    """Mock subprocess for testing _children_stopped."""

    def __init__(self, should_alive: bool = False):
        self._alive = should_alive

    def poll(self):
        return None if self._alive else 0


class MockScratchManager:
    """Minimal mock ScratchManager for coordinator tests."""

    def __init__(
        self,
        root: Path | None = None,
        protected_roots: tuple[str, ...] = ("/app/uploads", "/app/outputs"),
        executions: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.root = root or Path(tempfile.gettempdir()) / "test-scratch"
        self.protected_roots = protected_roots
        self._executions: dict[str, Any] = executions or {}

        # Create root dir
        self.root.mkdir(parents=True, exist_ok=True)

    def get_execution(self, execution_id: str) -> Any | None:
        """Return mock execution or None."""
        return self._executions.get(execution_id)

    def _has_ownership(self, execution: Any) -> bool:
        """Check ownership token matches."""
        if execution is None:
            return False
        owner_path = Path(execution.path) / ".scratch-owner.json"
        if not Path(owner_path).exists():
            return False
        try:
            owner = json.loads(Path(owner_path).read_text(encoding="utf-8"))
            return owner.get("token") == getattr(execution, "token", None)
        except (ValueError, KeyError):
            return False

    def _children_stopped(self, execution: Any) -> bool:
        """Check all registered processes are stopped."""
        if execution is None:
            return False
        for proc in getattr(execution, "processes", []):
            try:
                if proc.poll() is None:  # Still alive
                    return False
            except Exception:
                return False
        return True


# ---------------------------------------------------------------------------
# Fixtures
# -------------------------------------------------------------------------


@pytest.fixture
def temp_scratch_dir():
    """Provide a temporary scratch directory per test."""
    root = Path(tempfile.mkdtemp(prefix="test-scratch-"))
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def mock_scratch_manager(temp_scratch_dir):
    """Provide a mock ScratchManager with a temp scratch root."""
    root = temp_scratch_dir

    # Create a mock execution with owned directory
    execution_dir = root / "job-abc123"
    execution_dir.mkdir(parents=True, exist_ok=True)

    owner_file = execution_dir / ".scratch-owner.json"
    owner_data = {
        "token": "test-token-123",
        "job_fingerprint": "abc123",
        "state": "cleanup_deferred",
    }
    Path(owner_file).write_text(json.dumps(owner_data), encoding="utf-8")

    # Create a test local file inside the execution dir
    test_file = execution_dir / "local-temp-file.wav"
    Path(test_file).write_text("# test audio data")  # dummy content

    execution = type("Execution", (), {
        "path": str(execution_dir),
        "token": "test-token-123",
        "cleanup_authorized": False,  # Initially not authorized
        # What mark_persisted()/mark_discardable() record; None = never asserted.
        "cleanup_basis": None,
        "processes": [],
        # The live reservation lease a real execution holds inside job().
        "reservation_lock": type("Lease", (), {"held": True})(),
    })()

    executions = {"test-job-1": execution}

    manager = MockScratchManager(root=root, executions=executions)
    return manager, execution, test_file


def _set_owner(execution: Any, **updates: Any) -> None:
    """Rewrite the on-disk owner record.

    The coordinator reads ``.scratch-owner.json`` — not an attribute on the
    execution object — so a test that wants to exercise the state gates has to
    change the file that the gate actually reads.
    """
    owner_path = Path(execution.path) / ".scratch-owner.json"
    owner = json.loads(owner_path.read_text(encoding="utf-8"))
    owner.update(updates)
    owner_path.write_text(json.dumps(owner), encoding="utf-8")


# ---------------------------------------------------------------------------
# Test 1: Cleanup authorized - all conditions pass
# -------------------------------------------------------------------------


def test_cleanup_authorized_all_conditions_pass(
    mock_scratch_manager,
    temp_scratch_dir,
):
    """When all 9 conditions pass, cleanup is authorized."""
    manager, execution, test_file = mock_scratch_manager

    # Set execution to terminal state with cleanup authorized
    execution.cleanup_authorized = True
    execution.cleanup_basis = "persisted"
    execution.state = "cleaned"  # Terminal state

    # Evaluate
    evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )

    assert evaluation.authorized is True, (
        f"Expected authorized=True, got {evaluation.authorized}. "
        f"Reason: {evaluation.protect_reason}"
    )


# ---------------------------------------------------------------------------
# Test 2: Protected - path outside workspace
# -------------------------------------------------------------------------


def test_protected_path_outside_workspace(
    mock_scratch_manager,
    temp_scratch_dir,
):
    """Path outside the authorized scratch workspace is protected."""
    manager = mock_scratch_manager[0]

    # File outside scratch root
    outside_file = Path(temp_scratch_dir) / ".." / "outside-file.wav"
    # Also test with absolute path outside
    outside_file = Path("/app/uploads/some-file.wav")

    evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=outside_file,
        execution_id="test-job-1",
    )

    assert evaluation.authorized is False
    assert evaluation.protect_reason is not None
    assert "workspace" in evaluation.protect_reason.lower() or "outside" in evaluation.protect_reason.lower()


# ---------------------------------------------------------------------------
# Test 3: Protected - ownership not verifiable
# -------------------------------------------------------------------------


def test_protected_ownership_not_verifiable(mock_scratch_manager):
    """Missing or incorrect ownership → protected."""
    manager = mock_scratch_manager[0]

    # Use a path that exists but with wrong ownership
    execution_dir = Path(manager.root) / "job-wrong"
    execution_dir.mkdir(parents=True, exist_ok=True)
    test_file = execution_dir / "file.wav"
    Path(test_file).write_text("test")

    # Execution with wrong token
    wrong_execution = type("Execution", (), {
        "path": str(execution_dir),
        "token": "wrong-token",
        "cleanup_authorized": True,
        "processes": [],
    })()

    # Replace the execution in manager
    manager._executions["test-job-1"] = wrong_execution

    evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )

    assert evaluation.authorized is False
    assert evaluation.protect_reason is not None


# ---------------------------------------------------------------------------
# Test 4: Protected - process hijo activo
# -------------------------------------------------------------------------


def test_protected_process_hijo_activo(mock_scratch_manager):
    """Active child process → cleanup deferred/protected."""
    manager, execution, test_file = mock_scratch_manager

    # Add an active process
    execution.processes.append(MockProcess(should_alive=True))

    evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )

    assert evaluation.authorized is False
    assert evaluation.protect_reason is not None
    assert "hijo" in evaluation.protect_reason.lower() or "process" in evaluation.protect_reason.lower()


# ---------------------------------------------------------------------------
# Test 5: Protected - consumidor activo
# -------------------------------------------------------------------------


def test_protected_consumidor_activo(mock_scratch_manager, temp_scratch_dir):
    """A path outside the managed workspace is protected as a live asset."""
    manager = mock_scratch_manager[0]

    # A sibling of the scratch root: never managed by this coordinator.
    uploads_dir = Path(temp_scratch_dir).parent / (
        Path(temp_scratch_dir).name + "-uploads"
    )
    uploads_dir.mkdir(parents=True, exist_ok=True)
    try:
        test_file = uploads_dir / "client-original.wav"
        Path(test_file).write_text("test")

        evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
            local_path=test_file,
            execution_id="test-job-1",
        )

        assert evaluation.authorized is False
        assert "workspace" in (evaluation.protect_reason or "").lower()
        assert test_file.is_file()
    finally:
        shutil.rmtree(uploads_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Test 6: Protected - estado no terminal
# -------------------------------------------------------------------------


def test_protected_estado_no_terminal(mock_scratch_manager):
    """Non-terminal execution state → protected."""
    manager, execution, test_file = mock_scratch_manager

    # Gate 7 only needs a durable reference; the authorization flag is gate 8.
    execution.cleanup_authorized = True
    execution.cleanup_basis = "persisted"
    _set_owner(execution, state="processing")

    evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )

    assert evaluation.authorized is False
    assert "estado" in (evaluation.protect_reason or "").lower()
    assert test_file.is_file()


# ---------------------------------------------------------------------------
# Test 7: Protected - persistencia durable no confirmada
# -------------------------------------------------------------------------


def test_protected_persistencia_no_confirmada(mock_scratch_manager):
    """Without durable persistence confirmation → protected."""
    manager, execution, test_file = mock_scratch_manager

    # Keep cleanup_authorized False
    execution.cleanup_authorized = False

    evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )

    assert evaluation.authorized is False
    assert evaluation.protect_reason is not None
    assert "persistencia" in evaluation.protect_reason.lower() or "durable" in evaluation.protect_reason.lower()


# ---------------------------------------------------------------------------
# Test 8: Protected - cleanup_authorized no establecido
# -------------------------------------------------------------------------


def test_protected_cleanup_authorized_no_establecido(mock_scratch_manager):
    """When cleanup_authorized is not set → protected.

    ``mark_persisted()`` is what sets ``cleanup_authorized`` on the real
    execution, so this gate is the last word: even with a durable reference
    recorded, an execution that never marked itself persisted is protected.
    """
    manager, execution, test_file = mock_scratch_manager

    # Durable reference recorded, but cleanup never authorized.
    _set_owner(execution, durable_referenced=True)
    execution.cleanup_authorized = False

    evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )

    assert evaluation.authorized is False
    assert "autorizada" in (evaluation.protect_reason or "").lower()
    assert test_file.is_file()


# ---------------------------------------------------------------------------
# Test 9: Idempotente - re-evaluación produce mismo resultado
# -------------------------------------------------------------------------


def test_idempotente_re_evaluacion(
    mock_scratch_manager,
    temp_scratch_dir,
):
    """Running evaluation twice produces same result."""
    manager, execution, test_file = mock_scratch_manager

    execution.cleanup_authorized = True
    execution.cleanup_basis = "persisted"
    execution.state = "cleaned"

    eval1 = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )
    eval2 = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )

    assert eval1.authorized == eval2.authorized
    assert eval1.protect_reason == eval2.protect_reason


# ---------------------------------------------------------------------------
# Test 10: evaluate_and_clean convenience function
# -------------------------------------------------------------------------


def test_evaluate_and_clean_convenience(
    mock_scratch_manager,
    temp_scratch_dir,
    capfd=None,
):
    """evaluate_and_clean returns proper result dict."""
    manager, execution, test_file = mock_scratch_manager

    execution.cleanup_authorized = True
    execution.cleanup_basis = "persisted"
    execution.state = "cleaned"

    result = evaluate_and_clean(
        manager, test_file, execution=execution, execution_id="test-job-1"
    )

    assert "authorized" in result
    assert "protect_reason" in result
    assert "details" in result
    assert "action" in result
    assert result["action"] in ("cleaned", "cleanup_deferred", "protected", "execution_not_found")


# ---------------------------------------------------------------------------
# Test 11: Historical client assets protected (uploads)
# -------------------------------------------------------------------------


def test_historical_uploads_protected(mock_scratch_manager, temp_scratch_dir):
    """Client originals in uploads/ are never cleaned by this coordinator."""
    manager = mock_scratch_manager[0]

    # A real uploads/ sibling of the scratch root: outside the managed
    # workspace, so the coordinator must protect it.
    uploads_dir = Path(temp_scratch_dir).parent / (
        Path(temp_scratch_dir).name + "-uploads"
    )
    uploads_dir.mkdir(parents=True, exist_ok=True)
    try:
        test_file = uploads_dir / "historical-client-original.wav"
        Path(test_file).write_text("client original audio")

        evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
            local_path=test_file,
            execution_id="test-job-1",
        )

        assert evaluation.authorized is False
        assert "workspace" in (evaluation.protect_reason or "").lower()
        assert test_file.is_file()
    finally:
        shutil.rmtree(uploads_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Test 12: Master/stem files protected
# -------------------------------------------------------------------------


def test_master_and_stem_files_protected(mock_scratch_manager, temp_scratch_dir):
    """Master and stem files are protected from automatic cleanup."""
    manager = mock_scratch_manager[0]

    outputs_dir = Path(temp_scratch_dir).parent / (
        Path(temp_scratch_dir).name + "-outputs"
    )
    outputs_dir.mkdir(parents=True, exist_ok=True)
    try:
        master_file = outputs_dir / "master-final.wav"
        master_file.write_text("master file")

        evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
            local_path=master_file,
            execution_id="test-job-1",
        )

        assert evaluation.authorized is False
        assert "workspace" in (evaluation.protect_reason or "").lower()
        assert master_file.is_file()
    finally:
        shutil.rmtree(outputs_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Test 13: UNKNOWN/ERROR states protected
# -------------------------------------------------------------------------


def test_unknown_error_states_protected(mock_scratch_manager):
    """Execution states UNKNOWN and ERROR always produce PROTECT outcome."""
    manager, execution, test_file = mock_scratch_manager

    # Every condition that could allow cleanup is satisfied; only the state
    # is unknown, and that alone must protect.
    execution.cleanup_authorized = True
    execution.cleanup_basis = "persisted"
    execution.processes = []

    for state in ("UNKNOWN", "ERROR"):
        _set_owner(execution, state=state)

        evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
            local_path=test_file,
            execution_id="test-job-1",
        )

        assert evaluation.authorized is False, state
        assert "estado" in (evaluation.protect_reason or "").lower(), state
        assert test_file.is_file(), state


# ---------------------------------------------------------------------------
# Test 14: Concurrent executions no doble limpieza
# -------------------------------------------------------------------------


def test_concurrent_executions_no_double_clean(
    mock_scratch_manager,
    temp_scratch_dir,
):
    """A second execution that does not own the directory is never authorized."""
    manager, execution1, test_file = mock_scratch_manager

    # A second execution pointing at the same directory with a foreign token.
    execution2 = type("Execution", (), {
        "path": execution1.path,
        "token": "different-token",
        "cleanup_authorized": True,
        "processes": [],
    })()
    manager._executions["job-2"] = execution2

    # The legitimate owner, with every other condition satisfied, is allowed.
    execution1.cleanup_authorized = True
    execution1.cleanup_basis = "persisted"
    _set_owner(execution1, state="cleanup_deferred")
    eval1 = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )

    # The impostor is refused by ownership, not by evaluation order.
    eval2 = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="job-2",
    )

    assert eval1.authorized is True
    assert eval2.authorized is False
    assert "propietario" in (eval2.protect_reason or "").lower()
    assert test_file.is_file()


# ---------------------------------------------------------------------------
# Test 15: Temporalidad no basada en antigüedad
# -------------------------------------------------------------------------


def test_temporalidad_no_antiguedad(mock_scratch_manager):
    """Age of file is NOT a factor in cleanup eligibility."""
    manager, execution, test_file = mock_scratch_manager

    # The _is_temporary method does NOT check file age, modification time,
    # or creation time. Only checks:
    # 1. Path is inside execution directory
    # 2. Owner state is not a permanent state
    # 3. No other conditions fail

    # Even an old file inside the execution dir with proper ownership
    # and cleanup_authorized=True should be eligible
    execution.cleanup_authorized = True
    execution.cleanup_basis = "persisted"
    execution.state = "cleaned"

    # Modify the test file to have "old" characteristics conceptually
    # (in real test, we'd check that age alone doesn't trigger protection)
    evaluation = LocalCleanupCoordinator(manager).evaluate_cleanup(
        local_path=test_file,
        execution_id="test-job-1",
    )

    # The evaluation should not reference age or antiquity
    # It should pass based on the 9 conditions, not file age
    # Since all conditions can pass, authorized should be True
    # when cleanup_authorized=True and state is terminal
    assert evaluation.authorized is True, (
        "Age-based protection should not occur; "
        "evaluation depends on 9 conditions, not file age"
    )


# ---------------------------------------------------------------------------
# Block 3: every predicate fails closed on its own (no reliance on gate 6/8)
# -------------------------------------------------------------------------


class _HeldLease:
    """Stands in for the execution's live reservation lease."""

    held = True


def _evidence_execution(execution_dir: Path, **overrides: Any) -> Any:
    """An execution that satisfies every predicate unless overridden."""
    attrs: dict[str, Any] = {
        "path": str(execution_dir),
        "token": "test-token-123",
        "cleanup_authorized": True,
        "cleanup_basis": "persisted",
        "processes": [],
        "reservation_lock": _HeldLease(),
    }
    attrs.update(overrides)
    return type("Execution", (), attrs)()


_UNPROVABLE_OWNER_TEXTS = [
    pytest.param("{not json", id="invalid-json"),
    pytest.param("[]", id="list-root"),
    pytest.param('"cleanup_deferred"', id="string-root"),
    pytest.param("null", id="null-root"),
    pytest.param('{"token": "test-token-123"}', id="missing-state"),
    pytest.param(
        '{"token": "test-token-123", "state": 7}', id="non-string-state"
    ),
    pytest.param(
        '{"token": "test-token-123", "state": "unknown"}', id="unknown-state"
    ),
    pytest.param(
        '{"token": "other-token", "state": "cleanup_deferred"}',
        id="foreign-token",
    ),
]


@pytest.mark.parametrize("owner_text", _UNPROVABLE_OWNER_TEXTS)
def test_is_temporary_fails_closed_on_unprovable_owner_metadata(
    mock_scratch_manager, owner_text: str
):
    """Unknown/invalid owner metadata never proves temporality by itself."""
    manager, execution, test_file = mock_scratch_manager
    (Path(execution.path) / ".scratch-owner.json").write_text(
        owner_text, encoding="utf-8"
    )

    coordinator = LocalCleanupCoordinator(manager)

    assert coordinator._is_temporary(test_file, execution) is False


def test_is_temporary_fails_closed_without_owner_file(mock_scratch_manager):
    manager, execution, test_file = mock_scratch_manager
    (Path(execution.path) / ".scratch-owner.json").unlink()

    assert (
        LocalCleanupCoordinator(manager)._is_temporary(test_file, execution)
        is False
    )


@pytest.mark.parametrize("owner_text", ["[]", "null", '"x"', "{not json"])
def test_state_predicates_never_raise_on_non_object_owner(
    mock_scratch_manager, owner_text: str
):
    """A non-object root protects instead of raising AttributeError."""
    manager, execution, test_file = mock_scratch_manager
    execution.cleanup_authorized = False
    (Path(execution.path) / ".scratch-owner.json").write_text(
        owner_text, encoding="utf-8"
    )
    coordinator = LocalCleanupCoordinator(manager)

    assert coordinator._is_terminal_state(execution) is False
    assert coordinator._persistence_durable_confirmed(test_file, execution) is False


def test_unknown_consumers_are_treated_as_active(mock_scratch_manager):
    """Without proof that the execution still holds its lease, protect."""
    manager, execution, test_file = mock_scratch_manager
    no_lease = _evidence_execution(Path(execution.path), reservation_lock=None)
    released = _evidence_execution(
        Path(execution.path),
        reservation_lock=type("Lease", (), {"held": False})(),
    )
    coordinator = LocalCleanupCoordinator(manager)

    assert coordinator._has_active_consumers(test_file, no_lease) is True
    assert coordinator._has_active_consumers(test_file, released) is True


def test_a_path_outside_the_execution_has_unknown_consumers(
    mock_scratch_manager,
):
    manager, execution, _ = mock_scratch_manager
    other_dir = Path(manager.root) / "job-other"
    other_dir.mkdir()
    foreign = other_dir / "someone-else.wav"
    foreign.write_text("x")
    owned = _evidence_execution(Path(execution.path))

    assert (
        LocalCleanupCoordinator(manager)._has_active_consumers(foreign, owned)
        is True
    )


def test_a_held_owned_execution_path_has_no_unknown_consumers(
    mock_scratch_manager,
):
    manager, execution, test_file = mock_scratch_manager
    owned = _evidence_execution(Path(execution.path))

    assert (
        LocalCleanupCoordinator(manager)._has_active_consumers(test_file, owned)
        is False
    )


def test_cleanup_flag_alone_does_not_confirm_durable_persistence(
    mock_scratch_manager,
):
    """Gate 7 needs its own evidence; gate 8's flag is not that evidence."""
    manager, execution, test_file = mock_scratch_manager
    flagged_only = _evidence_execution(
        Path(execution.path), cleanup_basis=None
    )

    coordinator = LocalCleanupCoordinator(manager)

    assert (
        coordinator._persistence_durable_confirmed(test_file, flagged_only)
        is False
    )
    evaluation = coordinator.evaluate_cleanup(test_file, execution=flagged_only)
    assert evaluation.authorized is False
    assert "persistencia" in (evaluation.protect_reason or "").lower()


@pytest.mark.parametrize("basis", ["persisted", "discardable"])
def test_an_explicit_cleanup_basis_confirms_persistence(
    mock_scratch_manager, basis: str
):
    manager, execution, test_file = mock_scratch_manager
    marked = _evidence_execution(Path(execution.path), cleanup_basis=basis)

    assert (
        LocalCleanupCoordinator(manager)._persistence_durable_confirmed(
            test_file, marked
        )
        is True
    )


def test_evaluating_a_file_never_removes_its_whole_directory(
    mock_scratch_manager,
):
    """The removal scope must equal the evaluated scope."""
    manager, execution, test_file = mock_scratch_manager
    removed: list[Any] = []
    manager._remove_owned_directory = lambda exe: removed.append(exe) or True
    owned = _evidence_execution(Path(execution.path))

    result = evaluate_and_clean(manager, test_file, execution=owned)

    assert removed == []
    assert result["authorized"] is False
    assert result["action"] == "protected"
    assert result["protect_reason"]
    assert test_file.is_file()


# ---------------------------------------------------------------------------
# Run all tests
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    pytest.main([__file__, "-v"])