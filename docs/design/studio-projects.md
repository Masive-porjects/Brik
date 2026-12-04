# Diseño: Studio → Projects → Jobs

> Bloque 3A U7 · 2026-12-04 · rama `integration/r1-22` · **documento, sin implementar** (salvo la fase 1, en la rama
> descartable `feature/studio-projects`). Evidencia del inventario: `path:línea` relativos a `apps/studio/src`
> (Studio) y `apps/audiomind/src/audiomind` (backend). Abreviaturas: CL = `adapters/api/client.ts`,
> UMW = `features/mastering/hooks/useMasteringWorkflow.ts`, TSS = `features/tracks/services/trackStorageService.ts`.

## 1. Resumen

Hoy el Studio vive en **dos mundos de identificadores** conectados a medias:

- **Mundo sesión (backend):** `session_id`, sesión en memoria + tabla `sessions` (o `sessions.json`). Todo el DSP
  (master, presets, mezcla, stems, agente, álbum, beats) va por `session_id`.
- **Mundo track (Supabase):** `trackId` en `tracks`, `masters`, `track_events`. Es la librería del usuario.

`projects` y `audio_assets` existen, pero el Studio solo los usa como **envoltorio de almacenamiento del original**:
ninguna pantalla de DSP los consume. El único puente `trackId → session_id` es `sessionStorage`/IndexedDB del
navegador (`waveai-track-session-<trackId>`, UMW `:261-277`), así que se pierde al cambiar de navegador o de equipo.

**Recomendación:** el **proyecto** pasa a ser la unidad que ve el usuario. Los **assets** (original, master por preset,
mezcla, stems) son su contenido durable en R2 + Supabase. La **sesión DSP** queda como un **detalle interno y
reconstruible** del backend, ligada a un proyecto. Los **jobs** producen assets. El cliente deja de conocer
`session_id`, `trackId`, `r2_key` y blobs.

## 2. Inventario: pantallas y flujos de hoy

| Flujo | Dónde | Identificadores | Backend que llama | Supabase directo desde el navegador | Audio en el cliente | Qué sobrevive |
|---|---|---|---|---|---|---|
| Upload | `/upload`, UMW `handleFileSelected` `:332-519` | `trackId` (UUID del cliente `:351`) + `session_id` | Con sesión iniciada: `POST /projects`, `POST /projects/{id}/assets/presign`, PUT a R2, `PATCH /projects/{id}/assets/{aid}` (TSS `:158-201`). Todos: `POST /upload` (CL `:199`), polling `GET /session/{id}` | `tracks` upsert con `storage_path = "r2:<r2_key>"` (TSS `:206-249`), `track_events` | — | Original en R2 **dos veces** (asset del proyecto + `original_r2_key` de la sesión, `api/upload.py:146-157`) |
| Mastering (presets, A/B) | `/mezclas`, UMW `handleProcess` `:565`, `handlePresetSelect` `:640` | `session_id` | `POST /session/{id}/process`, `/reset`, `GET /session/{id}/audio/{original,mastered}?preset_id=` | `masters` insert + Storage `audio-masters` en **cada clic de preset** (UMW `:529-562`), `tracks.draft_*` (autosave) | `blob:` vía `useAuthorizedMediaUrl` (`adapters/api/authMedia.ts:23-43`) | Master en R2 vía `master_r2_key`; caché de presets solo en memoria del cliente |
| Referencia ("Crudo") | `Player.tsx:659` | `session_id` | `POST /session/{id}/reference/{preset}`, `GET .../audio/reference/{preset}` | — | blob | Solo disco local del Container |
| Mezclas | `MixPanel.tsx:453-529` | `session_id`, `job_id` (solo en estado React) | `POST /jobs/mix/{sid}`, `GET /jobs/mix/{job_id}`, `GET /session/{id}/audio/mix` | — | URL prefirmada de 15 min en estado React, **sin re-firma** | Mezcla en R2 (`mix_r2_key`); el `job_id` se pierde al recargar |
| Stems (splitter) | UMW `handleStemSplit`, `StemSplitter.tsx:400` | `session_id` | `POST /session/{id}/split`, `GET /session/{id}/stem/{name}`, `GET /session/{id}/stems-manifest` | — | blob / object URL | **Solo disco local**: se pierden al reiniciar el Container |
| Agente (BrikIA) | `AgentPanel.tsx` | `session_id`, `job_id` | `POST /agent/chat`, `POST /jobs/agent/{sid}`, SSE `/jobs/agent/{id}/events` | — | URLs prefirmadas en estado React (caducan a los 15 min) | Chat en `localStorage` por `session_id`; `activeStemJobId` persiste pero nadie lo retoma |
| SongStarter | `SongStarter.tsx` | `session_id` vacío (`POST /session/new`) + `beat_id` | `/session/{id}/beat/*`, `/beat/save`, `/beats`, `DELETE /beat/{id}` | — | blob (`blobCache.ts`) | Beats en `projects_dir` del disco local: **se pierden al reiniciar** |
| Descargas | UMW `:791-936`, `AgentStemStack.tsx:407`, `AlbumMastering.tsx:169` | `session_id` | `GET /session/{id}/download/{wav,mp3}` | otro `masters` + Storage por descarga | blob + clic | Master de librería: URL firmada de Supabase de 1 h por clic (TSS `:572-609`) |
| Librería | `LibraryView.tsx:91`, `useTrackHistory` | `trackId` | `GET /projects/{pid}/assets/{aid}/download` para abrir un original `r2:` | `tracks.select("*, masters(*)")` (TSS `:254-297`), borrado de `tracks`/`masters` (deja huérfanos proyecto y assets) | — | Todo lo de Supabase; abrir un track **re-sube el original** y crea un `session_id` nuevo (tercera copia en R2) |
| Álbum | `AlbumMastering.tsx` | un `session_id` por pista | `POST /album/negotiate`, `/album/process` **sin Bearer** (`adapters/api/album.ts:78,93`) | — | blob | Nada en Supabase. Con sesión iniciada devuelve 404 (bug) |
| Projects UI | `features/projects/ProjectContext.tsx`, `store/projectDocumentStore.ts` | `project_id` | `/projects/{id}/state`, `/document` | — | — | **Dormida**: ningún layout la importa |
| Landing A/B | `LandingABPlayer.tsx:248` | — | — | — | MP3 estáticos | — |

