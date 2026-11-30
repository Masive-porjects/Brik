-- RB-7 closure: fenced cancellation and identity-guarded finalization.
--
-- Additive follow-up to 20261124000000_add_rb7_fencing.sql; apply AFTER that
-- migration. This file never drops tables, columns or rows, and never changes
-- RLS on existing tables. It replaces the body of rb7_finalize_master with
-- stricter replay guards (same signature, same grants) and adds two private
-- RPCs. No hosted migration is executed by this change.
--
-- Authority contract
-- ------------------
-- Every protected call presents the immutable (job_id, authority_generation,
-- operation_id) token issued at job creation. A generation alone is not
-- authority: cancellation and takeover also rotate operation_id, so a stale
-- worker cannot match either predicate.
--
-- Lost updates
-- ------------
-- SupabaseJobStore.update() still reads only as a JSON merge base and carries
-- updated_at into the conditional UPDATE, retrying on a conflict. That is a
-- single atomic compare-and-set per write, so no separate JSONB merge helper
-- is needed here.


-- Cancellation under the current authority. Unlike the historical
-- rb7_cancel_job, generation AND operation_id are mandatory and the operation
-- id is rotated in the same UPDATE, so no old token can match a later attempt.
create or replace function public.rb7_cancel_job_fenced(
    p_job_id text,
    p_authority_generation bigint,
    p_operation_id uuid,
    p_reason text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    v_job public.dsp_jobs%rowtype;
begin
    if p_job_id is null or btrim(p_job_id) = '' then
        return jsonb_build_object('status', 'rejected', 'reason', 'job id missing');
    end if;
    if p_authority_generation is null or p_authority_generation < 1 then
        return jsonb_build_object(
            'status', 'rejected', 'reason', 'authority generation missing'
        );
    end if;
    if p_operation_id is null then
        return jsonb_build_object('status', 'rejected', 'reason', 'operation id missing');
    end if;

    select * into v_job
      from public.dsp_jobs
     where job_id = p_job_id
       for update;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'job not found');
    end if;
    if v_job.status <> 'processing' then
        return jsonb_build_object('status', 'rejected', 'reason', 'job is terminal');
    end if;
    if v_job.authority_generation <> p_authority_generation then
        return jsonb_build_object('status', 'rejected', 'reason', 'stale generation');
    end if;
    if v_job.operation_id is distinct from p_operation_id then
        return jsonb_build_object('status', 'rejected', 'reason', 'operation mismatch');
    end if;

    update public.dsp_jobs
       set status = 'error',
           error = coalesce(p_reason, 'cancelled'),
           authority_generation = authority_generation + 1,
           operation_id = gen_random_uuid(),
           lease_expires_at = null,
           updated_at = now()
     where job_id = p_job_id
       and authority_generation = p_authority_generation
       and operation_id = p_operation_id
    returning * into v_job;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'authority changed');
    end if;

    return jsonb_build_object('status', 'success', 'job', to_jsonb(v_job));
end;
$$;


