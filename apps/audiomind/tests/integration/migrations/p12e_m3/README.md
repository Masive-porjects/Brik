# P1.2-E.1 — m3 neutralization harness

Validates that the neutralized
`supabase/migrations/20261005180000_repair_job_and_session_schema.sql` keeps
only its original, additive `dsp_jobs` Part 1, and that this part is safe.

- **Docker:** project `bm-p12e-m3`, container `bm-p12e-m3-db`
  (`postgres:15.8-alpine`, local image), port `127.0.0.1:54349`, its own
  volume.
- **Read-only mounts:** `supabase/migrations` and `./sql`.
- **Inputs:** `--input repo` runs the real file byte for byte from the
  read-only mount. `--input original-part1` and scratch mutants are streamed to
  psql on stdin.

## Running it

```bash
docker compose -f apps/audiomind/tests/integration/migrations/p12e_m3/docker-compose.yml up -d --pull never
apps/audiomind/.venv/Scripts/python.exe -B apps/audiomind/tests/integration/migrations/p12e_m3/runner.py --input repo --label post_edit_neutralized
```

`test_p12e_m3_neutralized.py` is a static check that needs no database and runs
in the normal AudioMind suite. It verifies that the file contains:

- exactly the five Part 1 statements;
- no `sessions` statement;
- nothing destructive;
- a header documenting the neutralization.

Set `P12E_M3_PATH` to point it at a scratch mutant.

## Evidence

All under `evidence/`:

| Path | Contents |
|---|---|
| `original/` | The original m3, byte for byte: the git blob of `8f2dbc9` (LF) and the pre-edit working tree (CRLF). |
| `<UTC>_pre_edit_original_part1/` | The matrix run against Part 1 extracted from the original, before the edit. |
| `<UTC>_post_edit_neutralized/` | The same matrix run against the neutralized file. |
| `mutations/` | Static and runtime results for the scratch mutants. |
| `m3_neutralization.diff`, `m3_neutralized.sha256` | The diff of the edit and the hash of the resulting file. |

Each run directory holds `ENV.txt`, `preflight.json`, `summary.json` and its
own `SHA256SUMS`. Each case directory holds before/run1/run2 catalogs, data
and schema dumps, plus `assertions.json`.

## Verdicts

| Verdict | Meaning |
|---|---|
| `PASS` | Every assertion holds. |
| `FAIL` | Any assertion is contradicted. |
| `INCOMPLETE` | The run could not verify the result. |
| `LIMITATION` | Concurrency only, pre-registered: the final state and data are correct, but one session exited non-zero. |
