-- Bloque 3B S3 step 1: ADDITIVE helpers so no client needs to read other
-- users' profiles.
--
-- * public.email_taken_by_other_user(text): the login's account-collision
--   check (apps/studio/src/app/auth/callback/route.ts). Returns ONLY a boolean:
--   whether a profile OTHER than the caller's has exactly that email. Same
--   comparison as the query it replaces (`.eq("email", ...)`, `.neq("id", uid)`).
-- * public.is_admin(): already exists in production (created from the
--   dashboard, not versioned). Versioned here with the same semantics, hardened
--   with an empty search_path and schema-qualified names. CREATE OR REPLACE
--   keeps its existing grants and every policy that calls it.
--
-- Additive: nothing is dropped or restricted. The SELECT policy on profiles
-- stays public until step 3 (supabase/pending-migrations/
-- 20261204130200_profiles_select_own_or_admin.sql, applied after the
-- production deploy: main still reads other profiles at login).
--
-- Target: Supabase ref cugltenppujxjuesrqim (shared develop/production, D5).
-- Idempotent: CREATE OR REPLACE FUNCTION, REVOKE/GRANT.

create or replace function public.email_taken_by_other_user(p_email text)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
    from public.profiles p
    where p.email = p_email
      and p.id is distinct from auth.uid()
  );
$$;

comment on function public.email_taken_by_other_user(text) is
  'Bloque 3B S3: true when a profile other than the caller''s has this email. Boolean only.';

revoke all on function public.email_taken_by_other_user(text) from public;
revoke all on function public.email_taken_by_other_user(text) from anon;
grant execute on function public.email_taken_by_other_user(text) to authenticated;
grant execute on function public.email_taken_by_other_user(text) to service_role;

create or replace function public.is_admin()
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  return exists (
    select 1
    from public.profiles
    where id = auth.uid()
      and role = 'admin'
  );
end;
$$;

comment on function public.is_admin() is
  'Bloque 3B S3: whether the caller''s own profile has role admin.';
