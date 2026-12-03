# P1 — Local PostgreSQL + PostgREST Validation Report

Scope: validate the real persistence behaviour of **P0** (server-generated master id, INSERT, fail-closed 23505) and **E1** (conditional job writes) against a local PostgreSQL + PostgREST. Local only; no remote Supabase, no R2, no customer data, no production credentials.

Status: **P1 complete, pending your authorization for anything further.** P2–P6 not started.

---

## 1. Git state

| | Initial | Final |
|---|---|---|
| Branch | `develop` | `develop` |
| HEAD | `a58b9be5da30b27b0c5cc93347141a3862c2b2d3` | `a58b9be5da30b27b0c5cc93347141a3862c2b2d3` |
| `git status --porcelain` entries | 106 | 108 (+2 untracked, see §9) |
| Stashes | 3 | 3 |

No commit, push, merge, branch change, or deploy. No existing file was modified (see §9).

## 2. Files created (all new)

```
P1_LOCAL_POSTGRES_POSTGREST_REPORT.md
apps/audiomind/tests/integration/local_postgrest/
  docker-compose.yml
  sql/00_supabase_stubs.sql
  sql/01_assumed_tracks_masters.sql
  sql/12_20261005180000_repair_job_and_session_schema.harness.sql
  p1_local_support.py
  test_p1_local_masters.py
  test_p1_local_job_store.py
  evidence/  (logs, digests, schema dumps, pytest runs)
```

## 3. Local architecture

- Compose project **`bm-p1-local`** (own network `bm-p1-local_default`, own volume).
- `postgres:15.8-alpine` — `sha256:8b963ea3038c3b32182ee7f592ccde21242fa7c5fd9d1b72aa333c27f1bfc809` — container `bm-p1-local-db`, `127.0.0.1:54329→5432`.
- `postgrest/postgrest:v12.2.3` — `sha256:729bf65c733b73f5b52777f0e4b853f22ed73aa67a22d38269d289779b0a8401` — container `bm-p1-local-rest`, `127.0.0.1:30009→3000`. Server header observed: `postgrest/12.2.3`.
- Observed server: `PostgreSQL 15.8 on x86_64-pc-linux-musl`.
- Isolation verified (`evidence/isolation.txt`): both `PortBindings` have `HostIp: 127.0.0.1`; `netstat` shows LISTENING only on `127.0.0.1:54329` and `127.0.0.1:30009`; before P1 there were no containers, compose projects or volumes on this Docker host.
- Clients: tests use `postgrest.SyncPostgrestClient` (postgrest-py 2.32.0, already installed) with a locally-signed `service_role` JWT. `conftest.py` and its Supabase seal were not touched.
- Tests run only with `BM_LOCAL_PG=1`; otherwise they skip (`20 skipped`), so the regular suite needs no Docker.

**Not claimed:** equivalence with Supabase Hosted (versions, roles, grants, auth, PostgREST config).

Reproduce:
```
cd apps/audiomind/tests/integration/local_postgrest && docker compose up -d --wait
cd apps/audiomind && BM_LOCAL_PG=1 .venv/Scripts/python -m pytest tests/integration/local_postgrest -v
```

## 4. Schema: verified vs stubbed vs assumed

Applied in this order by the postgres entrypoint (`ON_ERROR_STOP=1`):

| Order | Source | Classification |
|---|---|---|
| 00 | `sql/00_supabase_stubs.sql` | **STUB** (Supabase-provided objects) |
| 01 | `sql/01_assumed_tracks_masters.sql` | **ASSUMED** |
| 10 | `supabase/migrations/20260930183000_create_dsp_jobs.sql` | **VERIFIED** (repo, read-only mount) |
| 11 | `supabase/migrations/20261002230400_create_sessions.sql` | **VERIFIED** (repo) |
| 12 | `sql/12_…harness.sql` | **REPO, TRUNCATED** — see §5 |
| 13 | `supabase/migrations/20261005220000_add_masters_status_column.sql` | **VERIFIED** (repo) |
| 14 | `supabase/migrations/20261008120000_create_project_document.sql` | **VERIFIED** (repo) |
| 15 | `supabase/migrations/20261008140000_create_project_documents.sql` | **VERIFIED** (repo) |

Dependencies found by inspection before running: migration 13 `ALTER`s `public.masters` (no migration creates it) → masters must exist first; migrations 14/15 need `auth.users` and `auth.uid()`.

**Stubs (S):**
- S1 `auth.users` — single `id uuid` PK column.
- S2 `auth.uid()` — returns the JWT `sub` claim from PostgREST GUCs.
- S3 roles — `anon`, `authenticated`, `service_role` (`BYPASSRLS`), `authenticator` (LOGIN, used by PostgREST).
- S4 default privileges — ALL on public tables/sequences/functions to the three API roles; RLS decides row access.

