# Auditoría de código, dependencias y documentos sin uso — Fase 1 (solo lectura)

- **Fecha:** 2026-12-03 · **Rama:** `develop` · **Base:** `b655439` + árbol de trabajo actual (110 entradas sin commitear: 75 modificadas, 2 borradas, 33 sin rastrear). Se auditó el **árbol de trabajo**, no solo `HEAD`.
- **Alcance de esta fase:** no se borró, movió ni modificó nada del repo. Este archivo es la única escritura, y no tiene commit.
- **Herramientas** (todas ejecutadas **fuera del repo**: config de knip y venv de Python en un directorio temporal):

| Herramienta | Versión | Resultado |
|---|---|---|
| knip (`npx knip@5`) | 5.x | ✅ Corrió con `--no-gitignore` (ver hallazgo H1). Workspaces: `apps/studio` (plugins next/vitest/playwright y entradas del App Router), `apps/orchestrator` (wrangler y scripts `.cjs`), `apps/agent` |
| vulture | 2.16 | ✅ `--min-confidence 80` sobre `src scripts tests`. **Limitación:** a 80 solo reporta imports, variables y código inalcanzable; nunca funciones ni clases (que vulture puntúa con 60). Por eso se agregó una pasada a 60 sobre `src`, verificada a mano y marcada como tal |
| deptry | 0.25.1 | ✅ Con `--known-first-party audiomind`, leyendo los metadatos de `apps/audiomind/.venv` vía `PYTHONPATH` (sin instalar nada en él) |
| ruff | 0.17.6 | ✅ `--isolated --select F401,F841 --no-cache` |
| Grafo de imports Python | script propio (ast) | ✅ Imports estáticos, relativos y referencias por string `audiomind.x.y` en src, tests, scripts, Dockerfile, pyproject, workflows y `scripts/` |

---

## 0. Hallazgos que corrigen supuestos de la tarea (leer primero)

| # | Supuesto | Evidencia | Consecuencia |
|---|---|---|---|
| C1 | "`apps/agent` ya no existe" | **Existe y está vivo.** `apps/studio/package.json` depende de `"@midimastering/agent": "*"` y su script `build` hace `bun run --filter @midimastering/agent build && next build`. Lo importan `apps/studio/src/app/voz/chat/route.ts:8` y `apps/studio/src/adapters/api/client.ts:1`. `apps/studio/Dockerfile` también lo copia y compila | **No es código muerto.** Las menciones a `apps/agent` en los docs son correctas. Solo están muertos sus restos de Railway (`apps/agent/nixpacks.json`) |
| C2 | "`POST /api/jobs/master` ya no existe" | **Existe.** `apps/audiomind/src/audiomind/api/jobs.py:69` (`prefix="/jobs"`) y `:175` (`@router.post("/master")`), registrado en `main.py:131`. Studio lo consume en `adapters/api/client.ts:1759`, usado por `features/mastering/hooks/useMasteringJob.ts:290` | Los docs que lo mencionan **no** están desactualizados por eso. Retirarlo sería una decisión de producto (ligada a la migración a Projects), no una limpieza |
| C3 | "Railway está retirado" | Es cierto para el deploy (`railway.json` ya aparece borrado en el árbol de trabajo). Pero quedan **`nixpacks.json` raíz y `apps/agent/nixpacks.json`** (esquema `railway.app`, contenido idéntico), además de **~26 comentarios** en `apps/audiomind/src` que justifican diseños con "disco efímero de Railway" | Los nixpacks están muertos. Los comentarios siguen siendo técnicamente válidos (el disco del contenedor también es efímero), pero nombran la plataforma equivocada |

### Hallazgos colaterales (no son código muerto, pero conviene saberlos)

- **H1 — `.gitignore` raíz corrupto (modificado, sin commitear).** Su última línea, `.vercel`, está escrita en **UTF-16 LE con BOM** (9 bytes nulos, probablemente un `>>` de PowerShell). Consecuencias: (a) git trata el archivo como binario (`Bin 1423 -> 1472 bytes`); (b) **la regla `.vercel` no aplica**, y por eso `.vercel/` aparece como sin rastrear y podría commitearse por accidente con el `project.json` del enlace a Vercel; (c) knip se cae (`ERR_INVALID_ARG_VALUE`). **Arreglarlo es prioritario y no implica borrar nada.**
- **H2 — los `e2e/**/__init__.py` (4 archivos) están en UTF-16 LE con BOM.** ruff no puede leerlos ("stream did not contain valid UTF-8"). Su contenido es solo un salto de línea.
- **H3 — dos archivos sueltos en la raíz, sin rastrear y sin ignorar:** `0` (8 B) y `cls` (2.6 KB). Por los nombres, parecen redirecciones accidentales de la shell (`> 0`, `cls >`).
- **H4 — `docs/reference/ARQUITECTURA_WAVEIA_DETALLE.md` está excluido localmente** en `.git/info/exclude:13` y cita componentes muertos (`AudioProcessor`, `useAudioProcessor`, `PresetSelector`, `WelcomeGate`).
- **H5 — `AudioProcessor.ts` (huérfano) tiene cambios sin commitear** (+5/−1: `authorizedFetch`). Alguien está parcheando un archivo que nada importa. Conviene coordinarlo antes de la fase 2.
- **H6 — 4 PDFs (~140 MB en disco) inalcanzables dentro del pack local** (ver §4.3). Son la causa del tamaño del `.git`.

