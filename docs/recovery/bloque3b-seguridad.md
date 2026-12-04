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
