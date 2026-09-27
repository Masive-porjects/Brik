# Estado del proyecto WaveAI / BrikMaster2027

> **Fecha de relevamiento**: 2026-09-21 · **Última actualización**: 2026-09-26 (verificación en vivo: merge mix-master, rebase sobre fase 5.6, tests backend 671/85 frontend, build OK).
> **Alcance**: repositorio completo — los tres motores (Mastering, Mix, Live Engine), frontend, agent de voz/IA, contratos, entorno, ramas y pendientes.
> **Fuentes**: código (`apps/`, `packages/`, `e2e/`), documentos ODD (`odd/tasks/`), documentación (`docs/`), estado git real y suites de verificación.

---

## 1. Resumen ejecutivo

| Área | Estado |
|---|---|
| **Motor de Mastering (AudioMind)** | ✅ Operativo · cadena DSP proporcional completa · **671 tests verdes** (incluye mix_status, vocal_path, source-aware /process) |
| **Motor de Mezcla (Mix Engine)** | ✅ Implementado (Pasos 01–08, TDD estricto) · **+ Stem Balance T1–T4** (faders ±6 dB + auto-balance por género) · **Mix → Master flow T1–T4, T6, T8** (mix_status, gate no-bloqueante, source=mix\|original, vocal_path, watchdog 600s) |
| **Motor en vivo (Live Engine)** | ✅ Operativo · **standalone** (knobs del navegador, sin WebSocket ni MIDI) |
| **Agent de interpretación (IA)** | 🟡 Compila · llamada real sin probar (faltan credenciales) |
| **Voz (chat/TTS)** | 🟡 Rutas implementadas · TTS pagado off por defecto (fallback navegador) |
| **Convex** | 🟡 Scaffold completo pero **durmiente** (la app no lo consulta) |
| **Bridge MIDI / Simulator Python** | ❌ **Removidos** del repositorio — README y docs actualizados |
| **Deploy demo (Vercel+Railway)** | 📋 Plan LOCKED + runbook preparado · **merge a develop listo para deploy automático** |
| **Suites de verificación** | Backend **671 passed** · Studio vitest **85 passed** (incl. 7 nuevos ProcessingOverlay) · eslint **0 errores** · build Next 16 ✅ |

---

## 2. Estado del repositorio (git)

### 2.1 Rama actual y remotes

