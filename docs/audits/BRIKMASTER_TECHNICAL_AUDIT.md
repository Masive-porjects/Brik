# Auditoría Técnica — BrikMaster / WAVE IA Studio

> **Fecha:** 2026-11-07
> **Rama auditada:** `develop` @ `93b8890` · working tree limpio
> **Alcance:** repositorio completo — `apps/studio` (Next.js), `apps/audiomind` (FastAPI), `apps/orchestrator` (Cloudflare Worker + Container), `packages/contracts`, `supabase/migrations`, `e2e/`, `docs/`.
> **Modo:** auditoría **read-only**. No se modificó código fuente, no se ejecutaron builds, tests, instalaciones, migraciones ni despliegues. El único archivo creado es este informe.
> **Método:** lectura de código con evidencia `archivo:línea`, verificación cruzada de los hallazgos de mayor severidad y contraste con la documentación. **No se midieron métricas de runtime** (prohibido por el alcance): todo dato no medido se marca `[HIPÓTESIS]` con su receta de medición.

**Leyenda**

| Marca | Significado |
|---|---|
| `[CONFIRMADO]` | Evidencia directa en el código o en la configuración del repositorio. |
| `[HIPÓTESIS]` | Problema plausible que requiere medición; se indica cómo medirlo. |
| `[PENDIENTE]` | No pudo verificarse con la información del repositorio. |

**Severidad**

| Nivel | Criterio |
|---|---|
| **P0** | Riesgo de pérdida de datos, caída del servicio o vulnerabilidad explotable. Bloquea producción. |
| **P1** | Degrada la experiencia o la estabilidad de forma medible; se puede vivir con ello pocas semanas. |
| **P2** | Deuda que encarece cada cambio o degrada la calidad percibida. |
| **P3** | Higiene, consistencia y pulido. |

**Esfuerzo:** `S` ≤ 4 h · `M` 1–2 días · `L` 3–5 días.

---

## 1. Resumen ejecutivo

BrikMaster es un **MVP funcional con motores DSP de calidad real** y una capa de producto (landing, Studio, biblioteca, reproductor global) que ya se siente como un SaaS. El problema no es la calidad del audio: es la **higiene de producción**. Hoy el sistema está optimizado para un usuario y un proceso a la vez, y varias rutas asumen que nadie va a abusar de ellas.

**Veredicto en una línea:** el producto está listo para una demo controlada y para pocos usuarios de confianza; **no está listo para tráfico público sin cerrar tres agujeros** (borrado arbitrario no autenticado, bloqueo del event loop, upload sin límite real).

**Cinco hallazgos que cambian la prioridad de todo lo demás**

1. **P0 — `DELETE /api/beat/{beat_id}` borra directorios sin autenticación y sin validar la ruta.** `songstarter.py:308-319` hace `shutil.rmtree(projects_dir / beat_id)`. Un `beat_id = ".."` apunta al directorio padre. Es borrado arbitrario de disco por HTTP, sin token. Además, las 7 rutas de SongStarter no tienen auth.
2. **P0 — Demucs corre dentro del event loop.** `splitter.py:47` llama `split_audio()` (subprocess bloqueante) dentro de un `async def`, sin executor y sin el gate de DSP. Con **un solo worker uvicorn**, el proceso entero se congela durante toda la separación: `/health` deja de responder y el contenedor puede reiniciarse a mitad del trabajo.
3. **P0 — El límite de subida es decorativo.** `upload.py:38` hace `await file.read()` completo **antes** de comparar el tamaño (`:40`). El `Request.max_body_size` de `main.py:58` no lo lee nadie: el comentario que dice que `upload.py` lo lee es falso. Un POST de 2 GB se bufferiza en RAM antes del 413.
4. **P1 — El backend no autentica las sesiones.** Solo `api/projects.py` usa `get_user_context`. `mastering`, `jobs`, `mix`, `splitter` y `upload` no verifican JWT ni propiedad: quien tenga un UUID de sesión puede descargar el audio original, el master y las métricas.
5. **P1 — El audio original no es durable.** Las sesiones se persisten en Postgres, pero `original_path` apunta a disco local del contenedor (`upload.py:49-55`). Tras un reinicio, la fila existe y el archivo no: 404 garantizado. La documentación dice "sesiones durables" y es cierto solo para los metadatos.

**Lo que está bien y no hay que tocar**

- El invariante **neutral = bypass bit-exacto** con SHA-256 pinneado cross-commit. Es el activo técnico más valioso del proyecto.
- Los **jobs con lease + heartbeat** y detección de huérfanos (`job_store.py`).
- El **SSE del agente con timeouts, abort forwarding, `reader.cancel()` y fallback a polling durable** (`client.ts:1244-1360`, `AgentPanel.tsx:277-304`).
- **Demucs en proceso hijo** con caché de stems por manifiesto (`splitter.py:172-238`).
- El **upload directo navegador → R2 con URL prefirmada** en el flujo de proyectos (`projects.py:506`).
- El **tema sin flash** (script pre-paint en `layout.tsx:208-213`) y los tokens de diseño, que existen y se usan en la mayor parte del árbol.

**Puntuación de madurez (estimación del auditor, no medida)**

| Dimensión | Nota /10 | Comentario |
|---|---|---|
| Calidad DSP / audio | 8 | Cadena real, métricas reales, tests pesados. |
| Frontend (producto) | 6 | Rico y con identidad; pesado en el entry y con deuda de flujo. |
| Performance frontend | 5 | Bundle y renders corregibles con cambios quirúrgicos. |
| Performance backend | 4 | Bloqueos de event loop en los caminos críticos. |
| Seguridad / multitenencia | 3 | Auth solo en `projects`; rutas destructivas abiertas. |
| Durabilidad de datos | 4 | Metadatos sí, audio original no. |
| UX | 5 | Funciona, pero hay dos entradas y estados de error silenciosos. |
| Calidad / CI | 5 | Suite de backend sólida; frontend sin gate real. |
| Observabilidad | 2 | `print()` y un `/health` estático. |
| Escalabilidad | 3 | Un worker, un contenedor, estado en proceso. |
| Documentación | 4 | Muy completa, pero desactualizada en puntos clave. |
| **Producto hoy** | **6** | Demo convincente. |
| **Producción multi-usuario** | **3** | No todavía. |

---

## 2. Estado actual del proyecto

### 2.1 Repositorio y ramas `[CONFIRMADO]`

| Elemento | Valor |
|---|---|
| Rama actual | `develop` |
| Working tree | Limpio |
| `develop` | `93b8890` — `fix(audio): hide GlobalAudioPlayer when idle, redesign as Spotify-style bottom bar` |
| `main` | `1e94777` — `fix(ui): import useEffect in ThemeToggle` |
| Divergencia | `develop` está **3 commits adelante** de `main` (`2a225ae`, `607fc05`, `93b8890`) |
| Remoto canónico | `waveia` → `Masive-porjects/Brik` |
| Remoto secundario | `origin` → `brikpaul569-cmd/BrikMaster2027` (espejo histórico; no tocar) |

