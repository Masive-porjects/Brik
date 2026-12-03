# BrikMaster --- Ideas de arquitectura y evolución inspiradas en Moises / Music AI

**Estado:** documento de referencia arquitectónica\
**Clasificación:** ideas y principios propuestos; no constituyen
aprobación de diseño, implementación ni release.\
**Propósito:** conservar las ideas útiles para la evolución de
BrikMaster y contrastarlas con la arquitectura y el código reales antes
de tomar decisiones.

------------------------------------------------------------------------

## 1. Visión de producto

BrikMaster debería evolucionar de una herramienta de
procesamiento/mastering hacia una plataforma de producción musical
asistida por IA.

La ambición puede organizarse en cuatro capacidades de producto:

1.  **Creation Engine:** generación y asistencia creativa para ideas,
    arreglos, sonidos y contenido musical.
2.  **DSP Engine:** procesamiento de audio propio, análisis, separación,
    mastering y transformación.
3.  **Intelligence Engine:** análisis musical, comprensión de pistas,
    recomendaciones y orquestación de capacidades de IA.
4.  **Studio Engine:** experiencia de edición no destructiva,
    organización de proyectos, sesiones, pistas, regiones y versiones.

Esto es una dirección de producto, no una afirmación de que todas estas
capacidades existan actualmente.

## 2. Referencia de producto: Moises / Music AI

Las referencias compartidas para estudiar capacidades y contratos son:

-   https://extensions.moises.ai/
-   https://extensions.moises.ai/api-reference
-   https://music.ai/docs/getting-started/introduction/
-   Centro de ayuda de Moises AI Studio.

Capacidades observables que sirven como referencia de producto:

-   Separación de stems.
-   Conversión y transformación de voces.
-   Auto-Mix y mastering.
-   Edición de audio desde navegador.
-   Regeneración parcial de contenido.
-   Detección o análisis de acordes, tonalidad, BPM y métrica.

**Precaución:** estas capacidades observables no permiten afirmar cómo
está implementada internamente la arquitectura de Moises. BrikMaster
debe adoptar principios útiles, no intentar copiar una arquitectura
interna que no conocemos.

La API de extensiones de Moises está orientada a extensiones dentro de
Moises Studio; no debe tratarse como una API REST genérica para el
backend de BrikMaster. Music AI es una alternativa distinta que puede
evaluarse como proveedor externo mediante su API, contratos asíncronos y
mecanismos de transferencia de archivos. Sus precios, límites y
condiciones deben verificarse de nuevo antes de cualquier decisión
comercial o técnica.

## 3. Modelo de dominio candidato

Como modelo conceptual de largo plazo, evaluar:

`Project → Session → Track → Region → Asset → Processing Job`

-   **Project:** contenedor principal del trabajo musical.
-   **Session:** contexto de trabajo o arreglo dentro del proyecto.
-   **Track:** pista lógica que organiza material musical.
-   **Region:** fragmento o intervalo de una pista, descrito de forma no
    destructiva.
-   **Asset:** archivo o recurso de audio inmutable, identificado y
    versionado.
-   **Processing Job:** operación asíncrona que consume entradas y
    produce resultados.

Este modelo es una hipótesis de dominio que debe contrastarse con las
entidades y tablas actuales. No implica crear ahora todas estas
entidades ni migrar el esquema de base de datos.

## 4. Arquitectura actual que debe respetarse al analizar el repositorio

La topología conocida del proyecto es:

-   Frontend en **Vercel**.
-   **Cloudflare Worker** `waveai-orchestrator`.
-   **Cloudflare Container** `waveai-orchestrator-dspcontainer`.
-   **R2** para almacenamiento de audio.
-   **Supabase** para autenticación y datos/jobs.

**Railway no forma parte de la arquitectura actual.**

La arquitectura real, los límites de confianza, las rutas de ejecución y
las responsabilidades deben verificarse en el repositorio y
configuración vigente. No asumir que la separación nominal entre Worker
y Container constituye por sí sola una frontera de seguridad.

## 5. Abstracción de proveedores de procesamiento

### Idea candidata: `ProcessingProvider`

Evaluar una interfaz interna que permita que BrikMaster use motores
propios o proveedores externos sin acoplar el frontend ni el dominio a
un proveedor específico.

Responsabilidades potenciales:

