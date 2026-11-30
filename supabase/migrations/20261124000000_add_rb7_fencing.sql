-- RB-7: stale-worker fencing and transactional master publication.
--
-- This migration is additive. It never removes rows, never deletes orphaned
-- objects and never changes RLS on existing tables. The backend uses the
-- service_role key; browser clients keep polling FastAPI instead of touching
-- these objects directly.
--
-- Authority model
-- ---------------
-- dsp_jobs.authority_generation is monotonic and is advanced ONLY inside the
-- private PostgreSQL functions below. A worker that lost a lease or was
-- cancelled cannot renew it, finish the job or publish a master: every write
-- must present the generation it was granted.
--
-- Transactional boundary
-- ----------------------
-- rb7_finalize_master() re-checks owner, generation, lease, job-master linkage
-- and pending status, then commits job status, master status and the outbox row
-- in one transaction. If the outbox insert fails, the whole call fails and no
-- contradictory state becomes visible.

alter table public.dsp_jobs
    add column if not exists authority_generation bigint not null default 1
        check (authority_generation > 0);

alter table public.dsp_jobs
    add column if not exists operation_id uuid;

alter table public.dsp_jobs
    add column if not exists finalized_operation_id uuid;

create unique index if not exists dsp_jobs_operation_id_uidx
    on public.dsp_jobs (operation_id)
    where operation_id is not null;

alter table public.masters
    add column if not exists job_id text;

alter table public.masters
    add column if not exists authority_generation bigint;

alter table public.masters
    add column if not exists operation_id uuid;

alter table public.masters
    add column if not exists published_at timestamptz;

create unique index if not exists masters_operation_id_uidx
    on public.masters (operation_id)
    where operation_id is not null;

create index if not exists masters_job_id_idx
    on public.masters (job_id)
    where job_id is not null;

comment on column public.dsp_jobs.authority_generation is
    'Monotonic fencing token. Only rb7_takeover_job/rb7_cancel_job may increment it.';
comment on column public.dsp_jobs.operation_id is
    'Idempotency key of this logical job attempt; a new attempt uses a new job_id.';
comment on column public.dsp_jobs.finalized_operation_id is
    'Operation id whose finalization was committed. Replays are idempotent.';
comment on column public.masters.job_id is
    'Explicit link to the dsp_jobs row that produced this master (RB-7).';
comment on column public.masters.authority_generation is
    'Generation that was valid when this pending master row was inserted.';

-- Durable event log written in the SAME transaction as publication. A separate
-- dispatcher may later mirror these rows into track_events; the outbox is the
-- authoritative record and no best-effort INSERT is trusted for consistency.
create table if not exists public.rb7_outbox (
    operation_id uuid primary key,
    job_id text not null,
    master_id uuid not null,
    user_id uuid not null,
    track_id uuid not null,
    event_type text not null,
    payload jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    delivered_at timestamptz
);

alter table public.rb7_outbox enable row level security;

comment on table public.rb7_outbox is
    'Transactional outbox for RB-7 master finalization. Service role only.';


-- Takeover: only after PostgreSQL itself agrees the lease has expired.
create or replace function public.rb7_takeover_job(
    p_job_id text,
    p_lease_seconds integer default 900
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    v_job public.dsp_jobs%rowtype;
begin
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

    if v_job.lease_expires_at is not null and v_job.lease_expires_at > now() then
        return jsonb_build_object('status', 'rejected', 'reason', 'lease still live');
    end if;

    update public.dsp_jobs
       set authority_generation = authority_generation + 1,
           operation_id = gen_random_uuid(),
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
     where job_id = p_job_id
       and authority_generation = v_job.authority_generation
     returning * into v_job;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'authority changed');
    end if;

    return jsonb_build_object('status', 'success', 'job', to_jsonb(v_job));
end;
$$;