---

## 1. Código

### 1.1 Studio / Orchestrator / Agent (TypeScript)

knip reportó **7 archivos sin uso, todos en `apps/studio`**. En `apps/orchestrator` y `apps/agent` no hay archivos huérfanos.

Verificación manual de cada archivo: `grep` del nombre del módulo en `apps/studio` (excluyendo `node_modules`, `.next` y `tsconfig.tsbuildinfo`), `e2e/`, `docs/`, `README.md` y `AGENTS.md`; búsqueda de `import()` dinámico y `next/dynamic`; y comprobación de que no es una ruta, middleware ni config. Las únicas referencias encontradas están en **docs**.

| Ruta | Tipo | Herramienta | Verificación manual | Clasificación | Tamaño |
|---|---|---|---|---|---|
| `apps/studio/src/lib/mastering-stages.ts` | módulo lib | knip (files) | 0 referencias en código, tests ni e2e | **SEGURO** | 8.4 KB |
| `apps/studio/src/presentation/components/PresetSelector.tsx` | componente | knip (files) | 0 en código. Lo citan `docs/archive/PLAN.md`, `docs/reference/specs/04_*.md:112` y `ARQUITECTURA_WAVEIA_DETALLE.md:166` | **SEGURO** (y actualizar el spec 04) | 2.3 KB |
| `apps/studio/src/presentation/components/WavePodTeaser.tsx` | componente | knip (files) | 0 referencias en ningún lado | **SEGURO** | 4.0 KB |
| `apps/studio/src/shared/hooks/useStaggerText.ts` | hook | knip (files) | 0 referencias en ningún lado | **SEGURO** | 1.9 KB |
| `apps/studio/src/presentation/components/WelcomeGate.tsx` | componente | knip (files) | 0 en código, pero `docs/manual/UX_MAP.md:9,16,141` lo describe como parte del flujo de UX | **PROBABLE**: la duda es si el gate de bienvenida se quitó a propósito o por accidente (decisión de UX) | 6.0 KB |
| `apps/studio/src/application/hooks/useAudioProcessor.ts` | hook | knip (files) | Solo lo citan docs (`ESTADO_PROYECTO.md:358` lo describe como vigente) | **PROBABLE**: el doc central lo da por vivo | 3.2 KB |
| `apps/studio/src/adapters/audio/AudioProcessor.ts` | adapter | knip (files) | Solo lo importa `useAudioProcessor.ts` (también huérfano). **Tiene cambios sin commitear** (H5) | **DUDOSO**: hay trabajo en curso sobre él. Se toca junto con `useAudioProcessor` o no se toca | 5.1 KB |

**Exports sin uso (knip, informativo):** 60 entradas en studio, la mayoría **tipos** exportados que solo se usan dentro de su propio archivo (bajo valor y bajo riesgo). Las más significativas:

| Export | Archivo | Comentario |
|---|---|---|
| `audioEngine`, `useAudioEngine` | `features/projects/audioEngine.ts` | El archivo se importa solo por sus tipos: el motor no está cableado. Revisar contra la migración a Projects. **DUDOSO** |
| `FADER_MIN_DB`, `FADER_MAX_DB`, `DEFAULT_MIX_STATE`, `useMixStateStore` | `features/projects/store/mixStateStore.ts` | Igual: código de Projects aún sin consumidor. **DUDOSO** (trabajo en curso) |
| 12 re-exports de `landing/index.ts` | barrel | Los componentes se importan directo y el barrel no se usa. **PROBABLE** |
| `getStoredLicenseKey`, `tryRefreshSession` + ~20 tipos | `adapters/api/client.ts` | **PROBABLE** (revisarlo después de que se estabilicen los cambios sin commitear de `client.ts`) |
| `MODEL_CHAIN`, tipo `Recommendation` | `apps/agent/src/agent.ts` | Export público del paquete. **DUDOSO** (es API de un workspace) |

### 1.2 AudioMind (Python)

**Módulos sin importadores** (grafo de imports). Las referencias por string y desde tests cuentan:

| Ruta | Tipo | Herramienta | Verificación manual | Clasificación | Tamaño |
|---|---|---|---|---|---|
| `src/audiomind/models/presets.py` | modelos Pydantic (`PresetParameter`, `PresetInfo`) | grafo + vulture60 | 0 importadores, 0 strings, no está registrado en `main.py`. Los nombres no aparecen en ningún otro lugar | **SEGURO** | 377 B |
| `src/audiomind/storage/cache.py` + `storage/__init__.py` | `SessionCache` en memoria ("Fase 1 dict, Fase 2 Redis") | grafo | Ningún import de producción. **Un test lo importa por string**: `tests/test_brik_decision_verdict.py:221` ("storage.cache first"), como uno de los puntos de entrada de `SessionData` | **PROBABLE**: el test no es obsoleto, pero esa entrada sí. Borrarlo exige quitar la entrada `"storage.cache first"` y la mención del docstring (`:187`) | 827 B |
| `src/audiomind/intelligence/schemas/` (6 archivos) | schemas Pydantic del Knowledge Core | grafo | 0 importadores fuera del paquete. `docs/reference/MOTOR_DSP_MIX_Y_MASTER.md:463` lo declara **Knowledge Core, Fase 1** | **DUDOSO** (excluido por regla: contenido del Knowledge Core) | 49 KB |
| `src/audiomind/intelligence/{knowledge,templates,ideas,memory}/` | Markdown del Knowledge Core | — | Lo mismo que el anterior | **DUDOSO** (excluido por regla) | 71 KB |
| `src/audiomind/services/retention.py` | servicio nuevo | grafo | Sin rastrear; solo lo usa `tests/test_retention.py`. Es trabajo en curso | **No candidato** (WIP) | 17 KB |
| `src/audiomind/intelligence/rag/__main__.py` | CLI `python -m` | grafo | Punto de entrada; lo usa `tests/test_rag_publish.py` | **No candidato** | 8.9 KB |

