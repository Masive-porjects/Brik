# Reporte de la noche — 2026-12-04

> Trabajo autónomo del 2026-12-03 23:21 al 2026-12-04 04:50 (hora de Bogotá). Rama principal: `integration/r1-22` (desde
> `4c0009f`). Rama nueva: `feature/studio-projects` (desde `d0a24c2`). Remoto: `waveia`. Sin deploy, sin
> cambios en Cloudflare, sin PR ni merge, sin force push. En Supabase solo se escribió lo autorizado en el bloque 3A,
> después del respaldo.

## 1. Unidades completadas

| Unidad | Rama | Hash | Checks |
|---|---|---|---|
| U1 Guard del bucket de producción + `.env` local a `brikmaster-develop` | integration/r1-22 | `5c27186` | pytest, ruff, mypy; 10 tests nuevos |
| U2 `audio_assets.type = kind` en cada insert | integration/r1-22 | `783f6cc` | pytest, ruff, mypy |
| U5 `errors.analysisTimeout` es/en | integration/r1-22 | `b28a3e7` | tsc, lint, vitest, build |
| U6 Auditoría de código muerto (documento) | integration/r1-22 | `bcd6453` | — (doc) |
| U7 Diseño Studio → Projects → Jobs | integration/r1-22 | `6c7e3b2` | — (doc) |
| U4 Supabase: tracks `with_check` + 6 `dsp_jobs` fallidos (migraciones) | integration/r1-22 | `290bc79` | pytest (sanidad de migraciones) |
| U6 lote B1 (módulos Studio sin importadores) | integration/r1-22 | `b0b5329` | tsc, lint 54 warnings/0 errores, vitest 340, build |
| U6 lote B2 (exports Studio sin uso) | integration/r1-22 | `e93a080` | tsc, lint, vitest, build |
| U6 lote B3 (iconos plantilla) | integration/r1-22 | `3de222f` | tsc, lint, vitest, build |
| U6 lote D1 (docs archivados) | integration/r1-22 | `7be1703` | enlaces |
| U6 lote D2 (specs históricas archivadas) | integration/r1-22 | `697bc6e` | enlaces |
| Cola 5 Runbooks del bloque 4 (5 guías) | integration/r1-22 | `1c10afd` | — (docs) |
| Cola 6 PROBABLE P2 (álbum: llamadas a rutas inexistentes) | integration/r1-22 | `d5c0ce3` | tsc, lint, vitest, build |
| U6 lote B4 (andamiaje FASE 1–3 de `engine.py`) | integration/r1-22 | `e224b64` | pytest 2235, ruff, mypy 37 → 31 |
| U6 lote B5 (símbolos backend sin uso) | integration/r1-22 | `b19b922` | pytest 2235, ruff, mypy |
| Cola 6 PROBABLE P3 (lectores de historial sin uso) | integration/r1-22 | `a1536c3` + `ea669ae` | tsc, lint 54, vitest 340, build |
| U6 lote B6 (archivos sueltos) | integration/r1-22 | `485a768` | pytest 2235, ruff, mypy 31 |
| U3 Render a ruta temporal + promoción bajo el fence | integration/r1-22 | `d0a24c2` | pytest 2255, ruff, mypy 31; verificador independiente: 5 bloqueantes corregidos y re-verificados |
| U6 sección 10 de la auditoría | integration/r1-22 | `c2df0ba` | — (doc) |
| Cola 3 F1: GET /prerender deja PROCESSING | integration/r1-22 | `28b417d` | pytest 2256, ruff, mypy 31 |
| Cola 3 F2: single-flight ignora reset y fuente | integration/r1-22 | `75ed392` | pytest 2258, ruff, mypy 31 |
| Cola 3 F3: hilo de análisis pisa PROCESSING | integration/r1-22 | `04011e2` | pytest 2259, ruff, mypy 31 |
| Cola 3 F4: prune borra archivos antes de `forget()` + pre-render al podar | integration/r1-22 | `17e8d9a` | pytest 2262, ruff, mypy 31 |
| Cola 3 F5: `forget_session` (rollback del upload) sin fence | integration/r1-22 | `3dd4f08` | pytest 2263, ruff, mypy 31; verificador independiente F1–F5: todos FIXED, 1 MEDIUM |
| Cola 3 corrección del MEDIUM (clave R2 de preset sobre el archivo de la otra fuente) | integration/r1-22 | `0db2eee` | RED → GREEN; pytest 2264, ruff, mypy 31 |
| Backlog: filas del inventario U7 y de las verificaciones | integration/r1-22 | `51ff4c3` | — (doc) |
| Cola 4 Fase 1 del diseño: `POST /api/projects/{id}/session` | feature/studio-projects | `b24ceec` | pytest 2265, ruff, mypy 31; verificador independiente: sin bloqueantes, 2 MEDIUM corregidos en `263e9e2` (pytest 2267) |
| Reporte nocturno | integration/r1-22 | (este commit) | — |

