# Runbook B4-5 — Checklist de salida a producción

> Bloque 4 · checklist para el owner. Nada de esto se ejecuta sin su decisión. Producción: Worker
> `waveai-orchestrator`, bucket `brikmaster-outputs`, Supabase `cugltenppujxjuesrqim`, Vercel Production.

## Flujo de ramas (decisión del owner, 2026-12-08)

- `develop` (en `waveia`, `Masive-porjects/Brik`) es la rama de trabajo: todo cambio nuevo se hace ahí (o en una rama
  corta que se integra a `develop`) y se prueba en develop (Worker `waveai-orchestrator-develop`, Supabase develop,
  preview de Vercel de la rama).
- `main` es producción (`brikmusic.online`). Solo avanza por **fast-forward** desde `develop`
  (`git push waveia develop:main`), nunca con commits propios: así no hay conflictos ni historias divergentes.
- `integration/r1-22` quedó igual a `develop` el 2026-12-08 y ya no recibe trabajo nuevo.
- El 2026-12-08 `main` (`1e94777`) es ancestro de `develop`: el primer paso a producción es un fast-forward de
  211 commits, sin conflictos de git. Lo que lo hace delicado es el entorno, no el merge.

## Orden de salida (no empujar `main` antes del paso 4)

Si Vercel Production publica `main` automáticamente, empujar `main` saca el Studio nuevo contra un backend y una
base viejos (las claves de `audio_assets` cambiaron de forma, ver "Despliegue"). Por eso `main` va casi al final:

1. Owner: todo lo de "Datos y respaldo", "Claves", "Vercel" (Node 24.x o 26.x, variables), "Supabase Auth" y
   "CORS" de abajo.
2. Respaldo `supabase db dump` de producción y migraciones **antes del deploy**: las de `supabase/migrations/`
   posteriores a `main` (`20261203120000`, `20261204120000`, `20261204120100`, `20261204130100`,
   `20261204140000`), verificando cada una.
3. Worker de producción: `npm run deploy:prod` desde `apps/orchestrator` en el commit de `develop` que sale, y
   `/health` = 200.
4. `git push waveia develop:main` → Vercel Production (o promoción del preview verificado).
5. Migraciones **después del deploy** (`supabase/pending-migrations/`) y la "Verificación posterior".

## Estado verificado de producción (2026-12-08, solo lectura)

- ✅ Worker `waveai-orchestrator` responde `/health` ok; el Studio de producción (`wave-ia-studio.vercel.app`)
  llama a `https://waveai-orchestrator.waveiamusic.workers.dev/api`.
- ✅ Supabase producción (`cugltenppujxjuesrqim`): Google, Discord, GitHub, Spotify y correo activos; registro abierto.
- ✅ Ya en la base: `projects.bpm/musical_key`, `audio_assets.kind/stem_name/media_hash` (migración `20261203120000`).
- ❌ Dominio `brikmusic.online` suspendido por Namecheap: nameservers `failed-whois-verification.namecheap.com` y
  `verify-contact-details.namecheap.com` (falta verificar el correo de contacto del dominio). No responde por HTTPS.
- ❌ Secreto `AUDIOMIND_OBJECT_KEY_SECRET` ausente en el Worker de producción: con R2 configurado el backend se niega a
  construir claves de R2, así que toda subida y master fallaría con el código nuevo. También falta
  `AUDIOMIND_SUPABASE_ANON_KEY` (recomendado; hoy cae a la service role como clave del gateway).
- ❌ CORS de `brikmaster-outputs`: orígenes `localhost`, `127.0.0.1` y `https://*.vercel.app`, métodos `GET, HEAD`. Falta
  `PUT` y los orígenes de `brikmusic.online`; sobra el comodín `*.vercel.app` (ver la regla de abajo).
- ✅ 2026-12-08: aplicadas en producción `20261204130100` y `20261204140000`; datos de prueba borrados (usuarios de Auth,
  tablas de `public` y objetos de Storage; se conservan esquema, políticas y buckets). El esquema coincide con develop salvo
  los triggers de `supabase/pending-migrations/` (van después del deploy, paso 5) y el formato de `handle_new_user`.
