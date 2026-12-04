# Runbook B4-1 — Proyecto Supabase develop separado

> Bloque 4. **Ejecutado el 2026-12-04.**
>
> - **develop** = `hwcnxccqvwkcmrrgbbrr` (`WaveIA-develop`, us-east-1, Postgres 17).
> - **producción** = `cugltenppujxjuesrqim` — **prohibida** para comandos de desarrollo; solo lectura.
>
> Estado verificado al cierre: 14 tablas, 19 políticas RLS públicas, 11 funciones, 2 buckets, 5 políticas de
> `storage.objects`, 11 migraciones registradas y 0 filas de datos copiadas de producción.

## Antes de empezar

- [ ] Respaldo fresco de producción (`supabase db dump`, esquema y datos por separado) en
      `BrikMaster2027-preservation/supabase-backup-<fecha>/`.
- [ ] Decidir región (la misma que producción, para latencias comparables) y nombre (`WaveIA-develop`).

## 1. Crear el proyecto

1. Dashboard → New project (o `npx supabase projects create WaveIA-develop --org-id <org> --region <región>`).
2. Anotar la nueva ref en `docs/recovery/decisions.md` (actualizar D5).
3. Re-linkear el CLI: `npx supabase link --project-ref <ref-develop>`. Comprobar `supabase/.temp/project-ref`;
   mientras apunte a develop, cualquier `db push` va a develop y **nunca** a producción.
4. Los scripts de guard (`sbq.sh`/`sbapply.sh` o equivalentes) deben aceptar solo la ref nueva.

## 2. Replicar el esquema

Producción **no tiene historial de migraciones** (`supabase_migrations.schema_migrations` no existe): varias tablas
se crearon a mano. Por eso las migraciones del repo solas no reproducen el esquema.

1. Aplicar el dump de esquema de producción al proyecto nuevo:
   `npx supabase db query --remote=<ref-develop> --yes --file <backup>/schema.sql`
2. Verificar que existen las 14 tablas (`tracks`, `masters`, `track_events`, `profiles`, `role_audit_logs`,
   `sessions`, `dsp_jobs`, `rb7_outbox`, `projects`, `audio_assets`, `project_states`, `project_documents`,
   `jobs`, `track_drafts`), las RPC `rb7_*`, `update_user_role`, `get_role_audit_history`, y los helpers
   `email_taken_by_other_user` e `is_admin`.
3. Aplicar, en transacción y una por una, las migraciones aditivas posteriores al dump:
   `20261204120000_tracks_update_with_check.sql`, `20261204120100_fail_stale_dsp_jobs.sql`,
   `20261204130100_profiles_security_definer_helpers.sql`, `20261204140000_projects_soft_delete.sql`.
   Son idempotentes (`IF NOT EXISTS` / `CREATE OR REPLACE` / `DROP POLICY IF EXISTS`).
4. Registrar el historial para que `supabase migration list` compare de verdad:

   ```bash
   npx supabase migration repair --remote=<ref-develop> --status applied --yes \
     20260930183000 20261002230400 20261005180000 20261005220000 \
     20261008120000 20261008140000 20261203120000 \
     20261204120000 20261204120100 20261204130100 20261204140000
   ```

   `--yes` es obligatorio en modo agente para destinos alojados; sin él el CLI aborta sin cambiar nada.
5. **No** copiar datos de usuarios reales. Si hacen falta datos de prueba, crearlos con un seed propio.
6. `supabase/pending-migrations/` en develop (decisión del owner, 2026-12-04): se aplicaron los dos triggers del
   Bloque 3B, `20261204130000_audio_assets_r2_key_service_only.sql` (S2b) y
   `20261204140100_projects_deleted_at_service_only.sql` (B5), tras el respaldo
   `BrikMaster2027-preservation/supabase-backup-develop-2026-12-04_1520/`. Verificado: ambos triggers existen y
   están habilitados. **No** se aplicó `20261204130200_profiles_select_own_or_admin.sql` (S3 paso 3). En
   producción ninguna de las tres está aplicada: van con su deploy (runbook B4-5).

### ⚠️ Lo que un dump `--schema public` NO trae

Verificado con el dump del 2026-12-04. Estas tres cosas hay que recrearlas a mano o el proyecto queda a medias:

| Falta | Síntoma |
|---|---|
| **Triggers** (ni de `public` ni de `auth`) | Los usuarios se crean en Auth pero **no aparece su fila en `profiles`** |
| **Buckets de Storage** | El Studio falla al subir audio |
| **Políticas de `storage.objects`** | Las subidas y descargas dan 403 |

