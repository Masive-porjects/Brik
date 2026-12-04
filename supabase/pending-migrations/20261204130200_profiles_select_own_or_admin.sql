-- Bloque 3B S3 step 3: restrict SELECT on profiles to the caller's own row,
-- plus every row for admins.
--
-- STATUS: READY, NOT APPLIED. APLICAR DESPUÉS DEL DEPLOY DE PRODUCCIÓN
-- (runbook B4-5). The login on main (1e94777,
-- apps/studio/src/app/auth/callback/route.ts) looks up OTHER profiles by email
-- to reject account collisions; under this policy that query returns nothing
-- and the check would pass silently. From Bloque 3B on, the login calls
-- public.email_taken_by_other_user() and the admin panel relies on
-- public.is_admin() (both from 20261204130100, already applied).
--
-- is_admin() is SECURITY DEFINER, so calling it inside a profiles policy does
-- not recurse into this policy.
--
-- Target: Supabase ref cugltenppujxjuesrqim (shared develop/production, D5).
-- Idempotent: DROP POLICY IF EXISTS before CREATE POLICY.
-- Rollback: drop policy "Users can view their own profile; admins view all" on public.profiles;
--           create policy "Public profiles are viewable by everyone." on public.profiles
--             for select using (true);

drop policy if exists "Public profiles are viewable by everyone." on public.profiles;
drop policy if exists "Users can view their own profile; admins view all" on public.profiles;

create policy "Users can view their own profile; admins view all"
  on public.profiles
  for select
  to authenticated
  using (auth.uid() = id or public.is_admin());
