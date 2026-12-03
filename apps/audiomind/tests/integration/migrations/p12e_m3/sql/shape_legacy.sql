-- P1.2-E.1 setup: "drift" dsp_jobs shape described in the original m3 header
-- (a hand-created table without `meta`, `lease_expires_at` and the lease index).
-- Every other column copies m1's definition. ASSUMPTION: the real drifted
-- table's exact definition is not documented anywhere.
create table public.dsp_jobs (
    job_id text primary key,
    kind text not null,
    status text not null default 'processing'
        check (status in ('processing', 'completed', 'error')),
    progress integer not null default 0
        check (progress between 0 and 100),
    stage text,
    session_id text,
    result jsonb not null default '{}'::jsonb,
    error text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
alter table public.dsp_jobs enable row level security;
