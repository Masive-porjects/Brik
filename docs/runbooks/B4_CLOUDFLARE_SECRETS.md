# Runbook B4-2 — Secretos del orchestrator en Cloudflare

> Bloque 4 · guía, **no ejecutada**. Los secretos nunca van en `wrangler.jsonc` ni en el repo. Se cargan con
> `wrangler secret put` por entorno. Develop y producción usan valores **distintos**.

## Lista de secretos

La fuente es `FORWARDED_ENV_KEYS` en `apps/orchestrator/src/container.ts`: el Worker solo reenvía al Container lo que
está ahí.

| Secreto | Develop | Producción | Notas |
|---|---|---|---|
| `AUDIOMIND_SUPABASE_URL` | proyecto develop (runbook B4-1) | `cugltenppujxjuesrqim` | |
| `AUDIOMIND_SUPABASE_SERVICE_ROLE_KEY` | service role de develop | service role de producción | nunca la anon key |
| `AUDIOMIND_R2_ENDPOINT` | endpoint de la cuenta | igual | |
| `AUDIOMIND_R2_ACCESS_KEY_ID` / `AUDIOMIND_R2_SECRET_ACCESS_KEY` | token **solo** `brikmaster-develop` | token **solo** `brikmaster-outputs` | un token por bucket (ver abajo) |
| `AUDIOMIND_OBJECT_KEY_SECRET` | aleatorio ≥ 32 caracteres | **otro** aleatorio ≥ 32 | sin él, todo upload con R2 da 502 |
| `GEMINI_API_KEY` | clave de develop | clave de producción | |

`AUDIOMIND_R2_BUCKET` y `AUDIOMIND_ENVIRONMENT` son `vars` en `wrangler.jsonc`, no secretos (producción:
`brikmaster-outputs`/`production`; `env.develop`: `brikmaster-develop`/`develop`).

## Pasos

1. Generar `AUDIOMIND_OBJECT_KEY_SECRET` (uno por entorno):
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Guardarlo en el gestor de contraseñas.
2. Crear tokens de R2 en el dashboard de Cloudflare → R2 → Manage API tokens: **Object Read & Write** limitado a un
   solo bucket. Uno para `brikmaster-develop` y otro para `brikmaster-outputs`. Revocar el token actual del `.env`
   local si tiene acceso a ambos.
3. Cargar en develop (desde `apps/orchestrator`):
   `npx wrangler secret put AUDIOMIND_OBJECT_KEY_SECRET --env develop` (repetir por cada secreto).
4. Cargar en producción **solo** cuando toque salir (runbook B4-5):
   `npx wrangler secret put AUDIOMIND_OBJECT_KEY_SECRET` (sin `--env` = producción; D1).
5. Verificar sin imprimir valores: `npx wrangler secret list --env develop` y `npx wrangler secret list`
   (listan solo nombres).

## Reglas

- Cambiar `AUDIOMIND_OBJECT_KEY_SECRET` en un entorno con datos cambia las claves R2 nuevas; las ya guardadas en
  sesiones siguen funcionando porque la clave completa se persiste. No rotarlo sin motivo.
- El `.env` local usa el token **solo develop** y `AUDIOMIND_R2_BUCKET=brikmaster-develop`. El guard D9 rechaza
  escrituras al bucket de producción fuera de producción.
