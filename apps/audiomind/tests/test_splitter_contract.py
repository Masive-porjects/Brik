"""Real-seam contract tests for the stem splitter and the Mix Engine binding.

WHY THIS FILE EXISTS
--------------------
The mix engine's tests monkeypatch ``mix_engine.split_audio`` with a
synthetic stand-in (the real Demucs/ONNX model is a multi-minute,
network-dependent download). That seam is correct for the ROUTING
contract — but it has a blind spot: if the engine binds a TOMBSTONE
that raises ``NotImplementedError``, every monkeypatching test still
goes green, and ``POST /api/session/{id}/mix`` fails 100% in
production. Green tests, dead function.

So these tests deliberately do NOT monkeypatch anything that checks
*binding*. They assert the engine holds the REAL ``split_audio`` and
that the real function is callable, correctly shaped, and fails with
CLEAR typed errors instead of ``AttributeError`` / ``NotImplementedError``.

The heavy model is never executed: the download path
(``demucs_onnx._hub._hub_download``) is not reachable from these
assertions, so the suite stays fast, offline and deterministic.
"""

import inspect
import sys
from pathlib import Path

sys.path.insert(0, "src")

import numpy as np
import pytest
import soundfile as sf

import audiomind.processing.mix_engine as mix_engine
from audiomind.api import mix as mix_api
from audiomind.processing import render_versions, splitter

#: The canonical stem order. ``build_mix`` indexes bus slots with
#: ``STEM_NAMES.index(stem)`` (``_apply_stem_trims``) and zips reads with
#: ``strict=True``, so a reordered duplicate literal would silently break
#: the stem→slot mapping. One source of truth, one order.
CANONICAL_STEM_NAMES = ("drums", "bass", "other", "vocals")

_MIX_ENGINE_SOURCE = Path(mix_engine.__file__).read_text(encoding="utf-8")


class TestSplitterModule:
    """The restored module is importable and exposes its documented API."""

    def test_module_imports_and_exposes_split_audio(self):
        """``from audiomind.processing.splitter import split_audio`` works.

        The lazy ``import demucs_onnx`` stays INSIDE the function, so
        importing the module must not require the ONNX runtime.
        """
        from audiomind.processing.splitter import split_audio

        assert callable(split_audio)
        assert split_audio is splitter.split_audio

    def test_stem_names_order_is_canonical(self):
        assert splitter.STEM_NAMES == CANONICAL_STEM_NAMES

    def test_stem_names_has_no_duplicated_literal(self):
        """Every consumer imports the SAME object — no drifted copies.

        The cleanup inlined ``STEM_NAMES = (...)`` into two modules, which
        is exactly how a future edit to one copy desynchronises the
        stem→slot mapping. Identity, not equality, is the guarantee.
        """
        assert mix_engine.STEM_NAMES is splitter.STEM_NAMES
        assert render_versions.STEM_NAMES is splitter.STEM_NAMES
        assert mix_api.STEM_NAMES is splitter.STEM_NAMES


