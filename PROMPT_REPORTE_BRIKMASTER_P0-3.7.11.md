# PROMPT PARA GENERACIÓN DE INFORME — BRIKMASTER2027 (P0-3.7.11)

Copia y pega este bloque completo en el modelo generador de informes. Está listo para usar.

---

## 1. Contexto y objetivo del informe

Genera un informe técnico de seguridad y gobernanza de arquitectura de base de datos para el repositorio **BrikMaster2027** (ruta de trabajo: `C:\Users\brik3\Desktop\BrikMaster2027`), rama **`develop`**, HEAD **`a58b9be5da30b27b0c5cc93347141a3862c2b2d3`**.

El informe debe versar sobre el **contrato de privilegios de `public.rb7_outbox` para Supabase DEVELOP**, dentro de la secuencia de trabajo:

- **P0-3.7.8**: Artefacto SQL estático `BM-RB7-P0-3.7.8-OPTION-A-ACL-CORRECTION.sql` (SHA-256 `ECB98B2B80F552F6AC231D73FB783B99605E684A5F26410DA32512ACD6357A24`). No ejecutado. Ejecución no autorizada.
- **P0-3.7.9**: Auditoría estática independiente. Resultado: `PASS — READY FOR OWNER REVIEW`. Sin ejecución SQL, sin conexiones remotas.
- **P0-3.7.10**: Owner Review post-auditoría. Resultado: `READY FOR OWNER DECISION`. Identificó el conflicto INFO-2: la migración concede `SELECT, INSERT` a `service_role` sobre `rb7_outbox`, mientras P0-3.7.8 exige ocho privilegios (`INSERT, SELECT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, MAINTAIN`).
- **P0-3.7.11**: Owner Decision & Contract Resolution. Estado actual: **READY FOR OWNER DECISION — OWNER INPUT REQUIRED**. No existe decisión explícita y verificable del owner sobre el contrato completo de privilegios.

**Objetivo del informe:** Consolidar toda la evidencia documental, evaluar las alternativas A, B y C, recomendar una dirección técnica (sin aprobarla como decisión del owner), formular las preguntas pendientes P1–P8 y dejar constancia de los asuntos de seguridad independientes. **El informe no debe autorizar ni recomendar ejecución de P0-3.7.8 ni de ningún otro SQL.**

---

## 2. Stack tecnológico y arquitectura de datos (evidencia local)

Describe la arquitectura actual basada exclusivamente en evidencia del repositorio y documentación interna:

- **Frontend:** Next.js 16 + React 19 + TypeScript + Tailwind 4 (`apps/studio/`). Desplegado en **Vercel**.
- **Orquestación y DSP:** Cloudflare Worker + Cloudflare Container (`apps/audiomind/`), anteriormente conocida como Railway (ya retirado; no asumir Railway como destino operativo).
- **Audio/assets:** Cloudflare R2 (no vive en la base de datos).
- **Auth, metadata, jobs y sesiones:** Supabase Postgres.
- **Backend Python/FastAPI:** `apps/audiomind/`, con `supabase-py>=2.31.0`. Un solo proceso uvicorn (invariante documentada).
- **Persistencia de sesiones:** Postgres con write-behind y fallback a archivo (`docs/ESTADO_PROYECTO.md`).

Referencia documental obligatoria a citar cuando corresponda:
- `docs/ESTADO_PROYECTO.md`
- `docs/reference/specs/08_implementacion_llm.md` (no inventar valores DSP ni de diseño; extraerlos de fuentes)
- `docs/runbooks/SETUP.md`
- `docs/audits/BRIKMASTER_TECHNICAL_AUDIT.md`
- `apps/audiomind/src/audiomind/services/supabase_client.py`
- `apps/audiomind/src/audiomind/services/job_store.py`
- `apps/audiomind/src/audiomind/services/dsp_worker.py`

---

## 3. Migraciones de Supabase inspeccionadas (READ-ONLY)

Lista completa de migraciones presentes en `supabase/migrations/`:

1. `20260930183000_create_dsp_jobs.sql`
2. `20261002230400_create_sessions.sql`
3. `20261005180000_repair_job_and_session_schema.sql`
4. `20261005220000_add_masters_status_column.sql`
5. `20261008120000_create_project_document.sql`
6. `20261008140000_create_project_documents.sql`
7. `20261124000000_add_rb7_fencing.sql` (la más reciente; foco del informe)

No existen migraciones posteriores a RB-7 en la rama `develop`.

