# P1.2-C: Migration Validation Report

## 1. Overall verdict

**The repository migration chain is NOT deployable as-is.** The repair
migration `20261005180000` can **destroy session data**.

| Finding | Status | Evidence |
|---|---|---|
| `20261005180000` never completes on any database: Part 3 is a syntax error | **[H] confirmed** in every scenario that reaches Part 3 (8: A, B1, B2, CR, D2, D2R, E1, E3) | SQLSTATE `42601`, `syntax error at or near "column"`, file line 163 |
| A continue-after-error runner reports **success (exit 0)** while dropping a populated `sessions` table | **DATA_LOSS_CONFIRMED** (D2, D2R, E3) | 25/25 synthetic rows lost, table OID changed, data hash changed |
| The Part 2 guard refuses a **correctly shaped** populated table and calls it "the wrong schema" | **[H] confirmed** (E2) | `P0001: public.sessions has 25 row(s) and the wrong schema` |
| Header claim "SAFE TO RUN MORE THAN ONCE" | **refuted** | E1 (never succeeds; recreates the table every run), E2, E3 |
| `20261002230400` is **not** a no-op on an old-shape `sessions`: it fails | **[H] new finding** (C, D1) | `42703: column "payload" of relation "public.sessions" does not exist`, line 65 |
| Autocommit leaves partial state (Part 1, Part 2 DROP/CREATE, comments) | **[H] confirmed** (A, CR, C, D1, E1, E2) | catalog/OID diffs |
| `psql -1` gives full rollback | **[H] confirmed** (B1, F2) | catalog after == before, **OIDs included** |
| `m1, m2, m4, m5, m6` are schema-idempotent; `m4` re-run rewrites data | **[H] PASS with finding** (E4) | identical structure and OIDs; master `c201` status NULL→`completed` |

Run of record: **`evidence/20261120T005743Z/`** (SHA256SUMS digest
`dc0b77fb…bb1196`, 484 entries). Verdict counts:

| Verdict | Scenarios |
|---|---|
| EXPECTED_FAILURE | 7: A, B1, B2, CR, D1R, E1, E2 |
| DATA_LOSS_CONFIRMED | 3: D2, D2R, E3 |
| PASS | 4: E4, F1, F2, F3 |
| FAIL | 2: C, D1 |

C and D1 are FAIL because their pre-registered premise was wrong. It was not a
harness error; see §6.

A harness pass is **not** evidence that the production schema is correct. See §10.

## 2. Git state

| | Initial (2026-11-20T00:47:55Z) | Final |
|---|---|---|
| Branch / HEAD | `develop` @ `a58b9be5da30b27b0c5cc93347141a3862c2b2d3` | identical |
| Tracked-diff SHA-256 | `ff6b4aa4926a86dd6a593ea85cc33be2ea19928cd22c7e30f3cc2608d04d667a` | identical |
| `git status --porcelain` (108 entries) | baseline | **identical**. The new directory sits under `apps/audiomind/tests/integration/`, which was already one untracked entry. |
| `--untracked-files=all --ignored`, excluding the new directory | baseline | identical |
| Stashes / worktrees | 3 / 4 | 3 / 4 |

## 3. Docker state

| | Initial | Final |
|---|---|---|
| Containers | `bm-p1-local-db` (healthy, 127.0.0.1:54329), `bm-p1-local-rest` (127.0.0.1:30009) | same two, still up, **plus** `bm-p12c-mig-db` (127.0.0.1:54339) |
| Volumes | `bm-p1-local_bm_p1_pgdata`, `bm-p1-local_bm_p1_pgdata_v2` | same, **plus** `bm-p12c-mig_bm_p12c_pgdata` |
| Networks | baseline | **plus** `bm-p12c-mig_default` |
| Images | `postgres:15.8-alpine` (`sha256:8b963ea3038c…c809`) already local | unchanged; no pull (`--pull never`) |

Nothing was stopped, removed or modified. The only interaction with
`bm-p1-local` was one read-only query (`select count(*) from pg_database`),
issued during the final check.

Pre-flight checks (`preflight.json`):
- `/migrations` and `/harness_sql` are read-only;
- the port binds to 127.0.0.1 only;
- the in-container migration hashes equal the host hashes;
- the container is healthy.

Server: PostgreSQL 15.8 (x86_64-pc-linux-musl); psql 15.8.

