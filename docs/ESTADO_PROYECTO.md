# Estado del proyecto WaveAI / BrikMasterStudio

> **Fecha del relevamiento**: 2026-12-16 · **Base verificada**: `main` = `develop` @ `4eb6eef` (último commit: 2026-12-15 19:23 −05:00).
> **Novedades (14-dic → 15-dic)**: prueba de 30 s de los 8 presets, con "Generar track completo" y descarga firmada desde R2, activa en producción y en develop (`AUDIOMIND_PREVIEW_30S=true`) y visible para usuarios con sesión (`4eb6eef`) · masterizar contra un track de referencia (`e59333f`, `d8bb323`) · `ENGINEER_MIX`, `DELIVERY_QC` y `MASTER_STEREO_GUARD` activos en producción, versión `2996057f` (`b258d6e`) · métricas por etapa en `GET /api/admin/stage-metrics` y playbook de incidentes (`5c026d4`) · el studio sigue usable si la verificación de licencia tarda o falla (`a485f3e`) · contraste WCAG AA (`2fe7a58`) · página de instalación con QR (`d45477f`).
> **Actualización parcial (2026-12-28, sobre `fd16ab5`)**: Next.js 16.5.3 y Vitest 4 (`bun audit`: de 57 avisos a 4, ninguno crítico, todos en herramientas de desarrollo) · Studio vitest 1065 tests en verde · ESLint 0 errores / 39 warnings · los tests del Studio y del orquestador corren en el CI · ver §6.1, §6.2 y §6.2.1. AudioMind: solo tests puntuales; el resto del documento sigue siendo del 2026-12-16.
> **Verificación (2026-12-16, sobre `4eb6eef`)**: AudioMind **3051 passed / 5 failed** (los 5 necesitan el modelo Demucs, que este entorno no pudo descargar, o fallan en numba con Python 3.13; el CI usa 3.12) · ruff 0 errores · Studio vitest **1041 passed / 3 failed** + 1 archivo sin cargar (2 fallos reales en guardas: ver #P25; 1 de entorno) · ESLint 0 errores / 37 warnings · tests puntuales de la prueba de 30 s: backend 144/144, studio 172/172 · e2e no ejecutado
> **Operación de ramas (decisión del owner, 2026-12-08)**: todo cambio nuevo se hace en `develop` (o en una rama corta que se integra a `develop`) y se prueba en el entorno develop. `main` es producción y solo avanza por fast-forward desde `develop`. Detalle en `docs/runbooks/B4_PRODUCTION_LAUNCH_CHECKLIST.md`.
> **Alcance**: este documento resume el estado vivo. Las secciones §3, §4.1, §4.2, §5, §8 y §9 conservan la descripción técnica del relevamiento del 2026-11-06; lo que cambió en diciembre está en §1, §2, §4.1.1, §6, §7 y §9.10.
> **Fuentes**: historial de `main`, `apps/orchestrator/wrangler.jsonc`, runbooks de `docs/runbooks/` y suites ejecutadas el 2026-12-16. No se consultaron los dashboards de Cloudflare, Vercel ni Supabase.

---

## 1. Resumen ejecutivo

| Área | Estado al 2026-12-15 |
|---|---|
| **Producción** | ✅ Studio en `https://www.brikmusic.online` (Vercel) · API AudioMind en el Worker `waveai-orchestrator` + un Container (`max_instances: 1`, `AUDIOMIND_MAX_CONCURRENT_DSP=1`) · R2 para audio · Supabase para auth, datos y jobs · Railway retirado (su rollback se quitó del playbook en `f321068`) |
| **Motor de Mastering (AudioMind)** | ✅ Cadena DSP de 13 etapas · 8 presets · `platform_target` · **master contra referencia** (`reference_match_enabled`, `POST /api/projects/{id}/dsp/reference-file`) · guarda de imagen estéreo (`MASTER_STEREO_GUARD`: correlación del máster a ≤ 0,15 de la entrada) · `DELIVERY_QC` y `ENGINEER_MIX` activos en producción desde el 14-dic · género editable por el usuario para toda la cadena DSP (12-dic) · true peak real mostrado al usuario (12-dic) · subida de hasta 200 MB (12-dic) |
| **Prueba de 30 s** | ✅ Nueva (15-dic). Compara los 8 presets en una ventana de 30 s con A/B sincronizado y volumen igualado · cada prueba es un recorte exacto del máster de la canción completa (`docs/reference/PREVIEW_30S_CONSISTENCIA.md`) · "Generar track completo" reutiliza el render del preset y descarga por URL firmada de R2, con la descarga normal como respaldo · rutas espejo para proyectos (`4eb6eef`) · flag `AUDIOMIND_PREVIEW_30S=true` en producción y develop |
| **Motor de Mezcla (Mix Engine)** | ✅ Pasos 01–08 + Stem Balance + Character Stage · stems de proyecto guardados como assets durables (12-dic) · queda el A/B auditivo con la sesión hip_hop del productor (#P14) |
| **Álbum** | ✅ Nuevo (12–13 dic). Se abre desde la subida · analiza cada track y comparte un género · mezcla los tracks que lo necesitan y masteriza cada uno desde su mezcla · pasos Mix y Master separados · reporte por track y comparación de oído |
| **Acceso y roles** | ✅ Dos roles: `admin` y `user` (`1acfd72`, 10-dic). El admin tiene acceso completo (Brik IA, descargas, gestión de roles). El usuario común sube, analiza, diagnostica, masteriza y escucha; ve Brik IA y las descargas bloqueadas con un aviso · buckets de audio con lectura solo para admin (`20261213120000`) · descargas de la biblioteca firmadas en el backend solo para admin |
| **Brik IA** | 🟡 "Brik IA recomienda, tú apruebas" activo en producción (`BRIK_AI_RECOMMEND=true`) · redacción con LLM apagada (`BRIK_AI_LLM=false`) · la corrida real con credencial LLM sigue sin verificar (#P15) |
| **Mobile** | ✅ PWA instalable (`app/manifest.ts`, 13-dic) · shell móvil con barra inferior, entrega en la barra, player plegable · página `/instalar` con QR en la landing (14-dic) · panel de prueba de 30 s en móvil con objetivos táctiles de 44 px |
| **Studio (UI)** | ✅ Tema claro/oscuro con tokens · contraste WCAG AA en todos los textos (15-dic) · layout ajustado a 1366×768 y tablets (12–13 dic) · correcciones QA-01, 02, 03 y 06 (14-dic) · dictado por voz apagado tras `NEXT_PUBLIC_VOICE_DICTATION` (8-dic) |
| **Observabilidad** | ✅ Nueva (15-dic). Una línea `stage {...}` por etapa (subida, análisis, prueba, precalentamiento, render, descargas) · agregado p50/p95 y errores en `GET /api/admin/stage-metrics` (solo admin, en memoria) · `docs/runbooks/INCIDENTES_PREVIEW_30S.md` |
| **Flujo de proyectos multitenant** | ✅ En uso: en producción `/mezclas` exige sesión y cada subida es un proyecto; prueba de 30 s, precalentamiento y descarga firmada tienen rutas de proyecto |
| **Capa de inteligencia (RAG)** | 🟡 Sin cambios: CLI local; el bucle agéntico no lo consume (#P12) |
| **Deploy** | ✅ Producción del Worker versión `2996057f` (14-dic, flags de calidad) · el flag de la prueba de 30 s se activó el 15-dic (`5b9cab1`, `bf64acd`) · botón de deploy a develop en GitHub Actions (`deploy-develop.yml`, solo develop) · imagen DSP en dos etapas: 3,07 GB → 2,18 GB (`5f4e6a9`) |
| **Suites de verificación** | Studio 1065 tests en verde, ESLint 0 errores / 39 warnings (2026-12-28) · AudioMind 3051 passed / 5 failed por entorno, ruff 0 (2026-12-16) · e2e no ejecutado |

---

## 2. Estado del repositorio (git, verificado 2026-12-16)

### 2.1 Ramas y remotes

| Remote | URL | Rol |
|---|---|---|
| `waveia` | `https://github.com/Masive-porjects/Brik.git` | Canónico: `develop` (trabajo) y `main` (producción) |
| `origin` | `https://github.com/brikpaul569-cmd/BrikMaster2027.git` | Espejo: hoy `main` y `develop` están en `4eb6eef`, igual que `waveia` |

| Rama | Tip | Estado |
|---|---|---|
| `develop` | `4eb6eef` | Rama de trabajo · igual a `main` |
| `main` | `4eb6eef` | Producción · avanza solo por fast-forward desde `develop` |

Hay además ramas `feat/*`, `feature/*`, `chore/*` y `backup/*` en `waveia`. Las únicas con commits que no están en `develop` son respaldos: `backup/principal-wip-20261203` (29 commits, 3-dic) y `backup/stash-0/1/2` (septiembre).

### 2.2 Commits recientes en `main` (más reciente primero)

| Commit | Fecha | Qué trajo |
|---|---|---|
| `4eb6eef` | 15-dic | La prueba de 30 s aparece para usuarios con sesión: rutas espejo `/projects/{id}/preview/…`, `/preview/warm` y `/download-url/wav` con los mismos guardas |
| `bf64acd`, `5b9cab1` | 15-dic | `AUDIOMIND_PREVIEW_30S` = `true` en producción y develop (`wrangler.jsonc`) |
| `c1b0413` | 15-dic | La descarga firmada ya no pisa en R2 la clave de un máster más nuevo; responde 503 y el studio usa la descarga normal |
| `f321068` | 15-dic | Quita el rollback de Railway del playbook; corrige un hook de test de `previewApi.test.ts` |
| `7154944` | 15-dic | El Worker reenvía `AUDIOMIND_PREVIEW_30S` al Container |
| `5c026d4` | 15-dic | Métricas por etapa + `/admin/stage-metrics` + playbook de incidentes de nivel 1 a 5 |
| `a485f3e` | 15-dic | Verificación de licencia con timeout de 8 s y reintentos; solo una licencia inválida confirmada bloquea |
| `05198f6` | 15-dic | "Generar track completo" y `GET /session/{id}/download-url/wav` (URL firmada de R2) |
| `2fe7a58` | 15-dic | Contraste WCAG AA de los tokens de texto, con test que mide cada par |
| `e4d1432`, `d7223ae`, `a97169f` | 15-dic | Panel de la prueba de 30 s: 8 presets, A/B, etapas, errores accionables, móvil |
| `a634f39`, `83940ef`, `08ac893` | 15-dic | Backend de la prueba: recorte exacto, precalentamiento de presets, 409 mientras el track se analiza |
| `b258d6e` | 14-dic | `ENGINEER_MIX`, `DELIVERY_QC` y `MASTER_STEREO_GUARD` activos en producción (versión `2996057f`) |
| `d8bb323`, `e59333f` | 14-dic | Máster contra referencia y guarda de imagen estéreo |
| `d45477f`, `d521d21` | 14-dic | Página de instalación con QR y e2e del shell móvil |
| `890185d` | 14-dic | Correcciones QA-01, QA-02, QA-03 y QA-06 |
| `aee6624` … `01fd9a2` | 13-dic | Shell móvil y PWA instalable |
| `bd98c2d` … `605f197` | 12–13 dic | Módulo Álbum |
| `4e1db25`, `cec4c9c`, `233cc7c` | 13-dic | Descargas de biblioteca firmadas en backend, solo admin; buckets de audio solo admin |
| `1acfd72` | 10-dic | Roles `admin` / `user`; IA y descargas solo para admin |
| `c5a0996` | 8-dic | Brik IA (recomendaciones) activa en producción, redacción LLM apagada |

El historial completo sale con `git log --since=2026-12-01 main` (286 commits del 1 al 15 de diciembre).

---

## 3. Los motores

### 3.1 Motor 1 — Mastering (AudioMind, backend FastAPI)

**Ubicación**: `apps/audiomind/src/audiomind/` · Python 3.12 · FastAPI, librosa, pedalboard, numpy, demucs-onnx. **Dockerfile**: `python:3.12-slim`, `pip install -e .` con `src/` copiada antes, escucha en `${PORT:-8000}` (hay `tests/test_runtime_python_contract.py` que pinnea el contraste CI↔imagen).

**Pipeline del engine** (`processing/engine.py`, ~2.092 líneas):

1. **QC de entrada** (`strict_mode`) → rechaza HTTP 422 si clipping duro o true peak ≥ −0.3 dBTP.
2. **Gain staging** a −6 dBFS.
3. **De-esser dinámico** 3–8 kHz (neutral = bit-exacto).
4. **Match EQ por género** contra `TARGET_BANDS_HZ` [60,150,400,1000,2500,6000,10000,15000].
5. **Cadena de carácter** del preset (shelfs, peaking, exciter, imagen estéreo).
6. **Smart gate**: si la entrada ya cumple objetivos, omite corrección tonal (nunca gatea módulos de firma).
7. **M/S**: side HPF <100 Hz (off por defecto), reverb solo en side (mono-safe).
8. **Colapso mono** <120 Hz al centro.
9. **Soft clipper** 16× (knee erf) → **limiter true-peak 8×** con lookahead.
10. **Dither** TPDF + noise shaping Lipshitz 2º · resample libsoxr VHQ.
11. **Validación final**: LUFS, DR (LRA), correlación/cristal de fase.
12. **Análisis del contrato de métricas**: `band_energies_dbfs()` integra los band-power por Parseval y los reporta en **dBFS reales** (piso −120 dB). La escala del legacy `analyze_band_energies` (FFT-dB dependiente de N) **no se toca**; es la escala interna compartida con `compare_tracks`. `loudness_standard = "ITU-R BS.1770-4"` declara el medidor que el código implementa.

**El contrato de métricas reales (Fases A/B/C, PR #37 mergeado 27-oct)**:

- **A — Contrato retro-compatible**: `AnalysisResult` gana `bands_hz`, `band_energies_db`, `loudness_standard` (opcionales con defaults → payload legacy sigue validando). Endpoint `GET /api/session/{id}/metrics`.
- **B — Brik deja de adivinar**: el contexto de chat lleva un bloque `CONTRATO DE METRICAS` con las mediciones reales; `DIAGNOSIS_SYSTEM_PROMPT` exige `DIAGNOSTICO + RECETA` citando métrica/valor/punto de referencia con cláusula de honestidad numérica.
- **C — Reporte de cambios**: al completar un job de agente se mide before/after con los mismos metros y se publica `ChangeReport` (`ready|no_before|no_after|error`, **never-raise** → `dsp_jobs.result.change_report` + JSON en R2 `reports/` + espejo `SessionData.change_report`).

**Endpoints**: 63 operaciones + `GET /api/jobs/agent/{job_id}/events` (SSE). El Studio usa SSE y cae al GET de estado si el stream falla.

**Infraestructura de jobs y sesiones**:

- `services/job_store.py`: Supabase (`dsp_jobs`) con `probe()` → fallback memoria. Lease+heartbeat; job interrumpido se marca `error`, **no se reanuda**. Migración `20261005180000` añadió `meta`/`lease_expires_at`.
- **Masters durables en R2** (`master_r2_key`, `_persist_master_to_r2()` never-fail, `_resolve_master_file()` con precedencia local→R2).
- **Sesiones duraderas** (`session_backend.py`, default `auto`, write-behind con digest; archivo como fallback; un solo proceso uvicorn).
- **Estabilidad Demucs**: HTDemucs fp16 horneado (~158 MB), separación en proceso hijo (`demucs_worker.py`), tope de threads 4, timeout 1800 s.

**Limpieza y lint**: deuda de **483 errores de ruff (0 en clases F)** pagada a 0 (`9579a65`/`96a46bd`). `ruff check .` = "All checks passed!", gate bloqueante en CI. Quedan stubs dudosos (`measure_correlation → 0.0`) como deuda menor.

### 3.2 Motor 2 — Mix Engine (mezcla IA+DSP)

- **Pasos 01–08 TDD** + **Stem Balance T1–T7** (faders ±6 dB, auto-balance por género OFF por default, E2E de neutralidad) + **Character Stage** (`commercial_alt_pop`: slapback vocal, wow/flutter+chorus en `other`, saturación paralela en bass, hiss/crackle con compensación sample-level, HF-droop; solo render principal).
- **P4 Recipe Handshake**: `texture_recipe` v2 en `MixMetadata` con deltas medidos. Mastering lee la receta y adapta (match EQ ±2 dB, de-esser skip, LUFS compensation). **Invariante de neutralidad**: sin receta → master byte-idéntico a baseline (SHA-256 pinneado cross-commit).
- **P5 wiring**: `character`/`character_seed` en `POST /jobs/mix`, `MixJobOptions`, `MixPlan.character` desde `mix_intent` (proyectos).
- **Pipeline por stem**: split Demucs (4 stems) → pan → EQ → comp → dimensión → bus → comp de bus → QC informativo (nunca bloquean) → 5 versiones → modo creativo. Neutral = routing exacto; Demucs es lossy (aceptado).
- Pendientes congelados: A/B auditivo con el WAV hip_hop del productor; `build_mix()` re-separa desde el original (#P11).

### 3.3 Flujo de proyectos multitenant ("Moises") — en uso en producción

> **Actualización 2026-12-16**: en producción `/mezclas` exige sesión, así que cada subida es un proyecto. La prueba de 30 s, el precalentamiento y la descarga firmada tienen rutas de proyecto (`4eb6eef`), y los stems de proyecto se guardan como assets durables (`bc2c0ee`). Las notas de abajo sobre "UI dormida" son del 2026-11-06.

- **15 rutas** en `api/projects.py` (CRUD, assets presign/patch/list/download, `project_states`, documento V1 con OCC, jobs de proyecto mix/master/separate).
- **Auth/RLS**: `get_user_context` (Supabase JWT) → cliente scoped al token → RLS `auth.uid() = user_id`; en dev `DEV_USER_ID`.
- **4 tablas** (`projects`, `audio_assets`, `project_states`, `project_documents`) — **su carga en producción sigue sin verificar**.
- **R2-native**: presign PUT 900 s / GET 3600 s; subida del original en `/upload` → `r2:`.
- **UI dormida**: `features/projects/` sin consumidores externos. Follow-ups: `deleteTrack` no borra el objeto R2 (huérfanos), `getOriginalSignedUrl` ignora `expiresInSeconds`.
- Servicios: `compile_project.py`, `project_jobs.py`, `separate_jobs.py` (idempotente por `media_hash`). Spec: `docs/reference/specs/project_document_v1_spec.md`.

### 3.4 Capa de inteligencia: RAG local (sin cambios; backlog de prod aprobado)

- `intelligence/rag/` (13 módulos): OCR de PDF locales, chunking por capítulo, recuperación híbrida BM25+vector RRF, embeddings vía Ollama.
- `POST /api/agent/rag/search` (solo lectura; degrada a BM25 declarado en `mode_used`). En contenedor: 503 sin índice, degrada, no tumba el boot.
- El bucle agéntico **no lo consume todavía**. **Backlog aprobado (27-oct)**: mover el RAG de producción a la **Opción A (R2)**.

---

## 4. Studio — frontend y aplicaciones acompañantes

### 4.1 Studio (Next.js 16 + React 19 + TS + Tailwind 4)

**Rutas**: `/` (landing), `/mezclas`, `/upload`, `/lab`, `/login`, `/register`, `/admin`, `/voz`, `/voz/chat`, `/voz/speak`, `/voz/escuchar`, `/auth/callback`, `robots.txt`, `sitemap.xml`.

**Tabs de `/mezclas` (8)**: `Mezcla de Audio` · `Masterizar Audio` · `Splitter` · `Beats` · `Análisis` · `Estéreo` · `Álbum` · `Brik` (Productor IA).

**Tema claro/oscuro**: `data-theme` + clase `dark` + `colorScheme` en `<html>`, centralizado en `applyThemeToDocument()` (`ThemeToggle.tsx`). `FORCE_DARK_THEME = false`. El init-script de `layout.tsx` lee `waveai-theme` de `localStorage` sin borrarlo; no hay hardcodeos de `bg-[#0b0b0c]`/`text-[#f4f4f2]` fuera del tema. Light define overrides de `--color-primary/secondary/tertiary` y `--preset-ink-strength` 45 %.

**Novedad del ciclo**: `AgentPanel` y `client.ts` consumen `POST /api/agent/chat` (contrato HTTP de Brik pinneado por `96a46bd`). La consulta va por sesión y el widget renderiza diagnóstico, herramientas ejecutadas y métricas.

**UI de ChangeReport (Fase C)**: `AgentPanel` renderiza el bloque before/after junto con diagnóstico, herramientas, métricas y audio. La corrida de producción con credencial LLM real sigue pendiente.

- **Mix UI**: `MixPanel` + `MixWaveformAB` + `MixStatusStream`, labels críticos en `useTranslation()` y acción `Masterizar` post-mezcla.
- **Jobs del Productor**: SSE con polling GET de respaldo; mastering/mix mantienen sus pollers con backoff (`useProcessingProgress` y `useMasteringJob`).
- **Voz**: TTS ElevenLabs opcional (tope 400 chars, `204` → `speechSynthesis`), `useVoiceInput`, `lib/voice/decodeAgentText`.
- **i18n**: `useTranslation()` con `es.json`/`en.json` — **806 claves hoja en cada locale, paridad exacta**.
- **Estado**: React Context gobierna Auth/I18n/Mastering; Zustand acotado al chat de Brik por sesión y estado transitorio de stems.
- **Tests (6-nov)**: suite vitest 191 pasan / 3 fallan por el mock preexistente de `logTrackEvent.test.ts` (`insert` vs `.upsert()`); build exit 0; eslint 0 errores / 41 warnings. En CI, lint y build son gates bloqueantes.

**Arquitectura**: `app/` rutas · `adapters/` (api/audio) · `features/` (mastering, projects, tracks, upload, auth, admin, remastering-history) · `application/hooks/` · `presentation/components/` · `shared/` · `lib/` · `i18n/`. Motion con framer-motion/GSAP; audio cliente con `tone` y `wavesurfer.js`.

### 4.1.1 Mobile y responsive (PWA instalable desde el 13-dic)

- **PWA**: `app/manifest.ts` (con `manifest.test.ts`) hace instalable el studio (`aee6624`). La landing tiene la página `/instalar` con un QR (`d45477f`).
- **Shell móvil** tras su propio flag y hook de contexto (`01fd9a2`): barra inferior en vez del dock, entrega dentro de la barra, botones de flujo apilados, player plegable y tooltips de hover solo en escritorio. Se pulió tras la primera prueba en un teléfono (`be51411`).
- **Prueba de 30 s en móvil**: el panel se muestra con las mismas condiciones que en escritorio, con objetivos táctiles de 44 px (`e4d1432`).
- **Layout**: sin desbordes en tablets y teléfonos en studio, subida y biblioteca (`d9f17ba`); paneles que entran en 1366×768 al 100 % (`d9a962d`).
- **e2e**: `e2e/tests/mobile.spec.ts` cubre el shell móvil y la página de instalación (`d521d21`).

### 4.2 Landing page — en producción (Vercel)

19 componentes `.tsx` en `presentation/components/landing/` (`LandingScreen`, `LandingHeader`, `LandingHero`, `LandingBrikIA`, `LandingPresets`, `LandingABPlayer`, `LandingNavigation`, `LandingPricing`, `LandingFAQ`, `LandingFooter`, `LandingFounders`, `DynamicsDiagram`, `Reveal`, etc.). `page.tsx` con JSON-LD `FAQPage` desde `es.json` y `alternates.canonical`. `LandingABPlayer` con tono sintético (saw 110 Hz + sub 55 Hz → lowpass Q 0.7, anti-zipper con `setTargetAtTime`) y waveform Canvas de 96 barras. Fonts self-hosted (Syne, Plus Jakarta Sans, JetBrains Mono, Instrument Serif). GSAP con `useHeroGSAP`/`useTaglineReveal` y gates por viewport. **3 decisiones de producto abiertas**: `--font-sans` sin mapear en el hero, controles 27–36 px, precios placeholder (#P3).

### 4.3 apps/agent (`@midimastering/agent`)

Traduce lenguaje natural → `IntentProfile` (Gemini + Zod), no toca audio. `vocal_focus` re-alineado con el schema. Sigue pendiente la llamada real con credenciales.

---

## 5. Componentes removidos / documentación desactualizada

| Componente | Estado real |
|---|---|
| **Live Engine** | ❌ Removido (`ba3b4a6`, 27-Sep). Sobrevive solo `packages/contracts/live_params.schema.json` como **contrato dormido** + `liveParams.gen.ts`; `safeCloseAudioContext` en `lib/audioContext.ts`. **No regenerar ni consumir el contrato** sin reactivación explícita |
| **`apps/bridge`** (MIDI→WS) | ❌ No existe |
| **`simulator`** | ❌ No existe |
| **HumanMidi / gestos** | ❌ Removido |
| **Convex** | ❌ Repo + CI limpios (`3d9f8ae`); el login de Studio vive en Supabase (`middleware.ts` → `updateSession`), no en Convex |
| **Vocal chain / paneles educativos** | ❌ Removidos (28-Sep); los tabs ya no existen |

> **Deuda de documentación vigente**:
> 1. `docs/README.md` (índice central) **no menciona** la landing, ni el flujo de proyectos, ni R2, ni el orquestador Cloudflare (#P20).
> 2. `docs/reference/specs/` — `01`, `06` y `07` siguen describiendo el Live Engine y HumanMidi; contradicen "dos motores + flujo de proyectos + orquestador" (#P20).
> 3. `AGENTS.md` (raíz) dice "sesiones del backend en memoria (dict + SessionCache)" — **ya no es verdad** (sesiones durables en Postgres, §3.1), y no menciona el job de backend en CI ni `apps/orchestrator` (#P20).
> 4. *(R1.22g: los runbooks de Railway se movieron a `docs/archive/railway/` y se borraron los `railway.json`/`nixpacks.json`.)* `apps/orchestrator/README.md` y varios comentarios de `apps/audiomind/Dockerfile`/scripts aún describen Railway o el spike como estado operativo; hoy son referencias legacy (#P20).

---

## 6. Entorno, CI/CD y verificación

### 6.1 CI (`.github/workflows/studio-ci.yml`) — dos jobs bloqueantes

| Job | Qué hace |
|---|---|
| `build` (Studio) | Checkout → Node 22 → bun install `--frozen-lockfile` → `bun run lint` → `bun run build` → `tsc --noEmit` → `bun run test` (vitest); todos bloqueantes |
| `backend` | Checkout → **Python 3.12** (pinnea `test_runtime_python_contract.py`) → deps de sistema **apt con `--no-install-recommends` + retries + timeout 15 min + cache de `.debs`** → `pip install -e ".[dev]"` → **`ruff check .` bloqueante** → `python scripts/generate_samples.py` → `pytest tests/ -q` con env de demo |
| `orchestrator` | Checkout → Node 24 → bun install `--frozen-lockfile` → typecheck → tests del límite de peticiones |

Triggers: PRs y push a `develop`/`main` con cambios en `apps/studio/**`, `apps/audiomind/**`, `apps/orchestrator/**`, `apps/agent/**`, `pyproject.toml`, `requirements*.txt`, `package.json`, `bun.lock` o el propio workflow; además `workflow_dispatch`. **Sin gate de e2e ni job de deploy de Cloudflare**: un cambio en `apps/orchestrator/**` no publica el contenedor.

### 6.2 Deploy actual

- **Studio (frontend)**: Vercel, dominio `https://www.brikmusic.online`.
- **Backend (AudioMind)**: Worker `waveai-orchestrator` → Container `DSPContainer` (standard-4: 4 vCPU / 12 GiB / 20 GB), **una sola instancia** (`max_instances: 1`) porque las sesiones y su fencing viven en el proceso. Último despliegue registrado en git: versión `2996057f` (14-dic, `b258d6e`). Develop usa `waveai-orchestrator-develop`.
- **Variables de producción** (`apps/orchestrator/wrangler.jsonc`, al 15-dic): `AUDIOMIND_PRERENDER_MODE=on_demand`, `AUDIOMIND_MAX_CONCURRENT_DSP=1`, `AUDIOMIND_MAX_FILE_SIZE_MB=200`, `AUDIOMIND_SESSION_TTL_MINUTES=0` (janitor apagado), `AUDIOMIND_PREVIEW_30S=true`, `AUDIOMIND_ENVIRONMENT=production`, `BRIK_AI_RECOMMEND=true`, `BRIK_AI_LLM=false`, `ENGINEER_MIX=true`, `DELIVERY_QC=true`, `MASTER_STEREO_GUARD=true`.
- **Deploy a develop**: botón `workflow_dispatch` en `.github/workflows/deploy-develop.yml` (fijado a `--env develop`, sin camino a producción). Producción: `npm run deploy:prod` desde `apps/orchestrator`.
- **Imagen DSP**: build en dos etapas, sin compiladores, tests de paquete ni uv: 3,07 GB → 2,18 GB (`5f4e6a9`).
- **Audio**: R2 (`brikmaster-outputs` en producción, `brikmaster-develop` en develop). **Auth, datos, jobs y sesiones**: Supabase.
- **Railway**: retirado. El rollback es volver a desplegar en Cloudflare el último commit bueno (`f321068`).
- **Verificado el 2026-12-28**: Vercel Production sirve `fd16ab5` y la API de producción expone `/preview/render`, la ruta que agregó `a97d89b` (último commit de backend).
- **Develop caído (2026-12-28)**: `waveai-orchestrator-develop` responde 500 porque el contenedor no arranca. Causa probable: su proyecto Supabase no resuelve en DNS (pausado o borrado); ver #P28.

### 6.2.1 Protecciones de la API y la web

- **Límite de peticiones** (`apps/orchestrator/src/rateLimit.ts`): por IP y minuto, 900 en total y 60 en las rutas que suben audio o inician DSP/LLM. Responde 429 con `Retry-After`. Cloudflare cuenta por ubicación y de forma aproximada.
- **Docs de la API**: `/docs`, `/redoc` y `/openapi.json` responden 404 cuando `AUDIOMIND_ENVIRONMENT=production`.
- **Cabeceras de la web** (`apps/studio/next.config.ts`): CSP con `frame-ancestors`, `object-src` y `base-uri`, `X-Frame-Options`, `nosniff`, `Referrer-Policy` y `Permissions-Policy`. La CSP no restringe scripts: Next.js emite scripts inline y exigiría nonces por petición.

Rigen en producción desde el siguiente despliegue de cada pieza.

### 6.3 e2e (Playwright)

5 specs en `e2e/tests/`: `brik`, `demo_flow`, `desktop-shell`, `library` y `mobile`. El servidor del studio arranca con `bun run dev` (`497d759`). **El CI no corre e2e**, y no se ejecutaron en este relevamiento.

### 6.4 Orquestador Cloudflare Containers — Fase 1 desplegada

| Archivo | Rol |
|---|---|
| `apps/orchestrator/src/index.ts` | Worker `waveai-orchestrator`: `/__diag` (worker-only) + todo lo demás **passthrough** al container `dsp.internal` |
| `apps/orchestrator/src/container.ts` | `DSPContainer` keyed `dsp-smoke` (standard-4: 4 vCPU / 12 GiB / 20 GB) |
| `apps/orchestrator/wrangler.jsonc` | Build del Dockerfile de audiomind al managed registry de CF, migration `new_sqlite_classes` |

**Roadmap**: ① Worker + container — desplegado; ② subida/descarga directa browser↔R2 — parcialmente pendiente; ③ Cloudflare Queues y una instancia por job — pendiente; ④ Studio en Workers vía OpenNext — pendiente.

---

## 7. Pendientes y decisiones del usuario

Revisado el 2026-12-16. Se quitaron los pendientes que diciembre ya cerró (sincronizar `develop`, publicar el código de noviembre en Cloudflare, espejo `origin` atrasado). Los que siguen sin evidencia de cierre en git se mantienen con su número.

| # | Pendiente | Dónde | Tipo |
|---|---|---|---|
| **P2** | Probar la prueba de 30 s con una cuenta de usuario real (el despliegue ya se confirmó el 2026-12-28) | Studio | Verificación del owner |
| **P3** | Landing: `--font-sans` sin mapear en el hero, controles de 27–36 px, precios placeholder | Landing | Decisión del owner |
| **P5** | Migraciones de `supabase/pending-migrations/` que van **después** del deploy (`20261204130000`, `20261204130200`, `20261204140100`) · decisión sobre la política INSERT de `profiles` con `role = 'user'` | Supabase | Acción del owner |
| **P7** | Sin Alembic: migraciones a mano | Backend | Deuda técnica |
| **P8** | Rotar el token R2 que estuvo en `.env` locales y la service role de Supabase si estuvo expuesta; quitar `SUPABASE_SERVICE_ROLE_KEY` de Vercel Production (decisión del 5-dic) | Seguridad | Acción del owner |
| **P9** | Backups de Supabase: decidir plan (Free sin backups, Pro con diarios) y hacer `supabase db dump` antes de cada salida | Datos | Decisión del owner |
| **P11** | `build_mix()` re-separa desde el original en cada corrida · huérfanos en R2 | Backend | Deuda técnica |
| **P12** | RAG de producción "Opción A" (R2) · el bucle agéntico no consume el RAG | Backend | Backlog aprobado |
| **P13** | Janitor de sesiones apagado (`AUDIOMIND_SESSION_TTL_MINUTES=0`) hasta validar el fencing en develop | Backend/Deploy | Trabajo pendiente |
| **P14** | A/B auditivo del Mix con la sesión hip_hop del productor | Mix Engine | Prueba del owner |
| **P15** | Activar `BRIK_AI_LLM` requiere una corrida real con credencial LLM (`GEMINI_API_KEY` propia de producción, con límite de gasto) | Brik IA | Decisión del owner |
| **P17** | Stubs dudosos (`measure_correlation → 0.0`) · `DJ_LIMIT_WORKERS` ignorado por `reset_gate()` | Backend | Deuda técnica |
| **P20** | Higiene de docs: `docs/README.md`, `AGENTS.md` y specs `01`, `06`, `07` siguen describiendo piezas retiradas | Docs | Trabajo pendiente |
| **P26** | Varios commits del 15-dic declaran "Tests were written but not run yet". Sus tests puntuales pasan (144 backend, 172 studio), pero falta la "pasada final" de verificación de la prueba de 30 s que esos commits anuncian | Studio/Backend | Trabajo pendiente |
| **P27** | Métricas por etapa y sesiones viven en memoria: un reinicio del Container las borra (ver `INCIDENTES_PREVIEW_30S.md`) | Backend | Limitación conocida |
| **P28** | Entorno develop caído: reactivar o recrear el proyecto Supabase develop y volver a desplegar | Supabase/Deploy | Acción del owner |
| **P29** | Los repositorios `waveia` y `origin` son públicos: confirmar si es intencional | GitHub | Decisión del owner |

---

## 8. Documentación: dónde está todo

**Canónica** (`docs/reference/`, `docs/runbooks/`, `docs/manual/`, `docs/evidence/`): índice central `docs/README.md` (**stale — ver #P20**) · specs de implementación (`08_implementacion_llm.md` prompt exacto de implementación) · `COMPLIANCE_PHASE1.md` · `DSP_INDUSTRY_REVIEW.md` · `DESIGN` · SETUP/DOCKER/DEPLOY · `project_document_v1_spec.md`.

**Histórica** (`docs/archive/`): integración, workplan, plan original. `archive/specs/05_live_engine_gestos_a_master.md` es **histórico** del engine removido; `INTEGRATION_REPORT.md` archivado.

**Local-only (excluida de git)**:

- `docs/proposals/` — 4 PDF de libros de mezcla (materia prima del RAG) + propuestas.
- `docs/postmortems/` — `inc-2026-04-22-checkout-5xx.md`.
- `odd/` — documentos de tareas excluidos de Git.
- `.atl/` — skill registry local.

**Memoria Engram** (`brikmaster2027`): topología de ramas y entrega del PR #37 registradas.

---

## 9. 🧭 Cómo funciona el sistema (de extremo a extremo)

> Esta sección es la guía arquitectónica del producto: qué pasa cuando algo entra, qué lo procesa y qué queda persistido. Los estados de cada pieza están en §1–§6; acá está el **funcionamiento**.

### 9.1 Topología general

```text
┌─ Browser (Studio / landing) ────────────────────────────────────────────────┐
│ Next.js 16 + React 19 (Vercel)                                             │
│  Contexts (I18n/Auth/Mastering) · SSE/poll fallback · Web Audio (leer)      │
└──────┬──────────────────┬───────────────────────────┬──────────────────────┘
       │ HTTP REST        │ Supabase JS (auth)        │ (futuro: R2 presign directo)
       ▼                  ▼                           ▼
┌─ Cloudflare Worker: waveai-orchestrator ────────────────────────────────────┐
│ /__diag en Worker · /api/* passthrough al DSPContainer                       │
└───────────────────────────────────────┬───────────────────────────────────┘
                                        ▼
┌─ DSPContainer: AudioMind FastAPI (Python 3.12, uvicorn 1 worker, port 8000) ┐
│ mastering · Mix Engine · agentic_loop · RAG · boto3→R2 · Supabase→Postgres │
└───────────────┬───────────────────┬──────────────────────────┬────────────┘
                ▼                   ▼                          ▼
           Cloudflare R2      Supabase Postgres           LLM externo
          (originales, mix,    (sessions, dsp_jobs,       (transporte model-
          masters, reports)    projects y metadata)       agnostic)
```

El browser llama al Worker vía `NEXT_PUBLIC_API_URL`. El Worker enruta el API al container `dsp-smoke`; el browser todavía no sube audio directamente a R2 y el orquestador no usa Queues ni una instancia por job.

### 9.2 Vida de una sesión de mastering (el flujo canónico)

1. **Subida** — `POST /api/upload` (multipart): valida tamaño/max, guarda el WAV en disco local y devuelve `SessionData` (el contrato central, pydantic, config `extra="ignore"` + persistencia auto de espejos como `change_report`). La sesión vive en un **dict en proceso** (fuente de lectura) con *write-behind*: digest por sesión hacia Postgres (backend `auto`: Supabase → archivo como fallback). Invariante documentada: **un solo proceso uvicorn** — el backend no soporta múltiples workers contra el mismo store.
2. **Análisis** — `analyze_audio` (librosa) produce `AnalysisResult`: LUFS integrado, crest, género, y con el contrato de métricas (Fase A) las **bandas en dBFS reales** (`band_energies_dbfs` por Parseval, piso −120) + `bands_hz` + `loudness_standard="ITU-R BS.1770-4"`. Todo eso queda en la sesión y es visible por `GET /api/session/{id}/metrics`.
3. **Elección de preset** — presets del catálogo (o prerender por preset, que pre-computa el master de una variante), con `platform_target` (spotify/apple_music/youtube/tidal/custom: floors UI + recorte de true peak del limiter).
4. **Proceso** — `POST /api/session/{id}/process` ejecuta el **engine** (§3.1, 12 pasos: QC 422 → gain staging → de-esser → match EQ → carácter → smart gate → M/S → mono <120 Hz → soft clip + limiter TP 8× → dither/resample → validación LUFS/DR/fase). Neutral (todo a defaults) = **bypass bit-exacto**. El master resultante se **persiste a R2** fuera del event loop (nunca falla la request) y la sesión guarda `master_r2_key`.
5. **Descarga** — `GET /api/session/{id}/download/{format}` resuelve el archivo con precedencia **local → R2** (`_resolve_master_file`, 4 consumidores centralizados); objeto ausente → 404 nombrando la clave, jamás un fallback silencioso al original.
6. **Detalle de UI** — el Studio consulta progreso de sesión con backoff. Los jobs del Productor IA tienen SSE `GET /api/jobs/agent/{id}/events` con fallback al GET de estado; el runtime Cloudflare debe recibir el código `b462cf6` en adelante para que ese endpoint exista en producción.

**Cadena de referencia externa** (opcional): subir *reference track* y `compare-reference` compara tu master contra ella en la escala FFT-dB interna (`compare_tracks`); es otra cosa que el `ChangeReport` del agente, que mide before/after en dBFS de contrato.

### 9.3 Los dos modelos de trabajo: sync y async

| Modelo | Rutas | Cómo corre |
|---|---|---|
| **Sync (en request)** | `POST /api/session/{id}/process`, `POST /api/session/{id}/mix` | DSP en el ciclo de la request; el pool `DSP_THREAD_POOL` y `max_concurrent_dsp` protegen el container AudioMind |
| **Async (jobs)** | `POST /api/jobs/mix/{id}`, `POST /api/jobs/agent/{session_id}`, jobs de proyecto (`/projects/{id}/jobs/mix|master`) | Registro en `dsp_jobs` (Supabase si está configurado y la tabla pasa probe; si no, memoria), `BackgroundTasks` en proceso, **lease + heartbeat**. Estados reales: `processing → completed | error`; job interrumpido se marca error y **no se reanuda**. El Productor IA puede seguirse por SSE; el resto conserva su mecanismo de estado/polling. |

### 9.4 Brik: cómo piensa el agente (Fases A/B/C en acción)

`processing/agentic_loop.py` corre un bucle de **4 fases** con transporte **model-agnostic** (sólo pide *messages + tools* al proveedor):

| Fase | Qué hace | Herramientas típicas |
|---|---|---|
| 1 — Diagnóstico | Recorre el audio | `analyze_original_audio` |
| 2 — Separación | Demucs para despegar stems | `trigger_stem_separation` |
| 3 — Mezcla/ajuste | Renderiza el mix, ajusta parámetros por stem | `render_mix`, `analyze_mix_bus`, `adjust_stem_parameters`, `search_knowledge` |
| 4 — Entrega | Manda el resultado a masterización | `send_to_master` |

- **Contexto honesto (Fase B)**: el snapshot de sesión se serializa con un bloque `CONTRATO DE METRICAS` (mediciones reales en dBFS/LUFS del medidor declarado), y el system prompt de diagnóstico exige **DIAGNÓSTICO + RECETA** citando métrica/valor/referencia con cláusula de honestidad numérica.
- Si el trabajo es pesado, `should_escalate_to_job` manda la operación a un **job async**. `GET /api/jobs/agent/{id}/events` transmite snapshots durables; al terminar Demucs publica los cuatro `stem_names` y la UI los muestra mientras continúan mezcla/master. SSE solo transporta estado/nombres, no audio; si el stream termina antes de un estado terminal, `AgentPanel` vuelve al GET de estado.
- **Al completar (Fase C)**: hook de job completado → `ChangeReport` **before/after con los mismos metros en ambos lados** (nunca raise: `ready|no_before|no_after|error`) → `dsp_jobs.result.change_report` + JSON en R2 `reports/` + espejo en la sesión. `AgentPanel` lo renderiza; la corrida real con LLM permanece pendiente (#P15).

### 9.5 RAG (libro de mezcla como memoria) — cómo trabaja

Ingesta (CLI): OCR de los PDF de `docs/proposals/` → limpieza → chunking por capítulo → embeddings (Ollama local) → índice. Consulta: `POST /api/agent/rag/search` recibe la query, recupera **BM25 + vector fusionados por RRF** (o degrada a BM25 si no hay índice, declarando `mode_used`), y responde passages + fuentes. En contenedor sin índice: **503 honesto**, no tumba el boot (import perezoso + rutas acotadas). El bucle tiene la herramienta `search_knowledge` cableada pero todavía no se le pasa `RAGQuery` desde la API (#P12: producción "Opción A" sobre R2).

### 9.6 Mix Engine — cómo se mezcla

`build_mix()` comando por corrida: separa **Demucs (4 stems)** del original → por stem: pan por rol → EQ mágico → compresor → dimensión (sends) → suma al bus → compresor de bus → **QC informativo** (mono/fase, sibilancia 4–7 kHz, muddy/honky: reportan, nunca bloquean) → **render de 5 versiones** (principal 0 dB, vocal ±0.75, instrumental, TV mix) → **modo creativo** (espacio continuo 0..1, semilla reproducible, rejection sampling contra QC). El progreso real se reporta por **callback de etapas** (`pct`, `stage` — un callback jamás rompe el DSP; la UI no lo consume a stage todavía, #P7). Con `character` conocido (P4), el handshake `texture_recipe` v2 lleva **deltas medidos** que el mastering atasca al adaptar su propia cadena (la invariante: sin receta → byte-idéntico).

### 9.7 Frontend: cómo está construido y cómo razona

**Capas** (regla del repo: componentes limpios, sin barrels de compatibilidad):

| Capa | Cómo funciona |
|---|---|
| `app/` (App Router) | Rutas/servicios de Next: `page.tsx` = landing (JSON-LD, canonical, `viewport` con safe-areas), `mezclas/` el estudio, `/voz/*` chat/TTS, `/auth/callback` |
| `adapters/` | La única capa que habla HTTP y Web Audio pesado: `api/client.ts` (todos los endpoints + `submitAgentChat`, `presignAsset`…), `audio/AudioProcessor.ts` y `engine.ts` |
| `features/` | 7 módulos con su estado (mastering, projects, tracks, upload, auth, admin, remastering-history). En mastering vive `AgentPanel` (UI del Productor IA) |
| `application/hooks/` | Lógica de app: `useAudioProcessor` (preview/estado local), `useStereoField` (análisis Web Audio de **sólo lectura**), backoff de polls |
| `presentation/components/` | Componentes de UI: dock/tiles de etapas, player, waveforms, mix, chat, landing (19 archivos), mobile |
| `shared/` + `lib/` | `useIsMobile` (768 px), motion (framer-motion + GSAP), `audioContext.ts`, Supabase client, i18n (`useTranslation()`; es/en 806/806 claves) |

**Reglas y estado**: (a) Web Audio usa `setTargetAtTime(value, ctx.currentTime, 0.02)` para cambios de parámetros; (b) `useTranslation()` con locale ES/EN; (c) SSR y primer paint conservan el flash de breakpoint ya conocido; (d) Context sigue gobernando Auth/I18n/Mastering, pero Zustand ahora persiste el chat de Brik por sesión y mantiene el estado transitorio de stems; no es el store global de toda la aplicación. `/mezclas` y `/voz` limitan su shell a `100dvh`; la landing conserva scroll normal.

**El flujo del Studio en el ciclo de una masterización**: `/upload` (DropZone) → `useMasteringWorkflow` decide storage (flujo proyecto: presign R2; sesión simple: `POST /api/upload`) → workspace responsive (`ModuleDock` + `PaintedModule`) → presets por género → **Masterizar Audio** (progreso con backoff) → reporte y descargas. Si el usuario escribe en Productor IA, `AgentPanel` encola el job y sigue SSE con GET de respaldo; después de Demucs muestra los cuatro stems antes de que finalicen mix/master. El historial de mensajes de Brik persiste por sesión en localStorage; el estado de stems del job no se persiste. `MixPanel` incluye labels y tooltips críticos en ES/EN y conserva `Masterizar` para navegar al máster.

### 9.8 Auth y multi-usuario

- **Studio**: Supabase Auth (`middleware.ts` → `updateSession`, `features/auth/`, `/auth/callback` intercambia código y filtra `next` a rutas relativas). `getURL()` toma `NEXT_PUBLIC_SITE_URL` primero y soporta dominio de producción; la configuración efectiva de Vercel y el allowlist de URL en Supabase no se verificaron en este corte (#P23). El layout monta `AuthProvider`.
- **Backend**: `get_user_context` valida `Authorization: Bearer` (JWT de Supabase) y usa un cliente **scoped al token** → **RLS** (`auth.uid() = user_id`) aplica en Postgres para `sessions`, `projects`, `audio_assets`, `project_documents`. En dev/tests existe `DEV_USER_ID` como identidad de fallback. Los endpoints de sesión anónima (`/api/session/*`) siguen existiendo para el flujo demo.
- **Espera**: audiomind jobs y artifacts no se "firman" por usuario — la protección real de propiedad la dan RLS en las tablas (`sessions` es del usuario que creó) y las claves R2. Es una decisión documentada, parece una brecha en la primera vista: lo cubre `project_document_v1_spec.md`.

### 9.9 Almacenamiento: qué queda dónde

| Data | Dónde | Cómo |
|---|---|---|
| WAV originales, mix, masters | **R2** (`uploads/`, `outputs/`, claves `{sid}_{preset}_mastered…`) | Desde el backend con boto3 (S3-API de R2); la sesión siempre guarda **claves, nunca URLs prefirmadas** (PUT 900 s / GET 3600 s caducan) |
| JSON de `ChangeReport` | R2 `reports/` | Fase C; el job en Postgres guarda igual el espejo — si R2 falla, degrada a no-fail |
| Estado de sesión | Supabase `sessions` (write-behind con digest; archivo como fallback) | Un solo proceso; restore al arranque |
| Jobs | Supabase `dsp_jobs` (+`meta`/`lease_expires_at`; `result` jsonb guarda `change_report`) | Lease+heartbeat |
| Documento de proyecto V1 (OCC) + assets + project_states | `project_documents` / `audio_assets` / `project_states` / `projects` | RLS por usuario |
| Índice RAG / Ollama / libros PDF | **local-only (`docs/proposals/` excluido de git)** | Backlog: mover a R2 |

### 9.10 Deploy y ciclo de release actual

- **Flujo de ramas (decisión del owner, 2026-12-08)**: todo cambio nuevo va a `develop` (o a una rama corta que se integra a `develop`) y se prueba en develop (Worker `waveai-orchestrator-develop`, Supabase develop, preview de Vercel). `main` es producción y avanza solo por fast-forward: `git push waveia develop:main`.
- **Orden de salida**: Worker y Container de producción primero (`npm run deploy:prod` desde `apps/orchestrator`), Studio después. El backend y el Studio salen del mismo commit. Detalle en `docs/runbooks/B4_PRODUCTION_LAUNCH_CHECKLIST.md`.
- **CI**: `studio-ci.yml` corre lint + build del Studio y ruff + pytest del backend; no corre e2e. `deploy-develop.yml` despliega develop con un botón; no hay deploy automático a producción.
- **Nube**: Vercel (Studio) · Cloudflare Worker + Container (AudioMind) · R2 (audio) · Supabase (auth, datos, jobs). Railway retirado.
- **Incidentes**: `docs/runbooks/INCIDENTES_PREVIEW_30S.md` (niveles 1 a 5, `/__diag`, `/health`, `/api/admin/stage-metrics`, `wrangler tail`).

---

*Relevamiento actualizado el 2026-12-16 desde `main` = `develop` (`4eb6eef`, 2026-12-15). Método: historial de git, `wrangler.jsonc`, runbooks y suites ejecutadas localmente (AudioMind 3051 passed / 5 failed por entorno; Studio 1041 passed / 3 failed, 2 de ellos reales en #P25; ruff 0; ESLint 0 errores / 37 warnings). No se leyeron secretos ni se consultaron los dashboards de Cloudflare, Vercel o Supabase. Pendiente principal: confirmar que `4eb6eef` está desplegado y corregir #P25.*