Los 3 commits pendientes de integrar son exactamente: manifiesto de stems + descarga individual, reproductor global con Zustand, y el rediseño del reproductor como bottom bar.

### 2.2 Funcionalidades: terminado / parcial / pendiente

| Funcionalidad | Estado | Evidencia |
|---|---|---|
| Motor de Mastering (13 etapas, limiter 8×, dither, LUFS) | ✅ Código y tests | `processing/engine.py` (2092 líneas), `docs/ESTADO_PROYECTO.md:81-94` |
| Motor de Mezcla (IA + DSP, 5 versiones, Character Stage) | ✅ Código; A/B auditivo pendiente | `processing/mix_engine.py` (1425 líneas) |
| Separación de stems (Demucs ONNX, 4 stems) | ✅ Funciona; **P0 de performance** | `processing/splitter.py`, `api/splitter.py:47` |
| Manifiesto de stems + descarga individual | ✅ En `develop` | `api/splitter.py` (`/stems-manifest`), `AgentStemStack.tsx` |
| Reproductor global persistente | ✅ En `develop`; pulido visual pendiente | `audioPlayerStore.ts`, `GlobalAudioPlayer.tsx` |
| Biblioteca "Mis Canciones" | ✅ | `LibraryView.tsx`, `trackStorageService.ts` |
| Autoguardado del master en Supabase | ✅ | `persistMasterToCloud` en `useMasteringWorkflow.ts` |
| Migración de sesión a IndexedDB | ✅ | `lib/idbStore.ts`, flag `waveai_idb_migrated` |
| Proyectos multitenant ("Moises") | 🟡 Backend completo, **UI dormida** | `api/projects.py`; `ProjectContext.tsx` sin consumidores |
| Agente IA (bucle agéntico, SSE, ChangeReport) | 🟡 Compila; corrida real con LLM no verificada | `api/agent.py`, `processing/agentic_loop.py` |
| RAG de libros de mezcla | 🟡 Solo CLI; en contenedor responde 503 | `intelligence/rag/` |
| Voz (chat/TTS) | 🟡 Rutas activas; TTS pago apagado | `app/voz/*` |
| SongStarter (generación de beats) | 🟡 Accesible y **sin autenticación** | `api/songstarter.py:77-319` |
| Admin | 🟡 Gate de rol solo en cliente | `AdminDashboard.tsx:145,184` |
| i18n ES/EN | 🟡 Paridad 811/811, **cobertura rota** | ver §5.4 |
| Tema claro/oscuro global | ✅ | `ThemeToggle.tsx`, tokens en `globals.css` |
| E2E | 🟡 1 solo spec, fuera de CI, no autocontenido | `e2e/tests/demo_flow.spec.ts` |
| CI | ✅ lint + build + pytest · ❌ vitest + Playwright | `.github/workflows/studio-ci.yml` |
| Observabilidad | ❌ | `main.py:89-91`, `jobs.py:105-109` |
| Rate limiting | ❌ | sin middleware |
| Durabilidad del audio original | ❌ | `upload.py:49-55` |
| Live Engine / Convex / bridge / simulator | ❌ Removidos | `docs/ESTADO_PROYECTO.md:19,26-27` |

### 2.3 Documentación vs implementación real

| Afirmación documental | Realidad verificada | Impacto |
|---|---|---|
| `ESTADO_PROYECTO.md:3` — base verificada `waveia/main @ 20cf2d1` | `main` está en `1e94777` y `develop` 3 commits adelante | El documento ya no describe el HEAD. |
| `ESTADO_PROYECTO.md:46` — `develop` 25 commits **detrás** de `main` | `develop` está 3 commits **adelante** | Invierte la operación de ramas recomendada. |
| `ESTADO_PROYECTO.md:4,30` — ESLint "0 errores / 41 warnings" | Ejecución de esta sesión: **0 errores / 50 warnings** | El número cambió; nadie lo reconcilia. |
| `AGENTS.md` — "Sesiones del backend en memoria (dict + `SessionCache`)" | Existe un store durable con write-behind a Postgres (`session_store.py:1-167`) | El documento subestima el sistema y confunde a quien lo lea. |
| `main.py:53-57` — "upload.py reads it at startup to enforce the same limit" | `upload.py` **nunca** lee `max_body_size` | Comentario falso sobre un control de seguridad. |
| `docs/IMPLEMENTATION_PLAN.md:9-15` — "partir de `dev`, `main` nunca se toca" | `main` es la rama activa del producto | Plan invertido respecto de la práctica real. |
| `README.md:87` — `npm run e2e` funciona | `playwright.config.ts:29-36` solo levanta Studio; el spec necesita el backend en `:8000` | E2E no reproducible en limpio. |
| "Sesiones durables" | Metadatos durables en Postgres; **archivos de audio locales** | Falsa sensación de recuperación tras reinicio. |
| `docs/README.md` — "fuente única de verdad" | Omite landing, proyectos, R2 y el orquestador | El índice no cubre el sistema real. |

---

## 3. Arquitectura detectada

### 3.1 Topología real `[CONFIRMADO]`

```
Navegador
 ├── Next.js 16.2.11 (App Router, React 19.2.4) — Vercel
 │     ├── Supabase Auth (cookies, @supabase/ssr) + middleware getUser()
 │     ├── Supabase PostgREST directo (tracks, masters, profiles)
 │     ├── R2 presigned PUT (flujo proyectos: navegador → R2)
 │     └── fetch → https://waveai-orchestrator.waveiamusic.workers.dev/api
 │
 └── Cloudflare Worker (apps/orchestrator/src/index.ts)
        └── Container "dsp-smoke"  ← idFromName("dsp-smoke"): UNA sola instancia
              └── FastAPI audiomind (1 worker uvicorn)
                    ├── librosa / pedalboard / demucs-onnx / ffmpeg  (CPU)
                    ├── Supabase service-role (sessions, dsp_jobs)
                    └── R2 (masters, reports)
```

### 3.2 Vida de una sesión `[CONFIRMADO]`

1. `POST /api/upload` → `await file.read()` completo → valida tamaño **después** → escribe a disco local → crea `SessionData` → `save_sessions()` (upsert sync a Supabase) → análisis en background (`run_in_executor`).
2. `POST /api/session/{id}/process` o `/jobs/master` → cadena DSP → master a R2 → `master_r2_key`.
3. `POST /api/session/{id}/split` → **Demucs en el event loop** → stems a `outputs/{id}/stems`.
4. `POST /api/jobs/mix/{id}` (async, correcto) o `POST /api/session/{id}/mix` (sync, bloqueante).
5. SSE `GET /api/jobs/agent/{id}/events` con polling de 1 s contra Postgres.
6. Studio: Zustand + IndexedDB para la sesión, `GlobalAudioPlayer` para reproducción persistente.

