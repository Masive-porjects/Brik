# Auditoría de código muerto — FASE 1 (solo lectura)

> Rama `integration/r1-22`, base `4c0009f`. Fecha 2026-12-03. Herramientas: knip 5, vulture, deptry 0.25.1, ruff 0.16.10, más verificación manual con `git grep -w` sobre todos los archivos rastreados (código, tests, scripts, configs, docs y strings).
> Archivos en edición por otro agente durante la auditoría, que se tratan como **objetivos móviles** (ningún lote SEGURO los toca): `api/mastering.py`, `api/batch.py`, `api/mix.py`, `api/projects.py`, `services/mix_jobs.py`, `services/agent_jobs.py`, `services/project_jobs.py`, `services/separate_jobs.py`, `services/storage.py`, `config.py`, `processing/mix_engine.py`, `apps/orchestrator/*`, `i18n/locales/*.json`.

## 1. Resumen

| Clase | Ítems | Notas |
|---|---|---|
| SEGURO (código) | 34 símbolos/archivos en 6 lotes (B1–B6) | ~900 líneas; ningún objetivo móvil |
| SEGURO (docs, archivar) | 6 documentos en 2 lotes (D1–D2) | se mueven a `docs/archive/`, no se borran |
| PROBABLE | 14 grupos | quedan para el dueño |
| DUDOSO | 12 grupos | requieren conocimiento del dueño |
| Falsos positivos descartados | ~420 hallazgos de herramientas | rutas FastAPI, campos/validadores Pydantic, configs |
| Documentos | 77 revisados: MANTENER 54 · ACTUALIZAR 11 · ARCHIVAR 6 · ya archivados 6 (más 1 comentario de `.dockerignore` a actualizar) | incluye 18 `.md` del Knowledge Core |
| Peso rastreado | 661 archivos, **19,34 MB**; binarios **13,12 MB** (27 archivos) | pack de git: 152,5 MiB (el historial no se reduce borrando del árbol) |

## 2. Ejecución de herramientas

| Herramienta | Comando | Exit | Resultado |
|---|---|---|---|
| knip | `npx --yes knip@5 --no-progress --reporter json` (raíz; workspaces `apps/*`: studio, agent, orchestrator) | 1 (= hay hallazgos) | 11 archivos sin uso, 54 exports, 82 tipos exportados, 1 devDependency, 3 binarios, 1 unlisted. Orchestrator: 0 hallazgos |
| vulture | `vulture src/audiomind --min-confidence 100` | 3 | 1 hallazgo (`engine.py:1983 audio_in`) |
| vulture | `vulture src/audiomind --min-confidence 60` | 3 | 433: 310 variables, 98 funciones, 18 métodos, 3 clases, 2 atributos, 2 propiedades |
| deptry | `deptry . --known-first-party audiomind` (con el Python 3.12 del `.venv`) | 1 | DEP001 ×3, DEP002 ×8, DEP003 ×9 |
| ruff | `ruff check apps/audiomind --no-cache --select F401,F811,F841,ERA001` | 1 | 5 × ERA001, todos falsos positivos (comentarios de documentación) |
| ruff | `ruff check apps/audiomind --no-cache` (config del repo) | 0 | All checks passed |

Notas de ejecución: ninguna herramienta escribió en el repo (ruff con `--no-cache`, deptry con `PYTHONDONTWRITEBYTECODE=1`; knip y vulture solo leen). El primer intento de deptry marcó 360+ DEP003 sobre `audiomind` (paquete instalado editable en el venv); se repitió con `--known-first-party audiomind`.

## 3. Lotes SEGURO (un commit por lote)

Criterio: sin ninguna referencia en código, tests, scripts, configs, CI, Docker, wrangler, strings ni docs usados como instrucción; quitarlos no puede cambiar comportamiento; el check indicado lo demuestra.

### B1 — Studio: módulos sin importador (5 archivos + 1 línea de barrel, ~645 líneas)
- `apps/studio/src/lib/mastering-stages.ts` (261 líneas): sin referencias en ningún lugar.
- `apps/studio/src/presentation/components/PresetSelector.tsx` (74): solo aparece en `docs/reference/specs/04_waveai_sistema_diseno.md:112`, que ya lo lista como "legacy sin referencia — candidato a borrado", y en `docs/archive/PLAN.md`.
- `apps/studio/src/presentation/components/WavePodTeaser.tsx` (119): sin referencias.
- `apps/studio/src/shared/hooks/useStaggerText.ts` (75): sin referencias; `shared/hooks/index.ts` no lo reexporta.
- `apps/studio/src/presentation/components/landing/LandingHeroModal.tsx` (116) **y** la línea 13 de `apps/studio/src/presentation/components/landing/index.ts` (`export { default as LandingHeroModal } ...`). El barrel solo lo importa `app/page.tsx`, y solo para `LandingScreen`; `LandingScreen` no usa el modal. knip no marcó el archivo porque el barrel lo reexporta.
- Check: `bunx tsc --noEmit -p apps/studio` + `bun run lint` + `bun run test` (vitest) + `bun run build` (en `apps/studio`).

