"""P0-2 Entrega 2 — ``/api/health/ready``: contrato, agregación y slots.

Diseño aprobado v14 (con las correcciones D3/H-1 y H-4):

* readiness es 100% informativo: jamás gatea operaciones de negocio;
* los probes corren en un executor PROPIO (máx. 5 workers), nunca en
  ``demo_guard.DSP_THREAD_POOL`` ni tomando ``demo_guard.gate()``;
* el slot se libera exactamente cuando el Future termina (done_callback),
  no cuando la petición HTTP se cancela;
* el deadline de readiness es real: la respuesta vuelve aunque un probe
  siga colgado, y el trabajo en vuelo conserva su slot hasta terminar;
* sin disponibilidad LLM (fuera de alcance) y sin estados por sesión.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from audiomind.api import health_ready
from audiomind.config import settings
from audiomind.main import app
from audiomind.services import demo_guard

client = TestClient(app)

_STATES = ("available", "unavailable", "unknown")


def _free_slots(runtime: health_ready._ProbeRuntime) -> int:
    """Cuántos slots están libres, sin robar ninguno."""
    free = 0
    while runtime.slots.acquire(blocking=False):
        free += 1
    for _ in range(free):
        runtime.slots.release()
    return free


def _install_probe_runtime(slots: int, workers: int) -> health_ready._ProbeRuntime:
    """Construye un runtime de prueba y lo instala como global: ``_admit``
    reserva contra el runtime global del módulo, no contra uno local."""
    runtime = health_ready._build_probe_runtime(slots, workers)
    health_ready._runtime = runtime
    return runtime


def _wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# ── Contrato del endpoint ─────────────────────────────────────────────────


def test_ready_endpoint_returns_200_with_contract_shape() -> None:
    """200 siempre; estado solo en el JSON; sin campos por sesión (D7)."""
    response = client.get("/api/health/ready")
    assert response.status_code == 200

    body = response.json()
    assert set(body) == {"status", "checked_at", "capabilities", "dependencies"}
    assert body["status"] in {"healthy", "unavailable", "unknown"}
    datetime.fromisoformat(body["checked_at"])  # ISO parseable

    assert set(body["capabilities"]) == {"dsp_engine", "mix", "mastering"}
    assert set(body["dependencies"]) == {"dsp_engine", "demucs", "supabase"}
    for group in ("capabilities", "dependencies"):
        for value in body[group].values():
            assert value in _STATES

    # Nada de estado de caché/stems/sesión en el contrato global.
    flat = str(body).lower()
    assert "stems" not in flat
    assert "cache" not in flat
    assert "session" not in flat


def test_ready_endpoint_deterministic_fields() -> None:
    """mastering = dsp_engine; mix = peor(dsp, demucs) (matriz v14)."""
    body = client.get("/api/health/ready").json()
    dsp = body["dependencies"]["dsp_engine"]
    demucs = body["dependencies"]["demucs"]
    assert body["capabilities"]["dsp_engine"] == dsp
    assert body["capabilities"]["mastering"] == dsp
    worst = health_ready._worst(dsp, demucs)
    assert body["capabilities"]["mix"] == worst


def test_ready_supabase_unconfigured_is_reported_without_network() -> None:
    """El sello de conftest (cliente None) se reporta unavailable, sin red."""
    body = client.get("/api/health/ready").json()
    assert body["dependencies"]["supabase"] == "unavailable"


def test_legacy_health_endpoint_unchanged() -> None:
    """/health original intacto (regresión)."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


# ── Agregación (D5/D6) ────────────────────────────────────────────────────


def _results(
    dsp: str = "available",
    demucs: str = "available",
    supabase: str = "available",
) -> dict[str, str]:
    return {"dsp_engine": dsp, "demucs": demucs, "supabase": supabase}


def test_aggregate_all_available_is_healthy() -> None:
    snapshot = health_ready._aggregate(_results())
    assert snapshot["status"] == "healthy"
    assert snapshot["capabilities"]["mix"] == "available"


