# Bloque 3B — Seguridad (S1–S4)

> Fuente: `docs/briefs/Bloque-3B.md` §Seguridad. Rama `integration/r1-22`. `main` = `1e94777` (código de Vercel
> Production hoy).

## S1 — `app/api/tracks/[id]/download` y `SUPABASE_SERVICE_ROLE_KEY`

**Resultado:** la ruta se eliminó en esta rama. Nada la llama: `git grep "api/tracks"` no encuentra ningún llamador en
`apps/studio`, `apps/agent`, `e2e` ni en otro paquete, ni en esta rama ni en `main`.

**Inventario de `SUPABASE_SERVICE_ROLE_KEY` en `apps/studio`** (búsqueda sin distinguir mayúsculas de
`service.role`/`SERVICE_ROLE` en todos los archivos versionados de `apps/studio`, incluidos config, scripts, tests y docs):

| Rama | archivo:línea | Para qué | ¿Protegido? |
|---|---|---|---|
| esta rama (antes de S1) | `apps/studio/src/app/api/tracks/[id]/download/route.ts:15` | Leer `tracks.master_url` de cualquier track por id y servir el audio | **No**: sin auth ni chequeo de dueño; con la service role salta RLS |
| esta rama (después de S1) | — | — | Sin usos |
| `main` (`1e94777`) | `apps/studio/src/app/api/tracks/[id]/download/route.ts:15` | Igual que arriba | **No** |

No hay más usos: ningún otro archivo de `apps/studio` (rutas, middleware/proxy, `next.config`, scripts, tests) lee
esa variable ni accede a `process.env` con un nombre dinámico.

**¿Quitar `SUPABASE_SERVICE_ROLE_KEY` de Vercel Production rompe algo en el código de `main`, además de esta ruta?**
**No.** En `main` el único lector es esta ruta. Y la ruta tampoco se rompe del todo: hace
`SUPABASE_SERVICE_ROLE_KEY || NEXT_PUBLIC_SUPABASE_ANON_KEY`, así que sin la variable usa la clave anon, RLS de
`tracks` no devuelve filas a un llamador anónimo y responde 404. Es decir, quitar la variable **cierra** el agujero
de `main` sin esperar al deploy de esta rama. Queda anotado en el runbook B4-5.

Evidencia de la RLS (respaldo del esquema de producción del 2026-12-04): `ALTER TABLE "public"."tracks" ENABLE ROW
LEVEL SECURITY` y `CREATE POLICY "Users can view their own tracks" ON "public"."tracks" FOR SELECT USING
(("auth"."uid"() = "user_id"))`. La ruta crea el cliente sin sesión, así que `auth.uid()` es nulo.

## S2a — `audio_assets.r2_key` solo se firma dentro del scope del dueño

- Regla única: `object_keys.belongs_to_owner(key, owner_id)`: la clave empieza con `owner_scope(owner_id) + "/"` (HMAC
  truncado). Rechaza otro dueño, `demo/`, `legacy/` y el formato anterior `projects/...` sin scope. Sin secreto de
  scope (fallo cerrado) rechaza todo.
- Acuñado (`object_keys.project_asset_key`, `{scope}/projects/{project_id}/...`): presign del original
  (`api/projects.py`), master/mezcla de los jobs de proyecto (`services/project_jobs.py`) y stems
  (`services/separate_jobs.py`).
- Validación antes de firmar o descargar: `GET /projects/{id}/assets/{aid}/download` (404 sin firmar), sesión de
  proyecto F1 (`api/project_sessions.py`, 409; además exige proyecto y asset propios en la clave), envío y worker de
  los jobs de mezcla/master (422 antes de encolar; el worker vuelve a comprobar) y worker de separación (error sin
  descargar).
- Datos existentes: `projects` y `audio_assets` estaban vacías en producción en el respaldo del 2026-12-04, así que
  ninguna fila queda con una clave del formato anterior. Se reconfirma en el respaldo nuevo de S2b/S3.
- Studio: `parseR2Key` acepta el prefijo de scope. **El backend de esta rama no debe salir a producción con el Studio
  de `main`**: el `parseR2Key` de `main` no reconoce las claves nuevas. F4 retira `r2_key` del cliente.

## S2b — Solo el backend (service role) escribe `r2_key`