### 3.3 Evaluación por eje

| Eje | Estado | Comentario |
|---|---|---|
| Separación de responsabilidades | 🟡 | Backend razonable por módulos; frontend con componentes de 1000+ líneas que mezclan fetch, lógica y render (`AgentPanel` 1458, `MixPanel` 1186, `Player` 1074, `useMasteringWorkflow` 1157, `client.ts` 2145). |
| Comunicación FE/BE | 🟡 | Un único adaptador monolítico (`client.ts`, 2145 líneas) sin capa de caché ni React Query; sin generación de tipos desde OpenAPI. |
| Procesamiento asíncrono | 🟡 | Existe infraestructura de jobs (lease/heartbeat) y SSE, pero **los caminos principales siguen siendo síncronos** (`/split`, `/process`, `/mix`, `/metrics`). |
| Persistencia de sesiones/jobs | 🟡 | Metadatos en Postgres con write-behind; audio original en disco efímero. |
| Colas | ❌ | No hay cola real. El "gate" es un semáforo en proceso (`demo_guard`). |
| Idempotencia y reintentos | 🟡 | `separate` deduplica por `media_hash`; `mix` **no** tiene clave de idempotencia; R2 reintenta pero sin timeouts. |
| Recuperación ante fallos | 🟡 | Jobs interrumpidos se marcan `error` y **no se reanudan**; masters se resuelven local→R2. |
| Seguridad y credenciales | ❌ | Sin auth en sesiones; dev fallback activable en prod; CORS con regex `*.vercel.app` + credenciales. |
| Almacenamiento de archivos | 🟡 | Masters en R2 ✅; originales locales ❌; transferencias completas en RAM en el worker. |
| Observabilidad | ❌ | Sin request-id, sin access log con duración, sin métricas, `/health` estático. |

### 3.4 Qué arquitectura hace falta para N usuarios concurrentes

**No hace falta reescribir ni meter Kubernetes.** La arquitectura existente aguanta si se la vuelve *stateless* y se la saca del event loop:

1. **Worker sin estado:** originales y stems en R2 (no en disco local). El contenedor pasa a ser descartable.
2. **Cola durable:** reutilizar la tabla `dsp_jobs` que ya existe como cola (claim atómico con lease) o Cloudflare Queues. No hace falta infraestructura nueva.
3. **Escalado horizontal del contenedor:** dejar de usar `idFromName("dsp-smoke")` y enrutar por job/sesión (el propio equipo lo anotó como "Phase 3").
4. **Nada de trabajo pesado en el request:** todo endpoint pesado devuelve 202 + `job_id`. El SSE ya existe.
5. **Límite de concurrencia real por instancia** (el gate actual está bien, pero debe cubrir análisis e inspección, hoy fuera).
6. **Observabilidad mínima:** request-id + duración + profundidad de cola en `/health`.

Con eso, 20–50 usuarios concurrentes son un problema de réplicas, no de código.

---

## 4. Hallazgos — Seguridad y autorización

### P0-1 · Borrado arbitrario no autenticado en SongStarter `[CONFIRMADO]`

**Evidencia:** `apps/audiomind/src/audiomind/api/songstarter.py:308-319`

```python
@router.delete("/beat/{beat_id}")
async def delete_beat(beat_id: str) -> dict[str, str]:
    beat_dir = settings.projects_dir / beat_id
    if not beat_dir.exists(): ...
    shutil.rmtree(str(beat_dir))
```

**Problema:** `beat_id` entra sin validar en una ruta de filesystem. `".."` resuelve al padre de `projects/`; `rmtree` lo borra. La ruta no tiene `Depends(get_user_context)` ni `require_license`. Lo mismo aplica a:
- `save_beat` → `shutil.copytree(output_dir/session_id/beat_id, projects_dir/beat_id)` (`:171-193`): lectura/escritura arbitraria.
- `get_saved_beat_audio` (`:269-305`) y `get_beat` (`:249-266`): lectura arbitraria de archivos.
- Las 7 rutas del router (`:77,131,171,223,249,269,308`) carecen de autenticación.

**Impacto:** cualquier persona con la URL del backend puede borrar el directorio de datos de la aplicación. Es el hallazgo más grave del repositorio.

**Solución:** validar `beat_id` contra `^[A-Za-z0-9_-]{1,64}$`; resolver la ruta y verificar contención (`resolved.is_relative_to(projects_dir.resolve())`); exigir auth/ownership en todas las rutas; añadir test de path traversal.

**Complejidad:** S (4–6 h).

---

### P1-1 · Las sesiones no tienen autenticación ni propiedad `[CONFIRMADO]`

**Evidencia:** solo `api/projects.py` depende de `get_user_context` (15 endpoints). Sin auth:
`mastering.py:1707,1748,1827,1860` · `jobs.py:133` · `splitter.py:65,133` · `mix.py:252` · `upload.py:23`.

**Impacto:** con un UUID de sesión se accede a audio original, master, métricas y stems de cualquier usuario. El UUID4 es la única barrera, y aparece en URLs, logs y referrers.

**Solución:** dependencia de auth común + columna `owner_id` (o claim firmado en el token de sesión); devolver 404 en lugar de 403 para no filtrar existencia. **Complejidad:** M–L (2–4 días).

---

### P1-2 · El fallback de auth de desarrollo puede activarse en producción `[CONFIRMADO]`

**Evidencia:** `api/auth.py:106-110` devuelve `DEV_USER_ID` cuando Supabase no está configurado. `projects.py:114-120` solo protege escrituras.

**Impacto:** si falta una variable de entorno, el sistema no falla: comparte una identidad silenciosa.

**Solución:** fallar cerrado salvo flag explícito `AUDIOMIND_DEV_AUTH=1`. **Complejidad:** S.

---

### P1-3 · Originales en disco efímero `[CONFIRMADO]`

**Evidencia:** `upload.py:49-55` (`file_path = settings.upload_dir / filename`), `session_store.py` persiste metadatos.

**Impacto:** tras un redeploy, las filas de sesión apuntan a archivos inexistentes. Todo el flujo de mastering/mix devuelve 404. En Cloudflare Containers el filesystem es efímero.

**Solución:** subir el original a R2 y guardar `original_r2_key`; resolver con la misma precedencia local→R2 que ya usa el master. **Complejidad:** L.

---

### P2-1 · CORS con regex de Vercel y credenciales `[CONFIRMADO]`

**Evidencia:** `config.py:34-46` + `main.py:61-71`: `allow_origin_regex = https://.*\.vercel\.app`, `allow_credentials=True`.

**Impacto:** cualquier preview de Vercel (incluido uno de un tercero) queda en la allowlist.

**Solución:** lista exacta de orígenes; el regex solo en entornos de preview. **Complejidad:** S.

---

### P2-2 · `/admin` se protege solo en el cliente `[CONFIRMADO]`

