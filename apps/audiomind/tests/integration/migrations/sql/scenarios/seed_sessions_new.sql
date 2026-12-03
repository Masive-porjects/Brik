-- Synthetic, identifiable rows for the NEW (repository) sessions shape.
insert into public.sessions (session_id, status, payload, created_at, updated_at)
select
    format('p12c-syn-new-%s', lpad(i::text, 4, '0')),
    'completed',
    jsonb_build_object('synthetic', true, 'scenario', 'p12c', 'i', i),
    timestamptz '2026-01-01 00:00:00+00' + make_interval(secs => i),
    timestamptz '2026-01-01 00:00:00+00' + make_interval(secs => i)
from generate_series(1, 25) as i;
