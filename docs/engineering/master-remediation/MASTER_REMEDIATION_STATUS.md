# Master Remediation Status

Updated: 2026-11-19 (final verification of Blocks 1 and 3) · Branch `develop` @ `a58b9be` · 0 staged · no commits

**Overall: IN PROGRESS. `MASTER_REMEDIATION_COMPLETE` has not been reached.**

## Blocks

| # | Block | State | Report |
|---|---|---|---|
| 1 | Ownership and asset protection | **CLOSED** after final verification on the combined tree. The final verification found F2 (master payload bypass); it was fixed and rechecked, see below. A1 implemented. | `01_OWNERSHIP_RETENTION.md`, `01b_ROUTE_OWNERSHIP_PORT.md`, `01c_STUDIO_AUTH_PORT.md`, this file |
| 2 | Job durability and recovery | **E1 CLOSED** (conditional writes, 2026-11-19). E2–E8 not started: each needs explicit authorization | this file (section "Block 2 / E1") |
| 3 | Scratch and local cleanup | **CLOSED**: final verification on the combined tree found no blocker | `03_SCRATCH_LOCAL_CLEANUP.md` |
| 4 | R2 persistence and publication | Not started | — |
| 5 | DSP and orchestration | Not started | — |
| 6 | Integration and security tests | Not started | — |
| 7 | Consolidation | Not started | — |

No report exists for a block that has not been executed.

## Final verification (2026-11-19)

The user authorized it on 2026-11-19 and confirmed the earlier ownership, A1 and cleanup work. Develop keeps its current D2 contract for legacy sessions, and the deploy/u1 policy is not imported.

### Independent review

A read-only reviewer checked the current combined tree.

Passed:
- **Route ownership:** every `{session_id}`/`{job_id}` route, in-body session ids and the SSE events route are guarded before any file or R2 access. Job owners are bound in the same `store.create` call.
- **A/B and legacy:** A-on-A, B-on-A, anon-on-A, A-on-legacy (404), anon-on-legacy (allowed by D2), no auto-claim, and foreign and missing return the same response.
- **A1 and I1–I4:** only `completed` releases `meta.r2_key`. Malformed data marks the source incomplete, so the verdict is UNKNOWN, never UNREFERENCED.
- **Block 3:** removal happens only for the execution directory itself, after 9 gates. Upload originals are never removed. `_is_session_reference_file` allows only the session's own reference file.
- **Studio:** `needsAuthorizedFetch` compares the parsed origin and path.

### F2: master payload bypass — CLOSED

Verified by independent review and in-place RED/GREEN (user decision, 2026-11-19). Native RDD review: **NOT RUN**, pending a scoped review. RDD did not approve this change.

- **Defect:** `_authorize_master_payload` (`api/jobs.py`) validated normalized copies of `input_audio_url` (stripped and lowercased) and `input_storage_path` (`lstrip("/")`). The worker and storage3 read the raw strings.
- **Exploit:** a signed-in user could make the worker read another user's original and receive a signed master URL, using any of:
  - a case or whitespace variant of the URL (`HTTP://…`, `" http://…"`);
  - a leading `//` on the path (storage3 treats it as a URL host and drops it);
  - control characters inside `..` (yarl deletes tab, newline and CR, so `.\t.` becomes `..`).
- **Fix:**
  - The raw URL must start with exactly `http://` or `https://`.
  - The path must have no leading or trailing whitespace and no leading `/`, and its segments come from `path.split("/")`.
  - Both fields reject C0 control characters and DEL (`_has_control_char`).
- **RED:**
  - Before the first correction, 9 cases failed against the repository code, including the 8 that remain.
  - Before the second correction, 6 control-character cases failed.
- **GREEN:** `tests/test_master_job_ownership.py` passes 40 tests, with 14 new cases in `test_audio_url_the_worker_would_not_treat_as_http_is_404` and `test_storage_path_not_read_verbatim_is_404`.
- **Recheck:** the reviewer confirmed the first-round variants were fixed and found the control-character spelling, which the second correction closed. No third round was run, per the correction bounds. Its cases are the 6 RED tests above.
- **Out of scope:** a trailing-whitespace `http://…` URL is still fetched as HTTP by the worker. That is the documented SSRF residual, not a storage read.