#### Triggers

El dump no contiene ni un `CREATE TRIGGER`. Producción tiene exactamente dos:

```sql
-- Se dispara cuando Supabase Auth crea un usuario.
drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- Impide que un usuario se auto-escale a admin.
drop trigger if exists on_profile_role_update on public.profiles;
create trigger on_profile_role_update
  before update on public.profiles
  for each row execute function public.prevent_self_role_escalation();
```

Si ya existen usuarios creados antes del trigger, rellenar sus perfiles:

```sql
insert into public.profiles (id, email, display_name, avatar_url, role)
select u.id, u.email,
  coalesce(u.raw_user_meta_data->>'full_name', u.raw_user_meta_data->>'name',
           split_part(coalesce(u.email, 'user'), '@', 1)),
  coalesce(u.raw_user_meta_data->>'avatar_url', u.raw_user_meta_data->>'picture', ''),
  'user'
from auth.users u
on conflict (id) do nothing;
```

Verificación:

```sql
select n.nspname, c.relname, t.tgname, p.proname
from pg_trigger t
join pg_class c on c.oid = t.tgrelid
join pg_namespace n on n.oid = c.relnamespace
join pg_proc p on p.oid = t.tgfoid
where not t.tgisinternal and n.nspname in ('auth', 'public');
```

## 3. RLS

Las políticas de `public` **sí** vienen en el dump. Comparar con producción política por política:

```sql
select tablename, policyname, cmd, roles::text, qual, with_check
from pg_policies where schemaname = 'public' order by 1, 2;
```

Deben coincidir exactamente (incluye `tracks` UPDATE con `with_check`, B3A U4).

Para leer producción sin credenciales de escritura se puede usar el CLI contra la ref de producción con
`--read-only`:

```bash
npx supabase db query --remote=cugltenppujxjuesrqim --read-only "select ..."
```

Funciona aunque el proyecto no sea el linkeado y no pide contraseña de base de datos.

## 4. Auth

En Dashboard → Authentication del proyecto nuevo:

- [ ] Proveedores OAuth usados por el Studio (Google, Spotify, Discord, GitHub, LinkedIn: ver
      `apps/studio/src/features/auth/components/SocialIcons.tsx`). Crear **apps OAuth separadas** para develop o
      añadir la URL de callback de develop a las existentes.
- [ ] Site URL y Redirect URLs: el dominio de preview de Vercel y `http://localhost:3000/auth/callback`.
- [ ] Plantillas de email y remitente (copiar desde producción).
- [ ] Ajustes de seguridad (confirmación de email, rate limits) iguales a producción.

Esto **no** se replica por SQL: vive en la configuración del proyecto y se hace a mano en el dashboard.

## 5. Storage

Los buckets y sus políticas **no** vienen en el dump `--schema public`: están en el esquema `storage`.
Configuración exacta de producción:

```sql
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values
  ('audio-originals', 'audio-originals', false, 209715200,
   array['audio/wav','audio/x-wav','audio/wave','audio/flac','audio/mpeg','audio/mp3','audio/aiff','audio/x-aiff']),
  ('audio-masters', 'audio-masters', false, 209715200,
   array['audio/wav','audio/x-wav','audio/flac','audio/mpeg'])
on conflict (id) do update
  set public = false,
      file_size_limit = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;
```

Las 5 políticas de `storage.objects` (nombres, comandos y roles exactos):

```sql
drop policy if exists "Users can read their own originals" on storage.objects;
create policy "Users can read their own originals" on storage.objects
  for select to public
  using (bucket_id = 'audio-originals' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "Users can upload their own originals" on storage.objects;
create policy "Users can upload their own originals" on storage.objects
  for insert to public
  with check (bucket_id = 'audio-originals' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "Users can read their own masters" on storage.objects;
create policy "Users can read their own masters" on storage.objects
  for select to authenticated
  using (bucket_id = 'audio-masters' and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists "Users can upload their own masters" on storage.objects;
create policy "Users can upload their own masters" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'audio-masters' and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists "Users can delete their own masters" on storage.objects;
create policy "Users can delete their own masters" on storage.objects
  for delete to authenticated
  using (bucket_id = 'audio-masters' and (storage.foldername(name))[1] = auth.uid()::text);
```