### B2 — Studio: exports muertos dentro de archivos vivos (5 símbolos)
- `apps/studio/src/lib/audioUtils.ts:165` `percentString`. `progressPct`, la función contigua, sí se usa y queda.
- `apps/studio/src/shared/lib/animations.ts:45` `gpuAccelerate`, `:52` `reducedMotionGuard`.
- `apps/studio/src/features/auth/components/SocialIcons.tsx:68` `InstagramIcon`, `:89` `FacebookIcon`. Google, Spotify, Discord, GitHub y LinkedIn se usan y quedan.
- Check: tsc + lint + vitest + build.

### B3 — Studio: SVG de plantilla create-next-app en `public/` (5 archivos, ~3,3 KB)
- `apps/studio/public/{file,globe,next,vercel,window}.svg`: cero referencias en código, CSS, metadata y docs.
- Check: `bun run build` + `git grep -nE "(file|globe|next|vercel|window)\.svg"` sin resultados.

### B4 — Backend: andamiaje legacy FASE 1–3 en `engine.py` (12 símbolos, ~164 líneas)
- `apps/audiomind/src/audiomind/processing/engine.py` líneas 1905–2068 (de la cabecera `# FASE 1` hasta justo antes de `def _apply_saturation`, que **se queda** porque la línea 1756 lo usa): `compute_input_metrics`, `_BRANCH_A_LUFS_THRESHOLD`, `_BRANCH_A_PEAK_THRESHOLD`, `_BRANCH_B_LUFS_THRESHOLD`, `categorize_audio`, `MAX_PASSES`, `TARGET_TOLERANCE_LUFS`, `CEILING_LIMIT_DBTP`, `validation_loop`, `_adjust_trim`, `_adjust_ceiling`, `_clamp_trim`.
- Evidencia: cero referencias fuera del bloque, incluidos strings (`_lazy_dsp_call` usa nombres de atributo en string y ninguno coincide). `docs/reference/MOTOR_DSP_MIX_Y_MASTER.md:320` ya lo describe como "andamiaje legacy… no está cableado al path de la API", y referencia globales inexistentes. Vulture 100 % (`audio_in`).
- Mismo commit: actualizar `MOTOR_DSP_MIX_Y_MASTER.md:320` (punto 3) para indicar que se eliminó.
- Check: `pytest tests/ -q` + `ruff check .` + `mypy` (strict, en `apps/audiomind`).

### B5 — Backend: símbolos sueltos sin uso (5)
- `apps/audiomind/src/audiomind/models/audio.py:25` `class AudioFormat` (el `Enum` sigue en uso por `ProcessingStatus`).
- `apps/audiomind/src/audiomind/processing/dither.py:34` `_estimate_bit_depth`.
- `apps/audiomind/src/audiomind/middleware/body_limit.py:41` `body_limit_bytes`. `MULTIPART_OVERHEAD_BYTES` se sigue usando en la línea 68.
- `apps/audiomind/src/audiomind/api/agent.py:530–542` `_build_chat_transcript`. `_merge_transcripts`, en la línea 544, sí se usa en la 668.
- `apps/audiomind/src/audiomind/processing/songstarter.py:37` alias `AudioArray = np.ndarray`.
- Check: pytest + ruff + mypy.

