-- P1.2-C harness: STUBS of Supabase-provided objects. Applied per scenario
-- database BEFORE any repository migration. Not repository schema and not
-- claimed equivalent to Supabase Hosted.
--
-- S1 auth.users      single uuid PK column.
-- S2 auth.uid()      JWT "sub" from PostgREST GUCs (never set here: no PostgREST).
-- S3 roles           anon, authenticated, service_role (BYPASSRLS). Roles are
--                    cluster-wide, so creation is guarded to be re-runnable.
-- S4 privileges      default ALL on public tables to the three API roles.

do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'anon') then
        create role anon nologin noinherit;
    end if;
    if not exists (select 1 from pg_roles where rolname = 'authenticated') then
        create role authenticated nologin noinherit;
    end if;
    if not exists (select 1 from pg_roles where rolname = 'service_role') then
        create role service_role nologin noinherit bypassrls;
    end if;
end
$$;

create schema if not exists auth;

create table if not exists auth.users (
    id uuid primary key
);

create or replace function auth.uid() returns uuid
language sql stable
as $$
    select nullif(
        coalesce(
            current_setting('request.jwt.claim.sub', true),
            nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub'
        ),
        ''
    )::uuid
$$;

grant usage on schema public to anon, authenticated, service_role;
grant usage on schema auth to anon, authenticated, service_role;

alter default privileges in schema public
    grant all on tables to anon, authenticated, service_role;
