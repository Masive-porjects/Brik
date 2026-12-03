update public.dsp_jobs
   set meta = jsonb_build_object('track_id', 'p12e-track-' || job_id)
 where right(job_id, 1) in ('0', '2', '4', '6', '8');
