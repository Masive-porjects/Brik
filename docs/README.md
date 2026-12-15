# Índice Central de Documentación — WaveAI

Este documento es la **fuente única de verdad** sobre la estructura documental de **WaveAI**: qué documento existe, dónde está ubicado, cuál es su propósito y la convención de nomenclatura estándar del proyecto (`MAYUSCULAS_MAYUSCULAS.md`).

```text
Audio → AudioMind (FastAPI DSP) → Master / Mix → Studio (UI + Web Audio) → Audio
```

---

## 🗂️ Estructura y Propósito de Carpetas en `docs/`

| Directorio | Propósito Principal | Convención de Archivos |
|---|---|---|
| **`docs/` (Raíz)** | Documentos globales de estado del proyecto, hoja de ruta técnica e índice canónico. | `ESTADO_PROYECTO.md`, `IMPLEMENTATION_PLAN.md`, `README.md` |
| **`docs/evidence/`** | Mediciones empíricas, auditorías de RAM/CPU, benchmarks de audio y **reportes formales de fase** en `reports/`. | `DEMO_*.md`, `evidence/reports/REPORT_FASE_X.md` |
| **`docs/reference/`** | Especificaciones canónicas del producto, contratos de DSP, sistema de diseño y specs técnicas (`specs/`). | `COMPLIANCE_*.md`, `DESIGN.md`, `DSP_*.md` |
| **`docs/runbooks/`** | Guías operativas paso a paso para levantar entornos de desarrollo local, contenedores y despliegues. | `SETUP.md`, `DOCKER.md`, `DEPLOY_RUNBOOK.md`, `DEMO_*.md` |
| **`docs/manual/`** | Documentación de producto orientada al usuario final y mapas de experiencia y navegación. | `USER_MANUAL.md`, `UX_MAP.md` |
| **`docs/presentation/`** | Materiales de presentación comercial, activos de marca y plantillas visuales. | `propuesta-waveAi.html`, `waveai-logo.jpg` |
| **`docs/archive/`** | Archivo histórico inmutable de decisiones previas (bloque de integración, workplan, plan original). | `INTEGRATION_REPORT.md`, `PLAN.md`, `WORKPLAN.md` |

> [!NOTE]
> Las **reglas normativas de comportamiento para agentes de IA** (como commits obligatorios por tarea, estándares de multiidioma, cursor pointer y arquitectura limpia) se administran en la raíz nativa de reglas del sistema:
> - [`.agents/rules/ui-and-i18n-guidelines.md`](../.agents/rules/ui-and-i18n-guidelines.md)
> - [`.agents/rules/architecture-and-code-guidelines.md`](../.agents/rules/architecture-and-code-guidelines.md)
> - [`.agents/rules/audio-and-dsp-guidelines.md`](../.agents/rules/audio-and-dsp-guidelines.md)
> - [`.agents/rules/git-and-workflow-guidelines.md`](../.agents/rules/git-and-workflow-guidelines.md)
> - [`AGENTS.md`](../AGENTS.md)

---

## 📑 Índice Detallado de Documentos

### 1. Documentos Centrales (`docs/`)
- [`ESTADO_PROYECTO.md`](ESTADO_PROYECTO.md): Relevamiento exhaustivo del estado actual del sistema (motores DSP, frontend, auth, suites y ramas).
- [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md): Plan maestro de implementación paso a paso por fases (Fases 0 a 7), política de ramas y control de entregables.
- [`README.md`](README.md): Este índice central unificado.

---

