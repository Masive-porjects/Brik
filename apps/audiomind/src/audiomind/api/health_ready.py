"""Readiness informativo del backend (P0-2 Entrega 2).

``GET /api/health/ready`` reporta el estado de las dependencias de
procesamiento en un contrato GLOBAL de tres estados
(``available`` / ``unavailable`` / ``unknown``), sin ningún campo
dependiente de una sesión (sin caché, sin stems).

Diseño aprobado v14 (correcciones D3/H-1 y H-4):

* **Informativo**: 200 siempre; el estado vive solo en el JSON y ninguna
  ruta de negocio lo consulta para decidir (D8).
* **Aislamiento**: los probes corren en un executor propio con tope de
  5 workers; jamás comparten el pool de DSP ni el gate global (D4).
* **Ciclo de vida de slots (D3)**: la reserva es atómica y sin cola; el
  slot se libera EXACTAMENTE cuando el Future termina
  (``add_done_callback``), nunca cuando la petición HTTP se cancela.
  Cancelar la espera no cancela el trabajo en ejecución.
* **Deadline real (D2)**: wall-clock por petición; al vencer, la espera
  se desengancha (unknown) y el trabajo en vuelo conserva su slot.
* **Sin LLM (H-4)**: fuera del alcance de esta entrega.

Política de durabilidad (P0-3.4.6, re-keyed por el entorno en P0-3.4.7)
-------------------------------------------------------------------
Un Job Store en memoria puede servir en desarrollo, pero en producción
aceptar un job que no sobrevive al proceso es prometer algo que el sistema
no puede cumplir. Con el contrato de entorno (``AUDIOMIND_ENVIRONMENT``,
ver ``config.py``) la política por entorno se deriva de ``environment``:
``production`` requiere un Job Store durable; ``development``/``test`` lo
permiten. Un override explícito (``AUDIOMIND_JOB_STORE_REQUIRE_DURABLE``)
puede alterarlo, pero nunca la flag de auth (``allow_dev_auth``), que es una
señal de identidad de desarrollo y no debe decidir durabilidad.

Este endpoint reporta por separado:

* ``dependencies.job_store``: ¿la implementación elegida es durable?
* ``capabilities.job_creation``: ¿puede este despliegue aceptar jobs nuevos?
* ``job_store``: identidad del backend seleccionado (``supabase``/``memory``)
  y si la durabilidad es obligatoria en este entorno.

Liveness no se toca: ``GET /health`` sigue respondiendo ``ok`` mientras el
proceso viva, aunque el entorno requiera durabilidad. La degradación de
readiness es información para operadores, no un interruptor que apague
rutas que no crean jobs.

Seis señales de salud, por separado (P0-3.4.7):

* **Liveness** ``GET /health``: el proceso responde. Siempre 200 mientras viva.
* **Readiness general** ``GET /api/health/ready``: estado global informativo,
  siempre 200 (estado en el JSON). Cubre DSP/Supabase/Job Store obligatorios.
* **Job creation readiness** ``GET /api/health/ready/jobs``: señal
  independiente del liveness. HTTP 200 con
  ``status: "available"`` cuando ``capabilities.job_creation`` es
  ``available``; HTTP 503 cuando no (``unavailable`` / ``unknown``), fail-closed.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from supabase import Client

from audiomind.config import settings
from audiomind.services import job_store, supabase_client

logger = logging.getLogger(__name__)

router = APIRouter()

_STATES = ("available", "unavailable", "unknown")
_STATE_RANK = {"available": 0, "unknown": 1, "unavailable": 2}
#: Techo duro de workers del executor de probes (decisión aprobada).
_WORKER_CAP = 5
#: Un slot retenido más de N× el timeout duro se reporta como atascado.
_STUCK_FACTOR = 3

#: Seam de tests: importlib.util.find_spec envuelto para poder falsearlo.
_find_spec = importlib.util.find_spec


@dataclass
class _ProbeRuntime:
    """Semáforo + executor dedicados exclusivamente a los probes."""

    slots: threading.BoundedSemaphore
    executor: ThreadPoolExecutor
    workers: int
    hold_started: dict[Future[str], float] = field(default_factory=dict)


def _build_probe_runtime(slots: int, workers: int) -> _ProbeRuntime:
    """Construye un runtime con ambos valores techoados en 5."""
    safe_slots = max(1, min(slots, _WORKER_CAP))
    safe_workers = max(1, min(workers, _WORKER_CAP))
    return _ProbeRuntime(
        slots=threading.BoundedSemaphore(safe_slots),
        executor=ThreadPoolExecutor(
            max_workers=safe_workers, thread_name_prefix="ready-probe"
        ),
        workers=safe_workers,
    )


def _reset_probe_runtime() -> _ProbeRuntime:
    """Reconstruye el runtime con el valor ACTUAL de settings (tests)."""
    global _runtime
    size = max(1, min(settings.ready_max_concurrent_probes, _WORKER_CAP))
    _runtime = _build_probe_runtime(slots=size, workers=size)
    return _runtime


def _get_runtime() -> _ProbeRuntime:
    return _runtime


_runtime = _build_probe_runtime(
    slots=settings.ready_max_concurrent_probes,
    workers=settings.ready_max_concurrent_probes,
)


def _release_slot(runtime: _ProbeRuntime, fut: Future[str]) -> None:
    """Libera el slot EXACTAMENTE una vez, al alcanzar el Future estado
    terminal (D3): éxito, error, cancelación o fin del hilo."""
    runtime.hold_started.pop(fut, None)
    runtime.slots.release()


def _log_stuck_holds(runtime: _ProbeRuntime) -> None:
    """Watchdog (D3): detecta slots retenidos más allá de N× el timeout
    duro. NO libera nada por la fuerza: una liberación forzada crearía
    sobreasignación, que es el defecto que este diseño corrige."""
    now = time.monotonic()
    threshold = settings.ready_probe_hard_timeout_seconds * _STUCK_FACTOR
    for fut, started in list(runtime.hold_started.items()):
        held = now - started
        if held > threshold and not fut.done():
            logger.warning(
                "readiness: slot retenido %.1fs sin completarse "
                "(probe_stuck; recuperación = reinicio del proceso)",
                held,
            )


def _admit(probe: Callable[[], str]) -> tuple[str, Future[str] | None]:
    """Reserva atómica de slot y sometimiento al executor propio (D1).

    Sin capacidad libre → ``busy`` y sin cola. Si ``executor.submit``
    falla, el slot reservado se devuelve de inmediato.
    """
    runtime = _runtime
    if not runtime.slots.acquire(blocking=False):
        _log_stuck_holds(runtime)
        return "busy", None
    try:
        fut = runtime.executor.submit(probe)
    except Exception:
        runtime.slots.release()
        logger.exception("readiness: executor.submit falló; slot devuelto")
        return "submit_failed", None
    runtime.hold_started[fut] = time.monotonic()
    # El callback captura ESTE runtime: la liberación pertenece al trabajo,
    # no a la petición que lo admitió (D3).
    fut.add_done_callback(partial(_release_slot, runtime))
    return "ok", fut


def _consume_async_exception(done: asyncio.Future[str]) -> None:
    """Marca vista la excepción del Future envuelto si la espera ya
    terminó (timeout/cancelación) cuando el probe termina con error."""
    if not done.cancelled():
        done.exception()


async def _await_probe(name: str, fut: Future[str], deadline: float) -> str:
    """Espera el Future hasta el deadline compartido de la petición.

    * **Timeout**: desengancha solo la ESPERA; el trabajo sigue corriendo
      y su slot sigue retenido hasta que el Future termine.
    * **Cancelación** (cliente desconectado): se propaga; el slot lo
      libera el ``done_callback`` cuando el Future termine. Nunca se
      asume que cancelar un Future detiene un hilo ya en ejecución.
    """
    wrapped = asyncio.wrap_future(fut)
    wrapped.add_done_callback(_consume_async_exception)
    remaining = max(0.0, deadline - time.monotonic())
    done, _pending = await asyncio.wait({wrapped}, timeout=remaining)
    if not done:
        logger.warning(
            "readiness: probe %s venció el deadline; el trabajo continúa "
            "en background con su slot retenido",
            name,
        )
        return "unknown"
    try:
        state = wrapped.result()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.warning("readiness: probe %s falló", name, exc_info=True)
        return "unknown"
    if state not in _STATES:
        logger.warning(
            "readiness: probe %s devolvió estado inválido %r", name, state
        )
        return "unknown"
    return state


# ── Probes (chequeos ligeros; sin DSP real, sin llamadas al LLM) ──────────


def _probe_functions() -> dict[str, Callable[[], str]]:
    """Los cuatro probes del contrato; lookup en cada llamada."""
    return {
        "dsp_engine": _probe_dsp_engine,
        "demucs": _probe_demucs,
        "supabase": _probe_supabase,
        "job_store": _probe_job_store,
    }


def _probe_dsp_engine() -> str:
    """Chequeo ligero del motor DSP: los imports directos del engine
    (engine.py:14-16: numpy, pedalboard, soundfile)."""
    try:
        for module in ("numpy", "pedalboard", "soundfile"):
            if _find_spec(module) is None:
                return "unavailable"
        return "available"
    except Exception:
        return "unknown"


def _probe_demucs() -> str:
    """Disponibilidad ligera de Demucs según el modo (D9).

    Aislado: worker aislado + runtime. En proceso: solo runtime. Un
    paquete instalado NO demuestra que una separación funcione: eso lo
    acredita únicamente la prueba funcional (P01), jamás el health check
    (que no ejecuta separaciones ni consume DSP).
    """
    try:
        if (
            settings.demucs_isolated
            and _find_spec("audiomind.processing.demucs_worker") is None
        ):
            return "unavailable"
        if _find_spec("demucs_onnx") is None:
            return "unavailable"
        return "available"
    except Exception:
        return "unknown"


def _probe_supabase() -> str:
    """Supabase a través del chokepoint existente (get_supabase_client).

    Sin credenciales → ``unavailable`` sin abrir conexión alguna.
    """
    client = supabase_client.get_admin_supabase_client()
    if client is None:
        return "unavailable"
    return _supabase_count_probe(client)


def _probe_job_store() -> str:
    """Durabilidad del Job Store seleccionado (P0-3.4.6).

    ``available`` significa que las filas devueltas por una creación de job
    seguirán existiendo tras un reinicio; ``unavailable`` que se está usando
    el fallback en memoria. Un ``SELECT`` que funcionó antes NO demuestra
    nada sobre esto: el estado se deriva de la implementación elegida, nunca
    de un probe exitoso.
    """
    try:
        status = job_store.resolve_job_store_status()
    except Exception:
        return "unknown"
    if status.backend is job_store.JobStoreBackend.UNRESOLVED:
        return "unknown"
    return "available" if status.durable else "unavailable"


def _supabase_count_probe(client: Client) -> str:
    """``SELECT count(*)`` ligero sobre ``masters`` con timeout REAL.

    Reutiliza el cliente existente (base_url y headers ya construidos)
    y acota la operación con ``ready_probe_hard_timeout_seconds`` vía
    httpx: una consulta colgada no puede superar ese límite.

    Estados: timeout → ``unknown`` (indeterminación, no evidencia de
    fallo); error de conexión/HTTP → ``unavailable``.
    """
    base_url = str(client.postgrest.base_url).rstrip("/")
    headers: dict[str, str] = dict(client.postgrest.headers)
    headers["Prefer"] = "count=exact"
    try:
        with httpx.Client(
            timeout=settings.ready_probe_hard_timeout_seconds
        ) as http_client:
            response = http_client.get(
                f"{base_url}/masters",
                params={"select": "id", "limit": "1"},
                headers=headers,
            )
            response.raise_for_status()
    except httpx.TimeoutException:
        return "unknown"
    except httpx.HTTPError:
        return "unavailable"
    except Exception:
        return "unknown"
    return "available"


# ── Agregación (D5/D6) ────────────────────────────────────────────────────


def _worst(*states: str) -> str:
    """Peor estado con precedencia unavailable > unknown > available (D6)."""
    return max(
        states,
        key=lambda state: _STATE_RANK.get(state, _STATE_RANK["unknown"]),
    )


def _aggregate(
    results: dict[str, str],
    *,
    store_status: job_store.JobStoreStatus | None = None,
) -> dict[str, Any]:
    """Estado global a partir de los resultados por dependencia (D5/D6).

    * Obligatorias: ``dsp_engine`` siempre; ``supabase`` solo en
      producción (``allow_dev_auth=False`` → auth falla cerrado);
      ``job_store`` solo cuando la política exige durabilidad (P0-3.4.6).
    * ``demucs`` NO es obligatoria global: gatilla ``capabilities.mix``
      (mezcla nueva = DSP + Demucs) y se reporta en ``dependencies``.
    * Una dependencia opcional caída no degrada el estado global.

    ``job_store`` (dependencia) responde "¿el store es durable?" y
    ``capabilities.job_creation`` responde la pregunta que de verdad importa:
    "¿puede este despliegue aceptar jobs nuevos?". En desarrollo con el
    fallback en memoria la primera es ``unavailable`` y la segunda
    ``available``: los jobs funcionan, solo que dentro del proceso.
    """
    dsp = results["dsp_engine"]
    demucs = results["demucs"]
    supabase = results["supabase"]
    store = results["job_store"]
    required = job_store.durability_required()

    mandatory: dict[str, str] = {"dsp_engine": dsp}
    # P0-3.4.7: the mandatory set follows the environment contract, not the
    # auth flag. Production authenticates real users (fail closed on an
    # unvalidatable token), so its readiness must include the auth backend.
    if settings.environment == "production":
        mandatory["supabase"] = supabase
    if required:
        mandatory["job_store"] = store
    if any(state == "unavailable" for state in mandatory.values()):
        status = "unavailable"
    elif any(state == "unknown" for state in mandatory.values()):
        status = "unknown"
    else:
        status = "healthy"

    if store == "available":
        job_creation = "available"
    elif store == "unknown":
        job_creation = "unknown"
    else:
        # Process-local store: acceptable only where durability is optional.
        job_creation = "unavailable" if required else "available"

    resolved = (
        store_status if store_status is not None else job_store.job_store_status()
    )
    return {
        "status": status,
        "checked_at": datetime.now(UTC).isoformat(),
        "capabilities": {
            "dsp_engine": dsp,
            "mastering": dsp,
            # Mezcla NUEVA = DSP + Demucs (caché por sesión: fuera del
            # contrato global; la decide split_audio en el punto de consumo).
            "mix": _worst(dsp, demucs),
            "job_creation": job_creation,
        },
        "dependencies": {
            "dsp_engine": dsp,
            "demucs": demucs,
            "supabase": supabase,
            "job_store": store,
        },
        # Identity of the selected backend, not a probe result: operators
        # need to know whether job rows survive a restart without reading logs.
        "job_store": {
            "backend": resolved.backend.value,
            "durable": resolved.durable,
            "durable_required": resolved.durable_required,
        },
    }


async def _readiness_snapshot() -> dict[str, Any]:
    """Admite los probes con capacidad limitada y agrega con deadline."""
    deadline = time.monotonic() + settings.ready_deadline_seconds
    results: dict[str, str] = {}
    inflight: list[tuple[str, Future[str]]] = []
    for name, probe in _probe_functions().items():
        outcome, fut = _admit(probe)
        if fut is None:
            logger.warning(
                "readiness: probe %s no iniciado (%s)", name, outcome
            )
            results[name] = "unknown"
        else:
            inflight.append((name, fut))
    for name, fut in inflight:
        results[name] = await _await_probe(name, fut, deadline)
    return _aggregate(results)


# ── Endpoint ──────────────────────────────────────────────────────────────


@router.get(
    "/health/ready",
    summary="Readiness de dependencias de procesamiento (informativo)",
)
async def health_ready() -> JSONResponse:
    """200 SIEMPRE: el estado operativo vive únicamente en el JSON.

    Informativo por diseño (D8): ninguna ruta de negocio lo consulta
    para decidir. Un fallo interno del snapshot se reporta como
    ``unknown``, nunca como error HTTP.
    """
    try:
        snapshot = await _readiness_snapshot()
    except Exception:
        logger.exception("readiness: snapshot falló; se responde unknown")
        snapshot = _aggregate(
            {
                "dsp_engine": "unknown",
                "demucs": "unknown",
                "supabase": "unknown",
                "job_store": "unknown",
            }
        )
    return JSONResponse(status_code=200, content=snapshot)


@router.get(
    "/health/ready/jobs",
    summary="Job creation readiness (fail-closed)",
)
async def health_ready_jobs() -> JSONResponse:
    """Señal independiente e independiente del liveness: ¿se puede crear un job ahora?

    P0-3.4.7. Diferida de ``GET /api/health/ready`` (readiness general, siempre
    200 informativo): aquí la respuesta lleva semántica de capacidad. HTTP 200
    con ``status: "available"`` solo cuando ``capabilities.job_creation`` es
    ``available`` (Job Store durable resuelto, o no durable requerido). HTTP
    503 cuando no: ``unavailable`` (fallback en memoria bajo política durable)
    o ``unknown`` (probe sin completar / error). Fail-closed: si no se puede
    probar la capacidad, no se reporta lista para crear.

    El cuerpo no incluye credenciales ni detalles de infraestructura: solo el
    estado, la identidad del backend duradero y la política que aplica.
    """
    try:
        snapshot = await _readiness_snapshot()
    except Exception:
        logger.exception("readiness: snapshot falló; se responde unknown")
        snapshot = _aggregate(
            {
                "dsp_engine": "unknown",
                "demucs": "unknown",
                "supabase": "unknown",
                "job_store": "unknown",
            }
        )
    job_creation = snapshot["capabilities"]["job_creation"]
    body = {
        "status": job_creation,
        "job_creation": job_creation,
        "checked_at": snapshot["checked_at"],
        "job_store": snapshot["job_store"],
    }
    return JSONResponse(
        status_code=200 if job_creation == "available" else 503,
        content=body,
    )