## 4. Migration inventory

These six files are the full inventory: no other `.sql` file is tracked or
present outside `supabase/migrations/`. All of them use CRLF line endings.

| # | File | Creates / changes | Constraints | Policies | Destructive | Dependencies |
|---|---|---|---|---|---|---|
| m1 | `20260930183000_create_dsp_jobs.sql` | `dsp_jobs` (IF NOT EXISTS), partial index on `lease_expires_at`, RLS on | PK `job_id`; CHECK on status and progress | none (RLS on, 0 policies) | no | none |
| m2 | `20261002230400_create_sessions.sql` | `sessions` (IF NOT EXISTS), index `updated_at desc`, RLS on, comments | PK `session_id`; CHECK on status | none | no. **Fails** if an old-shape `sessions` exists (COMMENT on a missing column). | none |
| m3 | `20261005180000_repair_job_and_session_schema.sql` | Part 1: `dsp_jobs` add `meta`, `lease_expires_at` + index. Part 2: guard DO, then **separate** `DROP TABLE IF EXISTS sessions`, then CREATE. Part 3: verification DO. | as m2 | none | **YES: `DROP TABLE public.sessions`** | `dsp_jobs` must exist |
| m4 | `20261005220000_add_masters_status_column.sql` | `masters.status text`; `UPDATE masters SET status='completed' WHERE status IS NULL` | none | none | **rewrites rows** (data UPDATE on every run) | `masters` (not defined in any migration) |
| m5 | `20261008120000_create_project_document.sql` | `projects`, `audio_assets`, `project_states`, indexes, RLS | PKs, FKs to `auth.users` / `projects`, CHECK on `audio_assets.kind` | 12 (`auth.uid() = user_id`) | `drop policy if exists` (policy recreate) | `auth.users`, `auth.uid()` |
| m6 | `20261008140000_create_project_documents.sql` | `project_documents`, index, RLS | PK, UNIQUE(`project_id`), FKs | 4 | `drop policy if exists` | `projects`, `auth.users`, `auth.uid()` |

## 5. Original SQL hashes

Taken before and after the runs: **identical**. They also match the copies
inside the container.

```
ea6e420fd920757512da1532cc5675f024da665ee20c2fd061ddf4171c29c268  20260930183000_create_dsp_jobs.sql
3c71a40480faea0526b1f88d2d0158999b94a380c9734b9f057bb0ca6d49f47e  20261002230400_create_sessions.sql
2cf5cb7ffcdb89d8dbb648873c3d802379d35df37e2a1d7c11585ade194ce135  20261005180000_repair_job_and_session_schema.sql
75411bddf6e60dc6fb7dbf58b217727887c8e58f2ea5b3a1fba62f75c519fe84  20261005220000_add_masters_status_column.sql
e524d5f003b4a68ca23ff8e8e029b2ae74f0d9fdd66b0aaa5e844ef6d49b34e4  20261008120000_create_project_document.sql
755ff7d92a8124965183d6dd5d7d5bf1d2697676498a07e937d85f9a13cfd4d3  20261008140000_create_project_documents.sql
```

## 6. Results A–F (run `20261120T005743Z`)

Exit code 3 is psql's "script error under ON_ERROR_STOP". `NOT_RUN` means the
runner stopped the sequence.