**Verificación previa:** ningún flujo del Studio escribe `r2_key` directamente, ni en esta rama ni en `main`
(`1e94777`): `git grep "audio_assets\|r2_key"` en `apps/studio` y `apps/agent` solo encuentra tipos y lecturas de
respuestas del backend, y ninguna llamada `.from("audio_assets")`. **Pero el flujo de producción sí escribe `r2_key`
con el rol `authenticated`:** el backend de `main` inserta la fila en `POST /projects/{id}/assets/presign` con el
cliente del token del usuario (`api/projects.py:476,498` en `1e94777`). Aplicar la migración hoy rompería toda subida
con sesión iniciada en producción.

**Resultado:**
- Migración lista, **sin aplicar**: `supabase/pending-migrations/20261204130000_audio_assets_r2_key_service_only.sql`
  (trigger `BEFORE INSERT OR UPDATE`: `anon`/`authenticated` no pueden escribir ni cambiar `r2_key`; el resto de
  columnas sigue bajo la RLS actual). Trigger y no privilegios de columna: `GRANT ALL ON TABLE ... TO authenticated` es
  de tabla, y un `REVOKE` de columna no lo acota. Anotada en el runbook B4-5.
- Esta rama ya escribe la fila con la service role después de probar la propiedad del proyecto con el token del
  usuario (`api/projects.py` `_key_writer`). Sin service role configurada responde 503 y no escribe nada.
- Prueba en Postgres desechable (`supabase/postgres` con el esquema del respaldo `2026-12-04_0958`):
  `authenticated` inserta con `r2_key` → `ERROR 42501`; `service_role` inserta → OK; `authenticated` actualiza
  `media_hash` → OK; `authenticated` cambia `r2_key` → `ERROR 42501`; re-aplicación idempotente.

## S3 — `profiles`

- **Paso 1 (aditivo):** `supabase/migrations/20261204130100_profiles_security_definer_helpers.sql`:
  `email_taken_by_other_user(text)` (SECURITY DEFINER, solo boolean, `EXECUTE` para `authenticated` y
  `service_role`, no para `anon`) e `is_admin()`. `is_admin()` **ya existía** en producción (creada desde el dashboard,
  SECURITY DEFINER, `search_path=public`): se versiona con la misma semántica y `search_path` vacío.
  - Respaldo nuevo: `C:\Users\brik3\Desktop\BrikMaster2027-preservation\supabase-backup-2026-12-04_0958\`
    (`schema.sql` 50 576 B, 1 685 líneas, 15 `CREATE TABLE`; `data.sql` 654 896 B, 725 líneas). `projects` y
    `audio_assets` siguen sin filas.
  - Estado previo en producción (consulta `--read-only`): `email_taken_by_other_user` no existe; `is_admin` SECURITY
    DEFINER con `search_path=public`; 11 perfiles.
  - **NO aplicada todavía:** el CLI exige `--yes` para escribir en producción desde un agente y el clasificador de
    permisos de Claude Code denegó ese comando. Queda para el owner (ver runbook B4-5).
  - Prueba en Postgres desechable: A pregunta por el email de B → `t`; por el suyo → `f`; por uno inexistente →
    `f`; `is_admin()` → `f` para A y `t` para el admin; `anon` → `permission denied`.
- **Paso 2 (código de esta rama):** el login (`app/auth/callback/route.ts`) usa `email_taken_by_other_user` en vez
  de leer perfiles ajenos; el panel admin decide el acceso con `is_admin()` (`adminService.checkIsAdmin`); el rol de
  la UI sale del perfil o de `app_metadata` y nunca de `user_metadata` (editable por el usuario); el auto-provisionado
  del perfil desde el cliente siempre escribe `role = 'user'`. Mientras el paso 1 no esté aplicado, la RPC falla y el
  chequeo de colisión no bloquea (mismo resultado que tenía la consulta anterior ante un error).
- **Paso 3 (restricción):** `supabase/pending-migrations/20261204130200_profiles_select_own_or_admin.sql`, marcada
  "aplicar después del deploy de producción". Prueba en Postgres desechable: A ve 1 perfil (el suyo), el admin ve 3,
  `anon` ve 0, y el chequeo de colisión sigue respondiendo `t`.

**Hallazgo nuevo (decisión del owner, no aplicado):** la política INSERT de `profiles` (`auth.uid() = id`) no
restringe `role`, y `handle_new_user` traga sus errores. Si el trigger de alta no crea el perfil, el usuario puede
insertar el suyo con `role = 'admin'` (el Studio de `main` incluso lo hace con `user_metadata.role`). Esta rama ya no
lo hace desde el cliente, pero el cierre real es una política `WITH CHECK (auth.uid() = id AND role = 'user')`. Va al
backlog.
