update public.dsp_jobs set lease_expires_at = 'not-a-timestamp-' || job_id where right(job_id, 1) = '3';
