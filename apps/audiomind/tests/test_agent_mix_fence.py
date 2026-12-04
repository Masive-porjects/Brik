"""The agent renders its mix to files of its own and publishes under the fence.

Bloque 3B T11 (backlog row "B3A U3"). ``_render_mix`` used to call
``build_mix`` without ``output_path``, so an agent run wrote the session's
PUBLISHED mix (``{sid}_mix.wav``) and the shared version names
(``{sid}_mix_<version>.wav``) that every mix route uses. Two agent runs of one
session also wrote the same file, and the agent's R2 upload landed on the
published mix's object key.

Pinned here:

* an agent render never writes, renames over or deletes the published mix
  or the shared version names; it renders to a temp file and promotes it to a
  name unique to its run;
* the render is promoted (and the loop state points at it) only through the
  session fence; a run fenced off by a reset publishes nothing, uploads
  nothing and leaves no file behind;
* two runs of one session keep their own bytes.

``build_mix`` is replaced by a fake that writes where the real engine writes
(``output_path`` / ``version_paths``, else the shared defaults), so these
tests prove the file names without running the DSP. One test runs the real
engine for the new ``version_paths`` argument.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import soundfile as sf

import audiomind.api.upload as upload_mod
from audiomind.api.auth import DEV_USER_ID
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.processing import agentic_loop as al
from audiomind.processing import mix_engine
from audiomind.services import agent_jobs, r2_ledger, session_fencing, storage
from audiomind.services.job_store import InMemoryJobStore, JobStatus, set_job_store
from tests.test_agent_jobs import _analysis, _script, _ScriptedTransport
from tests.test_mix_engine import _fake_split, _write_tone

_SR = 44100
_STEMS = ("vocals", "drums", "bass", "other")
_ALTERNATIVES = ("vocal_up", "vocal_down", "instrumental", "tv_mix")
_PUBLISHED = b"PUBLISHED-MIX"


class FakeEngine:
    """Stand-in for ``build_mix`` that writes where the real engine writes.

    The principal goes to ``output_path`` (the engine default is the shared
    ``{sid}_mix.wav``) and each alternative version to ``version_paths[name]``
    (default: the shared ``{sid}_mix_<name>.wav``). ``on_render`` runs after
    the files are written, standing in for whatever happens to the session
    while a render runs.
    """

    def __init__(self, payload: bytes = b"AGENT-MIX") -> None:
        self.payload = payload
        self.calls: list[dict[str, Any]] = []
        self.on_render: Callable[[], None] | None = None

    def __call__(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        session_id = kwargs["session_id"]
        output = kwargs.get("output_path")
        principal = Path(
            output if output is not None else settings.output_dir / f"{session_id}_mix.wav"
        ).resolve()
        principal.write_bytes(self.payload)
        versions: dict[str, dict[str, Any]] | None = None
        if kwargs.get("with_versions"):
            chosen = kwargs.get("version_paths") or {}
            versions = {"principal": {"path": str(principal)}}
            for name in _ALTERNATIVES:
                path = Path(
                    chosen.get(name)
                    or settings.output_dir / f"{session_id}_mix_{name}.wav"
                ).resolve()
                path.write_bytes(self.payload + name.encode())
                versions[name] = {"path": str(path)}
        if self.on_render is not None:
            self.on_render()
        return {
            "mix_path": str(principal),
            "qc_report": {"summary": {"flagged": []}},
            "balance_report": None,
            "trim_report": None,
            "stem_presence": {"vocals": True},
            "mix_metadata": {"stem_lufs": {"vocals": -18.0}},
            "tempo_bpm": 120.0,
            "genre": "pop",
            "versions": versions,
        }


@pytest.fixture
def outputs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    directory = tmp_path / "outputs"
    directory.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "output_dir", directory)
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    return directory


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch, outputs: Path) -> FakeEngine:
    fake = FakeEngine()
    monkeypatch.setattr(al, "build_mix", fake)
    return fake


def _published_mix(outputs: Path, session_id: str) -> Path:
    """The session's published mix plus the shared version names, on disk."""
    published = outputs / f"{session_id}_mix.wav"
    published.write_bytes(_PUBLISHED)
    for name in _ALTERNATIVES:
        (outputs / f"{session_id}_mix_{name}.wav").write_bytes(_PUBLISHED + name.encode())
    return published