**Assumptions (A):**
- A1 `public.tracks` — no `CREATE TABLE` exists in the repo. Stub with `id`, `user_id`, `status` only.
- A2 `public.masters` — `CREATE`, indexes, RLS and policy copied verbatim from `docs/evidence/reports/REPORT_FASE_5.md:61-106`. Documentation, not a migration; **not verified against production**.
- `track_events` — not created (DDL absent everywhere). The worker's `log_track_event` fails and is swallowed with a warning, as it would against any database without that table.

Schema dump: `evidence/schema_and_versions.txt` (`masters_pkey PRIMARY KEY (id)`, `dsp_jobs_pkey PRIMARY KEY (job_id)`).

## 5. Finding: repository migration 20261005180000 fails on PostgreSQL

First init attempt aborted (`evidence/db_init_attempt1_FAILED.log`):

```
psql:.../12_20261005180000_repair_job_and_session_schema.sql:163: ERROR:  syntax error at or near "column"
```

Cause, in Part 3 ("verify, loudly") of the committed file (`8f2dbc9`, unmodified locally):
- `) as required(column)` (line 144) — `COLUMN` is a reserved keyword.
- `string_agg(required.tbl || '.' || required.col, ...)` references `required.tbl`, which is never defined; fixing only the keyword would still fail.

Parts 1–2 (dsp_jobs columns, sessions recreate) execute before the error. Under `psql -v ON_ERROR_STOP=1` the file aborts at Part 3.

Harness handling (no existing file touched): `sql/12_…harness.sql` is the repo file truncated before the Part 3 line; Parts 1–2 identical (`evidence/migration_12_harness_patch.diff` shows only lines 124–163 removed). The columns Part 3 was meant to check are covered by the tests (`probe` reads every write column; schema dump).

The failed first attempt left a partially initialized volume `bm-p1-local_bm_p1_pgdata`. It was **not deleted** (no authorization); the working stack uses `bm-p1-local_bm_p1_pgdata_v2`.

Implication (not verified, no remote access): this migration cannot have been applied verbatim to any PostgreSQL by a stop-on-error runner. Production state for these tables must be confirmed by the owner.

## 6. P0 results (`test_p1_local_masters.py`)

| Requirement | Test | Result |
|---|---|---|
| PK of `masters.id` | `test_masters_id_is_the_primary_key` → `PRIMARY KEY (id)` | PASS (on assumed DDL) |
| Real INSERT | `test_insert_master_record_performs_a_real_insert` | PASS |
| Duplicate UUID → real 23505, original unchanged | `test_duplicate_uuid_raises_real_23505_and_leaves_the_original_untouched`: `APIError.code == "23505"`, message names `masters_pkey`, row identical (independent psql read), count 1 | PASS |
| No UPSERT in persistence path | `test_persistence_path_contains_no_upsert_on_masters` (source inspection) | PASS |
| Worker end-to-end, server id | `test_worker_persists_a_row_under_the_server_generated_id`: uuid4 id, row persisted, `tracks.status='completed'` | PASS |
| Worker collision fails closed | `test_worker_collision_fails_closed_against_the_real_primary_key`: `success=False`, victim row unchanged, caller track `error` | PASS |

Storage (Supabase Storage upload/signed URL) and audio download are stubbed: out of P1 scope. Audio is synthetic sine waves.

## 7. E1 results (`test_p1_local_job_store.py`)

| Requirement | Test | Result |
|---|---|---|
| Conditional UPDATE on live job | `test_update_on_a_live_job_succeeds_merges_meta_and_renews_the_lease` | PASS |
| Non-existent job | `test_update_on_a_missing_job_is_rejected_and_creates_nothing` | PASS (REJECTED) |
| Terminal job | `test_terminal_job_rejects_update_and_heartbeat_and_stays_unchanged` (heartbeat has no pre-read → server status filter alone) | PASS |
| Expired lease | `test_expired_lease_is_rejected_by_the_server_side_filter` | PASS |
| NULL lease | `test_null_lease_on_a_processing_job_counts_as_live` | PASS |
| Real PostgREST `or` filter | `test_live_lease_or_filter_semantics_on_real_postgrest` (null/future returned, past excluded) | PASS |
| Pre-read→write expiry race | `test_expiry_between_pre_read_and_write_is_caught_by_the_server` | PASS |
| Terminal write vs late writer | `test_terminal_write_closes_the_window_for_a_writer_that_read_live` | PASS |
| Persistence errors | `test_unreachable_postgrest_is_reported_as_failure` (WRITE_FAILED / ERROR; `get()` → None, pre-existing), `test_rejected_jwt_is_an_error_not_a_lost_lease` (ERROR) | PASS |
| Concurrency | `test_two_writers_both_succeed_and_a_meta_merge_is_lost` | PASS — documents the limitation |

Runs: `evidence/pytest_run1.log` … `pytest_run4_after_format.log` — **20 passed** in each of 4 runs; `20 skipped` without `BM_LOCAL_PG`. Ruff check and format: pass.

### What E1 does and does not guarantee (observed)

Guaranteed by the server-side filter (`status='processing' AND (lease IS NULL OR lease > now)`):
- No write lands on a terminal job or an expired lease, even if the Python pre-read saw it live.

