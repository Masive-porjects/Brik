-- Bloque 3B S2b: only the backend (service role) writes audio_assets.r2_key.
--
-- STATUS: READY, NOT APPLIED. Apply AFTER integration/r1-22 is deployed to
-- production (runbook B4-5). The backend on main (1e94777) inserts the asset
-- row in POST /projects/{id}/assets/presign with the CALLER'S token, i.e. as
-- the `authenticated` role; applying this before that deploy breaks every
-- signed-in upload. From Bloque 3B on, the presign proves ownership with the
-- caller's token and writes the row with the service role.
--
-- Why a trigger and not column privileges: `GRANT ALL ON TABLE audio_assets TO
-- authenticated` is a table-level privilege, and a column-level REVOKE does not
-- narrow it. Replacing it with per-column grants would silently grant nothing
-- on every column added later. The trigger rejects exactly the r2_key writes
-- of the client roles and leaves every other column and role untouched.
--
-- The rest of the row stays under the existing RLS policy
-- "Usuarios pueden gestionar sus propios assets" (auth.uid() = user_id).
--
-- Target: Supabase ref cugltenppujxjuesrqim (shared develop/production, D5).
-- Idempotent: CREATE OR REPLACE FUNCTION + DROP TRIGGER IF EXISTS.
-- Rollback: drop trigger audio_assets_r2_key_service_only on public.audio_assets;
--           drop function public.audio_assets_r2_key_service_only();

create or replace function public.audio_assets_r2_key_service_only()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  -- PostgREST runs browser and user-token requests as `anon`/`authenticated`;
  -- the backend's service client runs as `service_role`.
  if current_user in ('anon', 'authenticated') then
    if tg_op = 'INSERT' and new.r2_key is not null then
      raise exception 'audio_assets.r2_key is written by the backend only'
        using errcode = '42501';
    end if;
    if tg_op = 'UPDATE' and new.r2_key is distinct from old.r2_key then
      raise exception 'audio_assets.r2_key is written by the backend only'
        using errcode = '42501';
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists audio_assets_r2_key_service_only on public.audio_assets;

create trigger audio_assets_r2_key_service_only
  before insert or update on public.audio_assets
  for each row execute function public.audio_assets_r2_key_service_only();