### B6 — Artefactos sueltos rastreados (2 archivos)
- `apps/audiomind/4` (441 B): manifiesto JSON de pytest con rutas `C:\Users\...\pytest-of-...\` commiteado por accidente en `91fece2`. Ningún código ni config lo nombra.
- `e2e/helpers/__init__.py` (6 B): paquete Python vacío, sin módulos ni importadores (`git grep "e2e.helpers|from e2e"` = 0).
- Check: pytest + `bun run build` (no participan en ninguno).

### D1 — Docs a `docs/archive/` sin enlaces entrantes (2)
- `DEMO_RESOURCE_AUDIT.md` (raíz, 50 KB, 2026-09-16): versión vieja y distinta de `docs/evidence/DEMO_RESOURCE_AUDIT.md`, que es la que enlaza `docs/README.md:52`. Nadie enlaza la de la raíz. Destino sugerido: `docs/archive/DEMO_RESOURCE_AUDIT.root-2026-09.md`.
- `docs/evidence/reports/REPORT_IA_WAVEAI.old.md`: reemplazado por `REPORT_IA_WAVEAI.md`, sin enlaces.
- Check: `git grep` del nombre viejo = 0.

### D2 — Specs históricas a `docs/archive/specs/` (4, con enlaces que hay que actualizar)
- `docs/reference/specs/01_vision_unificada.md`, `05_live_engine_gestos_a_master.md`, `06_roadmap_unificado.md`, `07_estrategia_equipo_5devs.md`: todas declaran en su propio encabezado que son DOCUMENTO HISTÓRICO (HumanMidi, Live Engine, Bridge, Simulator eliminados).
- Enlaces que hay que actualizar en el mismo commit: `AGENTS.md:17` (05), `docs/ESTADO_PROYECTO.md:266` (05), `docs/README.md:66` (05), `docs/reference/specs/08_implementacion_llm.md:17,20,21` (01, 05, 07), `docs/reference/specs/README.md:21,24,25,26` (01, 05, 06, 07).
- Check: `git grep -nE "0[1567]_(vision|live_engine|roadmap|estrategia)"` solo devuelve rutas nuevas.

## 4. PROBABLE (para el dueño)

| # | Qué | Evidencia | Por qué no es SEGURO |
|---|---|---|---|
| P1 | `presentation/components/WelcomeGate.tsx` (177 líneas) | sin importadores | `docs/manual/UX_MAP.md:9,16,141` y `README.md:49` lo describen como la puerta de licencia de `/`. Hay que decidir si el gate de licencia se abandonó |
| P2 | `adapters/api/album.ts` `downloadAlbumZip`, `getAlbumReport` | sin llamadores; llaman a `/album/{id}/download` y `/album/{id}/report`, que **no existen** en el backend (batch.py solo tiene `/album/negotiate` y `/album/process`) | `batch.py` es objetivo móvil |
| P3 | `features/tracks/services/trackStorageService.ts` `fetchTrackMasters:614`, `fetchTrackEvents` | sin llamadores | wrappers de tablas Supabase (`masters`, eventos); puede ser API pensada para la UI |
| P4 | `engine.py:90` `measure_correlation` (stub que devuelve `0.0`) | cero referencias de código | el dueño lo lista como deuda en `ESTADO_PROYECTO.md:111,251` (P17) |
| P5 | `storage/cache.py` completo (`SessionCache`, `session_cache`, `list_all`) | ningún código lo usa | `tests/test_brik_decision_verdict.py:221` importa el módulo (orden de imports) y `AGENTS.md:35` lo cita como regla (ya desactualizada según `ESTADO_PROYECTO.md:189`) |
| P6 | `services/demo_guard.py:142` `reset_dsp_count`, `api/agent.py:254` `reset_index` | cero referencias | costuras de test/benchmark declaradas en su docstring |
| P7 | `processing/loudness.py` `LoudnessMeter` (+ `short_term`), `match_lufs` | solo los usan tests | API probada pero sin consumidor en producción |
| P8 | Reexports de barrels sin uso: `features/mastering/index.ts` (`useMasteringWorkflow`, `useProcessingProgress`), `landing/index.ts` (11 componentes salvo `LandingScreen`), `features/upload/index.ts` (`default`, `WaveformBars`), `remastering-history/index.ts` (`useTrackHistory`), `i18n/index.ts` (`I18nProvider`, `useI18n`, `Locale`), `shared/hooks/index.ts` (`useIsMobile`) | knip | por convención (feature slices) los barrels son la API pública; quitarlos es solo estético |
| P9 | devDependency `@types/jszip` | jszip 3 trae sus propios tipos | toca `package.json` + `bun.lock` (dependencias) |
| P10 | dependencia runtime `pydub` | deptry DEP002, cero imports | toca `pyproject.toml` + `uv.lock` + imagen Docker |
| P11 | Scripts operativos sin referencias en `apps/audiomind/scripts/`: `apply_masters_status_migration.py` (reemplazado por `supabase/migrations/20261005220000_add_masters_status_column.sql`), `audit_masters_schema.py`, `check_engine_status.py`, `show_job_detail.py`, `show_persisted_state.py`, `measure_track_memory.py`, `profile_master_memory.py` (era Railway), `verify_isolation_reclaims_memory.py`, `verify_prewarm_call.py` | `git grep` del nombre = 0; Docker y pytest los excluyen | herramientas manuales de diagnóstico; su valor lo decide el dueño |
| P12 | Assets de marca sin referencia en código: `public/brand/WaveAIsss.PNG` (718 KB), `mascota.png` (973 KB), `hero-orb.png` (252 KB), `brik-icon-cyberglass.jpg` (472 KB), `WaveAI.png` (915 KB) / `WaveAI.svg`, `brik-icon-ceramic-waveform.jpg` y `mascota-3d.png` (mismo blob que `app/icon.jpg` y `app/icon.png`: no ahorran pack) | `git grep` del nombre = 0 en código | son URLs públicas (pueden usarlas plantillas de email de Supabase o redes); `README.md:49` y `DESIGN.md:81` afirman que WaveAI.png/svg se usan |
| P13 | `processing/agentic_loop.py:108` `ToolName` (alias `Literal`) | cero referencias | documenta el conjunto de herramientas del agente |
| P14 | `apps/studio/package.json` scripts `e2e`, `e2e:fixtures`, `e2e:ui` | resuelven `e2e/...` relativo a `apps/studio`, donde no existe; el e2e vive en `/e2e` | no es código muerto sino roto; el arreglo (rutas `../../e2e/...`) lo decide el dueño |

## 5. DUDOSO (requiere conocimiento del dueño)

| # | Qué | Nota |
|---|---|---|
| U1 | UI de Projects "dormida": `features/projects/ProjectContext.tsx`, `store/projectDocumentStore.ts`, exports de `store/mixStateStore.ts`, `audioEngine.ts#useAudioEngine`, `client.ts#submitProjectMasterJob`, `#deleteProjectDocument` | `ESTADO_PROYECTO.md:17` la declara dormida a propósito (backend WU1–WU5 completo) |
| U2 | `packages/contracts/liveParams.gen.ts`, `live_params.schema.json`, `scripts/gen_types.sh`, script raíz `contracts:gen` | contrato dormido por regla explícita de `AGENTS.md` |
| U3 | `intelligence/schemas/*.py` (Knowledge Core) | ningún código ni test los importa; solo `project_document_v1_spec.md`. El Knowledge Core nunca se trata como muerto |
| U4 | `agentic_loop.py:978` `PHASE_GATE` ("Orden contractual de las fases (S3). El agente no puede saltearlo") | **sin uso**: posible contrato no aplicado (bug), no código muerto. `services/agent_jobs.py` es objetivo móvil |
| U5 | `scripts/generate_prebuilt.py` + `settings.prebuilt_dir` | función de demo del hackatón; `process_session` sirve prebuilts |
| U6 | `scripts/verify_r2_keys.py` | solo lo enlaza el runbook archivado de Railway, pero R2 sigue en uso con Cloudflare |
| U7 | `scripts/test_live_loop.py`, `mix_oom_probe.py` (editado hoy), `benchmark_*.py`, `validate_demo_duration.py`, `project_flow.py` + probes | herramientas manuales vivas; `test_project_flow_probe.py` testea los probes |
| U8 | `app/icon.png` + `app/apple-icon.png` (1,6 MB cada uno) junto con `icon.jpg`/`apple-icon.jpg`, más `metadata.icons` en `layout.tsx` apuntando a `mascota-3d.webp` | duplicación y peso de favicon (rendimiento), no código muerto |
| U9 | 82 tipos exportados sin uso externo (knip `types`) | sin impacto en runtime; no conviene tocarlos |
| U10 | Funciones usadas solo por tests: `*_is_neutral` (delay, echo, reverb, tape, chorus, wow_flutter), `wow_flutter_pass`, `apply_claridad_spatial`, `apply_cinematico_spatial`, `presets.get_preset`/`list_presets`, `truepeak.measure_true_peak`, `dimension.tempo_delay_table` | sostienen los tests de "Neutral = bypass" y del contrato DSP: MANTENER |
| U11 | deptry DEP003: `dotenv` (5 scripts), `botocore` (`services/storage.py:171`, `verify_prod_wiring.py`), `starlette` (`middleware/body_limit.py`) | imports transitivos sin declarar; decidir si se declaran |
| U12 | `e2e/__init__.py`, `e2e/tests/__init__.py`, `e2e/fixtures/__init__.py` | marcadores de paquete inofensivos en un e2e de TS |

