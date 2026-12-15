# Incidentes del flujo de prueba de 30 s (Nivel 1 a Nivel 5)

Estado: Fase 3 (S13) · Flag: `AUDIOMIND_PREVIEW_30S` · Feature: `odd/tasks/preview-30s.md` · Flujo: [`PREVIEW_30S_CONSISTENCIA.md`](../reference/PREVIEW_30S_CONSISTENCIA.md)

Flujo cubierto: **subida → análisis IA → prueba de 30 s → precalentamiento de presets → render completo → descarga**. Producción es un Worker de Cloudflare delante de **un solo** Container (`max_instances: 1`, `AUDIOMIND_MAX_CONCURRENT_DSP: "1"`) con las sesiones en memoria.

---

## 1. Clasifica el incidente

Elige el nivel más alto que se cumpla. Los tiempos son objetivos del equipo, no un SLA contractual.

| Nivel | Qué pasa | Primer aviso | Mitigación |
|---|---|---|---|
| **1 · Caída crítica** | Nadie puede subir, masterizar ni descargar. | 15 min | 1 h |
| **2 · Degradación grave** | Los renders fallan, o la descarga firmada **y** la descarga normal fallan para todos. | 30 min | 4 h |
| **3 · Función parcial** | Falla la prueba de 30 s o el precalentamiento; el flujo clásico (`/process` + `/download`) funciona. | 4 h | 1 día hábil |
| **4 · Menor** | Lentitud, un preset falla, textos o estados confusos. | 1 día hábil | Próxima entrega |
| **5 · Cosmético o consulta** | Detalle visual, pregunta de uso. | 3 días hábiles | Backlog |

---

## 2. Herramientas para confirmar

Corre los comandos de Wrangler desde `apps/orchestrator/`. `<url>` es la URL pública del backend (Worker).

| Herramienta | Comando | Qué te dice |
|---|---|---|
| Worker vivo | `curl <url>/__diag` | El orchestrator responde. |
| Contenedor vivo | `curl <url>/health` | FastAPI responde a través del Worker: `{"status": "ok", ...}`. |
| Carga del contenedor | `curl <url>/api/demo/stats` | `max_concurrent_dsp`, `dsp_executions` y `active_sessions` (sesiones en memoria). |
| Métricas por etapa | `curl -H "Authorization: Bearer <token de admin>" <url>/api/admin/stage-metrics` | Por etapa: `count`, `errors`, `error_rate`, `by_error_type`, `by_status_code`, `p50_ms`, `p95_ms`. Solo administradores (403 a los demás). |
| Logs en vivo | `npx wrangler tail` (producción) · `npx wrangler tail --env develop` | Líneas `stage {...}` y advertencias del backend. Si no ves los logs del contenedor ahí, revisa los logs del Container en el panel de Cloudflare (`observability` está activo en `wrangler.jsonc`). |

### Etapas medidas

Cada etapa deja **una** línea JSON: `stage {"stage": ..., "duration_ms": ..., "outcome": "ok"|"error", "error_type": ..., "status_code": ..., "session_id": ..., "preset_id": ...}`. Nunca incluye nombres de archivo, claves R2, URLs firmadas ni tokens.

| Etapa | Mide | Ruta |
|---|---|---|
| `upload` | Guardado del archivo, transcodificación, guardas, copia en R2 y registro de la sesión | `POST /api/upload` |
| `analysis` | Análisis IA en segundo plano después de la subida | (tarea de `upload`) |
| `preview.slice` | Recorte de 30 s del original o de un máster | `GET /api/session/{id}/preview/{tipo}` |
| `preview.warm` | Render completo de cada preset precalentado | `POST /api/session/{id}/preview/warm` |
| `master.render` | Render del máster de `/process` (cola + DSP) | `POST /api/session/{id}/process` |
| `download.stream` | Preparación de la descarga normal (rehidratación, MP3) | `GET /api/session/{id}/download/{formato}` |
| `download.url` | Preparación y firma de la URL de descarga | `GET /api/session/{id}/download-url/wav` |

Cómo leer el reporte:

- `since` cambió desde tu última lectura: **el contenedor se reinició** (las métricas y las sesiones viven en memoria).
- `by_error_type` cuenta la causa real cuando hay un `HTTPException` (por ejemplo `InputQcError`, `MemoryError`, `StorageError`).
- `p95_ms` alto con `errors` bajo: **cola**, no falla (ver §4.5).
- Un 413 por archivo demasiado grande no aparece en `upload`: lo corta el middleware antes de la ruta.