def test_aggregate_dsp_down_is_unavailable() -> None:
    snapshot = health_ready._aggregate(_results(dsp="unavailable"))
    assert snapshot["status"] == "unavailable"
    assert snapshot["capabilities"]["mastering"] == "unavailable"
    assert snapshot["capabilities"]["mix"] == "unavailable"


def test_aggregate_demucs_down_keeps_global_healthy_but_mix_unavailable() -> None:
    """D5: demucs gatilla capabilities.mix, no el estado global."""
    snapshot = health_ready._aggregate(_results(demucs="unavailable"))
    assert snapshot["status"] == "healthy"
    assert snapshot["capabilities"]["mix"] == "unavailable"
    assert snapshot["dependencies"]["demucs"] == "unavailable"


def test_aggregate_supabase_optional_in_dev_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Con allow_dev_auth=True (dev/test) Supabase es opcional (D5)."""
    monkeypatch.setattr(settings, "allow_dev_auth", True)
    snapshot = health_ready._aggregate(_results(supabase="unavailable"))
    assert snapshot["status"] == "healthy"
    snapshot_unknown = health_ready._aggregate(_results(supabase="unknown"))
    assert snapshot_unknown["status"] == "healthy"


def test_aggregate_supabase_mandatory_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin allow_dev_auth (producción) Supabase es obligatoria (D5)."""
    monkeypatch.setattr(settings, "allow_dev_auth", False)
    snapshot = health_ready._aggregate(_results(supabase="unavailable"))
    assert snapshot["status"] == "unavailable"
    snapshot_unknown = health_ready._aggregate(_results(supabase="unknown"))
    assert snapshot_unknown["status"] == "unknown"


def test_aggregate_precedence_unavailable_over_unknown() -> None:
    """D6: unavailable > unknown > available sobre el conjunto obligatorio."""
    snapshot = health_ready._aggregate(
        _results(dsp="unavailable", supabase="unknown")
    )
    # dsp es obligatoria siempre: unavailable gana aunque haya unknown.
    assert snapshot["status"] == "unavailable"
    snapshot_unknown = health_ready._aggregate(_results(dsp="unknown"))
    assert snapshot_unknown["status"] == "unknown"


# ── Probes individuales (D9) ──────────────────────────────────────────────


def test_dsp_probe_available_when_all_modules_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health_ready, "_find_spec", lambda name: object())
    assert health_ready._probe_dsp_engine() == "available"


def test_dsp_probe_unavailable_when_module_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake(name: str) -> Any:
        return None if name == "pedalboard" else object()

    monkeypatch.setattr(health_ready, "_find_spec", fake)
    assert health_ready._probe_dsp_engine() == "unavailable"


def test_dsp_probe_unknown_on_unexpected_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake(name: str) -> Any:
        raise RuntimeError("finder exploded")

    monkeypatch.setattr(health_ready, "_find_spec", fake)
    assert health_ready._probe_dsp_engine() == "unknown"


def test_demucs_probe_isolated_mode_checks_worker_and_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "demucs_isolated", True)
    checked: list[str] = []

    def fake(name: str) -> Any:
        checked.append(name)
        return object()

    monkeypatch.setattr(health_ready, "_find_spec", fake)
    assert health_ready._probe_demucs() == "available"
    assert checked == ["audiomind.processing.demucs_worker", "demucs_onnx"]


def test_demucs_probe_in_process_mode_checks_only_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "demucs_isolated", False)
    checked: list[str] = []

    def fake(name: str) -> Any:
        checked.append(name)
        return object()

    monkeypatch.setattr(health_ready, "_find_spec", fake)
    assert health_ready._probe_demucs() == "available"
    assert checked == ["demucs_onnx"]


def test_demucs_probe_unavailable_when_worker_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "demucs_isolated", True)

    def fake(name: str) -> Any:
        return None if name.endswith("demucs_worker") else object()

    monkeypatch.setattr(health_ready, "_find_spec", fake)
    assert health_ready._probe_demucs() == "unavailable"


