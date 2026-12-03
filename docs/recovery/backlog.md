# Backlog de recuperación

| ID | Tema | Detalle | Origen |
|---|---|---|---|
| R1.24 | Tiers en backend | El backend no tiene tiers (Basic/Premium/Admin). Cuando existan, deben derivarse del usuario autenticado en el servidor, nunca de un valor enviado por el cliente. | Cierre R1.22 |
| — | ruff I001 en `api/jobs.py` | `src/audiomind/api/jobs.py:7`: import block sin ordenar. Preexistente en `90931a46`. | Cierre R1.22 |
| — | 38 errores de mypy preexistentes | `mypy src` reporta 38 errores en 11 archivos, idénticos en `90931a46` (incluye stubs faltantes de boto3 y `dict` sin parámetros en `api/mastering.py` y `models/audio.py`). | Cierre R1.22 |
