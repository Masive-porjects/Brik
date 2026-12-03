"""Production-facing knowledge adapter for the existing local RAG pipeline.

This module adds NO retrieval engine. It wraps the already implemented
``RagIndex`` (BM25 + Ollama vectors fused by RRF) with an explicit availability
contract and a source-neutral fragment shape, so the agent can consume
knowledge without knowing whether a fragment came from a PDF today or from a
structured source tomorrow.

Availability is deliberately explicit. A missing index, an incomplete index,
a load failure and a retrieval failure are different observations and must not
be reported as an empty-but-successful retrieval.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from audiomind.intelligence.rag.books import BOOKS
from audiomind.intelligence.rag.config import RagConfig
from audiomind.intelligence.rag.embed import EmbeddingUnavailableError, OllamaEmbedder
from audiomind.intelligence.rag.index import RagIndex, SearchMode

log = logging.getLogger(__name__)

KnowledgeState = Literal[
    "READY", "UNAVAILABLE", "INITIALIZATION_FAILED", "RETRIEVAL_FAILED"
]
KnowledgeReason = Literal[
    "NONE", "INDEX_MISSING", "INDEX_INCOMPLETE", "INDEX_LOAD_FAILED", "RETRIEVAL_FAILED"
]

AGENT_DEFAULT_K = 5
AGENT_MIN_K = 4
AGENT_MAX_K = 6
DOCUMENT_SOURCE_TYPE = "document"


@dataclass(frozen=True)
class KnowledgeStatus:
    """Observable state of the knowledge source, never inferred from hits."""

    state: KnowledgeState
    reason_code: KnowledgeReason
    detail: str


@dataclass(frozen=True)
class KnowledgeFragment:
    """Source-neutral retrieval result consumed by the agent tool.

    The document pipeline maps its existing ``Chunk`` into this shape. Future
    sources can provide the same fields without changing ``agentic_loop``.
    """

    fragment_id: str
    source_id: str
    source_type: str
    source_title: str | None
    content: str
    citation: str | None
    score: float
    metadata: dict[str, Any]
    mode_used: SearchMode
    degraded: bool
    note: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "fragment_id": self.fragment_id,
            "source_id": self.source_id,
            "source_type": self.source_type,
            "source_title": self.source_title,
            "content": self.content,
            "citation": self.citation,
            "score": self.score,
            "metadata": dict(self.metadata),
            "mode_used": self.mode_used,
            "degraded": self.degraded,
            "note": self.note,
        }


class KnowledgeQueryResult(list[dict[str, Any]]):
    """A list of fragments carrying the availability/degradation envelope.

    It remains a ``list[dict]`` so the existing ``RAGQuery`` contract keeps
    working for callers and tests that only read fragments.
    """

    def __init__(
        self,
        fragments: Sequence[dict[str, Any] | KnowledgeFragment],
        *,
        k: int,
        status: KnowledgeState,
        reason_code: KnowledgeReason = "NONE",
        mode_used: SearchMode | None = None,
        degraded: bool = False,
        note: str = "",
    ) -> None:
        super().__init__(
            fragment.as_dict() if isinstance(fragment, KnowledgeFragment) else dict(fragment)
            for fragment in fragments
        )
        self.k = k
        self.status = status
        self.reason_code = reason_code
        self.mode_used = mode_used
        self.degraded = degraded
        self.note = note


def _source_title(book_id: str) -> str | None:
    for book in BOOKS:
        if book.book_id == book_id:
            return f"{book.author}, {book.title} ({book.edition})"
    return None


def _citation(chunk: Any) -> str | None:
    for book in BOOKS:
        if book.book_id == chunk.book_id:
            return book.citation(chunk.page_start, pdf_index=chunk.pdf_start)
    if chunk.page_start is not None:
        return f"{chunk.book_id} p.{chunk.page_start}"
    if chunk.chapter:
        return f"{chunk.book_id} · {chunk.chapter}"
    return None


def _artifact_signature(index_dir: Path) -> tuple[tuple[str, int, int], ...] | None:
    """Immutable identity of the current artifact set, or ``None`` if absent."""
    chunks = index_dir / "chunks.jsonl"
    meta = index_dir / "meta.json"
    vectors = index_dir / "embeddings.npy"
    paths = [chunks, meta]
    if vectors.exists():
        paths.append(vectors)
    if not chunks.exists() or not meta.exists():
        return None
    try:
        return tuple((path.name, path.stat().st_mtime_ns, path.stat().st_size) for path in paths)
    except OSError:
        return None


class LocalIndexKnowledgeSource:
    """Cached, explicit availability adapter over the existing local index.

    The index is loaded once per artifact signature, never at import time. A
    rebuild changes that signature and triggers a fresh load, so a query cannot
    keep using an old snapshot after the files change.
    """

    def __init__(
        self,
        *,
        config_factory: Callable[[], RagConfig] = RagConfig.from_env,
        embedder_factory: Callable[[RagConfig], OllamaEmbedder] | None = None,
        mode: SearchMode = "hybrid",
    ) -> None:
        self._config_factory = config_factory
        self._embedder_factory = embedder_factory or (
            lambda config: OllamaEmbedder(config.ollama_url, config.embed_model)
        )
        self._mode = mode
        self._lock = threading.RLock()
        self._index: RagIndex | None = None
        self._signature: tuple[tuple[str, int, int], ...] | None = None
        self._failure: KnowledgeStatus | None = None
        self._failure_signature: tuple[tuple[str, int, int], ...] | None = None

    @staticmethod
    def normalize_k(k: int | None) -> int:
        try:
            value = int(k)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return AGENT_DEFAULT_K
        return min(AGENT_MAX_K, max(AGENT_MIN_K, value))

    def status(self) -> KnowledgeStatus:
        with self._lock:
            signature = _artifact_signature(self._config_factory().index_dir)
            if self._index is not None and signature == self._signature:
                return KnowledgeStatus("READY", "NONE", "Índice disponible.")
            if self._failure is not None and signature == self._failure_signature:
                return self._failure

            self._index = None
            self._signature = None
            self._failure = None
            self._failure_signature = signature
            status = self._initialize(signature)
            if status.state == "READY":
                self._signature = signature
            else:
                self._failure = status
            return status

    def index_snapshot(self) -> RagIndex:
        status = self.status()
        if status.state != "READY" or self._index is None:
            raise RuntimeError(f"knowledge index unavailable: {status.reason_code}")
        return self._index

    def _initialize(self, signature: tuple[tuple[str, int, int], ...] | None) -> KnowledgeStatus:
        index_dir = self._config_factory().index_dir
        chunks_path = index_dir / "chunks.jsonl"
        meta_path = index_dir / "meta.json"
        vectors_path = index_dir / "embeddings.npy"

        if signature is None:
            return KnowledgeStatus(
                "UNAVAILABLE", "INDEX_MISSING", "No hay artefacto de índice construido."
            )

        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            row_count = sum(1 for line in chunks_path.read_text(encoding="utf-8").splitlines() if line.strip())
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            log.warning("RAG index artifact is incomplete: %s", exc)
            return KnowledgeStatus(
                "UNAVAILABLE", "INDEX_INCOMPLETE", "Artefacto de índice incompleto."
            )

        if not isinstance(meta, dict) or meta.get("chunks") != row_count:
            return KnowledgeStatus(
                "UNAVAILABLE", "INDEX_INCOMPLETE", "El índice no coincide con su manifiesto."
            )
        if vectors_path.exists() and (
            not isinstance(meta.get("dim"), int) or not meta.get("embed_model")
        ):
            return KnowledgeStatus(
                "UNAVAILABLE", "INDEX_INCOMPLETE", "Faltan metadatos de embeddings."
            )

        try:
            index = RagIndex.load(index_dir)
        except Exception as exc:  # noqa: BLE001 — load failure is a status, not a crash
            log.warning("RAG index load failed: %s", exc)
            return KnowledgeStatus(
                "INITIALIZATION_FAILED", "INDEX_LOAD_FAILED", "No se pudo inicializar el índice."
            )
        if not index.chunks:
            return KnowledgeStatus(
                "UNAVAILABLE", "INDEX_INCOMPLETE", "El índice no contiene fragmentos."
            )

        self._index = index
        return KnowledgeStatus("READY", "NONE", "Índice disponible.")

    def _query_vector(self, config: RagConfig, query: str) -> Any | None:
        try:
            return self._embedder_factory(config).embed([query])[0]
        except EmbeddingUnavailableError as exc:
            log.info("RAG sin vectores, se sigue en BM25: %s", exc)
            return None
        except Exception as exc:  # noqa: BLE001 — degradation must not kill the job
            log.warning("RAG embedding failed, falling back to BM25: %s", exc)
            return None

    def query(self, query: str, k: int | None = None) -> KnowledgeQueryResult:
        normalized_k = self.normalize_k(k)
        status = self.status()
        if status.state != "READY":
            return KnowledgeQueryResult(
                [],
                k=normalized_k,
                status=status.state,
                reason_code=status.reason_code,
                note=status.detail,
            )

        try:
            config = self._config_factory()
            mode = self._mode
            query_vector = None if mode == "bm25" else self._query_vector(config, query)
            index = self.index_snapshot()
            degraded = False
            if mode != "bm25" and (query_vector is None or not index.has_vectors):
                mode = "bm25"
                degraded = True
            hits = index.search(
                query,
                k=normalized_k,
                mode=mode,
                query_vector=query_vector,
            )
        except Exception as exc:  # noqa: BLE001 — retrieval failure is explicit
            log.warning("RAG retrieval failed: %s", exc)
            return KnowledgeQueryResult(
                [],
                k=normalized_k,
                status="RETRIEVAL_FAILED",
                reason_code="RETRIEVAL_FAILED",
                note="La recuperación de conocimiento falló.",
            )

        note = (
            "Vectores no disponibles (Ollama/bge-m3): resultado en BM25 puro. Citar con cautela."
            if degraded
            else "Sin fragmentos por encima del umbral. No inventar evidencia."
            if not hits
            else "Citar (libro, página) al usar estos fragmentos: no parafrasear."
        )
        fragments = [
            KnowledgeFragment(
                fragment_id=hit.chunk.chunk_id,
                source_id=hit.chunk.book_id,
                source_type=DOCUMENT_SOURCE_TYPE,
                source_title=_source_title(hit.chunk.book_id),
                content=hit.chunk.text,
                citation=_citation(hit.chunk),
                score=float(hit.score),
                metadata={
                    "chapter": hit.chunk.chapter,
                    "page_start": hit.chunk.page_start,
                    "page_end": hit.chunk.page_end,
                    "pdf_start": hit.chunk.pdf_start,
                    "pdf_end": hit.chunk.pdf_end,
                },
                mode_used=mode,
                degraded=degraded,
                note=note,
            )
            for hit in hits
        ]
        return KnowledgeQueryResult(
            fragments,
            k=normalized_k,
            status="READY",
            reason_code="NONE",
            mode_used=mode,
            degraded=degraded,
            note=note,
        )

    def __call__(self, query: str, k: int | None = None) -> KnowledgeQueryResult:
        return self.query(query, k)


_agent_knowledge: LocalIndexKnowledgeSource | None = None
_agent_knowledge_lock = threading.Lock()


def get_agent_knowledge() -> LocalIndexKnowledgeSource:
    """Single lazily built adapter shared by production agent jobs."""
    global _agent_knowledge
    with _agent_knowledge_lock:
        if _agent_knowledge is None:
            _agent_knowledge = LocalIndexKnowledgeSource()
        return _agent_knowledge


def reset_agent_knowledge() -> None:
    """Test seam: drop the cached adapter without touching the artifact."""
    global _agent_knowledge
    with _agent_knowledge_lock:
        _agent_knowledge = None
