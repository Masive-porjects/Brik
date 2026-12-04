# Runbook B4-4 — Prueba con dos usuarios en un preview de Vercel

> Bloque 4 · checklist para el owner. Requisitos: B4-1, B4-2 y B4-3 hechos; el preview de Vercel apunta al Worker
> develop y al Supabase develop. Usar dos navegadores distintos (o uno normal y uno privado) con dos cuentas: **A** y
> **B**.

## Aislamiento entre usuarios

- [ ] A sube un audio y masteriza. B, con la URL de la sesión o del track de A, recibe 404 (nunca el audio de A).
- [ ] B no ve el track de A en su librería, y viceversa.
- [ ] B intenta `GET /api/projects/<id-de-A>` → 404.
- [ ] A cierra sesión: el Studio no muestra datos de A al siguiente usuario del mismo navegador.

## Flujo completo por usuario

- [ ] Subida → análisis → master con 2 presets → A/B → descarga WAV y MP3.
- [ ] Volver a un preset ya renderizado: se reproduce al instante y la descarga coincide.
- [ ] Mezcla (MixPanel) termina y se reproduce; recargar la página y volver a abrir el track.
- [ ] Stems: separar y reproducir un stem.
- [ ] Agente (BrikIA): una conversación con escalado a job.
- [ ] Álbum con 2 pistas (con sesión iniciada; hoy falla por falta de Bearer, ver backlog B3A U7).

## Concurrencia

- [ ] A y B masterizan a la vez: los dos terminan; ninguno ve el resultado del otro.
- [ ] A pide dos presets seguidos rápido: el reproductor termina en el último preset pedido.
- [ ] A hace reset mientras masteriza: tras el reset no aparece el master viejo.

## Persistencia

- [ ] Redeploy del Worker develop (reinicia el Container). A reabre su track: original, master y mezcla vuelven.
- [ ] Al día siguiente, A abre la librería y recupera su master.

## Qué anotar

Para cada fallo: hora, usuario, pantalla, `session_id` si aparece en la red, y la salida de
`npx wrangler tail --env develop` alrededor de esa hora.