class TestMixEngineBinding:
    """The engine must hold the REAL separator, never a tombstone.

    These are the assertions a monkeypatched routing test cannot make.
    """

    def test_engine_binds_the_real_split_audio(self):
        """THE tombstone guard: identity with the real function.

        Re-introducing ``def split_audio(*a, **k): raise
        NotImplementedError(...)`` in ``mix_engine`` fails HERE, even
        though every routing test stays green.
        """
        assert mix_engine.split_audio is splitter.split_audio

    def test_split_audio_is_not_a_tombstone(self):
        """Belt-and-braces: not a ``*args/**kwargs`` stub any more.

        A tombstone accepts anything and has no meaningful signature; the
        real function declares its three named parameters.
        """
        params = inspect.signature(mix_engine.split_audio).parameters
        assert list(params) == ["input_path", "output_dir", "model"]
        assert all(
            p.kind is not inspect.Parameter.VAR_POSITIONAL
            and p.kind is not inspect.Parameter.VAR_KEYWORD
            for p in params.values()
        )

    def test_engine_source_has_no_tombstone_markers(self):
        """No ``NotImplementedError`` / cleanup marker left in the engine."""
        assert "NotImplementedError" not in _MIX_ENGINE_SOURCE
        assert "radical cleanup" not in _MIX_ENGINE_SOURCE

    def test_engine_source_imports_splitter(self):
        """The binding comes from an import, not a redefinition."""
        assert (
            "from audiomind.processing.splitter import STEM_NAMES, split_audio"
            in _MIX_ENGINE_SOURCE
        )

    def test_build_mix_no_longer_takes_vocal_treatment(self):
        """The dead opt-in is gone from the ENGINE signature.

        ``vocal_treatment`` belonged to the deleted ``vocal_adaptive``
        module; keeping the parameter would keep a dead branch alive.
        """
        assert "vocal_treatment" not in inspect.signature(
            mix_engine.build_mix
        ).parameters

    def test_engine_source_has_no_vocal_treatment_code(self):
        """No leftover vocal-treatment plumbing anywhere in the engine."""
        assert "vocal_plan" not in _MIX_ENGINE_SOURCE
        assert "vocal_stage_report" not in _MIX_ENGINE_SOURCE
        assert "vocal_dimension_adjusted" not in _MIX_ENGINE_SOURCE
        assert "vocal_treatment_report" not in _MIX_ENGINE_SOURCE


class TestSplitAudioCallSiteContract:
    """The real signature must accept exactly how the engine calls it."""

    def test_signature_accepts_the_engine_call_site(self):
        """``build_mix`` calls ``split_audio(input_path, output_dir=stems_dir)``.

        Binding through ``inspect`` proves the call shape is valid
        WITHOUT running the model: one positional path plus the
        ``output_dir`` keyword.
        """
        bound = inspect.signature(splitter.split_audio).bind(
            "uploads/song.wav", output_dir=Path("outputs/session/stems")
        )
        assert bound.arguments["input_path"] == "uploads/song.wav"
        assert bound.arguments["output_dir"] == Path("outputs/session/stems")

    def test_signature_defaults_output_dir_and_model(self):
        """``output_dir=None`` and ``model="htdemucs"`` are the documented
        defaults — the separator is usable standalone, not only by the
        engine."""
        defaults = {
            name: p.default
            for name, p in inspect.signature(splitter.split_audio)
            .parameters.items()
            if p.default is not inspect.Parameter.empty
        }
        assert defaults == {"output_dir": None, "model": "htdemucs"}


class TestSplitAudioFailsClearly:
    """Without the model, the real function must fail LOUDLY.

    ``NotImplementedError`` / ``AttributeError`` are the failure shapes
    that hide behind green routing tests. A missing dependency or a
    missing input must surface as a clear, typed, self-explanatory error
    that names the cause.
    """

    def test_missing_input_raises_file_not_found(self, tmp_path):
        """Clear ``FileNotFoundError`` naming the missing path.

        Reaches no model code: the existence guard runs before the
        separation call, so this is hermetic and instant.
        """
        missing = tmp_path / "not-here.wav"
        with pytest.raises(FileNotFoundError) as exc:
            splitter.split_audio(missing, output_dir=tmp_path / "stems")
        assert "not-here.wav" in str(exc.value)
        assert not isinstance(exc.value, (AttributeError, NotImplementedError))

    def test_missing_separator_dependency_raises_import_error(
        self, tmp_path, monkeypatch
    ):
        """Missing ``demucs_onnx`` → ``ImportError`` naming the package.

        Simulated with a ``None`` sentinel in ``sys.modules`` (the
        documented way to hide a module from the import system), so the
        real installation is untouched and nothing is downloaded.
        """
        monkeypatch.setitem(sys.modules, "demucs_onnx", None)
        with pytest.raises(ImportError) as exc:
            splitter.split_audio(tmp_path / "in.wav", output_dir=tmp_path / "s")
        assert "demucs_onnx" in str(exc.value)
        assert not isinstance(exc.value, (AttributeError, NotImplementedError))

    def test_model_download_failure_is_a_clear_runtime_error(
        self, tmp_path, monkeypatch
    ):
        """Un-downloadable model weights → clear ``RuntimeError``.

        The ONNX weights come from the Hugging Face Hub and are fetched
        lazily by ``demucs_onnx._hub._hub_download``, which already
        converts hub/network failures into an actionable ``RuntimeError``
        ("no local cache available. Check your internet connection.").
        This test pins that contract by simulating the failure at the
        boundary instead of touching the network: the requirement is that
        ``split_audio`` never degrades into an opaque
        ``AttributeError``/``NotImplementedError``.
        """
        import types

        from audiomind.config import settings

        audio = tmp_path / "in.wav"
        t = np.linspace(0.0, 0.25, int(44100 * 0.25), endpoint=False)
        sf.write(str(audio), 0.1 * np.sin(2.0 * np.pi * 220.0 * t), 44100)

        stub = types.ModuleType("demucs_onnx")

        def _unavailable(*_args, **_kwargs):
            raise RuntimeError(
                "Could not download htdemucs.onnx from 'brik-ai/htdemucs-onnx' "
                "and no local cache available. Check your internet connection."
            )

        stub.separate = _unavailable  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "demucs_onnx", stub)

        with pytest.raises(RuntimeError) as exc:
            splitter.split_audio(
                audio,
                output_dir=settings.output_dir / "guard-probe" / "stems",
            )
        assert "no local cache available" in str(exc.value)
        assert not isinstance(exc.value, (AttributeError, NotImplementedError))