-- Cancellation: terminal, non-destructive, and invalidates prior authority.
create or replace function public.rb7_cancel_job(
    p_job_id text,
    p_authority_generation bigint default null,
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
    select * into v_job
      from public.dsp_jobs
     where job_id = p_job_id
       for update;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'job not found');
    end if;

    if p_authority_generation is not null
       and v_job.authority_generation <> p_authority_generation then
        return jsonb_build_object('status', 'rejected', 'reason', 'stale generation');
    end if;

    if v_job.status <> 'processing' then
        return jsonb_build_object('status', 'rejected', 'reason', 'job is terminal');
    end if;

    update public.dsp_jobs
       set status = 'error',
           error = coalesce(p_reason, 'cancelled'),
           authority_generation = authority_generation + 1,
           lease_expires_at = null,
           updated_at = now()
     where job_id = p_job_id
       and authority_generation = v_job.authority_generation
     returning * into v_job;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'authority changed');
    end if;

    return jsonb_build_object('status', 'success', 'job', to_jsonb(v_job));
end;
$$;


-- Finalization: the single atomic path from pending artifact to published master.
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
    if p_status not in ('completed', 'error') then
        return jsonb_build_object('status', 'rejected', 'reason', 'invalid status');
    end if;

    select * into v_job
      from public.dsp_jobs
     where job_id = p_job_id
       for update;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'job not found');
    end if;

    -- Idempotent retry of an operation that was already committed.
    if v_job.finalized_operation_id = p_operation_id then
        select * into v_outbox
          from public.rb7_outbox
         where operation_id = p_operation_id;

        if not found or v_outbox.master_id <> p_master_id then
            return jsonb_build_object('status', 'rejected', 'reason', 'outbox mismatch');
        end if;

        select * into v_master
          from public.masters
         where id = p_master_id;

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

    v_event_type := case when p_status = 'completed'
        then 'master_job_completed' else 'master_job_failed' end;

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
           and status = 'pending'
         returning * into v_master;

        if not found then
            raise exception 'RB-7 master publication lost its authority during finalization';
        end if;
    end if;

    -- Plain INSERT on a primary keyed operation id: a conflict here is a real
    -- invariant violation and must roll back the whole finalization.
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


-- Recovery after an ambiguous transport result. Never writes.
create or replace function public.rb7_get_finalization(
    p_job_id text,
    p_operation_id uuid,
    p_master_id uuid,
    p_user_id uuid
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
    select * into v_job
      from public.dsp_jobs
     where job_id = p_job_id;

    if not found then
        return jsonb_build_object('status', 'rejected', 'reason', 'job not found');
    end if;

    if v_job.finalized_operation_id is distinct from p_operation_id then
        if v_job.status = 'processing' then
            return jsonb_build_object('status', 'pending');
        end if;
        return jsonb_build_object('status', 'rejected', 'reason', 'other operation finalized');
    end if;

    select * into v_outbox
      from public.rb7_outbox
     where operation_id = p_operation_id;

    if not found or v_outbox.master_id <> p_master_id
       or v_outbox.user_id <> p_user_id then
        return jsonb_build_object('status', 'rejected', 'reason', 'outbox mismatch');
    end if;

    select * into v_master
      from public.masters
     where id = p_master_id;

    return jsonb_build_object(
        'status', 'success',
        'job', to_jsonb(v_job),
        'master', to_jsonb(v_master),
        'outbox', to_jsonb(v_outbox)
    );
end;
$$;


-- Least privilege: the worker authenticates as service_role. These functions
-- are private; anon/authenticated must not acquire a new authority or publish.
revoke all on function public.rb7_takeover_job(text, integer)
    from public, anon, authenticated;
grant execute on function public.rb7_takeover_job(text, integer)
    to service_role;

revoke all on function public.rb7_cancel_job(text, bigint, text)
    from public, anon, authenticated;
grant execute on function public.rb7_cancel_job(text, bigint, text)
    to service_role;

revoke all on function public.rb7_finalize_master(
    text, bigint, uuid, uuid, uuid, uuid, text, jsonb, text
) from public, anon, authenticated;
grant execute on function public.rb7_finalize_master(
    text, bigint, uuid, uuid, uuid, uuid, text, jsonb, text
) to service_role;

revoke all on function public.rb7_get_finalization(text, uuid, uuid, uuid)
    from public, anon, authenticated;
grant execute on function public.rb7_get_finalization(text, uuid, uuid, uuid)
    to service_role;

revoke all on public.rb7_outbox from public, anon, authenticated;
grant select, insert on public.rb7_outbox to service_role;