def _shared_files_untouched(outputs: Path, session_id: str) -> None:
    assert (outputs / f"{session_id}_mix.wav").read_bytes() == _PUBLISHED
    for name in _ALTERNATIVES:
        shared = outputs / f"{session_id}_mix_{name}.wav"
        assert shared.read_bytes() == _PUBLISHED + name.encode()


def _shared_names(session_id: str) -> set[str]:
    return {f"{session_id}_mix.wav"} | {
        f"{session_id}_mix_{name}.wav" for name in _ALTERNATIVES
    }


def _leftovers(outputs: Path, session_id: str) -> list[str]:
    """Every WAV in ``outputs`` that is not the published mix or a master."""
    return sorted(
        path.name
        for path in outputs.rglob("*.wav")
        if path.name not in _shared_names(session_id)
        and "_agentic_mastered" not in path.name
    )


def _state(session_id: str, **kwargs: Any) -> al.AgentState:
    return al.AgentState(session_id=session_id, input_path=Path("x.wav"), **kwargs)


# ══════════════════════════════════════════════════════════════════════════
# The loop: files of its own, published through the gate
# ══════════════════════════════════════════════════════════════════════════


class TestAgentRenderPaths:
    def test_a_render_never_touches_the_published_mix_or_the_shared_versions(
        self, outputs: Path, engine: FakeEngine
    ) -> None:
        session_id = str(uuid.uuid4())
        published = _published_mix(outputs, session_id)
        state = _state(session_id)

        result = al.dispatch(state, "render_mix", {"with_versions": True})

        assert result.ok is True
        _shared_files_untouched(outputs, session_id)
        assert state.mix_path is not None
        mix = Path(state.mix_path)
        assert mix.resolve() != published.resolve()
        assert mix.name.startswith(session_id)
        assert mix.read_bytes() == engine.payload
        # The payload and the render describe the PROMOTED file, never a temp.
        assert result.payload["mix_path"] == state.mix_path
        assert state.render is not None
        assert state.render["mix_path"] == state.mix_path
        versions = state.render["versions"]
        assert versions["principal"]["path"] == state.mix_path
        for name in _ALTERNATIVES:
            path = Path(versions[name]["path"])
            assert path.name not in _shared_names(session_id)
            assert path.read_bytes() == engine.payload + name.encode()
        assert not list(outputs.rglob("*.part*"))

    def test_two_runs_of_one_session_keep_their_own_bytes(
        self, outputs: Path, engine: FakeEngine
    ) -> None:
        session_id = str(uuid.uuid4())
        _published_mix(outputs, session_id)
        first, second = _state(session_id), _state(session_id)

        engine.payload = b"RUN-ONE"
        al.dispatch(first, "render_mix", {"with_versions": True})
        engine.payload = b"RUN-TWO"
        al.dispatch(second, "render_mix", {"with_versions": True})

        assert first.mix_path != second.mix_path
        assert Path(first.mix_path or "").read_bytes() == b"RUN-ONE"
        assert Path(second.mix_path or "").read_bytes() == b"RUN-TWO"
        assert first.render is not None and second.render is not None
        for name in _ALTERNATIVES:
            one = Path(first.render["versions"][name]["path"])
            two = Path(second.render["versions"][name]["path"])
            assert one != two
            assert one.read_bytes() == b"RUN-ONE" + name.encode()
        _shared_files_untouched(outputs, session_id)

    def test_a_second_iteration_replaces_the_runs_own_mix(
        self, outputs: Path, engine: FakeEngine
    ) -> None:
        """One run keeps one current mix, as before: iterations do not pile up."""
        session_id = str(uuid.uuid4())
        _published_mix(outputs, session_id)
        state = _state(session_id)

        engine.payload = b"ITERATION-1"
        al.dispatch(state, "render_mix", {})
        first_path = state.mix_path
        engine.payload = b"ITERATION-2"
        al.dispatch(state, "render_mix", {})

        assert state.iteration == 2
        assert state.mix_path == first_path
        assert Path(state.mix_path or "").read_bytes() == b"ITERATION-2"
        assert _leftovers(outputs, session_id) == [Path(first_path or "").name]
        _shared_files_untouched(outputs, session_id)

    def test_the_engine_gets_a_temp_output_and_otherwise_the_same_arguments(
        self, outputs: Path, engine: FakeEngine
    ) -> None:
        """Neutral = bypass: only where the bytes land changes."""
        session_id = str(uuid.uuid4())
        state = _state(session_id)

        al.dispatch(state, "render_mix", {})

        call = engine.calls[0]
        assert ".part" in Path(call["output_path"]).name
        assert call["stem_trims"] is None
        assert call["auto_balance"] is False
        assert call["with_versions"] is False
        assert call["character"] is None
        assert call["character_seed"] is None

    def test_a_render_the_gate_rejects_publishes_nothing_and_leaves_no_file(
        self, outputs: Path, engine: FakeEngine
    ) -> None:
        session_id = str(uuid.uuid4())
        _published_mix(outputs, session_id)
        state = _state(session_id, publish_gate=lambda _publish: False)

        result = al.dispatch(state, "render_mix", {"with_versions": True})

        assert result.ok is False
        assert state.mix_path is None
        assert state.render is None
        assert state.iteration == 0
        assert _leftovers(outputs, session_id) == []
        _shared_files_untouched(outputs, session_id)

    def test_a_rejected_iteration_also_drops_the_runs_earlier_mix(
        self, outputs: Path, engine: FakeEngine
    ) -> None:
        """A run fenced off mid-loop leaves none of its files behind."""
        session_id = str(uuid.uuid4())
        _published_mix(outputs, session_id)
        verdicts = iter([True, False])

        def gate(publish: Callable[[], None]) -> bool:
            allowed = next(verdicts)
            if allowed:
                publish()
            return allowed

        state = _state(session_id, publish_gate=gate)
        assert al.dispatch(state, "render_mix", {"with_versions": True}).ok is True
        assert _leftovers(outputs, session_id) != []

        assert al.dispatch(state, "render_mix", {"with_versions": True}).ok is False

        assert state.mix_path is None
        assert _leftovers(outputs, session_id) == []
        _shared_files_untouched(outputs, session_id)

    def test_a_failed_render_leaves_no_temp_file(
        self, outputs: Path, engine: FakeEngine
    ) -> None:
        session_id = str(uuid.uuid4())
        _published_mix(outputs, session_id)

        def boom() -> None:
            raise RuntimeError("engine died after writing")

        engine.on_render = boom
        state = _state(session_id)

        result = al.dispatch(state, "render_mix", {"with_versions": True})

        assert result.ok is False
        assert state.mix_path is None
        assert _leftovers(outputs, session_id) == []
        _shared_files_untouched(outputs, session_id)