- [ ] Sin copiar objetos de producción.
- [ ] `audio-masters` no tiene política de escritura para el navegador: el Studio cae al fallback de
      `audio-originals`, igual que en producción.

## 6. Conectar los entornos

| Consumidor | Variable | Valor |
|---|---|---|
| `apps/audiomind/.env` (local) | `AUDIOMIND_SUPABASE_URL`, `AUDIOMIND_SUPABASE_SERVICE_ROLE_KEY` | proyecto develop |
| Worker `env.develop` (Cloudflare) | secretos `AUDIOMIND_SUPABASE_URL`, `_ANON_KEY`, `_SERVICE_ROLE_KEY` | proyecto develop |
| `apps/studio/.env.local` (local) | `NEXT_PUBLIC_SUPABASE_URL`, `_ANON_KEY`, `NEXT_PUBLIC_API_URL` | develop + worker develop |
| Vercel **Preview + Development** | las tres `NEXT_PUBLIC_*` | develop + worker develop |
| Vercel **Production** | las tres `NEXT_PUBLIC_*` | producción (sin cambios) |

Notas:

- **El worker develop hay que reapuntarlo explícitamente.** Si sus secretos de Supabase siguen apuntando al
  proyecto compartido viejo, todo lo que se pruebe en develop escribe en producción. Comprobarlo con
  `npx wrangler secret list --env develop` y volver a subirlos:

  ```bash
  npx wrangler secret bulk <archivo.json> --env develop
  ```

  El JSON lleva `AUDIOMIND_SUPABASE_URL`, `AUDIOMIND_SUPABASE_ANON_KEY` y
  `AUDIOMIND_SUPABASE_SERVICE_ROLE_KEY`. Los valores no se pueden leer después: solo reemplazar.
- **Vercel**: las tres `NEXT_PUBLIC_*` estaban compartidas por Production+Preview+Development. Se separaron en
  dos entradas por variable (Production con el valor de producción; Preview+Development con el de develop).
  Los valores se cambian por API/CLI, no por dashboard, para no tocar producción por accidente.
- Un cambio de variable de entorno **no** afecta a los deployments ya creados: hay que redeployar el preview.
- El worker develop ejecuta la imagen construida en el deploy, no el árbol local. Tras cambiar secretos, verificar
  con `GET https://waveai-orchestrator-develop.waveiamusic.workers.dev/health`.

## 7. Verificación

Estado real del 2026-12-04:

- [x] `select count(*)` en las 14 tablas públicas de develop = 0.
- [x] Paridad de columnas: develop 139 vs producción 138. La única diferencia es `projects.deleted_at`.
- [x] `projects.deleted_at` presente; `email_taken_by_other_user()` presente.
- [x] 2 buckets privados, límite 200 MB, MIME exactos.
- [x] 5 políticas de `storage.objects` idénticas a producción.
- [x] 2 triggers (`on_auth_user_created`, `on_profile_role_update`).
- [x] Login de los usuarios de prueba (`qa1@waveia.test`, `qa2@waveia.test`) → 200 y fila en `profiles`.
- [ ] Login en el preview de Vercel → fila nueva en `profiles` de develop, **no** en producción.
- [ ] Subir un audio en el preview → objeto en `brikmaster-develop` y fila en `audio_assets` de develop.
- [ ] El guard de bucket (D9) sigue activo: develop declara `AUDIOMIND_ENVIRONMENT=develop`.

Las credenciales de los usuarios de prueba están fuera del repo, en
`BrikMaster2027-preservation/develop-test-users.txt`.

## 8. Pitfalls encontrados

- **Docker Desktop** puede fallar resolviendo `registry-1.docker.io` (DNS del daemon). Si pasa, la restauración
  se puede hacer con Node + `pg` directo al pooler, sin `psql` en contenedor. El deploy del contenedor sí necesita
  Docker: `npm run deploy:develop` desde `apps/orchestrator`.
- **`supabase migration repair`** necesita `--yes` en modo agente para proyectos alojados.
- El CLI etiqueta **cualquier** proyecto alojado como `· production` en sus mensajes, aunque sea develop. No es un
  error: mirar la ref (`hwcnx…` = develop, `cuglten…` = producción).
- La etiqueta `production` del CLI y la etiqueta `production` de Vercel no tienen relación.
- El build del contenedor es lento con red doméstica: apt (~240 MB) + torch + pesos de Demucs. Presupuestar
  30–50 minutos; el primer intento puede agotar timeouts de herramientas y hay que relanzarlo.
