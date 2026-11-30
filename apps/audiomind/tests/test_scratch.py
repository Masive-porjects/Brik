"""Tests for bounded, per-execution scratch storage."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest

from audiomind.config import settings
from audiomind.services.scratch import (
    ScratchConfigurationError,
    ScratchManager,
    ScratchQuotaExceededError,
    default_scratch_root,
)


def make_manager(
    root: Path,
    *,
    quota_bytes: int = 2_000_000,
    reservation_bytes: int = 100_000,
    min_free_bytes: int = 0,
) -> ScratchManager:
    return ScratchManager(
        root=root,
        quota_bytes=quota_bytes,
        reservation_bytes=reservation_bytes,
        min_free_bytes=min_free_bytes,
    )


def test_default_scratch_root_is_outside_repository() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    scratch_root = default_scratch_root().resolve()

    assert scratch_root != repo_root
    assert repo_root not in scratch_root.parents


def test_snapshot_reports_quota_free_space_and_execution_usage(
    tmp_path: Path,
) -> None:
    manager = make_manager(tmp_path / "scratch", quota_bytes=2_000_000)
    with manager.job("job-usage") as workspace:
        (workspace.path / "audio.tmp").write_bytes(b"a" * 123)
        snapshot = manager.snapshot()

        assert snapshot.used_bytes >= 123
        assert snapshot.file_count >= 2  # audio plus ownership marker
        assert snapshot.free_bytes > 0
        assert snapshot.limit_bytes == 2_000_000
        assert 0 < snapshot.occupancy_percent <= 100
        assert any(item.bytes >= 123 for item in snapshot.executions)

        workspace.mark_discardable()


def test_job_is_admitted_when_quota_and_disk_space_are_available(
    tmp_path: Path,
) -> None:
    manager = make_manager(
        tmp_path / "scratch", quota_bytes=1_000_000, reservation_bytes=100
    )

    with manager.job("job-available") as workspace:
        assert workspace.path.is_dir()
        workspace.mark_discardable()


def test_quota_exceeded_preserves_existing_scratch_files(tmp_path: Path) -> None:
    root = tmp_path / "scratch"
    manager = make_manager(root, quota_bytes=100, reservation_bytes=100)
    with manager.job("first-job") as workspace:
        protected = workspace.path / "pending-output.wav"
        protected.write_bytes(b"pending result")

    with pytest.raises(ScratchQuotaExceededError, match="SCRATCH_QUOTA_EXCEEDED"):
        with manager.job("second-job"):
            pytest.fail("a job must not be admitted over the scratch quota")

    assert protected.is_file()
    assert protected.read_bytes() == b"pending result"


def test_unowned_files_inside_scratch_are_counted_but_never_deleted(
    tmp_path: Path,
) -> None:
    root = tmp_path / "scratch"
    root.mkdir()
    (root / "legacy-original.wav").write_bytes(b"legacy, not scratch")
    manager = make_manager(root, quota_bytes=100, reservation_bytes=100)

    snapshot = manager.snapshot()

    assert snapshot.used_bytes == len(b"legacy, not scratch")
    assert snapshot.file_count == 1
    assert (root / "legacy-original.wav").is_file()


def test_scratch_root_cannot_overlap_protected_storage(tmp_path: Path) -> None:
    protected = tmp_path / "uploads"
    with pytest.raises(
        ScratchConfigurationError,
        match="SCRATCH_ROOT_OVERLAPS_PROTECTED_STORAGE",
    ):
        ScratchManager(
            root=protected / "scratch",
            quota_bytes=1_000_000,
            reservation_bytes=100,
            protected_roots=(protected,),
        )


def test_concurrent_jobs_receive_independent_directories(tmp_path: Path) -> None:
    manager = make_manager(
        tmp_path / "scratch", quota_bytes=2_000_000, reservation_bytes=100_000
    )
    barrier = Barrier(2)

    def run(job_id: str) -> Path:
        with manager.job(job_id) as workspace:
            barrier.wait(timeout=5)
            path = workspace.path
            workspace.mark_discardable()
            return path

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(run, ("job-one", "job-two")))

    assert first != second
    assert first.parent == second.parent == manager.root
    assert not first.exists()
    assert not second.exists()


def test_reservations_apply_backpressure_before_concurrent_writes(
    tmp_path: Path,
) -> None:
    manager = make_manager(
        tmp_path / "scratch", quota_bytes=1_000, reservation_bytes=600
    )
    with manager.job("first-reserved-job") as first:
        with pytest.raises(ScratchQuotaExceededError, match="SCRATCH_QUOTA_EXCEEDED"):
            with manager.job("second-reserved-job"):
                pytest.fail("the second reservation must be rejected")
        first.mark_discardable()


def test_reservation_backpressure_is_shared_across_processes(
    tmp_path: Path,
) -> None:
    manager = make_manager(
        tmp_path / "shared-scratch", quota_bytes=1_000, reservation_bytes=600
    )
    scratch_module = Path(__file__).resolve().parents[1] / "src/audiomind/services/scratch.py"
    child_script = textwrap.dedent(
        f"""
        import importlib.util
        import sys
        from pathlib import Path

        module_path = Path({str(scratch_module)!r})
        spec = importlib.util.spec_from_file_location("child_scratch", module_path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        manager = module.ScratchManager(
            root=Path({str(manager.root)!r}),
            quota_bytes=1000,
            reservation_bytes=600,
        )
        try:
            with manager.job("child-job"):
                print("ADMITTED")
        except module.ScratchQuotaExceededError:
            print("REJECTED")
        """
    )

    with manager.job("parent-job") as parent:
        result = subprocess.run(
            [sys.executable, "-c", child_script],
            capture_output=True,
            check=True,
            text=True,
        )
        assert result.stdout.strip() == "REJECTED"
        parent.mark_discardable()


def test_success_cleans_only_after_persistence_is_confirmed(
    tmp_path: Path,
) -> None:
    manager = make_manager(tmp_path / "scratch")
    assert manager.snapshot().used_bytes == 0
    with manager.job("job-success") as workspace:
        path = workspace.path
        (path / "master.tmp").write_bytes(b"committed elsewhere")
        workspace.mark_persisted()

    assert not path.exists()


def test_error_preserves_results_pending_persistence(tmp_path: Path) -> None:
    manager = make_manager(tmp_path / "scratch")
    with pytest.raises(RuntimeError, match="upload failed"):
        with manager.job("job-error") as workspace:
            pending = workspace.path / "result.wav"
            pending.write_bytes(b"still needed")
            raise RuntimeError("upload failed")

    assert pending.is_file()
    assert pending.read_bytes() == b"still needed"


def test_error_cleans_after_caller_confirms_output_is_discardable(
    tmp_path: Path,
) -> None:
    manager = make_manager(tmp_path / "scratch")
    with pytest.raises(RuntimeError, match="processing failed"):
        with manager.job("job-discardable-error") as workspace:
            path = workspace.path
            (path / "partial.tmp").write_bytes(b"partial")
            workspace.mark_discardable()
            raise RuntimeError("processing failed")

    assert not path.exists()


def test_cancelled_job_cleans_only_after_cancelled_worker_is_stopped(
    tmp_path: Path,
) -> None:
    manager = make_manager(tmp_path / "scratch")
    with pytest.raises(asyncio.CancelledError):
        with manager.job("job-cancelled") as workspace:
            path = workspace.path
            (path / "partial.tmp").write_bytes(b"partial")
            workspace.mark_discardable()
            raise asyncio.CancelledError()

    assert not path.exists()


def test_cleanup_is_deferred_while_a_registered_child_is_running(
    tmp_path: Path,
) -> None:
    class RunningProcess:
        running = True

        def poll(self) -> int | None:
            return None if self.running else 0

    manager = make_manager(tmp_path / "scratch")
    process = RunningProcess()
    with manager.job("job-with-child") as workspace:
        path = workspace.path
        workspace.register_process(process)
        workspace.mark_persisted()

    assert path.is_dir()
    process.running = False
    assert manager.reap_if_safe(workspace)
    assert not path.exists()


def test_untrusted_job_id_cannot_escape_scratch_or_delete_external_files(
    tmp_path: Path,
) -> None:
    root = tmp_path / "scratch"
    external = tmp_path / "uploads" / "original.wav"
    external.parent.mkdir()
    external.write_bytes(b"user original")
    manager = make_manager(root)

    with manager.job("../../uploads/original.wav") as workspace:
        path = workspace.path
        assert path.parent == root.resolve()
        workspace.mark_discardable()

    assert not path.exists()
    assert external.read_bytes() == b"user original"


def test_scratch_cleanup_does_not_touch_originals_or_committed_directories(
    tmp_path: Path,
) -> None:
    upload = settings.upload_dir / "protected-original.wav"
    output = settings.output_dir / "protected-master.wav"
    project = settings.projects_dir / "protected-project" / "beat.json"
    project.parent.mkdir(parents=True, exist_ok=True)
    upload.write_bytes(b"original")
    output.write_bytes(b"committed master")
    project.write_bytes(b"saved project")
    manager = make_manager(tmp_path / "scratch")
    assert manager.snapshot().used_bytes == 0

    with manager.job("job-isolated") as workspace:
        (workspace.path / "temporary.tmp").write_bytes(b"temporary")
        workspace.mark_discardable()

    assert upload.read_bytes() == b"original"
    assert output.read_bytes() == b"committed master"
    assert project.read_bytes() == b"saved project"
    assert manager.snapshot().used_bytes == 0


def test_test_harness_redirects_all_mutable_storage_roots_outside_repository(
    tmp_path: Path,
) -> None:
    repo_root = Path(__file__).resolve().parents[3]
    for field in ("upload_dir", "output_dir", "projects_dir", "scratch_dir"):
        configured = getattr(settings, field).resolve()
        assert configured != repo_root
        assert repo_root not in configured.parents
        assert tmp_path.resolve() in configured.parents


def test_preserved_scratch_is_included_in_usage_snapshot(tmp_path: Path) -> None:
    manager = make_manager(tmp_path / "scratch")
    with manager.job("job-retained") as workspace:
        (workspace.path / "pending.wav").write_bytes(b"pending")
        path = workspace.path

    snapshot = manager.snapshot()
    assert any(item.directory == path.name for item in snapshot.executions)
    assert any(item.bytes >= 7 for item in snapshot.executions)


def test_discardable_error_does_not_delete_another_execution(
    tmp_path: Path,
) -> None:
    manager = make_manager(tmp_path / "scratch")
    with manager.job("job-protected") as protected:
        preserved = protected.path / "result.wav"
        preserved.write_bytes(b"pending")
    with manager.job("job-cleanup") as cleanup:
        removed = cleanup.path
        cleanup.mark_discardable()

    assert preserved.is_file()
    assert not removed.exists()


# ── malformed ownership metadata denies, never raises, never deletes ───────

_MALFORMED_OWNER_FILES = [
    pytest.param("[]", id="list-root"),
    pytest.param("null", id="null-root"),
    pytest.param('"token"', id="string-root"),
    pytest.param("42", id="number-root"),
    pytest.param("{}", id="missing-token"),
    pytest.param('{"token": ""}', id="empty-token"),
    pytest.param('{"token": 5}', id="non-string-token"),
    pytest.param("{not json", id="invalid-json"),
]


@pytest.mark.parametrize("owner_text", _MALFORMED_OWNER_FILES)
def test_malformed_owner_metadata_never_grants_ownership(
    tmp_path: Path, owner_text: str
) -> None:
    manager = make_manager(tmp_path / "scratch")
    with manager.job("job-malformed-owner") as workspace:
        (workspace.path / ".scratch-owner.json").write_text(owner_text, encoding="utf-8")

        assert manager._has_ownership(workspace) is False  # noqa: SLF001


@pytest.mark.parametrize("owner_text", _MALFORMED_OWNER_FILES)
def test_malformed_owner_metadata_blocks_reaping_without_raising(
    tmp_path: Path, owner_text: str
) -> None:
    manager = make_manager(tmp_path / "scratch")
    with manager.job("job-malformed-reap") as workspace:
        (workspace.path / "user-audio.wav").write_bytes(b"x" * 64)
        workspace.mark_persisted()
        (workspace.path / ".scratch-owner.json").write_text(owner_text, encoding="utf-8")

    assert manager.reap_if_safe(workspace) is False
    assert (workspace.path / "user-audio.wav").is_file()


def test_a_partial_removal_failure_is_deferred_without_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An rmtree error mid-way defers cleanup; it never escapes reaping."""
    import audiomind.services.scratch as scratch_mod

    manager = make_manager(tmp_path / "scratch")
    with manager.job("job-partial-removal") as workspace:
        (workspace.path / "partial.tmp").write_bytes(b"x")
        workspace.register_process(type("Alive", (), {"poll": lambda self: None})())
        workspace.mark_discardable()

    workspace.processes.clear()

    def failing_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        raise PermissionError("file still in use by another process")

    monkeypatch.setattr(scratch_mod.shutil, "rmtree", failing_rmtree)

    assert manager.reap_if_safe(workspace) is False
    assert workspace.path.is_dir()


def test_a_reservation_whose_lock_file_vanished_is_kept_and_counted(
    tmp_path: Path,
) -> None:
    """Without its lock file the lease's liveness is unknown: keep and count it."""
    root = tmp_path / "scratch"
    manager = make_manager(root, quota_bytes=1_000, reservation_bytes=100)
    manager._ensure_root()  # noqa: SLF001
    orphan = root / ".scratch-reservation-deadbeef.json"
    orphan.write_text('{"bytes": 300, "job": "x"}', encoding="utf-8")

    snapshot = manager.snapshot()

    assert orphan.is_file()
    assert snapshot.reserved_bytes == 300
    assert not (root / ".scratch-reservation-deadbeef.lock").exists()


def test_a_reservation_with_a_free_lock_is_reclaimed(tmp_path: Path) -> None:
    """Regression: a lease whose OS lock nobody holds belongs to a dead process."""
    root = tmp_path / "scratch"
    manager = make_manager(root, quota_bytes=1_000, reservation_bytes=100)
    manager._ensure_root()  # noqa: SLF001
    stale = root / ".scratch-reservation-cafebabe.json"
    stale.write_text('{"bytes": 300, "job": "x"}', encoding="utf-8")
    (root / ".scratch-reservation-cafebabe.lock").write_bytes(b"\0")

    snapshot = manager.snapshot()

    assert snapshot.reserved_bytes == 0
    assert not stale.exists()


def test_the_execution_lease_is_held_only_inside_the_job_scope(
    tmp_path: Path,
) -> None:
    manager = make_manager(tmp_path / "scratch")
    with manager.job("job-lease") as workspace:
        assert workspace.reservation_lock.held is True

    assert workspace.reservation_lock.held is False