## 2. Saltado y por qué

- **Supabase (b) `profiles`**: no se restringió. El login de esta rama y de `main` (`1e94777`) lee perfiles ajenos
  (chequeo de colisión de email) y el panel admin lista todos. Opciones en el backlog (B3A U4).
- **Revisión RDD de Gentle AI**: el commit de U3 (`d0a24c2`) salió con riesgo `high` y `review_due=true`. No la inicié:
  la revisión pide tu consentimiento y de noche no respondo por ti. En su lugar corrieron verificadores
  independientes sobre U3, la fase 1 y F1–F5.
- **Pausa por límite de uso**: de ~01:00 a 04:41 (Bogotá) no hubo trabajo. Retomé desde git log y git status; no se
  perdió nada (el writer no había tocado archivos).
- **PROBABLE** P1, P4 a P14 y todos los **DUDOSO**: su duda no es solo "sin referencias" (convención, docs, tests,
  dependencias, uso manual). P8 (barrels) se descartó por convención. Quedan para ti.
- **Pantallas del Studio (F2+ del diseño)**: fuera de alcance por tu regla; F1 es solo backend.
- **Restos abiertos de la revisión #4** (backlog): el agente escribe `{sid}_mix.wav` sin fence (`agentic_loop.py`);
  R4-4 (la entrada del preset precompilado apunta a `{sid}_mastered.wav`; cambiarlo cambia el nombre servido);
  ambas fuentes comparten una entrada `preset_masters[preset]` (requiere un campo `source` en el modelo); LOW:
  rama muerta del joiner tras F2 y `progress` que puede bajar tras F1.
- **Alcance del token R2 del `.env`**: no se puede verificar sin usar las credenciales; no las usé.

## 3. Decisiones que necesito de ti (por importancia)

1. **Diseño U7**: opción A o B y las 8 preguntas de la sección 5. Bloquea F2 en adelante.
2. **`r2_key` editable por el dueño en `audio_assets`** (seguridad): con RLS actual un usuario puede escribir la clave
   de otro en su fila y `download_asset` la firma. Requiere conocer un UUID ajeno. Opciones: validar el prefijo en
   `download_asset` (código) y/o impedir que el cliente edite `r2_key` (RLS de producción). La fase 1 ya lo valida.
3. **`profiles` SELECT**: RPC `SECURITY DEFINER` para el chequeo de colisión + política propia para admins, y después
   restringir.
4. **Supabase develop separado y plan Pro** antes de usuarios reales (hoy desarrollo escribe en producción).
5. **Revisión RDD de U3** (`d0a24c2`, riesgo alto): correrla o dejarla así.
6. **`max_instances: 1`** en `wrangler.jsonc` (hoy la instancia única depende de `idFromName("dsp-smoke")`).
7. **PROBABLE/DUDOSO** de la auditoría (`docs/recovery/dead-code-audit.md` §5–6).
8. **R4-4 y el campo `source` en `preset_masters`**: cambian nombres de archivo servidos o el modelo de sesión.
9. **Ruta `app/api/tracks/[id]/download`** (service role sin auth, sin uso): eliminar o proteger.

## 4. Estado de Supabase (`cugltenppujxjuesrqim`, PRODUCCIÓN compartida con develop)

