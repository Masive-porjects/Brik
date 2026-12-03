update public.dsp_jobs
   set lease_expires_at = timestamptz '2026-06-01 00:00:00+00'
 where status = 'processing' and right(job_id, 1) in ('1', '3', '5', '7', '9');
