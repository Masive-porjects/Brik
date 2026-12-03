"""Contract tests for the versioned RAG artifact manifest (E0).

Everything runs on synthetic chunks in temporary directories: no PDFs, no
Ollama, no R2, no network. The point is the contract, not the corpus.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from audiomind.intelligence.rag import manifest as manifest_mod
from audiomind.intelligence.rag.chunk import Chunk
from audiomind.intelligence.rag.index import RagIndex
from audiomind.intelligence.rag.manifest import (
    MANIFEST_NAME,
    ArtifactError,
    ArtifactFile,
    build_manifest,
    compute_content_sha256,
    manifest_from_dict,
    read_manifest,
    sha256_file,
    validate_package,
    write_manifest,
)


def _chunk(index: int, text: str | None = None) -> Chunk:
    return Chunk(
        chunk_id=f"book#{index}",
        book_id="book",
        chapter="Cap. 1",
        page_start=index + 1,
        page_end=index + 2,
        pdf_start=index,
        pdf_end=index + 1,
        text=text or f"texto sintético {index}",
    )


def _write_index(
    root: Path,
    *,
    count: int = 2,
    vectors: bool = False,
    dim: int = 3,
    text: str | None = None,
) -> Path:
    chunks = [_chunk(i, text) for i in range(count)]
    embeddings = (
        np.arange(count * dim, dtype=np.float32).reshape(count, dim)
        if vectors
        else None
    )
    RagIndex(chunks, embeddings).save(root, "bge-m3" if vectors else None)
    return root


def _write_package(index_dir: Path, package_dir: Path) -> Path:
    """Materialise a package without going through the publisher."""
    manifest = build_manifest(index_dir, created_at="2026-01-01T00:00:00Z")
    package_dir.mkdir(parents=True)
    for entry in manifest.files:
        shutil.copyfile(index_dir / entry.name, package_dir / entry.name)
    write_manifest(manifest, package_dir / MANIFEST_NAME)
    return package_dir


class TestManifestIdentity:
    def test_generation_is_deterministic(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        first = build_manifest(index_dir, created_at="2026-01-01T00:00:00Z")
        second = build_manifest(index_dir, created_at="2026-01-01T00:00:00Z")
        assert first.to_dict() == second.to_dict()
        assert first.content_sha256 == second.content_sha256

    def test_content_hash_ignores_creation_metadata(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        early = build_manifest(
            index_dir, index_version="v-early", created_at="2026-01-01T00:00:00Z"
        )
        late = build_manifest(
            index_dir, index_version="v-late", created_at="2027-12-31T23:59:59Z"
        )
        assert early.content_sha256 == late.content_sha256
        assert early.index_version != late.index_version
        assert early.to_dict() != late.to_dict()

    def test_content_hash_changes_with_content(self, tmp_path: Path):
        one = build_manifest(_write_index(tmp_path / "a"))
        two = build_manifest(_write_index(tmp_path / "b", text="otro texto"))
        assert one.content_sha256 != two.content_sha256

    def test_content_hash_changes_with_chunk_count(self, tmp_path: Path):
        two = build_manifest(_write_index(tmp_path / "two", count=2))
        three = build_manifest(_write_index(tmp_path / "three", count=3))
        assert two.content_sha256 != three.content_sha256

    def test_manifest_has_no_absolute_local_path(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        payload = json.dumps(build_manifest(index_dir).to_dict(), ensure_ascii=False)
        assert str(tmp_path) not in payload
        assert str(index_dir) not in payload
        assert "\\" not in payload

    def test_default_version_is_deterministic_and_slug_safe(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        manifest = build_manifest(index_dir)
        assert manifest.index_version.startswith("auto-2-")
        assert manifest.index_version == build_manifest(index_dir).index_version


class TestManifestHashes:
    def test_file_sha256_matches_hashlib(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        manifest = build_manifest(index_dir)
        for entry in manifest.files:
            expected = hashlib.sha256((index_dir / entry.name).read_bytes()).hexdigest()
            assert entry.sha256 == expected
            assert entry.size == (index_dir / entry.name).stat().st_size
        assert sha256_file(index_dir / "chunks.jsonl") == manifest.file(
            "chunks.jsonl"
        ).sha256

    def test_manifest_records_chunk_count_and_meta(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index", count=3)
        manifest = build_manifest(index_dir)
        assert manifest.chunk_count == 3
        assert manifest.embed_model is None
        assert manifest.dim is None
        assert manifest.file_names == ("chunks.jsonl", "meta.json")

    def test_vectors_are_part_of_the_identity(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index", vectors=True, dim=4)
        manifest = build_manifest(index_dir)
        assert manifest.embed_model == "bge-m3"
        assert manifest.dim == 4
        assert "embeddings.npy" in manifest.file_names
        plain = build_manifest(_write_index(tmp_path / "plain"))
        assert manifest.content_sha256 != plain.content_sha256


class TestManifestRejection:
    def test_meta_chunk_count_mismatch(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        meta_path = index_dir / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["chunks"] = 99
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        with pytest.raises(ArtifactError, match="declares 99 chunks"):
            build_manifest(index_dir)

    def test_empty_chunks_file(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        (index_dir / "chunks.jsonl").write_text("\n", encoding="utf-8")
        with pytest.raises(ArtifactError, match="no chunks"):
            build_manifest(index_dir)

    def test_embeddings_without_shape_metadata(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        np.save(index_dir / "embeddings.npy", np.zeros((2, 3), dtype=np.float32))
        with pytest.raises(ArtifactError, match="no embed_model"):
            build_manifest(index_dir)

    def test_meta_declares_embeddings_but_file_is_missing(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index", vectors=True)
        (index_dir / "embeddings.npy").unlink()
        with pytest.raises(ArtifactError, match="embeddings.npy is missing"):
            build_manifest(index_dir)

    def test_unexpected_file_in_index(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        (index_dir / "notas.txt").write_text("x", encoding="utf-8")
        with pytest.raises(ArtifactError, match="unexpected file"):
            build_manifest(index_dir)

    def test_missing_meta(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        (index_dir / "meta.json").unlink()
        with pytest.raises(ArtifactError, match="missing meta.json"):
            build_manifest(index_dir)

    def test_invalid_version_slug(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        with pytest.raises(ArtifactError, match="invalid index version"):
            build_manifest(index_dir, index_version="../escape")

    def test_dot_version_slug(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        with pytest.raises(ArtifactError, match="invalid index version"):
            build_manifest(index_dir, index_version="..")

    def test_unsupported_schema_version(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        raw = build_manifest(index_dir).to_dict()
        raw["schema_version"] = 99
        with pytest.raises(ArtifactError, match="unsupported schema_version"):
            manifest_from_dict(raw)

    def test_tampered_content_hash(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        raw = build_manifest(index_dir).to_dict()
        raw["content_sha256"] = "0" * 64
        with pytest.raises(ArtifactError, match="content_sha256"):
            manifest_from_dict(raw)


class TestPackageValidation:
    def test_valid_package_round_trips(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        package_dir = _write_package(index_dir, tmp_path / "pkg")
        manifest = validate_package(package_dir)
        assert manifest.chunk_count == 2
        assert read_manifest(package_dir / MANIFEST_NAME).to_dict() == manifest.to_dict()

    def test_tampered_file_is_detected(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        package_dir = _write_package(index_dir, tmp_path / "pkg")
        (package_dir / "chunks.jsonl").write_bytes(b'{"chunk_id":"evil"}\n')
        with pytest.raises(ArtifactError, match="mismatch|content changed"):
            validate_package(package_dir)

    def test_same_size_tamper_is_detected(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        package_dir = _write_package(index_dir, tmp_path / "pkg")
        target = package_dir / "chunks.jsonl"
        original = target.read_bytes()
        mutated = bytes([original[0] ^ 0x01]) + original[1:]
        target.write_bytes(mutated)
        assert target.stat().st_size == len(original)
        with pytest.raises(ArtifactError, match="content changed"):
            validate_package(package_dir)

    def test_missing_file_is_detected(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        package_dir = _write_package(index_dir, tmp_path / "pkg")
        (package_dir / "meta.json").unlink()
        with pytest.raises(ArtifactError, match="missing meta.json"):
            validate_package(package_dir)

    def test_missing_manifest_is_detected(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        package_dir = _write_package(index_dir, tmp_path / "pkg")
        (package_dir / MANIFEST_NAME).unlink()
        with pytest.raises(ArtifactError, match="manifest not found"):
            validate_package(package_dir)

    def test_undeclared_file_is_detected(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        package_dir = _write_package(index_dir, tmp_path / "pkg")
        (package_dir / "extra.bin").write_bytes(b"x")
        with pytest.raises(ArtifactError, match="unexpected file"):
            validate_package(package_dir)

    def test_chunk_count_must_match_the_rows(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index", count=3)
        package_dir = _write_package(index_dir, tmp_path / "pkg")
        manifest_path = package_dir / MANIFEST_NAME
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        raw["chunk_count"] = 2
        raw["content_sha256"] = compute_content_sha256(
            tuple(ArtifactFile(**entry) for entry in raw["files"]),
            chunk_count=2,
            embed_model=None,
            dim=None,
        )
        manifest_path.write_text(json.dumps(raw), encoding="utf-8")
        # File hashes still match; the row count is the net that catches it.
        with pytest.raises(ArtifactError, match="declares 2 chunks"):
            validate_package(package_dir)


def test_manifest_module_exposes_schema_version():
    assert manifest_mod.SCHEMA_VERSION == 1
