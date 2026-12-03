-- P1 harness: LOCAL STUBS of Supabase-provided objects.
--
-- None of this is repository schema. These are minimal stand-ins for objects
-- that Supabase Hosted provides, so the repository migrations can be applied
-- to a vanilla PostgreSQL 15. They are NOT claimed to be equivalent to
-- Supabase Hosted.
--
-- S1 auth.users       -> one uuid column only (real table has many more).
-- S2 auth.uid()       -> reads the JWT "sub" claim from the PostgREST GUCs.
-- S3 roles            -> anon, authenticated, service_role (BYPASSRLS),
--                        authenticator (LOGIN, used by PostgREST).
-- S4 privileges       -> default ALL on public tables/sequences/functions for
--                        the three API roles; RLS then decides row access.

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

create role anon nologin noinherit;
create role authenticated nologin noinherit;
create role service_role nologin noinherit bypassrls;
create role authenticator login noinherit password 'p1-local-auth';

grant anon, authenticated, service_role to authenticator;

grant usage on schema public to anon, authenticated, service_role;
grant usage on schema auth to anon, authenticated, service_role;
grant execute on function auth.uid() to anon, authenticated, service_role;

alter default privileges in schema public
    grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public
    grant all on sequences to anon, authenticated, service_role;
alter default privileges in schema public
    grant all on functions to anon, authenticated, service_role;
