-- P1 harness: ASSUMED schema. NOT verified against production.
--
-- A1 public.tracks  -> no CREATE TABLE exists anywhere in the repository.
--                      Minimal stub so masters.track_id has an FK target and
--                      update_track_status() has a table. Columns: id, user_id,
--                      status only. ASSUMPTION.
-- A2 public.masters -> copied verbatim (CREATE, indexes, RLS, policy) from
--                      docs/evidence/reports/REPORT_FASE_5.md:61-106. That is
--                      documentation, not a migration. ASSUMPTION that it
--                      matches production.
--
-- Must run before repository migration 20261005220000, which ALTERs masters.

-- A1 (stub)
create table if not exists public.tracks (
    id uuid primary key default gen_random_uuid(),
    user_id uuid references auth.users (id) on delete cascade,
    status text
);

-- A2 (verbatim from REPORT_FASE_5.md)
CREATE TABLE IF NOT EXISTS public.masters (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  track_id UUID NOT NULL REFERENCES public.tracks(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  name TEXT DEFAULT NULL,
  storage_path TEXT NOT NULL,
  format TEXT NOT NULL DEFAULT 'wav',
  file_size_bytes BIGINT NOT NULL,
  integrated_lufs NUMERIC(5,2) DEFAULT NULL,
  true_peak_db NUMERIC(5,2) DEFAULT NULL,
  parameters_applied JSONB NOT NULL DEFAULT '{}'::jsonb,
  preset_name TEXT DEFAULT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc'::text, now())
);

CREATE INDEX IF NOT EXISTS idx_masters_track_id ON public.masters(track_id);
CREATE INDEX IF NOT EXISTS idx_masters_user_id ON public.masters(user_id);

ALTER TABLE public.masters ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users can manage their own masters"
ON public.masters
FOR ALL
TO authenticated
USING (auth.uid() = user_id)
WITH CHECK (auth.uid() = user_id);
