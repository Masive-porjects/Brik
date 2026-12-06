# BLOQUE 5 — BRIK IA RECOMIENDA, TÚ APRUEBAS

Contrato de autonomía: RED → fix → checks completos → commit solo en verde (&&) → push a waveia.
Lee y ejecuta completo el brief docs/briefs/Bloque-5-BrikIA.md (escrito por mí, el owner; es la fuente de verdad). Inclúyelo en tu primer commit. Arranca ya, sin esperar confirmación.
Rama integration/r1-22. Puedes desplegar SOLO a develop (`npm run deploy:develop`). Producción prohibida.
Si aparece la revisión RDD de Gentle AI: no respondas por el owner; anótala y sigue.
Base: el diagnóstico U5 del bloque 4B (docs/recovery/backlog.md).

## Objetivo de producto (v1, beta de enero)

El usuario sube su canción → Brik IA la analiza y le PROPONE cómo mezclarla y masterizarla, explicando por qué → el usuario aprueba, ajusta o descarta → el DSP ejecuta lo aprobado → el usuario compara y elige. Brik IA NUNCA ejecuta nada sin aprobación. La propuesta y su resultado quedan guardados en el proyecto.

## Requisitos

**R1 — Recomendación determinista (sin LLM).** A partir del análisis existente (género, BPM, LUFS, true peak, crest, espectro, detección de audio ya masterizado) genera una propuesta estructurada:
- master: preset recomendado y ajustes de parámetros dentro de rangos seguros, con un objetivo de LUFS acorde al destino (streaming por defecto);
- mezcla (si hay stems): ajustes de balance por stem;
- avisos: por ejemplo "este audio ya parece masterizado" o "picos por encima de 0 dBTP";
- cada punto con una explicación corta en español neutro ("Subimos 1,5 dB los graves porque…").
Las reglas viven en un módulo propio, son legibles y tienen tests por género y caso.

**R2 — /agent/analyze sin 503.** Funciona sin LLM y devuelve la propuesta de R1. Si existe GEMINI_API_KEY y el flag de LLM está activo, el LLM solo REDACTA las explicaciones de forma más natural; los valores numéricos siempre salen de R1. Si el LLM falla, se usa el texto de R1 sin error para el usuario.

**R3 — Interfaz.**
- En la ventana "¿Cómo deseas trabajar esta pista?", la segunda opción pasa de "Asistente IA Autónomo · Próximamente" a "Brik IA te recomienda" (disponible): lleva al estudio con la tarjeta de propuesta abierta. Modo Manual sigue igual.
- Tarjeta "Brik IA recomienda" en el estudio: muestra la propuesta con sus explicaciones y los botones Aprobar, Ajustar (abre los controles con los valores propuestos ya cargados) y Descartar.
- Aprobar llama a los endpoints DSP existentes (mezcla, master); muestra el progreso y, al terminar, la comparación.
- Comparación A/B con loudness igualado entre original y resultado (si ya existe, reutilízala; si no, impleméntala): el usuario debe poder juzgar el cambio sin que "más fuerte" parezca "mejor".

**R4 — Persistencia.** Cada propuesta (entrada, valores, explicaciones, decisión del usuario y resultado) se guarda en el proyecto y se ve en "Mis Canciones" y al reabrir el proyecto.

**R5 — Chat.** Para la beta: quita el voseo, y o se conecta a R1/R2 sin escalar a endpoints que dan 503, o se oculta detrás del flag. Elige lo más simple y estable, y repórtalo.

**R6 — Feature flag.** BRIK_AI_RECOMMEND (activo en develop). LLM opcional con su propio flag, apagado por defecto.

**R7 — Calidad.** Tests unitarios de reglas; test de extremo a extremo con Playwright contra el preview: subir → "Brik IA te recomienda" → ver propuesta → Aprobar → resultado → comparar → reabrir el proyecto y ver la propuesta guardada. Revisión independiente (contexto limpio) del bloque al final; corrige los ALTOS.

## Cierre

Deploy a develop, preview actualizado. Reporte: commits por requisito, ejemplos reales de propuestas generadas para los audios de prueba (30 s y 3,5 min), qué se decidió con el chat, hallazgos de la revisión y la lista de lo que debo probar yo.