## Block 2 / E1: conditional job writes — CLOSED (2026-11-19)

Authorized by the user on 2026-11-19 after the read-only phase 2.0 audit. Only E1 was implemented.

- **Contract:**
  - `JobStore.update` and `heartbeat` return `JobWriteResult` with status `SUCCESS`, `REJECTED` or `ERROR`. They apply only while the job is live: `processing` with an unexpired lease. A null lease counts as live, matching `is_stale`.
  - `REJECTED` means the job is missing, terminal or stale, or the conditional UPDATE matched 0 rows. Nothing changes.
  - `ERROR` means an infrastructure failure, a failed read, or an unverifiable response. The previous record is never returned.
- **Store:**
  - `InMemoryJobStore` checks and writes under a lock.
  - `SupabaseJobStore` sends `UPDATE … eq(job_id) eq(status,'processing') or(lease_expires_at.is.null, lease_expires_at.gt.<now>)` and treats an empty `representation` as `REJECTED`.
- **Callers** (`mix_jobs`, `agent_jobs`, `project_jobs`, `separate_jobs`, `dsp_worker`):
  - A run starts only after a `SUCCESS` start write; in `dsp_worker`, after a `SUCCESS` heartbeat.
  - A mid-run `REJECTED` raises `JobWriteRejectedError`. Mix stops before the R2 upload.
  - A mid-run `ERROR` on progress is tolerated.
  - Final writes go through `finish_job`, which logs `REJECTED` and `ERROR`.
  - Heartbeat loops stop on `REJECTED` and retry on `ERROR`.
- **Changed existing tests (not weakened):**
  - `test_heartbeat_resurrects_a_stale_job` pinned a defect (scenario J). It is inverted to `test_heartbeat_does_not_resurrect_a_stale_job`.
  - `test_unknown_job_update_is_a_no_op` now asserts `REJECTED` and that no row was created.
  - `test_heartbeat_loop_refreshes_then_stops` now starts from a live lease. It used an expired one, which relied on resurrection.
- **RED:** 67 of the 68 new tests in `tests/test_job_store_conditional_writes.py` failed before the change. The one that passed pins existing behaviour: a progress `ERROR` must not fail a mix.
- **GREEN:**
  - 68/68 new tests pass.
  - Affected job files: 716 passed.
  - Full suite: **2457 passed**, 0 failed (293.8 s), that is 2389 plus 68.
  - mypy: 38/38, unchanged.
  - Ruff: the same 4 baseline errors.
- **Independent verification:** a read-only verifier found no blocker (273 targeted tests, plus probes for the filters, the outcome mapping and a 20-thread terminal race). Native RDD review: **NOT RUN**.
- **Limitations:**
  - **Mock-only for Supabase.** The Supabase cases run against an in-process fake that evaluates the filters. Real PostgREST/Postgres semantics (row locking, READ COMMITTED re-evaluation, `or` parsing) are not demonstrated. That needs an integration test against a real database.
  - **Not distributed fencing.** There is no lease token and no attempt id. Two writers that both see the job live can interleave non-terminal writes. `result`/`meta` merges still read then write, so a concurrent merge can be lost; each job has one writer today.
  - **Publish is not checked against liveness everywhere.** Project, agent and master runners upload and register outputs before their final write, so a job that went stale mid-run still publishes and the final write is only logged as `REJECTED` (E2).
  - **No retry and no reaper.** A final-write `ERROR` is not retried. The row stays `processing` until its lease expires and readers report error (E4).
  - **Mix callback.** The DSP keeps running after a rejection (no cancel, E7). `mix_engine._report` swallows callback exceptions, so mix stops only at the upload checkpoint. A mid-run rejection still calls `_mark_mix_failed`.
  - **Long queue waits.** A job queued longer than its lease before it starts is no longer run.
  - **Clock.** The lease predicate uses the app clock. Skew across instances is not handled (single container today).
- **Not authorized and not done:** E2–E8, migrations, claim RPC, lease tokens, queues, schema changes, Studio/Worker changes. E1 does not authorize a real pilot.

## Tests (combined tree, 2026-11-19, after F2)