---

## 4. Migración RB-7: `public.rb7_outbox` y las cuatro RPC (detalle crítico)

Inspeccionar `supabase/migrations/20261124000000_add_rb7_fencing.sql` y extraer:

### 4.1 Tabla `rb7_outbox`
- Líneas 70–80: `create table if not exists public.rb7_outbox (...)` con columnas `operation_id uuid primary key`, `job_id text not null`, `master_id uuid not null`, `user_id uuid not null`, `track_id uuid not null`, `event_type text not null`, `payload jsonb not null default '{}'::jsonb`, `created_at timestamptz not null default now()`, `delivered_at timestamptz`.
- Línea 82: `alter table public.rb7_outbox enable row level security;`.
- Líneas 84–85: `comment on table public.rb7_outbox is 'Transactional outbox for RB-7 master finalization. Service role only.'`.
- No hay `ALTER TABLE ... OWNER TO`, ni `FORCE ROW LEVEL SECURITY`, ni `CREATE POLICY` para esta tabla en el repositorio.

### 4.2 Cuatro RPC `SECURITY DEFINER`
- Línea 89–96: `rb7_takeover_job(text, integer default 900)` returns `jsonb`, `security definer`, `set search_path = public, pg_temp`.
- Línea 137–145: `rb7_cancel_job(text, bigint default null, text default null)` returns `jsonb`, `security definer`, `set search_path = public, pg_temp`.
- Línea 188–202: `rb7_finalize_master(text, bigint, uuid, uuid, uuid, uuid, text, jsonb default '{}'::jsonb, text default null)` returns `jsonb`, `security definer`, `set search_path = public, pg_temp`. Dentro: `insert into public.rb7_outbox (...)` en líneas 316–322; `select * from public.rb7_outbox` en líneas 226 y 367.
- Línea 335–344: `rb7_get_finalization(text, uuid, uuid, uuid)` returns `jsonb`, `security definer`, `set search_path = public, pg_temp`. Dentro: `select * from public.rb7_outbox` en líneas 366–369.

### 4.3 Grants y revokes
- Líneas 391–411: `revoke all on function ... from public, anon, authenticated;` luego `grant execute on function ... to service_role;` para las cuatro RPC.
- Línea 413: `revoke all on public.rb7_outbox from public, anon, authenticated;`.
- Línea 414: `grant select, insert on public.rb7_outbox to service_role;`.

---

## 5. Código backend que consume RB-7 (evidencia de consumidores internos)

Inspeccionar y citar:

| Archivo | Líneas | Qué hace |
|---|---|---|
| `apps/audiomind/src/audiomind/services/supabase_client.py` | 28–31, 34–68, 82–84 | Factory de clientes. `get_admin_supabase_client()` usa `service_role` explícitamente. Sin JWT, `get_user_supabase_client` devuelve `None` (fail-closed). |
| `apps/audiomind/src/audiomind/services/supabase_client.py` | 299–419 | `_call_rpc`, `finalize_master_record`, `recover_master_finalization`. Invocan `rb7_finalize_master` y `rb7_get_finalization`. |
| `apps/audiomind/src/audiomind/services/job_store.py` | 976–1034, 1099–1108 | `takeover_job`, `cancel_job`, `_rpc_write`. Usa `get_admin_supabase_client()` para llamadas RPC. |
| `apps/audiomind/src/audiomind/services/dsp_worker.py` | 631–666 | Orquesta `finalize_master_record` y `recover_master_finalization` con cliente admin. |
| `apps/audiomind/tests/test_rb7_fencing.py` | 68–69, 177–273, 748–765 | Simula outbox en memoria. Solo prueba unitaria; no evidencia de ACL remoto. |

**No se identificó ningún acceso directo de `service_role` a `rb7_outbox` fuera de las cuatro RPC en el repositorio.** Toda operación sobre la tabla ocurre dentro de RPC `SECURITY DEFINER`, bajo el owner de la función.

---

## 6. Artefacto P0-3.7.8 y auditoría P0-3.7.9

### 6.1 Artefacto
- Ruta: `C:\Users\brik3\AppData\Local\Temp\opencode\BM-RB7-P0-3.7.8-OPTION-A-ACL-CORRECTION.sql`
- SHA-256: `ECB98B2B80F552F6AC231D73FB783B99605E684A5F26410DA32512ACD6357A24`
- Tamaño: 50.112 bytes, 1.215 líneas, UTF-8 sin BOM, LF final.
- 13 sentencias SQL, 0 placeholders, 0 mutaciones activas, 1 `REVOKE` comentado en línea 382.
- Líneas 71–74 (`expected_priv`): `INSERT, SELECT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, MAINTAIN` (ocho privilegios).
- Línea 148: exige `acl_rows = 8`.
- Línea 155: `acl_exact_pass`.