- ❌ `BRIK_AI_RECOMMEND` no está en las `vars` de producción de `wrangler.jsonc`: sin ella Brik IA no aparece.

## Datos y respaldo

- [ ] Plan de Supabase decidido: Free no tiene backups; Pro trae backups diarios (backlog B4).
- [ ] Respaldo manual con `supabase db dump` (esquema y datos) justo antes de salir, guardado fuera del repo.
- [ ] Proyecto Supabase develop separado (B4-1) para que nada de desarrollo toque producción.

## Claves (rotación)

- [ ] Rotar el token R2 que estuvo en `.env` locales con acceso a `brikmaster-outputs`; el nuevo token de producción
      solo tiene acceso a ese bucket (B4-2).
- [ ] `AUDIOMIND_OBJECT_KEY_SECRET` de producción creado (≥ 32 caracteres) y distinto del de develop.
- [ ] Rotar la service role de Supabase si alguna vez estuvo en un `.env` compartido o en un log.
- [ ] `GEMINI_API_KEY` de producción propia, con límites de gasto.
- [ ] `npx wrangler secret list` muestra todos los nombres de `FORWARDED_ENV_KEYS`.

## Configuración del Worker (`wrangler.jsonc`, nivel superior = producción)

- [ ] `AUDIOMIND_ENVIRONMENT=production` (si falta, el backend rechaza escribir en su propio bucket: D9).
- [ ] `AUDIOMIND_SESSION_TTL_MINUTES=0` (janitor apagado hasta validar fencing en develop: D6).
- [ ] `AUDIOMIND_MAX_CONCURRENT_DSP=1` (los renders concurrentes comparten archivos locales; U3 lo mitiga, pero un
      solo slot sigue siendo el modo validado).
- [ ] `AUDIOMIND_PRERENDER_MODE=on_demand`.
- [ ] Una sola instancia de Container: `max_instances: 1` ya está en `wrangler.jsonc` para producción y develop
      (Bloque 3B S4). D8: no escalar sin RB-7 durable.
- [ ] Borrado de retención apagado (D7).

## Vercel (Studio)

- [ ] Versión de Node: el Studio declara `"node": ">=20.0.0"` y Node 20 está deprecado en Vercel desde el
      2026-10-01 (los deploys que lo usan fallan). Fijar 24.x o 26.x en Project Settings → Node.js Version y
      actualizar `engines` en `apps/studio/package.json`.
- [ ] Variables de Production apuntan a Supabase de producción y al Worker de producción.
- [ ] La ruta `app/api/tracks/[id]/download` (service role sin auth, sin uso) está eliminada o protegida (backlog
      B3A U7). Eliminada en `integration/r1-22` (Bloque 3B S1).
- [ ] **Decisión del owner (Bloque 4A, 2026-12-05): quitar `SUPABASE_SERVICE_ROLE_KEY` de Vercel Production.** En
      `main` (`1e94777`) su único lector es esa ruta, y sin la variable cae a la clave anon (404 por RLS). Se puede
      quitar ya, antes del deploy de esta rama (`docs/recovery/bloque3b-seguridad.md` §S1).

## Supabase Auth de producción (decisión del owner, Bloque 4A)

- [ ] Supabase producción (`cugltenppujxjuesrqim`) → Authentication → URL Configuration → Redirect URLs:
      `https://www.brikmusic.online/**`, `https://brikmusic.online/**` y `https://wave-ia-studio.vercel.app/**`.
      Comprobar con un login real en cada dominio que el callback vuelve al Studio y no a `localhost`.
- [ ] Plantillas "Confirm signup" y "Reset Password" con `{{ .TokenHash }}` / `{{ .RedirectTo }}`: texto exacto en
      `docs/runbooks/AUTH_EMAIL_TEMPLATES.md` (las mismas que develop). Sin ellas el enlace usa PKCE y falla si se abre en otro navegador.
- [ ] Vercel Production tiene `NEXT_PUBLIC_SITE_URL` (verificado por nombre el 2026-12-06); el navegador ya no la usa para los redirects de auth, el servidor sí.

## CORS del bucket de producción (decisión del owner, Bloque 4A)