-- Finalization with identity guards on BOTH paths. The historical replay
-- branch accepted any replay carrying the operation id; it now also checks the
-- authority, owner, track, master and outbox event type before reporting
-- "already_finalized". The fresh path keeps the single transaction that
-- commits job status, master publication and the outbox row together.
create or replace function public.rb7_finalize_master(
    p_job_id text,
    p_authority_generation bigint,
    p_operation_id uuid,
    p_master_id uuid,
    p_user_id uuid,
    p_track_id uuid,
    p_status text,
    p_result jsonb default '{}'::jsonb,
    p_error text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    v_job public.dsp_jobs%rowtype;
    v_master public.masters%rowtype;
    v_outbox public.rb7_outbox%rowtype;
    v_event_type text;
begin
    if p_job_id is null or btrim(p_job_id) = '' then
        return jsonb_build_object('status', 'rejected', 'reason', 'job id missing');
    end if;
    if p_authority_generation is null or p_authority_generation < 1 then
        return jsonb_build_object(
            'status', 'rejected', 'reason', 'authority generation missing'
        );
    end if;
    if p_operation_id is null or p_master_id is null
       or p_user_id is null or p_track_id is null then
        return jsonb_build_object('status', 'rejected', 'reason', 'identity missing');
    end if;
    if p_status not in ('completed', 'error') then
        return jsonb_build_object('status', 'rejected', 'reason', 'invalid status');
    end if;

    v_event_type := case when p_status = 'completed'
        then 'master_job_completed' else 'master_job_failed' end;

    select * into v_job
      from public.dsp_jobs
     where job_id = p_job_id
       for update;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'job not found');
    end if;

    -- Idempotent replay of an operation that was already committed. Identity
    -- must match exactly; otherwise this is a different execution attempting
    -- to reuse someone else's finalized operation.
    if v_job.finalized_operation_id = p_operation_id then
        if v_job.authority_generation <> p_authority_generation
           or v_job.operation_id is distinct from p_operation_id then
            return jsonb_build_object('status', 'rejected', 'reason', 'stale authority');
        end if;

        select * into v_outbox
          from public.rb7_outbox
         where operation_id = p_operation_id;

        if not found then
            return jsonb_build_object('status', 'rejected', 'reason', 'outbox missing');
        end if;
        if v_outbox.job_id <> p_job_id
           or v_outbox.master_id <> p_master_id
           or v_outbox.user_id <> p_user_id
           or v_outbox.track_id <> p_track_id then
            return jsonb_build_object('status', 'rejected', 'reason', 'outbox mismatch');
        end if;
        if v_outbox.event_type is distinct from v_event_type then
            return jsonb_build_object(
                'status', 'rejected', 'reason', 'outbox event mismatch'
            );
        end if;

        select * into v_master
          from public.masters
         where id = p_master_id;

        if not found
           or v_master.job_id is distinct from p_job_id
           or v_master.user_id <> p_user_id
           or v_master.track_id <> p_track_id then
            return jsonb_build_object('status', 'rejected', 'reason', 'master mismatch');
        end if;
        if p_status = 'completed' and v_master.status <> 'completed' then
            return jsonb_build_object(
                'status', 'rejected', 'reason', 'master status mismatch'
            );
        end if;

        return jsonb_build_object(
            'status', 'already_finalized',
            'job', to_jsonb(v_job),
            'master', to_jsonb(v_master),
            'outbox', to_jsonb(v_outbox)
        );
    end if;

    if v_job.status <> 'processing' then
        return jsonb_build_object('status', 'rejected', 'reason', 'job is terminal');
    end if;
    if v_job.authority_generation <> p_authority_generation then
        return jsonb_build_object('status', 'rejected', 'reason', 'stale generation');
    end if;
    if v_job.operation_id is distinct from p_operation_id then
        return jsonb_build_object('status', 'rejected', 'reason', 'operation mismatch');
    end if;
    if v_job.lease_expires_at is null or v_job.lease_expires_at <= now() then
        return jsonb_build_object('status', 'rejected', 'reason', 'lease expired');
    end if;

    select * into v_master
      from public.masters
     where id = p_master_id
       for update;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'master not found');
    end if;
    if v_master.job_id is distinct from p_job_id
       or v_master.authority_generation is distinct from p_authority_generation
       or v_master.operation_id is distinct from p_operation_id
       or v_master.user_id <> p_user_id
       or v_master.track_id <> p_track_id
       or v_master.status <> 'pending' then
        return jsonb_build_object('status', 'rejected', 'reason', 'master does not match job');
    end if;

    update public.dsp_jobs
       set status = p_status,
           progress = case when p_status = 'completed' then 100 else progress end,
           result = coalesce(p_result, '{}'::jsonb),
           error = p_error,
           lease_expires_at = null,
           finalized_operation_id = p_operation_id,
           updated_at = now()
     where job_id = p_job_id
       and authority_generation = p_authority_generation
       and operation_id = p_operation_id
    returning * into v_job;

    if not found then
        raise exception 'RB-7 job update lost its authority during finalization';
    end if;

    if p_status = 'completed' then
        update public.masters
           set status = 'completed',
               published_at = now()
         where id = p_master_id
           and job_id = p_job_id
           and authority_generation = p_authority_generation
           and operation_id = p_operation_id
           and user_id = p_user_id
           and track_id = p_track_id
           and status = 'pending'
        returning * into v_master;

        if not found then
            raise exception 'RB-7 master publication lost its authority during finalization';
        end if;
    end if;

    -- Primary keyed by operation_id: a conflict is an invariant violation and
    -- rolls back the whole finalization.
    insert into public.rb7_outbox (
        operation_id, job_id, master_id, user_id, track_id, event_type, payload
    ) values (
        p_operation_id, p_job_id, p_master_id, p_user_id, p_track_id,
        v_event_type, coalesce(p_result, '{}'::jsonb)
    )
    returning * into v_outbox;

    return jsonb_build_object(
        'status', 'success',
        'job', to_jsonb(v_job),
        'master', to_jsonb(v_master),
        'outbox', to_jsonb(v_outbox)
    );
