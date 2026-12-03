-- Regression guard: the "old" sessions shape from the original m3 header, with
-- 25 synthetic rows. The neutralized m3 must leave it bit-for-bit untouched.
create table public.sessions (
    id text primary key,
    data jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
insert into public.sessions (id, data, created_at, updated_at)
select format('p12e-syn-old-%s', lpad(i::text, 4, '0')),
       jsonb_build_object('synthetic', true, 'i', i),
       timestamptz '2026-01-01 00:00:00+00' + make_interval(secs => i),
       timestamptz '2026-01-01 00:00:00+00' + make_interval(secs => i)
from generate_series(1, 25) as i;