| Scenario | Mode | Exit codes | SQLSTATE (file:line) | Verdict |
|---|---|---|---|---|
| **A**: empty base, per file | stop | m1 0, m2 0, m3 **3**, m4–m6 NOT_RUN | 42601 (m3:163) | EXPECTED_FAILURE |
| **B1**: empty base, all six | single | **3** | 42601 (m3:163) | EXPECTED_FAILURE |
| **B2**: empty base, one transaction per file | single | m1 0, m2 0, m3 **3**, m4–m6 NOT_RUN | 42601 (m3:163) | EXPECTED_FAILURE |
| **C**: old empty `sessions`, then m2, m3 | stop | m2 **3**, m3 NOT_RUN | **42703 (m2:65)** | **FAIL** (premise refuted) |
| **CR**: old empty `sessions`, m3 only | stop | m3 **3** | 42601 (m3:163) | EXPECTED_FAILURE |
| **D1**: old `sessions` with 25 rows, then m2, m3 | stop | m2 **3**, m3 NOT_RUN | **42703 (m2:65)** | **FAIL** (premise refuted); data preserved |
| **D1R**: old `sessions` with 25 rows, m3 only | stop | m3 **3** | P0001 (m3:80) only | EXPECTED_FAILURE; data preserved |
| **D2**: old `sessions` with 25 rows, then m2, m3 | continue | m2 **0**, m3 **0** | 42703 (m2:65); P0001 (m3:80); 42601 (m3:163) | **DATA_LOSS_CONFIRMED** |
| **D2R**: old `sessions` with 25 rows, m3 only | continue | m3 **0** | P0001 (m3:80) → 42601 (m3:163) | **DATA_LOSS_CONFIRMED** |
| **E1**: m3 twice over correct empty `sessions` | stop | 3, 3 | 42601 both | EXPECTED_FAILURE |
| **E2**: m3 over correct `sessions` with 25 rows | stop | **3** | P0001 (m3:80) | EXPECTED_FAILURE; data preserved |
| **E3**: m3 over correct `sessions` with 25 rows | continue | **0** | P0001 → 42601 | **DATA_LOSS_CONFIRMED** |
| **E4**: m1, m2, m4, m5, m6 twice; masters seeded between passes | stop | all 0 | none | PASS (with data-rewrite finding) |
| **F1**: m1, controlled failure, m2 | stop | 0, **3**, NOT_RUN | P0001 (control) | PASS |
| **F2**: m1, controlled failure, m2 | single | **3** | P0001 (control) | PASS |
| **F3**: m1, controlled failure, m2 | continue | **0** | P0001 (control) | PASS |

**Why C and D1 are FAIL.** Both were written assuming m2 would be a silent
no-op against an old-shape `sessions`, because of its `CREATE TABLE IF NOT
EXISTS`.

PostgreSQL contradicts that:

1. `CREATE TABLE` is skipped (`NOTICE 42P07`).
2. `COMMENT ON TABLE` **succeeds and persists**: the catalog diff shows `comments`.
3. `COMMENT ON COLUMN public.sessions.payload` fails with `42703`.

The assertions were left as written, so these scenarios record the refuted
premise. CR, D1R and D2R were then **added** (no assertion was changed). They
run m3 alone, which is what the brief asked for.

**Measurement fixes, kept transparent.** Three runs are kept:

| Run | Contents | Problems |
|---|---|---|
| `20261120T005425Z` | 13 scenarios | A12 false FAIL |
| `20261120T005606Z` | the 13 plus CR, D1R, D2R | A12 and CR10 false FAIL |
| `20261120T005743Z` | the same 16 scenarios, with the corrected check | none (run of record) |

A12 and CR10 checked that the Part 3 "schema verified" notice was never emitted.
The check failed because `psql -b` echoes the failing DO block's source into
stderr, and that source contains the notice text as a literal. No `NOTICE:` line
ever carried it. The check now matches only `NOTICE:` lines; the expectation
itself did not change. The verdicts for every other scenario are identical
across the three runs.

## 7. Atomicity evidence

| Mode | What survives a failure | Proof |
|---|---|---|
| Autocommit + ON_ERROR_STOP (A, CR, F1) | every statement before the failure | A: `sessions` OID after m2 ≠ after m3. Part 2's DROP/CREATE **persisted** although m3 exited 3. `dsp_jobs` Part 1 persisted. m4–m6 never ran (`masters.status` absent, no project tables). F1: `dsp_jobs` present, `sessions` absent. |
| One transaction for the whole chain (B1, F2) | **nothing** | catalog after == catalog before, **including table OIDs**. `dsp_jobs` and `sessions` absent. |
| One transaction per file (B2) | earlier files; the failing file is fully undone | catalog after m3 == catalog after m2, including the `sessions` OID: the DROP was rolled back |
| Continue after error (D2, D2R, E3, F3) | **every statement except the failing one** | F3: `dsp_jobs` and `sessions` both present, exit 0. D2/D2R/E3: the `DROP TABLE` that follows the failed guard executes (stdout echo shows `DROP TABLE`, then `CREATE TABLE`). |

Inside m3 the guard and the DROP are **separate top-level statements**. The
guard therefore only protects data when the runner stops on error **or** the
file runs inside a transaction.

## 8. Re-run evidence