## 6. Falsos positivos verificados (sin acción)
- **vulture, 66 funciones `api/*.py` y `main.py`** (`health_check`, `demo_stats`, …): son handlers con `@router.*`/`@app.*`; los 10 routers están incluidos en `main.py:78–91`.
- **vulture, ~270 variables y 14 métodos en `models/*`, `intelligence/schemas/*`, `config.py`, `api/*` (`model_config`, campos)**: campos y validadores de Pydantic (`@field_validator`/`@model_validator`).
- **vulture**: `retention.reference_count`/`count_is_exact` (tests), `agent_jobs.change_report`/`agent_master_metrics` (src + tests), `job_store.set_job_store`, `session_backend.reset_session_backend`, `storage.reset_client`, `demo_guard.clear_*`/`reset_gate`, `retention_report.*` (script + tests), `dsp_worker.run_async_master_job` (tests), `PresetInfo` (6 usos), `_validate_*` (validadores), constantes de `texture.py`/`smart_gate.py` (tests).
- **knip, archivos**: `e2e/playwright.config.ts` y `e2e/tests/demo_flow.spec.ts` (los usa Playwright vía script), `.config/opencode/plugins/telemetry-runtime.ts` (plugin de OpenCode cargado por convención), `liveParams.gen.ts` (U2), `ProjectContext.tsx`/`projectDocumentStore.ts` (U1).
- **knip, binarios** `python`, `uvicorn` (herramientas del sistema); **unlisted** `postcss` (llega vía `@tailwindcss/postcss`).
- **deptry DEP002**: `uvicorn` (CMD del Dockerfile), `python-multipart` (formularios de FastAPI), `pytest`, `pytest-asyncio`, `ruff`, `mypy` (extra dev), `pillow` (extra `rag`, lo requiere `pypdfium2` para render). **DEP001** `project_flow` (módulo hermano dentro de `scripts/`).
- **ruff ERA001 ×5** (`analyzer.py:29`, `agentic_loop.py:1141–1143`, `songstarter.py:695`): comentarios de documentación, no código comentado.
- Next App Router: knip no marcó ningún `page.tsx`, `layout.tsx`, `loading.tsx`, `route.ts`, `robots.ts`, `sitemap.ts` ni `middleware.ts`; los 3 `route.ts` de `/voz/*`, `api/tracks/[id]/download` y `auth/callback` están vivos.
- Migraciones `supabase/migrations/*` (7): nunca se consideran muertas.