---

## 3. Respuesta por nivel

### Nivel 1 · Caída crítica

| Paso | Acción |
|---|---|
| Síntomas | La subida falla para todos; el studio no carga sesiones; nadie descarga. |
| Confirma | `curl <url>/__diag` y `curl <url>/health`. Si `/health` falla con `/__diag` vivo, el contenedor está caído. En `stage-metrics`, `upload` con `by_status_code` `502` (R2) o `503` (registro de sesión). |
| Primera acción | Contenedor caído: redeploy con `npm run deploy:prod`. R2 caído: §4.3. Deploy defectuoso: rollback a Railway (§4.6). |
| Escala | Al dueño del proyecto de inmediato. Avisa a los usuarios (§5). |

### Nivel 2 · Degradación grave

| Paso | Acción |
|---|---|
| Síntomas | Subir funciona, pero `master.render` falla para todos, o fallan juntas la descarga firmada y la descarga normal. |
| Confirma | `stage-metrics`: `master.render` con `error_rate` alto y `by_status_code` `500`; `download.url` y `download.stream` con errores a la vez. En `wrangler tail`, filtra `"outcome": "error"`. |
| Primera acción | Render: revisa `by_error_type` (`MemoryError` = saturación, §4.5). Descargas: un 404 «Session not found» tras un reinicio es §4.4 (lo responde la búsqueda de la sesión, antes de la etapa, así que no aparece en `stage-metrics`); si ambas descargas fallan por R2, §4.3. |
| Escala | Al dueño del proyecto antes de 1 h si no hay causa clara. |

### Nivel 3 · Función parcial

| Paso | Acción |
|---|---|
| Síntomas | La prueba de 30 s no suena o no carga, o los presets no terminan de precalentar. Elegir un preset con «Generar track completo» y descargar sigue funcionando. |
| Confirma | `stage-metrics`: errores en `preview.slice` o `preview.warm`, con `master.render` y `download.stream` sanos. |
| Primera acción | Apaga la prueba de 30 s (§4.1). El studio vuelve al flujo clásico. |
| Escala | Abre un issue con la etapa, `by_error_type`, `by_status_code` y un `session_id` de ejemplo. |

### Nivel 4 · Menor

| Paso | Acción |
|---|---|
| Síntomas | Esperas largas, un preset concreto falla, mensajes o estados confusos. |
| Confirma | `p95_ms` de la etapa afectada; `preset_id` en las líneas con `"outcome": "error"`. |
| Primera acción | Lentitud: §4.5. Un preset: reproduce con ese `preset_id` en develop. Textos: anota la pantalla y la clave i18n. |
| Escala | Issue normal en el backlog. |

### Nivel 5 · Cosmético o consulta

| Paso | Acción |
|---|---|
| Síntomas | Detalle visual o pregunta de uso. |
| Confirma | Reproduce en develop. |
| Primera acción | Responde con [`USER_MANUAL.md`](../manual/USER_MANUAL.md) o registra el detalle. |
| Escala | No aplica. |

---

## 4. Mitigaciones de este flujo

### 4.1 Apagar la prueba de 30 s

Con el flag apagado, `/preview/*` y `/download-url/wav` responden 404 y `GET /api/brik/features` informa `preview_30s: false`: el studio oculta el panel y usa el flujo clásico.

1. En `apps/orchestrator/wrangler.jsonc`, en `vars` del entorno afectado, deja `"AUDIOMIND_PREVIEW_30S": "false"` (o quita la variable: el valor por defecto es apagado).
2. Despliega: `npm run deploy:develop` o `npm run deploy:prod`.
3. Confirma: `curl <url>/api/brik/features` devuelve `"preview_30s": false`.

> [!IMPORTANT]
> Hoy `AUDIOMIND_PREVIEW_30S` **no está** en `FORWARDED_ENV_KEYS` de `apps/orchestrator/src/container.ts` ni en `src/env.ts`, así que el contenedor de Cloudflare nunca la recibe y el flag queda apagado. Para encenderlo (y para que este interruptor funcione) hay que agregar la clave en esos dos archivos.

### 4.2 Falla la descarga firmada

No requiere acción inmediata. Si `download-url/wav` responde 503, 404 o no contesta en 60 s, el studio usa solo la descarga normal (`/download/wav`). Revisa `download.url` en `stage-metrics`: si sus errores crecen y `download.stream` está sano, es Nivel 4; si las dos fallan, Nivel 2.

