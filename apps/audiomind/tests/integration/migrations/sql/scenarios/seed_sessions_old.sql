-- Synthetic, identifiable rows for the OLD sessions shape. Deterministic
-- content (fixed timestamps) so the data hash is reproducible.
insert into public.sessions (id, data, created_at, updated_at)
select
    format('p12c-syn-old-%s', lpad(i::text, 4, '0')),
    jsonb_build_object('synthetic', true, 'scenario', 'p12c', 'i', i),
    timestamptz '2026-01-01 00:00:00+00' + make_interval(secs => i),
    timestamptz '2026-01-01 00:00:00+00' + make_interval(secs => i)
from generate_series(1, 25) as i;
