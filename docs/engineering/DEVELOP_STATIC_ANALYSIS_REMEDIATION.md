# Develop Static Analysis Remediation

Date: 2026-11-19 · Scope: only the regressions listed in `DEVELOP_WORKTREE_TEST_AUDIT.md` · Mode: local edits, no commits, nothing staged

## Verdict

**PASS_WITH_BASELINE_FAILURES**

- All 4 new Ruff errors and all 11 new mypy strict errors are fixed.
- What remains is exactly the HEAD `a58b9be` baseline: 4 Ruff errors and 38 mypy errors. The 4 Ruff errors are HEAD's 5 minus `api/jobs.py` I001, which the uncommitted work had already fixed. All remaining errors are still visible, and none were suppressed.
- Full suite: 2047 passed, 0 failed, 0 skipped.

## Changes

Six files changed, all of them already among the 80 uncommitted entries. No other entry changed.

| File | Change | Fixes |
|---|---|---|
| `src/audiomind/services/project_jobs.py` | Removed the unused `cleanup_result =` binding at both `evaluate_and_clean(...)` calls, plus their now-unneeded `# type: ignore[arg-type]` | F841 ×2, mypy unused-ignore ×2 |
| `src/audiomind/services/separate_jobs.py` | Same change: removed the unused binding and the invalid `# type: ignore[arg-type] - path to stems directory` | F841, mypy invalid ignore |
| `src/audiomind/services/scratch.py` | Renamed `ScratchQuotaExceeded` to `ScratchQuotaExceededError` | N818 |
| `tests/test_scratch.py`, `tests/test_project_jobs.py` | Updated references to the renamed exception (6 sites) | follows the rename |
| `src/audiomind/api/jobs.py` | Renamed the async-branch job-creation result to `creation`, so `result` now holds only the sync `MasterJobResult` | mypy assignment + attr-defined |
| `src/audiomind/services/scratch.py` | `_has_ownership` now returns `bool(owner.get("token") == execution.token)` | mypy no-any-return |
| `src/audiomind/services/scratch.py` | Platform-split lock backend, described in the next section | mypy attr-defined ×5 (`fcntl`) |

`evaluate_and_clean` is still called with the same arguments. Its return value was never read, so cleanup behaviour is unchanged. The exception's public `code` (`SCRATCH_QUOTA_EXCEEDED`) and message are unchanged. No other module catches this exception by name.

## The `fcntl` finding

**What was wrong:** `_InterprocessFileLock` already supported both platforms at runtime. It used `msvcrt` when `os.name == "nt"` and `fcntl` otherwise. The problem was only in how mypy reads it: mypy does not narrow on `os.name`, so on Windows it type-checked the `fcntl` branch against the Windows stub and reported 5 attribute errors. On a Linux target the same code was clean.

**Portable or POSIX-only?** It must stay portable. Production runs on Linux (Railway/Docker), but the test suite and local development run on Windows. Every scratch-admission test takes this lock.

**Fix:** the lock backend is now defined once per platform at module level, under `if sys.platform == "win32": … else: …`. That is the form mypy evaluates statically: it analyses only the branch for its target platform. The backend is two functions, `_os_lock(handle, *, blocking, timeout_seconds) -> bool` and `_os_unlock(handle)`. `_InterprocessFileLock.acquire/release` call them and keep the existing behaviour: the handle closes when acquire returns `False`, and `release` closes it in a `finally`.

The logic of each backend is unchanged. Windows locks one byte with `msvcrt.LK_NBLCK` and polls until `timeout_seconds`. POSIX takes `flock(LOCK_EX[|LOCK_NB])`, a blocking call waits with no timeout as before, and `BlockingIOError` returns `False`. No suppression or `type: ignore` was added.

The new comment block above the backend says that the `fcntl` backend is the production one and the `msvcrt` backend serves local development and tests. It does not claim that `fcntl` works on Windows.

**Verification of both backends**

| Check | Windows (`msvcrt`) | Linux via local WSL, Python 3.14.4 (`fcntl`) |
|---|---|---|
| mypy strict, normalized error set vs HEAD | identical (38) | identical (38, `--platform linux`) |
| Cross-process probe: second process, non-blocking acquire while held | `False` | `False` |
| Second process, blocking with a 0.3 s timeout while held | `False` (timeout honoured) | not run: blocking `flock` has no timeout, by design |
| Non-blocking acquire after the holder releases | `True` | `True` |

The probe is a throwaway script in the session scratchpad and was not committed. It loads `scratch.py` by path, and its lock files live in fresh `mktemp` dirs under the system temp dir and WSL `/tmp`. The full pytest suite ran only on Windows. On Linux, the `fcntl` backend was checked by the probe and by mypy, not by the pytest suite.

## Validation against HEAD `a58b9be`

| Check | HEAD | Before remediation | After |
|---|---|---|---|
| `ruff check .` | 5 | 8 | **4** (all HEAD baseline) |
| mypy strict (Windows) | 38 | 49 | **38** (same set as HEAD) |
| mypy strict (`--platform linux`) | 38 | not run | **38** (same set as HEAD) |
| Affected tests (`test_scratch`, `test_scratch_cleanup_contract`, `test_project_jobs`, `test_separate_jobs`, `test_local_cleanup`, `test_cleanup_invariants`, `test_job_create_dispatch_gating`, `test_master_job_store`, `test_error_sanitization`) | not run | not run | 148 passed |
| Full audiomind suite | not run | 2047 passed | **2047 passed** |

Remaining baseline, left untouched as required:
- Ruff: `services/demo_guard.py:287` N818; `tests/test_splitter_event_loop.py` I001 ×2 and F401.
- mypy: the same 38 errors in 10 files as HEAD.

`ruff format` is not enforced in CI. None of the edited hunks introduce new format differences; the 4 edited files still show their pre-existing format drift elsewhere in the file.

## Integrity

| Check | Result |
|---|---|
| HEAD / ahead count | `a58b9be…` / 21 (unchanged) |
| Staged changes | 0 |
| Original 80 entries | All present. 74 are byte-identical; 6 were intentionally edited (table above) |
| New entries | `docs/engineering/` only (this report and the audit report) |
| `DEVELOP_WORKTREE_TEST_AUDIT.md` | Preserved, with an addendum appended |
| `deploy/u1` | HEAD `c0f8c13` and its 5 untracked files unchanged |
| Branches / worktrees / stashes | Identical `git branch -v` checksum / 4 / 3 |
| Retention, cleanup, persistence, R2 keys, ownership, auth | Not modified |

Scratch left outside the repository and not deleted: the probe lock dirs `%TEMP%\lock-probe-*` and WSL `/tmp/lock-probe-*`, the `git archive` HEAD copy and the mypy caches (both in the system temp dir and the session scratchpad).

## Advisory (out of scope, not changed)

`ScratchManager._has_ownership` calls `owner.get(...)` on parsed JSON without checking that it is a dict. A well-formed but non-object owner file would raise `AttributeError` instead of returning `False`. This fix kept the existing semantics exactly.

Risk: item 6 (only static and type changes plus one exception rename). The suite and the cross-process probe cover them; no behaviour change is intended.
