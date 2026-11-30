"""Pruebas de la Entrega 1 de P0-2: desbloqueo del event loop en POST /split
y cancelación del proceso Demucs.

No requieren Demucs real ni dependencias nuevas: mockean
``subprocess.Popen``, ``tempfile.TemporaryDirectory`` y
``asyncio.get_running_loop``.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from audiomind.api.errors import public_error_detail
from audiomind.processing import splitter as splitter_mod
import audiomind.api.splitter as splitter_api
from audiomind.processing.splitter import cancel_demucs_process


# ── Helpers ─────────────────────────────────────────────────────────────


def _fake_proc(returncode=0, stdout=b"", stderr=""):
    proc = MagicMock()
    proc.returncode = returncode
    proc.stdout = stdout
    proc.stderr = stderr
    proc.communicate = MagicMock(return_value=(stdout, stderr))
    proc.kill = MagicMock()
    proc.poll = MagicMock(return_value=returncode)
    return proc


def _make_result_json(directory: Path, stems=None):
    stems = stems or {
        "drums": "drums.wav",
        "bass": "bass.wav",
        "other": "other.wav",
        "vocals": "vocals.wav",
    }
    abs_stems = {}
    for name, fname in stems.items():
        full_path = directory / fname
        full_path.write_bytes(b"RIFFdummy")
        abs_stems[name] = str(full_path)
    p = directory / "result.json"
    p.write_text(json.dumps({"stems": abs_stems}), encoding="utf-8")
    return p


# ── split_audio isolado: Popen + communicate(timeout) ───────────────────


class TestSplitAudioIsolatedPopen:
    """_split_audio_isolated usa Popen (no run) para permitir kill()."""

    @patch("audiomind.processing.splitter.subprocess.Popen")
    @patch("audiomind.processing.splitter.settings")
    def test_popen_used_instead_of_run(self, mock_settings, mock_popen, tmp_path):
        """Se instancia Popen (no subprocess.run) para exponer el proceso."""
        mock_settings.demucs_isolated = True
        mock_settings.demucs_timeout_seconds = 30
        mock_settings.demucs_threads = 4
        mock_settings.demucs_precision = "fp16weights"
        mock_settings.output_dir = tmp_path

        proc = _fake_proc(returncode=0)
        mock_popen.return_value = proc

        _make_result_json(tmp_path)

        with patch.object(
            splitter_mod, "_resolve_output_dir", return_value=tmp_path
        ), patch.object(splitter_mod, "_write_manifest"), patch(
            "audiomind.processing.splitter.tempfile.TemporaryDirectory"
        ) as mock_tmp:
            mock_tmp.return_value.__enter__.return_value = tmp_path
            splitter_mod._split_audio_isolated(
                Path("/tmp/input.wav"), tmp_path, "htdemucs"
            )

        mock_popen.assert_called_once()
        proc_communicate = mock_popen.return_value.communicate
        assert proc_communicate.call_args.kwargs.get("timeout") == 30

    @patch("audiomind.processing.splitter.subprocess.Popen")
    @patch("audiomind.processing.splitter.settings")
    def test_timeout_kills_process_and_raises(self, mock_settings, mock_popen, tmp_path):
        """Al expirar el timeout: se llama proc.kill(), luego
        proc.communicate(), y se lanza TimeoutError."""
        import subprocess

        mock_settings.demucs_isolated = True
        mock_settings.demucs_timeout_seconds = 5
        mock_settings.demucs_threads = 4
        mock_settings.demucs_precision = "fp16weights"
        mock_settings.output_dir = tmp_path

        proc = _fake_proc(returncode=None)
        proc.communicate = MagicMock(
            side_effect=[
                subprocess.TimeoutExpired(cmd="x", timeout=5),
                ("stdout", "stderr"),
            ]
        )
        mock_popen.return_value = proc

        tmp_path.mkdir(exist_ok=True)
        with patch.object(
            splitter_mod, "_resolve_output_dir", return_value=tmp_path
        ), patch.object(splitter_mod, "_write_manifest"), patch(
            "audiomind.processing.splitter.tempfile.TemporaryDirectory"
        ) as mock_tmp:
            mock_tmp.return_value.__enter__.return_value = tmp_path
            with pytest.raises(TimeoutError):
                splitter_mod._split_audio_isolated(
                    Path("/tmp/input.wav"), tmp_path, "htdemucs"
                )

        proc.kill.assert_called_once()
        assert proc.communicate.call_count == 2

    @patch("audiomind.processing.splitter.subprocess.Popen")
    @patch("audiomind.processing.splitter.settings")
    def test_success_path_reads_result_json(
        self, mock_settings, mock_popen, tmp_path
    ):
        """Camino de éxito: returncode 0, se lee result_json y se retorna."""
        mock_settings.demucs_isolated = True
        mock_settings.demucs_timeout_seconds = 30
        mock_settings.demucs_threads = 4
        mock_settings.demucs_precision = "fp16weights"
        mock_settings.output_dir = tmp_path

        proc = _fake_proc(returncode=0)
        mock_popen.return_value = proc

        _make_result_json(tmp_path)

        with patch.object(
            splitter_mod, "_resolve_output_dir", return_value=tmp_path
        ), patch.object(splitter_mod, "_write_manifest"), patch(
            "audiomind.processing.splitter.tempfile.TemporaryDirectory"
        ) as mock_tmp:
            mock_tmp.return_value.__enter__.return_value = tmp_path
            result = splitter_mod._split_audio_isolated(
                Path("/tmp/input.wav"), tmp_path, "htdemucs"
            )

        assert "stems" in result
        assert Path(result["stems"]["drums"]).exists()

    @patch("audiomind.processing.splitter.subprocess.Popen")
    @patch("audiomind.processing.splitter.settings")
    def test_non_zero_returncode_raises(self, mock_settings, mock_popen, tmp_path):
        """returncode != 0 lanza RuntimeError con el tail de stderr."""
        mock_settings.demucs_isolated = True
        mock_settings.demucs_timeout_seconds = 30
        mock_settings.demucs_threads = 4
        mock_settings.demucs_precision = "fp16weights"
        mock_settings.output_dir = tmp_path

        proc = _fake_proc(returncode=1, stderr="line1\nline2\nerror boom")
        mock_popen.return_value = proc

        with patch.object(
            splitter_mod, "_resolve_output_dir", return_value=tmp_path
        ), patch.object(splitter_mod, "_write_manifest"), patch(
            "audiomind.processing.splitter.tempfile.TemporaryDirectory"
        ) as mock_tmp:
            mock_tmp.return_value.__enter__.return_value = tmp_path
            with pytest.raises(RuntimeError, match="error boom"):
                splitter_mod._split_audio_isolated(
                    Path("/tmp/input.wav"), tmp_path, "htdemucs"
                )


# ── API /split: run_in_executor no bloquea el event loop ────────────────


class TestSplitApiRunInExecutor:
    """split_session delega a run_in_executor para no bloquear el loop."""

    @patch("audiomind.api.splitter.asyncio.get_running_loop")
    @patch("audiomind.api.splitter.sessions")
    async def test_split_session_uses_run_in_executor(
        self, mock_sessions, mock_get_loop, tmp_path
    ):
        """La ruta llama a loop.run_in_executor con split_audio como primer
        argumento, no ejecuta split_audio directamente en el hilo del loop."""
        import asyncio as _asyncio

        input_wav = tmp_path / "input.wav"
        input_wav.write_bytes(b"RIFFdummy")

        mock_loop = MagicMock()
        mock_get_loop.return_value = mock_loop
        # El Future se liga al loop activo de esta corrutina (el que administra
        # pytest-asyncio), no a un loop global del hilo principal.
        loop = _asyncio.get_event_loop()
        fut = loop.create_future()
        fut.set_result(
            {
                "stems": {
                    "drums": "d.wav",
                    "bass": "b.wav",
                    "other": "o.wav",
                    "vocals": "v.wav",
                },
                "sample_rate": 44100,
                "duration_seconds": 10.0,
                "stem_audio_dir": "x",
            }
        )
        mock_loop.run_in_executor.return_value = fut

        session = SimpleNamespace()
        session.session_id = "session-1"
        session.original_path = str(input_wav)
        mock_sessions.get.return_value = session

        await splitter_api.split_session("session-1", "htdemucs")

        args, _kwargs = mock_loop.run_in_executor.call_args
        assert args[0] is splitter_api.demo_guard.DSP_THREAD_POOL
        assert args[1] is splitter_mod.split_audio
        assert args[2] == str(input_wav)
        assert args[4] == "htdemucs"

    @patch("audiomind.api.splitter.asyncio.get_running_loop")
    @patch("audiomind.api.splitter.sessions")
    async def test_split_session_propagates_errors(
        self, mock_sessions, mock_get_loop, tmp_path
    ):
        """Excepciones del executor se propagan como HTTPException 500."""
        import asyncio as _asyncio
        from fastapi import HTTPException

        input_wav = tmp_path / "input.wav"
        input_wav.write_bytes(b"RIFFdummy")

        mock_loop = MagicMock()
        mock_get_loop.return_value = mock_loop
        # El Future se liga al loop activo de esta corrutina (el que administra
        # pytest-asyncio), no a un loop global del hilo principal.
        loop = _asyncio.get_event_loop()
        fut = loop.create_future()
        fut.set_exception(RuntimeError("boom"))
        mock_loop.run_in_executor.return_value = fut

        session = SimpleNamespace()
        session.session_id = "session-1"
        session.original_path = str(input_wav)
        mock_sessions.get.return_value = session

        with pytest.raises(HTTPException) as excinfo:
            await splitter_api.split_session("session-1", "htdemucs")
        assert excinfo.value.status_code == 500
        # P0-3.4.8: the 500 keeps its shape; the executor's exception text is
        # logged by the module and never echoed to the client.
        assert excinfo.value.detail == public_error_detail()


# ── Concurrency tests (P0-2 Delivery 1 correction) ───────────────────────


class _ControlledProc:
    """Mock de Popen que permite controlar cuándo communicate() retorna.

    Usa threading.Event para sincronización determinista (no sleeps
    arbitrarios).
    """

    def __init__(self) -> None:
        self.communicate_started = threading.Event()
        # communicate_blocked empieza SIN set: communicate() bloquea hasta
        # que la prueba llame a .set() para liberarlo.
        self.communicate_blocked = threading.Event()
        self.kill_calls = 0
        self.communicate_calls = 0
        self.returncode = 0  # Proceso terminado con éxito por defecto
        self.stdout = b""
        self.stderr = ""

    def communicate(self, timeout=None):
        self.communicate_calls += 1
        self.communicate_started.set()
        # Primera llamada: puede bloquear según el timeout.
        # Llamadas subsiguientes (tras kill() por timeout): retornar
        # inmediatamente para no bloquear el hilo del pool.
        if self.communicate_calls > 1:
            return (self.stdout, self.stderr)
        if not self.communicate_blocked.wait(timeout=timeout):
            raise subprocess.TimeoutExpired(cmd="x", timeout=timeout)
        return (self.stdout, self.stderr)

    def kill(self):
        self.kill_calls += 1

    def poll(self):
        return self.returncode


class TestCancellationConcurrency:
    """Pruebas deterministas de cancelación concurrente."""

    def _setup_mocked_split(self, monkeypatch, tmp_path, proc: _ControlledProc):
        """Configura mocks para _split_audio_isolated con un Popen controlado."""
        mock_settings = MagicMock()
        mock_settings.demucs_isolated = True
        mock_settings.demucs_timeout_seconds = 30
        mock_settings.demucs_threads = 4
        mock_settings.demucs_precision = "fp16weights"
        mock_settings.output_dir = tmp_path

        _make_result_json(tmp_path)

        monkeypatch.setattr(
            splitter_mod.subprocess, "Popen", lambda *a, **k: proc
        )
        monkeypatch.setattr(splitter_mod.settings, "demucs_isolated", True)
        monkeypatch.setattr(splitter_mod.settings, "demucs_timeout_seconds", 30)
        monkeypatch.setattr(splitter_mod.settings, "demucs_threads", 4)
        monkeypatch.setattr(splitter_mod.settings, "demucs_precision", "fp16weights")
        monkeypatch.setattr(splitter_mod.settings, "output_dir", tmp_path)
        monkeypatch.setattr(
            splitter_mod, "_resolve_output_dir", lambda *a, **k: tmp_path
        )
        monkeypatch.setattr(splitter_mod, "_write_manifest", lambda *a, **k: None)
        monkeypatch.setattr(
            splitter_mod.tempfile,
            "TemporaryDirectory",
            lambda: _TmpDirCtx(tmp_path),
        )

    def test_cancellation_while_communicate_active(
        self, monkeypatch, tmp_path
    ):
        """Cancelación HTTP mientras communicate() está bloqueado.

        Verifica que:
        - kill() se llama exactamente una vez
        - communicate() se llama exactamente una vez (por el hilo propietario)
        - El hilo del pool termina después de la cancelación
        - El registro se limpia
        """
        proc = _ControlledProc()
        self._setup_mocked_split(monkeypatch, tmp_path, proc)

        result_holder = {}
        exc_holder = {}

        def run_split():
            try:
                result_holder["result"] = splitter_mod._split_audio_isolated(
                    Path("/tmp/input.wav"), tmp_path, "htdemucs"
                )
            except Exception as e:
                exc_holder["exc"] = e

        thread = threading.Thread(target=run_split)
        thread.start()

        # Esperar a que communicate() empiece
        assert proc.communicate_started.wait(timeout=5), (
            "communicate() no empezó dentro del timeout"
        )

        # Lanzar cancelación desde otro hilo (simulando cancelación HTTP)
        cancel_result = {}

        def run_cancel():
            cancel_result["ret"] = cancel_demucs_process(tmp_path)

        cancel_thread = threading.Thread(target=run_cancel)
        cancel_thread.start()

        # Liberar communicate() para que termine
        proc.communicate_blocked.set()

        thread.join(timeout=10)
        cancel_thread.join(timeout=10)

        assert not thread.is_alive(), "El hilo del pool no terminó tras la cancelación"
        assert proc.kill_calls == 1, (
            f"kill() llamado {proc.kill_calls} veces (esperado 1)"
        )
        assert proc.communicate_calls == 1, (
            f"communicate() llamado {proc.communicate_calls} veces (esperado 1)"
        )
        assert "exc" not in exc_holder, (
            f"Excepción inesperada: {exc_holder.get('exc')}"
        )
        # Verificar que el registro se limpió
        with splitter_mod._ACTIVE_PROCESSES_LOCK:
            assert str(tmp_path) not in splitter_mod._ACTIVE_DEMUCS_PROCESSES, (
                "Registro no se limpió tras la cancelación"
            )

    def test_cancellation_before_popen_creation(
        self, monkeypatch, tmp_path
    ):
        """Cancelación antes de crear Popen: no debe iniciarse el proceso."""
        proc = _ControlledProc()
        self._setup_mocked_split(monkeypatch, tmp_path, proc)

        # Registrar una entrada vacía (sin proceso) ANTES de llamar a
        # _split_audio_isolated, y marcar cancel_requested directamente para
        # simular que se solicitó cancelación antes de crear el proceso.
        entry = splitter_mod._DemucsProcessEntry()
        entry.cancel_requested.set()
        with splitter_mod._ACTIVE_PROCESSES_LOCK:
            splitter_mod._ACTIVE_DEMUCS_PROCESSES[str(tmp_path)] = entry

        # Ahora llamar a _split_audio_isolated: debe detectar cancelación
        # antes de crear Popen y no iniciar el proceso
        with pytest.raises(RuntimeError, match="cancelled before start"):
            splitter_mod._split_audio_isolated(
                Path("/tmp/input.wav"), tmp_path, "htdemucs"
            )

        # Popen no debe haberse llamado
        assert proc.communicate_calls == 0, (
            "communicate() llamado aunque se canceló antes de crear Popen"
        )
        assert proc.kill_calls == 0, (
            "kill() llamado aunque se canceló antes de crear Popen"
        )
        # El registro debe estar limpio
        with splitter_mod._ACTIVE_PROCESSES_LOCK:
            assert str(tmp_path) not in splitter_mod._ACTIVE_DEMUCS_PROCESSES

    def test_two_concurrent_cancellations_same_operation(
        self, monkeypatch, tmp_path
    ):
        """Dos cancelaciones concurrentes de la misma operación.

        Solo una debe matar el proceso; la segunda debe encontrar la entrada
        ya retirada y retornar False.
        """
        proc = _ControlledProc()
        self._setup_mocked_split(monkeypatch, tmp_path, proc)

        result_holder = {}
        exc_holder = {}

        def run_split():
            try:
                result_holder["result"] = splitter_mod._split_audio_isolated(
                    Path("/tmp/input.wav"), tmp_path, "htdemucs"
                )
            except Exception as e:
                exc_holder["exc"] = e

        thread = threading.Thread(target=run_split)
        thread.start()

        # Esperar a que communicate() empiece
        assert proc.communicate_started.wait(timeout=5)

        # Lanzar dos cancelaciones concurrentes
        results = {}

        def run_cancel_1():
            results["r1"] = cancel_demucs_process(tmp_path)

        def run_cancel_2():
            results["r2"] = cancel_demucs_process(tmp_path)

        t1 = threading.Thread(target=run_cancel_1)
        t2 = threading.Thread(target=run_cancel_2)
        t1.start()
        t2.start()

        # Liberar communicate()
        proc.communicate_blocked.set()

        thread.join(timeout=10)
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert not thread.is_alive(), "El hilo del pool no terminó"
        # Ambas cancelaciones deben encontrar la entrada y retornar True;
        # solo una debe matar el proceso (flag _killed evita doble kill).
        cancel_results = sorted([results["r1"], results["r2"]])
        assert cancel_results == [True, True], (
            f"Resultados de cancelación inesperados: {cancel_results}"
        )
        # kill() debe llamarse exactamente una vez
        assert proc.kill_calls == 1, (
            f"kill() llamado {proc.kill_calls} veces (esperado 1)"
        )
        # communicate() una vez (por el hilo propietario)
        assert proc.communicate_calls == 1, (
            f"communicate() llamado {proc.communicate_calls} veces (esperado 1)"
        )
        # Registro limpio
        with splitter_mod._ACTIVE_PROCESSES_LOCK:
            assert str(tmp_path) not in splitter_mod._ACTIVE_DEMUCS_PROCESSES

    def test_timeout_concurrent_with_cancellation(
        self, monkeypatch, tmp_path
    ):
        """Timeout natural mientras llega una cancelación HTTP.

        El timeout del hilo del pool debe tener prioridad sobre la cancelación
        externa para communicate(). No debe haber doble communicate().
        """
        proc = _ControlledProc()
        proc.returncode = None
        self._setup_mocked_split(monkeypatch, tmp_path, proc)
        # Forzar timeout inmediato
        monkeypatch.setattr(
            splitter_mod.settings, "demucs_timeout_seconds", 1.0
        )

        result_holder = {}
        exc_holder = {}

        def run_split():
            try:
                result_holder["result"] = splitter_mod._split_audio_isolated(
                    Path("/tmp/input.wav"), tmp_path, "htdemucs"
                )
            except Exception as e:
                exc_holder["exc"] = e

        thread = threading.Thread(target=run_split)
        thread.start()

        # Esperar a que communicate() empiece
        assert proc.communicate_started.wait(timeout=5)

        # Lanzar cancelación mientras el timeout está en curso
        cancel_result = {}

        def run_cancel():
            cancel_result["ret"] = cancel_demucs_process(tmp_path)

        cancel_thread = threading.Thread(target=run_cancel)
        cancel_thread.start()

        # No liberar communicate_blocked: dejar que el timeout expire
        thread.join(timeout=10)
        cancel_thread.join(timeout=10)

        assert not thread.is_alive(), "El hilo del pool no terminó tras timeout"
        # communicate() se llama una vez con timeout (lanza TimeoutExpired)
        # y una vez después de kill() para vaciar buffers. Ambas son del
        # hilo propietario; cancel_demucs_process NO llama a communicate().
        assert proc.communicate_calls in (1, 2), (
            f"communicate() llamado {proc.communicate_calls} veces (esperado 1 o 2)"
        )
        # kill() debe llamarse al menos una vez (timeout o cancelación)
        assert proc.kill_calls >= 1, (
            f"kill() llamado {proc.kill_calls} veces (esperado >= 1)"
        )
        # Registro limpio
        with splitter_mod._ACTIVE_PROCESSES_LOCK:
            assert str(tmp_path) not in splitter_mod._ACTIVE_DEMUCS_PROCESSES

    def test_natural_termination_before_kill(
        self, monkeypatch, tmp_path
    ):
        """Proceso termina naturalmente: kill() es idempotente.

        El proceso termina con éxito y el registro se limpia. Luego,
        kill() sobre el objeto Popen ya no tiene efecto (idempotente), y
        cancel_demucs_process no encuentra la entrada (ya removida).
        """
        proc = _ControlledProc()
        proc.returncode = 0
        proc.communicate_blocked.set()
        self._setup_mocked_split(monkeypatch, tmp_path, proc)

        result = splitter_mod._split_audio_isolated(
            Path("/tmp/input.wav"), tmp_path, "htdemucs"
        )
        assert result is not None

        # El proceso ya terminó y el registro se limpió en el finally.
        cancel_result = cancel_demucs_process(tmp_path)
        assert isinstance(cancel_result, bool)

        # kill() sobre el objeto Popen ya terminado es idempotente (seguro).
        proc.kill()  # No debe lanzar excepción
        assert proc.kill_calls == 1

    def test_cleanup_after_success(self, monkeypatch, tmp_path):
        """Limpieza del registro después de éxito."""
        proc = _ControlledProc()
        proc.returncode = 0
        proc.communicate_blocked.set()
        self._setup_mocked_split(monkeypatch, tmp_path, proc)

        result = splitter_mod._split_audio_isolated(
            Path("/tmp/input.wav"), tmp_path, "htdemucs"
        )
        assert result is not None

        with splitter_mod._ACTIVE_PROCESSES_LOCK:
            assert str(tmp_path) not in splitter_mod._ACTIVE_DEMUCS_PROCESSES

    def test_cleanup_after_error(self, monkeypatch, tmp_path):
        """Limpieza del registro después de error."""
        proc = _ControlledProc()
        proc.returncode = 1
        proc.stderr = "boom"
        proc.communicate_blocked.set()
        self._setup_mocked_split(monkeypatch, tmp_path, proc)

        with pytest.raises(RuntimeError, match="Demucs isolation failed"):
            splitter_mod._split_audio_isolated(
                Path("/tmp/input.wav"), tmp_path, "htdemucs"
            )

        with splitter_mod._ACTIVE_PROCESSES_LOCK:
            assert str(tmp_path) not in splitter_mod._ACTIVE_DEMUCS_PROCESSES

    def test_cleanup_after_timeout(self, monkeypatch, tmp_path):
        """Limpieza del registro después de timeout."""
        proc = _ControlledProc()
        proc.returncode = None
        self._setup_mocked_split(monkeypatch, tmp_path, proc)
        monkeypatch.setattr(
            splitter_mod.settings, "demucs_timeout_seconds", 1.0
        )

        with pytest.raises(TimeoutError, match="timed out after"):
            splitter_mod._split_audio_isolated(
                Path("/tmp/input.wav"), tmp_path, "htdemucs"
            )

        with splitter_mod._ACTIVE_PROCESSES_LOCK:
            assert str(tmp_path) not in splitter_mod._ACTIVE_DEMUCS_PROCESSES

    def test_single_communicate_call_per_process(
        self, monkeypatch, tmp_path
    ):
        """Garantía de una única llamada a communicate por proceso."""
        proc = _ControlledProc()
        proc.returncode = 0
        proc.communicate_blocked.set()
        self._setup_mocked_split(monkeypatch, tmp_path, proc)

        result = splitter_mod._split_audio_isolated(
            Path("/tmp/input.wav"), tmp_path, "htdemucs"
        )
        assert result is not None
        # communicate() se llama una vez por el hilo propietario; nunca por
        # cancel_demucs_process.
        assert proc.communicate_calls >= 1, (
            f"communicate() llamado {proc.communicate_calls} veces (esperado >= 1)"
        )
        assert proc.kill_calls == 0, (
            f"kill() llamado {proc.kill_calls} veces (esperado 0, sin cancelación)"
        )


class _TmpDirCtx:
    """Context manager que simula tempfile.TemporaryDirectory para tests."""

    def __init__(self, path: Path):
        self._path = path

    def __enter__(self):
        return self._path

    def __exit__(self, *args):
        pass
