-- Downloads are for admins only (album-flow-and-download-gating S2): only an
-- admin reads the audio buckets with their own token.
--
-- Owner (2026-12-12): "el usuario administrador permitirá descargar en todo
-- lado, pero el usuario normal no podrá descargar nada, solo escuchar en el
-- sistema, tanto pistas solas como álbumes completos."
--
-- STATUS: APPLIED to cugltenppujxjuesrqim on 2026-12-13, after the backend
-- deploy of the library routes (worker version 174821a8). Backup first:
-- BrikMaster2027-preservation/supabase-backup-2026-12-13_1023/ (schema.sql,
-- data.sql, storage_objects_policies_before.json), outside the repo.
-- Evidence: pg_policies shows audio_buckets_admin_read_only RESTRICTIVE SELECT
-- for {anon,authenticated}; simulated as role authenticated in a rolled-back
-- transaction, a profile with role 'user' gets is_admin()=false (audio buckets
-- hidden) and one with role 'admin' gets true; other buckets stay readable.
-- At apply time both buckets held 0 objects.
--
-- Originally: apply AFTER the code that moved the library's
-- download and delete to the backend (GET /api/library/masters/download,
-- DELETE /api/library/tracks/{id}) is deployed to production: both the studio
-- (Vercel) and audiomind, with AUDIOMIND_SUPABASE_SERVICE_ROLE_KEY set there.
-- Before that deploy, the library removes files from the browser, which needs
-- read access: applied first, those removals would silently do nothing and
-- leave the files orphaned (the rows are still deleted).
--
-- Why: the library's masters and legacy originals live in the `audio-masters`
-- and `audio-originals` buckets. A common user's own JWT could sign a download
-- URL for their own objects straight from the browser, around the UI and the
-- backend gate. Nothing in the studio reads these buckets with the user's
-- token any more: downloads are signed by the backend (admins only), deletes
-- and every worker use the service role, which bypasses RLS.
--
-- Why RESTRICTIVE: the existing read policies on these buckets were created in
-- the Supabase dashboard and are not in this repository. A restrictive policy
-- is ANDed with every permissive one, so it narrows them without knowing or
-- dropping them. `public.is_admin()` is the same check the backend's admin
-- gate calls (`rpc("is_admin")`), so both agree on who is an admin. It is
-- wrapped in a sub-select so it runs once per statement, not once per row.
--
-- Playback is unaffected: the studio plays project audio from R2 through the
-- backend, never from these buckets with the user's token.
--
-- Target: Supabase ref cugltenppujxjuesrqim (shared develop/production, D5).
-- Before applying: `supabase db dump` (schema and data, outside the repo).
-- Verify after applying, as a common user (set local role authenticated and
-- request.jwt.claim.sub to their id):
--   select count(*) from storage.objects where bucket_id = 'audio-masters';  -- 0
-- and as an admin the same query returns their objects.
-- Idempotent: DROP POLICY IF EXISTS + CREATE POLICY.
-- Rollback: drop policy if exists audio_buckets_admin_read_only on storage.objects;

drop policy if exists audio_buckets_admin_read_only on storage.objects;

create policy audio_buckets_admin_read_only
  on storage.objects
  as restrictive
  for select
  to anon, authenticated
  using (
    bucket_id not in ('audio-masters', 'audio-originals')
    or (select public.is_admin())
  );

comment on policy audio_buckets_admin_read_only on storage.objects is
  'S2: only an admin reads the audio buckets with their own token; the backend signs downloads.';
