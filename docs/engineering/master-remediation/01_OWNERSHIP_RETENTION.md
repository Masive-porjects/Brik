# Block 1 — Ownership and Asset Protection

Date: 2026-11-19 · Branch `develop` @ `a58b9be` (uncommitted working tree) · No commits, nothing staged

## Verdict

**CLOSED.** No blocker remains. The route-ownership blocker was resolved by porting into develop (user decision, 2026-11-19): backend in `01b_ROUTE_OWNERSHIP_PORT.md`, Studio bearer in `01c_STUDIO_AUTH_PORT.md`. The combined tree passed the full suite and an independent verification. Its one blocking finding (F1) was fixed and rechecked. Decision A1 was approved and implemented: a job in `error` keeps protecting its input. What was shown only with mocks is listed at the end of the combined-verification section.

Guarantee under test: *"Metadata desconocida nunca concede acceso ni habilita eliminación."*

## A. Discovery: what the code actually does

A read-only explorer mapped this block; the parent spot-checked the evidence.

| Area | Finding | Class |
|---|---|---|
| Session/job routes | About 25 routes do a bare `sessions.get(session_id)` and take no identity: `api/mastering.py` (14 routes: process, prerender, reference, audio, metrics, download…), `api/splitter.py` (4), `api/music_info.py:38`, `POST api/mix.py:208`, `api/agent.py` (3), and in `api/jobs.py` the submits plus every job GET, which take only `job_id`. Anyone who knows an id can read or download another user's masters and stems, or mutate the session. | **BLOCKER** (decision) |
| Reference upload | `api/mastering.py` `upload_reference_file` unlinked whatever path `session.reference_path` held. A corrupt value pointing at the original deleted the user's audio (reproduced, RED). | DEFECT → fixed |
| `services/retention.py` | Malformed record shapes were skipped silently, which turned "unreadable" into UNREFERENCED (authorization to delete). Any status other than the exact `"processing"`, and an expired lease, released a job's input. | DEFECT → fixed |
| `ScratchManager._has_ownership` | A non-object JSON root (list, string, number, null) raised `AttributeError` instead of denying. `_write_state` re-read the owner file without re-validating it. It failed closed only by accident of the callers' exception handling. | RISK → fixed |
| Supabase session load | `SupabaseSessionBackend.load_all` drops unreadable rows and still reports a complete load. Pruning stays safe because dropped rows never reach the digest/delete set, but a future R2 janitor that builds `SessionInventory(complete=True)` from it would lose those rows' references. | RISK (latent) → documented, not changed |
| `require_owner` (`api/ownership.py`) | An exact owner match is required. A legacy/unowned session is visible only to anonymous callers, and an authenticated user gets 404. No auto-claim anywhere. | OK |
| Session TTL janitor (`demo_guard.prune_expired_sessions`) | Any reference, malformed structure or inspection error keeps the session. It only drops in-memory entries and never deletes files. | OK |
| `FileSessionBackend` | A corrupt file or non-dict root returns unknown, and pruning is deferred. | OK |
| Projects / albums | Filtered by `user_id` + RLS; album `owner_id` is stamped by the server. | OK |
| `local_cleanup._is_temporary`, `_has_active_consumers` stub, gate 7 vs `batch.py` swallowing an R2 failure | Fail-open predicates, currently masked by other gates. | Moved to Block 3 |

## B. Design: invariants

1. **I1:** Owner metadata grants scratch ownership only when it is a JSON object carrying the exact, non-empty, string token. Every other shape is unknown and denies. Denial never raises into a deletion path.
2. **I2:** Retention returns UNREFERENCED only when every source was read in full *and every record could be read*. An unreadable record (wrong shape, non-string key, unsortable keys, missing attribute) makes its source incomplete, so the verdict is UNKNOWN unless a confirmed reference exists elsewhere.
3. **I3:** Only `completed` releases a job's input. Each of these keeps it: `error` (decision A1: a failure is not evidence that the input is disposable, rule 13), an unknown status, a casing variant, a missing status and an expired lease (rule 15).
4. **I4:** Replacing a reference deletes only the file this route wrote: `{upload_dir}/{session_id}_reference{.wav|.mp3}`, as a regular, non-symlink file. Any other value of `reference_path` stays on disk and is logged (`REFERENCE_PREVIOUS_KEPT`).

No schema, migration, key, public-contract or infrastructure change was needed.

## C. Implementation

| File | Change |
|---|---|
| `src/audiomind/services/retention.py` | `_MalformedRecordError`, `_key_value` (None or blank means absent, a non-string means malformed), `_optional_mapping`, and per-record `_collect` (any read failure marks the source incomplete). `_job_is_active` now uses `_TERMINAL_JOB_STATUSES` (mirrors `job_store.TERMINAL_STATUSES`). Preset entries without a readable `r2_key` are malformed. The `evaluate_key` signature is unchanged; `now` is kept but no rule depends on it any more. |
| `src/audiomind/services/scratch.py` | `_owner_matches()` is used by `_has_ownership` and to re-validate in `_write_state`. A mismatch raises `ScratchConfigurationError`, which `_finish_execution` logs; nothing is deleted. |
| `src/audiomind/api/mastering.py` | `_is_session_reference_file()` guards the replace unlink. `_REFERENCE_SUFFIXES` is shared with `_validate_reference_suffix`. |
| `tests/test_retention.py` | +27 test cases. **One existing assertion changed:** `test_evaluation_time_is_an_input_not_the_system_clock` asserted that an expired lease gives UNREFERENCED, which contradicts rule 15. It now asserts REFERENCED. |
| `tests/test_scratch.py` | +16 cases: 8 malformed owner files × {ownership check, reap}. |
| `tests/test_reference_external.py` | +2 cases: previous path = the original; previous path outside `upload_dir`. |