class TestDeprecatedVocalTreatmentContract:
    """``vocal_treatment`` is accepted and IGNORED at the HTTP boundary.

    The adaptive vocal treatment is gone, but the request field stays in
    the model on purpose: an old client sending ``{"vocal_treatment":
    true}`` must get a normal 200 with the neutral mix, NOT a 422
    (unknown/removed field) and NOT a 500 (calling into a tombstone).

    Here the separator IS stubbed — on purpose. This test is about the
    request/response contract, and the real Demucs model download does
    not belong in a unit test. The un-stubbed binding is guarded by
    ``TestMixEngineBinding``.
    """

    _SR = 44100
    _STEM_SPECS = {
        "drums": (120.0, 0.5),
        "bass": (90.0, 0.5),
        "other": (330.0, 0.5),
        "vocals": (440.0, 0.5),
    }

    def _fake_split(self, input_path, output_dir=None, model="htdemucs"):
        out = Path(output_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        stems = {}
        for name, (hz, seconds) in self._STEM_SPECS.items():
            stem_path = out / f"{name}.wav"
            t = np.linspace(
                0.0, seconds, int(self._SR * seconds), endpoint=False
            )
            sf.write(
                str(stem_path), 0.25 * np.sin(2.0 * np.pi * hz * t), self._SR
            )
            stems[name] = str(stem_path)
        return {
            "stems": stems,
            "sample_rate": self._SR,
            "duration_seconds": 0.5,
            "stem_audio_dir": str(out),
        }

    def test_vocal_treatment_true_is_ignored_not_rejected(
        self, tmp_path, monkeypatch
    ):
        from fastapi.testclient import TestClient

        from audiomind.api.upload import sessions
        from audiomind.main import app
        from audiomind.models.audio import ProcessingStatus, SessionData

        monkeypatch.setattr(mix_engine, "split_audio", self._fake_split)

        session_id = "guard-vocal-treatment"
        original = tmp_path / "input.wav"
        t = np.linspace(0.0, 0.5, int(self._SR * 0.5), endpoint=False)
        sf.write(str(original), 0.2 * np.sin(2.0 * np.pi * 220.0 * t), self._SR)
        sessions[session_id] = SessionData(
            session_id=session_id,
            status=ProcessingStatus.UPLOADED,
            original_path=str(original),
            original_filename=original.name,
        )

        client = TestClient(app)
        resp = client.post(
            f"/api/session/{session_id}/mix",
            json={"vocal_treatment": True},
        )

        # 200, not 422 (field must stay accepted) and not 500 (no tombstone).
        assert resp.status_code == 200, resp.text
        assert "vocal_treatment_report" not in resp.headers["x-mix-result"]

