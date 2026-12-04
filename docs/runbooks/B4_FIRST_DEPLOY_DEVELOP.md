# Runbook B4-3 — Primer `deploy:develop` y una sola instancia de Container

> Bloque 4 · guía, **no ejecutada**. Requisitos: runbooks B4-1 (Supabase develop) y B4-2 (secretos de develop).

## Por qué importa una sola instancia

El fencing de sesiones (`services/session_fencing.py`) y las sesiones viven **en memoria**. Con dos Containers, cada
uno tiene su propio fence y su propia sesión: un reset en uno no detiene un render en el otro. D8: RB-7 durable es
requisito antes de escalar a más de una instancia.

Hoy la instancia única sale del código, no de la configuración: `apps/orchestrator/src/index.ts:32` enruta todo a
`env.DSP.idFromName("dsp-smoke")`, un solo Durable Object y por lo tanto un solo Container. `wrangler.jsonc` **no**
fija `max_instances`. Recomendación (decisión del owner): añadir `"max_instances": 1` a ambos bloques `containers`
para que la configuración también lo garantice.

## Pasos

1. Rama al día y checks verdes: `cd apps/orchestrator && npm run typecheck`; backend `pytest`, `ruff`, `mypy`.
2. Confirmar las vars de develop en `wrangler.jsonc` → `env.develop.vars`: `AUDIOMIND_R2_BUCKET=brikmaster-develop`,
   `AUDIOMIND_ENVIRONMENT=develop`, `AUDIOMIND_SESSION_TTL_MINUTES=0`, `AUDIOMIND_MAX_CONCURRENT_DSP=1`.
3. Desplegar **solo** con el script (D1): `npm run deploy:develop`. Nunca `wrangler deploy` a secas.
4. Anotar la URL del Worker develop (`waveai-orchestrator-develop.<subdominio>.workers.dev`).

## Verificación

- [ ] `curl https://<worker-develop>/health` → 200.
- [ ] `npx wrangler containers list` muestra la aplicación `waveai-orchestrator-develop-dspcontainer`.
- [ ] El dashboard de Cloudflare → Workers → Containers → la aplicación de develop → instancias muestra **una**
      instancia tras varias peticiones seguidas desde dos navegadores (`npx wrangler containers info <id>` da el detalle).
- [ ] `npx wrangler tail --env develop` durante una subida: no aparece `Refusing to write to the production bucket`
      (si aparece, el entorno está mal declarado).
- [ ] Un master desde el Studio de preview deja un objeto en `brikmaster-develop` y ninguno en `brikmaster-outputs`.
- [ ] Reiniciar el Container (redeploy) y reabrir la sesión: el master vuelve desde R2 (rehidratación).

## Si algo falla

- 502 en uploads: falta `AUDIOMIND_OBJECT_KEY_SECRET` en develop.
- 503 en jobs: Supabase develop no responde o falta la service role.
- Más de una instancia: no seguir; revisar el enrutado de `index.ts` antes de abrir el preview a nadie.