**Not provided (E1 has no fencing and no exclusive claim):**
- Two workers holding the same live job both get `SUCCESS`.
- `meta`/`result` merge is read-then-write: a concurrent writer's key is lost (reproduced deterministically).
- A NULL lease on a `processing` row counts as live indefinitely.
- Lease comparison uses the worker's clock (`_now()` in the filter string), not the database clock.

### Additional finding: RLS denial looks like lost authority

`test_rls_denial_with_anon_role_is_indistinguishable_from_not_live`: `dsp_jobs` has RLS enabled and no policies. A client using the anon role sees zero rows, so `update`/`heartbeat` return **REJECTED** (same as a lost lease), not ERROR. A misconfigured key would silently look like lost job authority. Production uses the service role (per code); this is a diagnosability risk, not an exploit.

## 8. Independent review

Independent verifier (read-only on the workspace; probes in an external scratch copy). **No blockers; all claims PASS.**

| Claim | Verdict | Evidence |
|---|---|---|
| C1 migration 12 failure + harness copy | PASS | Failure log confirmed; `head -n 123 <repo file> \| cmp` → byte-identical (CRLF) |
| C2 masters DDL verbatim, tracks stub, labelled | PASS | Matches `REPORT_FASE_5.md` 61–74 and 90–105 (trailing whitespace only) |
| C3 ports 127.0.0.1 only, isolated project/network | PASS | Live `docker inspect` |
| C4 20 tests pass and are sensitive | PASS | Mutations, each caught: `.insert`→`.upsert` (3 tests fail); swallow 23505 (2); drop lease `or_` filter (2); drop status filter (2) |
| C5 no fencing/exclusivity claims | PASS | Only negations; lost-merge test deterministic |
| C6 failures not hidden; RLS finding accurate | PASS | `dsp_jobs` relrowsecurity=t, 0 policies, anon not BYPASSRLS |
| C7 skip without env var; no tracked file modified | PASS | 20 skipped; only 2 new untracked entries |

Overall verifier verdict: **PASS WITH LIMITATIONS**.

Evidence gap (medium): the mutation-probe output was not persisted to `evidence/`. Only test names and fail counts were observed; assertion text and exit codes were not captured. Re-running the mutations with persisted output needs separate authorization.

Advisories (not blockers):
1. Masters tests run as `service_role` (bypasses RLS): the masters policy and the `auth.uid()` stub are not exercised.
2. `tracks` stub has RLS off and S4 grants give anon ALL on public tables — stub fidelity gap, not Hosted parity.
3. Leftover volume `bm-p1-local_bm_p1_pgdata` from the failed first attempt.
4. Worker tests stub Storage/download/upload; only PostgREST and PK paths are real.
5. Running pytest regenerates gitignored `__pycache__` in the harness dir.
6. Migration `20261005180000` defect is a real repository defect, not a harness bug.

Verifier scratch kept (not deleted, per the no-deletion rule): `C:\Users\brik3\AppData\Local\Temp\tmp.8YW0qfZKhE`.

## 9. Out-of-scope check

- Branch `develop`, HEAD `a58b9be…` unchanged; branch list identical; 3 stashes unchanged.
- `git diff` (tracked files) SHA-256 identical before and after P1 → **no existing file modified**, the 106 pre-existing entries untouched.
- `git status` diff vs initial snapshot: exactly two new untracked entries: `P1_LOCAL_POSTGRES_POSTGREST_REPORT.md` and `apps/audiomind/tests/integration/`.
- No dependency installed or updated; no remote access; no migration run outside the local container; no commit/push/merge/deploy; no `docker compose down -v`; no volume, container image, file, stash, branch or worktree deleted.
- Docker: only the two authorized images were pulled. Recreating the db container after the failed first attempt replaced that stopped container (its logs saved in `evidence/db_init_attempt1_FAILED.log`); its volume was kept.

## 10. Limitations and risks

1. `masters` and `tracks` DDL are assumptions; P0 results prove code behaviour against a real PK, not the production table.
2. Supabase stubs (auth, roles, grants) are minimal; no claim of Hosted equivalence. PostgREST/PG versions of Hosted are unknown.
3. Repo migration `20261005180000` does not run on PostgreSQL as committed (§5). Production schema provenance for `dsp_jobs`/`sessions` is unverified.
4. `track_events` DDL absent; not exercised.
5. Supabase Storage not exercised.
6. E1 limitations in §7 remain open; they are inputs for P2, not fixed here.
7. Leftover partial volume `bm-p1-local_bm_p1_pgdata` kept on purpose; cleanup needs your authorization.

## 11. Environment left running

Containers `bm-p1-local-db` and `bm-p1-local-rest` are running; volumes `bm-p1-local_bm_p1_pgdata` (failed attempt) and `bm-p1-local_bm_p1_pgdata_v2` (active) are preserved. Docker Desktop was started for P1 and is still running. Nothing was torn down.
