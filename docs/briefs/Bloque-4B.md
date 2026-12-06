# BLOQUE 4B — PULIDO DEL FLUJO PROBADO POR EL OWNER

Contrato de autonomía: RED → fix → checks completos → commit solo en verde (&&) → push a waveia.
Rama integration/r1-22. Puedes desplegar SOLO a develop (`npm run deploy:develop`). Producción prohibida, como siempre.
Si aparece la revisión RDD de Gentle AI: no respondas por el owner; anótala y sigue.

## Resultado de la prueba del owner (2026-12-05, una cuenta, preview develop)

Funcionó de punta a punta: subir → análisis (Rap/Hip-Hop, 91 BPM, 80 % de confianza) → Modo Manual → estudio → stems → mezcla → master con presets (Vintage validado dentro de tolerancia, −12.0 LUFS) → descarga del master WAV (26 MB). Pendiente de su lado: cerrar y reabrir el navegador, la prueba con la segunda cuenta y el álbum.

## Decisiones del owner

1. Límite de subida: 100 MB, igual que el backend. Unifica la zona de subida, los textos y la validación del cliente.
2. Módulos DSP: cuenta las etapas reales de la cadena en el código y usa ese número en TODOS los textos ("4 Módulos DSP" en la subida, "5 módulos" en la ventana de modo). Si no hay un número honesto y fijo, usa un texto sin número. Reporta qué elegiste.
3. GEMINI_API_KEY queda en pausa en develop; más adelante el owner cargará la misma clave de producción. No la pidas ahora.
4. Borra los ~6 proyectos de prueba de qa1 en develop (solo develop, solo qa1/qa2, verifica en 0).

## Unidades

**U1 — Historial de canciones (pregunta del owner: "¿dónde quedó el módulo de historial?").** Localiza el módulo de historial/biblioteca que existía antes (LibraryView, remastering-history, "Historial de borradores automáticos") y explica qué pasó con él en el 3B. El usuario debe poder, desde la cabecera del estudio y desde /upload, abrir su biblioteca: lista de proyectos con fecha, estado (original / mezcla / master elegido) y sus borradores, y volver a cualquiera. Los tracks legacy se ven en solo lectura. Si el acceso existe pero está escondido, hazlo visible; si se rompió, arréglalo. Test de extremo a extremo.

**U2 — Métricas inconsistentes en la vista Master.** Con el preset Vintage, la tarjeta "Resultado del Master" muestra LUFS −12.0 y True Peak −1.6, pero las barras del Panel de Análisis muestran LUFS −13.9 y True Peak −2.6 (y Crest 14.2 vs 12.7). Determina qué mide cada bloque (original, mezcla o master). Cada número debe decir claramente de qué audio es, y cuando se está viendo el master, las barras deben ser del master. Test.

**U3 — Solapamientos visuales.** La barra de herramientas inferior (dock) tapa contenido: el tooltip "Análisis" cubre "FACTOR DE CRESTA", y la etiqueta "−12.0 LUFS · −1.56 dBTP · 44.1k · 24-bit" se monta sobre textos abajo a la izquierda. Deja espacio inferior suficiente para que el dock nunca tape contenido, y reserva el alto de las formas de onda antes de que carguen (el análisis de rendimiento midió CLS 0.22; objetivo < 0.1).

**U4 — Responsive.** Revisa con Playwright las pantallas /upload, la ventana de modo, el estudio (Original/Master, mezcla, stems, análisis), la biblioteca y login/registro en 375 px, 768 px y 1280 px. Corrige lo que se rompa (desbordes, botones inalcanzables, el dock en móvil). Adjunta en el reporte la lista de problemas encontrados y corregidos por pantalla y ancho.

**U5 — Diagnóstico de IA (NO implementar).** La tarjeta "Asistente IA Autónomo" dice "Próximamente · Fase 6". El flujo de la v1 de enero es: subir → Brik IA analiza y RECOMIENDA mezcla/master → el usuario aprueba → el DSP ejecuta. Dime qué partes de IA funcionan hoy en esta rama (análisis, recomendaciones, agente, chat), qué falta para habilitar en la beta "Brik IA recomienda, tú apruebas" (sin ejecución autónoma) y cuánto trabajo es. No necesitas la clave de Gemini para el diagnóstico.

**U6 — i18n.** La ventana "Este audio ya cuenta con mastering" a es/en, si es pequeño; si no, al backlog como P1.

**U7 — Backlog (no implementar, solo registrar con prioridad):**
- P1: previsualizaciones comprimidas (por ejemplo AAC/Opus de alta calidad) para escuchar y comparar presets y stems, y WAV solo para la descarga final. Hoy cada stem y preview pesa ~17.5 MB.
- P2: latencia de /api/projects/{id}/dsp y /session (750–1000 ms medidos); medir en caliente vs arranque en frío antes de optimizar.

## Cierre

Deploy a develop si cambió el backend, preview actualizado, y reporte: commits por unidad, qué pasó con el historial y cómo se accede ahora, qué número de módulos quedó, la tabla de responsive, el diagnóstico de IA y lo que debo probar yo.
