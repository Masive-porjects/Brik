# Prueba de 30 s: consistencia con el máster completo

> **Cambio del 2026-12-16 (decisión del owner):** el studio ya no precalienta los 8 presets sobre la canción completa. El usuario elige **un preset a la vez** de una lista, y `POST /session/{id}/preview/render` (o `POST /projects/{id}/preview/render`) masteriza **solo la ventana de 30 s** con los parámetros de ese preset. Es más rápido, pero la ventana mide su propio pico, EQ y loudness, así que el máster completo («Generar track completo», `/process`) puede sonar un poco distinto a la prueba. El render de ventana nunca toca los másters de la sesión y se guarda en caché por entrada, ventana y parámetros (`outputs/previews/{session_id}/`, 12 por sesión). Las rutas de recorte y precalentamiento descritas abajo siguen en el backend, pero el studio ya no las usa para los presets.

Estado: Fase 1 (backend) · Flag: `AUDIOMIND_PREVIEW_30S` (apagado por defecto) · Feature: `odd/tasks/preview-30s.md`, spec S4.

## Regla

**La prueba de 30 s es un recorte exacto del máster renderizado sobre la canción completa. Nunca es un render de la ventana sola.** Lo que el usuario escucha en la prueba y lo que descarga son los mismos bytes de un mismo archivo.

## Por qué no se renderiza solo la ventana

La cadena de mastering (`processing/engine.py`, `process_audio`) mide el buffer completo en varias etapas. Una ventana de 30 s produciría otros valores y, por lo tanto, otro sonido:

| Etapa | Qué mide sobre todo el buffer | Referencia |
|---|---|---|
| `gain_stage` | Pico de entrada → normaliza a −6 dBFS antes de toda la parte no lineal | `engine.py:1471` |
| Match EQ | Energía FFT por banda → ganancias de los PeakFilter | `engine.py:1600` |
| `target_lufs` | LUFS integrado → ganancia hacia el objetivo del preset | `engine.py:772`, `:2040` |
| `lift_cap_db` | Percentil 99 de picos por bloque → tope de subida | `engine.py:2046` |
| Techo apto para códec | Crest factor después del loudness | `engine.py:2061` |
| Limitador | Release derivado del crest factor global (no configurable) | `truepeak.py:112` |
| Exciter / tape / saturación | `_match_peak` al pico global de entrada | `engine.py:92` |
| Seguridad de fase y estéreo | Correlación de todo el buffer | `spatial.py:177`, `stereo_guard` |

Varias de estas medidas se toman a mitad de la cadena (después de comprimir), así que solo se pueden conocer renderizando la canción completa. Además, los filtros, compresores y el lookahead del limitador tienen estado en el tiempo.

## Cómo se conservan los parámetros

1. **El preset y las sugerencias de Brik IA viajan en `MasteringParameters`.** El studio arma los parámetros de cada preset (preset + plataforma + modo + deltas de Brik IA) y los envía igual a `POST /session/{id}/process?preset_id=` y a `POST /session/{id}/preview/warm` (un `params` por preset).
2. **El render queda guardado con sus parámetros.** `PresetMasterEntry.params` registra los parámetros exactos con los que se generó el archivo del preset (`models/audio.py`). Si la validación de LUFS reintenta con menor intensidad, `validation.retry_applied` lo deja registrado.
3. **La prueba recorta ese archivo.** `GET /session/{id}/preview/mastered?preset_id=&start=&duration=` corta hasta 30 s del archivo de la entrada del preset. Los headers `X-Preview-Start` y `X-Preview-Duration` informan la ventana real servida.
4. **La descarga entrega ese mismo archivo.** `/process` de un preset ya precalentado reutiliza la entrada (sin volver a renderizar) y `/download?preset_id=` sirve el mismo archivo.
5. **Un solo render por preset.** El precalentamiento y `/process` comparten el mismo *flight* (`_join_preset_flight`): si el usuario elige un preset que se está precalentando, se une a ese render en lugar de iniciar otro.
6. **El precalentamiento nunca cambia el máster activo.** Usa un token de fencing de solo entrada (`session_fencing.entry_only`): puede completar la entrada del preset y su clave en R2, pero no `mastered_path` ni `master_r2_key`. Un reset o un borrado de la sesión detiene la cola.
7. **«Generar track completo» aplica ese mismo máster (Fase 2, S10).** En el panel de prueba, la acción llama a `POST /session/{id}/process?preset_id=` (en un proyecto, `POST /projects/{id}/dsp/process?preset_id=`) con los parámetros del preset (`handlePresetSelect`). Como el preset ya está precalentado, `/process` reutiliza su entrada (CASE 2) sin volver a renderizar.
8. **La descarga del máster completo usa una URL firmada.** `GET /session/{id}/download-url/wav?preset_id=` tiene los mismos guardas que `/download` (sesión propia, solo administradores y licencia) y resuelve el archivo con `_resolve_master_file`. Si la entrada aún no tiene clave en R2, primero la sube con `_persist_master_to_r2` bajo un fence de solo entrada. Después responde `{url, filename, expires_in, size_bytes}`: el navegador descarga directo desde R2 y muestra su propio progreso. Sin R2, o si falla la subida o la firma, responde 503 y el studio usa la descarga de siempre (`/download/wav`, o `/projects/{id}/dsp/download/wav` en un proyecto), que no cambia. La ruta responde 404 mientras el flag está apagado.

