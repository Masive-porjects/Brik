-- Bloque 3A U4 (c): close the six dsp_jobs left in 'processing' before the
-- recovery work. Their leases expired between 2026-10-19 and 2026-11-19 and
-- no worker will ever finish them. They move to the backend's terminal
-- failure status ('error', JobStatus.ERROR) with a reason; nothing is deleted.
--
-- Target: Supabase ref cugltenppujxjuesrqim (shared develop/production, D5).
-- Idempotent and scoped: only these job_ids, only while still 'processing'
-- with an expired lease.

update public.dsp_jobs
   set status = 'error',
       error = 'stale: pre-recovery',
       updated_at = now()
 where job_id in (
         'agent_60b18436c207',
         'agent_0cf112d897d8',
         'agent_2eb0e50c4e98',
         'agent_c80bca3a199a',
         'agent_99585d7afa91',
         'master_fed79e247b00'
       )
   and status = 'processing'
   and lease_expires_at < now();