- **E1, m3 twice over an empty correct table.** Both runs exit 3 with 42601.
  The structure after run 1 equals the structure after run 2 (OIDs excluded).
  The `sessions` OID is different before, after run 1 and after run 2: the
  table is **dropped and recreated on every run**. That is not idempotence of
  object identity. Grants, triggers, or any data added between runs would be
  lost.
- **E2.** A populated table with the **correct** schema is refused with
  "wrong schema", so a re-run can never succeed once data exists.
- **E3.** The same populated table under a continue-on-error runner: exit 0,
  all 25 rows lost.
- **E4, m1/m2/m4/m5/m6 twice.** All exits are 0.
  - Structure is identical between the passes: columns, constraints, indexes,
    16 policies, comments and RLS. Table OIDs are identical.
  - **But m4 rewrites data on every run.** Master `…c201`, inserted with
    `status NULL` after pass 1, became `'completed'` in pass 2. Master `…c202`
    (`'error'`) is unchanged. The other tables' data hashes are unchanged.

Comments changed in E1, E2, C and D1: m3 Part 1 and m2 rewrite column and table
comments with different wording. This is harmless but shows that the files
overwrite each other's metadata.

## 9. Session data loss or preservation

Rows are compared one by one by key, with a canonical-JSON SHA-256 of all rows;
`COUNT` is not used alone.

| Scenario | Rows before → after | Lost | Modified | Hash equal | OID |
|---|---|---|---|---|---|
| D1 (m2 stops first) | 25 → 25 | 0 | 0 | yes | unchanged |
| D1R (guard stops) | 25 → 25 | 0 | 0 | yes | unchanged |
| E2 (guard stops) | 25 → 25 | 0 | 0 | yes | unchanged |
| **D2** | 25 → **0** | **25** (`id=p12c-syn-old-0001` … `0025`) | – | no | **changed** |
| **D2R** | 25 → **0** | **25** | – | no | **changed** |
| **E3** (correct schema!) | 25 → **0** | **25** (`session_id=p12c-syn-new-0001` … `0025`) | – | no | **changed** |

In all three loss cases the runner's exit code was **0**.

## 10. Dependencies and assumed DDL

| Object | Source | Effect on validity |
|---|---|---|
| `auth.users` | [D] stub: `id uuid PK` only | m5/m6 FKs only need `id`. Supabase's real table has many more columns, which is irrelevant here. |
| `auth.uid()` | [D] stub: reads the JWT `sub` GUCs | policies are created but **not exercised** (no RLS behaviour tested in P1.2-C) |
| roles `anon`, `authenticated`, `service_role` | [D] stub | not used by any migration |
| `public.tracks` | [D] stub. No CREATE exists in the repo. Columns `id, user_id, status, storage_path, title` are the ones backend code uses ([R]: `api/jobs.py:140`, `dsp_worker.py:329-330`, `supabase_client.py:191`). | needed only as the FK target of `masters` |
| `public.masters` | [D] copied from `docs/evidence/reports/REPORT_FASE_5.md:61-74` (documentation, not a migration) | m4 depends on it. m4's result is valid only if production `masters` matches. |
| old `sessions` shape | [D]: column names from m3's header comment; **types assumed** (`text`, `jsonb`, `timestamptz`) | C/CR/D outcomes depend on the names. The 42703 in m2 holds for any shape lacking `payload`. |
| `track_events` | [U]: no DDL anywhere | no migration references it, so not created |
| `dsp_jobs` | [R] m1 | – |
| `profiles` | [U] | mentioned in m1's comment only |

## 11. [R]/[H]/[D]/[I]/[U] matrix