**Funciones y clases sin llamadores** (vulture a 60 + `grep -w` en src, tests, scripts y studio, incluyendo archivos sin rastrear). **De 103 reportes, se descartaron los handlers de FastAPI** (los registra el decorador) y los métodos. Quedan:

| Ruta | Símbolo | Verificación manual | Clasificación | Tamaño aprox. |
|---|---|---|---|---|
| `processing/engine.py:1904-2068` | Bloque "FASE 1–3": `compute_input_metrics`, `categorize_audio`, `validation_loop`, `_adjust_trim`, `_adjust_ceiling`, `_clamp_trim`, más las constantes `MAX_PASSES`, `TARGET_TOLERANCE_LUFS`, `CEILING_LIMIT_DBTP` | Solo se llaman entre sí; ningún llamador externo. vulture-80 detectó `audio_in` sin usar en `validation_loop` | **PROBABLE**: está en el archivo DSP más crítico y podría ser una feature planificada (autocorrección LUFS). Verificar primero que `_apply_saturation` (`:2069`) no dependa del bloque | ~165 líneas |
| `processing/engine.py:90` | `measure_correlation` | Solo la definición | **PROBABLE** | pequeño |
| `processing/dither.py:34` | `_estimate_bit_depth` | Solo la definición | **PROBABLE** | pequeño |
| `models/audio.py:26` | `AudioFormat` (enum) | Solo la definición | **PROBABLE** (podría figurar en un contrato serializado; revisar el JSON Schema exportado) | pequeño |
| `middleware/body_limit.py:41` | `body_limit_bytes` | Solo la definición | **PROBABLE** | 3 líneas |
| `intelligence/rag/knowledge.py:361` | `reset_agent_knowledge` | Archivo nuevo sin rastrear; probablemente un hook para tests | **DUDOSO** (WIP) | — |
| `services/job_store.py:361` | `acquire_authority` | Solo la definición; es parte del fencing RB7 (migraciones de 2026-11) | **DUDOSO** (API reciente, posiblemente pendiente de cablear) | — |
| `services/supabase_client.py:288` | `MasterPublishUnconfirmedError` | Nunca se lanza ni se captura | **PROBABLE** (podría indicar un camino de error no implementado: revisar antes de borrar) | 2 líneas |

**ruff F401/F841** (solo 4, todos fuera de `src`):

| Ruta | Hallazgo | Clasificación |
|---|---|---|
| `scripts/verify_r2_keys.py:27-28` | `tempfile` y `pathlib.Path` sin usar | **SEGURO** |
| `apps/audiomind/tests/test_splitter_event_loop.py:10` | `asyncio` sin usar | **SEGURO** |
| `apps/audiomind/tests/integration/migrations/runner.py:27` | `typing.Callable` sin usar (archivo nuevo sin rastrear) | **SEGURO** (avisar al autor) |

**vulture-80 en tests:** 38 reportes. 33 son `fake_auth`, `session_with_analysis` y `mock_async_run`, que son **fixtures o patches de pytest que se usan por su efecto secundario: falsos positivos**. Los restantes (`source_freq` en `test_agentic_loop.py:336`, `before_write` en `test_job_store_conditional_writes.py:490`, `capfd=None` en `test_local_cleanup.py:410`, `sessions_arg` en un lambda de `test_mix_engine.py:324` y el `yield` inalcanzable de `test_project_jobs.py:350`, que es idiomático en `@contextmanager`) son **intencionales o cosméticos. No actuar.**

### 1.3 Scripts y archivos sueltos