def test_demucs_probe_unavailable_when_runtime_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "demucs_isolated", True)

    def fake(name: str) -> Any:
        return None if name == "demucs_onnx" else object()

    monkeypatch.setattr(health_ready, "_find_spec", fake)
    assert health_ready._probe_demucs() == "unavailable"


# ── Probe de Supabase: timeout REAL de la operación ───────────────────────


class _FakeRest:
    base_url = "https://example.supabase.co/rest/v1"
    headers: dict[str, str] = {"apikey": "k", "authorization": "Bearer k"}


class _FakeSupabaseClient:
    postgrest = _FakeRest()


class _FakeResponse:
    def raise_for_status(self) -> None:
        return None


def test_supabase_probe_unconfigured_is_unavailable() -> None:
    """Sin credenciales (o sellado en tests): unavailable, cero red."""
    assert health_ready._probe_supabase() == "unavailable"


def test_supabase_probe_uses_real_hard_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La operación de red lleva timeout explícito (no ficticio)."""
    recorded: dict[str, Any] = []

    class _Recorder:
        def __init__(self, **kwargs: Any) -> None:
            recorded.append(kwargs)

        def __enter__(self) -> _Recorder:
            return self

        def __exit__(self, *_exc: Any) -> None:
            return None

        def get(self, *_args: Any, **_kwargs: Any) -> _FakeResponse:
            return _FakeResponse()

    monkeypatch.setattr(health_ready.httpx, "Client", _Recorder)
    state = health_ready._supabase_count_probe(_FakeSupabaseClient())
    assert state == "available"
    assert recorded, "no se construyó el cliente httpx"
    assert (
        recorded[0]["timeout"] == settings.ready_probe_hard_timeout_seconds
    ), "el probe debe acotar la operación con el timeout duro configurado"


def test_supabase_probe_timeout_maps_to_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _TimeoutClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def __enter__(self) -> _TimeoutClient:
            return self

        def __exit__(self, *_exc: Any) -> None:
            return None

        def get(self, *_args: Any, **_kwargs: Any) -> _FakeResponse:
            raise httpx.ReadTimeout("read timed out")

    monkeypatch.setattr(health_ready.httpx, "Client", _TimeoutClient)
    assert health_ready._supabase_count_probe(_FakeSupabaseClient()) == "unknown"


def test_supabase_probe_connect_error_maps_to_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ConnectClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def __enter__(self) -> _ConnectClient:
            return self

        def __exit__(self, *_exc: Any) -> None:
            return None

        def get(self, *_args: Any, **_kwargs: Any) -> _FakeResponse:
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(health_ready.httpx, "Client", _ConnectClient)
    assert (
        health_ready._supabase_count_probe(_FakeSupabaseClient())
        == "unavailable"
    )


# ── Ciclo de vida de slots (D3 corregido / H-1) ───────────────────────────


async def test_cancelled_wait_keeps_slot_for_running_future() -> None:
    """Cancelación HTTP con Future EN EJECUCIÓN: el slot queda reservado
    hasta que el hilo termina; la liberación es del done_callback."""
    runtime = _install_probe_runtime(slots=1, workers=1)
    release = threading.Event()

    def blocker() -> str:
        release.wait(timeout=10)
        return "available"

    try:
        outcome, fut = health_ready._admit(blocker)
        assert outcome == "ok"
        assert fut is not None
        assert _free_slots(runtime) == 0  # reservado

        waiter = asyncio.create_task(
            health_ready._await_probe("dsp_engine", fut, time.monotonic() + 5)
        )
        await asyncio.sleep(0.05)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter

        # El Future sigue corriendo: la cancelación NO libera el slot.
        assert not fut.done()
        assert _free_slots(runtime) == 0

        release.set()
        assert await asyncio.to_thread(fut.result, timeout=5) == "available"
        assert _wait_until(lambda: _free_slots(runtime) == 1)
    finally:
        release.set()
        health_ready._reset_probe_runtime()


async def test_cancelled_wait_keeps_slot_for_pending_future() -> None:
    """Cancelación HTTP con Future PENDIENTE (en cola): el slot solo se
    libera cuando el Future alcanza estado terminal."""
    runtime = _install_probe_runtime(slots=2, workers=1)
    release_a = threading.Event()
    release_b = threading.Event()

    def probe_a() -> str:
        release_a.wait(timeout=10)
        return "available"

    def probe_b() -> str:
        release_b.wait(timeout=10)
        return "available"

    try:
        outcome_a, fut_a = health_ready._admit(probe_a)
        assert outcome_a == "ok" and fut_a is not None
        await asyncio.sleep(0.05)  # A ocupa al único worker

        outcome_b, fut_b = health_ready._admit(probe_b)
        assert outcome_b == "ok" and fut_b is not None
        assert not fut_b.done()  # B queda PENDIENTE en la cola

        waiter = asyncio.create_task(
            health_ready._await_probe("demucs", fut_b, time.monotonic() + 5)
        )
        await asyncio.sleep(0.05)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter

        # Ninguno de los dos libera nada: ambos siguen reteniendo slot.
        assert _free_slots(runtime) == 0

        release_a.set()
        release_b.set()
        assert await asyncio.to_thread(fut_a.result, timeout=5) == "available"
        assert await asyncio.to_thread(fut_b.result, timeout=5) == "available"
        assert _wait_until(lambda: _free_slots(runtime) == 2)
    finally:
        release_a.set()
        release_b.set()
        health_ready._reset_probe_runtime()


async def test_deadline_timeout_returns_unknown_and_keeps_slot() -> None:
    """Timeout con Future EN EJECUCIÓN: la espera termina (unknown) pero
    el slot sigue tomado hasta que el trabajo real termine."""
    runtime = _install_probe_runtime(slots=1, workers=1)
    release = threading.Event()

    def blocker() -> str:
        release.wait(timeout=10)
        return "available"

    try:
        outcome, fut = health_ready._admit(blocker)
        assert outcome == "ok" and fut is not None

        started = time.monotonic()
        state = await health_ready._await_probe(
            "dsp_engine", fut, time.monotonic() + 0.05
        )
        elapsed = time.monotonic() - started

        assert state == "unknown"
        assert elapsed < 2.0  # la espera es real y acotada
        assert _free_slots(runtime) == 0  # el hilo sigue vivo: slot retenido

        release.set()
        await asyncio.to_thread(fut.result, timeout=5)
        assert _wait_until(lambda: _free_slots(runtime) == 1)
    finally:
        release.set()
        health_ready._reset_probe_runtime()


async def test_deadline_timeout_with_pending_future() -> None:
    """Timeout con Future PENDIENTE (en cola): unknown, slot retenido
    hasta que el Future efectivamente corre y termina."""
    runtime = _install_probe_runtime(slots=2, workers=1)
    release_a = threading.Event()
    release_b = threading.Event()

    def probe_a() -> str:
        release_a.wait(timeout=10)
        return "available"

    def probe_b() -> str:
        release_b.wait(timeout=10)
        return "available"

    try:
        _, fut_a = health_ready._admit(probe_a)
        await asyncio.sleep(0.05)
        _, fut_b = health_ready._admit(probe_b)
        assert fut_a is not None and fut_b is not None
        assert not fut_b.done()

        state = await health_ready._await_probe(
            "demucs", fut_b, time.monotonic() + 0.05
        )
        assert state == "unknown"
        assert _free_slots(runtime) == 0

        release_a.set()
        release_b.set()
        await asyncio.to_thread(fut_a.result, timeout=5)
        await asyncio.to_thread(fut_b.result, timeout=5)
        assert _wait_until(lambda: _free_slots(runtime) == 2)
    finally:
        release_a.set()
        release_b.set()
        health_ready._reset_probe_runtime()


async def test_admission_without_capacity_reports_busy() -> None:
    runtime = _install_probe_runtime(slots=1, workers=1)
    release = threading.Event()

    def blocker() -> str:
        release.wait(timeout=10)
        return "available"

    try:
        outcome, _ = health_ready._admit(blocker)
        assert outcome == "ok"
        outcome2, fut2 = health_ready._admit(lambda: "available")
        assert outcome2 == "busy"
        assert fut2 is None  # sin cola: se rechaza al admitir
        assert _free_slots(runtime) == 0
    finally:
        release.set()
        health_ready._reset_probe_runtime()


async def test_submit_failure_releases_slot_immediately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si executor.submit() falla, el slot reservado se devuelve ya."""
    runtime = _install_probe_runtime(slots=1, workers=1)
    try:

        def boom(_fn: Callable[[], str]) -> Any:
            raise RuntimeError("executor closed")

        monkeypatch.setattr(runtime.executor, "submit", boom)
        outcome, fut = health_ready._admit(lambda: "available")
        assert outcome == "submit_failed"
        assert fut is None
        assert _free_slots(runtime) == 1  # liberado en el camino de error
    finally:
        health_ready._reset_probe_runtime()


