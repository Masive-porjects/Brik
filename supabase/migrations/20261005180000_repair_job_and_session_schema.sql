-- NEUTRALIZED MIGRATION. Only the additive `dsp_jobs` part remains.
--
-- WHAT THIS FILE DOES NOW
-- It only extends `public.dsp_jobs`:
--   * it adds `meta` and `lease_expires_at` when columns with those names are
--     missing;
--   * it sets a comment on each of those two columns;
--   * it creates the partial lease index when no index with that name exists.
-- It does not create, alter, drop or validate `public.sessions`. It no longer
-- contains the old Part 3 verification block, and nothing in it checks the
-- resulting schema.
--
-- LIMITS OF WHAT IT GUARANTEES
--   * `if not exists` only checks names. If `meta`, `lease_expires_at` or
--     `dsp_jobs_lease_expires_at_idx` already exists with a different type,
--     nullability, default or definition, it is skipped silently and left as
--     it is.
--   * The two COMMENT statements are not guarded: they overwrite any existing
--     comment on those columns.
--   * CREATE INDEX (not CONCURRENTLY) blocks writes to `dsp_jobs` while the
--     index builds. If two sessions run this file at the same time, one of
--     them can fail with SQLSTATE 23505 on the index name while the other
--     creates it.
--   * This file is not a validation of the hosted (production) schema.
--     Neutralizing it does not show that the full migration chain is safe or
--     deployable.
--
-- HISTORY (P1.2-E.1)
-- The file used to contain three parts:
--   * Part 2 recreated `public.sessions`. Its row-count guard and its DROP
--     TABLE were separate statements. An executor that keeps going after an
--     error ran the DROP even after the guard failed: it dropped a populated
--     table, recreated it empty and still reported success. This was
--     reproduced with synthetic data in a local, isolated harness (P1.2-C).
--   * Part 3 checked that the `dsp_jobs` and `sessions` columns existed. It
--     did not parse (SQLSTATE 42601), so the original file could never
--     complete.
-- Both parts were removed because that logic was unsafe.
-- The original file is preserved byte for byte in Git commit 8f2dbc9
-- (blob a66fa91f6d40b9a44287822417e99953c97748a1).
--
-- This file says nothing about whether any environment ran the original
-- version. Reconciling `public.sessions` needs a separate, explicitly approved
-- migration; this file deliberately contains no statement that touches it.
--
-- Part 1 below, including its own comments, is kept exactly as it was in the
-- original file. Those older comments predate this header; where they differ,
-- this header is the accurate description.

-- ── Part 1: dsp_jobs, additive ─────────────────────────────────────────────
-- `add column if not exists` keeps the existing row. No drop, no lock beyond
-- the brief one an ADD COLUMN takes, no data at risk.

alter table public.dsp_jobs
    add column if not exists meta jsonb not null default '{}'::jsonb;

-- Nullable on purpose: a terminal job clears its lease, and a job that was
-- never leased has no expiry. `heartbeat()` extends it while work continues.
alter table public.dsp_jobs
    add column if not exists lease_expires_at timestamptz;

comment on column public.dsp_jobs.meta is
    'Submit-time job input (track_id, preset_id, ...) kept separate from result so a reader can tell what the job was asked to do from what it produced.';
comment on column public.dsp_jobs.lease_expires_at is
    'Worker heartbeat deadline. Null once the job reaches a terminal status; a reader past this instant treats the job as dead and reclaimable.';

-- A reader polling `GET /api/jobs/master/{job_id}` filters on this, and the TTL
-- janitor needs an aging index.
create index if not exists dsp_jobs_lease_expires_at_idx
    on public.dsp_jobs (lease_expires_at)
    where lease_expires_at is not null;
