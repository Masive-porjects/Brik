# Runbook B4-1 — Proyecto Supabase develop separado

> Bloque 4 · guía, **no ejecutada**. Hoy develop y producción comparten `cugltenppujxjuesrqim` (D5). Objetivo: un
> proyecto develop propio para que ningún cambio de desarrollo toque datos de usuarios reales.

## Antes de empezar

- [ ] Respaldo fresco de producción (`supabase db dump`, esquema y datos por separado) en
      `BrikMaster2027-preservation/supabase-backup-<fecha>/`. El del 2026-12-04 sirve como referencia de esquema.
- [ ] Decidir región (la misma que producción, para latencias comparables) y nombre (`WaveIA-develop`).

## 1. Crear el proyecto

1. Dashboard → New project (o `npx supabase projects create WaveIA-develop --org-id <org> --region <región>`).
2. Anotar la nueva ref en `docs/recovery/decisions.md` (actualizar D5: develop = nueva ref; producción =
   `cugltenppujxjuesrqim`, **prohibida** para comandos de desarrollo).
3. Actualizar los scripts de guard (`sbq.sh`/`sbapply.sh` o equivalentes) para que solo acepten la ref nueva.

## 2. Replicar el esquema

Producción **no tiene historial de migraciones** (`supabase_migrations.schema_migrations` no existe): varias tablas se
crearon a mano. Por eso las migraciones del repo solas no reproducen el esquema.

1. Aplicar el dump de esquema de producción al proyecto nuevo:
   `npx supabase db query --remote=<ref-develop> --yes --file <backup>/schema.sql`
   (si falla por objetos gestionados por Supabase, filtrar `auth.*`, `storage.*` y extensiones ya existentes).
2. Verificar que existen: `tracks`, `masters`, `track_events`, `profiles`, `role_audit_logs`, `sessions`, `dsp_jobs`,
   `rb7_outbox`, `projects`, `audio_assets`, `project_states`, `project_documents`, las RPC `rb7_*`,
   `update_user_role`, `get_role_audit_history` y el trigger `on_profile_role_update`.
3. Crear la tabla de historial (`npx supabase migration repair --status applied <versión>` por cada migración del
   repo) para que en adelante `supabase migration list` compare de verdad.
4. **No** copiar datos de usuarios reales. Si hacen falta datos de prueba, crearlos con un seed propio.

## 3. RLS

Comparar con producción política por política:

```sql
select tablename, policyname, cmd, roles::text, qual, with_check
from pg_policies where schemaname = 'public' order by 1, 2;
```

Deben coincidir exactamente (el dump de esquema las incluye). Incluye `tracks` UPDATE con `with_check` (B3A U4).

## 4. Auth

En Dashboard → Authentication del proyecto nuevo:

- [ ] Proveedores OAuth usados por el Studio (Google, Spotify, Discord, GitHub, LinkedIn: ver
      `apps/studio/src/features/auth/components/SocialIcons.tsx`). Crear **apps OAuth separadas** para develop o
      añadir la URL de callback de develop a las existentes.
- [ ] Site URL y Redirect URLs: el dominio de preview de Vercel y `http://localhost:3000/auth/callback`.
- [ ] Plantillas de email y remitente (copiar desde producción).
- [ ] Ajustes de seguridad (confirmación de email, rate limits) iguales a producción.

## 5. Storage

- [ ] Buckets `audio-originals` y `audio-masters`, **privados**, límite 200 MB (`file_size_limit = 209715200`), con
      las mismas políticas de `storage.objects` que producción (las trae el dump de esquema).
- [ ] Sin copiar objetos de producción.

## 6. Conectar los entornos

| Consumidor | Variable | Valor |
|---|---|---|
| `apps/audiomind/.env` (local) | `AUDIOMIND_SUPABASE_URL`, `AUDIOMIND_SUPABASE_SERVICE_ROLE_KEY` | proyecto develop |
| Worker `env.develop` | secretos `AUDIOMIND_SUPABASE_*` (`wrangler secret put ... --env develop`) | proyecto develop |
| Vercel **Preview** (Studio) | `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY` | proyecto develop |
| Vercel **Production** | lo mismo | `cugltenppujxjuesrqim` (sin cambios) |

## 7. Verificación

- [ ] `select count(*) from public.sessions` en develop = 0 (sin datos de producción).
- [ ] Login con un usuario de prueba en el preview → fila nueva en `profiles` de develop, **no** en producción.
- [ ] Subir un audio en el preview → objeto en `brikmaster-develop` y fila en `audio_assets` de develop.
- [ ] El guard de bucket (D9) sigue activo: develop declara `AUDIOMIND_ENVIRONMENT=develop`.