| Ruta | Tipo | Detección | Verificación manual | Clasificación | Tamaño |
|---|---|---|---|---|---|
| `nixpacks.json` (raíz) | config Railway | grep | `$schema: railway.app`; solo lo cita `odd/tasks/deploy-backend-config-and-lint.md`. Vercel usa `vercel.json` | **SEGURO** | 467 B |
| `apps/agent/nixpacks.json` | config Railway | grep | Duplicado exacto (mismo blob) del anterior | **SEGURO** | 467 B |
| `apps/audiomind/4` | artefacto de pytest commiteado por error | manual | JSON con rutas absolutas `C:\Users\…\pytest-5\…`; 0 referencias. **Rastreado** | **SEGURO** | 441 B |
| `0`, `cls` (raíz) | basura de la shell | manual | Sin rastrear y sin ignorar (H3) | **SEGURO** (no está en git; borrado local) | 8 B / 2.6 KB |
| `mix_out_test.wav`, `apps/audiomind/test_input.wav`, `apps/audiomind/test_results_junit.xml`, `apps/studio/_studio_dev_out.txt` | artefactos locales | manual | **Ignorados por git**; no ocupan espacio en el repo | **SEGURO** (limpieza local opcional) | 0.1 MB |
| `apps/audiomind/scripts/e2e_flow_probe.py`, `master_probe.py`, `master_full_flow_probe.py`, `mix_oom_probe.py`, `profile_master_memory.py`, `benchmark_staircase.py` | sondas manuales contra Railway | grep | 0 referencias en código y CI; las sondas mencionan Railway. Algunas apuntan a `/api/session/*` y `/api/jobs/master`, que siguen vivos | **PROBABLE**: herramientas operativas. Antes de archivarlas, preguntar si se usarán contra el Container | 52 KB |
| `apps/audiomind/scripts/{apply_masters_status_migration,audit_masters_schema,check_engine_status,show_job_detail,show_persisted_state,measure_track_memory,verify_isolation_reclaims_memory,verify_prewarm_call,test_live_loop,test_songstarter,generate_prebuilt}.py` | utilidades manuales | grep | 0 referencias. `apply_masters_status_migration.py` corresponde a una migración ya aplicada (`20261005220000`). `generate_prebuilt.py` genera el `prebuilt/` que lee `api/mastering.py:1087` | **DUDOSO** (`generate_prebuilt`: mantener) / **PROBABLE** (el resto, según el uso operativo) | ~33 KB |
| `scripts/start/start-audiomind.bat`, `start-studio.bat`, `scripts/verify/verify-all.bat` | wrappers de Windows | grep | No los cita ningún doc, pero envuelven `start-one.ps1` y `verify-all.ps1`, que sí están vivos | **DUDOSO** (pura comodidad; no tocar) | <0.4 KB |
| `packages/contracts/live_params.schema.json`, `liveParams.gen.ts`, `scripts/gen_types.sh` | contrato dormido | — | `AGENTS.md` ordena **no** tocarlo | **DUDOSO** (decisión explícita tuya) | 3 KB |
| `packages/contracts/project_state.schema.json` | schema | grep | Solo lo cita `docs/archive/PLAN.md` | **PROBABLE** | 3.3 KB |

**Superficie legacy viva (no muerta, fuera de la fase 2):** el modelo `session_id`/`trackId` sigue cableado en rutas activas: `app/mezclas/page.tsx` (16 usos), `useMasteringWorkflow.ts` (54), `AlbumMastering.tsx` (31), `AgentPanel.tsx` (25), `trackStorageService.ts` (24) y `client.ts` (61). Va a quedar muerta **cuando** termine la migración a Projects, pero hoy son puntos de entrada vivos.

---

## 2. Dependencias

| Paquete | App | Evidencia | Clasificación |
|---|---|---|---|
| `jszip` + `@types/jszip` | studio | knip: 0 imports (`grep jszip\|JSZip` vacío en src, e2e y agent) | **SEGURO** |
| `pydub` | audiomind (runtime) | deptry DEP002; 0 imports (`grep pydub\|AudioSegment` solo encuentra `egg-info`) | **PROBABLE**: es seguro en el código, pero quitarlo cambia `uv.lock` y la imagen del Container. Hacerlo en un lote propio, con build de Docker |
| `tailwindcss` | studio (dev) | knip lo marca, pero `src/app/globals.css:1` hace `@import "tailwindcss"` | **Falso positivo, mantener** |
| `postcss` (unlisted) | studio | knip: `postcss.config.mjs`. Llega transitivamente por `@tailwindcss/postcss` | **Mantener** (opcional: declararlo) |
| `uvicorn` | audiomind | deptry DEP002, pero el `CMD` del Dockerfile (`:82`) es `exec uvicorn …` | **Falso positivo, mantener** |
| `python-multipart` | audiomind | deptry DEP002, pero FastAPI lo necesita para `UploadFile`/`File` (`api/mastering.py:15`) | **Falso positivo, mantener** |
| `pillow` (extra `rag`) | audiomind | deptry DEP002, pero `rag/extract.py:71` usa `.to_pil()` de pypdfium2, que requiere Pillow | **Falso positivo, mantener** |
| `pytest`, `pytest-asyncio`, `ruff`, `mypy` | audiomind (dev) | deptry DEP002 | **Falso positivo** (herramientas de CI) |
| `python-dotenv` | audiomind (scripts) | deptry DEP003: lo importan 6 scripts y llega transitivo | **Faltante** (declararlo en un extra `scripts`/`dev`) · DUDOSO |
| `starlette`, `httpcore`, `botocore`, `storage3` | audiomind (src) | deptry DEP003: imports directos en `middleware/body_limit.py`, `services/safe_fetch.py`, `services/storage.py:149` y `services/supabase_client.py:16` | **Faltantes**: dependencias transitivas usadas directamente. Riesgo: una actualización de fastapi/boto3/supabase puede romperlas sin aviso. Recomendado: declararlas · DUDOSO |
| `ajv`, `ajv-formats`, `@cloudflare/containers` | orchestrator | knip: en uso | Mantener |
| `@google/genai`, `zod`, `tsx` | agent | knip: en uso | Mantener |

---

## 3. Documentos

**Criterio:** ningún `.md` es duplicado exacto (md5 distintos en los 56). Los dos casos más cercanos no son idénticos: `REPORT_IA_WAVEAI.old.md` contra `REPORT_IA_WAVEAI.md` difieren en 369 líneas, y `DEMO_RESOURCE_AUDIT.md` (raíz) contra `docs/evidence/` difieren en 876. **Por eso no se propone ningún BORRAR.**

**Leyenda de contadores:** `rw` = menciones a Railway, `jm` = `jobs/master` (vigente, ver C2), `sid` = `session_id`/`sessionId`, `live` = Live Engine/bridge/simulator/websocket. "U" = sin rastrear.

