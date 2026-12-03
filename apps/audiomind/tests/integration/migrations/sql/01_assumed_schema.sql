-- P1.2-C harness: ASSUMED schema. NOT verified against production.
--
-- A1 public.tracks   No CREATE TABLE exists in the repository. Stub with the
--                    columns the backend code reads/writes (id, user_id,
--                    status, storage_path, title). ASSUMPTION.
-- A2 public.masters  CREATE copied from docs/evidence/reports/REPORT_FASE_5.md
--                    (lines 61-74). Documentation, not a migration. Required
--                    because repository migration 20261005220000 ALTERs it.
--                    ASSUMPTION that it matches production.
-- track_events       DDL absent everywhere; not created (no migration needs it).

create table if not exists public.tracks (
    id uuid primary key default gen_random_uuid(),
    user_id uuid references auth.users (id) on delete cascade,
    status text,
    storage_path text,
    title text
);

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