RED was observed before each fix: 21 + 4 (retention), 8 (scratch), 2 (reference) failing tests.

## D. Validation

| Check | Result |
|---|---|
| Block tests (`test_retention`, `test_scratch`, `test_scratch_cleanup_contract`, `test_reference_external`, `test_upload_body_limit`, `test_local_cleanup`) | all passing |
| Full audiomind suite | **2090 passed**, 0 failed, 0 skipped (2047 + 43 new) |
| Ruff | 4 errors, all of them the HEAD baseline |
| mypy strict | 38 errors, the same set as HEAD, on win32 and `--platform linux` |
| Studio/backend contract | Unchanged: no response shape, status code, route or key changed. The reference route still returns 200 with the same body. |
| Independent review | Adversarial verifier: **PASS, no blockers**. It ran its own probes (traversal, `..` in session_id, symlinks, case-insensitive paths on Windows, mixed-type keys). Two of its advisories (unreadable preset entry, an exception escaping the per-record read) were fixed and pinned by tests. The third (`local_cleanup._is_temporary`) was moved to Block 3. |

## E. Acceptance

- **Invariants demonstrated:** I1–I4, by the tests listed above. Retention is a pure predicate that nothing in `src/` calls yet, so I2 and I3 are shown at the predicate level only.
- **Residual risks:**
  - The Supabase session load reports complete after dropping rows (latent). Any future janitor must not treat it as a complete inventory. This is a requirement carried into Block 4.
  - The Windows case-insensitive equality of the reference path was verified on Windows only.
- **Pending dependency:** the BLOCKER below.

## Blocker resolution and combined verification (2026-11-19)

The blocker (session/job ownership on develop) was resolved by porting into develop, adapted to develop's `owner_id` + `require_owner` (D2) model. No schema change, no SQL, no commits; `deploy/u1` untouched.

| Check (combined tree) | Result | vs HEAD a58b9be |
|---|---|---|
| Full audiomind suite | **2375 passed**, 0 failed (after A1) | no regressions |
| mypy strict win32 / linux | 38 / 38 | identical normalized set |
| Ruff | 4 | HEAD has 5; current set is a subset (jobs.py I001 fixed) |
| Studio vitest | 297 passed, 3 failed | the 3 failures (`logTrackEvent.test.ts`) fail on the base too |

**Independent verifier (combined code, sealed probes, no network):**

- **F1 (fixed).** `POST /api/jobs/master` could read another user's original. Two inputs did it: a non-http `input_audio_url`, and an `input_storage_path` containing `:`, which the download strips. RED: 6 failing tests. Fix: in `api/jobs.py` `_authorize_master_payload`, `input_audio_url` must be http(s), and `:`, `%` and `\` are rejected in the storage path. GREEN, and the verifier's own probe now gives 404 with no download in all 3 cases.
- **I2 gap (fixed).** A terminal job with malformed `meta` read as UNREFERENCED. `meta` is now validated whatever the status. RED: 6 failing cases, now GREEN.
- **A1 (resolved by user decision, 2026-11-19).** "los jobs con status=\"error\" deben seguir protegiendo su archivo de entrada." `services/retention.py` now has `_INPUT_RELEASING_JOB_STATUSES = {"completed"}` and `_job_holds_input`. This is deliberately narrower than `job_store.TERMINAL_STATUSES`, which stays as it is because it only governs the lease. RED: 3 cases of `test_error_job_keeps_its_input_protected` (live, expired and no lease). The old test `test_error_job_without_result_reference_is_not_protected_by_history` asserted the opposite and was replaced. `test_completed_job_input_policy_is_unchanged` pins the completed-job policy. Now GREEN, and the verifier's cleanup probe passes 45/45. Search for contradicting predicates: `job_store.TERMINAL_STATUSES` covers only the lease, and `demo_guard.prune_expired_sessions`, `local_cleanup` and `scratch` don't release anything on a job error. Nothing else contradicts the rule.
- **A2 (documented in 01b).** Routes now validate `Authorization`: an expired bearer gets 401, and so does the owner.
- **A3.** `test_route_guards_static.py` does not cover body-addressed routes (chat, jobs/master, album). The matrix and master tests do cover them behaviourally.
- **A4.** Encoded traversal in the storage path. Closed by F1 (`%` is rejected).
- **A5.** mix and agent paths call `evaluate_and_clean` on `outputs/`. Only gate 1 protects them; it does today, as probed.
- **A6.** The retention inventory does not cover albums, saved beats, or Supabase `masters`/`tracks`. Carried into Block 4.
- Studio sends a bearer on every private route, with documented exceptions (anonymous demo, presigned URLs, blob: URLs). Vitest on client, authMedia and useAuthorizedMediaUrl: 151 passed.
- No `type: ignore`, `noqa` or exclusion was added to hide errors. The new suppressions are deliberate broad excepts, plus test-only malformed inputs.

**What was only validated with mocks:** A/B isolation runs against fake Supabase and job stores. Real Supabase JWT validation, RLS, and storage-server path handling are not demonstrated. `next build` of Studio was not run.
