-- Bloque 3A U4 (a): make the tracks UPDATE policy's WITH CHECK explicit.
--
-- Without a WITH CHECK, PostgreSQL already checks new rows with the USING
-- expression for UPDATE policies, so behaviour does not change: a user still
-- cannot move a track to another user_id. Spelling it out keeps the policy
-- correct if someone later edits USING alone.
--
-- Target: Supabase ref cugltenppujxjuesrqim (shared develop/production, D5).
-- Idempotent: ALTER POLICY only replaces the WITH CHECK expression.

alter policy "Users can update their own tracks"
  on public.tracks
  with check (auth.uid() = user_id);
