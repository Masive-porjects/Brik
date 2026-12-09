-- Superadmin role (owner decision 2026-12-08).
--
-- * `user` is the default and has no AI and no downloads.
-- * `admin` has full access to the app (AI and downloads).
-- * `superadmin` (the WaveIA account) is an admin that also grants and revokes
--   `admin`. It is assigned only by direct SQL, never through the API.
--
-- Idempotent: safe to run more than once.

alter table public.profiles drop constraint if exists profiles_role_check;
alter table public.profiles
  add constraint profiles_role_check check (role in ('user', 'admin', 'superadmin'));

-- Full access: admin or superadmin.
create or replace function public.is_admin()
returns boolean
language plpgsql
stable
security definer
set search_path = ''
as $$
begin
  return exists (
    select 1
    from public.profiles
    where id = auth.uid()
      and role in ('admin', 'superadmin')
  );
end;
$$;

create or replace function public.is_superadmin()
returns boolean
language plpgsql
stable
security definer
set search_path = ''
as $$
begin
  return exists (
    select 1
    from public.profiles
    where id = auth.uid()
      and role = 'superadmin'
  );
end;
$$;

revoke all on function public.is_superadmin() from public;
revoke all on function public.is_superadmin() from anon;
grant execute on function public.is_superadmin() to authenticated;
grant execute on function public.is_superadmin() to service_role;

-- A role changes only through the service role, a superadmin, or a direct
-- database session (no PostgREST JWT claims: the dashboard SQL editor or the
-- CLI), which is how the superadmin is seeded.
create or replace function public.prevent_self_role_escalation()
returns trigger
language plpgsql
security definer
set search_path = 'public'
as $$
begin
  if new.role is distinct from old.role then
    if not (
      auth.role() = 'service_role'
      or coalesce(current_setting('request.jwt.claims', true), '') = ''
      or exists (select 1 from public.profiles where id = auth.uid() and role = 'superadmin')
    ) then
      new.role := old.role;
    end if;
  end if;
  return new;
end;
$$;

create or replace function public.update_user_role(target_user_id uuid, new_role text)
returns jsonb
language plpgsql
security definer
set search_path = 'public'
as $$
declare
  caller_id uuid := auth.uid();
  target_old_role text;
begin
  if caller_id is null then
    raise exception 'No autenticado.';
  end if;

  if not exists (select 1 from public.profiles where id = caller_id and role = 'superadmin') then
    raise exception 'Acceso denegado: Solo el superadministrador puede gestionar roles.';
  end if;

  if caller_id = target_user_id then
    raise exception 'Acceso denegado: No puedes cambiar tu propio rol.';
  end if;

  if new_role not in ('user', 'admin') then
    raise exception 'Rol no permitido: %', new_role;
  end if;

  select role into target_old_role from public.profiles where id = target_user_id;

  if target_old_role is null then
    raise exception 'Usuario no encontrado.';
  end if;

  if target_old_role = 'superadmin' then
    raise exception 'Acceso denegado: El rol de superadministrador no se cambia desde la aplicación.';
  end if;

  if target_old_role = new_role then
    return jsonb_build_object('success', true, 'message', 'El usuario ya posee ese rol.');
  end if;

  update public.profiles
  set role = new_role,
      updated_at = timezone('utc'::text, now())
  where id = target_user_id;

  insert into public.role_audit_logs (target_user_id, changed_by_user_id, old_role, new_role)
  values (target_user_id, caller_id, target_old_role, new_role);

  return jsonb_build_object(
    'success', true,
    'target_user_id', target_user_id,
    'old_role', target_old_role,
    'new_role', new_role
  );
end;
$$;
