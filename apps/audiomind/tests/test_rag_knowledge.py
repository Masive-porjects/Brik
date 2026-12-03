"""Local availability and integration tests for the production RAG adapter.

No Ollama, R2, PDFs or hosted services are used: the index, the embedder and
the retrieval result are built in temporary directories with controlled stubs.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from audiomind.intelligence.rag import evaluate, knowledge
from audiomind.intelligence.rag import index as index_mod
from audiomind.intelligence.rag.chunk import Chunk
from audiomind.intelligence.rag.config import RagConfig
from audiomind.intelligence.rag.index import RagIndex


class _FakeEmbedder:
    """Deterministic, offline stand-in for OllamaEmbedder."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    def embed(self, texts: Any) -> np.ndarray:
        self.calls += 1
        if self.fail:
            raise knowledge.EmbeddingUnavailableError("offline")
        rows = []
        for text in texts:
            token = "kick" if "kick" in text.lower() else "other"
            rows.append([1.0, 0.0] if token == "kick" else [0.0, 1.0])
        return np.asarray(rows, dtype=np.float32)


def _config(tmp_path: Path) -> RagConfig:
    return RagConfig(
        books_dir=tmp_path / "books",
        data_dir=tmp_path / "data",
        tesseract_cmd="tesseract",
        tessdata_dir=None,
        ollama_url="http://offline.invalid",
        embed_model="fake",
    )


def _chunk() -> Chunk:
    return Chunk(
        chunk_id="chunk-1",
        book_id="owsinski-meh-1e-en",
        chapter="Cap. 3",
        page_start=32,
        page_end=32,
        pdf_start=35,
        pdf_end=35,
        text="kick 60 Hz gives the bombo its punch",
    )


def _build_index(config: RagConfig, *, with_vectors: bool = True) -> None:
    chunk = _chunk()
    embedder = _FakeEmbedder()
    embeddings = embedder.embed([chunk.text]) if with_vectors else None
    RagIndex([chunk], embeddings).save(config.index_dir, "fake" if with_vectors else None)


def _source(
    config: RagConfig, *, mode: str = "hybrid", embedder: _FakeEmbedder | None = None
) -> knowledge.LocalIndexKnowledgeSource:
    return knowledge.LocalIndexKnowledgeSource(
        config_factory=lambda: config,
        embedder_factory=lambda _config: embedder or _FakeEmbedder(),
        mode=mode,  # type: ignore[arg-type]
    )


