# Block 3: Scratch and Local Cleanup

Date: 2026-11-19 · Branch `develop` @ `a58b9be` (uncommitted working tree) · No commits, nothing staged

## Verdict

**DONE_WITH_RESIDUAL_RISK.** Every predicate in scope now fails closed by itself. No change needed an S10 decision. Some residual risks remain (section E), and they belong to Block 4 or need an operator. None of them can delete data.

Guarantee under test: *"Solo se eliminan temporales demostrablemente descartables."*

## A. Discovery

| Area | Finding | Class |
|---|---|---|
| `local_cleanup._is_temporary` | Invalid owner JSON fell through to `return True`, although the comment said "default to protecting". A missing `state` became `"unknown"` and passed. A missing owner file passed. A non-object root (list, string, null) raised `AttributeError`. Only gate 6 (`_is_terminal_state`) hid this. | DEFECT → fixed |
| `local_cleanup._has_active_consumers` | This was a placeholder. It answered "no consumers" for every path except the literal `/app/uploads` and `/app/outputs` prefixes, which never match on Windows. Unknown consumers were treated as none. | DEFECT → fixed |
| `local_cleanup._persistence_durable_confirmed` (gate 7) | It returned `True` whenever `cleanup_authorized` was set, which is gate 8's flag. So it never gave independent evidence. | DEFECT → fixed |
| `_is_terminal_state`, gate 7 | A non-object owner root raised `AttributeError`. Only the broad `except` in `evaluate_and_clean` caught it. | RISK → fixed |
| `evaluate_and_clean` | It evaluated `local_path` (for example one file) and then deleted the whole execution directory with `_remove_owned_directory`, including siblings nobody had evaluated. | DEFECT → fixed |
| `ScratchManager._remove_owned_directory` | A partial `shutil.rmtree` failure (a file still open, a Windows sharing violation) raised. That escaped `reap_if_safe`. | RISK → fixed |
| `ScratchManager._active_reserved_unlocked` | The probe `touch`ed the lock file before testing it. If the lock file had disappeared (for example removed by a tmp cleaner) while the holder was alive, the probe created a new inode, which is always free, and concluded "dead". It then deleted a live reservation and freed its quota. | RISK → fixed |
| Same, when the lock is present and free | A free OS lock on the original inode proves that the holder released it or exited. The reservation JSON is quota metadata, not user data. Reclaiming it is correct. | OK (kept, regression test) |
| `ScratchQuotaExceededError` | It is raised at admission and by `check_quota`. Neither path deletes anything. Callers mark the execution discardable only for inputs that can be downloaded again from R2. | OK |
| Per-user or per-process quota | None exists. The quota is a single admission budget per scratch root, shared by every user and process. Cross-process accounting uses the reservation files under the interprocess quota lock. | Residual (design) |
| Locks on Windows and Linux | `_os_lock` is split by platform (`msvcrt` byte lock or `flock`) since Block 1. Admission, snapshot and release serialize on `.scratch-quota.lock`. | OK |
| Symlinks and traversal | `_has_ownership` rejects a symlinked execution dir or owner file and requires `resolved.parent == root`. `_within_authorized_workspace`, `_is_temporary` and the new consumer check compare resolved components, so a link out of the execution resolves outside and is protected. `rmtree` refuses a top-level symlink. On Linux, `shutil.rmtree.avoids_symlink_attacks` is `True` (fd-based). | OK / residual on Windows |
| Shared directories | The scratch root cannot overlap uploads, outputs, projects, samples or prebuilt (`_validate_protected_roots`), and it cannot sit inside the repository. | OK |
| Processes still using files | Only processes registered with `register_process` are visible (gate 5, `_children_stopped`). An unregistered process cannot be detected portably. | Residual |

### Real callers: what the coordinator does in production

Evidence from the code shows that `evaluate_and_clean` has **never authorized a deletion in production, before or after this block**:

- `api/upload.py:220`, `api/batch.py:630`, `api/mix.py:325` and `services/agent_jobs.py:695` open a fresh `job()` and evaluate a file under `uploads/` or `outputs/`. Those paths are outside the scratch root, so gate 1 protects them.
- `services/project_jobs.py:303` (`mix_path`) and `services/separate_jobs.py:315` (`scratch.path`) evaluate inside their own `job()` scope. In that scope the owner state is always `"active"`, because `_create_execution` writes it and only `_finish_execution` changes it. Gate 6 protects that state.

The real deletion path is `ScratchManager._finish_execution`. It removes the execution directory on scope exit only after `mark_persisted()` or `mark_discardable()` and once the registered children have stopped. This block keeps that behaviour unchanged (regression tests: `test_success_cleans_only_after_persistence_is_confirmed`, `test_error_cleans_after_caller_confirms_output_is_discardable`).

## B. Invariants

1. **I1 (temporality):** a path is temporary only if all of these hold: it resolves inside the execution directory, the owner record is a readable JSON object, the record carries this execution's token, and its `state` is one of `active`, `cleanup_deferred` or `cleanup_deferred_active_child`. A missing, unreadable or malformed record, a foreign token, or an unknown, missing or non-string state protects the path.
2. **I2 (consumers):** unknown consumers count as active. "No unknown consumer" is proven only for a path inside the execution's own directory while that execution still holds its live reservation lease (`reservation_lock.held`) in this process. Everything else protects: no lease, a released lease, a path outside the execution, or an error.
3. **I3 (persistence evidence):** gate 7 does not accept gate 8's `cleanup_authorized` flag. It needs an explicit recorded basis (`cleanup_basis` ∈ {`persisted`, `discardable`}, set by `mark_persisted()` / `mark_discardable()`) or `durable_referenced: true` in the owner record.
4. **I4 (scope):** the coordinator removes the execution directory only when the evaluated path *is* that directory. Evaluating one file never deletes its siblings.
5. **I5 (partial failure):** a removal error returns `False` and logs `SCRATCH_CLEANUP_PARTIAL`. Nothing is retried or forced, and what remains stays on disk.
6. **I6 (reservations):** a reservation is reclaimed only when the probe takes the OS lock on the *existing* lock file. A missing or unopenable lock file means liveness is unknown: the JSON is kept, its bytes are still counted, and `SCRATCH_RESERVATION_UNKNOWN` is logged.
7. **I7 (no exceptions into deletion paths):** every state predicate returns `False` on unreadable or non-object metadata instead of raising.

## C. Changes

| File | Change |
|---|---|
| `apps/audiomind/src/audiomind/services/local_cleanup.py` | New `_read_owner` helper (missing, symlink, unreadable, invalid JSON or non-object ⇒ `None`), `_TEMPORARY_STATES` and `_CLEANUP_BASES` allowlists, and `_is_removal_scope`. `_is_temporary` rewritten for I1. `_has_active_consumers(local_path, execution)` follows I2; it is private and has a single caller. `_is_terminal_state` follows I7 with the same terminal set. `_persistence_durable_confirmed` follows I3. `evaluate_and_clean` follows I4: a narrower path returns `authorized=False, action="protected"`, and the log line now reports the final result. Two Spanish protect reasons were reworded ("…(estado o propietario no verificable)", "Consumidores activos o no verificables…"). |
| `apps/audiomind/src/audiomind/services/scratch.py` | `_InterprocessFileLock.held` property. `acquire(create=False)` does not recreate a missing file. `ScratchExecution.cleanup_basis` field (default `None`): `mark_persisted` sets `"persisted"`, `mark_discardable` sets `"discardable"` unless the basis is already `"persisted"`, and both still set `cleanup_authorized` exactly as before. `_remove_owned_directory` catches `OSError` (I5). `_active_reserved_unlocked` probes with `create=False` (I6). |
| `apps/audiomind/tests/test_local_cleanup.py` | 20 new test cases (I1, I2, I3, I4, I7). The mock fixture now carries the evidence a real execution has: `reservation_lock.held = True` and `cleanup_basis = None`. The 6 tests that assert authorization set `cleanup_basis = "persisted"` next to `cleanup_authorized = True`, which is what `mark_persisted()` does. |
| `apps/audiomind/tests/test_scratch.py` | 4 new tests: partial removal (I5), vanished lock file (I6), free-lock reclaim (regression), lease held only inside `job()`. |
| `apps/audiomind/tests/test_scratch_cleanup_contract.py` | Two existing tests evaluated a single file and asserted that the whole directory was deleted, which is the I4 defect. They now evaluate `execution.path`. 2 new tests: a file evaluation keeps the directory and its sibling (I4), and a finished execution with a released lease is never cleaned by the coordinator (I2, real manager). |

