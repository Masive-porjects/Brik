# Migraciones listas, sin aplicar

Estas migraciones están escritas y probadas, pero **no se aplican todavía**. Viven fuera de `supabase/migrations/`
para que ninguna herramienta (`supabase db push`) las aplique por accidente. Cada archivo explica en su cabecera
cuándo se aplica; el runbook `docs/runbooks/B4_PRODUCTION_LAUNCH_CHECKLIST.md` las lista en orden.

| Archivo | Cuándo | Por qué no antes |
|---|---|---|
| `20261204130000_audio_assets_r2_key_service_only.sql` (Bloque 3B S2b) | Después del deploy de producción de `integration/r1-22` | El backend de `main` escribe `r2_key` con el token del usuario (`authenticated`) en el presign |
| `20261204130200_profiles_select_own_or_admin.sql` (Bloque 3B S3 paso 3) | Después del deploy de producción de `integration/r1-22` | El login de `main` lee perfiles ajenos para el chequeo de colisión de email |
| `20261213120000_storage_audio_admin_read_only.sql` (descargas solo admin, S2) | Después del deploy de producción que lleva la descarga y el borrado de la biblioteca al backend | Antes de ese deploy la biblioteca borra desde el navegador, y borrar en Storage necesita lectura |
| `20261204140100_projects_deleted_at_service_only.sql` (Bloque 3B B5) | Después del deploy de producción de `integration/r1-22` y de la migración aditiva `supabase/migrations/20261204140000_projects_soft_delete.sql` | Necesita la columna `projects.deleted_at`; se aplica junto a los demás triggers pendientes |

Al aplicar una: respaldo con `supabase db dump` (esquema y datos, fuera del repo), aplicarla, verificar en la base y
moverla a `supabase/migrations/` en el mismo commit que registra la evidencia.

Prueba local (sin tocar producción): un contenedor `public.ecr.aws/supabase/postgres` con el esquema del respaldo
cargado, las migraciones aplicadas y consultas con `set local role anon|authenticated|service_role` y
`request.jwt.claim.sub`. Resultados del Bloque 3B en `docs/recovery/bloque3b-seguridad.md`.
