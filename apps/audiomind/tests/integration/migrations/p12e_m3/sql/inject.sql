-- Failure injection WITHOUT editing the input under test: a ddl_command_start
-- event trigger raises P0001 when the session sets p12e.fail_step (via
-- PGOPTIONS) and the statement being executed matches that step.
create function public.p12e_inject() returns event_trigger
language plpgsql as $$
declare
    step text := current_setting('p12e.fail_step', true);
    q text := lower(current_query());
    pattern text;
begin
    pattern := case step
        when 's1' then 'add column if not exists meta'
        when 's2' then 'add column if not exists lease_expires_at'
        when 's3' then 'comment on column public.dsp_jobs.meta '
        when 's4' then 'comment on column public.dsp_jobs.lease_expires_at'
        when 's5' then 'create index if not exists dsp_jobs_lease_expires_at_idx'
    end;
    if pattern is not null and strpos(q, pattern) > 0 then
        raise exception 'P12E injected failure at step %', step using errcode = 'P0001';
    end if;
end
$$;
create event trigger p12e_inject on ddl_command_start execute function public.p12e_inject();