## 7. Documentos

| Archivo | Decisión | Motivo |
|---|---|---|
| `AGENTS.md` | ACTUALIZAR | regla "dict + SessionCache" desactualizada (`ESTADO_PROYECTO.md:189`); enlace a spec 05 si entra D2 |
| `README.md` | ACTUALIZAR | menciona welcome gate (sin uso), WaveAI.png/svg en la tarjeta de compartir (el código usa `mascota-3d.webp`) y Railway/SessionCache (línea 102) |
| `DEMO_RESOURCE_AUDIT.md` (raíz) | ARCHIVAR | duplicado viejo de `docs/evidence/`; sin enlaces (D1) |
| `.agents/rules/*.md` (4) | MANTENER | normativas, enlazadas desde `docs/README.md` |
| `apps/agent/README.md` | MANTENER | vigente |
| `apps/orchestrator/README.md` | MANTENER | vigente (2026-12-03) |
| `apps/audiomind/src/audiomind/intelligence/**/*.md` (18: READMEs + templates) | MANTENER | Knowledge Core. Detalle menor: `intelligence/README.md:303` cita la ruta vieja `backend/src/...` |
| `docs/README.md` | ACTUALIZAR | la tabla de carpetas lista `DEPLOY_RUNBOOK.md`/`DEMO_*` en runbooks (ya archivados); reflejar D1/D2 |
| `docs/ESTADO_PROYECTO.md` | MANTENER | vigente; solo ajustar el enlace a la 05 si entra D2 |
| `docs/IMPLEMENTATION_PLAN.md` | ACTUALIZAR | fases 0–6 ya entregadas (hay reportes), flujo de ramas `dev` antiguo y menciones del Live Engine; el dueño puede preferir archivarlo (`docs/README.md` lo enlaza 3 veces) |
| `docs/archive/**` (6) | MANTENER | ya archivados |
| `docs/design/landing_page/DESIGN.md`, `code.html`, `screen.png` | MANTENER | fuente de diseño de la landing; sin enlaces (archivable si el dueño da la landing por cerrada) |
| `docs/evidence/DEMO_FEASIBILITY.md`, `DEMO_LOCAL_VALIDATION.md`, `DEMO_RESOURCE_AUDIT.md`, `benchmark_staircase_report.json`, `validate_duration_report.json` | MANTENER | evidencia fechada |
| `docs/evidence/reports/REPORT_FASE_0..6.md` (7) | MANTENER | evidencia de fases |
| `docs/evidence/reports/REPORT_IA_WAVEAI.md` | MANTENER | versión vigente |
| `docs/evidence/reports/REPORT_IA_WAVEAI.old.md` | ARCHIVAR | reemplazado; sin enlaces (D1) |
| `docs/manual/USER_MANUAL.md` | MANTENER | sin términos obsoletos |
| `docs/manual/UX_MAP.md` | ACTUALIZAR | árbol de "septiembre 2026"; `/` = WelcomeGate (hoy es la landing); faltan `/upload`, `/mezclas`, `/admin`, `/login`, `/register` |
| `docs/presentation/propuesta-waveAi.html`, `waveai-logo.jpg` | MANTENER | material comercial |
| `docs/recovery/*.md` (5) | MANTENER | vigentes (R1.21/R1.22) |
| `docs/reference/COMPLIANCE_PHASE1.md`, `DSP_INDUSTRY_REVIEW.md` | MANTENER | referencia DSP |
| `docs/reference/DESIGN.md` | ACTUALIZAR | título "midiMastering"; afirma un watermark `/brand/WaveAI.png` que el código no usa |
| `docs/reference/MOTOR_DSP_MIX_Y_MASTER.md` | ACTUALIZAR | líneas 318–320 (tras B4 y P4) y 57 (SessionCache) |
| `docs/reference/specs/01_vision_unificada.md` | ARCHIVAR | histórico (HumanMidi) (D2) |
| `docs/reference/specs/03_waveai_backend_mastering.md` | MANTENER | spec de backend que cita `AGENTS.md`; detalle: `storage/cache.py` (línea 43) |
| `docs/reference/specs/04_waveai_sistema_diseno.md` | ACTUALIZAR | la lista "legacy sin referencia" (línea 112) y el watermark WaveAI.png (línea 58) |
| `docs/reference/specs/05_live_engine_gestos_a_master.md` | ARCHIVAR | Live Engine/Bridge/Simulator eliminados (D2) |
| `docs/reference/specs/06_roadmap_unificado.md` | ARCHIVAR | histórico (D2) |
| `docs/reference/specs/07_estrategia_equipo_5devs.md` | ARCHIVAR | plan de equipo de hackatón con Live Engine (D2) |
| `docs/reference/specs/08_implementacion_llm.md` | ACTUALIZAR | lectura obligatoria según `AGENTS.md`, pero parcialmente histórica; enlaces a 01/05/07 |
| `docs/reference/specs/README.md` | ACTUALIZAR | índice de hackatón; enlaces a las specs archivadas |
| `docs/reference/specs/project_document_v1_spec.md` | MANTENER | spec vigente de Projects |
| `docs/runbooks/SETUP.md` | MANTENER | ya refleja la retirada del Live Engine |
| `docs/runbooks/DOCKER.md` | ACTUALIZAR | línea 81: "`simulator/Dockerfile` es un huérfano que se puede borrar", pero ya no existe |
| `.dockerignore` (comentario, línea 2) | ACTUALIZAR | menciona `simulator` |

