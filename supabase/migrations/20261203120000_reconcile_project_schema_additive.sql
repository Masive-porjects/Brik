-- Bloque 2b U3 — additive reconciliation of the project schema.
--
-- The hosted develop database (ref cugltenppujxjuesrqim) received an older
-- shape of projects / audio_assets / project_states before
-- 20261008120000_create_project_document.sql existed, so that migration's
-- `create table if not exists` statements were no-ops there and the columns the
-- backend writes today never arrived. This migration adds ONLY what is missing:
-- new columns (all nullable or defaulted, the three tables were empty when it
-- was written), the project_documents table with RLS on that NEW table, and
-- indexes. It drops nothing, alters no existing column, rewrites no data and
-- changes no RLS policy of an existing table. Every statement is idempotent.
--
-- NOT covered here (owner decision, see docs/recovery/backlog.md "B2b U3"):
-- the legacy NOT NULL column audio_assets.type, which the backend never writes,
-- still rejects inserts on develop until it is relaxed or removed.

-- ── projects ────────────────────────────────────────────────────────────────
alter table public.projects add column if not exists bpm integer;
alter table public.projects add column if not exists musical_key text;

create index if not exists projects_user_id_updated_at_idx
    on public.projects (user_id, updated_at desc);

-- ── audio_assets ────────────────────────────────────────────────────────────
-- `kind` stays nullable here so the statement cannot fail on existing rows; the
-- CHECK still rejects any value outside the vocabulary the backend writes.
alter table public.audio_assets add column if not exists kind text
    check (kind in ('original', 'stem', 'master'));
alter table public.audio_assets add column if not exists stem_name text;
alter table public.audio_assets add column if not exists media_hash text;
alter table public.audio_assets add column if not exists original_filename text;
alter table public.audio_assets add column if not exists sample_rate integer;
alter table public.audio_assets add column if not exists channels integer;
alter table public.audio_assets add column if not exists format text;
alter table public.audio_assets add column if not exists size_bytes bigint;

create index if not exists audio_assets_project_id_created_at_idx
    on public.audio_assets (project_id, created_at desc);
create index if not exists audio_assets_user_media_hash_idx
    on public.audio_assets (user_id, media_hash)
    where media_hash is not null;

-- ── project_states ──────────────────────────────────────────────────────────
alter table public.project_states add column if not exists user_id uuid
    references auth.users (id) on delete cascade;
alter table public.project_states add column if not exists state jsonb
    not null default '{}'::jsonb;

-- ── project_documents (new table) ───────────────────────────────────────────
create table if not exists public.project_documents (
    id uuid primary key default gen_random_uuid(),
    project_id uuid not null unique references public.projects (id) on delete cascade,
    user_id uuid not null references auth.users (id) on delete cascade,
    version integer not null default 1,
    document_json jsonb not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists project_documents_user_id_idx
    on public.project_documents (user_id);

alter table public.project_documents enable row level security;

do $$
begin
    if not exists (select 1 from pg_policies where schemaname = 'public'
                   and tablename = 'project_documents' and policyname = 'document_select_own') then
        create policy "document_select_own" on public.project_documents
            for select using (auth.uid() = user_id);
    end if;
    if not exists (select 1 from pg_policies where schemaname = 'public'
                   and tablename = 'project_documents' and policyname = 'document_insert_own') then
        create policy "document_insert_own" on public.project_documents
            for insert with check (auth.uid() = user_id);
    end if;
    if not exists (select 1 from pg_policies where schemaname = 'public'
                   and tablename = 'project_documents' and policyname = 'document_update_own') then
        create policy "document_update_own" on public.project_documents
            for update using (auth.uid() = user_id) with check (auth.uid() = user_id);
    end if;
    if not exists (select 1 from pg_policies where schemaname = 'public'
                   and tablename = 'project_documents' and policyname = 'document_delete_own') then
        create policy "document_delete_own" on public.project_documents
            for delete using (auth.uid() = user_id);
    end if;
end
$$;