| Check | Result | vs HEAD a58b9be |
|---|---|---|
| Full audiomind suite `pytest -p no:cacheprovider -q tests` | **2389 passed**, 0 failed (306.97 s). Before F2: 2375 passed | no regressions; +14 F2 cases |
| Focused ownership `test_master_job_ownership`, `test_route_ownership_matrix`, `test_job_access`, `test_dsp_worker`, `test_master_job_store` | 286 passed | — |
| Reviewer ownership set (8 files) / retention and cleanup set (7 files) | 312 / 190 passed | — |
| mypy `--strict` win32 / `--platform linux`, no cache | 38 / 38 errors in 10 files | unchanged count |
| Ruff `check --no-cache .` | 4 errors: `demo_guard.py` N818 + 3 in `test_splitter_event_loop.py` | all 4 present at HEAD (verified with the HEAD file on stdin) |
| Studio `vitest run` | 297 passed, 3 failed (26 files) | the 3 failures (`logTrackEvent.test.ts`) fail on the base too |
| Studio `tsc --noEmit` / `eslint src` | 2 errors / 0 errors, 46 warnings | tsc errors are the base's (`client.test.ts` TS18048) |

## Risks open

- **Mock-only:** A/B isolation and F2 were shown against fake Supabase, fake job stores and storage3's own path parser. Real JWT validation, RLS and storage path handling are not demonstrated (Block 6). `next build` was not run.
- **Contract:** owned resources require a bearer. An expired bearer gets 401, even for the owner. The backend and Studio halves must ship together.
- **Direct callers:** `dsp_worker.execute_master_job` direct (non-HTTP) callers are not scoped. `dsp_worker.py:549` re-creates a missing master job with no `user_id`, which makes it visible to anonymous callers (edge case).
- **D2:** anonymous and legacy sessions stay open to anyone holding the id, by user decision for the multi-developer develop environment.
- **SSRF:** the worker fetches any http(s) `input_audio_url` server-side. This predates the port and is not addressed on develop.
- **Retention:** `retention.evaluate_key` has no production caller yet, so I1–I4 guard no real deletion today. Its inventory misses albums, beats, `masters`/`tracks` and unlisted result fields (Block 4). The Supabase session load reports complete after dropping rows.
- **Block 3 residuals:** `mark_persisted` is the caller's word, unregistered children cannot be detected, orphans need an operator, and Windows rmtree is not symlink-safe.
- **Native review (RDD): NOT RUN.** RDD was enabled for this clone on 2026-11-19. Without commits, its candidate is the whole multi-developer working tree (75+ files). The user decided on 2026-11-19 not to run it over the whole tree and not to create commits just to narrow it. F2 is accepted on the independent review plus RED/GREEN. A scoped native review is still pending, and no RDD approval exists for F2.

## Pending decisions

None open. F2 accepted by the user on 2026-11-19 on the independent review; a scoped native RDD review stays pending for when a reviewable unit exists.

## Next allowed block

Block 2, only with explicit user authorization. Its fencing in Supabase still needs S10 approval.

## Working-tree delta

- 103 status entries (76 modified, 27 untracked). The 103rd is `.gitignore` (`.atl/`), added by `gentle-ai skill-registry refresh` on 2026-11-19.
- F2 changed only `apps/audiomind/src/audiomind/api/jobs.py` (already modified) and `apps/audiomind/tests/test_master_job_ownership.py` (already untracked). No entry was added or removed.
- **Limitation:** the original 80-entry list from before this remediation was never saved, only a hash of its diff. So "all original entries are present" cannot be demonstrated. A complete status list was saved on 2026-11-19 as the reference from now on. No tracked file shows as deleted.
- **Correction (2026-11-19):** an earlier version of this line said the deploy/u1 untracked files and the 4 worktrees were unchanged. That was wrong: a `%TEMP%` cleanup had already deleted the directories of the 3 secondary worktrees (deploy/u1, rollback-77c04e8e, head-bd643df), which `git worktree list` still shows as `prunable`. Branch `deploy/u1` (c0f8c13) and the 3 stashes are intact. The 5 deploy/u1 untracked files (D-A/D-B/D-C) were recovered byte-exact from the session transcript into a copy outside the repo. The rollback worktree's uncommitted `wrangler.jsonc` change is lost. No prune was run.
- E1 added one untracked file (`apps/audiomind/tests/test_job_store_conditional_writes.py`) and modified 8 files, plus this document, that were already in the status list. Status: 104 entries (76 modified, 28 untracked).