- **Rama actual**: `develop` — **merge completado** con feature `feat/mix-master-source` (6 commits: T1–T4, T6, T8) + todo el trabajo de Andrés (fase 5.6 mergeada en PR #26 + 6 fixes post-merge).
- **Remotes**:
  - `origin` → `https://github.com/brikpaul569-cmd/BrikMaster2027.git`
  - `team` → `https://github.com/Masive-porjects/WaveIA.git` (canónico — `waveiamusic/WaveIA` redirige aquí)
  - `waveia` → `https://github.com/Masive-porjects/WaveIA.git` (actualizado)
- **Working tree**: limpio. Rutas excluidas localmente (`.git/info/exclude`): `odd/`, `.atl/`, `docs/proposals/`, `docs/postmortems/`.

### 2.2 Ramas locales relevantes

| Rama | Estado |
|---|---|
| `develop` | **HEAD = merge(feat): mix-master flow** — incluye fase 5.5, 5.6 (Andrés), 6 fixes, y mix-master T1–T4/T6/T8 |
| `main` | Ahead 32 de `origin/main` — muy atrasado el remote vs. local |
| `feat/mix-master-source` | 6 commits sobre develop (T1–T4, T6, T8) — **merged a develop** |
| `feat/mix-engine/01` … `08` | 8 ramas del Mix Engine, locales sin push/PR (decisión del usuario) |
| `demo/vercel-railway-client` | Ahead 3 de `origin/demo/vercel-railway-client` (deploy demo) |
| `feat/fase-6-worker-dsp-audiomind` | **Nueva** (Andrés, hoy) — worker DSP stateless + Supabase |

### 2.3 Historial reciente (develop, últimos 12)

```
4a95000 feat(studio): resolve rebase conflict in useMasteringWorkflow (keep T1 no-auto-master)
3147d56 feat(studio): show Cargado only at 100% and add mix timeout watchdog        # T6
9f74538 fix(audiomind): keep vocal output in vocal_path, stop clobbering mastered   # T8
5c44349 feat(studio): gate mastering behind un-delivered mix                        # T4
827bc56 feat(studio): expose hasMix and master the mixed audio                      # T3
834181f feat(studio): stop auto-master on track open, resume interrupted            # T1
f46d487 feat(audiomind): add mix_status state and source-aware /process             # T2
2b9d70e Merge PR #26 (fase 5.6 - Andrés)                                            # navbar, SelectWorkflowModal, MasteringHeader, hidratación, upload INP
dc6e022 fix(library): strictly separate draft and mastered tracks
684b200 fix(navigation): Master button opens in new tab
679fdaa fix(mastering): cache session per track
0feb44e fix(library-player): etiquetas Crudo vs natural
d487835 fix(mastering-ui): RLS masters + identidad WaveIA
2864c34 fix(player-workflow): transición fluida sin flash
```

> **Merge mix-master completado el 2026-09-26**: 21 archivos, 1829 inserciones / 76 eliminaciones. Tests: backend 671, frontend 85. Build Next 16 ✅.

---

## 3. Los tres motores

### 3.1 Motor 1 — Mastering (AudioMind, backend FastAPI)

**Ubicación**: `apps/audiomind/src/audiomind/` · Python 3.11+ · FastAPI, librosa, pedalboard, numpy, demucs-onnx.

**Pipeline del engine** (`processing/engine.py`, ~1300 líneas): cadena **proporcional y dinámica** (no presets fijos):

1. **QC de entrada** (`strict_mode`) → rechaza HTTP 422 si clipping duro o true peak ≥ −0.3 dBTP.
2. **Gain staging** a −6 dBFS.
3. **De-esser dinámico** 3–8 kHz (neutral = bit-exacto).
4. **Match EQ por género** contra `TARGET_BANDS_HZ` [60,150,400,1000,2500,6000,10000,15000].
5. **Cadena de carácter** del preset (low/high shelf, peaking, exciter, imagen estéreo).
6. **Smart gate**: si la entrada ya cumple objetivos, omite corrección tonal.
7. **Bloque M/S**: side HPF <100 Hz, reverb solo en side (mono-safe).
8. **Colapso mono** <120 Hz al centro.
9. **Soft clipper** 16× + **limiter true-peak** 8× con lookahead.
10. **Dither** TPDF + noise shaping Lipshitz 2º · resample libsoxr VHQ.
11. **Validación final**: LUFS, DR (LRA), correlación/phase, crest.

**Nuevas features en `develop` (mix-master flow)**:

- **`mix_status` en `SessionData`** (T2): `none | processing | completed | failed` — expuesto en GET `/session/{id}` y payloads.
- **`/process?source=mix|original`** (T2): `source=mix` usa `mix_path` como entrada; `source=original` usa `original_path`. Default smart: `mix` si `mix_status=completed` y `mix_path` existe; validación 400 si `source=mix` sin mezcla completada.
- **`vocal_path` propio** (T8): `POST /vocal` escribe en `vocal_path` (ya NO pisa `mastered_path`); `GET /audio/vocal` sirve el puntero; `POST /reset` limpia `vocal_path`.
- **Neutral = bypass bit-exact** preservado en todas las rutas (source, vocal, master).

**Endpoints (38 en `api/`)**: upload (3) · mastering (17) · mix (2) · license (2) · splitter (3) · vocal (2) · songstarter (7) · batch/álbum (2) + `/health` y `/api/demo/stats`.

**Tests**: **671 passed** (150 s) ✔ — incluye 20 tests `test_mix_master_source.py` + 11 tests `test_vocal_path_pointer.py` + 19 tests Mix Stem Balance.

> ⚠️ Advertencias operativas: sesiones en memoria (`session_store`) — se pierden al reiniciar; `outputs/` (masters) **no** están en el volume de Railway → se pierden en redeploy. Pendiente decisión: historial/retención.

---

### 3.2 Motor 2 — Mix Engine (mezcla IA+DSP)

**Ubicación**: `apps/audiomind/src/audiomind/processing/` (mix_engine.py + 11 módulos) · API en `api/mix.py`.

**Progreso — Pasos 01–08 IMPLEMENTADOS en TDD estricto** (suite creció 352 → **671 tests**):

| Paso | Rama | Commit | Estado |
|---|---|---|---|
| 01 Ruteo por stem + análisis | `feat/mix-engine/01-ruteo-stems` | `81a125a` | ✅ |
| 02 Frecuencias mágicas | `feat/mix-engine/02-frecuencias-magicas` | `1356d70` | ✅ |
| 03 Panorama por rol + validación | `feat/mix-engine/03-panorama-validacion` | `8750b0e` | ✅ |
| 04 Dimensión a tempo | `feat/mix-engine/04-dimension-tempo` | `faf07d7` | ✅ |
| 05 Dinámica por stem + buss | `feat/mix-engine/05-dinamica-buss` | `ff2b890` | ✅ |
| 06 Énfasis adaptativo por género | `feat/mix-engine/06-enfasis-genero` | `62467d4` | ✅ |
| 07 QC + versiones alternativas | `feat/mix-engine/07-qc-versiones` | `0b7b71a` | ✅ |
| 08 Exploración creativa acotada | `feat/mix-engine/08-exploracion-creativa` | `b37d82e` | ✅ |
| **SB** Faders + auto-balance | `mix-stem-balance` (work-units en develop) | `cef92d8`+`fdfde4f`+`03f8abe`+`e1ccc55` | ✅ (T1–T4) |

**Mix → Master Flow (NUEVO, mergeado 26-Sep)**:

| Task | Commit | Qué hace |
|---|---|---|
| **T1** | `834181f` | Stop auto-master al abrir track; solo reanuda si `status="mastering"` (interrumpido) con watchdog 600s + log `reprocessed {resumed:true}` |
| **T2** | `f46d487` | `mix_status` en sesión + `/process?source` source-aware + 20 tests |
| **T3** | `827bc56` | `hasMix` derivado de `mix_status=completed`; insignia "Audio mezclado"; master del mix con `source=mix` |
| **T4** | `5c44349` | Gate NO-bloqueante: `none/completed` → master libre; `processing/failed` → banner + CTA a Mezcla |
| **T6** | `3147d56` | ProcessingOverlay: "Cargado" **solo en 100%** (fix 99%); MixPanel: `MIX_TIMEOUT_MS=600_000` watchdog → abort + error "La mezcla tardó demasiado..." vs cancelación usuario |
| **T8** | `9f74538` | `vocal_path` propio; vocal chain no pisa `mastered_path`; 11 tests nuevos |

**Stem Balance (T1–T4, 23-Sep)**: faders manuales ±6 dB por 4 stems; auto-balance opcional (LUFS por stem, target vocal = groove + d×6, clamp ±6 dB); `balance_report` honesto (OFF → clave ausente).

**Pipeline final por stem**: `split Demucs (4 stems) → pan por rol → EQ mágico → compresor por stem → dimensión (sends) → suma al bus → compresor de bus → QC → render de 5 versiones → modo creativo`.

**API**:
- `POST /api/session/{id}/mix` → WAV + análisis en header `X-Mix-Result` (stems, tempo, genre, confianza, sr, duración). Body opcional `{"dimension_enabled": false, "auto_balance": true, "stem_trims": {...}}`.
- `GET /api/session/{id}/audio/mix` → WAV persistido (URL estable).

**Frontend "Mezcla de Audio"**: MixPanel + MixWaveformAB + MixStatusStream (stream secuencial) + action "masterize" post-mezcla. Verificado: vitest 85, build OK.

---

### 3.3 Motor 3 — Live Engine (Web Audio, standalone)

**Ubicación**: `apps/studio/src/adapters/live/` + `apps/studio/src/lib/live/` + `presentation/components/live/`.

**Arquitectura**: **INDEPENDIENTE — sin WebSocket**. Parámetros vienen exclusivamente de los **knobs de la UI**:

```
Knobs UI → LiveParams → AudioGraph (Web Audio) → Recorder → descarga
```

**Grafo de audio** (`audioGraph.ts`):

```
Source → Filter (lowpass Biquad) → Drive (WaveShaper tanh 4× oversample)
       → Delay + Feedback → Reverb (Convolver) → Master Gain
       → Analysers (mono + L/R) → Destination
```

- **Todos los cambios con `setTargetAtTime`** (anti-zipper, obligatorio).
- **Neutral = defaults del schema** → master idéntico al original.
- Mediciones tiempo real (`meterMath.ts`): RMS, peak dB, correlación, stereo width, loudness momentary/short-term (24+5 tests ✔).
- **Protocolo** (`packages/contracts/live_params.schema.json`): 9 campos (`ts` requerido): `filter_cutoff` 200–12000 (log), `filter_res` 0.5–12, `drive` 0–1, `delay_time` 50–800, `echo_feedback` 0–0.8, `reverb_mix` 0–1, `output_level` 0–1, `fx_preset` (clean|dub|big_room|radio|null).

---

## 4. Studio — frontend y aplicaciones acompañantes

### 4.1 Studio (Next.js 16 + React 19 + TS + Tailwind 4)

- **Tabs**: Mezcla de Audio · Masterizar Audio (módulos) · Splitter · Vocal · Beats (SongStarter) · Guía de Géneros · Cadena de Master · Análisis · Estéreo · **Live Engine** · Álbum.
- **Mix → Master UI**:
  - `MixPanel`: faders, auto-balance, dimension toggle, "Mezclar" con watchdog 10 min + progress stages.
  - `ProcessingOverlay`: progreso real (polling 500ms), **"Cargado" solo en 100%**, checkmark verde + accent.
  - `MixGateNotice`: banner gate T4 ("Termina tu mezcla" / "Reintenta la mezcla") + CTA.
  - `useMasteringWorkflow`: `handleLoadTrackProject` — **no auto-master**; reanuda solo `status="mastering"`; restaura draft/neutral; cache sesión por track (Andrés, 5.6).
- **Componentes nuevos mergeados**:
  - `MixGateNotice.tsx` (gate T4)
  - `ProcessingOverlay.test.ts` (7 tests)
  - `SelectWorkflowModal.tsx` (Andrés, fase 5.6)
  - `ConsolidateMasterModal.tsx` (Andrés, fase 5.6)
  - `MasteringHeader.tsx` reescrito (Andrés)
- **Chat/agente**: ChatPanel → `/voz/chat` → `interpretIntent` (Gemini) → perfil; preset cards.
- **Voz**: `/voz/speak` (ElevenLabs opcional, cache `.tts-cache`, 400 chars, fallback `speechSynthesis`) · `/voz/escuchar` + `useVoiceInput`.
- **Tests**: vitest **85 passed** (10 archivos, incl. 7 nuevos ProcessingOverlay) · eslint **0 errores** · build Next 16 ✅.

### 4.2 apps/agent (`@midimastering/agent`)

- Traduce lenguaje natural → `IntentProfile` (9 ejes 0..1) con Gemini + Zod; **no toca audio**.
- Contrato `intent_profile.schema.json` ✅; compila; llamada real sin probar (sin credenciales).

### 4.3 Convex — dummie

Scaffold completo pero **la app NO lo consulta**: `ConvexClientProvider` passthrough, 0 imports de `convex/_generated`.

---

## 5. Componentes removidos / documentación actualizada

| Componente | Estado real | Evidencia |
|---|---|---|
| `apps/bridge` (MIDI → LiveParams → WS :8765) | ❌ **No existe** | Commits `92c79bf`, `38c1246` |
| `simulator` (Python) | ❌ **Solo queda `simulator/Dockerfile`** | `git ls-files simulator` → solo Dockerfile |
| HumanMidi / gestos | ❌ Removido | `docs/archive/HUMANMIDI_REMOVAL_REPORT.md` |

> **Docs actualizadas 23-Sep**: README, AGENTS, SETUP, DOCKER, USER_MANUAL, UX_MAP, ARQUITECTURA_WAVEIA_DETALLE, docs/README — **ya no mencionan bridge/simulator como vivos**. `docker-compose.yml` limpio (solo `audiomind` + `studio`; `simulator/Dockerfile` huérfano queda).

---

## 6. Entorno, CI/CD y verificación

### 6.1 Scripts y entorno local
- `scripts/` (`.bat` + `.ps1`): `setup` (venv + deps Python + bun install + build agent + .env.local), `start` (health checks), `stop`, `verify`.

### 6.2 CI (`.github/workflows/studio-ci.yml`)
- PRs (ruta `apps/studio/**`): `npm ci` + `npm run lint` + `npm run build`.
- Push a `develop`/`main`: igual.
- Job `deploy-convex` opcional en `main` si `CONVEX_DEPLOY_ENABLED=true`.

### 6.3 Deploy demo (Vercel + Railway)
- `docs/runbooks/DEMO_DEPLOYMENT_PLAN.md` — **LOCKED** (Vercel → studio; Railway → audiomind; envs exactas).
- `develop` pusheado a `Masive-porjects/WaveIA` → **deploy automático en Vercel** (si conectado a `develop`).
- URL preview típica: `https://waveia-git-develop-masive-porjects.vercel.app`

### 6.4 Verificación ejecutada (26-Sep, post-merge)

| Comando | Resultado |
|---|---|
| `pytest tests/ -q` (audiomind) | **671 passed** (2 min 30 s) |
| `python -m ruff check` (audiomind) | **0 errores** |
| `npm run test` (studio, vitest) | **85 passed** (10 archivos) |
| `npm run lint` (studio) | **0 errors** |
| `npm run build` (studio) | **Compiled successfully in 12.9s** (Next 16 Turbopack) |

---

## 7. Flujo Mix → Master — Guía de estados y reanudación

### 7.1 Estados de sesión (`session.mix_status`)

| Valor | Cuándo | Qué significa |
|---|---|---|
| `"none"` | Sesión nueva, o `POST /reset` | Nunca mezcló → Master libre (source=original) |
| `"processing"` | `POST /mix` iniciado | Mezcla en curso → Gate bloquea master del mix |
| `"completed"` | Mix OK, `mix_path` guardado | Mezcla lista → Master libre, source=mix por defecto |
| `"failed"` | Mix falló | Mezcla falló → Gate: "Reintenta la mezcla" |

### 7.2 Gate de Master (T4) — **NO Bloqueante**

| `mix_status` | Master | Detalle |
|---|---|---|
| `none` / `completed` | ✅ Libre | `source=mix` (si hay mix) o `original` (default) |
| `processing` | 🚫 Bloqueado | Banner "Termina tu mezcla antes de masterizar" + CTA "Ir a la mezcla" |
| `failed` | 🚫 Bloqueado | Banner "Tu mezcla falló. Reintenta..." + CTA "Reintentar la mezcla" |

> El camino **solo-master SIEMPRE disponible**. Solo se exige entregar la mezcla si el usuario **eligió mezclar**.

### 7.3 Reanudación de proyectos (cómo se retoman)

| Escenario al abrir track | Comportamiento |
|---|---|
| `status="mastering"` (master interrumpido) | **Auto-reanuda** master con mismos params + watchdog 600s → log `reprocessed {resumed:true}` |
| `status="completed"` + `draft_parameters` | Restaura **borrador** (params guardados), queda **listo para masterizar** (NO auto-procesa). Preview = original. |
| `status="completed"` SIN draft | Restaura **parámetros neutros** según genre detectado. Preview = original. |
| Sesión AudioMind viva en cache (`waveai-track-session-{id}`) | Reusa sesión si `status=completed` + `mastered_path` → **instantáneo**. Si solo analysis → reprocesa con params actuales. |
| Sin sesión cacheada | Descarga original de Supabase → sube a AudioMind → análisis → espera acción usuario. |

> **Regla**: NUNCA auto-master al abrir. Solo reanuda si master estaba **interrumpido** (`mastering`).

### 7.4 Perillas / Controles (funcionando)

| Control | Dónde | Backend | Estado |
|---|---|---|---|
| **Gain Staging** | Mix Panel / Master | Analysis normaliza; Mix Engine aplica interno | ✅ |
| **Bajo / Sub-bass** | Mix Panel → stem `bass` fader | `stemTrims` en `mixTracks` + auto-balance | ✅ |
| **Voz / Vocal** | Mix Panel stem `vocal` + **Vocal Chain tab** | Stem trim en mix + **Vocal Chain** endpoint `/vocal` | ✅ Ambos |
| **Otros stems** (drums, guitar, keys) | Mix Panel faders | `stemTrims` (solo claves ≠ 0) | ✅ |
| **Auto-balance** | Mix Panel checkbox "IA" | `auto_balance=true` → LUFS por stem → corrige voz a target género | ✅ `balance_report` |
| **Dimension** | Mix Panel toggle | `dimensionEnabled` en `mixTracks` | ✅ |
| **Master: LUFS/Ceiling/Mode** | Master tab presets + sliders | `MasteringParameters` en `/process` | ✅ 13 etapas + limiter 8× OS |
| **Vocal Chain** (formante, pitch, compress, saturation) | Tab "Voz" | `VocalChainParams` en `/vocal` → pedalboard | ✅ `vocal_path` propio |

> **Auto-balance** = mide LUFS integrado por stem (BS.1770-4), target vocal = groove_level + d×6 según énfasis de género, corrige **solo la voz** con clamp ±6 dB.

---

## 8. Pendientes y coordinación

| # | Pendiente | Estado | Detalle |
|---|---|---|---|
| 1 | **T5: Modal resultado** | ⏸️ PAUSA | Andrés toca `SelectWorkflowModal` + `MasteringHeader` + `mezclas/page.tsx` + i18n. Coordinar antes. |
| 2 | **T7: Historial/Auditoría UI** | 🚫 CANCELADO | 100% dominio de Andrés (`remastering-history`, `TrackEventType`, `fetchTrackEvents`, `useTrackHistory`). |
| 3 | **Motor vocal = MONO** | 🐛 Deuda | Pedalboard default 1 canal → estéreo entra, mono sale. Fuera de scope. |
| 4 | **MixPanel hardcodeado ES** | 🐛 Deuda | Textos en español sin i18n. Trabajo separado. |
| 5 | **RDD nativo** | ⏳ Pendiente | Transporte reviewers roto (`review-10a03f70dc0391e7` en `reviewing`). Revisar cuando runtime se recupere. |
| 6 | **Deploy Vercel** | 🔄 Esperando | `develop` pusheado → Vercel deploya auto si conectado a `develop`. Verificar URL. |
| 7 | **Push `develop` a `team/dev`** | ✅ Hecho | `git push waveia develop` completado. |
| 8 | **Push `main` a `origin/main`** | Pendiente | 32 commits ahead. Decisión del usuario. |
| 9 | **Mix Stem Balance T5/T6/T7** | 🟡 En curso | T5 API (trims+toggle en POST /mix), T6 Studio (faders+toggle), T7 A/B auditivo con sesión hip_hop del productor. |
| 10 | **Historial/retención sesiones** | 📋 Decisión producto | `outputs/` fuera del volume Railway → masters se pierden en redeploy. |

---

## 9. Checklist rápido de prueba en Vercel (post-deploy)

| Paso | Qué verificar |
|---|---|
| 1. Subir WAV/MP3 | Análisis OK, preview original suena |
| 2. Tab Mezcla → "Mezclar" | Progreso por etapas, watchdog 10 min no cuelga, resultado WAV suena, botón "Masterizar" aparece |
| 3. Tab Masterizar **sin mezclar** | Master libre, source=original, master suena |
| 4. Tab Masterizar **tras mezclar** | Source=mix por defecto, master del mix suena distinto al original |
| 5. Gate: mezclar → cancelar → ir a master | Banner "Termina tu mezcla" + CTA a Mezcla |
| 6. Gate: mezclar → fallar (simular) | Banner "Reintentar la mezcla" |
| 7. Vocal Chain | `vocal_path` genera archivo, no pisa `mastered_path` |
| 8. Reabrir proyecto | Si `mastering` → reanuda; si `completed` → restaura draft/neutral, NO auto-master |
| 9. Faders mix (bajo/voz/otros) | Cambian el mix audible, `trim_report` en header |
| 10. Auto-balance ON | `balance_report` aparece, stems nivelados |

---

## 10. Documentación: dónde está todo

**Canónica/vigente** (`docs/reference/`, `docs/runbooks/`, `docs/manual/`, `docs/evidence/`): índice central en `docs/README.md` — specs (valores DSP exactos), COMPLIANCE_PHASE1, DSP_INDUSTRY_REVIEW, DESIGN, SETUP/DOCKER/DEPLOY, USER_MANUAL, UX_MAP, evidencias.

**Histórica** (`docs/archive/`): integración, HumanMidi removal, workplan, plan original.

**Local-only** (`.git/info/exclude`): `docs/proposals/` (4 PDF libros + propuestas), `docs/postmortems/`, `odd/` (tareas ODD: plan-motor-de-mezcla, mezcla-frontend **CERRADO**, preestudio-mezcla/espacial, mix-panel-glass-ux, mezcla-ux-progress, **mix-stem-balance** T1–T4 hechos, **mix-master-flow** T1–T4/T6/T8 hechos), `.atl/` (skill registry).

**Memoria Engram** (`brikmaster2027`): conocimiento consolidado del Mix Engine, postmortems, decisiones arquitectura, auditoría estado, features recientes (vocal treatment, stem balance T1–T4, **mix-master flow T1–T4/T6/T8**).

---

*Documento actualizado 2026-09-26 post-merge mix-master + rebase fase 5.6. Estado git verificado: develop = 2b9d70e + merge mix-master (4a95000). Tests backend 671 / frontend 85 / build Next 16 OK.*