**Evidencia:** middleware solo exige login (`lib/supabase/middleware.ts:72-81`); el rol se comprueba en `AdminDashboard.tsx:145,184` y depende de RLS/RPC.

**Solución:** gate de rol en el servidor (middleware o Server Component) además de RLS. **Complejidad:** M.

---

### P2-3 · Sin rate limiting en rutas costosas `[CONFIRMADO]`

**Evidencia:** `POST /api/agent/chat` (`agent.py:619`) y `POST /session/{id}/beat/generate` no tienen límite. No hay middleware de rate limit en el repo.

**Impacto:** cualquiera puede quemar tokens de LLM y CPU. **Solución:** límite por IP/token en el Worker (Cloudflare) o middleware en FastAPI. **Complejidad:** M.

---

## 5. Hallazgos — Performance

### 5.1 Backend

| ID | Sev. | Hallazgo | Evidencia | Impacto | Solución | Compl. |
|---|---|---|---|---|---|---|
| BE-1 | **P0** | Demucs en el event loop | `splitter.py:47` | Congela el único worker; `/health` cae; reinicio a mitad de job | `run_in_executor` + `demo_guard.gate()` o 202 + job | S |
| BE-2 | P1 | `/jobs/master` síncrono ejecuta toda la cadena DSP en el handler | `jobs.py:100` | Mismo congelamiento | `asyncio.to_thread` o rechazar `is_async=False` en prod | S |
| BE-3 | P1 | ffmpeg en el loop para MP3 | `mastering.py:1951-1956` | Hasta 60 s bloqueado | `to_thread` (ya se usa en `:372`) | S |
| BE-4 | P1 | Inspector de métricas inline | `mastering.py:1786` | Decodifica el track completo por request | `run_in_executor` | S |
| BE-5 | P1 | Upload bufferiza todo en RAM y valida después | `upload.py:38-44`; `main.py:58` (no-op) | OOM / DoS trivial | Stream a disco con contador de bytes | M |
| BE-6 | P1 | `save_sessions()` sync (PostgREST) desde handlers async | `session_store.py:145`; `upload.py:88,118`, `mastering.py:311,394,1105,1144,1271`, `mix.py:213,224,242` | Cada transición bloquea el loop | `to_thread` o write-behind | M |
| BE-7 | P1 | `projects.py`: 12 endpoints async con PostgREST sync | `projects.py:418` y ss. | Bloqueo del loop en todo el CRUD de proyectos | `to_thread` | M |
| BE-8 | P1 | `load_sessions()` 2–3× por mensaje de chat, sin paginación | `agent.py:442,595,637`; `session_backend.py:202-206` | O(N) por turno; el cap de 1000 filas oculta sesiones | Leer del dict en memoria + `.limit()` | S |
| BE-9 | P1 | El gate de DSP no cubre análisis/inspección | `demo_guard.py:42-44`; `mastering.py:88` (`ThreadPoolExecutor(2)`) | Hasta 4 jobs pesados concurrentes en 1 GB | Rutear todo por el pool gated | S |
| BE-10 | P1 | `/mix` sync mantiene la conexión toda la cadena | `mix.py:216-218` | 502/504 documentados por el propio repo | Deprecar a favor de `/jobs/mix` | S |
| BE-11 | P2 | Caché de prerender sin límite | `mastering.py:104`; TTL default `0` en `config.py:64` | RAM crece sin techo | LRU + evicción en el janitor | S |
| BE-12 | P2 | Dict de sesiones sin evicción + save O(N) | `upload.py:17`; `session_store.py:131-137` | RAM y CPU crecientes | TTL por defecto + persistir solo la sesión tocada | M |
| BE-13 | P2 | `save_sessions` itera el dict vivo | `session_store.py:131` | `RuntimeError: dictionary changed size` silenciado → store obsoleto | Iterar `list(...)` | S |
| BE-14 | P2 | SSE: 1 lectura DB/s por cliente en un hilo del threadpool | `jobs.py:610-654` | 40 espectadores agotan anyio | 2–3 s o generador async | S |
| BE-15 | P2 | Mix sin idempotencia | `mix_jobs.py:94,192` | Doble clic = Demucs dos veces | Patrón `media_hash` de `separate_jobs` | M |
| BE-16 | P2 | Mix sync no persiste `mix_r2_key` | `mix.py:238` | Puntero muerto tras redeploy | Reutilizar `_deliver`/`_persist` | S |
| BE-17 | P2 | Cliente Supabase nuevo por request | `supabase_client.py:48-50` | Sin reutilización de pool | LRU por token | S |
| BE-18 | P2 | R2 sin `connect/read_timeout` | `storage.py:84-88` | Un R2 colgado pinnea un hilo ×3 intentos | Timeouts explícitos | S |
| BE-19 | P2 | Transferencias completas en RAM en el worker | `dsp_worker.py:343,405`; `supabase_client.py:89` | 2× tamaño de archivo en 1 GB | `download_to`/`upload_file` (ya existen) | S |
| BE-20 | P2 | Orquestador a una sola instancia | `apps/orchestrator/src/index.ts:32-33` | Sin escalado horizontal | Enrutar por job/sesión | L |
| BE-21 | P3 | Job store en memoria sin evicción (dev) | `job_store.py:189` | Fuga en desarrollo | Evicción | S |
| BE-22 | P3 | Observabilidad ausente | `main.py:89-91`; `jobs.py:105-109` | No se distingue "lento" de "bloqueado" | Request-id + access log + health real | M |
| BE-23 | `[HIPÓTESIS]` P2 | `PRERENDER_MODE=all` por defecto = 8 corridas DSP por upload | `config.py:61`; `upload.py:110` | Satura el pool en dev | Medir `dsp_executions` en `/api/demo/stats` tras un upload | S |

**Lo que ya está bien (no tocar):** cliente R2 singleton con reintentos (`storage.py:38-91`), detección de jobs huérfanos por lease (`job_store.py:566`), `batch.py` y `mix_jobs` correctamente offloaded, upload directo a R2 con prefirmado, Demucs en proceso hijo con caché por manifiesto.

---

### 5.2 Frontend

