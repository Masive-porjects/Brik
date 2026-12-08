# Decisiones de recuperación

## D1 — Nunca se usa `wrangler deploy` a secas (R1.22h, 2026-12-03)

**Decisión:** el orchestrator (`apps/orchestrator`) se despliega solo con los scripts de `package.json`:

| Script | Comando | Destino |
|---|---|---|
| `npm run deploy:develop` | `wrangler deploy --env develop` | Worker `waveai-orchestrator-develop`, bucket `brikmaster-develop` |
| `npm run deploy:prod` | guard + `wrangler deploy` | Worker `waveai-orchestrator` (producción) |
| `npm run deploy` | se niega a ejecutar | — |

`deploy:prod` exige escribir el nombre exacto del Worker (`waveai-orchestrator`). En una ejecución no interactiva
(CI, agentes) exige `CONFIRM_PROD_DEPLOY=waveai-orchestrator`; sin eso termina con error y no despliega nada.

**Por qué:** en `wrangler.jsonc` el nivel superior **es producción**. Un `wrangler deploy` sin `--env` desde
cualquier rama, incluida develop, sobrescribe el Worker de producción. Antes de R1.22h, `develop` ni siquiera
tenía `env.develop`, y el README del orchestrator describía `npx wrangler deploy` como "deploy a preview".

**Cómo aplicarlo:** cualquier persona o agente que despliegue el orchestrator usa estos scripts. Un runbook o un
prompt que diga `wrangler deploy` sin `--env develop` está mal y se corrige.

## D2 — El janitor de TTL está apagado en develop (R1.22h, 2026-12-03)

`env.develop` fija `AUDIOMIND_SESSION_TTL_MINUTES="0"`. Con 0, el backend no arranca el hilo del janitor y
`touch()` y `prune_expired_sessions()` no hacen nada (`config.py`, `services/demo_guard.py`, `main.py`). Hoy el
janitor borra sesiones con dueño (archivos, memoria y fila en Postgres); se vuelve a encender solo después de
R1.22b, que separa evicción de caché de borrado persistente. Producción sigue con 60 (ver backlog).

## D3 — Las sesiones demo anónimas solo las protege su UUID (R1.22e, 2026-12-03)

**Decisión:** una sesión anónima (`owner_id` NULL, `is_demo` True) no tiene dueño que verificar. Cualquier llamante
anónimo que conozca su `session_id` puede usarla. La única protección es que el id es un UUID v4 imposible de adivinar.

**Por qué:** el demo público funciona sin cuenta. Es aceptable para el demo público porque no hay identidad que
proteger y el TTL las poda (R1.22b).

**Cómo aplicarlo:** no se trata un `session_id` anónimo como secreto fuerte: no se registra en logs públicos ni se
expone en URLs compartibles. Todo lo que requiera privacidad real exige sesión iniciada.

## D4 — Un usuario autenticado no puede usar sesiones anónimas (R1.22e, 2026-12-03)

**Decisión:** `require_owner` rechaza con 404 a un llamante autenticado sobre una sesión sin dueño. Las rutas de
sesión (`owned_session`, `session_for`) heredan esa regla.

**Por qué:** si un usuario autenticado pudiera usar cualquier sesión anónima, iniciar sesión ampliaría el acceso
en vez de acotarlo, y no habría forma de distinguir el demo propio del ajeno.

**Cómo aplicarlo:** quien sube en el demo y luego inicia sesión empieza de nuevo. Heredar el demo al iniciar sesión
queda como idea de producto en el backlog.

## D5 — Supabase: una sola base, COMPARTIDA por develop y producción (Bloque 2b, corregida en Bloque 3A, 2026-12-04)