-   Aceptar una solicitud de procesamiento normalizada.
-   Validar capacidades y parámetros.
-   Crear o iniciar el trabajo remoto.
-   Consultar estado y progreso.
-   Recuperar el resultado.
-   Normalizar errores y estados.
-   Exponer metadatos mínimos y necesarios al orquestador.

El frontend debería hablar con contratos propios de BrikMaster, no
directamente con Music AI u otro proveedor.

**No aprobado:** no crear la interfaz ni integrar un proveedor hasta
identificar las abstracciones, contratos y cambios locales que ya
existen.

### Transferencia de audio

Si se evalúa un proveedor externo:

1.  BrikMaster conserva la autoridad sobre usuarios, proyectos, pistas y
    jobs internos.
2.  El proveedor recibe únicamente los archivos y parámetros
    imprescindibles.
3.  Usar mecanismos temporales y acotados de transferencia, como URLs
    firmadas de lectura/escritura cuando sean apropiadas.
4.  No entregar credenciales de Supabase o R2 al proveedor.
5.  No enviar `user_id`, metadatos privados de proyectos ni información
    interna innecesaria.
6.  Mantener separado el ID del job remoto del ID del job interno de
    BrikMaster.

La transferencia debe considerar expiración, permisos, tamaño, tipo de
contenido, integridad, reintentos, eliminación y trazabilidad.

## 6. Regla de durabilidad para resultados externos

Un job interno de BrikMaster no debería declararse `SUCCEEDED` solo
porque el proveedor externo informe que terminó.

Regla candidata:

1.  El proveedor confirma que terminó el procesamiento.
2.  BrikMaster descarga o recupera el resultado.
3.  BrikMaster sube el resultado a su propio R2.
4.  Se confirma que el objeto remoto existe y es legible según el
    mecanismo disponible.
5.  Se persiste la referencia interna del asset en Supabase.
6.  Se verifica que la referencia persistida corresponde al objeto
    confirmado.
7.  Solo entonces el job interno puede alcanzar `SUCCEEDED`.

Si alguno de estos pasos falla, el job debe permanecer en un estado no
exitoso recuperable o terminal según una política explícita. La política
exacta debe diseñarse a partir de los contratos reales de almacenamiento
y jobs.

## 7. Assets inmutables y edición no destructiva

Principios candidatos:

-   Los assets de audio procesados se tratan como objetos inmutables.
-   Una nueva transformación produce un nuevo asset, no sobrescribe
    silenciosamente el original.
-   Las pistas pueden apuntar a una versión activa, por ejemplo mediante
    un concepto equivalente a `active_asset_id`.
-   El historial puede modelarse mediante versiones de pista o
    relaciones de asset, si el dominio actual lo justifica.
-   Las regiones describen recortes, posiciones, ganancias u otros
    parámetros de edición sin alterar destructivamente el archivo
    fuente.
-   Las operaciones de renderizado generan nuevos resultados trazables.

No asumir que deben crearse literalmente `track_versions` o
`active_asset_id`: primero comprobar si el modelo actual ya resuelve
estas necesidades con otras estructuras.

## 8. División de responsabilidades DSP / navegador

Principio candidato:

-   El navegador puede encargarse de reproducción, controles
    interactivos y visualizaciones ligeras mediante capacidades como
    `AudioContext` y `AnalyserNode`.
-   El procesamiento pesado, determinista o costoso debe ejecutarse en
    los servicios de procesamiento adecuados.
-   La visualización no debe convertirse en autoridad sobre el estado
    real del job ni sobre la persistencia del audio.
-   La experiencia de Studio debe distinguir claramente entre preview,
    procesamiento en curso y resultado persistido.

## 9. Seguridad, identidad y aislamiento (C2)

La posición del owner es que la resistencia a ejecución arbitraria de
código dentro del mismo proceso es un requisito obligatorio del objetivo
de seguridad de producción.

No declarar que existe una frontera de confianza solo porque haya
separación de módulos, clases, funciones, interfaces o servicios
nominales.

La evaluación debe comprobar, con evidencia:

-   Separación efectiva entre emisor de autorización, verificador y
    consumidor.
-   Credenciales disponibles para cada componente.
-   Permisos efectivos sobre Supabase y R2.
-   Accesos directos alternativos que permitan saltarse el flujo
    autorizado.
-   Capacidad de un componente comprometido para falsificar identidad o
    apropiarse de recursos.
-   Aislamiento real del proceso y del entorno de ejecución.
-   Resistencia a bypasses y ejecución arbitraria dentro del mismo
    proceso.