| Ruta | Estado | Acción propuesta | Razón |
|---|---|---|---|
| `AGENTS.md` | Desactualizado | **ACTUALIZAR** | El mapa del repo omite `apps/orchestrator` y `apps/agent` (0 menciones a Cloudflare/Worker). La lectura obligatoria apunta a `docs/archive/INTEGRATION_REPORT.md` (archivado) y al spec 08 (que habla del engine retirado) |
| `README.md` | Parcial | **ACTUALIZAR** | 1 sola mención a Cloudflare; no describe Vercel + Worker + Container + R2 |
| `DEMO_RESOURCE_AUDIT.md` (raíz) | Histórico (2026-09-10), rw=2, live=10 | **ARCHIVAR** | Medición de la demo en Railway; tiene 2 líneas nuevas sin commitear: confirmar con quien las agregó |
| `BrikMaster_ideas_arquitectura_Moises_MusicAI.md` (U) | Vigente como propuesta | **MANTENER** (mover a `docs/proposals/`) | Ideas de arquitectura; no va en la raíz |
| `C7.45_DIAGNOSTIC_REPORT.md`, `C7.45_FINAL_REPORT.md` (U) | Bitácoras puntuales de un desbloqueo de Vercel | **ARCHIVAR** | Reportes de sesión |
| `P1_LOCAL_POSTGRES_POSTGREST_REPORT.md` (U) | Bitácora puntual | **ARCHIVAR** | Reporte de sesión |
| `PROMPT_REPORTE_BRIKMASTER_P0-3.7.11.md` (U) | Prompt de un informe | **ARCHIVAR** | No es documentación del producto |
| `docs/README.md` | Índice; cf=1 | **ACTUALIZAR** | Le faltan `audits/`, `engineering/` y `recovery/`; no refleja la arquitectura vigente |
| `docs/ESTADO_PROYECTO.md` | Central; rw=7, cf=29 | **ACTUALIZAR** | Ya describe Cloudflare, pero conserva 7 menciones a Railway y describe `useAudioProcessor`/`AudioProcessor` como vigentes (`:356-358`) |
| `docs/IMPLEMENTATION_PLAN.md` | jm=3, tid=3, live=4 | **ACTUALIZAR** | Revisar contra el modelo Projects |
| `docs/archive/*` (3) | Archivados | **MANTENER** | Ya están en su lugar |
| `docs/audits/BRIKMASTER_TECHNICAL_AUDIT.md` (U) | Nuevo | **MANTENER** | Cita `AudioProcessor` como vivo (`:408-411`); corregirlo con este informe |
| `docs/design/landing_page/DESIGN.md` | Vigente | **MANTENER** | — |
| `docs/engineering/**` (7, U) | Nuevos | **MANTENER** | Remediación en curso |
| `docs/evidence/DEMO_FEASIBILITY.md` | Evidencia histórica; rw=5 | **ARCHIVAR** | Factibilidad de la demo en Railway |
| `docs/evidence/DEMO_LOCAL_VALIDATION.md`, `DEMO_RESOURCE_AUDIT.md` | Evidencia histórica (09/10-2026); live=11 | **ARCHIVAR** | Mediciones con el engine retirado |
| `docs/evidence/reports/REPORT_FASE_0..6.md` | Evidencia por fase | **MANTENER** | Son registros históricos con fecha; su carpeta ya los enmarca como evidencia |
| `docs/evidence/reports/REPORT_IA_WAVEAI.md` | Vigente | **MANTENER** | — |
| `docs/evidence/reports/REPORT_IA_WAVEAI.old.md` | Versión anterior; rw=1 | **ARCHIVAR** | Versión previa del anterior (no es duplicado exacto) |
| `docs/manual/USER_MANUAL.md` | Vigente (2026-11-09) | **MANTENER** | — |
| `docs/manual/UX_MAP.md` | Desactualizado | **ACTUALIZAR** | Describe `WelcomeGate` (huérfano) como parte del flujo |
| `docs/reference/COMPLIANCE_PHASE1.md`, `DESIGN.md`, `DSP_INDUSTRY_REVIEW.md` | Vigentes | **MANTENER** | — |
| `docs/reference/MOTOR_DSP_MIX_Y_MASTER.md` | Vigente | **MANTENER** | Sus menciones a `apps/agent` y `jobs/master` son correctas (C1, C2) |
| `docs/reference/STORAGE_LIFECYCLE.md` (U) | Nuevo | **MANTENER** | — |
| `docs/reference/specs/01_vision_unificada.md` | live=8 | **ACTUALIZAR** | La visión todavía incluye el Live Engine |
| `docs/reference/specs/03_waveai_backend_mastering.md` | Vigente | **MANTENER** | Los endpoints `session_id` del backend siguen vivos |
| `docs/reference/specs/04_waveai_sistema_diseno.md` | Parcial | **ACTUALIZAR** | `:112` cita `PresetSelector` y `useAudioProcessor` (huérfanos) |
| `docs/reference/specs/05_live_engine_gestos_a_master.md` | Histórico (lo dice `AGENTS.md`) | **ARCHIVAR** | Describe el engine retirado |
| `docs/reference/specs/06_roadmap_unificado.md` | live=12 | **ARCHIVAR** | Roadmap construido sobre el engine retirado |
| `docs/reference/specs/07_estrategia_equipo_5devs.md` | live=53 | **ARCHIVAR** | Plan de equipo para el engine/bridge |
| `docs/reference/specs/08_implementacion_llm.md` | live=39, cf=0 | **ACTUALIZAR** (prioridad alta) | `AGENTS.md` lo exige como lectura obligatoria y está lleno del engine retirado; tampoco menciona Worker ni Projects |
| `docs/reference/specs/README.md` | live=8 | **ACTUALIZAR** | Hay que reindexar tras archivar 05, 06 y 07 |
| `docs/reference/specs/project_document_v1_spec.md` | Vigente | **MANTENER** | Base del modelo Projects |
| `docs/runbooks/DEMO_DEPLOYMENT_PLAN.md` | rw=19 | **ARCHIVAR** | Plan de deploy de la demo en Railway |
| `docs/runbooks/DEPLOY_RUNBOOK.md` | rw=39, cf=2 | **ACTUALIZAR** (o archivarlo y escribir uno nuevo) | Es el runbook de deploy y está basado en Railway |
| `docs/runbooks/DOCKER.md` | Vigente | **MANTENER** | Ya documenta la remoción de bridge y simulator |
| `docs/runbooks/R2_CREDENTIAL_ROTATION.md` | Vigente | **MANTENER** | — |
| `docs/runbooks/SETUP.md` | Parcial | **ACTUALIZAR** | Stack "Studio · AudioMind": falta el Worker y la configuración de `wrangler` |
| `docs/reference/ARQUITECTURA_WAVEIA_DETALLE.md` (excluido localmente, H4) | Desactualizado | **ACTUALIZAR o ARCHIVAR** | Cita 4 componentes huérfanos |

