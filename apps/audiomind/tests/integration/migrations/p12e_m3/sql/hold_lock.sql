-- Concurrency barrier: hold ACCESS EXCLUSIVE on dsp_jobs for 3 s so that two
-- runs queue behind it and are released together.
begin;
lock table public.dsp_jobs in access exclusive mode;
select pg_sleep(3);
commit;
