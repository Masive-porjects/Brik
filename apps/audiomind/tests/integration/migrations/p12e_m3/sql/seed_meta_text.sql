update public.dsp_jobs set meta = 'legacy-text-' || job_id where right(job_id, 1) in ('0', '5');