### 6.2 Auditoría P0-3.7.9
- Resultado: `PASS — READY FOR OWNER REVIEW`.
- Cero SQL ejecutado, cero conexiones a PostgreSQL/Supabase, cero secretos leídos, cero archivos creados o modificados.
- Hashes de artefactos históricos (P0-3.7.4, P0-3.7.2, P0-3.7 original) verificados e intactos.
- Git baseline: 157 entradas, staged/modified/untracked `0/101/54`, 3 stashes.
- Limitación documentada: `SET SESSION AUTHORIZATION` no detectado por A1/D4 porque `current_user` y `session_user` cambian conjuntamente (INFO-4).
- `search_path` del repo: `public, pg_temp`; el artefacto espera `pg_catalog, pg_temp` (INFO-6).
- La migración conces `SELECT, INSERT` (2 privilegios) vs artefacto espera 8 privilegios (INFO-2).

---

## 7. Estado de P0-3.7.10 y P0-3.7.11

- **P0-3.7.10** cerró como `READY FOR OWNER DECISION`. No aprobó ningún contrato ACL. Recomendó la Opción C como marco de evaluación.
- **P0-3.7.11** (fase actual) cerró como `READY FOR OWNER DECISION — OWNER INPUT REQUIRED`.
- No existe decisión explícita y verificable del owner sobre el contrato completo de privilegios de `rb7_outbox`.
- La única referencia cercana es `docs/engineering/master-remediation/MASTER_REMEDIATION_STATUS.md:124`: "Block 2, only with explicit user authorization. Its fencing in Supabase still needs S10 approval." — autorización de fencing por bloque, **no** decisión sobre el ACL de `rb7_outbox`.
- No se encontró `docs/ARCHITECTURE_CONTRACTS.md` en `develop` (solo aparecía en worktree `deploy/u1` ya prunado).

---

## 8. Alternativas evaluadas (A, B, C)

### Opción A — SERVICE_ROLE ALL
Mantener los ocho privilegios de tabla para `service_role`.
- **Incompatible con la migración actual** (solo `SELECT, INSERT` en `:413-414`).
- Riesgo alto de sobrepermisos: `TRUNCATE` no está controlado por RLS; `TRIGGER`/`REFERENCES`/`MAINTAIN` no son DML ordinarias y no tienen consumidor demostrado.
- No describir ALL como mínimo funcional sin evidencia.

### Opción B — MÍNIMO FUNCIONAL
Conceder exclusivamente privilegios directos demostrablemente necesarios.
- `service_role` solo necesita `EXECUTE` sobre las cuatro RPC `SECURITY DEFINER` (ya concedido).
- Ningún acceso directo de `service_role` a `rb7_outbox` demostrado en repo.
- Descarta `UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, MAINTAIN` sin caso de uso.
- **Dirección técnica recomendada para un resultado inicial** (sujeta a confirmación del owner en P1 y P3).

### Opción C — CONTRATO EXPLÍCITO POR OPERACIÓN
Definir separadamente acceso directo, vía RPC, administrativo y prohibido por operación.
- Mejor marco de gobierno, pero más lento; requiere respuestas P1–P8 antes de cualquier artefacto.
- No aprobada por el owner.

---

## 9. Preguntas pendientes para el owner (P1–P8)

Formular exactamente estas ocho preguntas sin responderlas por inferencia:

1. **P1:** ¿Se confirma que `rb7_outbox` no tiene consumidores externos que accedan directamente a la tabla?
2. **P2:** ¿El contrato de acceso debe estar basado exclusivamente en RPC `SECURITY DEFINER` para los flujos RB-7?
3. **P3:** ¿Se autoriza que `service_role` tenga únicamente `EXECUTE` sobre las RPC necesarias, sin privilegios directos de tabla salvo justificación expresa?
4. **P4:** Si se requieren accesos directos, ¿qué operaciones concretas se autorizan y qué consumidor las necesita?
5. **P5:** ¿Se descarta conceder `TRUNCATE`, `TRIGGER`, `REFERENCES` y `MAINTAIN` mientras no exista un caso de uso demostrado?
6. **P6:** ¿Se confirma que cualquier consumidor externo futuro deberá declarar su contrato de acceso antes de recibir permisos?
7. **P7:** ¿Quién es el responsable de aprobar el contrato definitivo?
8. **P8:** ¿La aprobación solicitada es únicamente arquitectónica o incluye autorización para preparar un nuevo artefacto SQL en una fase posterior? (Preparar ≠ ejecutar.)