---

## 4. Peso

### 4.1 Tamaño por app

| Área | Bytes rastreados (git) | Archivos | En disco (con ignorados) | Qué hay en disco |
|---|---|---|---|---|
| `apps/studio` | 14.97 MB | 260 | 526 MB | `.next` 511 MB, `public` 8.7 MB, `node_modules` |
| `apps/audiomind` | 4.15 MB | 287 | 1.1 GB | `.venv` 727 MB, `prebuilt` 224 MB (ignorado), `.mypy_cache` 41 MB, `samples` 5.2 MB, `.rag` 3.5 MB |
| `apps/orchestrator` | 52 KB | 13 | 13 MB | `node_modules` |
| `apps/agent` | 43 KB | 13 | 145 KB | — |
| `docs/` | ~1.1 MB | 45 | — | `docs/design` 479 KB (`screen.png` 399 KB) |
| raíz (archivos) | 253 KB | 11 | — | `bun.lock` 183 KB |
| **Total rastreado** | **20.7 MB** | **671** | — | De ese total, **13.75 MB (66%) son 21 binarios** |
| (raíz, ignorados) | — | — | `node_modules` 820 MB · `playwright-report` 4.7 MB · `test-results` 2.8 MB | Solo locales |

### 4.2 Top 30 archivos rastreados