### 2. Evidencias y Reportes de Fase (`docs/evidence/`)
- **Reportes Formales de Fase (`docs/evidence/reports/`)**:
  - [`reports/REPORT_FASE_0.md`](evidence/reports/REPORT_FASE_0.md): Cierre Fase 0 — Erradicación de Convex y gobierno técnico inicial.
  - [`reports/REPORT_FASE_1.md`](evidence/reports/REPORT_FASE_1.md): Cierre Fase 1 — Arquitectura limpia por features y modularidad.
  - [`reports/REPORT_FASE_2.md`](evidence/reports/REPORT_FASE_2.md): Cierre Fase 2 — Navegación desacoplada y Composition Root.
  - [`reports/REPORT_FASE_3.md`](evidence/reports/REPORT_FASE_3.md): Cierre Fase 3 — Sistema multiidioma i18n extensible (ES/EN).
  - [`reports/REPORT_FASE_4.md`](evidence/reports/REPORT_FASE_4.md): Cierre Fase 4 — Autenticación con Supabase Auth y control de roles (RBAC).
  - [`reports/REPORT_FASE_5.md`](evidence/reports/REPORT_FASE_5.md): Cierre Fase 5 — Persistencia 1:N, drafts no destructivos y consolidación de masters.
  - [`reports/REPORT_IA_WAVEAI.md`](evidence/reports/REPORT_IA_WAVEAI.md): Línea de IA (en curso) — IA → mezcla, contrato IntentProfile, RAG local sobre los libros de mezcla, pendientes por persona.
- **Mediciones y Auditorías**:
  - [`DEMO_RESOURCE_AUDIT.md`](evidence/DEMO_RESOURCE_AUDIT.md): Auditoría de consumo de RAM, tiempos de respuesta y límites técnicos.
  - [`DEMO_LOCAL_VALIDATION.md`](evidence/DEMO_LOCAL_VALIDATION.md): Validación local de métricas y latencia de audio.
  - [`DEMO_FEASIBILITY.md`](evidence/DEMO_FEASIBILITY.md): Factibilidad técnica y análisis de dependencias.

---

### 3. Especificaciones y Referencias Canónicas (`docs/reference/`)
- [`COMPLIANCE_PHASE1.md`](reference/COMPLIANCE_PHASE1.md): Contrato técnico de entrega (Modo Transparente, bypass bit-exacto, platform targets).
- [`DSP_INDUSTRY_REVIEW.md`](reference/DSP_INDUSTRY_REVIEW.md): Revisión de la cadena de mastering contra estándares profesionales de la industria.
- [`DESIGN.md`](reference/DESIGN.md): Especificación del UI del Studio: layout, responsive, componentes y microcopy.
- [`PREVIEW_30S_CONSISTENCIA.md`](reference/PREVIEW_30S_CONSISTENCIA.md): Por qué la prueba de 30 s es un recorte exacto del máster completo y cómo se conservan los parámetros del preset y de Brik IA hasta la descarga.
- [`specs/08_implementacion_llm.md`](reference/specs/08_implementacion_llm.md): Valores exactos de DSP, presets, rangos, tokens y endpoints (**parcialmente histórico**: el backend de mastering y el contrato siguen vigentes; las fases 3–6 describen HumanMidi, Bridge, Live Engine y Simulator, todos eliminados — ver [`ESTADO_PROYECTO.md`](ESTADO_PROYECTO.md) §3.3 y §5).
- [`specs/03_waveai_backend_mastering.md`](reference/specs/03_waveai_backend_mastering.md): Arquitectura de la cadena DSP en FastAPI.
- [`specs/04_waveai_sistema_diseno.md`](reference/specs/04_waveai_sistema_diseno.md): Sistema de diseño, paleta analógica y tokens CSS.
- [`specs/project_document_v1_spec.md`](reference/specs/project_document_v1_spec.md): **Multi-tenant Moises** — contrato de ownership (`project_states` vs `project_documents`), JSON Schema V1, compiler puro y los 3 flujos de datos.
- [`archive/specs/05_live_engine_gestos_a_master.md`](archive/specs/05_live_engine_gestos_a_master.md): **histórico** — motor Web Audio en tiempo real, eliminado el 27-Sep (`ba3b4a6`).

---