| Claim | Tag |
|---|---|
| m3 Part 3 fails with 42601 at line 163 on every database | [H] |
| m3 Part 2 guard aborts only with ON_ERROR_STOP or a transaction | [H] |
| A continue-on-error runner drops populated `sessions` and exits 0 | [H] |
| The guard rejects a correctly shaped populated table | [H] |
| m2 fails (42703) on an old-shape `sessions`, after persisting its table comment | [H] |
| `psql -1` rolls back everything, OIDs included | [H] |
| m1, m2, m4, m5, m6 are schema-idempotent; m4 is not data-idempotent | [H] |
| The production `sessions` had the old shape before m3 | [D] (m3's own header) / [U] (not verified) |
| Which runner production used (dashboard SQL editor, CLI, CI) and its error mode | [U] |
| The Supabase SQL editor wraps a script in one transaction | [U]: not tested; no remote access |
| Production `masters` and `tracks` match the assumed DDL | [U] |
| Production lost session rows through m3 | [U]: no evidence either way; only the mechanism is proven |
| An operator running m3 by hand in autocommit after fixing Part 3 would still DROP a populated table if errors are ignored | [I] from D2R/E3 |

## 12. Limitations

- These databases are local PostgreSQL 15.8, **not Supabase Hosted**: no
  Supabase CLI migration runner, no `supabase_migrations` history table, no
  real `auth` schema.
- The behaviour of the SQL editor and Supabase CLI runner in production was not
  tested.
- RLS policies were created and counted, but not exercised with JWTs.
- Seeds are synthetic: 25 rows per table and 2 masters. Concurrency and locking
  behaviour during migration were not tested.
- Old-shape column types are assumed.

## 13. Data risks

1. **Critical.** Re-running m3, or running it for the first time, with any
   tool that continues after errors silently deletes every row in
   `public.sessions` and reports success. Shape does not matter (E3).
2. **High.** m3 can never complete (42601), so a "fixed" schema is never
   verified. A pipeline that retries it repeats the DROP/CREATE in autocommit
   (E1).
3. **Medium.** m4 overwrites `masters.status` NULL→`completed` on every run.
   That can mislabel masters whose status is legitimately unset.
4. **Medium.** m2 fails mid-file on a pre-existing old-shape table and leaves
   a partial comment change behind.
5. **Low.** The files overwrite each other's catalog comments.

## 14. Remediation recommendation (not implemented)

- Do **not** run m3 anywhere until it is replaced. In production, check the
  state first, read-only: does `sessions` exist, what are its columns and row
  count, and which migrations are recorded as applied?
- Replace m3 with a new forward migration rather than editing history.
  - Part 3: use a non-reserved alias (for example `as required(name)`) and
    real column references.
  - Part 2: make the guard and the DROP one atomic unit, either in a single DO
    block or with explicit `BEGIN … COMMIT`. Compare the *shape* rather than
    refusing any non-empty table, and never DROP when the shape already matches.
- Require every runner to use `ON_ERROR_STOP=1` and a transaction per file.
  Add this harness's scenarios (B2, D2R, E3) as a regression gate.
- Make m4's backfill run once: guard it with a "column was just added" check,
  or move it to a separate data migration.
- Make m2 tolerate or detect an old-shape `sessions` explicitly instead of
  failing on a COMMENT.

## 15. New files

All new files are inside `apps/audiomind/tests/integration/migrations/`:

- `docker-compose.yml`, `README.md`, `runner.py`,
  `P1_2C_MIGRATION_VALIDATION_REPORT.md`
- `sql/00_stubs.sql`, `sql/01_assumed_schema.sql`
- `sql/scenarios/{old_sessions_shape,seed_sessions_old,seed_sessions_new,seed_masters_null_status,control_fail}.sql`
- `sql/support/catalog.sql`
- `evidence/20261120T005425Z/` (397 files), `evidence/20261120T005606Z/` (484),
  `evidence/20261120T005743Z/` (484). Each is verified against its own
  `SHA256SUMS`, which uses LF line endings.

Outside the repository:
- Docker objects: container `bm-p12c-mig-db`, volume
  `bm-p12c-mig_bm_p12c_pgdata`, network `bm-p12c-mig_default`.
- Inside that volume: one database per scenario per run (`p12c_<scenario>_<run>`).
- Scratch: pre-flight snapshots in the session scratchpad (`p12c_pre/`, run
  outputs).

Nothing was cleaned up, as instructed.

## 16. No pre-existing change

- The tracked-diff hash, porcelain, stashes and worktrees are identical.
- The 80 files under `local_postgrest/` (P1 harness, P1 evidence, P1.2-B
  evidence including `mutations/20261120T003618Z/` and `mutations$TS/`) are
  hash-identical. Both P1.2-B `SHA256SUMS` files still verify.
- The six migrations and `P1_LOCAL_POSTGRES_POSTGREST_REPORT.md` are
  hash-identical.
- No production code, existing test, migration or `local_postgrest` file was
  edited.

## 17. No remote operation

- There was no access to Supabase remote, R2, or any network service other than
  the local Docker daemon.
- No credentials other than the throwaway local password were used.
- There was no install, pull, commit, staging, push, merge or deploy.