---

## 10. Asuntos de seguridad independientes (A–I)

Mantener separados, no cerrar automáticamente como consecuencia de una decisión ACL:

| Asunto | Estado | Nota |
|---|---|---|
| A. ACL de `rb7_outbox` | Pendiente | Objeto de esta decisión. |
| B. Owner real de tabla y funciones | UNKNOWN | No confirmado en repo ni en DEVELOP. |
| C. RLS y FORCE RLS | RLS habilitado; FORCE RLS no habilitado | No cambiar. |
| D. `SECURITY DEFINER` | Confirmado en cuatro RPC | No cambiar. |
| E. `search_path` de las RPC | `public, pg_temp` en repo; difiere del objetivo de P0-3.7.8 | No cambiar sin decisión aparte. |
| F. `SET SESSION AUTHORIZATION` / A1/D4 | No detectado; limitación INFO-4 | No corregir en esta fase. |
| G. Versión PostgreSQL y `MAINTAIN` | UNKNOWN remoto | Gate de P0-3.7.8 exige PG17+. |
| H. Default privileges | Puede explicar ALL remoto sin grant explícito | No asumen estado de DEVELOP. |
| I. Consumidores externos | UNKNOWN | Ver P1, P6. |

---

## 11. Prohibiciones absolutas (READ-ONLY / DECISION-ONLY)

El informe debe dejar constancia expresa de que en esta fase **no se ha realizado**:

- Conexión a Supabase ni a PostgreSQL.
- Ejecución de SQL local o remoto.
- Apertura de Supabase SQL Editor mediante automatización.
- Ejecución de migraciones.
- Modificación de archivos, creación de archivos, modificación de migraciones o tests.
- Modificación de ACL, creación de commits, staging, cambio de ramas, deploy.
- Lectura de secretos, credenciales, tokens o claves de servicio.
- Autorización ni recomendación de ejecución de P0-3.7.8 ni de ningún otro SQL.

---

## 12. Criterios de aceptación del informe

El informe generado debe cumplir:

1. Verificar si existe una decisión explícita del owner (conclusión: no existe).
2. Distinguir evidencia de inferencia en cada afirmación.
3. Evaluar opciones A, B y C con sus consecuencias.
4. Identificar consumidores internos conocidos y externos desconocidos.
5. Explicar el impacto de cada alternativa sobre P0-3.7.8.
6. Formular las decisiones pendientes (P1–P8).
7. Identificar los asuntos de seguridad independientes (A–I).
8. Declarar que no se modificó ningún archivo ni estado Git.
9. Declarar que no hubo conexión ni ejecución SQL.
10. Preservar el baseline y el workspace.

Clasificación final esperada: **READY FOR OWNER DECISION — OWNER INPUT REQUIRED** (no `OWNER DECISION EVIDENCED`, no `READY FOR EXECUTION`).

---

## 13. Estructura sugerida del informe de salida

1. Executive Summary.
2. Baseline Git inicial y final (rama, HEAD, entradas, staged/modified/untracked, stashes).
3. Evidencia documental inspeccionada (tabla con archivo, líneas, hecho/inferencia/UNKNOWN, confianza).
4. Decisión explícita del owner encontrada: sí/no.
5. Evaluación de Opción A.
6. Evaluación de Opción B.
7. Evaluación de Opción C.
8. Matriz de operaciones, actores y privilegios (tabla).
9. Consumidores internos identificados.
10. Consumidores externos desconocidos.
11. Preguntas pendientes para el owner (P1–P8).
12. Riesgos y asuntos independientes (A–I).
13. Acciones expresamente NO realizadas.
14. Clasificación final.
15. Próximo paso permitido.

Para cada afirmación importante indicar: **Evidencia concreta**, **Archivo y líneas**, **Hecho / Inferencia / UNKNOWN**, **Nivel de confianza**.

No inventar evidencia. No declarar aprobado un contrato que el owner no haya aprobado. No proponer ejecutar P0-3.7.8.

---

Fin del prompt.