end;
$$;


-- Guarded recovery after an ambiguous transport result. Strictly read-only:
-- no UPDATE, INSERT or DELETE, and no publication side effect. The same
-- identity fields as finalization are required so a different job, owner,
-- track or outbox event cannot be reported as a committed publication.
create or replace function public.rb7_get_finalization_fenced(
    p_job_id text,
    p_authority_generation bigint,
    p_operation_id uuid,
    p_master_id uuid,
    p_user_id uuid,
    p_track_id uuid,
    p_event_type text default 'master_job_completed'
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    v_job public.dsp_jobs%rowtype;
    v_master public.masters%rowtype;
    v_outbox public.rb7_outbox%rowtype;
begin
    if p_job_id is null or btrim(p_job_id) = '' then
        return jsonb_build_object('status', 'rejected', 'reason', 'job id missing');
    end if;
    if p_authority_generation is null or p_authority_generation < 1 then
        return jsonb_build_object(
            'status', 'rejected', 'reason', 'authority generation missing'
        );
    end if;
    if p_operation_id is null or p_master_id is null
       or p_user_id is null or p_track_id is null then
        return jsonb_build_object('status', 'rejected', 'reason', 'identity missing');
    end if;
    if p_event_type is null or btrim(p_event_type) = '' then
        return jsonb_build_object('status', 'rejected', 'reason', 'event type missing');
    end if;

    select * into v_job
      from public.dsp_jobs
     where job_id = p_job_id;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'job not found');
    end if;
    if v_job.authority_generation <> p_authority_generation then
        return jsonb_build_object('status', 'rejected', 'reason', 'stale generation');
    end if;
    if v_job.operation_id is distinct from p_operation_id then
        return jsonb_build_object('status', 'rejected', 'reason', 'operation mismatch');
    end if;
    if v_job.finalized_operation_id is distinct from p_operation_id then
        if v_job.status = 'processing' then
            return jsonb_build_object('status', 'rejected', 'reason', 'pending');
        end if;
        return jsonb_build_object(
            'status', 'rejected', 'reason', 'other operation finalized'
        );
    end if;

    select * into v_outbox
      from public.rb7_outbox
     where operation_id = p_operation_id;

    if not found
       or v_outbox.job_id <> p_job_id
       or v_outbox.master_id <> p_master_id
       or v_outbox.user_id <> p_user_id
       or v_outbox.track_id <> p_track_id
       or v_outbox.event_type is distinct from p_event_type then
        return jsonb_build_object('status', 'rejected', 'reason', 'outbox mismatch');
    end if;

    select * into v_master
      from public.masters
     where id = p_master_id;

    if not found
       or v_master.job_id is distinct from p_job_id
       or v_master.user_id <> p_user_id
       or v_master.track_id <> p_track_id then
        return jsonb_build_object('status', 'rejected', 'reason', 'master mismatch');
    end if;

    return jsonb_build_object(
        'status', 'success',
        'job', to_jsonb(v_job),
        'master', to_jsonb(v_master),
        'outbox', to_jsonb(v_outbox)
    );
end;
$$;


-- Least privilege: worker/authenticated paths never acquire, cancel, finalize
-- or recover another user's authority through these private functions.
revoke all on function public.rb7_cancel_job_fenced(text, bigint, uuid, text)
    from public, anon, authenticated;
grant execute on function public.rb7_cancel_job_fenced(text, bigint, uuid, text)
    to service_role;

revoke all on function public.rb7_finalize_master(
    text, bigint, uuid, uuid, uuid, uuid, text, jsonb, text
) from public, anon, authenticated;
grant execute on function public.rb7_finalize_master(
    text, bigint, uuid, uuid, uuid, uuid, text, jsonb, text
) to service_role;

revoke all on function public.rb7_get_finalization_fenced(
    text, bigint, uuid, uuid, uuid, uuid, text
) from public, anon, authenticated;
grant execute on function public.rb7_get_finalization_fenced(
    text, bigint, uuid, uuid, uuid, uuid, text
) to service_role;


-- Legacy RPCs remain defined for historical replay/tooling but must not be
-- callable by the service role. Current backend code uses only the fenced
-- variants above, so an old client cannot silently cancel or recover through
-- an unfenced contract.
revoke all on function public.rb7_cancel_job(text, bigint, text)
    from public, anon, authenticated, service_role;

revoke all on function public.rb7_get_finalization(text, uuid, uuid, uuid)
    from public, anon, authenticated, service_role;