## 8. Peso

**Total rastreado:** 661 archivos, 19,34 MB · **binarios:** 27 archivos, 13,12 MB · `git count-objects`: pack de 152,48 MiB (quitar archivos del árbol **no** reduce el historial; para eso haría falta reescribirlo, fuera de alcance).

### 8.1 Top 30 archivos rastreados
| # | Bytes | Archivo | Uso |
|---|---|---|---|
| 1 | 1 630 629 | apps/studio/src/app/icon.png | favicon (Next file-convention); mismo blob que #2 y #3 |
| 2 | 1 630 629 | apps/studio/src/app/apple-icon.png | apple icon; duplicado (U8) |
| 3 | 1 630 629 | apps/studio/public/brand/mascota-3d.png | **sin referencia** (P12); mismo blob que #1 |
| 4 | 996 899 | apps/studio/public/brand/mascota.png | **sin referencia** (P12) |
| 5 | 961 768 | apps/studio/public/audio/resiliencia-raw.mp3 | A/B de la landing (en uso) |
| 6 | 961 768 | apps/studio/public/audio/resiliencia-mastered.mp3 | A/B de la landing (en uso) |
| 7 | 936 928 | apps/studio/public/brand/WaveAI.png | sin referencia en código; docs dicen que sí (P12) |
| 8 | 735 784 | apps/studio/public/brand/WaveAIsss.PNG | **sin referencia** (P12) |
| 9 | 643 966 | apps/audiomind/uv.lock | lockfile |
| 10 | 505 027 | apps/studio/src/app/icon.jpg | favicon; mismo blob que #11–#13 |
| 11 | 505 027 | apps/studio/src/app/apple-icon.jpg | apple icon |
| 12 | 505 027 | apps/studio/public/brand/brik-icon-ceramic-waveform.jpg | **sin referencia** (P12); duplicado |
| 13 | 505 027 | apps/studio/public/brand/brik-ghost.jpg | en uso (`AgentSidebar.tsx`) |
| 14 | 483 136 | apps/studio/public/brand/brik-icon-cyberglass.jpg | **sin referencia** (P12) |
| 15 | 449 926 | apps/studio/public/images/team/founder_1.jpg | en uso (`landing/data.ts`) |
| 16 | 399 215 | docs/design/landing_page/screen.png | doc de diseño |
| 17 | 297 443 | apps/studio/public/images/team/founder_3.jpg | en uso |
| 18 | 258 482 | apps/studio/public/brand/hero-orb.png | **sin referencia** (P12) |
| 19 | 181 453 | bun.lock | lockfile |
| 20 | 169 751 | apps/studio/public/images/team/founder_2.jpg | en uso |
| 21 | 96 289 | apps/audiomind/src/audiomind/api/mastering.py | código (objetivo móvil) |
| 22 | 90 854 | apps/audiomind/src/audiomind/processing/engine.py | código (B4 quita ~164 líneas) |
| 23 | 76 343 | apps/studio/src/adapters/api/client.ts | código |
| 24 | 73 146 | docs/presentation/waveai-logo.jpg | propuesta HTML; mismo blob que #25 |
| 25 | 73 146 | apps/studio/public/brand/waveai-logo.jpg | imagen de README (fuente del favicon) |
| 26 | 69 150 | docs/design/landing_page/code.html | doc de diseño |
| 27 | 69 129 | apps/studio/src/adapters/api/client.test.ts | test |
| 28 | 67 370 | apps/audiomind/src/audiomind/processing/mix_engine.py | código (objetivo móvil) |
| 29 | 65 966 | apps/audiomind/src/audiomind/processing/agentic_loop.py | código |
| 30 | 63 258 | apps/audiomind/tests/test_agentic_loop.py | test |

