"""Bounded, per-execution scratch storage for durable background jobs."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_OWNER_FILE = ".scratch-owner.json"
_QUOTA_LOCK_FILE = ".scratch-quota.lock"
_RESERVATION_PREFIX = ".scratch-reservation-"
_RESERVATION_LOCK = threading.RLock()
_ACTIVE_RESERVATIONS: dict[str, dict[str, int]] = {}


class ScratchQuotaExceededError(RuntimeError):
    """Admission or stage check failed without deleting existing scratch."""

    code = "SCRATCH_QUOTA_EXCEEDED"


class ScratchConfigurationError(RuntimeError):
    """Scratch configuration is unsafe or internally inconsistent."""


def _owner_matches(owner: Any, token: str) -> bool:
    """Whether parsed owner metadata proves ``token`` owns the directory.

    Only a JSON object carrying the exact, non-empty token counts. Any other
    shape (list, string, number, null), a missing or non-string token, or an
    empty one is unknown metadata, and unknown metadata never grants ownership.
    """
    if not isinstance(owner, dict):
        return False
    recorded = owner.get("token")
    return isinstance(recorded, str) and bool(recorded) and recorded == token


# The interprocess lock has one backend per platform. Each is defined under a
# ``sys.platform`` check, the form type checkers evaluate statically, so mypy
# only analyses the backend for the platform it targets (``--platform``):
# ``msvcrt`` on Windows, ``fcntl`` everywhere else. Production runs on Linux;
# the Windows backend exists for local development and the test suite.
if sys.platform == "win32":
    import msvcrt

    def _os_lock(handle: Any, *, blocking: bool, timeout_seconds: float) -> bool:
        """Lock the first byte of ``handle``, polling until ``timeout_seconds``."""
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                if not blocking or time.monotonic() >= deadline:
                    return False
                time.sleep(0.01)

    def _os_unlock(handle: Any) -> None:
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _os_lock(handle: Any, *, blocking: bool, timeout_seconds: float) -> bool:
        """Take an exclusive ``flock``; a blocking call waits without a timeout."""
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(handle.fileno(), flags)
            return True
        except BlockingIOError:
            return False

    def _os_unlock(handle: Any) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class _InterprocessFileLock:
    """Small standard-library exclusive lock shared across worker processes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: Any = None

    @property
    def held(self) -> bool:
        """Whether this instance currently holds the OS lock."""
        return self._handle is not None

    def acquire(
        self,
        *,
        blocking: bool = True,
        timeout_seconds: float = 30.0,
        create: bool = True,
    ) -> bool:
        """Take the lock; with ``create=False`` a missing file raises.

        A probe must not recreate a vanished lock file: a fresh inode is
        always free, so "acquired" would no longer prove the old holder died.
        """
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.touch(exist_ok=True)
        self._handle = self.path.open("r+b")
        if _os_lock(self._handle, blocking=blocking, timeout_seconds=timeout_seconds):
            return True
        self._close()
        return False

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            self._handle.seek(0)
            _os_unlock(self._handle)
        finally:
            self._close()

    def _close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None


@dataclass(frozen=True)
class ScratchExecutionUsage:
    directory: str
    bytes: int
    files: int


@dataclass(frozen=True)
class ScratchSnapshot:
    root: Path
    used_bytes: int
    file_count: int
    unattributed_bytes: int
    unattributed_files: int
    free_bytes: int
    limit_bytes: int
    reserved_bytes: int
    occupancy_percent: float
    executions: tuple[ScratchExecutionUsage, ...]


@dataclass
class ScratchExecution:
    """One owned directory; cleanup requires an explicit safety decision."""

    manager: ScratchManager
    path: Path
    token: str
    fingerprint: str
    reservation_token: str
    reservation_bytes: int
    reservation_file: Path
    reservation_lock: _InterprocessFileLock
    cleanup_authorized: bool = False
    processes: list[Any] = field(default_factory=list)
    #: Why cleanup was allowed: ``"persisted"`` or ``"discardable"``. Recorded
    #: so the persistence gate has its own evidence instead of trusting the
    #: generic ``cleanup_authorized`` flag. ``None`` means "never asserted".
    cleanup_basis: str | None = None

    def mark_persisted(self) -> None:
        """Allow cleanup after every required result is durably registered."""
        self.cleanup_authorized = True
        self.cleanup_basis = "persisted"

    def mark_discardable(self) -> None:
        """Allow cleanup when no valid output remains pending persistence."""
        self.cleanup_authorized = True
        if self.cleanup_basis is None:
            self.cleanup_basis = "discardable"

    def register_process(self, process: Any) -> None:
        """Prevent cleanup while a known child process still owns these files."""
        if process not in self.processes:
            self.processes.append(process)

    def unregister_process(self, process: Any) -> None:
        if process in self.processes:
            self.processes.remove(process)

    def check_quota(self) -> ScratchSnapshot:
        return self.manager.check_quota(self)


