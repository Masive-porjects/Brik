# BLOQUE 5B — AJUSTES DE LA PRUEBA REAL DEL OWNER

Contrato de autonomía: RED → fix → checks completos → commit solo en verde (&&) → push a waveia.
Rama integration/r1-22. Deploy SOLO a develop (`npm run deploy:develop`). Producción prohibida.
Gentle AI: no la corras ni respondas por el owner.

## Resultado de la prueba del owner (2026-12-06, canciones reales, preview develop)

- El flujo funciona: subir, análisis, Brik IA, aprobar, master, stems, mezcla, A/B, guardado, Mis Canciones.
- "Atlanta.mp3" (beat ya mezclado): master Vintage a −12.0 LUFS, correcto.
- "prueba.mp3" (sin mezcla, metal): stems + mezcla + master Pulido; el master quedó en −16.6 LUFS (la píldora y el dock dicen −16.6).
- "trap.mp3" (voz grabada con celular, cruda): el análisis interno marcó needs_mix=true (59 %) y la ruta mix_then_master, con −14 dB a 10 kHz y +14 dB a 150 Hz, pero la tarjeta propuso masterizar directo con "Pulido". El género salió "jazz" al 70 %.
- En "jazz" la tarjeta volvió a proponer "+1,5 dB brillo" y "+1,5 dB voz": casi todas las canciones reciben +1,5 dB.
- La tarjeta "Brik IA recomienda" se desborda: el título queda cortado arriba, tapa el estudio y en iPhone no se ve bien. La píldora "Master · −16.6 LUFS…" vuelve a montarse sobre el área de Álbum.
- Lighthouse del preview: rendimiento 69 (TBT 1,7 s, polyfills innecesarios, ~223 KiB de JS sin usar), accesibilidad 83 (botón de menú móvil sin aria-label, contraste de texto secundario #6c737a = 4,09:1, input de archivo sin etiqueta), SEO 66 por x-robots-tag noindex (en un preview de Vercel es normal; confirma que producción no lo tendrá).

## P0 — Brik IA

**IA1 — Mezclar antes de masterizar.** Si el análisis dice needs_mix (o las deficiencias espectrales superan umbrales claros), la tarjeta NO propone master directo. Muestra primero: "Esta pista necesita mezcla antes del master", con el motivo medido (por ejemplo "faltan 14 dB de agudos y sobran 14 dB de graves") y el plan: separar stems → propuesta de mezcla por stem → master. Aprobar ejecuta esos pasos en orden, mostrando el progreso de cada uno. El master directo queda como opción secundaria ("Masterizar igual"), con advertencia. Tests: audio crudo → mix_then_master en la tarjeta; audio mezclado → master directo.

**IA2 — Calidad de grabación.** Si hay señales de grabación de baja calidad (por ejemplo celular: banda limitada, ruido de fondo, desequilibrio extremo), avísalo con honestidad: "La grabación limita el resultado: el master no puede recuperar lo que no se grabó". No prometas milagros.

**IA3 — Género con poca confianza.** Por debajo de un umbral (propón uno; por ejemplo 75 %), no afirmes el género: "No estamos seguros del género" y usa referencias neutrales. Agrega un selector de género en la tarjeta: al cambiarlo, la propuesta se recalcula. Guarda la elección en el proyecto.

**IA4 — Ajustes proporcionales.** Revisa por qué casi todo da +1,5 dB (¿tope fijo alcanzado siempre?). Los ajustes deben ser proporcionales a la desviación medida, con topes seguros, y cuando se aplique el tope hay que decirlo ("subimos el máximo seguro, 3 dB; la diferencia es mayor"). Reporta la distribución de ajustes antes y después sobre los audios disponibles.

**IA5 — Master que no alcanza el objetivo.** En la ruta stems → mezcla → master (Pulido), el resultado quedó en −16.6 LUFS. Verifica qué objetivo tenía y por qué no se alcanzó. Si es un bug, corrígelo. Si es una decisión (por ejemplo, proteger la dinámica), la UI debe decirlo claramente ("Quedó en −16.6 para no aplastar la dinámica; objetivo −14"). Test.

**IA6 — Restablecer.** Documenta y verifica qué borra exactamente POST /dsp/reset (¿parámetros? ¿master? ¿stems?). Nunca debe borrar stems ni el original sin que el texto del botón y su confirmación lo digan claramente. Ajusta el texto o el comportamiento y agrega un test.

## P0 — Responsive y iPhone

**R1 — Tarjeta Brik IA.** En escritorio, panel lateral con su propio scroll y cabecera fija (el título siempre visible), sin tapar el reproductor. En móvil, hoja inferior (bottom sheet) que se puede expandir y cerrar. El texto nunca se corta.

**R2 — Píldora de métricas.** Que no se monte sobre otros elementos, incluida el área de Álbum, en ningún ancho.

**R3 — iPhone/Safari.** Prueba con Playwright WebKit (iPhone 15 y SE) todo el flujo: login, subir, tarjeta Brik IA, aprobar, A/B, stems, Mis Canciones. Revisa en especial: AudioContext que solo arranca tras un toque del usuario, reproducción de varios stems a la vez, memoria al decodificar WAV grandes (si es riesgoso, prioriza el P1 de previsualizaciones comprimidas solo para móvil) y el dock en pantallas chicas. Reporta la tabla de resultados.

## P1 — Accesibilidad y rendimiento (si queda tiempo en este bloque)

- aria-label en el botón de menú móvil y en el botón de perfil; label para el input de archivo; texto secundario con contraste ≥ 4,5:1.
- browserslist moderno para quitar polyfills innecesarios; carga diferida (next/dynamic) de los paneles pesados (stems, álbum, análisis, Brik IA). Mide Lighthouse antes y después en el preview.
- Confirma que producción no envía x-robots-tag noindex (solo lectura de configuración; no toques producción).

## Cierre

Revisión independiente del bloque y corrección de los ALTOS. Deploy a develop, preview actualizado. Reporte: commits por punto, ejemplos reales de la tarjeta para (a) un beat mezclado, (b) una voz cruda de celular y (c) una pista sin mezclar con stems, la tabla de iPhone, Lighthouse antes y después, y lo que debo volver a probar.