async def test_snapshot_maps_busy_probes_to_unknown() -> None:
    """Sin capacidad: el probe se reporta unknown (no hay cola, D1)."""
    _install_probe_runtime(slots=1, workers=1)
    release = threading.Event()

    def blocker() -> str:
        release.wait(timeout=10)
        return "available"

    originals = health_ready._probe_functions()

    def busy_functions() -> dict[str, Callable[[], str]]:
        return {name: blocker for name in originals}

    try:
        health_ready._probe_functions = busy_functions  # type: ignore[assignment]
        _, first = health_ready._admit(blocker)
        assert first is not None  # única capacidad, tomada por este test

        snapshot = await health_ready._readiness_snapshot()
        for state in (
            snapshot["dependencies"]["dsp_engine"],
            snapshot["dependencies"]["demucs"],
            snapshot["dependencies"]["supabase"],
        ):
            assert state == "unknown"
        assert snapshot["status"] == "unknown"
    finally:
        health_ready._probe_functions = originals  # type: ignore[assignment]
        release.set()
        health_ready._reset_probe_runtime()


def test_executor_isolated_from_dsp_pool() -> None:
    """Condición 3: los probes jamás comparten executor/gate con DSP."""
    import inspect

    runtime = health_ready._get_runtime()
    assert runtime.executor is not demo_guard.DSP_THREAD_POOL
    source = inspect.getsource(health_ready)
    assert "demo_guard" not in source
    assert "DSP_THREAD_POOL" not in source


