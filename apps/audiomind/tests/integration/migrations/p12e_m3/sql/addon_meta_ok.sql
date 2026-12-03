alter table public.dsp_jobs add column meta jsonb not null default '{}'::jsonb;
