# P1.2-C migration validation harness

Local-only harness that applies `supabase/migrations/*.sql` **byte for byte** to
throwaway PostgreSQL 15.8 databases. It records the state PostgreSQL actually
ends in under three transaction and error modes, after re-runs, and after
intermediate failures.

It never fixes or edits a migration.

## Isolation

| Item | Value |
|---|---|
| Compose project | `bm-p12c-mig` (own network `bm-p12c-mig_default`) |
| Container | `bm-p12c-mig-db`, image `postgres:15.8-alpine` (local image, `--pull never`) |
| Volume | `bm-p12c-mig_bm_p12c_pgdata` (new, exclusive) |
| Port | `127.0.0.1:54339` only (P1 uses 54329 / 30009) |
| Mounts | `supabase/migrations` → `/migrations` **read-only**; `./sql` → `/harness_sql` **read-only**. The repository itself is not mounted. |
| Credentials | throwaway (`p12c-local-only`), never production |

`docker-entrypoint-initdb.d` is not used. `runner.py` applies every file with an
explicit `docker exec ... psql` command, in a fresh database per scenario
(`createdb -T template0`).

## Modes

| Mode | psql flags | Meaning |
|---|---|---|
| `stop` | `-v ON_ERROR_STOP=1 -f f` | autocommit, stop at first error |
| `single` | `-1 -v ON_ERROR_STOP=1 -f f ...` | one transaction |
| `continue` | `-f f ...` | autocommit, keep going after errors |

Every invocation also passes `-X -v VERBOSITY=verbose -e -b`. These flags print
the SQLSTATE, the echoed statements and the failing statement.

## Run

```bash
docker compose -f apps/audiomind/tests/integration/migrations/docker-compose.yml up -d --pull never
apps/audiomind/.venv/Scripts/python.exe -B apps/audiomind/tests/integration/migrations/runner.py
```

The runner uses only the standard library and needs no dependencies. Before any
scenario it runs a pre-flight check that aborts unless all of these hold:

- both mounts are read-only;
- the port binds to 127.0.0.1 only;
- the in-container migration hashes equal the host hashes;
- the container reports healthy.

## Layout

- `sql/00_stubs.sql`: Supabase stubs (`auth.users`, `auth.uid()`, API roles).
- `sql/01_assumed_schema.sql`: ASSUMED `tracks` and `masters` DDL. It is not
  repository schema.
- `sql/scenarios/`: the old `sessions` shape, synthetic seeds, and the controlled
  failure.
- `sql/support/catalog.sql`: the JSON catalog snapshot (tables+OID, columns,
  constraints, indexes, policies, comments, RLS).
- `evidence/<UTC>/`: one directory per run. Inside it:
  - `ENV.txt`, `preflight.json`, `summary.json`, `SHA256SUMS`;
  - migration hashes before and after the run;
  - one directory per scenario, with logs, snapshots, `assertions.json`, and its
    own `SHA256SUMS`.

## Why there is no `tests/` folder

`runner.py` is the automated test: it holds the assertions and classifies each
scenario. A `test_*.py` under `apps/audiomind/tests/` would be collected by the
regular AudioMind suite, which has no Docker. Keeping the assertions in the
runner avoids changing that suite's behaviour.

## Verdicts

| Verdict | Meaning |
|---|---|
| `PASS` | Observations match the assertions. |
| `FAIL` | An assertion is contradicted. |
| `INCOMPLETE` | The run could not verify the result. |
| `EXPECTED_FAILURE` | A known migration defect reproduced as predicted. This is not a passing migration. |
| `DATA_LOSS_CONFIRMED` | Synthetic rows were lost, proven by a row-by-row comparison by key and by a data hash, not only by `COUNT`. |
