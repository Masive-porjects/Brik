# BLOQUE 4A — DEPLOY A DEVELOP + PRUEBA DE HUMO

Contrato de autonomía: RED → fix → checks completos → commit solo en verde (&&) → push a waveia.
Rama integration/r1-22, desde 55e8590 o posterior.

## Estado confirmado por el owner (2026-12-05)

- Worker develop (waveai-orchestrator-develop): secretos y variables verificados en el dashboard. AUDIOMIND_OBJECT_KEY_SECRET está puesto; AUDIOMIND_ENVIRONMENT=develop; bucket brikmaster-develop; credenciales R2 y Supabase develop cifradas; MAX_CONCURRENT_DSP=1; PRERENDER_MODE=on_demand.
- Supabase develop (WaveIA-develop, hwcnxccqvwkcmrrgbbrr): Site URL http://localhost:3000; Redirect URLs http://localhost:3000/** y https://*-waveiamusic-3974.vercel.app/**.
- Usuarios de prueba: qa1@waveia.test y qa2@waveia.test.

## Autorización nueva del owner

- Puedes desplegar SOLO a develop con `npm run deploy:develop` (apps/orchestrator), las veces que haga falta.
- Puedes configurar CORS en el bucket R2 brikmaster-develop: GET (y PUT si hace falta para subidas firmadas), limitado a http://localhost:3000 y https://*-waveiamusic-3974.vercel.app.
- Sigue PROHIBIDO todo lo de producción: Worker waveai-orchestrator, Vercel Production, Supabase cugltenppujxjuesrqim y bucket brikmaster-outputs.
- Si aparece la revisión RDD de Gentle AI: no respondas por el owner; anótala y sigue.

## Pasos

1. Pre-chequeo (solo lectura): `wrangler secret list --env develop` (solo nombres). Si falta algún secreto obligatorio, detente y pídelo con el comando exacto; no generes ni pongas secretos tú.
2. Diagnostica el 500 de /health del Container develop actual (wrangler tail --env develop o logs). Reporta la causa.
3. Deploy a develop desde HEAD. Espera a que el Container arranque y verifica /health = 200. Si falla: diagnostica, corrige en código si es un bug (con test), y vuelve a desplegar.
4. CORS del bucket brikmaster-develop como arriba. Verifica con un GET firmado desde un origin permitido y otro no permitido.
5. Prueba de humo con los probes (BASE_URL del Worker develop + token de qa1) y dos WAV de prueba (uno de ~30 s y otro de ~3-4 min):
   - a) subir original a un proyecto
   - b) master con preset
   - c) separación de stems (Demucs)
   - d) mezcla
   - e) elegir master
   - f) recuperar el master con URL firmada
   - g) reiniciar/redesplegar el Container y repetir f)
   - h) con qa2, intentar leer el proyecto de qa1 (debe dar 404)
   Mide el tiempo de cada paso, la memoria si es visible y cualquier 5xx o timeout. Si Demucs falla por memoria o tiempo, reporta el límite real del Container y propón opciones (instance_type, duración máxima de audio, modelo más liviano), sin cambiar planes de pago.
6. Decisiones del owner a implementar:
   - Beats de SongStarter por usuario (cada quien ve solo los suyos).
   - Texto del diálogo de borrado (es/en): "El proyecto desaparecerá de tu biblioteca. Si lo borraste por error, escríbenos dentro de los 30 días siguientes y lo recuperamos."
   - En el runbook de salida a producción: quitar SUPABASE_SERVICE_ROLE_KEY de Vercel Production, CORS del bucket de producción, Redirect URLs de producción (https://www.brikmusic.online/**, https://brikmusic.online/**, https://wave-ia-studio.vercel.app/**) y aplicar las migraciones pendientes.
7. Prepara un preview de Vercel para la prueba del owner: confirma que el push de esta rama generó un preview que apunta al Worker develop y a Supabase develop (sin tocar Vercel Production). Dame su URL.

## Reporte final

Causa del 500; deploys hechos (versión y hora); resultado de cada paso de la prueba con tiempos; fallos y fixes (con hash); estado de CORS; URL del preview; y si develop está listo para la prueba de 20 minutos del owner.