- **Respaldo previo** (fuera del repo, sin commitear): `C:\Users\brik3\Desktop\BrikMaster2027-preservation\supabase-backup-2026-12-04\`
  - `schema.sql` 50 534 B (1 685 líneas, 15 `CREATE TABLE`).
  - `data.sql` 654 830 B (725 líneas, 15 `INSERT`: `auth.*`, `public.*`, `storage.buckets/objects`).
- **(a) aplicado**: política `"Users can update their own tracks"` con `with check (auth.uid() = user_id)`; verificado en
  `pg_policies`. Nota: sin `WITH CHECK`, Postgres ya usaba `USING` para la fila nueva, así que el cambio es explícito y
  neutro en comportamiento; mi afirmación del bloque 2b de que permitía reasignar `user_id` era incorrecta (corregida
  en el backlog).
- **(c) aplicado**: los 6 `dsp_jobs` colgados ahora están en `error` con `stale: pre-recovery`; quedan 0 en
  `processing`. Sin DELETE.
- **(b) NO aplicado**: `apps/studio/src/app/auth/callback/route.ts:56-60` lee perfiles ajenos por email
  (`.neq("id", user.id)`, chequeo de colisión) tanto en esta rama como en `main` (`1e94777`), y
  `adminService.ts:44-58,76-81` lista y cuenta todos los perfiles. Opciones en el backlog (B3A U4).
- Migraciones versionadas: `supabase/migrations/20261204120000_tracks_update_with_check.sql` y
  `20261204120100_fail_stale_dsp_jobs.sql`.
- **Integración GitHub ↔ Supabase**: no hay `supabase/config.toml`, el único workflow es `studio-ci.yml` (sin pasos de
  Supabase), `supabase branches list` vacío y no existe tabla de historial de migraciones. No hay aplicación
  automática configurada desde el repo; confírmalo en el dashboard (Integrations → GitHub).
- **Ref `jbvhqwnkqzfmtrsdllzb`**: solo aparece en `docs/evidence/reports/REPORT_FASE_3.md:20` y `REPORT_FASE_6.md:18,103`
  (más la nota de D5). No se usó.
- **Storage (≈0.36 GB)**: `audio-originals` 24 objetos / 258.4 MB (2026-09-25 a 10-14); `audio-masters` 9 objetos /
  97.3 MB. Ambos privados, límite 200 MB por archivo.
- Ojo: la migración del bloque 2b y U4 se aplicaron sobre producción (la base es única). Documentado en D5.

## 5. Resumen de U7 (`docs/design/studio-projects.md`)

Hoy el Studio trabaja con sesiones DSP en memoria (`session_id`) y una librería en Supabase (`tracks`/`masters`/Storage)
desconectada de `projects`/`audio_assets` en R2. Se recomienda la **opción A**: el proyecto es la entidad durable y la
sesión DSP es un detalle interno ligado a él (F1 ya implementada en `feature/studio-projects`). Fases F1–F8: sesión
ligada a proyecto → upload por proyecto → librería sobre `projects` → masters/mezclas como assets → migración de
Storage → álbum → stems/beats durables → limpieza. Hallazgos del inventario: el álbum no manda Bearer (404 con sesión
iniciada), `submitMasterJob` llama a `/jobs/master` (ya no existe), la ruta `app/api/tracks/[id]/download` usa la
service role sin auth (sin uso pero expuesta) y cada clic de preset crea fila en `masters` + blob en Storage.

Preguntas abiertas:
1. ¿Opción A (sesión interna ligada al proyecto) o B (jobs sin sesión)? La recomendación es A.
2. ¿La librería migra a `projects` con backfill de los `tracks` existentes, o los tracks legacy quedan solo lectura?
3. ¿Cada preset renderizado se guarda como asset durable, o solo el que el usuario consolida o descarga?
4. ¿El modo guest/demo sigue siendo solo sesión (sin proyecto), o se crea un proyecto anónimo temporal?
5. Álbum: ¿un proyecto por álbum con N originales, o un proyecto por pista agrupado por álbum?
6. SongStarter: ¿los beats pertenecen a un proyecto o son una colección aparte del usuario?
7. ¿Qué hacemos con los 0.36 GB de Supabase Storage? ¿Migrarlos a R2 en F5?
8. ¿Se borra un proyecto con sus objetos en R2 (requiere retención, D7) o solo se oculta?

## 6. Tareas manuales para ti

- Crear un token R2 solo para `brikmaster-develop` y ponerlo en `apps/audiomind/.env`; rotar el actual si tiene
  acceso a `brikmaster-outputs` (runbook B4-2). El `.env` ya apunta a `brikmaster-develop`.
- Crear `AUDIOMIND_OBJECT_KEY_SECRET` para develop y producción (≥ 32 caracteres, distintos).
- Confirmar en el dashboard de Supabase (Integrations → GitHub) que no aplica migraciones automáticamente.
- Fijar Node 24.x o 26.x en Vercel (Node 20 deprecado; el Studio declara `>=20`).
- Guardar en lugar seguro el respaldo `BrikMaster2027-preservation\supabase-backup-2026-12-04\`: contiene datos de
  `auth.*` (usuarios). No está en el repo.
- Docker Desktop quedó abierto (lo inicié para `supabase db dump`); ciérralo si no lo usas.
- Revisar la rama `feature/studio-projects` (`b24ceec`, `263e9e2`): no está mezclada en ninguna otra.
- Para seguir: runbooks `docs/runbooks/B4_*.md` en orden (develop → secretos → deploy develop → prueba con dos
  usuarios → salida a producción).
