-- 30 synthetic rows over the columns every tested shape has. Every third row
-- leaves the nullable columns (stage, session_id, error) NULL.
insert into public.dsp_jobs
    (job_id, kind, status, progress, stage, session_id, result, error, created_at, updated_at)
select
    format('p12e-job-%s', lpad(i::text, 4, '0')),
    (array['master', 'mix', 'split'])[1 + i % 3],
    (array['processing', 'completed', 'error'])[1 + i % 3],
    (i * 7) % 101,
    case when i % 3 = 0 then null else format('stage-%s', i) end,
    case when i % 3 = 0 then null else format('p12e-session-%s', i) end,
    jsonb_build_object('synthetic', true, 'i', i),
    case when i % 3 = 0 then null else format('error-%s', i) end,
    timestamptz '2026-01-01 00:00:00+00' + make_interval(secs => i),
    timestamptz '2026-01-02 00:00:00+00' + make_interval(secs => i)
from generate_series(1, 30) as i;
