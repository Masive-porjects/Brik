-- Scenario setup: the "old" generic key/value sessions table described in the
-- header of repository migration 20261005180000 ("`id`, `data`, `created_at`,
-- `updated_at`"). Column TYPES are not documented anywhere: text/jsonb/
-- timestamptz are an ASSUMPTION of this harness.
create table public.sessions (
    id text primary key,
    data jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