### 4.3 R2 no disponible

| Efecto | Dónde se ve |
|---|---|
| La subida responde 502 («The original could not be stored durably») | `upload` con `502` y causa de almacenamiento; log `code=R2_UPLOAD_FAILED` |
| La descarga firmada responde 503 | `download.url` con `503`; el studio usa la descarga normal |
| Un máster perdido con el contenedor no se puede rehidratar | `download.stream` con `404` |

1. Confirma el estado de R2 en Cloudflare.
2. Clasifica: si nadie puede subir, es Nivel 1.
3. No hay interruptor para trabajar sin R2 en producción: escala y comunica (§5) hasta que R2 vuelva.

### 4.4 Reinicio del contenedor: sesiones perdidas

Las sesiones viven en memoria; un reinicio (deploy, caída, falta de memoria) las borra. Las métricas también se reinician (`since` cambia).

1. Confirma: `active_sessions` bajo en `/api/demo/stats` y `since` reciente en `stage-metrics`.
2. Pide a los usuarios afectados que **vuelvan a subir el audio** (§5).
3. Si se repite, revisa `by_error_type` de `master.render` y `preview.warm` (`MemoryError`) y trátalo como §4.5.

### 4.5 Saturación del contenedor único

Hay un solo contenedor con un único espacio de DSP (`AUDIOMIND_MAX_CONCURRENT_DSP: "1"`): los renders esperan en fila. Cada preset precalentado es un render de la canción completa, así que 8 presets son 8 renders en esa misma fila.

1. Confirma: `p95_ms` de `master.render` y `preview.warm` sube con `errors` bajo.
2. Si los usuarios no llegan a generar su máster, apaga la prueba de 30 s (§4.1) para quitar los precalentamientos de la fila.
3. No subas `AUDIOMIND_MAX_CONCURRENT_DSP` ni `max_instances` como reacción: la instancia está dimensionada para un render a la vez y las sesiones y el fencing viven en la memoria de un solo proceso (decisión D8, [`docs/recovery/decisions.md`](../recovery/decisions.md)).

### 4.6 Rollback a Railway

El README del orchestrator ([`apps/orchestrator/README.md`](../../apps/orchestrator/README.md), fase 5) deja Railway encendido como rollback. El studio elige su backend con `NEXT_PUBLIC_API_URL` (`apps/studio/src/adapters/api/config.ts`).

1. Decide el rollback con el dueño del proyecto (Nivel 1 o 2 sin mitigación).
2. Apunta `NEXT_PUBLIC_API_URL` del studio a la URL de Railway y vuelve a desplegar el studio.
3. Confirma `curl <url de Railway>/health`.
4. Las sesiones de Cloudflare no pasan a Railway: los usuarios vuelven a subir el audio.

> [!NOTE]
> No hay un runbook paso a paso de este rollback en el repo; los runbooks de Railway están archivados en [`docs/archive/railway/`](../archive/railway/).

---

## 5. Comunicación al usuario

Mensajes cortos, en español neutro, sin detalles técnicos.

| Nivel | Mensaje |
|---|---|
| 1 | «BrikMasterStudio no está disponible en este momento. Estamos trabajando para resolverlo y te avisaremos cuando vuelva.» |
| 2 | «El mastering o la descarga fallan por ahora. Tu audio no se perdió; intenta de nuevo en unos minutos.» |
| 3 | «La prueba de 30 segundos está pausada. Puedes elegir un preset y generar el track completo como siempre.» |
| 4 | «Algunos procesos están tardando más de lo normal. Gracias por la paciencia.» |
| Reinicio (§4.4) | «Tuvimos un reinicio del servicio. Vuelve a subir tu audio para continuar.» |

Publica el aviso de cierre cuando la etapa afectada vuelva a `errors` estables y `p95_ms` normal.

---

## 6. Post-incidente

- [ ] Línea de tiempo: inicio, detección, mitigación y cierre.
- [ ] Nivel asignado y si fue el correcto.
- [ ] Etapa afectada con `by_error_type`, `by_status_code` y `p95_ms` antes y después (copia del reporte de `stage-metrics`).
- [ ] Causa raíz y por qué las métricas o los logs no la mostraron antes, si fue así.
- [ ] Mitigación usada (§4.x) y si funcionó como dice este documento.
- [ ] Usuarios afectados y mensaje enviado.
- [ ] Issues de seguimiento creados; este runbook actualizado si algo no coincidió.
