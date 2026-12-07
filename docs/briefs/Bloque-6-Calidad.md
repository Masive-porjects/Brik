# BLOQUE 6 — CALIDAD DE SONIDO: QUE CUALQUIER AUDIO SALGA TRATADO COMO PROFESIONAL

Contrato de autonomía: RED → fix → checks completos → commit solo en verde (&&) → push a waveia después de cada unidad.
Rama integration/r1-22. Deploy SOLO a develop. Producción prohibida. No toques los stashes del owner.
No actives el flag de Match EQ (5C) ni cambies el sonido por defecto sin la decisión del owner: todo cambio de sonido va detrás de un flag hasta que gane la prueba a ciegas.

## Objetivo del owner

Que cualquier audio que se suba sea bien diagnosticado, separado, mezclado y masterizado, y que un oído profesional note la mejora. La referencia de calidad es Moi de Moises Studio: analiza, dice si necesita mezcla o master, separa en stems nombrados por instrumento, mezcla aplicando lo que cada pista necesita y lleva el resultado a un master potente.

Meta honesta y medible: (1) toda pista sale igual o mejor que el original, nunca peor; (2) el material bien grabado llega a nivel profesional; (3) cuando la grabación limita el resultado, Brik lo dice.

## Unidad Q0 — Banco de pruebas (primero, antes de cambiar el motor)

- Fuente principal del banco: **C:\Users\brik3\Music\Beats Venta** (beats del owner; la mayoría ya mezclados, a otros les falta trabajo). Son material comercial del owner:
  - SOLO LECTURA: nunca modifiques, muevas, renombres ni borres nada en esa carpeta.
  - Copia los archivos que uses a la carpeta de trabajo del banco (C:\Users\brik3\Desktop\BrikMaster2027-bench\), que nunca se sube a git ni a R2 público. Si hace falta procesarlos en develop, usa solo el bucket privado brikmaster-develop y bórralos de develop al terminar el bloque.
  - Inventaria la carpeta (nombre, duración, formato, sample rate, LUFS, true peak, ¿parece mezclado/masterizado?, ¿tiene voz?) y elige una muestra variada de 15–20 archivos que cubra los casos: ya mezclado y masterizado, mezclado sin master, con problemas (barro, falta de brillo, picos, poca pegada), distintos géneros.
- El objetivo NO es optimizar solo para estos beats: es que CUALQUIER audio se trate como se debe. Como la carpeta es casi toda instrumental, completa el banco con pistas con voz que ya existen en el proyecto o en pruebas previas (por ejemplo "trap", "prueba", "Atlanta") y reporta qué tipos de audio faltan para que el owner los aporte (voz cruda, canción completa con voz, acústico, grabación de celular).
- Cuando el owner pueda, añadirá en la carpeta del banco las versiones procesadas por Moi de algunas de esas mismas pistas (mismo nombre + sufijo "_moi"); el banco debe funcionar con o sin ellas.
- La canción ya masterizada es un caso clave: Brik debe reconocerla y NO empeorarla (proponer poco o nada, y decirlo).
- Script que procesa todo el banco con BrikMaster (ruta automática de Brik IA) y produce, por canción: original, resultado Brik y resultado Moi (si existe), TODOS al mismo LUFS integrado, con orden aleatorio y clave guardada aparte (como el A/B del 5C).
- Métricas objetivas por resultado: LUFS integrado, true peak, rango de sonoridad (LRA), factor de cresta, balance espectral contra la curva objetivo del género, correlación estéreo, relación voz/instrumental, clipping, y estimación de artefactos de separación (energía filtrada entre stems).
- Página admin para escuchar a ciegas el banco (reutiliza la del 5C) y un reporte en tabla con las métricas.
- Este banco es la vara para todo lo que sigue: cada cambio de motor se mide contra él antes de activarse.

## Unidad Q1 — Stems nombrados por instrumento

- Evalúa el modelo de 6 stems de Demucs (htdemucs_6s: voz, batería, bajo, guitarra, piano, otros) frente al actual de 4: tiempo y memoria en el Container (instancia actual), y calidad en el banco.
- Si cabe en tiempo y memoria, ofrécelo detrás de un flag; si no, reporta el costo y propón alternativas.
- Nombres visibles en español: Voz, Batería, Bajo, Guitarra, Piano, Otros (sintes, teclados, efectos). Si es barato, un clasificador ligero de instrumentos para etiquetar mejor "Otros".
- Si la separación sale con mucho sangrado, Brik debe detectarlo y preferir una mezcla más conservadora, explicándolo.

## Unidad Q2 — Mezcla "como un ingeniero" (detrás de flag)

Cadena por stem según instrumento y género, con decisiones medidas (no fijas):
- Ganancia y balance: objetivos de relación voz/instrumental y bajo/batería por género.
- EQ sustractiva primero (resonancias, barro 200–400 Hz, dureza 2–5 kHz) y luego aditiva moderada.
- Dinámica por instrumento: compresión de voz, control de transitorios en batería, bajo estable.
- De-esser en voz; sidechain bombo → bajo cuando el género lo pide.
- Resolución de enmascaramiento: abrir espacio para la voz en "Otros"/guitarra/piano.
- Espacio: ancho estéreo por stem (bajo y bombo al centro), reverb/delay sutil en voz según género.
- Bus de mezcla con pegamento suave.
- Control de artefactos: mezcla en paralelo con el original cuando la separación es imperfecta, para que los artefactos no se oigan.
- Cada decisión queda en la "lista de cambios" (C3) con su motivo.

## Unidad Q3 — Master potente y seguro

- Objetivos por género y destino, con una opción "más fuerte" para urbano (por ejemplo −9 a −8 LUFS) que preserve transitorios; true peak seguro para códecs (usa compute_codec_safe_ceiling corregido).
- Revisa el tope actual de +6 dB de subida: permite más cuando la pista lo tolera sin aplastarla, y explícalo en la UI.

## Unidad Q4 — Control de calidad antes de entregar

- Revisión automática del resultado: clipping, true peak, cambio de balance espectral excesivo, pérdida de dinámica extrema, artefactos audibles estimados. Si algo falla, Brik lo corrige o lo dice antes de entregar.

## Cómo se decide

- Cada unidad que cambia el sonido se compara en el banco a ciegas (owner) y con métricas. Solo se activa por defecto si gana en la mayoría de las canciones y nunca empeora ninguna de forma clara.
- El flag de Match EQ del 5C se evalúa dentro de este mismo banco.

## Cierre

Reporte: tabla del banco (métricas Brik vs Moi vs original), resultados de 4 vs 6 stems (tiempo, memoria, calidad), qué flags quedaron listos para la prueba a ciegas, enlaces de la página de escucha y lo que necesito aportar (canciones y exportes de Moi).
