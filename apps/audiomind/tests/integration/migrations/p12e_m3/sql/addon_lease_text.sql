-- Incompatible pre-existing column: same name, different type.
alter table public.dsp_jobs add column lease_expires_at text;
