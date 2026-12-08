# BLOQUE 6B — CERRAR CALIDAD Y PREPARAR EL LANZAMIENTO

Contrato de autonomía: RED → fix → checks completos → commit solo en verde (&&) → push a waveia DESPUÉS DE CADA PASO (nunca más de unas horas de trabajo solo en el PC).
Rama integration/r1-22. Deploy SOLO a develop. Producción prohibida. No toques los stashes del owner. No actives por defecto ningún flag de sonido (Match EQ, 6 stems, Q2, Q3, Q4) hasta la decisión del owner.
Un trabajo pesado a la vez (suite, deploy, banco): nunca en paralelo.
Si una tarea necesita algo del owner (secreto, decisión), anótala en el reporte y sigue con la siguiente.

## Paso 0 — Estado
Reporta en 5 líneas: último commit, qué terminó de la secuencia anterior (suite, deploy a develop, banco de 13 canciones), qué falta y si hay cambios sin commitear (commitea y sube lo que esté en verde).

## Paso 1 — Terminar la secuencia del bloque 6 (en este orden)
1. Suite completa del backend en verde (corrige con RED → fix si algo falla).
2. Deploy a develop. Si el push de la imagen falla o se cuelga, un solo reintento; si vuelve a fallar, anótalo y sigue.
3. Banco completo (13 canciones), retomando desde donde quedó.
4. Escucha a ciegas lista: página admin en develop si quedó desplegado; si no, carpeta local C:\Users\brik3\Desktop\BrikMaster2027-bench\escucha\ con archivos numerados al mismo LUFS y la clave aparte (fuera de esa carpeta).
5. Reporte del banco: tabla de métricas (original / Brik actual / Brik con cada flag / Moi si existe) y resultados de 4 vs 6 stems (tiempo, memoria, tamaño de imagen, calidad).

## Paso 2 — Pendientes de decisiones anteriores (verifica cada uno; haz solo los que falten)
1. Dictado por voz (/voz) apagado detrás de flag en develop y producción, oculto en la UI, y D10 actualizado (la música nunca sale a terceros; la voz solo si se reactiva, avisando en la interfaz).
2. Rol admin SOLO en Supabase develop para la cuenta del owner (pídela en el reporte si no la tienes).
3. /admin/usage no da 500 si R2 no está configurado.
4. La limpieza de archivos cuenta los puntos de retorno (Deshacer) como referencias.

## Paso 3 — Pantalla de licencia
La pantalla "BrikMaster Studio · Sistema Protegido · Ingresá tu clave de licencia" tiene voseo y usa la license key compartida (X-License-Key), que debe retirarse.
- Ya: corrige el voseo ("Ingresa tu clave de licencia").
- Propón (sin implementar) cómo reemplazarla para la beta: acceso por invitación ligado a la cuenta (lista de correos permitidos o código de invitación de un solo uso) en lugar de una clave compartida, y el plan para retirar X-License-Key.

## Paso 4 — Deploy confiable y más liviano (preparar)
1. Workflow de GitHub Actions para desplegar develop con un botón (workflow_dispatch). Producción NO.
2. Lista exacta de secretos que el owner debe crear en GitHub (nombre y permisos mínimos del token de Cloudflare).
3. Adelgazar la imagen del Container: PyTorch solo CPU, Dockerfile en etapas, sin cachés ni archivos de prueba. Mide tamaño antes y después y verifica que develop funcione con la imagen nueva (si el deploy es posible).

## Cierre
Reporte final: los 4 pasos con commit por punto, tamaño de imagen, enlaces o ruta de la escucha a ciegas, la propuesta de acceso por invitación, los secretos de GitHub que debo crear y lo que necesito decidir o probar yo.
