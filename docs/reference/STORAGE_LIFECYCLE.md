# Ciclo de vida del almacenamiento (R2 + Supabase Storage) — WaveAI AudioMind

> **Estado:** documento vivo de referencia · auditoría read-only **P0-2.5.25** (FASE P0-3).
> **Fecha:** 2026-11-14 · **Base:** `develop` @ `4a4c04cdc3bfbb4f4ecfe148f2259dd1619d46fa`.
> **Alcance:** describe el comportamiento REAL del ciclo de vida de los objetos de audio y de las referencias que los preservan.

---

## 1. Propósito y frontera

Este documento es la **fuente única de verdad operativa** sobre dónde vive un archivo de audio, quién lo referencia y cuándo —según el código inspeccionado— puede dejar de estar protegido.

No decide políticas (TTL, borrado, retención). Solo **documenta lo que el código demuestra** y deja explícito lo que **no existe todavía**.

Reglas de oro de la auditoría:

- Nunca declarar falsa una afirmación sin verificar el comportamiento real.
- No presentar funcionalidades planeadas como implementadas.
- No inventar tiempos de retención.
- Distinguir **A** (HEAD), **B** (código local P0-1/P0-2 no commiteado) y **C** (comportamiento futuro no implementado).

---

## 2. Dónde viven los objetos (R2 — comportamiento actual en HEAD)

Todas las rutas activas de audio generado/uploaded escriben en Cloudflare R2 (S3-API) vía `services/storage.py`.

| Tipo de objeto | Prefijo R2 real | Key canónica | Productor | Consumidor |
|---|---|---|---|---|
| Original (sesión) | `originals/` | `originals/{session_id}/{session_id}{ext}` | `POST /api/upload` (`api/upload.py`) | `SessionData.original_r2_key` |
| Mix (sesión) | `mixes/` | `mixes/{session_id}/{session_id}_mix.wav` | `POST /api/mix` (`api/mix.py`), mix jobs | `SessionData.mix_r2_key` |
| Master (sesión / preset) | `masters/` | `masters/{session_id}/{preset_id}_mastered.wav` (preset) o `masters/{session_id}/{session_id}_mastered.wav` (batch) | `POST /api/mastering` (`_persist_master_to_r2`), batch | `SessionData.master_r2_key` / `preset_masters[{preset_id}].r2_key` |
| Stem (proyecto) | `projects/{project_id}/stems/` | `projects/{project_id}/stems/{job_id}/{name}.wav` | `services/separate_jobs.py` | `audio_assets[kind=stem].r2_key` |
| Master (proyecto) | `projects/{project_id}/masters/` | `projects/{project_id}/masters/{job_id}.wav` | `services/project_jobs.py` | `audio_assets[kind=master].r2_key` + `dsp_jobs` input |
| ChangeReport JSON | `reports/` | `reports/{session_id}/change-report.json` | `services/agent_jobs.py` | `SessionData.change_report` / `dsp_jobs.result.change_report` |

**Nota de clave:** `storage.build_key(prefix, *parts)` hace *strip* de `/` en cada segmento; el sufijo nunca usa el nombre del cliente (evita colisiones entre clientes con el mismo nombre).

**Frente legado:** Supabase Storage (`audio-originals`, `audio-masters`) sigue vigente solo en el job stateless legacy `POST /api/jobs/master` → `dsp_worker.execute_master_job`.

---

## 3. Dónde viven las referencias (quién protege cada clave)

### 3.1 Sesiones (`SessionData` — persistencia write-behind en backend durable)
Campos de referencia R2: `original_r2_key`, `master_r2_key`, `mix_r2_key`, `preset_masters[{preset}].r2_key`. Los campos locales `*_path` son efímeros (en disco del contenedor).

### 3.2 Proyectos (`audio_assets` vía Supabase Postgres)
Cada fila `audio_assets` con `kind ∈ {original, stem, master}` y `r2_key` es la referencia durable de un objeto del proyecto.

### 3.3 Jobs (`dsp_jobs`)
- Entrada: `meta.r2_key` (original consumido por el job de proyecto).
- Salidas: `result.r2_key` (mix/master), `result.stems[*].r2_key`, `result.audio[kind].r2_key`, `result.change_report.r2_key`.

### 3.4 `tracks.storage_path` (Studio)
Usa el prefijo `r2:` sobre la key R2 (`R2_PATH_PREFIX = "r2:"`, ver `apps/studio/src/features/tracks/services/trackStorageService.ts`). En los flujos identificados **siempre va acompañado** de una fila `audio_assets` equivalente.

> **Advertencia:** esa paridad sesión↔`audio_assets` es una **dependencia que aún requiere verificación** antes de activar cualquier mecanismo de borrado automático. El predicado de retención solo conoce las tres fuentes descritas (sesiones, assets, jobs); no incorpora `tracks.storage_path`.

---

## 4. Ciclo de vida real por tipo de activo

### 4.1 Originales
1. `POST /api/upload` normaliza y sube a R2 (`originals/{sid}/{sid}{ext}`).
2. Confirma durabilidad con `head_object` antes de declarar la sesión durable (`upload_file` hace PUT + HEAD).
3. Registra sesión durable **antes** de programar análisis/pre-render.
4. Si la persistencia dura falla → rollback in-memory (si procede), **se conservan ambos artefactos** y se responde `503`. El objeto R2 puede quedar huérfano (con referencia ausente en sesión).