# ══════════════════════════════════════════════════════════════════════════
# The job: the session fence gates the render and the delivery
# ══════════════════════════════════════════════════════════════════════════


@pytest.fixture
def job_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outputs: Path, engine: FakeEngine
) -> Iterator[SimpleNamespace]:
    """A real session + job store; only Demucs, the DSP and the LLM are fake."""
    store = InMemoryJobStore()
    set_job_store(store)

    def fake_analyze(state: al.AgentState, args: Any) -> al.ToolResult:
        state.analysis = _analysis()
        return al.ToolResult(ok=True, tool="analyze_original_audio", detail="", payload={})

    def fake_separate(state: al.AgentState, args: Any) -> al.ToolResult:
        state.stems = {name: f"{name}.wav" for name in _STEMS}
        return al.ToolResult(
            ok=True,
            tool="trigger_stem_separation",
            detail="",
            payload={"stems": dict(state.stems), "stems_dir": str(state.stems_dir)},
        )

    masters: dict[str, Any] = {"on_master": None}

    def fake_process_audio(**kwargs: Any) -> dict[str, Any]:
        output = Path(kwargs["output_path"])
        output.write_bytes(b"MASTER")
        if masters["on_master"] is not None:
            masters["on_master"]()
        return {
            "output_path": str(output),
            "integrated_lufs": -14.0,
            "true_peak_db": -1.0,
            "crest_factor_db": 9.0,
            "lra": 5.0,
            "duration_seconds": 1.0,
            "output_bit_depth": kwargs["params"].output_bit_depth,
        }

    monkeypatch.setitem(al.TOOL_IMPLS, "analyze_original_audio", fake_analyze)
    monkeypatch.setitem(al.TOOL_IMPLS, "trigger_stem_separation", fake_separate)
    monkeypatch.setattr(al, "process_audio", fake_process_audio)

    session_id = str(uuid.uuid4())
    original = tmp_path / f"{session_id}_orig.wav"
    sf.write(original, np.zeros((_SR, 2), dtype=np.float32), _SR)
    published = _published_mix(outputs, session_id)
    upload_mod.sessions[session_id] = SessionData(
        session_id=session_id,
        owner_id=DEV_USER_ID,
        original_path=str(original),
        original_filename="orig.wav",
        analysis=_analysis(),
        mix_path=str(published),
    )

    uploads: list[str] = []
    hooks: dict[str, Any] = {"on_upload": None}

    def run() -> dict[str, Any]:
        record = agent_jobs.submit_agent_job(session_id)
        agent_jobs.run_agent_job(
            record.job_id, session_id, transport=_ScriptedTransport(_script())
        )
        stored = store.get(record.job_id)
        assert stored is not None
        assert stored.status is JobStatus.COMPLETED, stored.error
        assert stored.result is not None
        return stored.result

    def with_r2() -> None:
        def upload(local: str, key: str, content_type: str | None = None) -> None:
            uploads.append(key)
            if hooks["on_upload"] is not None:
                hooks["on_upload"](key)

        monkeypatch.setattr(storage, "upload_file", upload)
        monkeypatch.setattr(storage, "presigned_url", lambda key, **_kw: f"https://r2/{key}")

    yield SimpleNamespace(
        session_id=session_id,
        published=published,
        run=run,
        with_r2=with_r2,
        uploads=uploads,
        masters=masters,
        hooks=hooks,
    )
    upload_mod.sessions.pop(session_id, None)
    session_fencing.forget(session_id)
    set_job_store(None)