| ID | Sev. | Hallazgo | Evidencia | Impacto | Solución | Compl. |
|---|---|---|---|---|---|---|
| FE-1 | P1 | `force-dynamic` en el layout raíz | `layout.tsx:172` | Toda la app, incluida la landing, se renderiza por request: sin ISR/CDN | Eliminarlo; `dynamic` solo donde haga falta | S |
| FE-2 | P1 | `MasteringProvider` montado en el layout raíz | `layout.tsx:240` → `MasteringContext.tsx:11` | La landing ejecuta `useMasteringWorkflow` (restore IDB + `getSession`) y arrastra `wavesurfer.js` al chunk compartido (`useMasteringWorkflow.ts:18` importa un valor de `StemSplitter.tsx`, que importa WaveSurfer) | Mover el provider a `/mezclas`; extraer constantes puras | M |
| FE-3 | P1 | `useStereoField`: 6 `setState` por frame y doble montaje | `useStereoField.ts:132-149,162,176,185-186,188`; `mezclas/page.tsx:179`; `MasteringCanvas.tsx:221` + `AnalysisSidebar.tsx:152` | ~60 renders/s de dos subárboles y 2 decodes del mismo WAV | Dibujar desde refs, publicar a ~8–10 Hz, una sola instancia | M |
| FE-4 | P1 | `GlobalAudioPlayer` suscrito al store completo y reasigna `audio.src` | `GlobalAudioPlayer.tsx:37,44-91,61-62` | Re-render global por tick; posible reinicio del audio al cambiar volumen/play | Selectores por campo; separar efectos; progreso por ref/DOM | S |
| FE-5 | P1 | El player fijo tapa el dock y el botón atrás móvil | `GlobalAudioPlayer.tsx:151` (`z-50`), `ModuleDock.tsx:231` (`fixed bottom-3 z-50`), `MobileMasteringView` (`bottom-36`) | Dock inaccesible en la franja inferior mientras hay audio | Token `--player-h` + padding global reactivo a `src` | S |
| FE-6 | P1 | `/mezclas` bundlea todos los paneles | `MasteringCanvas.tsx:5-14`; `AlbumMastering.tsx:7` (jszip) | Carga código de tabs que el usuario no abre | `next/dynamic` por tab | M |
| FE-7 | P2 | Landing 100% cliente con gsap + framer-motion estáticos | `LandingScreen.tsx:1-13`; `LandingHeader.tsx:6`; `BigGhostWithNotes.tsx:4-5` | Dos librerías de animación en el entry público | Secciones estáticas a Server Components; lazy del A/B | M |
| FE-8 | P2 | Loop de 60 fps incondicional en el A/B de la landing | `LandingABPlayer.tsx:385-386` | CPU/GPU continua incluso fuera de viewport | IntersectionObserver + pausa | S |
| FE-9 | P2 | `LibraryView` siempre montado → fetch con el modal cerrado | `mezclas/page.tsx:634`; `LibraryView.tsx:75,113`; `useTrackHistory.ts:82-87` | Query extra en cada visita y otra al abrir | Montar solo al abrir o `enabled` | S |
| FE-10 | P2 | `?track=` hace hasta 200 fetch seriales | `mezclas/page.tsx:138-147` | Deep link lento | `.eq("id", ...)` primero | S |
| FE-11 | P2 | Diccionarios i18n estáticos en el chunk raíz | `I18nContext.tsx:11-12` (~91 KB) | Peso en todas las rutas | `import()` de la locale activa | S |
| FE-12 | P2 | `MasteringContext` sin `useMemo` | `MasteringContext.tsx:11-13`; `useMasteringWorkflow.ts:1106` | Todo consumidor re-renderiza por cada tecla | Partir estado/acciones | M |
| FE-13 | `[HIPÓTESIS]` P2 | `getUser()` de Supabase en cada request, incluida `/` | `middleware.ts:5,17`; `lib/supabase/middleware.ts:42,59-63` | RTT extra en TTFB de la landing | Cortocircuitar rutas públicas; medir con `curl -w %{time_starttransfer}` | S |
| FE-14 | P2 | 2–3 decodes completos de WAV en `Player`, 2 en `MixWaveformAB` | `Player.tsx:359,404,503`; `MixWaveformAB.tsx:124`; `MixPanel.tsx:1087`; `AgentPanel.tsx:1415` | Decode en main thread y memoria proporcional al largo × instancias | Caché compartida de peaks | L |
| FE-15 | P3 | `<img>` en lugar de `next/image` | `LoginForm.tsx:137`; `RegisterForm.tsx:134`; `MasteringHeader.tsx:83` | Peso/CLS evitable | `next/image` | S |
| FE-16 | P3 | Fuga de blob URL en `mixTracks` (código muerto) | `client.ts:785` | Fuga si se cablea | Borrar o revocar | S |

**Lo que ya está bien (no tocar):** SSE con timeouts 15 s/35 s, abort y `reader.cancel()` en `finally` (`client.ts:1244-1360`); polling de `MixPanel` con AbortController + watchdog (`MixPanel.tsx:375-384,432-436`); backoff de `useProcessingProgress` (`useProcessingProgress.ts:52-53,136-162`); `Tone` diferido con `next/dynamic` (`DockTelemetryTile.tsx:9`); fuentes self-hosted; `useIsMobile` con `matchMedia` y render SSR-safe (`mezclas/page.tsx:384-389`); blob URLs revocadas en 5 sitios.

---

## 6. Hallazgos — UX/UI

### 6.1 Recorrido real del usuario

| Paso | Qué existe | Fricción | Sev. |
|---|---|---|---|
| 1. Entrada (`/`) | Landing rica, A/B demo, CTA | Es client-only y pesada (FE-7/FE-8) | P2 |
| 2. Importar (`/upload`) | DropZone + modal Manual/IA | El modal **no** ofrece Master/Mezcla/Stems: la elección real está en el dock de `/mezclas`. Se elige dos veces. | P1 |
| 3. Análisis | Análisis en background | Sin progreso visible real; `jobStatusUI` es UI muerta (`upload/page.tsx:112-135,206`) | P2 |
| 4. Selección de proceso | Dock de `/mezclas` | Convive con el modal del paso 2; dos fuentes de verdad | P1 |
| 5. Stems | `StemSplitter` + manifiesto | `catch` vacío en `StemSplitter.tsx:346-348`: fallo silencioso, sin retry | P2 |
| 6. Mezcla | `MixPanel`, A/B | Cancelar destructivo siempre visible y sin confirmación (`MixPanel.tsx:1146-1162`); descarga con `<a download>` cross-origin | P2 |
| 7. Mastering | `AgentPanel`, sidebar, mobile | Funciona; estados de carga correctos en download | — |
| 8. Reproducción/comparación | `Player`, `GlobalAudioPlayer` | La comparación con referencia está implementada pero **no cableada a ningún control** (`Player.tsx:645-662` vs `:750-812`) | P2 |
| 9. Descarga/biblioteca | `LibraryView` | Refresca bien; el player global tapa la paginación inferior | P1 |

### 6.2 i18n: paridad perfecta, cobertura rota `[CONFIRMADO]`

- `es.json` y `en.json` tienen **811 claves cada uno**: la paridad estructural está bien.
- Pero `useMasteringJob.ts` usa **5 claves que no existen en ninguno de los dos archivos**: `errors.masteringJobNoId`, `...Failed`, `...Poll`, `...Stale`, `...Submit` (`:148,198,210,236,253,302,311`). En inglés se filtran los fallbacks en español.
- Hay strings hardcodeados en `upload/page.tsx:119-131`, `mezclas/page.tsx:38-47`, `Player.tsx:20-33`, `MobileMasteringView.tsx:174,202`.
- **Voseo prohibido por `AGENTS.md`** presente en `es.json:216` ("compará"), `:736` ("Procesá"), `:737` ("Probá/reprocesá"), `ChatPanel.tsx:384` ("escribilo acá"), `LicenseGuard.tsx:249` ("Ingresá").