### 4.2 Mixes
- Generación → upload confirmado a R2 (`mixes/{sid}/{sid}_mix.wav`) → persistir puntero en sesión (`mix_r2_key`) → entregar.
- En fallo de mix: `mix_status = "failed"`; el mix exitoso anterior queda intacto y descargable.

### 4.3 Masters (sesión / preset)
- `_persist_master_to_r2` (single) y batch: upload a `masters/{sid}/...` con `Never raises` en batch (el master ya está en disco; R2 es seguro).
- El job de proyecto registra el asset `master` y actualiza el job.

### 4.4 Stems y masters de proyecto
- Stems: `projects/{pid}/stems/{job_id}/{name}.wav` + `audio_assets[kind=stem].r2_key` (con `media_hash` de origen).
- Master: `projects/{pid}/masters/{job_id}.wav` + `audio_assets[kind=master].r2_key` + `meta.r2_key` del job (input).

### 4.5 Change reports
- `reports/{sid}/change-report.json` + espejo en `SessionData.change_report` y `dsp_jobs.result.change_report`. **Nunca lanza** (degrada a no-fail).

### 4.6 Objetos temporales
- Scratch/quota (`services/scratch.py`, nuevo en P0-1 local) y archivos efímeros de pre-render/mix se tratan como temporales; no producen objetos duraderos.

---

## 5. Política de retención / TTL (REAL — no planificada)

- Existe el **janitor de sesiones por TTL**: `services/demo_guard.prune_expired_sessions` + loop en `main.lifespan` (solo arranca thread si `settings.session_ttl_minutes > 0`; default `0`).
- El janitor opera sobre **timestamps de actividad en memoria** (proceso-local) y **no elimina archivos**.
- Salta sesiones que tienen referencias de activo (campos `original_r2_key`/`original_path`/`master_r2_key`/`mix_r2_key`/presets).
- **No existe** política de TTL por objeto, ni detección de huérfanos, ni job de limpieza de objetos en R2.

---

## 6. Contrato del predicado de retención (P0-2 — `evaluate_key`)

Firma: `evaluate_key(key, *, sessions, assets, jobs, now) -> RetentionVerdict`.

Estados: `REFERENCED` · `UNREFERENCED` · `UNKNOWN`.

- `UNREFERENCED` solo con todas las fuentes leídas completas y sin referencia.
- Cualquier fuente incompleta → `UNKNOWN` (protegido). `UNKNOWN` nunca se lee como `UNREFERENCED`.
- Conteo exacto solo si inventario completo (`complete: bool` obligatorio, sin default).
- Referencias compartidas: una referencia confirmada gana aunque otra fuente esté incompleta.
- Jobs: salidas siempre referenciadas; `meta.r2_key` (input) solo mientras el job esté activo (`status == "processing"` y lease `None` o `>= now`). Con lease expirado el input deja de protegerse; job terminal nunca protege input.
- Comparación literal de claves (sin normalización).

---

## 7. Semántica de fallos (R2 vs Supabase)

| Escenario | R2 | Supabase |
|---|---|---|
| Upload fallido | `502`; objeto no confirmado → no declarado durable | — |
| Conflicto upload↔sesión | — | `503` + rollback + conservación de artefactos |
| Mix fallido | puntero no escrito | estado `failed` |
| Borrado | `delete_file` con `DeleteOutcome` (`DELETED`/`ABSENT`/`FAILED`) + `ObjectPresence` (`PRESENT`/`ABSENT`/`UNKNOWN`) | — |

- `delete_file` **no tiene callers** en el backend en HEAD → no existe ruta de borrado de objetos R2.
- No afirmar atomicidad R2↔Supabase sin evidencia; la secuencia real es R2-primero + persistencia con rollback conservando bytes.

---

## 8. Diferencias R2 vs Supabase Storage

- Activo (sesiones/proyectos/mixes): **R2** (`originals/`, `mixes/`, `masters/`, `projects/{pid}/…`, `reports/`).
- Legacy job (`POST /api/jobs/master`): **Supabase Storage** bucket `audio-masters` + tabla `public.masters` + `public.tracks`.
- El Studio **no** llama al job legacy; los flujos proyecto activos sí consumen Supabase (DB) para leer inputs (`compile_project.load_inputs`).

---

## 9. Estado documental de migraciones

- Archivos fuente: `supabase/migrations/20260930183000_create_dsp_jobs.sql`, `20261002230400_create_sessions.sql`, `20261005180000_repair_job_and_session_schema.sql`, `20261005220000_add_masters_status_column.sql`, `20261008120000_create_project_document.sql`, `20261008140000_create_project_documents.sql`.
- Aplicación: **manual** (sin Alembic). Estado real aplicado: **NO VERIFICABLE** desde el repositorio.

---

## 10. Lo que NO existe hoy (declarado, no implementado)

- Janitor de objetos R2 / GC de huérfanos.
- TTL por objeto / borrado automático.
- Borrado de originales en R2 (Studio no expone endpoint).
- Borrado automático de stems/mixes/masters.