class TestAgentJobFence:
    def test_a_run_delivers_its_own_mix_and_leaves_the_published_one(
        self, job_env: SimpleNamespace, outputs: Path, engine: FakeEngine
    ) -> None:
        result = job_env.run()

        _shared_files_untouched(outputs, job_env.session_id)
        mix = result["audio"]["mix"]
        assert mix is not None
        local = Path(mix["local_path"])
        assert local.read_bytes() == engine.payload
        assert local.name not in _shared_names(job_env.session_id)
        session = upload_mod.sessions[job_env.session_id]
        assert session.mix_path == str(job_env.published)
        assert not list(outputs.rglob("*.part*"))

    def test_the_agents_upload_never_lands_on_the_published_mix_key(
        self, job_env: SimpleNamespace, outputs: Path
    ) -> None:
        job_env.with_r2()

        result = job_env.run()

        mix_keys = [key for key in job_env.uploads if "/mixes/" in f"/{key}"]
        assert len(mix_keys) == 1
        assert not mix_keys[0].endswith(f"/{job_env.session_id}_mix.wav")
        assert result["audio"]["mix"]["r2_key"] == mix_keys[0]

    def test_a_reset_during_the_render_publishes_no_agent_mix(
        self, job_env: SimpleNamespace, outputs: Path, engine: FakeEngine
    ) -> None:
        engine.on_render = lambda: session_fencing.invalidate(job_env.session_id)
        job_env.with_r2()

        result = job_env.run()

        assert result["audio"]["mix"] is None
        render = next(t for t in result["tools_executed"] if t["tool"] == "render_mix")
        assert render["ok"] is False
        assert not [key for key in job_env.uploads if "/mixes/" in f"/{key}"]
        assert _leftovers(outputs, job_env.session_id) == []
        _shared_files_untouched(outputs, job_env.session_id)
        session = upload_mod.sessions[job_env.session_id]
        assert session.mix_path == str(job_env.published)

    def test_a_reset_after_the_render_keeps_the_agent_mix_off_r2_and_disk(
        self, job_env: SimpleNamespace, outputs: Path
    ) -> None:
        job_env.masters["on_master"] = lambda: session_fencing.invalidate(
            job_env.session_id
        )
        job_env.with_r2()

        result = job_env.run()

        assert result["audio"]["mix"] is None
        assert not [key for key in job_env.uploads if "/mixes/" in f"/{key}"]
        assert _leftovers(outputs, job_env.session_id) == []
        _shared_files_untouched(outputs, job_env.session_id)


    def test_a_reset_during_the_upload_delivers_nothing_and_ledgers_the_key(
        self, job_env: SimpleNamespace, outputs: Path
    ) -> None:
        def reset_on_mix_upload(key: str) -> None:
            if "/mixes/" in f"/{key}":
                session_fencing.invalidate(job_env.session_id)

        job_env.hooks["on_upload"] = reset_on_mix_upload
        job_env.with_r2()

        result = job_env.run()

        mix_keys = [key for key in job_env.uploads if "/mixes/" in f"/{key}"]
        assert len(mix_keys) == 1
        assert result["audio"]["mix"] is None
        stale = [
            entry
            for entry in r2_ledger.read()
            if entry.get("reason") == "stale_fence"
        ]
        assert [entry["key"] for entry in stale] == mix_keys
        assert _leftovers(outputs, job_env.session_id) == []
        _shared_files_untouched(outputs, job_env.session_id)