-   Evidencia de pruebas negativas y de no-bypass.

Una propuesta como "el container no tiene acceso directo a Supabase;
recibe un token acotado y URLs firmadas de R2" puede ser una dirección
de análisis, pero **no prueba por sí sola C2**. Deben revisarse también
credenciales alternativas, permisos, rutas directas, autoridad del
verificador y separación real.

El estado de cumplimiento C2 conocido sigue siendo **NOT VERIFIED**. La
condición de gate obligatorio no autoriza por sí misma una
implementación ni un release.

## 10. Concurrencia, cancelación y fencing

Un fencing token podría ayudar a evitar que un worker antiguo escriba
después de perder la autoridad sobre un job, pero no equivale a
autenticación ni constituye una garantía aislada.

Para que sea útil, el sistema tendría que validar atómicamente, en el
punto de escritura:

-   Que el token corresponde a la ejecución vigente.
-   Que la versión o generación del job sigue siendo la actual.
-   Que el estado permite esa transición.
-   Que el job no fue cancelado ni alcanzó un estado terminal
    incompatible.
-   Que una ejecución obsoleta no puede publicar resultados ni
    sobrescribir referencias.

Un lease o heartbeat por sí solo no es mutex ni fencing. La solución
debe considerar carreras, expiración, reintentos, cancelación, workers
duplicados, recuperación y escrituras tardías.

No modificar los mecanismos actuales de concurrencia/cancelación sin
reconstruir primero sus garantías y pruebas existentes.

## 11. Principios de integración

-   El frontend consume contratos propios de BrikMaster.
-   El orquestador conserva el control del ciclo de vida interno de
    jobs.
-   Los proveedores externos son adaptadores sustituibles, no autoridad
    del dominio.
-   Los IDs internos y externos nunca se confunden.
-   La identidad y autorización se verifican en el servidor y en el
    punto donde se accede al recurso.
-   Los assets confirmados y las referencias persistidas deben mantener
    consistencia.
-   Los resultados son trazables y, preferiblemente, no destructivos.
-   Las operaciones asíncronas contemplan duplicados, reintentos,
    cancelación y recuperación.
-   Las capacidades nuevas se integran sin degradar seguridad,
    integridad ni concurrencia.

## 12. Qué debe hacerse antes de aprobar estas ideas

1.  Reconstruir los contratos y flujos reales existentes.
2.  Identificar qué conceptos ya están implementados, cuáles están
    incompletos y cuáles solo existen como propuesta.
3.  Comparar las ideas con los cambios locales existentes, sin
    sobrescribirlos ni descartarlos.
4.  Resolver contradicciones con evidencia del código, tests y
    configuración.
5.  Consolidar decisiones repetidas en una matriz única de decisiones y
    dependencias.
6.  Identificar el mínimo conjunto de cambios que aporta valor sin abrir
    una re-arquitectura innecesaria.
7.  Solicitar aprobación explícita del owner antes de implementar
    cambios que alteren contratos, seguridad, persistencia o
    arquitectura.

## 13. Estado de aprobación

  -----------------------------------------------------------------------
  Área                                Estado
  ----------------------------------- -----------------------------------
  Visión de plataforma musical        Dirección de producto
  asistida por IA                     

  Modelo Project → Session → Track →  Candidato conceptual
  Region → Asset → Processing Job     

  `ProcessingProvider`                Propuesta no aprobada

  Proveedor externo Music AI          Investigación; no dependencia
                                      aprobada

  Transferencia temporal de audio     Principio candidato; diseño
                                      pendiente

  Assets inmutables/versionados       Principio candidato; contraste
                                      pendiente

  Edición no destructiva              Principio candidato

  DSP pesado en backend /             Principio candidato
  visualización ligera en navegador   

  Fencing token                       Técnica candidata; garantías
                                      pendientes

  C2 como gate obligatorio            Posición del owner confirmada

  Cumplimiento técnico C2             NOT VERIFIED

  Implementación derivada de este     No autorizada
  documento                           

  Release basado en garantías aún no  No autorizado
  verificadas                         
  -----------------------------------------------------------------------

------------------------------------------------------------------------

**Regla de trabajo:** este documento es una referencia para contrastar
con el estado real de BrikMaster, no una lista de tareas aprobadas. La
prioridad es integrar y cerrar lo que ya está construido, resolver
bloqueantes demostrables y avanzar hacia un producto lanzable sin
multiplicar auditorías ni debilitar las garantías fundamentales.