**Solución:** mover los strings, crear las 5 claves, normalizar a español neutro y agregar un test que valide que toda clave usada existe en ambos diccionarios. **Complejidad:** M.

### 6.3 Otros problemas de UX

| Sev. | Hallazgo | Evidencia | Fix |
|---|---|---|---|
| P1 | Modal no descartable con el CTA dentro del grid de tarjetas | `SelectWorkflowModal.tsx:154,311` (`canDismiss={false}`) | Sacar el CTA del grid; `Escape` y volver |
| `[HIPÓTESIS]` P1 | Un upload fallido podría abrir igual el modal de workflow | `useMasteringWorkflow` no re-lanza; `upload/page.tsx` abre en el handler | Abrir solo en éxito; error inline con retry |
| P2 | Colores crudos en vez de tokens | `SelectWorkflowModal` (emerald/amber/`bg-black/30`), `MixPanel` (`#30d158`, `#10b981`, `#ef4444`), `Player.tsx:306,908`, `LibraryView.tsx:512` | Mapear a `--accent-*`, `--bg-elevated`, `--border-subtle` |
| P2 | Upload inaccesible por teclado | `DropZone.tsx:114-172` (`div` clickeable sin `role`/`tabIndex`) | `<button>` real + `focus-visible` |
| P2 | Sliders sin etiqueta | seek/volumen del player; gain de stem (`StemSplitter.tsx:264`); buscador (`LibraryView.tsx:214`) | `<label>` + `aria-valuetext` |
| P2 | Capas flotantes apiladas en móvil y targets chicos | dock + player + back móvil; botones 28–36 px | Una sola barra inferior; targets ≥ 44 px |
| P3 | Rutas huérfanas `/voz` y `/lab` | sin enlaces en la nav; `voz/page.tsx` reimplementa DropZone con copy hardcodeado | Flag o enlace |
| P3 | Labels sin `htmlFor`; auto-cierre a 1.6 s; `aria-label` en español en UI inglesa | `ConsolidateMasterModal.tsx:209`; `GlobalAudioPlayer.tsx:152` | Pulido |

### 6.4 Flujo ideal propuesto (mínimo cambio, máximo impacto)

1. **`/`** → un solo CTA: "Cargar track".
2. **`/upload`** → DropZone (botón real) + validación + metadata → "Analizar".
3. **Análisis inline** con progreso real; si falla, error con "Reintentar" (nunca modal).
4. **`/studio/[trackId]`** → tres tarjetas: **Master · Mezcla · Stems**. Esto reemplaza el modal Manual/IA **y** el dock como fuentes duplicadas.
5. **Panel + Player A/B persistente** (Original/Master), acciones secundarias en un menú "…".
6. **Exportar** → formato + descarga + "Guardar en biblioteca" → **`/library`**.

---

## 7. Riesgos técnicos de producción

| Sev. | Riesgo | Evidencia | Mitigación |
|---|---|---|---|
| **P0** | Borrado arbitrario de disco por HTTP | `songstarter.py:308-319` | P0-1 |
| **P0** | Caída del servicio por Demucs en el loop | `splitter.py:47` | BE-1 |
| **P0** | OOM por upload sin límite real | `upload.py:38`; `main.py:58` | BE-5 |
| P1 | Acceso a audio de terceros por UUID | §4 P1-1 | Auth + ownership |
| P1 | Pérdida de audio tras redeploy | `upload.py:49-55` | Originales a R2 |
| P1 | Identidad compartida por fallback dev | `auth.py:106-110` | Fail-closed |
| P2 | Deriva de esquema: `tracks`, `masters`, `profiles`, `role_audit_logs` se usan pero **no tienen migración en el repo** | `supabase/migrations/*` solo cubre `dsp_jobs`, `sessions`, `projects`, `audio_assets`, `project_states`, `project_documents` | Versionar el esquema real |
| P2 | Sin rate limiting en LLM/CPU | §4 P2-3 | Límites |
| P3 | PII en logs de auth | `app/auth/callback/route.ts:27-30` | Redactar |
| P3 | `debug: True` por defecto; comparación de licencia no constant-time | `config.py:13`; `license.py:42,89` | Endurecer |
| `[PENDIENTE]` | RLS de `tracks`/`masters`/`profiles` no verificable desde el repo | ausencia de migraciones | Auditar en Supabase |

---

## 8. Calidad, tests y CI

| Sev. | Hallazgo | Evidencia |
|---|---|---|
| P2 | Suite de frontend en rojo: el mock usa `.insert()` y el código llama `.upsert().onConflict()`; el `catch` del código convierte el error en el `console.warn` que el test de éxito prohíbe | `logTrackEvent.test.ts:13-17` vs `trackStorageService.ts:696-704,714-716` |
| P2 | Cobertura: 21 archivos de test, **cero** para `app/**`, `middleware.ts`, `auth/callback`, `Player`, `MasteringCanvas`, `DropZone`; `auth.test.ts:4-10` es tautológico | inventario `*.test.ts(x)` |
| P2 | E2E: un solo spec, **no** en CI, y el `webServer` de Playwright no levanta el backend que el spec necesita | `e2e/tests/demo_flow.spec.ts`; `playwright.config.ts:29-36`; `studio-ci.yml` |
| P3 | TypeScript `strict: true`, sin `any`/`@ts-ignore` (1 coincidencia en grep); 11 `!` en archivos muertos | `tsconfig.json:7`; `audioEngine.ts`, `AudioProcessor.ts` |
| P3 | Los warnings de lint no coinciden entre documentos (31/33/41/50); 4 `eslint-disable react-hooks/exhaustive-deps` pueden ocultar closures obsoletos | `Player.tsx:479,547`; `MixWaveformAB.tsx:255`; `useStereoField.ts:195` |
| P2 | Validación de API incompleta: `/session/new` acepta `dict` crudo; upload valida solo la extensión, no magic bytes | `upload.py:127-128,30-35` |
| P2 | Código muerto real: `useAudioProcessor.ts` + `AudioProcessor.ts`, `ProjectContext`/`useProject`, `audioEngine.ts` (solo su test), `mixTracks` | grep de consumidores |
| P3 | `packages/contracts` (live_params) y `/lab`/`/voz` sin consumidores | dormido declarado |

**Baseline honesto de verificación (esta sesión):**

| Comando | Resultado |
|---|---|
| `bun run lint` | **0 errores**, 50 warnings |
| `bun run build` | OK |
| `bun run test` | **191 passed**, 3 fallidos (los 3 de `logTrackEvent.test.ts`) |
| Backend `pytest` | `[PENDIENTE]` — la documentación afirma 1634 passed; no se ejecutó (alcance read-only) |

---

## 9. Matriz de prioridades