# ══════════════════════════════════════════════════════════════════════════
# The engine: alternative versions at the caller's paths
# ══════════════════════════════════════════════════════════════════════════


class TestBuildMixVersionPaths:
    def test_versions_land_where_the_caller_asks_with_the_same_bytes(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outputs: Path
    ) -> None:
        monkeypatch.setattr(mix_engine, "split_audio", _fake_split)
        original = tmp_path / "input.wav"
        _write_tone(original, hz=220.0, seconds=1.0)
        neutral: dict[str, Any] = {
            "profiles": {},
            "pan_profiles": {},
            "dimension_profiles": {},
            "compressor_profiles": {},
            "emphasis_profiles": {},
            "with_versions": True,
        }
        default_sid = str(uuid.uuid4())
        mix_engine.build_mix(default_sid, original, **neutral)

        chosen_sid = str(uuid.uuid4())
        own = tmp_path / "own"
        own.mkdir()
        chosen = {name: own / f"{name}.wav" for name in _ALTERNATIVES}
        result = mix_engine.build_mix(
            chosen_sid,
            original,
            output_path=own / "principal.wav",
            version_paths=chosen,
            **neutral,
        )

        for name in _ALTERNATIVES:
            assert result["versions"][name]["path"] == str(chosen[name].resolve())
            assert not (outputs / f"{chosen_sid}_mix_{name}.wav").exists()
            reference = outputs / f"{default_sid}_mix_{name}.wav"
            assert chosen[name].read_bytes() == reference.read_bytes()
        assert not (outputs / f"{chosen_sid}_mix.wav").exists()