**Hallazgos del inventario que afectan al diseño:**

1. El álbum con sesión iniciada no funciona (fetch sin Bearer).
2. `submitMasterJob` sigue llamando a `/jobs/master`, una ruta eliminada; `useMasteringJob` es código muerto.
3. `app/api/tracks/[id]/download/route.ts` usa service-role sin chequeo de auth. Nadie lo llama, pero está expuesto.
4. Cada clic de preset crea una fila en `masters` y un objeto en Supabase Storage.

Los cuatro están en el backlog (B3A U7).

## 3. Modelo objetivo

```
Usuario ─1:N─ Proyecto ─1:N─ Asset (original | master[preset] | mix | stem[name])
                 │                 ▲
                 │                 │ produce (lineage: source_asset_id)
                 └─1:N─ Job ───────┘
                 │
                 └─0..1─ Sesión DSP (caché interna del backend, reconstruible)
```

- **Proyecto** (`projects`): lo que lista la librería y lo que abre `/mezclas?project=<id>`. Dueño `user_id`, RLS.
- **Asset** (`audio_assets`): cada archivo de audio durable. `kind` + `stem_name`, `media_hash`, metadatos técnicos,
  `r2_key` **solo en el servidor**. Faltan columnas aditivas: `preset_id` (master por preset) y `source_asset_id`
  (de qué original sale).
- **Job** (`dsp_jobs`): toda operación larga (master, mezcla, stems, agente). Entrada: `project_id` + ids de assets.
  Salida: ids de assets. El cliente guarda el `job_id` en el estado del proyecto para retomarlo tras recargar.
- **Sesión DSP:** el backend la crea o recupera **a partir del asset original del proyecto**, sin que el navegador
  re-suba nada. Vive en memoria y en `sessions` (`payload.project_id`), y se puede tirar: con el original en R2 y el
  análisis en `project_states` se reconstruye.

### Opción recomendada (A): la sesión DSP es un detalle interno ligado al proyecto

- **Pros:** reutiliza todo el motor actual (fencing, rehidratación desde R2, presets, single-flight); migración
  incremental pantalla por pantalla; el contrato con el cliente se simplifica sin reescribir el DSP; los tests
  existentes siguen valiendo.