| # | Bytes | Ruta | Nota |
|---|---|---|---|
| 1 | 1,630,629 | `apps/studio/src/app/icon.png` | **Mismo blob** que #2 y #3 |
| 2 | 1,630,629 | `apps/studio/src/app/apple-icon.png` | Duplicado de #1 |
| 3 | 1,630,629 | `apps/studio/public/brand/mascota-3d.png` | Duplicado de #1; **0 referencias** (se usa la `.webp` de 42 KB) |
| 4 | 996,899 | `apps/studio/public/brand/mascota.png` | **0 referencias** |
| 5 | 961,768 | `apps/studio/public/audio/resiliencia-raw.mp3` | En uso (`LandingABPlayer.tsx`) |
| 6 | 961,768 | `apps/studio/public/audio/resiliencia-mastered.mp3` | En uso (blob distinto de #5) |
| 7 | 936,928 | `apps/studio/public/brand/WaveAI.png` | Solo lo citan README y docs |
| 8 | 735,784 | `apps/studio/public/brand/WaveAIsss.PNG` | **0 referencias** |
| 9 | 643,966 | `apps/audiomind/uv.lock` | Lockfile |
| 10 | 505,027 | `apps/studio/src/app/icon.jpg` | **Mismo blob** que #11, #12 y #13 |
| 11 | 505,027 | `apps/studio/src/app/apple-icon.jpg` | Duplicado |
| 12 | 505,027 | `apps/studio/public/brand/brik-icon-ceramic-waveform.jpg` | Duplicado; **0 referencias** |
| 13 | 505,027 | `apps/studio/public/brand/brik-ghost.jpg` | Duplicado; **0 referencias** |
| 14 | 483,136 | `apps/studio/public/brand/brik-icon-cyberglass.jpg` | **0 referencias** |
| 15 | 449,926 | `apps/studio/public/images/team/founder_1.jpg` | En uso (`landing/data.ts`) |
| 16 | 399,215 | `docs/design/landing_page/screen.png` | 0 referencias (captura de diseño) |
| 17 | 297,443 | `apps/studio/public/images/team/founder_3.jpg` | En uso |
| 18 | 258,482 | `apps/studio/public/brand/hero-orb.png` | **0 referencias** |
| 19 | 182,952 | `bun.lock` | Lockfile |
| 20 | 169,751 | `apps/studio/public/images/team/founder_2.jpg` | En uso |
| 21 | 90,854 | `apps/audiomind/src/audiomind/processing/engine.py` | Código |
| 22 | 86,737 | `apps/audiomind/src/audiomind/api/mastering.py` | Código |
| 23 | 74,423 | `apps/studio/src/adapters/api/client.ts` | Código |
| 24 | 73,146 | `docs/presentation/waveai-logo.jpg` | **Mismo blob** que #25 |
| 25 | 73,146 | `apps/studio/public/brand/waveai-logo.jpg` | Lo citan README y docs |
| 26 | 68,635 | `apps/studio/src/adapters/api/client.test.ts` | Test |
| 27 | 68,565 | `docs/design/landing_page/code.html` | Mockup de diseño |
| 28 | 67,761 | `apps/audiomind/src/audiomind/processing/mix_engine.py` | Código |
| 29 | 66,357 | `apps/audiomind/src/audiomind/processing/agentic_loop.py` | Código |
| 30 | 63,258 | `apps/audiomind/tests/test_agentic_loop.py` | Test |

### 4.3 Binarios rastreados: ¿deberían estar en git?

| Binario | ¿Debería estar? | Clasificación |
|---|---|---|
| `public/brand/{mascota-3d.png, mascota.png, WaveAIsss.PNG, brik-ghost.jpg, brik-icon-ceramic-waveform.jpg, brik-icon-cyberglass.jpg, hero-orb.png}` | No: 0 referencias (incluyendo rutas con plantilla `/brand/…`). ≈ **5.9 MB** | **PROBABLE**: `public/` se sirve por URL y algún enlace externo (OG, redes, email) podría apuntar a ellos |
| `src/app/icon.png` + `icon.jpg` / `apple-icon.png` + `apple-icon.jpg` | Son **archivos de convención de metadatos de Next** (puntos de entrada). Hay **dos de cada uno** (png y jpg) y pesan 1.6 MB y 0.5 MB, cuando un icono debería pesar menos de 50 KB. Además, `layout.tsx:112-114` declara `icons` → `mascota-3d.webp`, que convive con ellos | **DUDOSO**: elegir un formato y reducirlo es una decisión de marca y SEO |
| `public/brand/WaveAI.png` (937 KB), `waveai-logo.jpg` | Solo los citan README y docs | **DUDOSO** (se usan como imagen del README) |
| `docs/presentation/waveai-logo.jpg` | Duplicado exacto del de `public/brand` | **PROBABLE** (el HTML de la presentación lo referencia por ruta relativa; habría que reapuntarlo) |
| `docs/design/landing_page/screen.png` | Captura de diseño | **DUDOSO** (archivo de diseño) |
| `public/audio/resiliencia-*.mp3`, `public/images/team/*.jpg`, `mascota-3d.webp` | Sí, en uso | Mantener (opcional: recomprimir los `founder_*.jpg`) |
| WAV de prueba | Ninguno rastreado (`*.wav` está ignorado; `generate_samples.py` los genera) | Correcto |
| Modelos (onnx/pt) | Ninguno rastreado; `demucs-onnx` se instala por pip | Correcto |

### 4.4 Historial (solo reporte, sin reescritura)

```
git count-objects -vH
count: 639 · size: 2.30 MiB · in-pack: 8706 · packs: 3 · size-pack: 151.15 MiB · garbage: 0
commits (todas las refs): 656 · refs: 62 · stashes: 3
```

**Por qué el pack pesa 151 MiB si el árbol rastreado pesa 20.7 MB:** el pack contiene **4 PDFs grandes (≈ 140 MB en disco)** que **no** son alcanzables desde ninguna rama, tag, stash ni reflog (`git log --all --reflog --find-object` no los encuentra). `git fsck --unreachable --no-reflogs` cuenta **239 blobs inalcanzables**. Por la cabecera parecen los libros del RAG (`RAG_BOOKS_DIR`).

| Blob | Tamaño | Disco | Contenido |
|---|---|---|---|
| `9f89b50` | 109.4 MB | 97.7 MB | PDF 1.2 |
| `9c663a6` | 29.8 MB | 28.6 MB | PDF 1.4 |
| `4cbf3f6` | 15.6 MB | 14.8 MB | PDF 1.2 |
| `4310480` | 2.9 MB | 2.7 MB | PDF 1.4 |

Son objetos sueltos del clon local: **no están en el historial publicado**. Un `git gc` normal los podaría cuando venza el plazo de `gc.pruneExpire`. **No se ejecutó nada.** Es una decisión local tuya y **no** reescribe historial.

**Top 20 blobs alcanzables del historial (`rev-list --all`):**

| # | Bytes | Disco | Ruta | ¿Sigue rastreado? |
|---|---|---|---|---|
| 1 | 1,630,629 | 1,626,449 | `apps/studio/public/brand/mascota-3d.png` | sí |
| 2 | 996,899 | 997,214 | `apps/studio/public/brand/mascota.png` | sí |
| 3 | 961,768 | 958,095 | `apps/studio/public/audio/resiliencia-mastered.mp3` | sí |
| 4 | 961,768 | 958,218 | `apps/studio/public/audio/resiliencia-raw.mp3` | sí |
| 5 | 936,928 | 934,233 | `apps/studio/public/brand/WaveAI.png` | sí |
| 6 | 915,900 | 903,488 | `apps/studio/public/brand/mascota.png` (versión anterior) | sí (otra versión) |
| 7 | 748,798 | 231,520 | `apps/audiomind/uv.lock` | sí |
| 8 | 735,784 | 735,829 | `apps/studio/public/brand/WaveAIsss.PNG` | sí |
| 9 | 643,966 | 16,293 | `apps/audiomind/uv.lock` | sí (delta) |
| 10 | 632,879 | 15,859 | `apps/audiomind/uv.lock` | sí (delta) |
| 11 | 625,935 | 70 | `apps/audiomind/uv.lock` | sí (delta) |
| 12 | 505,027 | 500,910 | `apps/studio/public/brand/brik-ghost.jpg` | sí |
| 13 | 483,136 | 480,420 | `apps/studio/public/brand/brik-icon-cyberglass.jpg` | sí |
| 14 | 449,926 | 449,791 | `apps/studio/public/images/team/founder_1.jpg` | sí |
| 15 | 399,215 | 398,506 | `docs/design/landing_page/screen.png` | sí |
| 16 | 375,363 | 95,505 | `package-lock.json` | solo historial |
| 17 | 365,500 | 75,884 | `apps/studio/tsconfig.tsbuildinfo` | solo historial |
| 18 | 363,283 | 1,255 | `package-lock.json` | solo historial |
| 19 | 320,687 | 214 | `package-lock.json` | solo historial |
| 20 | 297,443 | 297,022 | `apps/studio/public/images/team/founder_3.jpg` | sí |

**Conclusión:** el historial publicado está sano (ningún blob alcanzable supera 1.7 MB). **No hace falta reescribir nada**, y está prohibido. Borrar binarios en la fase 2 achica el checkout, pero no el `.git`.

---

## 5. Propuesta de lotes para la fase 2 (de menor a mayor riesgo)

Cada lote va en un commit propio (`chore:`), con `npm run build && npm run lint` y `pytest tests/ -q` en verde antes del siguiente.

| Lote | Contenido | Riesgo | Verificación |
|---|---|---|---|
| **L0 — Higiene (sin borrar código)** | Reescribir la última línea de `.gitignore` en UTF-8 (H1); convertir los 4 `e2e/**/__init__.py` a UTF-8 (H2); borrar localmente `0` y `cls` (H3, sin rastrear) | Mínimo | `git check-ignore .vercel/x` debe hacer match; `ruff check ../../e2e` sin warnings; `git diff .gitignore` legible |
| **L1 — Restos de Railway y artefactos** | `nixpacks.json`, `apps/agent/nixpacks.json`, `apps/audiomind/4` | Mínimo | `git grep -i nixpacks` solo en docs; build de Vercel en preview |
| **L2 — Imports y archivos TS seguros** | ruff F401 (4 imports); `mastering-stages.ts`, `PresetSelector.tsx`, `WavePodTeaser.tsx`, `useStaggerText.ts`; `models/presets.py` | Bajo | `knip` sin esos archivos; `npm run build`, `lint` y `vitest`; `pytest`, `mypy` |
| **L3 — Dependencias** | Quitar `jszip` y `@types/jszip` (actualiza `bun.lock`). Quitar `pydub` en un commit aparte (cambia `uv.lock` y la imagen) | Bajo-medio | `bun install --frozen-lockfile` en CI; `docker build apps/audiomind`; `pytest` |
| **L4 — Binarios sin referencia** | Los 7 binarios de `public/brand` (≈ 5.9 MB) y `docs/presentation/waveai-logo.jpg` (reapuntando el HTML) | Medio (las URLs públicas podrían tener enlaces externos) | Revisar logs y analytics de Vercel para `/brand/*` antes de borrar; build y visita a la landing |
| **L5 — Docs** | Mover a `docs/archive/` los marcados ARCHIVAR; aplicar los ACTUALIZAR, empezando por `AGENTS.md`, `specs/08`, `DEPLOY_RUNBOOK.md` y `SETUP.md`; reindexar `docs/README.md` y `specs/README.md` | Bajo para el código, **alto para los agentes** (`AGENTS.md` dirige a todos los agentes) | Enlaces rotos: `grep -rn "](" docs` contra los archivos existentes |
| **L6 — Código PROBABLE** | `WelcomeGate.tsx` (decisión de UX); par `useAudioProcessor` + `AudioProcessor` (después de cerrar H5); `storage/cache.py` (+ quitar su entrada del test); bloque FASE 1–3 de `engine.py`; `measure_correlation`, `_estimate_bit_depth`, `AudioFormat`, `body_limit_bytes`, `MasterPublishUnconfirmedError`; barrel `landing/index.ts` | Medio | Por cada símbolo: `grep -rw` (incluyendo archivos sin rastrear) más la suite completa. Si es DSP, correr además los tests de bypass bit-exacto (Neutral = bypass) |
| **L7 — Requiere tu decisión (DUDOSO)** | Knowledge Core (`intelligence/schemas`, `knowledge`, `templates`, `memory`, `ideas`); contrato dormido `live_params`; iconos duplicados de `app/` (formato y peso); `acquire_authority`, `reset_agent_knowledge`, `audioEngine`/`mixStateStore` (Projects, WIP); scripts operativos de `apps/audiomind/scripts`; declarar las dependencias transitivas usadas directo (`starlette`, `httpcore`, `botocore`, `storage3`, `python-dotenv`); poda local de los PDFs inalcanzables (`git gc`, sin reescritura) | — | No se toca sin una instrucción explícita |

**Fuera de la fase 2:** la superficie legacy `session_id`/`trackId` (§1.3) y `POST /api/jobs/master` (C2) se retiran como parte de la migración a Projects, no como limpieza de código muerto.