**Decisión:** la ref `cugltenppujxjuesrqim` ("WaveIA-database") es la ÚNICA base de Supabase. Es PRODUCCIÓN
(Vercel Production apunta ahí; el dashboard la marca main · PRODUCTION; plan Free, sin backups) y develop también la
usa, hasta que se cree un proyecto develop separado (bloque 4). Toda operación sobre ella se trata con criterio de
producción: verificar la ref antes de cada comando, respaldo con `supabase db dump` (esquema y datos por separado,
fuera del repo, en `BrikMaster2027-preservation/supabase-backup-<fecha>/`) antes de cualquier cambio, y solo cambios
autorizados explícitamente por el owner.

**Corrección (2026-12-04):** la versión anterior de D5 la trataba como "develop". Por eso las migraciones del bloque 2b
(`20261203120000_reconcile_project_schema_additive.sql`, aditiva) y del bloque 3A U4 se aplicaron sobre producción.
La ref `jbvhqwnkqzfmtrsdllzb` NO existe en la cuenta: solo aparece en reportes históricos
(`docs/evidence/reports/REPORT_FASE_3.md:20`, `REPORT_FASE_6.md:18,103`) y no se usa.

## D6 — Janitor de TTL apagado también en producción (Bloque 2b, 2026-12-03)

**Decisión:** el nivel superior de `apps/orchestrator/wrangler.jsonc` (producción) fija
`AUDIOMIND_SESSION_TTL_MINUTES="0"` "hasta que fencing esté validado en develop". Es solo configuración: no se
desplegó.