- **Contras:** se mantienen dos capas de estado (sesión + proyecto) que hay que alinear; la sesión sigue siendo en
  memoria con un solo Container (D8); hace falta un mapeo `proyecto → sesión` en el backend.

### Alternativa (B): eliminar la sesión; cada operación es un job sin estado sobre assets

- **Pros:** modelo más simple a largo plazo; escala a varios Containers sin fencing en memoria; cada resultado es un
  asset desde el principio.
- **Contras:** reescribe el núcleo del DSP (análisis, presets, A/B, referencia, agente dependen de la sesión); cada
  clic de preset pagaría descarga + análisis o necesitaría otra caché; pierde la latencia del A/B actual; es un
  proyecto grande, no una serie de fases pequeñas.

**Recomendación: A ahora, con la sesión cada vez más fina.** B queda como evolución cuando haga falta más de un
Container. Esa evolución coincide con el requisito de RB-7 durable (D8).

## 4. Persistencia

| Dónde | Qué | Durabilidad |
|---|---|---|
| Supabase (`projects`, `audio_assets`, `project_states`/`project_documents`, `dsp_jobs`, `sessions`) | identidad, propiedad (RLS), metadatos de assets, estado de edición (preset activo, parámetros, ajustes de mezcla, jobs en curso), historial de jobs | durable (plan Free sin backups: ver backlog B4) |
| R2 (`brikmaster-outputs` en producción, `brikmaster-develop` en develop) | todos los bytes de audio: original, masters por preset, mezclas, stems; claves opacas por dueño | durable; borrado apagado (D7) |
| Container (disco local + memoria) | sesión DSP, copias locales de trabajo, renders temporales | caché: se pierde al reiniciar y se reconstruye desde R2 + Supabase |

**Un usuario que vuelve días después (también tras un reinicio del Container):**

1. La librería lista `GET /projects`, solo los suyos.
2. Abre `/mezclas?project=<id>`; `GET /projects/{id}` devuelve los assets (ids, kind, preset) y el estado de edición.
3. El reproductor pide `GET /projects/{id}/assets/{aid}/download`, que devuelve una URL firmada corta. Si la URL
   devuelve 403 o caduca, el cliente la vuelve a pedir.
4. Para una operación DSP, el cliente llama `POST /projects/{id}/session` (fase 1). El backend reutiliza la sesión
   viva del proyecto o crea una nueva desde el original en R2 y recupera el análisis de `project_states`.
5. Un job en curso al reiniciar termina en `error` por lease vencido. El cliente ve el `job_id` en el estado del
   proyecto y ofrece "Reintentar".

## 5. Qué se elimina al final

- `session_id` y `trackId` en el cliente: `waveai-track-session-*`, `waveai-active-session` y el `localStorage` del
  agente por sesión. Se reemplazan por `project_id`.
- `r2_key` en respuestas de proyectos (`PresignOut`, `AssetOut`, `AssetDownloadOut`, `api/projects.py:164,185,207`) y
  `tracks.storage_path = "r2:<key>"`. Se reemplazan por ids de asset (D7 lo mantenía "hasta el bloque 3").
- URLs `blob:` del reproductor. Se reemplazan por URLs firmadas con re-firma ante 403.
- Escrituras en `tracks`/`masters`/`track_events` y en los buckets de Supabase Storage `audio-masters`/`audio-originals`.
  Quedan en solo lectura para el legado y después se migran.
- La re-subida del original al abrir desde la librería y la doble copia en R2.
- `useMasteringJob`, `submitMasterJob` y las funciones del cliente sin backend (`downloadAlbumZip`, `getAlbumReport`).

## 6. Plan por fases

Cada fase es un PR chico con sus tests, y el sistema queda usable después de cada una.

