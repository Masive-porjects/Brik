-- An index that already owns the name Part 1 uses, with a different definition.
create index dsp_jobs_lease_expires_at_idx on public.dsp_jobs (created_at);