### P0 — Antes de exponer el producto a tráfico público

| ID | Problema | Evidencia | Solución | Archivos | Dependencias | Riesgo impl. | Esfuerzo | Beneficio |
|---|---|---|---|---|---|---|---|---|
| P0-1 | Borrado/lectura arbitraria sin auth | `songstarter.py:308-319,171-193,249-305` | Validar id + contención de ruta + auth | `api/songstarter.py`, tests nuevos | Auth común | Bajo | S | Elimina el riesgo de destrucción de datos |
| P0-2 | Demucs bloquea el event loop | `splitter.py:47` | `run_in_executor` + gate, o 202 + job | `api/splitter.py` | `demo_guard` | Bajo | S | El servicio deja de caerse durante una separación |
| P0-3 | Upload sin límite real | `upload.py:38`; `main.py:58` | Stream a disco con contador; borrar el monkey-patch | `api/upload.py`, `main.py` | — | Medio | M | Evita OOM/DoS |
| P0-4 | Contenedor único + estado en proceso | `orchestrator/src/index.ts:32-33` | Enrutar por job/sesión; workers stateless | `apps/orchestrator`, `audiomind` | P1-3 | Medio | L | Permite escalar y reiniciar sin perder trabajo |

### P1 — Velocidad y estabilidad

| ID | Problema | Evidencia | Solución | Esfuerzo | Beneficio |
|---|---|---|---|---|---|
| P1-1 | Sesiones sin auth/ownership | §4 P1-1 | Auth + `owner_id` | M–L | Multitenencia real |
| P1-2 | Fallback dev en prod | `auth.py:106-110` | Fail-closed | S | Evita identidad compartida |
| P1-3 | Originales no durables | `upload.py:49-55` | Originales a R2 | L | Recuperación tras redeploy |
| P1-4 | `save_sessions`/`projects` sync en async | `session_store.py:145`; `projects.py:418` | `to_thread` / write-behind | M | Elimina el bloqueo más frecuente |
| P1-5 | `/jobs/master` y `/mix` sync | `jobs.py:100`; `mix.py:216` | `to_thread` o 202 | S | Evita 500/504 |
| P1-6 | Análisis fuera del gate | `demo_guard.py:42-44`; `mastering.py:88` | Rutear por el pool gated | S | Evita OOM por concurrencia |
| P1-7 | `force-dynamic` global | `layout.tsx:172` | Eliminar | S | Mejora TTFB de toda la app |
| P1-8 | `MasteringProvider` en el layout raíz | `layout.tsx:240` | Mover a `/mezclas` | M | Landing liviana, sin wavesurfer |
| P1-9 | Player tapa el dock | `GlobalAudioPlayer.tsx:151`; `ModuleDock.tsx:231` | Token `--player-h` + padding | S | Recupera navegación inferior |
| P1-10 | Player con selector global | `GlobalAudioPlayer.tsx:37,44-91` | Selectores por campo + efectos separados | S | Sin re-render por tick ni reinicio de audio |
| P1-11 | `useStereoField` a 60 Hz | `useStereoField.ts:132-188` | Refs + publicación a 8–10 Hz | M | Menos CPU y un solo decode |
| P1-12 | `/mezclas` bundlea todos los tabs | `MasteringCanvas.tsx:5-14` | `next/dynamic` por tab | M | Menos JS inicial |
| P1-13 | Flujo con dos entradas | `upload/page.tsx` + `ModuleDock.tsx` | Unificar en tarjetas de modo | M | Menos abandono |

### P2 — Experiencia y deuda

| ID | Problema | Esfuerzo | Beneficio |
|---|---|---|---|
| P2-1 | i18n: 5 claves faltantes + hardcodeos + voseo | M | Consistencia real ES/EN |
| P2-2 | Errores silenciosos en stems y upload | S | Recuperación del usuario |
| P2-3 | Comparación con referencia muerta | S | Funcionalidad prometida |
| P2-4 | Colores crudos vs tokens | M | Tema y contraste correctos |
| P2-5 | Accesibilidad de teclado y labels | S | Producto usable |
| P2-6 | Capas flotantes móviles | M | UX móvil |
| P2-7 | `LibraryView` y `?track=` con fetch innecesario | S | Menos latencia |
| P2-8 | i18n estático en el chunk raíz | S | Menos peso |
| P2-9 | `MasteringContext` sin memo | M | Menos re-renders |
| P2-10 | Caché de peaks de waveform | L | Decode una sola vez |
| P2-11 | CORS regex + rate limiting | M | Superficie de ataque menor |
| P2-12 | SSE 1 s / hilo | S | Más clientes por instancia |
| P2-13 | Idempotencia de mix | M | Menos CPU duplicada |
| P2-14 | Deriva de esquema Supabase | M | Esquema reproducible |
| P2-15 | Test en rojo + cobertura de rutas | M | Gate de calidad real |
| P2-16 | E2E en CI y autocontenido | S–M | Confianza en el flujo |
| P2-17 | Código muerto | S | Menos superficie |
| P2-18 | Observabilidad mínima | M | Diagnóstico en producción |
| P2-19 | Timeouts R2 + transferencias streaming | S | Menos hilos colgados |

### P3 — Escalabilidad y futuro

| ID | Problema | Esfuerzo | Beneficio |
|---|---|---|---|
| P3-1 | Rate limiting avanzado / cuotas por plan | M | Modelo de negocio |
| P3-2 | Generación de tipos desde OpenAPI | M | Menos deriva FE/BE |
| P3-3 | PWA / app nativa | L | Retención |
| P3-4 | RAG productivo | L | Diferenciación |
| P3-5 | Revivir Live Engine / motores espaciales | L | Solo si hay demanda validada |

---

## 10. Roadmap de 14 días

> Supuesto: 1 desarrollador full-time. Cada bloque cierra con `lint` + `build` + `test` y un commit convencional. Los días 13–14 son colchón de regresión y despliegue.

