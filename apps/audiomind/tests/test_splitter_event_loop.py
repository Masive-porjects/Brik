"""Pruebas de la Entrega 1 de P0-2: desbloqueo del event loop en POST /split
y cancelación del proceso Demucs.

No requieren Demucs real ni dependencias nuevas: mockean
``subprocess.Popen``, ``tempfile.TemporaryDirectory`` y
``asyncio.get_running_loop``.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from audiomind.processing import splitter as splitter_mod
import audiomind.api.splitter as splitter_api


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
    # Crear los archivos de stem en disk con rutas absolutas para que la
    # verificación de existencia en _split_audio_isolated pase.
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
        proc.communicate(), y se lanza TimeoutError. poll() solo verifica el
        proceso raíz, no se afirma terminación del árbol de descendientes."""
        import subprocess

        mock_settings.demucs_isolated = True
        mock_settings.demucs_timeout_seconds = 5
        mock_settings.demucs_threads = 4
        mock_settings.demucs_precision = "fp16weights"
        mock_settings.output_dir = tmp_path

        proc = _fake_proc(returncode=None)
        import subprocess

        proc.communicate = MagicMock(
            side_effect=[
                subprocess.TimeoutExpired(cmd="x", timeout=5),
                ("stdout", "stderr"),
            ]
        )
        mock_popen.return_value = proc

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
        # communicate se llama dos veces: una con timeout (lanza), otra sin
        # para vaciar buffers tras el kill.
        assert proc.communicate.call_count == 2
        # poll() solo verifica el proceso raíz; no se afirma que descendientes
        # hayan terminado (limitación documentada en P0-2 v3).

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
    def test_split_session_uses_run_in_executor(
        self, mock_sessions, mock_get_loop, tmp_path
    ):
        """La ruta llama a loop.run_in_executor con split_audio como primer
        argumento, no ejecuta split_audio directamente en el hilo del loop."""
        import asyncio as _asyncio

        # Crear un archivo real para que session.original_path exista.
        input_wav = tmp_path / "input.wav"
        input_wav.write_bytes(b"RIFFdummy")

        mock_loop = MagicMock()
        mock_get_loop.return_value = mock_loop
        fut = _asyncio.Future()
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

        _asyncio.get_event_loop().run_until_complete(
            splitter_api.split_session("session-1", "htdemucs")
        )

        # run_in_executor se llamó con el pool de DSP y split_audio como objetivo.
        args, _kwargs = mock_loop.run_in_executor.call_args
        assert args[0] is splitter_api.demo_guard.DSP_THREAD_POOL
        assert args[1] is splitter_mod.split_audio
        assert args[2] == str(input_wav)
        assert args[4] == "htdemucs"

    @patch("audiomind.api.splitter.asyncio.get_running_loop")
    @patch("audiomind.api.splitter.sessions")
    def test_split_session_propagates_errors(
        self, mock_sessions, mock_get_loop, tmp_path
    ):
        """Excepciones del executor se propagan como HTTPException 500."""
        import asyncio as _asyncio
        from fastapi import HTTPException

        input_wav = tmp_path / "input.wav"
        input_wav.write_bytes(b"RIFFdummy")

        mock_loop = MagicMock()
        mock_get_loop.return_value = mock_loop
        fut = _asyncio.Future()
        fut.set_exception(RuntimeError("boom"))
        mock_loop.run_in_executor.return_value = fut

        session = SimpleNamespace()
        session.session_id = "session-1"
        session.original_path = str(input_wav)
        mock_sessions.get.return_value = session

        with pytest.raises(HTTPException) as excinfo:
            _asyncio.get_event_loop().run_until_complete(
                splitter_api.split_session("session-1", "htdemucs")
            )
        assert excinfo.value.status_code == 500
        assert "boom" in excinfo.value.detail
