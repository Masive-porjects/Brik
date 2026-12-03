# Backlog de recuperación

| ID | Tema | Detalle | Origen |
|---|---|---|---|
| R1.24 | Tiers en backend | El backend no tiene tiers (Basic/Premium/Admin). Cuando existan, deben derivarse del usuario autenticado en el servidor, nunca de un valor enviado por el cliente. | Cierre R1.22 |
| — | ~~ruff I001 en `api/jobs.py`~~ | Resuelto en R1.22f al reordenar los imports de `api/jobs.py`. | Cierre R1.22 |
| — | 38 errores de mypy preexistentes | `mypy src` reporta 38 errores en 11 archivos, idénticos en `90931a46` (incluye stubs faltantes de boto3 y `dict` sin parámetros en `api/mastering.py` y `models/audio.py`). | Cierre R1.22 |
| R1.24 | Retirar `X-License-Key` | Es un secreto compartido que el usuario escribe en `LicenseGuard`, no una identidad. Retirarlo cuando existan tiers y los privilegios salgan del usuario autenticado. | R1.22f |
| R1.22b | Janitor activo en producción | El Worker `waveai-orchestrator` (prod, `ad6afe1`) corre con `AUDIOMIND_SESSION_TTL_MINUTES=60`: el janitor borra sesiones con dueño inactivas >60 min. Develop queda en 0 (D2). Se resuelve con R1.22b. | R1.22h |