class ScratchManager:
    """Admit bounded scratch jobs and clean only explicitly safe owned paths.

    The quota is an admission/stage-check budget, not an OS filesystem quota.
    A job reserves capacity before it starts; writers that can exceed their
    reservation must call ``check_quota`` between processing stages.
    """

    def __init__(
        self,
        *,
        root: Path,
        quota_bytes: int,
        reservation_bytes: int,
        min_free_bytes: int = 0,
        repository_root: Path | None = None,
        protected_roots: tuple[Path, ...] = (),
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.quota_bytes = int(quota_bytes)
        self.reservation_bytes = int(reservation_bytes)
        self.min_free_bytes = int(min_free_bytes)
        self.repository_root = (repository_root or _repository_root()).resolve()
        self.protected_roots = tuple(Path(path).expanduser().resolve() for path in protected_roots)

        if self.quota_bytes <= 0 or self.reservation_bytes <= 0:
            raise ScratchConfigurationError("Scratch quota and reservation must be positive")
        if self.reservation_bytes > self.quota_bytes:
            raise ScratchConfigurationError(
                "Scratch job reservation cannot exceed the total quota"
            )
        self._validate_root()
        self._validate_protected_roots()

    @classmethod
    def from_settings(cls) -> ScratchManager:
        from audiomind.config import settings

        return cls(
            root=settings.scratch_dir,
            quota_bytes=settings.scratch_quota_bytes,
            reservation_bytes=settings.scratch_job_reservation_bytes,
            min_free_bytes=settings.scratch_min_free_bytes,
            protected_roots=(
                settings.upload_dir,
                settings.output_dir,
                settings.projects_dir,
                settings.samples_dir,
                settings.prebuilt_dir,
            ),
        )

    @contextmanager
    def job(self, job_id: str) -> Iterator[ScratchExecution]:
        execution = self._create_execution(job_id)
        try:
            yield execution
        except BaseException:
            self._finish_execution(execution)
            raise
        else:
            self._finish_execution(execution)

    def snapshot(self) -> ScratchSnapshot:
        with self._quota_guard():
            return self._snapshot_unlocked()

    def check_quota(self, execution: ScratchExecution) -> ScratchSnapshot:
        self._assert_execution(execution)
        snapshot = self.snapshot()
        other_reserved = max(
            0, snapshot.reserved_bytes - execution.reservation_bytes
        )
        if snapshot.used_bytes + other_reserved > self.quota_bytes:
            raise self._quota_error(snapshot, other_reserved)
        if snapshot.free_bytes < self.min_free_bytes:
            raise self._quota_error(snapshot, other_reserved)
        return snapshot

    def reap_if_safe(self, execution: ScratchExecution) -> bool:
        """Retry cleanup for a preserved workspace after children have exited."""
        self._assert_execution(execution)
        if not execution.cleanup_authorized or not self._children_stopped(execution):
            return False
        return self._remove_owned_directory(execution)

    def _create_execution(self, job_id: str) -> ScratchExecution:
        self._ensure_root()
        fingerprint = hashlib.sha256(str(job_id).encode("utf-8")).hexdigest()[:12]
        token = secrets.token_hex(16)
        reservation_token = secrets.token_hex(16)
        root_key = str(self.root)
        reservation_file = self.root / f"{_RESERVATION_PREFIX}{reservation_token}.json"
        reservation_lock = _InterprocessFileLock(
            self.root / f"{_RESERVATION_PREFIX}{reservation_token}.lock"
        )

        with self._quota_guard():
            snapshot = self._snapshot_unlocked()
            reserved = snapshot.reserved_bytes
            projected = snapshot.used_bytes + reserved + self.reservation_bytes
            if projected > self.quota_bytes:
                error = self._quota_error(
                    snapshot, reserved + self.reservation_bytes
                )
                self._log_rejection(snapshot, reserved + self.reservation_bytes)
                raise error
            if snapshot.free_bytes < self.min_free_bytes + self.reservation_bytes:
                error = self._quota_error(
                    snapshot, reserved + self.reservation_bytes
                )
                self._log_rejection(snapshot, reserved + self.reservation_bytes)
                raise error

            if not reservation_lock.acquire():
                reservation_lock.path.unlink(missing_ok=True)
                raise ScratchConfigurationError(
                    "SCRATCH_RESERVATION_LOCK_TIMEOUT: could not reserve scratch capacity"
                )
            reservations = _ACTIVE_RESERVATIONS.setdefault(root_key, {})
            reservations[reservation_token] = self.reservation_bytes
            path: Path | None = None
            try:
                reservation_file.write_text(
                    json.dumps(
                        {"bytes": self.reservation_bytes, "job": fingerprint},
                        separators=(",", ":"),
                    ),
                    encoding="utf-8",
                )
                path = Path(tempfile.mkdtemp(prefix=f"job-{fingerprint}-", dir=self.root))
                owner = {
                    "token": token,
                    "job_fingerprint": fingerprint,
                    "state": "active",
                }
                (path / _OWNER_FILE).write_text(
                    json.dumps(owner, separators=(",", ":")), encoding="utf-8"
                )
            except BaseException:
                reservations.pop(reservation_token, None)
                reservation_file.unlink(missing_ok=True)
                reservation_lock.release()
                reservation_lock.path.unlink(missing_ok=True)
                if path is not None:
                    shutil.rmtree(path, ignore_errors=True)
                raise

        logger.info(
            "scratch admitted code=%s job=%s used=%d files=%d free=%d limit=%d "
            "reserved=%d occupancy_percent=%.2f",
            "SCRATCH_ADMITTED",
            fingerprint,
            snapshot.used_bytes,
            snapshot.file_count,
            snapshot.free_bytes,
            self.quota_bytes,
            reserved + self.reservation_bytes,
            snapshot.occupancy_percent,
        )
        return ScratchExecution(
            manager=self,
            path=path,
            token=token,
            fingerprint=fingerprint,
            reservation_token=reservation_token,
            reservation_bytes=self.reservation_bytes,
            reservation_file=reservation_file,
            reservation_lock=reservation_lock,
        )

    def _finish_execution(self, execution: ScratchExecution) -> None:
        used_bytes, file_count = self._execution_usage(execution.path)
        state = "cleanup_deferred"
        try:
            if execution.cleanup_authorized and self._children_stopped(execution):
                removed = self._remove_owned_directory(execution)
                if not removed:
                    self._write_state(execution, "cleanup_deferred")
                    state = "cleanup_deferred"
                else:
                    state = "cleaned"
            else:
                state = (
                    "cleanup_deferred_active_child"
                    if not self._children_stopped(execution)
                    else "preserved_pending_result"
                )
                self._write_state(execution, state)
                logger.warning(
                    "scratch retained state=%s job=%s bytes=%d",
                    state,
                    execution.fingerprint,
                    used_bytes,
                )
        except Exception:
            logger.exception(
                "scratch finalization failed code=SCRATCH_CLEANUP_DEFERRED job=%s",
                execution.fingerprint,
            )
        finally:
            try:
                with self._quota_guard():
                    reservations = _ACTIVE_RESERVATIONS.get(str(self.root), {})
                    reservations.pop(execution.reservation_token, None)
                    if not reservations:
                        _ACTIVE_RESERVATIONS.pop(str(self.root), None)
                    execution.reservation_file.unlink(missing_ok=True)
                    execution.reservation_lock.release()
                    execution.reservation_lock.path.unlink(missing_ok=True)
            except Exception:
                # The OS releases the lease on process exit; leave its metadata
                # for the next locked admission to recognize as stale.
                execution.reservation_lock.release()
                logger.exception(
                    "scratch reservation release deferred job=%s",
                    execution.fingerprint,
                )
        try:
            snapshot = self.snapshot()
            logger.info(
                "scratch metrics job=%s state=%s execution_bytes=%d "
                "execution_files=%d used_bytes=%d file_count=%d free_bytes=%d "
                "limit_bytes=%d occupancy_percent=%.2f reserved_bytes=%d",
                execution.fingerprint,
                state,
                used_bytes,
                file_count,
                snapshot.used_bytes,
                snapshot.file_count,
                snapshot.free_bytes,
                snapshot.limit_bytes,
                snapshot.occupancy_percent,
                snapshot.reserved_bytes,
            )
        except Exception:
            logger.exception(
                "scratch metrics unavailable job=%s", execution.fingerprint
            )

    def _remove_owned_directory(self, execution: ScratchExecution) -> bool:
        if not self._children_stopped(execution):
            return False
        if not self._has_ownership(execution):
            logger.error(
                "scratch cleanup refused code=SCRATCH_OWNERSHIP_MISMATCH job=%s",
                execution.fingerprint,
            )
            return False
        try:
            shutil.rmtree(execution.path)
        except OSError:
            # A file may still be open (Windows sharing violation), or removal
            # failed part-way. Nothing else is retried or forced: what remains
            # stays on disk. If the owner record was already removed, the rest
            # is counted as unattributed usage and never reaped automatically.
            logger.exception(
                "scratch cleanup incomplete code=SCRATCH_CLEANUP_PARTIAL job=%s",
                execution.fingerprint,
            )
            return False
        logger.info(
            "scratch cleaned code=SCRATCH_CLEANED job=%s",
            execution.fingerprint,
        )
        return True

    def _has_ownership(self, execution: ScratchExecution) -> bool:
        path = execution.path
        if path.is_symlink() or not path.is_dir():
            return False
        try:
            resolved = path.resolve()
            if resolved.parent != self.root or not resolved.name.startswith("job-"):
                return False
            owner_path = path / _OWNER_FILE
            if owner_path.is_symlink() or not owner_path.is_file():
                return False
            owner = json.loads(owner_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return _owner_matches(owner, execution.token)

    def _write_state(self, execution: ScratchExecution, state: str) -> None:
        if not self._has_ownership(execution):
            return
        owner_path = execution.path / _OWNER_FILE
        owner = json.loads(owner_path.read_text(encoding="utf-8"))
        # Re-validated: the file may have changed since ``_has_ownership`` read
        # it. Raising keeps the old state on disk; callers log and delete nothing.
        if not _owner_matches(owner, execution.token):
            raise ScratchConfigurationError(
                "scratch owner metadata changed or is unreadable; state not written"
            )
        owner["state"] = state
        owner_path.write_text(json.dumps(owner, separators=(",", ":")), encoding="utf-8")

    def _children_stopped(self, execution: ScratchExecution) -> bool:
        for process in execution.processes:
            try:
                if process.poll() is None:
                    return False
            except Exception:
                return False
        return True

    def _snapshot_unlocked(self) -> ScratchSnapshot:
        executions: list[ScratchExecutionUsage] = []
        if self.root.is_dir():
            for child in sorted(self.root.iterdir()):
                if child.is_symlink() or not child.is_dir():
                    continue
                owner_path = child / _OWNER_FILE
                if owner_path.is_symlink() or not owner_path.is_file():
                    continue
                try:
                    owner = json.loads(owner_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(owner, dict) or not owner.get("token"):
                    continue
                byte_count, file_count = self._execution_usage(child)
                executions.append(
                    ScratchExecutionUsage(
                        directory=child.name,
                        bytes=byte_count,
                        files=file_count,
                    )
                )

        used, count = self._tree_usage(self.root)
        attributed_bytes = sum(item.bytes for item in executions)
        attributed_files = sum(item.files for item in executions)
        free = shutil.disk_usage(self.root).free
        reserved = self._active_reserved_unlocked()
        occupancy = (used / self.quota_bytes) * 100.0
        return ScratchSnapshot(
            root=self.root,
            used_bytes=used,
            file_count=count,
            unattributed_bytes=max(0, used - attributed_bytes),
            unattributed_files=max(0, count - attributed_files),
            free_bytes=free,
            limit_bytes=self.quota_bytes,
            reserved_bytes=reserved,
            occupancy_percent=occupancy,
            executions=tuple(executions),
        )

    @staticmethod
    def _execution_usage(root: Path) -> tuple[int, int]:
        return ScratchManager._tree_usage(root)

    @staticmethod
    def _tree_usage(root: Path) -> tuple[int, int]:
        total = 0
        count = 0
        for current, directories, files in os.walk(root, followlinks=False):
            current_path = Path(current)
            directories[:] = [
                name
                for name in directories
                if not (current_path / name).is_symlink()
            ]
            for name in files:
                if current_path == root and (
                    name == _QUOTA_LOCK_FILE
                    or name.startswith(_RESERVATION_PREFIX)
                ):
                    continue
                path = current_path / name
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                    total += path.stat().st_size
                    count += 1
                except OSError:
                    continue
        return total, count

    def _quota_error(self, snapshot: ScratchSnapshot, reserved: int) -> ScratchQuotaExceededError:
        return ScratchQuotaExceededError(
            "SCRATCH_QUOTA_EXCEEDED: "
            f"used_bytes={snapshot.used_bytes}; reserved_bytes={reserved}; "
            f"free_bytes={snapshot.free_bytes}; limit_bytes={self.quota_bytes}"
        )

    def _log_rejection(self, snapshot: ScratchSnapshot, reserved: int) -> None:
        logger.error(
            "scratch rejected code=SCRATCH_QUOTA_EXCEEDED used_bytes=%d "
            "file_count=%d free_bytes=%d limit_bytes=%d occupancy_percent=%.2f "
            "reserved_bytes=%d",
            snapshot.used_bytes,
            snapshot.file_count,
            snapshot.free_bytes,
            self.quota_bytes,
            snapshot.occupancy_percent,
            reserved,
        )

    def _ensure_root(self) -> None:
        self._validate_root()
        self.root.mkdir(parents=True, exist_ok=True)

    def _validate_root(self) -> None:
        try:
            self.root.relative_to(self.repository_root)
        except ValueError:
            return
        raise ScratchConfigurationError(
            "SCRATCH_ROOT_INSIDE_REPOSITORY: configure AUDIOMIND_SCRATCH_DIR outside the checkout"
        )

    def _validate_protected_roots(self) -> None:
        for protected in self.protected_roots:
            if (
                self.root == protected
                or self.root in protected.parents
                or protected in self.root.parents
            ):
                raise ScratchConfigurationError(
                    "SCRATCH_ROOT_OVERLAPS_PROTECTED_STORAGE: choose a dedicated scratch directory"
                )

    @contextmanager
    def _quota_guard(self) -> Iterator[None]:
        self._ensure_root()
        with _RESERVATION_LOCK:
            lock = _InterprocessFileLock(self.root / _QUOTA_LOCK_FILE)
            if not lock.acquire():
                raise ScratchConfigurationError(
                    "SCRATCH_QUOTA_LOCK_TIMEOUT: could not serialize quota admission"
                )
            try:
                yield
            finally:
                lock.release()

    def _active_reserved_unlocked(self) -> int:
        root_key = str(self.root)
        local = _ACTIVE_RESERVATIONS.setdefault(root_key, {})
        total = sum(local.values())
        for reservation_file in self.root.glob(f"{_RESERVATION_PREFIX}*.json"):
            token = reservation_file.name[len(_RESERVATION_PREFIX) : -len(".json")]
            if token in local:
                continue
            lock_path = self.root / f"{_RESERVATION_PREFIX}{token}.lock"
            probe = _InterprocessFileLock(lock_path)
            try:
                # Never recreate the lock file: a new inode is always free.
                acquired = probe.acquire(blocking=False, create=False)
                liveness_known = True
            except OSError:
                # Missing or unopenable lock file: the holder's liveness is
                # unknown, so the lease is neither deleted nor ignored.
                acquired = False
                liveness_known = False
            if not acquired:
                if not liveness_known:
                    logger.warning(
                        "scratch reservation kept code=SCRATCH_RESERVATION_UNKNOWN "
                        "token_prefix=%s",
                        token[:8],
                    )
                try:
                    record = json.loads(reservation_file.read_text(encoding="utf-8"))
                    total += max(0, int(record["bytes"]))
                except (OSError, ValueError, KeyError, TypeError):
                    # Unknown live reservations fail closed against new jobs.
                    total += self.quota_bytes
                continue

            try:
                # A lease file without an OS lock belongs to a dead process.
                reservation_file.unlink(missing_ok=True)
            finally:
                probe.release()
                lock_path.unlink(missing_ok=True)
        if not local:
            _ACTIVE_RESERVATIONS.pop(root_key, None)
        return total

    def _assert_execution(self, execution: ScratchExecution) -> None:
        if execution.manager is not self:
            raise ScratchConfigurationError("Scratch execution belongs to another manager")


def default_scratch_root() -> Path:
    """Default scratch location, independent of the repository checkout."""
    return Path(tempfile.gettempdir()) / "brikmaster-audiomind" / "scratch"


def _repository_root() -> Path:
    backend_dir = Path(__file__).resolve().parents[3]
    if backend_dir.parent.name == "apps":
        return backend_dir.parent.parent
    return backend_dir
