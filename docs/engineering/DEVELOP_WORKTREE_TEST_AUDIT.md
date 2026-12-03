# Develop Working Tree Test Audit

Date: 2026-11-19 · Scope: uncommitted working tree of `develop` · Mode: read-only

## Verdict

**FAIL_WITH_REGRESSIONS** (static analysis only).

- Functional: **PASS**. 353/353 targeted tests and 2047/2047 full-suite tests pass, with 0 failures and 0 skips.
- Static: the working tree adds **4 new Ruff errors** (Ruff runs in CI) and **11 new mypy strict errors** compared with HEAD.
- No runtime regression was observed. The new static findings are dead assignments, exception naming, a reused variable with a different type, and platform-specific typing.

## 1. Preflight

| Check | Result |
|---|---|
| Branch | `develop` |
| HEAD | `a58b9be5da30b27b0c5cc93347141a3862c2b2d3` |
| Ahead of `waveia/develop` | 21 commits |
| Staged changes | 0 |
| Uncommitted entries | 80 (62 modified, 18 untracked; one untracked entry is the directory `docs/audits/`) |
| Content hashes | `git hash-object` for all 80 entries plus `docs/audits/BRIKMASTER_TECHNICAL_AUDIT.md` (81 hashes) |
| Stashes | 3 (untouched) |
| Worktrees | 4: main, `deploy/u1`, `brikmaster-rollback-77c04e8e` (detached), `tmp.U2TTXoXF04/head-bd643df` (detached) |
| `deploy/u1` | HEAD `c0f8c13`, 9 commits on top of `bd643df` (`3dccba9` to `c0f8c13`) |
| `deploy/u1` working tree | 5 pre-existing untracked files (`artifact_identity.py`, `job_fencing.py`, their tests, `docs/ARCHITECTURE_CONTRACTS.md`), recorded and not touched |

Test configuration (`apps/audiomind/pyproject.toml`): `asyncio_mode = "auto"`, `testpaths = ["tests"]`, `pythonpath = ["tests"]`. `apps/audiomind/.env` exists and settings load it, so the harness guards below are what keep tests away from real credentials.

## 2. Test safety assessment

`apps/audiomind/tests/conftest.py` isolates the suite before any test runs:

| Risk | Guard |
|---|---|
| Supabase | At import, `get_supabase_client` and `create_client` are replaced by sealed stubs. The autouse fixture `_never_talk_to_supabase` re-seals them per test. A failure to seal raises `RuntimeError` instead of continuing. |
| R2 | The autouse fixture `_never_touch_real_storage` makes `storage.get_s3_client()` raise `StorageError`. Uploads go only through the opt-in `stub_r2_upload` in-memory recorder. |
| LLM credentials | The autouse fixture `_never_read_real_llm_credentials` resets the key and base-URL fields to their defaults. |
| Local storage / sessions | Import-time redirect to `tempfile.mkdtemp` dirs. Per-test autouse fixtures point every storage dir and the session backend at `tmp_path`. |
| File cleanup | `test_local_cleanup.py` deletes only `tempfile.mkdtemp("test-scratch-")` dirs and their `-uploads`/`-outputs` siblings under the system temp dir. |
| Migrations | `test_dsp_jobs_migration.py` only parses SQL text against `JobRecord`. It has no driver and opens no DB connection. |
| DSP workers | Run locally on `tmp_path` audio. No remote effects. |

No real backend tests were swapped for mocks; the run used the suite's existing harness unchanged. No test is marked integration/live/network, and nothing was deselected.

Run flags: `PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`, `ruff --no-cache`, and `mypy --cache-dir` pointed at a session scratch dir. Nothing was written into the repository.

## 3. Results

### 3.1 Targeted tests: 353 passed

`test_job_store_durability_policy`, `test_job_store_create_contract`, `test_job_create_dispatch_gating`, `test_error_sanitization`, `test_retention`, `test_local_cleanup`, `test_cleanup_invariants`, `test_scratch`, `test_scratch_cleanup_contract`, `test_storage_contracts`, `test_upload_durability`, `test_master_r2_durability`, `test_master_job_store`, `test_session_backend` (janitor), `test_album`, `test_mix_preview`, `test_ownership`, `test_session_ownership`, `test_dsp_worker`, `test_dsp_jobs_migration`: **353 passed in 60.8 s**.

### 3.2 Full suite: 2047 passed

`pytest tests`: **2047 passed, 0 failed, 0 skipped, 15 warnings in 269.7 s**. The warnings are numpy/librosa `RuntimeWarning`/`UserWarning` on very short fixture signals in `test_upload_body_limit` and `test_songstarter_security`.

### 3.3 Ruff check (`ruff check .` runs in `.github/workflows/studio-ci.yml`)

Baseline is a `git archive HEAD` copy in a `mktemp -d` dir, checked with the same Ruff binary (0.16.10).

| | Errors |
|---|---|
| HEAD | 5 |
| Working tree | 8 |

