"""Independent acceptance probes for BM-RAG-R8-R9 (verifier handoff)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from audiomind.intelligence.rag import index as index_mod
from audiomind.intelligence.rag import knowledge
from audiomind.intelligence.rag.chunk import Chunk
from audiomind.intelligence.rag.config import RagConfig
from audiomind.intelligence.rag.index import RagIndex
from audiomind.processing import agentic_loop as al
from audiomind.services.narrative import build_narrative


class _Embedder:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def embed(self, texts):
        if self.fail:
            raise knowledge.EmbeddingUnavailableError("offline")
        return np.asarray(
            [[1.0, 0.0] if "kick" in t.lower() else [0.0, 1.0] for t in texts],
            dtype=np.float32,
        )


def _cfg(tmp_path: Path) -> RagConfig:
    return RagConfig(books_dir=tmp_path/"books", data_dir=tmp_path/"data",
                     tesseract_cmd="tesseract", tessdata_dir=None,
                     ollama_url="http://offline.invalid", embed_model="fake")


def _chunk(text: str = "kick 60 Hz gives the bombo its punch") -> Chunk:
    return Chunk(chunk_id="c1", book_id="owsinski-meh-1e-en", chapter="Cap. 3",
                 page_start=32, page_end=32, pdf_start=35, pdf_end=35, text=text)


def _source(cfg, *, mode="hybrid", fail=False):
    return knowledge.LocalIndexKnowledgeSource(
        config_factory=lambda: cfg, embedder_factory=lambda _: _Embedder(fail),
        mode=mode,  # type: ignore[arg-type]
    )


def _build(cfg, *, vectors=True, text="kick 60 Hz gives the bombo its punch"):
    RagIndex([_chunk(text)], _Embedder().embed([text]) if vectors else None).save(
        cfg.index_dir, "fake" if vectors else None
    )


@pytest.mark.parametrize("raw,expected", [
    (None, 5), (0, 4), (1, 4), (3, 4), (4, 4), (5, 5), (6, 6),
    (7, 6), (20, 6), (99, 6), (-1, 4), ("abc", 5),
])
def test_agent_k_clamped_at_adapter_but_public_range_unchanged(tmp_path, raw, expected):
    cfg = _cfg(tmp_path)
    _build(cfg)
    assert _source(cfg).normalize_k(raw) == expected  # S8
    schema = al.SearchKnowledgeArgs.model_json_schema()["properties"]["k"]
    assert (schema["minimum"], schema["maximum"], schema["default"]) == (1, 20, 5)  # S8


def test_six_distinct_availability_observations(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    r = _source(cfg)("kick", 5)
    assert (r.status, r.reason_code) == ("UNAVAILABLE", "INDEX_MISSING")  # S6
    _build(cfg)
    bad = _cfg(tmp_path/"bad")
    bad.index_dir.mkdir(parents=True)
    (bad.index_dir/"chunks.jsonl").write_text(json.dumps(_chunk().to_json())+"\n", encoding="utf-8")
    (bad.index_dir/"meta.json").write_text(json.dumps({"chunks": 2, "embed_model": None, "dim": None}), encoding="utf-8")
    assert (_source(bad).status().state, _source(bad).status().reason_code) == ("UNAVAILABLE", "INDEX_INCOMPLETE")  # S6
    monkeypatch.setattr(index_mod.RagIndex, "load",
                        staticmethod(lambda d: (_ for _ in ()).throw(RuntimeError("boom"))))
    assert (_source(cfg).status().state, _source(cfg).status().reason_code) == ("INITIALIZATION_FAILED", "INDEX_LOAD_FAILED")  # S6
    monkeypatch.undo()
    src = _source(cfg)
    src.status()
    class Broken:
        has_vectors = True
        def search(self, *a, **k): raise RuntimeError("boom")
    monkeypatch.setattr(src, "index_snapshot", lambda: Broken())
    result = src("kick", 5)
    assert (result.status, result.reason_code, len(result)) == ("RETRIEVAL_FAILED", "RETRIEVAL_FAILED", 0)  # S6/S7


def test_zero_result_is_not_unavailable_and_degradation_is_explicit(tmp_path):
    cfg = _cfg(tmp_path)
    _build(cfg)
    zero = _source(cfg, mode="bm25")("zzzznotpresent", 5)
    assert (zero.status, len(zero), zero.degraded, zero.mode_used) == ("READY", 0, False, "bm25")  # S6
    cfg2 = _cfg(tmp_path/"novec")
    _build(cfg2, vectors=False)
    deg = _source(cfg2)("kick", 5)
    assert (deg.status, deg.mode_used, deg.degraded) == ("READY", "bm25", True)  # S6/S9


def test_cache_tracks_rebuilt_artifacts_and_recovers(tmp_path):
    cfg = _cfg(tmp_path)
    src = _source(cfg)
    assert src.status().state == "UNAVAILABLE"
    _build(cfg, text="kick first generation")
    assert "first generation" in src("kick", 5)[0]["content"]  # S3
    _build(cfg, text="kick second generation")
    assert "second generation" in src("kick", 5)[0]["content"]  # S3


def test_provenance_reaches_tool_payload_and_narrative(tmp_path):
    cfg = _cfg(tmp_path)
    _build(cfg)
    state = al.AgentState(session_id="probe", input_path=Path("x.wav"), rag=_source(cfg))
    tool = al.dispatch(state, "search_knowledge", {"query": "kick"})
    assert tool.payload["status"] == "READY"  # S9
    assert tool.payload["chunks"][0]["citation"]
    assert tool.payload["chunks"][0]["source_type"] == "document"
    assert {"mode_used", "degraded", "note", "reason_code"} <= tool.payload.keys()  # S9
    item = [i for i in build_narrative(state) if i.code == "knowledge_consulted"][0]
    assert {"status", "mode_used", "degraded", "note"} <= item.params.keys()  # S9


def test_unavailable_is_explicit_not_a_fake_success(tmp_path):
    cfg = _cfg(tmp_path)
    state = al.AgentState(session_id="probe", input_path=Path("x.wav"), rag=_source(cfg))
    tool = al.dispatch(state, "search_knowledge", {"query": "kick"})
    assert tool.ok is True and tool.payload["chunks"] == []  # S7
    assert (tool.payload["status"], tool.payload["reason_code"]) == ("UNAVAILABLE", "INDEX_MISSING")
    assert "UNAVAILABLE" in tool.detail


def test_failed_rebuild_is_byte_identical_and_leaves_no_staging(tmp_path):
    cfg = _cfg(tmp_path)
    _build(cfg)
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in cfg.index_dir.iterdir()}
    mp = pytest.MonkeyPatch()
    mp.setattr(index_mod, "_write_index_artifacts",
               lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    with pytest.raises(RuntimeError, match="disk full"):
        RagIndex([_chunk()], None).save(cfg.index_dir, None)
    mp.undo()
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in cfg.index_dir.iterdir()}
    assert before == after
    assert not list(tmp_path.glob(".index-staging-*"))


def test_api_boot_stays_free_of_rag_config():
    code = ("import sys, audiomind.services.agent_jobs as a; "
            "print('before', 'audiomind.intelligence.rag.config' in sys.modules); "
            "a.get_agent_knowledge(); "
            "print('after', 'audiomind.intelligence.rag.config' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "before False" in out.stdout and "after True" in out.stdout  # S7