| Día | Bloque | Entregable verificable |
|---|---|---|
| **1** | P0-1 | SongStarter con auth + validación de ruta + test de path traversal. `DELETE` de `".."` devuelve 422. |
| **2** | P0-2 + P1-5 | Demucs, `/jobs/master` y ffmpeg fuera del event loop. Prueba: `/health` responde durante una separación. |
| **3** | P0-3 | Upload por streaming con límite real y magic bytes. Prueba: POST de 500 MB corta antes de bufferizar. |
| **4** | P1-2 + P1-1 (parte 1) | Auth fail-closed + dependencia de auth en `mastering`/`jobs`/`splitter`/`mix`/`upload`. |
| **5** | P1-1 (parte 2) | `owner_id` en sesiones + 404 para ajenas + tests de aislamiento. |
| **6** | P1-4 + P1-6 + P1-13 backend | `to_thread` en `save_sessions`/`projects`; análisis por el pool gated; SSE a 2–3 s. |
| **7** | P1-7 + P1-9 + P1-10 | Quitar `force-dynamic`; token `--player-h`; selectores del player. Medir TTFB antes/después. |
| **8** | P1-8 + P1-12 | `MasteringProvider` a `/mezclas`; tabs con `next/dynamic`. Comparar el JS inicial. |
| **9** | P1-11 + P2-10 (inicio) | `useStereoField` con refs; una sola instancia; caché de peaks para `Player`. |
| **10** | P1-13 + P2-1 + P2-2 | Flujo unificado en tarjetas de modo; 5 claves i18n; strings hardcodeados; voseo; errores con retry. |
| **11** | P1-3 | Originales a R2 + resolución local→R2 + prueba de reinicio. |
| **12** | P2-15 + P2-16 + P2-18 | Test de `logTrackEvent` corregido; vitest y Playwright en CI; request-id + access log + `/health` real. |
| **13** | P2-3 + P2-4 + P2-5 + P2-6 | Referencia cableada o eliminada; tokens de color; accesibilidad; capas móviles. |
| **14** | Regresión y despliegue | Suite completa verde, E2E en CI, deploy y medición de TTFB/bundle/latencia de jobs. |

**Criterio de salida de los 14 días:** ningún P0 abierto, ningún bloqueo de event loop en caminos críticos, suite de frontend verde y en CI, y un reinicio del contenedor que no rompe sesiones existentes.

---

## 11. Veredicto técnico (CTO)

**1. ¿En qué estado real está el proyecto?**
Es un MVP avanzado y funcional, con motores DSP genuinos y una UI con identidad. No es un prototipo. Pero está construido para "un usuario, un proceso a la vez": seguridad, durabilidad de audio, observabilidad y escalado están en estado embrionario.

**2. ¿Qué tan cerca está de una versión profesional?**
Para **producción segura con pocos usuarios**: 2 semanas (el roadmap de arriba). Para **SaaS profesional multi-usuario**: 6–8 semanas de trabajo enfocado. La distancia no es de features: es de higiene de producción.

**3. ¿Cuáles son los cinco mayores problemas?**
1. `DELETE /api/beat/{beat_id}` sin auth ni validación de ruta (borrado arbitrario).
2. Bloqueo del event loop en Demucs, DSP, PostgREST y ffmpeg con un solo worker.
3. Upload sin límite real → OOM/DoS.
4. Audio original no durable + contenedor único → pérdida y 404 tras reinicio.
5. Flujo UX con dos entradas, player que tapa navegación y errores silenciosos (más i18n con cobertura rota).

**4. ¿Qué está bien diseñado y no se debe tocar?**
El invariante neutral = bypass con SHA-256 pinneado; los jobs con lease/heartbeat; el SSE con timeouts y fallback; Demucs en proceso hijo con caché; el upload prefirmado a R2; el tema pre-paint; el backoff de progreso; los tokens de diseño.

**5. ¿Qué decisiones arquitectónicas hay que reconsiderar?**
- Un worker + un contenedor con estado en proceso.
- Sesiones identificadas por UUID sin ownership.
- Duplicación de caminos sync y async para las mismas operaciones.
- Providers de features montados en el layout raíz.
- Ausencia de cola durable (pero usar la tabla de jobs existente, no infraestructura nueva).

**6. ¿Qué haría primero si fuera el CTO?**
Cerrar el agujero de SongStarter el día 1. Sacar Demucs del loop el día 2. Poner el límite de upload el día 3. Es literalmente "no perder el servidor". Todo lo demás puede esperar una semana.

**7. ¿Qué evitaría desarrollar por ahora?**
Motores espaciales, perfiles vintage, Dolby Atmos, RAG productivo, revivir el Live Engine, app nativa, microservicios, Kubernetes, más agentes. Cualquier feature nueva antes de cerrar P0/P1 es deuda con interés compuesto.

**8. ¿Cuál es el plan para los próximos 14 días?**
El de §10: seguridad → bloqueos del loop → upload → auth/ownership → performance de frontend → flujo UX → durabilidad → CI y observabilidad → regresión y deploy.

**Recomendación final:** no integrar los 3 commits de `develop` a `main` como "listo para producción". Sí integrarlos como **preview** para seguir probando la UI. El producto merece producción; el código todavía no.

---

## Anexo A — Baseline de verificación

| Elemento | Valor |
|---|---|
| Rama auditada | `develop` @ `93b8890` |
| Lint frontend | 0 errores / 50 warnings |
| Build frontend | OK |
| Tests frontend | 191 passed / 3 failed (`logTrackEvent.test.ts`) |
| Tests backend | `[PENDIENTE]` — documentación afirma 1634 passed |
| E2E | No ejecutado; 1 spec; fuera de CI |
| Backend runtime | `[PENDIENTE]` — no se levantó el servidor |

## Anexo B — Cómo medir lo marcado como `[HIPÓTESIS]`

| Hipótesis | Medición |
|---|---|
| TTFB de la landing afectado por `force-dynamic` + `getUser()` | `curl -o /dev/null -s -w '%{time_starttransfer}\n' https://www.brikmusic.online/` con y sin cookie `sb-*`; comparar antes/después de P1-7. |
| Tamaño real del bundle | `next build` con `@next/bundle-analyzer` (requiere instalar el analyzer; hoy no está). |
| CPU de la landing por el loop de 60 fps | Chrome Performance, 10 s en `/` sin interactuar; comparar con el loop pausado. |
| Concurrencia real del backend | `scripts/profile_master_memory.py` (ya existe) emitiendo `/process` + `/metrics` + `/mix` en paralelo; registrar RSS y `dsp_executions` de `/api/demo/stats`. |
| Coste de prerender por upload | `GET /api/demo/stats` antes y después de un upload con `PRERENDER_MODE=all`. |
| Latencia de jobs largos | Tiempo entre `POST /jobs/*` y el evento SSE de `completed`, por tamaño de archivo. |
| Deriva de esquema Supabase | Comparar `supabase/migrations/` contra el esquema real del proyecto (`supabase db diff` o dashboard). |

## Anexo C — Información pendiente de verificación

- `[PENDIENTE]` Estado real de RLS en `tracks`, `masters`, `profiles`, `role_audit_logs` (no hay migraciones en el repo).
- `[PENDIENTE]` Resultado de la suite de backend (1634 passed es una afirmación documental).
- `[PENDIENTE]` Comportamiento real del SSE en la imagen desplegada del contenedor.
- `[PENDIENTE]` Historial de secretos: no se auditó el historial completo de git.
- `[PENDIENTE]` Métricas de producción (Vercel Analytics / Cloudflare) fuera del repositorio.
- `[PENDIENTE]` Avisos de seguridad de `next@16.2.11` y `react@19.2.4`; no se consultaron bases de advisories.

---

*Informe generado en modo auditoría read-only. Ningún archivo de código fue modificado, no se ejecutaron builds, tests, instalaciones, migraciones ni despliegues. Este documento es el único artefacto creado.*