Pre-existing at HEAD, still present: `demo_guard.py:287` N818, `tests/test_splitter_event_loop.py` I001 ×2 and F401.
Fixed by the working tree: `api/jobs.py:7` I001.
**New in the working tree:**

| File:line | Rule | Finding |
|---|---|---|
| `services/project_jobs.py:303` | F841 | `cleanup_result` assigned, never used |
| `services/project_jobs.py:395` | F841 | `cleanup_result` assigned, never used |
| `services/separate_jobs.py:315` | F841 | `cleanup_result` assigned, never used |
| `services/scratch.py:29` | N818 | `ScratchQuotaExceeded` lacks the `Error` suffix |

### 3.4 Ruff format check (not enforced in CI)

HEAD: 183 files would be reformatted. Working tree: 194. This is informational, because the repository does not enforce formatting.

### 3.5 Mypy strict (`[tool.mypy] strict = true`; not in CI)

| | Errors |
|---|---|
| HEAD | 38 in 10 files |
| Working tree | 49 in 12 files |

Comparing the normalized error sets (line numbers stripped) gives 11 new errors and 0 fixed:

| File:line | Error | Classification |
|---|---|---|
| `api/jobs.py:112` | `MasterJobResult` assigned to a variable typed `JobCreateResult` | Implementation (typing). `result` is reused for the async create result and the sync master result. Runtime is correct; the type checker can't follow it. |
| `api/jobs.py:127` | `JobCreateResult` has no attribute `success` | Follows from the line above, same root cause. |
| `services/scratch.py:73,75,93` (×5) | `fcntl` has no `LOCK_EX`/`LOCK_NB`/`LOCK_UN`/`flock` | Environment. The code branches on `os.name == "nt"`, and mypy on Windows resolves the Windows `fcntl` stub. On Linux (production) these would not appear. |
| `services/scratch.py:430` | Returning `Any` from a function declared `-> bool` | Implementation (typing). |
| `services/project_jobs.py` (×2) | Unused `type: ignore` | Implementation (typing hygiene). |
| `services/separate_jobs.py:317` | Invalid `type: ignore` comment (`# type: ignore[arg-type] - path to stems directory`) | Implementation. Mypy rejects the trailing text, so this comment does not suppress anything. |

## 4. Failure diagnosis

There are no failing tests.

| Finding | Regression? | Origin | Evidence |
|---|---|---|---|
| 3× F841 `cleanup_result` | Yes | Implementation | Absent at HEAD; present only in modified `project_jobs.py`/`separate_jobs.py` |
| N818 `ScratchQuotaExceeded` | Yes | Implementation | `scratch.py` is a new untracked file |
| 2× mypy in `api/jobs.py` | Yes (static only) | Implementation | Absent at HEAD; all tests pass |
| 6× mypy in `scratch.py` | Yes (5 of them environment-specific) | Implementation and environment | New file; `fcntl` errors depend on the platform |
| 3× mypy `type: ignore` hygiene | Yes | Implementation | Absent at HEAD |
| 4 Ruff errors at HEAD | No, pre-existing | Implementation | Present in the `git archive HEAD` copy |
| 38 mypy errors at HEAD | No, pre-existing | Implementation | Present in the `git archive HEAD` copy |

Ruff already fails at HEAD, so CI's Ruff step was red before these changes too. The working tree adds 4 errors and removes 1.

## 5. Final integrity

| Check | Result |
|---|---|
| HEAD | `a58b9be5…` (unchanged) |
| Ahead count | 21 (unchanged) |
| Staged changes | 0 |
| `git status --porcelain` | Identical to preflight (80 entries) |
| 81 content hashes | Identical to preflight |
| `deploy/u1` | HEAD `c0f8c13` and its 5 untracked files unchanged |
| Branches (`git branch -v`) | Identical checksum |
| Worktrees / stashes | 4 / 3 (unchanged) |

The only file this audit adds is this report, `docs/engineering/DEVELOP_WORKTREE_TEST_AUDIT.md`, which makes the status 81 entries. The `git archive` baseline copy and the mypy caches live in temporary directories outside the repository.

## 6. Recommended next step (not applied)

Before committing, clear the 4 new Ruff errors and the 11 new mypy errors. Use the `cleanup_result` values or drop them, rename `ScratchQuotaExceeded`, split the `result` variable in `api/jobs.py`, and fix or remove the `type: ignore` comments. Then repeat this audit.

## Addendum — 2026-11-19: static analysis remediation

The regressions listed in sections 3.3, 3.5 and 4 were fixed locally (no commit, nothing staged). See `DEVELOP_STATIC_ANALYSIS_REMEDIATION.md`.

- Ruff: 8 → 4 errors, all of them the HEAD baseline.
- mypy strict: 49 → 38 errors, the same set as HEAD on Windows and on `--platform linux`.
- Full suite: 2047 passed.
- The `fcntl` errors came from mypy not narrowing on `os.name`. The lock backend is now split by `sys.platform`; both backends were checked with a cross-process probe (Windows `msvcrt`, Linux `fcntl` via WSL).

Updated verdict for the working tree: **PASS_WITH_BASELINE_FAILURES**.