### 4. Guías Operativas (`docs/runbooks/`)
- [`SETUP.md`](runbooks/SETUP.md): Puesta en marcha del entorno local (venv, bun, dependencias y pitfalls reales).
- [`DOCKER.md`](runbooks/DOCKER.md): Ejecución del stack completo con Docker Compose.
- [`B4_SUPABASE_DEVELOP.md`](runbooks/B4_SUPABASE_DEVELOP.md): Bloque 4: crear el proyecto Supabase develop separado (esquema, RLS, Auth, Storage).
- [`B4_CLOUDFLARE_SECRETS.md`](runbooks/B4_CLOUDFLARE_SECRETS.md): Bloque 4: secretos del orchestrator por entorno y tokens R2 por bucket.
- [`B4_FIRST_DEPLOY_DEVELOP.md`](runbooks/B4_FIRST_DEPLOY_DEVELOP.md): Bloque 4: primer `deploy:develop` y verificación de una sola instancia de Container.
- [`B4_TWO_USER_PREVIEW_TEST.md`](runbooks/B4_TWO_USER_PREVIEW_TEST.md): Bloque 4: checklist de prueba con dos usuarios en un preview de Vercel.
- [`B4_PRODUCTION_LAUNCH_CHECKLIST.md`](runbooks/B4_PRODUCTION_LAUNCH_CHECKLIST.md): Bloque 4: checklist de salida a producción.
- [`INCIDENTES_PREVIEW_30S.md`](runbooks/INCIDENTES_PREVIEW_30S.md): Respuesta a incidentes del flujo de prueba de 30 s (Nivel 1 a Nivel 5), métricas por etapa y mitigaciones.
- Despliegue del backend (Cloudflare): [`apps/orchestrator/README.md`](../apps/orchestrator/README.md) y [`docs/recovery/decisions.md`](recovery/decisions.md).
- Runbooks de Railway (obsoletos, solo referencia histórica): [`docs/archive/railway/`](archive/railway/).

---

### 5. Manuales de Producto (`docs/manual/`)
- [`USER_MANUAL.md`](manual/USER_MANUAL.md): Guía de uso para el productor / usuario final en el Studio.
- [`UX_MAP.md`](manual/UX_MAP.md): Diagrama de estados, navegación y flujo funcional de usuario.

---

### 6. Histórico Inmutable (`docs/archive/`)
- [`INTEGRATION_REPORT.md`](archive/INTEGRATION_REPORT.md): Reporte histórico del bloque de integración.
- [`WORKPLAN.md`](archive/WORKPLAN.md): Plan de trabajo histórico.
- [`PLAN.md`](archive/PLAN.md): Plan original del producto.
- Los registros de remoción de HumanMidi y del desacople de Convex **nunca llegaron a existir como archivos**: su contenido vivo es [`ESTADO_PROYECTO.md`](ESTADO_PROYECTO.md) §3.3 (Live Engine) y §5 (componentes removidos).

---

## 🔍 Guía Rápida: "¿Dónde busco X?"

| Pregunta o Necesidad | Ruta Directa |
|---|---|
| ¿Cómo levanto el proyecto localmente? | [`docs/runbooks/SETUP.md`](runbooks/SETUP.md) |
| ¿Cuál es la hoja de ruta y fases del proyecto? | [`docs/IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md) |
| ¿Dónde están los reportes formales de cierre de cada fase? | [`docs/evidence/reports/`](evidence/reports/) |
| ¿Cuáles son las reglas de código y comportamiento de IA? | [`.agents/rules/`](../.agents/rules/) y [`AGENTS.md`](../AGENTS.md) |
| ¿Cómo funciona la cadena DSP y sus parámetros exactos? | [`docs/reference/specs/08_implementacion_llm.md`](reference/specs/08_implementacion_llm.md) |
| ¿Cómo desplegar en producción? | [`apps/orchestrator/README.md`](../apps/orchestrator/README.md) y [`docs/recovery/decisions.md`](recovery/decisions.md) |
| ¿Qué ve el usuario final y cuál es el mapa UX? | [`docs/manual/USER_MANUAL.md`](manual/USER_MANUAL.md) |