### 8.2 Todos los binarios rastreados
| Bytes | Archivo | Estado |
|---|---|---|
| 961 768 | apps/studio/public/audio/resiliencia-mastered.mp3 | en uso |
| 961 768 | apps/studio/public/audio/resiliencia-raw.mp3 | en uso |
| 936 928 | apps/studio/public/brand/WaveAI.png | P12 |
| 6 011 | apps/studio/public/brand/WaveAI.svg | P12 |
| 735 784 | apps/studio/public/brand/WaveAIsss.PNG | P12 (candidato fuerte) |
| 505 027 | apps/studio/public/brand/brik-ghost.jpg | en uso |
| 505 027 | apps/studio/public/brand/brik-icon-ceramic-waveform.jpg | P12 (blob duplicado) |
| 483 136 | apps/studio/public/brand/brik-icon-cyberglass.jpg | P12 |
| 258 482 | apps/studio/public/brand/hero-orb.png | P12 |
| 1 630 629 | apps/studio/public/brand/mascota-3d.png | P12 (blob duplicado) |
| 41 996 | apps/studio/public/brand/mascota-3d.webp | en uso (metadata, login, header, share) |
| 996 899 | apps/studio/public/brand/mascota.png | P12 |
| 73 146 | apps/studio/public/brand/waveai-logo.jpg | README |
| 391 | apps/studio/public/file.svg | B3 |
| 1 035 | apps/studio/public/globe.svg | B3 |
| 1 375 | apps/studio/public/next.svg | B3 |
| 128 | apps/studio/public/vercel.svg | B3 |
| 385 | apps/studio/public/window.svg | B3 |
| 449 926 | apps/studio/public/images/team/founder_1.jpg | en uso |
| 169 751 | apps/studio/public/images/team/founder_2.jpg | en uso |
| 297 443 | apps/studio/public/images/team/founder_3.jpg | en uso |
| 505 027 | apps/studio/src/app/apple-icon.jpg | en uso (U8) |
| 1 630 629 | apps/studio/src/app/apple-icon.png | en uso (U8) |
| 505 027 | apps/studio/src/app/icon.jpg | en uso (U8) |
| 1 630 629 | apps/studio/src/app/icon.png | en uso (U8) |
| 399 215 | docs/design/landing_page/screen.png | doc de diseño |
| 73 146 | docs/presentation/waveai-logo.jpg | presentación |

Ahorro posible en el checkout: B3 ≈ 3 KB (SEGURO). Si el dueño aprueba P12: ≈ 6,2 MB de checkout, ≈ 3,4 MB de blobs únicos (`mascota-3d.png` y `brik-icon-ceramic-waveform.jpg` comparten blob con los iconos, que siguen en uso). No hay audio de test, modelos, PDF ni fuentes rastreados; los WAV de prueba (`mix_out_test.wav`, `apps/audiomind/test_input.wav`) están ignorados por git.

## 9. Notas de método
- Toda candidatura se verificó con `git grep -w <símbolo>` en todos los archivos rastreados, incluidos strings, para cubrir `_lazy_dsp_call("mod","attr")`, `importlib`, `Depends`, claves i18n y rutas en configs. También se revisaron `main.py` (10 `include_router`), `.github/workflows/studio-ci.yml` (lint + build de studio; ruff + `generate_samples.py` + pytest del backend), ambos Dockerfiles y `.dockerignore`, `docker-compose.yml`, `apps/orchestrator/wrangler.jsonc` (imagen `../audiomind/Dockerfile`), los scripts de los `package.json`, `pyproject.toml` (testpaths=`tests`, extras `dev`/`rag`), las migraciones, el Knowledge Core (`intelligence/`) y los fixtures/conftest.
- Claves i18n: los componentes de B1 no usan `t()` (`WelcomeGate` tiene texto fijo) salvo `LandingHeroModal` (`landing.hero.*`, `landing.nav.*`, `landing.benefits.title`), cuyas claves siguen en `es.json`/`en.json`; no se propone borrar claves (puede haber claves dinámicas).
- El CI no corre vitest ni `tsc --noEmit` aparte (`next build` sí tipa) ni e2e. Los lotes de studio deben correr los cuatro checks en local.
- Árbol de trabajo durante la auditoría: otro agente tenía cambios sin commitear (mastering.py, projects.py, config.py, storage.py, project_jobs.py, separate_jobs.py, orchestrator, locales y tests nuevos). Ningún lote SEGURO toca esos archivos.

## 10. Estado de aplicación (Bloque 3A U6)

Solo se aplican los lotes SEGURO, un commit por lote con checks completos. PROBABLE y DUDOSO quedan para el dueño.