El Studio sube con `PUT` directo a una URL firmada de R2 (`addOriginalToProject` en
`apps/studio/src/adapters/api/projects.ts`) y lee masters y stems con `GET` firmado. Sin CORS en el bucket, el
navegador bloquea ambos. Develop ya lo tiene (Bloque 4A, `brikmaster-develop`); producción usa la misma regla con
sus orígenes:

```json
{
  "rules": [
    {
      "allowed": {
        "origins": ["https://www.brikmusic.online", "https://brikmusic.online", "https://wave-ia-studio.vercel.app"],
        "methods": ["GET", "HEAD", "PUT"],
        "headers": ["content-type", "range"]
      },
      "exposeHeaders": ["Content-Length", "Content-Range", "Content-Type", "ETag", "Accept-Ranges"],
      "maxAgeSeconds": 3600
    }
  ]
}
```

- [ ] Guardar el JSON fuera del repo y aplicarlo: `npx wrangler r2 bucket cors set brikmaster-outputs --file <archivo>`.
- [ ] Verificar con `npx wrangler r2 bucket cors list brikmaster-outputs` y con un `GET` firmado enviando
      `Origin: https://www.brikmusic.online` (responde `Access-Control-Allow-Origin`) y otro con un origen ajeno
      (sin esa cabecera).

## Despliegue

- [ ] El backend (Worker/Container) y el Studio salen de la MISMA rama: desde el Bloque 3B S2a las claves de
      `audio_assets` llevan el scope del dueño y el Studio de `main` (`parseR2Key`) no las reconoce.
- [ ] Checks verdes en la rama que sale (backend, Studio, e2e).
- [ ] `npm run deploy:prod` desde `apps/orchestrator` (pide confirmar el nombre `waveai-orchestrator`; D1).
- [ ] Promoción en Vercel del deploy verificado en preview.

## Supabase después del deploy (Bloque 3B)

**Decisión del owner (Bloque 4A): las migraciones pendientes de esta sección se aplican en la salida a producción.**
Cada paso: respaldo `supabase db dump` (esquema y datos, fuera del repo), aplicar, verificar en la base y mover el
archivo de `supabase/pending-migrations/` a `supabase/migrations/`.

- [ ] Antes del deploy (si no se hizo ya): aplicar la migración aditiva
      `supabase/migrations/20261204130100_profiles_security_definer_helpers.sql`
      (`npx supabase db query --remote --yes -f supabase/migrations/20261204130100_profiles_security_definer_helpers.sql`)
      y verificar con `select to_regprocedure('public.email_taken_by_other_user(text)')`. El login de esta rama la usa.
- [ ] Antes del deploy (si no se hizo ya): aplicar la migración aditiva
      `supabase/migrations/20261204140000_projects_soft_delete.sql` (B5: columna `projects.deleted_at` e índice de
      proyectos vivos) y verificar con
      `select column_name from information_schema.columns where table_name = 'projects' and column_name = 'deleted_at'`.
      Sin ella, eliminar un proyecto responde 503 y no cambia nada.
- [ ] Después del deploy: `supabase/pending-migrations/20261204130000_audio_assets_r2_key_service_only.sql` (S2b: solo
      la service role escribe `audio_assets.r2_key`). Verificar que una subida con sesión iniciada sigue funcionando.
- [ ] Después del deploy: `supabase/pending-migrations/20261204130200_profiles_select_own_or_admin.sql` (S3 paso 3:
      cada usuario ve solo su perfil; los admins, todos). Verificar el login con dos cuentas y el panel admin.
- [ ] Después del deploy: `supabase/pending-migrations/20261204140100_projects_deleted_at_service_only.sql` (B5: solo
      la service role escribe `projects.deleted_at`; requiere la migración aditiva anterior). Verificar que eliminar un
      proyecto lo oculta de la lista y que sus objetos siguen en R2.
- [ ] Decisión pendiente: política INSERT de `profiles` con `role = 'user'` (backlog, Bloque 3B S3).

## Verificación posterior

- [ ] `/health` del Worker de producción = 200.
- [ ] Una subida real deja objeto en `brikmaster-outputs` y fila en Supabase.
- [ ] `npx wrangler tail` sin `Refusing to write to the production bucket` ni 502 de claves.
- [ ] Prueba con dos usuarios (B4-4) repetida en producción con cuentas de prueba.
