-- P1.2-E.1 catalog snapshot of schema "public" (same query as the P1.2-C
-- harness sql/support/catalog.sql, copied so this harness mounts only its own
-- directory). Tables carry OIDs; every other section is OID-free.
select jsonb_build_object(
    'tables', (
        select coalesce(jsonb_agg(jsonb_build_object(
                   'name', c.relname, 'oid', c.oid::bigint, 'rls', c.relrowsecurity)
                 order by c.relname), '[]'::jsonb)
          from pg_class c
          join pg_namespace n on n.oid = c.relnamespace
         where n.nspname = 'public' and c.relkind = 'r'),
    'columns', (
        select coalesce(jsonb_agg(jsonb_build_object(
                   'table', table_name, 'column', column_name, 'type', data_type,
                   'nullable', is_nullable, 'default', column_default)
                 order by table_name, ordinal_position), '[]'::jsonb)
          from information_schema.columns
         where table_schema = 'public'),
    'constraints', (
        select coalesce(jsonb_agg(jsonb_build_object(
                   'table', cl.relname, 'name', co.conname, 'type', co.contype,
                   'def', pg_get_constraintdef(co.oid))
                 order by cl.relname, co.conname), '[]'::jsonb)
          from pg_constraint co
          join pg_class cl on cl.oid = co.conrelid
          join pg_namespace n on n.oid = cl.relnamespace
         where n.nspname = 'public'),
    'indexes', (
        select coalesce(jsonb_agg(jsonb_build_object(
                   'table', tablename, 'name', indexname, 'def', indexdef)
                 order by tablename, indexname), '[]'::jsonb)
          from pg_indexes
         where schemaname = 'public'),
    'policies', (
        select coalesce(jsonb_agg(jsonb_build_object(
                   'table', tablename, 'name', policyname, 'cmd', cmd,
                   'qual', qual, 'with_check', with_check)
                 order by tablename, policyname), '[]'::jsonb)
          from pg_policies
         where schemaname = 'public'),
    'comments', (
        select coalesce(jsonb_agg(jsonb_build_object(
                   'table', c.relname, 'column', a.attname, 'comment', d.description)
                 order by c.relname, a.attname nulls first), '[]'::jsonb)
          from pg_description d
          join pg_class c on c.oid = d.objoid and d.classoid = 'pg_class'::regclass
          join pg_namespace n on n.oid = c.relnamespace
          left join pg_attribute a
                 on a.attrelid = c.oid and a.attnum = d.objsubid and d.objsubid > 0
         where n.nspname = 'public' and c.relkind = 'r')
);