No caller in `api/` or other services changed, and no public contract changed. Callers still call `mark_persisted()` / `mark_discardable()` the same way.

## D. Validation

| Check | Result |
|---|---|
| RED (before the fix) | 20 new tests failed for the expected reasons: 6× `AttributeError` on a non-object owner, 7× `assert True is False` (temporality/persistence), 3× `TypeError` (consumer signature), 1 directory removed on a file evaluation, 1 `PermissionError` escaping `reap_if_safe`, 1 live reservation deleted, 1 missing `held` |
| Focused GREEN: `pytest tests/test_local_cleanup.py tests/test_scratch.py tests/test_scratch_cleanup_contract.py tests/test_cleanup_invariants.py` | 104 passed (78 before this block) |
| Full suite `pytest tests` | 2116 passed, 15 warnings, 0 failed (335.75s) |
| `ruff check --no-cache .` (apps/audiomind) | 5 errors: the 4 HEAD-baseline errors plus `tests/test_route_ownership_matrix.py:218 N818`. That file was created at 09:39 outside this block's edit surface. Ruff on the five files edited here: `All checks passed!` |
| `mypy --strict src` (Windows) | 38 errors in 10 files, identical to the pre-block set after removing line numbers; 0 in `local_cleanup.py` / `scratch.py` |
| `mypy --strict --platform linux src` | 38 errors in 10 files, identical to the pre-block set; 0 in the edited files |

All tests use mocks or a real `ScratchManager` over `tmp_path`. They do **not** prove production lock behaviour on Linux `flock` under real multi-process contention beyond the existing cross-process subprocess test. They also do not prove Windows sharing violations caused by real external processes: the partial-failure test injects the `OSError`.

## E. Acceptance

**Invariants demonstrated by tests:** I1–I7, plus regression coverage that legitimate exit-time cleanup of a persisted or discardable owned scratch directory still happens, and that a dead process's reservation is still reclaimed.

**Residual risks**

1. **Persistence evidence is a caller assertion.** `cleanup_basis` records *that* the caller called `mark_persisted()`. It does not prove the R2 object or the DB row exists. `api/batch.py`, `upload.py`, `mix.py` and `agent_jobs.py` call `mark_persisted()` for paths outside scratch, where gate 1 protects them. `project_jobs.py` and `separate_jobs.py` call it after upload and registration. Verifying these persistence claims is **Block 4** and was not edited here.
2. **Unregistered processes.** A child that was never passed to `register_process` is invisible. On Linux an `rmtree` then unlinks files it still has open (the process keeps the inode). On Windows the removal fails, and I5 now handles that failure.
3. **Orphan after partial removal.** If `rmtree` deletes the owner file before failing, the rest of the directory has no ownership proof. It is never reaped automatically: it counts as `unattributed_bytes` and needs an operator.
4. **Orphan reservation without a lock file.** I6 keeps such a reservation and counts it against the quota until an operator removes it. This trades availability for safety.
5. **Windows `rmtree`** is not symlink-attack-safe (`avoids_symlink_attacks` is `False`). Production runs on Linux, where it is safe.
6. **No per-user quota.** One user can fill the shared budget and block other users' admissions. Nothing is deleted when that happens.

**Pending dependencies:** Block 4 (R2 persistence) for verifying the persistence claims behind `mark_persisted()`.

**Decisions required (S10):** none to complete this block. Optional, for the user: whether to add per-user or per-process scratch quotas (a product/infrastructure decision), and an operator procedure for orphans from residual risks 3 and 4 (a retention decision; nothing here deletes them).