| Fase | Alcance | Tests | Criterio de aceptación |
|---|---|---|---|
| **F1 (backend)** Sesión ligada a proyecto | `POST /api/projects/{id}/session`: valida dueño (RLS), toma el asset original del proyecto, crea o reutiliza la sesión DSP **sin re-subida** (`original_r2_key` = clave del asset), `owner_id` del usuario y `project_id`/`asset_id` en la sesión; lanza el análisis | dueño ok → 201 con `session_id`; segunda llamada → misma sesión; proyecto ajeno → 404; proyecto sin original → 409; original ausente en R2 → 502 sin sesión huérfana; la sesión no expone `r2_key` | El Studio puede abrir un proyecto sin re-subir el audio; no se crea una segunda copia en R2 |
| F2 Upload por proyecto | El upload con sesión iniciada usa F1 en vez de `POST /upload`. El guest sigue con sesión demo | e2e de upload; un solo objeto en R2 por subida | Desaparece la doble copia |
| F3 Masters y mezclas como assets | Cada master publicado y cada mezcla se registran como asset (`preset_id`, `source_asset_id`; migración aditiva); `GET /projects/{id}` los lista | publicar → fila de asset; republicar el mismo preset → misma fila actualizada, sin duplicados; fencing: un render obsoleto no registra asset | Un master de hace días se reproduce tras reiniciar el Container |
| F4 Contrato sin `r2_key` | Respuestas de proyectos solo con ids de asset; descarga por id con URL firmada; el cliente re-firma ante 403 | contrato (sin `r2_key` en ninguna respuesta); re-firma en vitest | Ninguna clave de R2 llega al navegador |
| F5 Librería por proyectos | La librería lista proyectos; un backfill (script con dry-run) crea proyectos para `tracks` legacy | backfill idempotente; RLS por dueño | La librería abre proyectos sin `trackId` |
| F6 Jobs por proyecto | Mezcla, agente y stems toman `project_id`; el `job_id` en curso queda en `project_states`; al recargar se retoma | recarga a mitad de job → el cliente reanuda el polling | Un job no se pierde al recargar |
| F7 Stems y beats durables | Stems y beats se suben a R2 como assets | reinicio del Container → stems siguen disponibles | Nada del usuario vive solo en disco local |
| F8 Limpieza | Se retiran `session_id`/`trackId` del cliente, escrituras a `tracks`/`masters`/Storage y código muerto | suites completas + e2e | El cliente solo conoce `project_id`, `asset_id` y `job_id` |

**Estado de F1:** implementada en la rama `feature/studio-projects` (`api/project_sessions.py`, pruebas en `tests/test_project_sessions.py`). Además de los criterios de la tabla: un original cuya subida no se confirmó (`media_hash` vacío) responde 409; si la sesión no se puede persistir, responde 503 y se revierte; el análisis solo publica si la sesión no se reseteó. Ninguna pantalla del Studio la usa todavía (F2).

**Restricción de Supabase:** la base `cugltenppujxjuesrqim` es producción compartida (D5). Las migraciones de F3 en
adelante se escriben en el repo pero **no se aplican** hasta que exista el proyecto develop separado (bloque 4) o el
owner lo autorice con respaldo previo.

## 7. Riesgos

- **Dos fuentes de verdad durante la transición** (`tracks` y `projects`): hace falta el backfill de F5 y un periodo
  en que la librería lea ambas.
- **Coste de R2** si cada clic de preset se convierte en asset: conviene un asset por preset (se sobrescribe), no uno
  por clic.
- **Un solo Container** (D8): la sesión en memoria y el fencing no escalan. La alternativa B o RB-7 durable resuelven
  el escalado.
- **Base compartida con producción** (D5): cualquier migración de este plan toca usuarios reales.
- **Flujo guest:** sin cuenta no hay proyecto. Si el demo sigue con sesión anónima, hay dos caminos de código.

## 8. Preguntas abiertas para el owner

1. ¿Opción A (sesión interna ligada al proyecto) o B (jobs sin sesión)? La recomendación es A.
2. ¿La librería migra a `projects` con backfill de los `tracks` existentes, o los tracks legacy quedan solo lectura?
3. ¿Cada preset renderizado se guarda como asset durable, o solo el que el usuario consolida o descarga?
4. ¿El modo guest/demo sigue siendo solo sesión (sin proyecto), o se crea un proyecto anónimo temporal?
5. Álbum: ¿un proyecto por álbum con N originales, o un proyecto por pista agrupado por álbum?
6. SongStarter: ¿los beats pertenecen a un proyecto o son una colección aparte del usuario?
7. ¿Qué hacemos con los 0.36 GB de Supabase Storage (`audio-originals`, `audio-masters`)? ¿Migrarlos a R2 en F5?
8. ¿Se borra un proyecto con sus objetos en R2 (requiere retención, D7) o solo se oculta?