def test_runtime_caps_workers_at_five(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ready_max_concurrent_probes", 99)
    runtime = health_ready._reset_probe_runtime()
    assert runtime.workers == 5
    assert _free_slots(runtime) == 5


def test_ready_endpoint_deadline_is_real_with_hanging_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Condición: timeout real. Un probe colgado no congela la respuesta."""
    monkeypatch.setattr(settings, "ready_deadline_seconds", 0.3)
    release = threading.Event()

    def hang() -> str:
        release.wait(timeout=10)
        return "available"

    monkeypatch.setattr(health_ready, "_probe_dsp_engine", hang)
    try:
        started = time.monotonic()
        response = client.get("/api/health/ready")
        elapsed = time.monotonic() - started

        assert response.status_code == 200
        assert elapsed < 2.0  # el deadline acota la respuesta de verdad
        body = response.json()
        assert body["status"] == "unknown"  # dsp (obligatoria) unknown
        assert body["dependencies"]["dsp_engine"] == "unknown"
    finally:
        release.set()


def test_business_routes_never_import_readiness() -> None:
    """Invariante informativo (D8): ninguna ruta de negocio consulta
    readiness para decidir."""
    repo_root = Path(__file__).resolve().parent.parent
    for relative in (
        "src/audiomind/api/mix.py",
        "src/audiomind/api/mastering.py",
        "src/audiomind/api/splitter.py",
        "src/audiomind/processing/mix_engine.py",
        "src/audiomind/processing/splitter.py",
        "src/audiomind/processing/engine.py",
    ):
        text = (repo_root / relative).read_text(encoding="utf-8")
        assert "health_ready" not in text, (
            f"{relative} no debe depender de readiness: es informativo"
        )
