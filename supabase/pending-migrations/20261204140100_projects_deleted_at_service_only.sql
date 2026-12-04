-- Bloque 3B B5 (plan ND3): only the backend (service role) writes projects.deleted_at.
--
-- STATUS: READY, NOT APPLIED. Apply AFTER integration/r1-22 is deployed to
-- production (runbook B4-5), and only after
-- supabase/migrations/20261204140000_projects_soft_delete.sql (it needs the
-- column). Applying it does not break the backend on main, which never writes
-- deleted_at; it is listed after the deploy to keep one ordering rule for the
-- pending triggers.
--
-- Why: the existing RLS policy lets a user update their own project rows. A
-- client that could clear deleted_at would bring back a project the backend
-- hid (and whose objects retention may already treat as released after the
-- 30-day grace); one that could set it would bypass the DELETE endpoint.
-- Soft delete goes through DELETE /projects/{id}: the caller's token proves
-- ownership, then the service role writes the stamp.
--
-- Why a trigger and not column privileges: same reason as
-- 20261204130000_audio_assets_r2_key_service_only.sql -- a column-level REVOKE
-- does not narrow the table-level GRANT the client roles already hold.
--
-- Target: Supabase ref cugltenppujxjuesrqim (shared develop/production, D5).
-- Idempotent: CREATE OR REPLACE FUNCTION + DROP TRIGGER IF EXISTS.
-- Rollback: drop trigger projects_deleted_at_service_only on public.projects;
--           drop function public.projects_deleted_at_service_only();

create or replace function public.projects_deleted_at_service_only()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  -- PostgREST runs browser and user-token requests as `anon`/`authenticated`;
  -- the backend's service client runs as `service_role`.
  if current_user in ('anon', 'authenticated') then
    if tg_op = 'INSERT' and new.deleted_at is not null then
      raise exception 'projects.deleted_at is written by the backend only'
        using errcode = '42501';
    end if;
    if tg_op = 'UPDATE' and new.deleted_at is distinct from old.deleted_at then
      raise exception 'projects.deleted_at is written by the backend only'
        using errcode = '42501';
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists projects_deleted_at_service_only on public.projects;

create trigger projects_deleted_at_service_only
  before insert or update on public.projects
  for each row execute function public.projects_deleted_at_service_only();