## Sesión de invitado y proyectos

El panel de prueba funciona igual para un invitado (sesión demo) y para un usuario con sesión iniciada, cuya subida es un **proyecto** (S14). En producción `/mezclas` exige iniciar sesión, así que el caso normal es el proyecto. El studio arma la URL según el destino (`previewBase` en `features/preview/previewApi.ts`) y lee el estado por preset (`preset_masters`) con `studio.read()`, que en un proyecto es `GET /projects/{id}/dsp`.

| Sesión de invitado | Proyecto (sesión iniciada) |
|---|---|
| `GET /session/{id}/preview/{original\|mastered}` | `GET /projects/{id}/preview/{original\|mastered}` |
| `POST /session/{id}/preview/warm` | `POST /projects/{id}/preview/warm` |
| `GET /session/{id}/download-url/wav` | `GET /projects/{id}/download-url/wav` |

Las rutas de proyecto (`api/project_preview.py`) resuelven la sesión del proyecto con la misma dependencia que las demás rutas DSP del proyecto (`owned_project_session`: un proyecto ajeno o inexistente responde 404) y ejecutan el mismo código que su par de sesión (`serve_preview`, `queue_warm`, `deliver_url`). Los guardas son los del proyecto: el precalentamiento pide licencia, como `/dsp/process`; la URL firmada pide administrador y licencia, como `/dsp/download/{fmt}`. El flag se evalúa después de la propiedad. El cliente nunca recibe el id de la sesión: el archivo de la prueba se nombra con el id del proyecto. Las rutas de sesión no cambian (S9).

## Operación e incidentes

Cada etapa del flujo (subida, análisis, prueba de 30 s, precalentamiento, render completo y descargas) deja una línea de log `stage {...}` y alimenta el reporte solo para administradores `GET /api/admin/stage-metrics` (`services/stage_metrics.py`). Qué hacer ante una falla, del Nivel 1 al Nivel 5: [`INCIDENTES_PREVIEW_30S.md`](../runbooks/INCIDENTES_PREVIEW_30S.md).

## Límites conocidos

**Atajos de caché fuera de producción.** Antes de llegar a la entrada del preset, `/process` sirve primero un WAV de `prebuilt/` o del caché de pre-render (`prerender_mode="all"`, que es el valor por defecto del código). En esos entornos la descarga puede venir de ese atajo y no del máster precalentado. Producción no está afectada: el Dockerfile fija `AUDIOMIND_PRERENDER_MODE=on_demand` y `.dockerignore` excluye `prebuilt/`.

**Progreso compartido.** Mientras un precalentamiento renderiza, `session.progress` muestra el avance de ese render. Para el estado por preset, la UI debe leer `preset_masters[id].progress`.

**Clave R2 vieja ante un fallo de subida (previo a esta feature).** Si un preset se vuelve a renderizar, su `r2_key` anterior se conserva hasta que termina la nueva subida. Si esa subida falla mientras ese preset es el máster activo, `master_r2_key` puede quedar apuntando a los bytes anteriores. Requiere una caída de R2. Pendiente.

**Parámetros distintos sobre un máster existente (previo a esta feature).** `/process?preset_id=X` reutiliza la entrada completada de `X` aunque los parámetros pedidos sean otros (CASE 2 de `_process_preset_on_demand`, `api/mastering.py`). Por eso, aplicar las sugerencias de Brik IA sobre un preset que ya tiene máster puede devolver el máster anterior sin esos ajustes. `PresetMasterEntry.params` permite detectarlo comparando los parámetros guardados con los pedidos; la corrección queda pendiente de decisión.

**URL firmada tras un redeploy.** Si el archivo local del máster se perdió, `/download-url/wav` primero lo baja de R2 (igual que `/download`) para conservar la misma precedencia y los mismos errores, y recién después firma la clave. Es un costo de una sola vez por contenedor.

**Clave R2 vieja durante un nuevo render.** La URL firmada apunta a la clave de la entrada. En la ventana descrita arriba (clave anterior conservada hasta que termina la nueva subida), la URL puede apuntar a los bytes anteriores, igual que la rehidratación. Requiere volver a renderizar un preset que ya tenía máster.