class TestAvailability:
    def test_ready_status_is_reused_on_repeated_initialization(self, tmp_path):
        config = _config(tmp_path)
        _build_index(config)
        source = _source(config)

        first = source.status()
        second = source.status()

        assert first.state == "READY"
        assert first.reason_code == "NONE"
        assert second.state == "READY"
        assert source.index_snapshot() is source.index_snapshot()

    def test_missing_index_is_explicit(self, tmp_path):
        source = _source(_config(tmp_path))

        status = source.status()
        result = source("kick", 5)

        assert status.state == "UNAVAILABLE"
        assert status.reason_code == "INDEX_MISSING"
        assert result.status == "UNAVAILABLE"
        assert result.reason_code == "INDEX_MISSING"
        assert list(result) == []

    def test_incomplete_index_is_explicit(self, tmp_path):
        config = _config(tmp_path)
        config.index_dir.mkdir(parents=True)
        (config.index_dir / "chunks.jsonl").write_text(
            json.dumps(_chunk().to_json()) + "\n", encoding="utf-8"
        )
        (config.index_dir / "meta.json").write_text(
            json.dumps({"chunks": 2, "embed_model": None, "dim": None}),
            encoding="utf-8",
        )
        source = _source(config)

        status = source.status()

        assert status.state == "UNAVAILABLE"
        assert status.reason_code == "INDEX_INCOMPLETE"
        assert source("kick", 5).reason_code == "INDEX_INCOMPLETE"

    def test_load_error_is_explicit(self, tmp_path, monkeypatch):
        config = _config(tmp_path)
        _build_index(config)

        def boom(_directory: Path) -> RagIndex:
            raise RuntimeError("broken pickle")

        monkeypatch.setattr(index_mod.RagIndex, "load", staticmethod(boom))
        source = _source(config)

        status = source.status()
        result = source("kick", 5)

        assert status.state == "INITIALIZATION_FAILED"
        assert status.reason_code == "INDEX_LOAD_FAILED"
        assert result.status == "INITIALIZATION_FAILED"
        assert list(result) == []

    def test_retrieval_error_is_explicit_without_success(self, tmp_path, monkeypatch):
        config = _config(tmp_path)
        _build_index(config)
        source = _source(config)
        assert source.status().state == "READY"

        class BrokenIndex:
            has_vectors = True

            def search(self, *_args: Any, **_kwargs: Any) -> list[Any]:
                raise RuntimeError("retrieval blew up")

        monkeypatch.setattr(source, "index_snapshot", lambda: BrokenIndex())
        result = source("kick", 5)

        assert result.status == "RETRIEVAL_FAILED"
        assert result.reason_code == "RETRIEVAL_FAILED"
        assert list(result) == []

    def test_concurrent_queries_are_safe(self, tmp_path):
        config = _config(tmp_path)
        _build_index(config)
        source = _source(config)
        errors: list[Exception] = []

        def work() -> None:
            try:
                result = source("kick", 5)
                assert result.status == "READY"
            except Exception as exc:  # pragma: no cover - failure must surface
                errors.append(exc)

        threads = [threading.Thread(target=work) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []


class TestResultContract:
    def test_hybrid_without_vectors_degrades_to_bm25(self, tmp_path):
        config = _config(tmp_path)
        _build_index(config, with_vectors=False)
        result = _source(config)("kick", 5)

        assert result.status == "READY"
        assert result.mode_used == "bm25"
        assert result.degraded is True
        assert "BM25" in result.note

    def test_hybrid_with_vectors_uses_rrf_and_is_not_degraded(self, tmp_path):
        config = _config(tmp_path)
        _build_index(config)
        result = _source(config)("kick", 5)

        assert result.status == "READY"
        assert result.mode_used == "hybrid"
        assert result.degraded is False
        assert len(result) == 1

    def test_explicit_bm25_without_results_is_valid_not_unavailable(self, tmp_path):
        config = _config(tmp_path)
        _build_index(config)
        result = _source(config, mode="bm25")("zzzznotpresent", 5)

        assert result.status == "READY"
        assert result.mode_used == "bm25"
        assert result.degraded is False
        assert list(result) == []

    def test_citations_and_source_provenance_are_preserved(self, tmp_path):
        config = _config(tmp_path)
        _build_index(config)
        result = _source(config)("kick", 5)

        fragment = result[0]
        assert fragment["fragment_id"] == "chunk-1"
        assert fragment["source_id"] == "owsinski-meh-1e-en"
        assert fragment["source_type"] == "document"
        assert "Mixing Engineer" in fragment["source_title"]
        assert fragment["content"].startswith("kick")
        assert "Owsinski" in fragment["citation"]
        assert fragment["metadata"]["page_start"] == 32

    def test_agent_k_is_always_four_to_six(self, tmp_path):
        config = _config(tmp_path)
        _build_index(config)
        source = _source(config)

        assert source("kick", 1).k == 4
        assert source("kick", 99).k == 6
        assert source("kick", 5).k == 5

    def test_embedding_failure_degrades_instead_of_failing(self, tmp_path):
        config = _config(tmp_path)
        _build_index(config)
        source = _source(config, embedder=_FakeEmbedder(fail=True))

        result = source("kick", 5)

        assert result.status == "READY"
        assert result.mode_used == "bm25"
        assert result.degraded is True


class TestAtomicSaveAndEvaluation:
    def test_failed_rebuild_keeps_the_previous_index(self, tmp_path, monkeypatch):
        config = _config(tmp_path)
        _build_index(config)

        def broken_write(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("disk full while staging")

        monkeypatch.setattr(index_mod, "_write_index_artifacts", broken_write)
        with pytest.raises(RuntimeError, match="disk full"):
            RagIndex([_chunk()], None).save(config.index_dir, None)

        loaded = RagIndex.load(config.index_dir)
        assert loaded.chunks[0].text == _chunk().text
        assert not list(tmp_path.glob(".index-staging-*"))

    def test_existing_eval_dataset_can_score_a_synthetic_index(self):
        questions = evaluate.load_questions()
        question = questions[0]
        expected = question.expected[0]
        chunk = Chunk(
            chunk_id="eval-1",
            book_id=expected.book_id,
            chapter="Cap. 1",
            page_start=expected.page_start,
            page_end=expected.page_start,
            pdf_start=0,
            pdf_end=0,
            text="answer text",
        )

        assert evaluate.is_hit(chunk, question.expected) is True
        assert evaluate.first_hit_rank([chunk], question.expected) == 1
