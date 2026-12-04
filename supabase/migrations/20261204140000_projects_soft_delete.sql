-- Bloque 3B B5 (plan ND3): soft delete of projects.
--
-- Purpose: owner decision 8. Deleting a project hides it at once
-- (DELETE /projects/{id} stamps deleted_at); its R2 objects stay referenced
-- by retention for a 30-day grace period and physical deletion stays OFF.
-- Additive only: one nullable column and one partial index. No data is
-- rewritten, no policy changes. Only the backend (service role) writes the
-- column; the trigger that enforces that is in
-- supabase/pending-migrations/20261204140100_projects_deleted_at_service_only.sql.
--
-- STATUS: NOT APPLIED — the owner applies it before deploying this branch
-- (runbook B4-5). The backend tolerates the column being absent (the list
-- filters in Python, DELETE answers 503), so applying it early is safe: the
-- backend on main selects `*` and ignores the extra column.
--
-- Target: Supabase ref cugltenppujxjuesrqim (shared develop/production, D5).
-- Idempotent: ADD COLUMN IF NOT EXISTS + CREATE INDEX IF NOT EXISTS.
-- Rollback: drop index if exists public.projects_user_id_live_idx;
--           alter table public.projects drop column if exists deleted_at;
--           (drop the pending trigger first if it was applied).

alter table public.projects add column if not exists deleted_at timestamptz;

comment on column public.projects.deleted_at is
  'Soft delete stamp (Bloque 3B decision 8). Written by the backend service role only.';

-- The list and every ownership lookup read the caller's live projects.
create index if not exists projects_user_id_live_idx
    on public.projects (user_id, updated_at desc)
    where deleted_at is null;
