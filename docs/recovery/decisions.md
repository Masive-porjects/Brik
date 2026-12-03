# Decisiones de recuperación

## D1 — Nunca se usa `wrangler deploy` a secas (R1.22h, 2026-12-03)

**Decisión:** el orchestrator (`apps/orchestrator`) se despliega solo con los scripts de `package.json`:

| Script | Comando | Destino |
|---|---|---|
| `npm run deploy:develop` | `wrangler deploy --env develop` | Worker `waveai-orchestrator-develop`, bucket `brikmaster-develop` |
| `npm run deploy:prod` | guard + `wrangler deploy` | Worker `waveai-orchestrator` (producción) |
| `npm run deploy` | se niega a ejecutar | — |

`deploy:prod` exige escribir el nombre exacto del Worker (`waveai-orchestrator`). En una ejecución no interactiva
(CI, agentes) exige `CONFIRM_PROD_DEPLOY=waveai-orchestrator`; sin eso termina con error y no despliega nada.

**Por qué:** en `wrangler.jsonc` el nivel superior **es producción**. Un `wrangler deploy` sin `--env` desde
cualquier rama, incluida develop, sobrescribe el Worker de producción. Antes de R1.22h, `develop` ni siquiera
tenía `env.develop`, y el README del orchestrator describía `npx wrangler deploy` como "deploy a preview".

**Cómo aplicarlo:** cualquier persona o agente que despliegue el orchestrator usa estos scripts. Un runbook o un
prompt que diga `wrangler deploy` sin `--env develop` está mal y se corrige.

## D2 — El janitor de TTL está apagado en develop (R1.22h, 2026-12-03)

`env.develop` fija `AUDIOMIND_SESSION_TTL_MINUTES="0"`. Con 0, el backend no arranca el hilo del janitor y
`touch()` y `prune_expired_sessions()` no hacen nada (`config.py`, `services/demo_guard.py`, `main.py`). Hoy el
janitor borra sesiones con dueño (archivos, memoria y fila en Postgres); se vuelve a encender solo después de
R1.22b, que separa evicción de caché de borrado persistente. Producción sigue con 60 (ver backlog).