**Por qué:** sin fencing, un job en curso o un reset pueden dejar punteros de R2 desalineados con los archivos
locales, y la evicción de caché actuaría sobre ese estado (revisión #3).

**Consecuencia:** con 0 tampoco se podan las sesiones demo anónimas por inactividad, así que su disco local
crece hasta el siguiente reinicio del Container. Se reactiva cuando fencing esté validado en develop.

## D7 — Borrado de retención apagado para el lanzamiento (Bloque 2b, 2026-12-03)

**Decisión:** `AUDIOMIND_RETENTION_DELETE_ENABLED` queda apagado para el lanzamiento y solo se usa el informe.
Requisitos para habilitarlo en el futuro: gracia de 30 días, ledger durable en Supabase, lectura con service-role,
y cualquier fuente incompleta = UNKNOWN. `r2_key` en los endpoints de proyectos se mantiene hasta el bloque 3.


## D8 — RB-7 a nivel de jobs no se porta para el lanzamiento (Bloque 3A, 2026-12-04)

**Decisión:** el lanzamiento corre con el fencing por sesión (`services/session_fencing.py`, en memoria) y un solo
Container. RB-7/fencing durable es requisito antes de escalar a más de una instancia de Container.
La migración 2 de RB-7 no se aplica.

**Por qué:** con un solo Container, todos los jobs y el estado del fence viven en el mismo proceso; un reinicio los
pierde juntos. Con varias instancias, el fence en memoria deja de ver a las demás y hace falta la autoridad durable de
RB-7 (token en `dsp_jobs`, escrituras condicionales).

## D9 — Solo producción escribe en el bucket de producción (Bloque 3A, 2026-12-04)

**Decisión:** `AUDIOMIND_ENVIRONMENT` (default `development`) marca el entorno. Si el bucket configurado es
`brikmaster-outputs` y el entorno no es `production`, el backend rechaza subidas, PUT prefirmados y borrados en R2
(`storage.refuse_production_writes`, fallo cerrado); las lecturas siguen permitidas. El Worker de producción declara
`AUDIOMIND_ENVIRONMENT=production` en `vars` de `wrangler.jsonc`; `env.develop` declara `develop`, y `container.ts`
lo reenvía al Container.

**Por qué:** el `.env` local apuntaba al bucket de producción, así que una máquina de desarrollo podía escribir en él.

## D10 — El audio de los usuarios nunca entrena nada (Bloque 5C, 2026-12-06)

**Decisión (definitiva, del owner):** BrikMaster NUNCA usa el audio de los usuarios para entrenar ningún modelo, propio
ni de terceros. La landing y la zona de subida lo dicen con la misma frase: "Tu música es tuya. Nunca la usamos para
entrenar ninguna IA." (`privacy.noTraining`, componente `PrivacyPromise`).

**Gemini, si se activa, solo recibe métricas.** El LLM (`apps/agent`, `audiomind.processing.gemini_transport`) recibe
cifras medidas por el DSP (LUFS, picos, bandas, reportes de QC y balance de las herramientas del bucle agéntico) y el
texto que el usuario escribe en el chat. Ni el chat ni el bucle agéntico mandan audio: esos transportes no suben
archivos ni partes binarias (verificado el 2026-12-06 en `apps/agent` y `apps/audiomind`). Mezcla, master, Demucs y la
propuesta de Brik IA son deterministas y no lo usan.

**Excepción, corregida en la revisión independiente del 5C (2026-12-06): el dictado por voz.** `/voz/escuchar`
(`apps/studio/src/app/voz/escuchar/route.ts`) manda el clip del micrófono del usuario (su voz hablando, no su música)
a ElevenLabs Scribe para transcribirlo y, si Scribe falla, a Gemini como `inline_data`. La primera versión de esta
decisión decía que Gemini nunca recibe audio; era falso para este camino. Que esos proveedores no entrenen con el clip
depende de sus términos y del plan contratado (la API de Gemini en plan gratuito puede usar los datos para mejorar sus
productos), y eso no está verificado aquí. La frase de la landing habla de la música, que no pasa por ninguno de los
dos.

**Actualización (Bloque 6B, 2026-12-08, decisión del owner):** la música nunca sale a terceros. El dictado por voz queda
APAGADO detrás de `NEXT_PUBLIC_VOICE_DICTATION` (solo `"true"` lo enciende; ausente en develop y producción): con el
flag apagado `/voz/escuchar` responde 404 sin leer ni reenviar nada y el chat no muestra el micrófono
(`apps/studio/src/lib/voice/dictation.ts`). La voz solo sale a un proveedor si el owner lo reactiva, y entonces la
interfaz lo avisa junto al micrófono (`privacy.dictationNotice`: "Al dictar, tu voz (no tu música) se envía a un
servicio externo para transcribirla."). Antes de reactivarlo sigue pendiente quitar el respaldo de Gemini o confirmar
planes y términos sin entrenamiento en ambos proveedores.

**Por qué:** la música es del artista. La promesa tiene que ser verdad en el código, no solo en el texto: cualquier
cambio que envíe audio a un proveedor externo o lo guarde para entrenar contradice esta decisión y necesita una nueva.

## D11 — Medición de segundos de contenedor por trabajo DSP (Bloque 5C E, 2026-12-06)

**Decisión:** cada trabajo DSP (master, stems, mezcla, álbum) deja un registro JSON pequeño en el bucket de su
entorno, en `usage/<AAAA-MM>/`: tipo, usuario, proyecto, segundos de reloj desde que obtuvo su turno de DSP, y si
terminó bien. El reporte de administración (`GET /api/admin/usage?month=AAAA-MM`, página `/admin/usage`) los suma por
usuario y tipo. Un acierto de caché de stems y un render descartado antes de empezar no se registran. El agente
(separa, mezcla y masteriza en un solo trabajo) se registra como mezcla; el master sin sesión, sin usuario.
Los presets que se renderizan solos al subir un archivo cuentan como master con `auto: true`, y el reporte los suma
aparte (nadie los pidió, así que no deberían pesar igual al definir planes).

**Por qué en el bucket y no en una tabla:** develop y producción comparten la base de Supabase (D5), así que una
migración tocaría producción; el bucket es por entorno (D9). El registro no lleva audio ni nombres de archivo, solo
identificadores y tiempos, y nunca puede hacer fallar ni demorar un trabajo. Solo medimos: no hay planes ni límites.