| Lote | Estado | Commit | Checks |
|---|---|---|---|
| B1 (módulos Studio sin importadores) | aplicado | `b0b5329` | tsc, lint (54 warnings, 0 errores), vitest 340, next build |
| B2 (exports Studio sin uso) | aplicado | `e93a080` | tsc, lint, vitest 340, next build |
| B3 (iconos de la plantilla create-next-app) | aplicado | `3de222f` | tsc, lint, vitest 340, next build |
| B4 (andamiaje FASE 1–3 de `engine.py`) | aplicado | `e224b64` | pytest 2235 passed, ruff, mypy 37 → 31 |
| B5 (símbolos backend sin uso) | aplicado | `b19b922` | pytest 2235 passed, ruff, mypy 37 |
| B6 (`apps/audiomind/4`, `e2e/helpers/__init__.py`) | aplicado | `485a768` | pytest 2235 passed, ruff, mypy 31 |
| D1 (auditoría raíz y reporte IA viejo → `docs/archive/`) | archivado | `7be1703` | enlaces revisados |
| D2 (specs 01, 05, 06, 07 → `docs/archive/specs/`) | archivado | `697bc6e` | enlaces actualizados en `AGENTS.md`, `docs/README.md`, `ESTADO_PROYECTO.md` y el índice de specs |
| P2 (cola nocturna 6) | aplicado | `d5c0ce3` | tsc, lint, vitest 340, next build |
| P3 (cola nocturna 6) | aplicado | `a1536c3` + `ea669ae` (import sobrante) | tsc, lint 54 warnings, vitest 340, next build |

Resto de PROBABLE: no se aplicó ninguno. P8 tiene una duda de convención (los barrels son la API pública del slice), no solo "sin referencias". P1, P4, P5, P6, P7, P9 a P14 tienen dudas de documentación, tests, dependencias o uso manual. Todos quedan para el dueño, igual que los DUDOSO.

## 11. PROBABLE y DUDOSO restantes (cierre del Bloque 3B)

| Ruta | Duda | Recomendación |
|---|---|---|
| P1 `presentation/components/WelcomeGate.tsx` | ¿Se abandonó el gate de licencia de `/`? | Borrar y corregir `UX_MAP.md`/`README.md` si no hay licencias en el lanzamiento |
| P4 `engine.py:90` `measure_correlation` (stub `0.0`) | Deuda declarada (P17) | Mantener hasta implementarlo; no borrar una deuda documentada |
| P5 `storage/cache.py` (`SessionCache`) | Un test lo importa; `AGENTS.md` lo cita | Borrar junto con la línea de `AGENTS.md` y el import del test, en un commit propio |
| P6 `demo_guard.reset_dsp_count`, `agent.reset_index` | Costuras de test declaradas | Mantener |
| P7 `loudness.LoudnessMeter`, `match_lufs` | Solo tests | Mantener (API DSP probada) |
| P8 Reexports de barrels sin uso | Convención de slices | Mantener |
| P9 `@types/jszip` | Toca dependencias | Quitar en el próximo bloque de dependencias |
| P10 `pydub` | Toca `pyproject`/lock/imagen | Quitar en el próximo bloque de dependencias, con build de imagen |
| P11 Scripts de diagnóstico de `apps/audiomind/scripts/` | Uso manual | Borrar `apply_masters_status_migration.py` y `profile_master_memory.py` (Railway); el resto, mantener |
| P12 Assets de marca sin referencia | URLs públicas (emails/redes) | Revisar plantillas de email de Supabase antes de borrar |
| P13 `agentic_loop.ToolName` | Documenta herramientas | Mantener |
| P14 Scripts `e2e*` de `apps/studio/package.json` | Rutas rotas | Corregir a `../../e2e/...` (no borrar) |
| U1 UI de Projects dormida (`ProjectContext`, `projectDocumentStore`, …) | El Bloque 3B mueve el Studio a proyectos | Decidir en F2–F8: reutilizar lo que encaje y borrar el resto en F8 |
| U2 Contrato `live_params` | Dormido por regla | Mantener |
| U3 `intelligence/schemas` | Knowledge Core | Mantener |
| U4 `agentic_loop.PHASE_GATE` sin uso | Posible bug (contrato no aplicado) | Abrir tarea: aplicarlo o quitarlo del docstring |
| U5 `generate_prebuilt.py` + `prebuilt_dir` | Demo del hackatón, servido por `/process` | Mantener mientras exista el demo |
| U6 `scripts/verify_r2_keys.py` | Runbook archivado | Actualizar para claves con scope y mantener |
| U7 Scripts manuales y probes | Herramientas vivas | Mantener |
| U8 Favicons duplicados (1,6 MB c/u) | Rendimiento | Dejar una sola variante optimizada |
| U9 82 tipos exportados sin uso | Sin impacto | Mantener |
| U10 Funciones usadas solo por tests de bypass | Sostienen "Neutral = bypass" | Mantener |
| U11 Imports transitivos sin declarar | Dependencias | Declarar `botocore` y `starlette`; `dotenv` solo en scripts |
| U12 `__init__.py` del e2e | Inofensivos | Mantener |
