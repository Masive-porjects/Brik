# BLOQUE 3B — STUDIO → PROJECTS + SEGURIDAD

## Contexto

Antes de nada lee tu memoria (engram), docs/recovery/reporte-noche-2026-12-04.md, docs/recovery/decisions.md, docs/recovery/backlog.md y docs/design/studio-projects.md.

- Carpeta: C:\Users\brik3\Desktop\BrikMaster2027. Rama: integration/r1-22 (en f9cf253 o posterior, igual a waveia).
- Arquitectura: Vercel (Studio) + Cloudflare Worker + Container DSP + Supabase + R2. Railway retirado.
- Supabase cugltenppujxjuesrqim es la ÚNICA base y es PRODUCCIÓN (compartida con develop hasta el bloque 4).
- U0 (sitios ~L1601 y ~L1649 de mastering.py) ya está hecho en f9cf253: no lo repitas.

## Contrato de autonomía

- Por unidad: RED → fix → checks completos (backend: pytest + ruff + mypy ≤ 31; Studio si se toca: tsc + lint + vitest + build) → commit SOLO en verde (usa &&) → push a waveia.
- Paradas únicamente si: deploy, cambios en Cloudflare, merge/PR a develop o main, borrado de datos u objetos, o una decisión no cubierta aquí. En ese último caso: documenta la duda, salta la unidad y sigue con la siguiente.
- Supabase: solo los cambios autorizados abajo, cada uno como migración versionada en el repo, después de un respaldo nuevo con `supabase db dump` (esquema y datos, fuera del repo, en C:\Users\brik3\Desktop\BrikMaster2027-preservation\supabase-backup-<fecha-hora>\) y verificados en la base después de aplicarlos.
- Si aparece la revisión RDD de Gentle AI: no respondas por el usuario; anótala y sigue.

## Ramas

Integra feature/studio-projects (263e9e2) en integration/r1-22 con merge (no rebase) y trabaja en integration/r1-22.

## Decisiones del usuario (diseño U7)

1. Opción A: el proyecto es la entidad durable; la sesión DSP es un detalle interno del proyecto.
2. Sin backfill: los tracks legacy quedan de solo lectura en la UI y se retirarán después del lanzamiento.
3. Solo el master elegido/consolidado o descargado es asset durable; los demás presets son caché (re-renderizables, sujetos a retención futura).
4. El invitado no tiene proyecto: demo efímero (D3). Guardar requiere cuenta; muéstralo en la UI.
5. Álbum = un proyecto con cada pista como asset.
6. Beats de SongStarter = colección aparte del usuario ("Mis beats"), con opción de adjuntar un beat a un proyecto.
7. Supabase Storage (audio-originals, audio-masters): no se migra; queda congelado en solo lectura. Ningún código nuevo escribe ahí.
8. Borrar un proyecto = soft delete (oculto de inmediato). Sus objetos R2 pasan a retención con gracia de 30 días; el borrado físico sigue APAGADO.

## Seguridad (primero, antes de las fases)

**S1 — app/api/tracks/[id]/download.** Si nada vivo la usa, elimínala; si algo la usa, exige auth + dueño y nunca uses service role sin verificar identidad. Inventaría TODOS los usos de SUPABASE_SERVICE_ROLE_KEY en apps/studio (archivo:línea | para qué | ¿protegido?), tanto en esta rama como en main (1e94777, el código que corre hoy en Vercel Production). Responde explícitamente: ¿quitar esa variable de Vercel Production rompería algo, además de esta ruta, en el código de main?

**S2 — r2_key de audio_assets.**
- (a) El backend valida, antes de firmar, que la clave pertenece al scope opaco (HMAC) del dueño del asset, y rechaza cualquier otra. Tests.
- (b) Migración: el rol authenticated no puede insertar ni modificar r2_key (privilegios de columna o trigger); solo el backend (service role) lo escribe. Verifica antes que ningún flujo del Studio, de esta rama Y de main, escriba r2_key directamente. Si main lo hace, deja la migración lista en el repo SIN aplicar y anótala en el runbook de salida a producción.

**S3 — profiles, en 3 pasos.**
1. Ahora, migraciones ADITIVAS: función SECURITY DEFINER para chequear email duplicado (devuelve solo boolean) e is_admin() SECURITY DEFINER.
2. El código de esta rama usa esas funciones en lugar de leer perfiles ajenos; el panel admin usa is_admin().
3. NO restrinjas la política SELECT todavía (main lee perfiles ajenos en el login). Deja la migración de restricción lista en el repo, marcada "aplicar después del deploy de producción", y anótala en el runbook de salida a producción.

**S4 — wrangler.jsonc.** max_instances = 1 para el Container en develop y producción, con comentario (sesiones y fencing en memoria; ver la decisión sobre RB-7).

## Fases F2–F8 del diseño U7

Adaptadas a las decisiones de arriba, un commit (o varios) por fase, con sus criterios de aceptación:

- El Studio usa proyectos e IDs de asset: nada de session_id/trackId ni r2_key en el cliente.
- URLs firmadas con re-firma automática ante 403 o expiración en los reproductores (reemplazan los blobs).
- Álbum con Bearer.
- Eliminar submitMasterJob muerto.
- Campo source (original | mix) en preset_masters.
- El agente escribe su mix con archivo temporal + fence.
- "Mis beats".
- Test de extremo a extremo: un usuario que vuelve días después, y tras un reinicio simulado del Container, recupera proyectos, original, mezclas y master elegido.
- Si una fase requiere una decisión no cubierta: documenta y sigue con la siguiente.

## Cierre

1. Revisión independiente #5 (subagente con contexto limpio) sobre el diff del bloque: ownership, URLs firmadas, soft delete y persistencia. Corrige los ALTOS; los demás al backlog.
2. Tabla corta de PROBABLE/DUDOSO restantes de la auditoría de código muerto (ruta | duda | recomendación).
3. Push final y verificación con ls-remote.
4. Reporte final: commits por unidad/fase, migraciones aplicadas (con evidencia y respaldo), resultado de S1 (y si se puede quitar la service role de Vercel Production), hallazgos de la revisión #5, decisiones pendientes y tareas manuales.
