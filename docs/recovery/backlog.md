# Backlog de recuperación

| ID | Tema | Detalle | Origen |
|---|---|---|---|
| R1.24 | Tiers en backend | El backend no tiene tiers (Basic/Premium/Admin). Cuando existan, deben derivarse del usuario autenticado en el servidor, nunca de un valor enviado por el cliente. | Cierre R1.22 |
| — | ~~ruff I001 en `api/jobs.py`~~ | Resuelto en R1.22f al reordenar los imports de `api/jobs.py`. | Cierre R1.22 |
| — | 38 errores de mypy preexistentes | `mypy src` reporta 38 errores en 11 archivos, idénticos en `90931a46` (incluye stubs faltantes de boto3 y `dict` sin parámetros en `api/mastering.py` y `models/audio.py`). | Cierre R1.22 |
| R1.24 | Retirar `X-License-Key` | Es un secreto compartido que el usuario escribe en `LicenseGuard`, no una identidad. Retirarlo cuando existan tiers y los privilegios salgan del usuario autenticado. | R1.22f |
| R1.22b | Janitor activo en producción | El Worker `waveai-orchestrator` (prod, `ad6afe1`) corre con `AUDIOMIND_SESSION_TTL_MINUTES=60`: el janitor borra sesiones con dueño inactivas >60 min. Develop queda en 0 (D2). Corregido en código por R1.22b (el TTL solo poda sesiones `is_demo` sin dueño); producción sigue expuesta hasta que se despliegue. | R1.22h |
| Slice 2 | Evicción de caché local de sesiones con dueño | Tras Slice 2: evicción de caché local (disco/memoria) para sesiones con dueño solo si `original_r2_key` está confirmado en R2. Hasta entonces las sesiones con dueño no se desalojan. | R1.22b |
| — | Probes al flujo de projects | Migrar `master_probe.py`, `master_full_flow_probe.py` y `e2e_flow_probe.py` al flujo `POST /projects/{id}/jobs/master` ANTES de la validación alojada. | R1.22f |
| — | `GEMINI_API_KEY` en develop | Falta en el Worker `waveai-orchestrator-develop`. Se configura cuando se valide el panel LLM; la pone el owner con `wrangler secret put`. | R1.22h |
| — | Migración `v1-develop` | Se verifica en el primer `deploy:develop` (un rechazo de migración no es destructivo). No hace falta consultar la API. | R1.22h |
| — | Heredar el demo al iniciar sesión | Idea de producto: al iniciar sesión, reclamar la sesión anónima del navegador (asignarle `owner_id`). Hoy D4 lo impide; requiere un mecanismo de prueba de posesión, no solo el `session_id`. | R1.22e (D4) |
| — | Filas legacy sin dueño | Filas legacy `owner_id` NULL + `is_demo` False: se conservan y quedan cerradas (R1.22j: `require_owner` responde 404 a anónimos y a usuarios con sesión). Limpieza o reasignación manual futura con revisión. | R1.22b, R1.22j |
| — | Runbook de rotación R2 para Cloudflare | `R2_CREDENTIAL_ROTATION.md` se archivó con Railway (sus pasos 3 y 6 actualizan Railway). Falta la versión con `wrangler secret put --env <env>` por Worker. | R1.22g |
| — | Referencias Railway restantes | Comentarios históricos de medición (RAM 1 GB/8 GB) en `src`, comentarios del `Dockerfile` y migraciones SQL ya aplicadas (no se tocan). | R1.22g |
| Slice 2 | URLs firmadas de R2 en lugar de blobs | El Studio descarga el audio de sesión con `Authorization` y lo expone como `blob:` (R1.22i): cada reproductor baja el archivo completo y pierde streaming/rangos. Tras Slice 2, el backend debe entregar URLs firmadas de R2 de corta duración, ligadas al dueño, y los reproductores cargarlas directo. El JWT nunca va en query string. | R1.22i |
