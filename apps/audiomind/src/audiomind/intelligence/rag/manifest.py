"""Versioned, deterministic manifest for a RAG index artifact.

The manifest is the publication contract. It names every file that must travel
with the index, pins each one with SHA-256, and derives a single content hash
that identifies the artifact no matter where it is stored.

Identity is deliberately separated from creation metadata:

* ``content_sha256`` covers only the schema version, the chunk count, the
  embedding shape and the ``(name, size, sha256)`` triples. Two byte-identical
  artifacts built on different machines, at different times, share it.
* ``created_at`` and ``index_version`` are recorded but never hashed, so a
  rebuild stays reproducible and a package can be re-labelled without changing
  its identity.

No absolute local path is ever written: the manifest only knows file *names*,
which is what makes it portable to a private remote bucket.

The engine is untouched. This module reads the artifact set that ``RagIndex``
already writes (``chunks.jsonl``, ``meta.json`` and an optional
``embeddings.npy``); it does not build, rank, embed or search anything.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

#: Contract revision. A reader that does not know this number must refuse the
#: package instead of guessing at its fields.
SCHEMA_VERSION = 1

MANIFEST_NAME = "MANIFEST.json"
CHUNKS_NAME = "chunks.jsonl"
META_NAME = "meta.json"
EMBEDDINGS_NAME = "embeddings.npy"

#: Files a package cannot exist without.
REQUIRED_FILES: tuple[str, ...] = (CHUNKS_NAME, META_NAME)
#: Files a package may carry. Present or absent, never something else.
OPTIONAL_FILES: tuple[str, ...] = (EMBEDDINGS_NAME,)
#: Every name the contract allows to appear inside a package directory.
ALLOWED_FILES: frozenset[str] = frozenset((*REQUIRED_FILES, *OPTIONAL_FILES, MANIFEST_NAME))

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_VERSION_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ArtifactError(RuntimeError):
    """An index directory or package does not satisfy the artifact contract."""


def utc_now() -> str:
    """Current instant as a deterministic, timezone-explicit ISO-8601 string."""
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class ArtifactFile:
    """One published file: its contract name, byte size and SHA-256 digest."""

    name: str
    size: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "size": self.size, "sha256": self.sha256}


@dataclass(frozen=True)
class ArtifactManifest:
    """Complete description of one index artifact generation."""

    schema_version: int
    index_version: str
    created_at: str
    chunk_count: int
    embed_model: str | None
    dim: int | None
    files: tuple[ArtifactFile, ...]
    content_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "index_version": self.index_version,
            "created_at": self.created_at,
            "chunk_count": self.chunk_count,
            "embed_model": self.embed_model,
            "dim": self.dim,
            "files": [entry.to_dict() for entry in self.files],
            "content_sha256": self.content_sha256,
        }

    @property
    def file_names(self) -> tuple[str, ...]:
        return tuple(entry.name for entry in self.files)

    def file(self, name: str) -> ArtifactFile:
        for entry in self.files:
            if entry.name == name:
                return entry
        raise ArtifactError(f"manifest does not describe {name!r}")


def sha256_file(path: Path) -> str:
    """Stream a file through SHA-256 without loading it into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _canonical_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def compute_content_sha256(
    files: tuple[ArtifactFile, ...],
    *,
    chunk_count: int,
    embed_model: str | None,
    dim: int | None,
    schema_version: int = SCHEMA_VERSION,
) -> str:
    """Identity of the artifact content, independent of when or where it was built.

    ``created_at`` and ``index_version`` are intentionally absent: they are
    publication metadata, not content.
    """
    payload = {
        "schema_version": schema_version,
        "chunk_count": chunk_count,
        "embed_model": embed_model,
        "dim": dim,
        "files": [
            {"name": entry.name, "size": entry.size, "sha256": entry.sha256}
            for entry in sorted(files, key=lambda item: item.name)
        ],
    }
    return hashlib.sha256(_canonical_bytes(payload)).hexdigest()


def validate_version_slug(version: str) -> str:
    """Reject anything that could escape ``rag-index/{version}/``."""
    if not _VERSION_SLUG.match(version):
        raise ArtifactError(
            f"invalid index version {version!r}: use 1-64 characters from "
            "[A-Za-z0-9._-], starting with an alphanumeric"
        )
    if version in {".", ".."}:
        raise ArtifactError(f"invalid index version {version!r}")
    return version


def _require_int(value: Any, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ArtifactError(f"{field} must be an integer")
    return value


def _require_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ArtifactError(f"{field} must be a non-empty string")
    return value


def count_chunks(path: Path) -> int:
    """Number of non-empty lines in ``chunks.jsonl``."""
    total = 0
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                total += 1
    return total


def _read_meta(index_dir: Path) -> dict[str, Any]:
    meta_path = index_dir / META_NAME
    if not meta_path.is_file():
        raise ArtifactError(f"missing {META_NAME} in {index_dir}")
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"{META_NAME} is unreadable: {exc}") from exc
    if not isinstance(raw, dict):
        raise ArtifactError(f"{META_NAME} must contain a JSON object")
    return raw


def _scan_index_files(index_dir: Path) -> list[Path]:
    """Regular files present in the artifact directory, contract-checked."""
    if not index_dir.is_dir():
        raise ArtifactError(f"index directory does not exist: {index_dir}")
    found: list[Path] = []
    for entry in sorted(index_dir.iterdir(), key=lambda item: item.name):
        if entry.is_dir():
            # The engine stages rebuilds in sibling directories; they are not
            # part of the artifact and are never published.
            continue
        if entry.name not in ALLOWED_FILES:
            raise ArtifactError(
                f"unexpected file in artifact: {entry.name!r}"
            )
        found.append(entry)
    return found


def _embedding_shape(
    meta: dict[str, Any], *, has_vectors: bool
) -> tuple[str | None, int | None]:
    model = meta.get("embed_model")
    dim = meta.get("dim")
    if has_vectors:
        if not isinstance(model, str) or not model:
            raise ArtifactError(
                f"{EMBEDDINGS_NAME} is present but meta.json has no embed_model"
            )
        if not isinstance(dim, int) or isinstance(dim, bool) or dim <= 0:
            raise ArtifactError(
                f"{EMBEDDINGS_NAME} is present but meta.json has no valid dim"
            )
        return model, dim
    if model is not None or dim is not None:
        raise ArtifactError(
            "meta.json declares embeddings but embeddings.npy is missing"
        )
    return None, None


def build_manifest(
    index_dir: Path,
    *,
    index_version: str | None = None,
    created_at: str | None = None,
) -> ArtifactManifest:
    """Describe the artifact currently on disk and validate it on the way out.

    Fails closed: a missing file, a ``meta.json`` that disagrees with
    ``chunks.jsonl``, an embedding file without its shape metadata or an
    unexpected extra file all raise :class:`ArtifactError`.
    """
    index_dir = Path(index_dir)
    if not index_dir.is_dir():
        raise ArtifactError(f"index directory does not exist: {index_dir}")
    meta = _read_meta(index_dir)
    present = {entry.name for entry in _scan_index_files(index_dir)}
    for required in REQUIRED_FILES:
        if required not in present:
            raise ArtifactError(f"missing {required} in {index_dir}")

    chunk_count = count_chunks(index_dir / CHUNKS_NAME)
    if chunk_count <= 0:
        raise ArtifactError(f"{CHUNKS_NAME} contains no chunks")

    declared = meta.get("chunks")
    if declared is None:
        raise ArtifactError(f"{META_NAME} has no chunk count")
    if _require_int(declared, "meta.chunks") != chunk_count:
        raise ArtifactError(
            f"meta.json declares {declared} chunks but {CHUNKS_NAME} has "
            f"{chunk_count}"
        )

    embed_model, dim = _embedding_shape(meta, has_vectors=EMBEDDINGS_NAME in present)

    names = [*REQUIRED_FILES]
    if EMBEDDINGS_NAME in present:
        names.append(EMBEDDINGS_NAME)
    files = tuple(
        ArtifactFile(
            name=name,
            size=(index_dir / name).stat().st_size,
            sha256=sha256_file(index_dir / name),
        )
        for name in sorted(names)
    )

    content_sha256 = compute_content_sha256(
        files, chunk_count=chunk_count, embed_model=embed_model, dim=dim
    )
    version = validate_version_slug(
        index_version or f"auto-{chunk_count}-{content_sha256[:12]}"
    )

    manifest = ArtifactManifest(
        schema_version=SCHEMA_VERSION,
        index_version=version,
        created_at=created_at or utc_now(),
        chunk_count=chunk_count,
        embed_model=embed_model,
        dim=dim,
        files=files,
        content_sha256=content_sha256,
    )
    validate_manifest(manifest)
    return manifest


def validate_manifest(manifest: ArtifactManifest) -> None:
    """Check internal consistency and that the recorded identity is correct."""
    if manifest.schema_version != SCHEMA_VERSION:
        raise ArtifactError(
            f"unsupported schema_version {manifest.schema_version}; "
            f"this reader understands {SCHEMA_VERSION}"
        )
    validate_version_slug(manifest.index_version)
    if manifest.chunk_count <= 0:
        raise ArtifactError("chunk_count must be greater than zero")

    names = [entry.name for entry in manifest.files]
    if len(names) != len(set(names)):
        raise ArtifactError("manifest lists the same file twice")
    for required in REQUIRED_FILES:
        if required not in names:
            raise ArtifactError(f"manifest is missing required file {required!r}")
    unexpected = set(names) - set(REQUIRED_FILES) - set(OPTIONAL_FILES)
    if unexpected:
        raise ArtifactError(f"manifest lists unexpected files: {sorted(unexpected)}")
    for entry in manifest.files:
        if entry.size <= 0:
            raise ArtifactError(f"{entry.name} must not be empty")
        if not _HEX64.match(entry.sha256):
            raise ArtifactError(f"{entry.name} has an invalid sha256 digest")

    if (EMBEDDINGS_NAME in names) != (manifest.embed_model is not None):
        raise ArtifactError("manifest embedding file and embed_model disagree")
    if (EMBEDDINGS_NAME in names) != (manifest.dim is not None):
        raise ArtifactError("manifest embedding file and dim disagree")

    expected = compute_content_sha256(
        manifest.files,
        chunk_count=manifest.chunk_count,
        embed_model=manifest.embed_model,
        dim=manifest.dim,
        schema_version=manifest.schema_version,
    )
    if expected != manifest.content_sha256:
        raise ArtifactError(
            "content_sha256 does not match the manifest content "
            f"(recorded {manifest.content_sha256}, recomputed {expected})"
        )


def manifest_from_dict(raw: dict[str, Any]) -> ArtifactManifest:
    """Rebuild a manifest from parsed JSON, rejecting anything malformed."""
    files_raw = raw.get("files")
    if not isinstance(files_raw, list):
        raise ArtifactError("manifest.files must be a list")
    files: list[ArtifactFile] = []
    for entry in files_raw:
        if not isinstance(entry, dict):
            raise ArtifactError("manifest.files entries must be objects")
        files.append(
            ArtifactFile(
                name=_require_str(entry.get("name"), "file.name"),
                size=_require_int(entry.get("size"), "file.size"),
                sha256=_require_str(entry.get("sha256"), "file.sha256"),
            )
        )

    embed_model = raw.get("embed_model")
    if embed_model is not None and not isinstance(embed_model, str):
        raise ArtifactError("manifest.embed_model must be a string or null")
    dim = raw.get("dim")
    if dim is not None:
        dim = _require_int(dim, "manifest.dim")

    manifest = ArtifactManifest(
        schema_version=_require_int(raw.get("schema_version"), "manifest.schema_version"),
        index_version=_require_str(raw.get("index_version"), "manifest.index_version"),
        created_at=_require_str(raw.get("created_at"), "manifest.created_at"),
        chunk_count=_require_int(raw.get("chunk_count"), "manifest.chunk_count"),
        embed_model=embed_model,
        dim=dim,
        files=tuple(files),
        content_sha256=_require_str(raw.get("content_sha256"), "manifest.content_sha256"),
    )
    validate_manifest(manifest)
    return manifest


def read_manifest(path: Path) -> ArtifactManifest:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ArtifactError(f"manifest not found: {path}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"manifest is unreadable: {exc}") from exc
    if not isinstance(raw, dict):
        raise ArtifactError("manifest must contain a JSON object")
    return manifest_from_dict(raw)


def write_manifest(manifest: ArtifactManifest, path: Path) -> None:
    """Write the manifest as stable, human-readable JSON with a final newline."""
    payload = json.dumps(manifest.to_dict(), indent=2, ensure_ascii=False)
    Path(path).write_text(payload + "\n", encoding="utf-8")


def validate_package(package_dir: Path) -> ArtifactManifest:
    """Verify that a directory is a complete, unaltered package.

    Existence is never enough: every file must be declared, present, sized as
    declared and hash as declared, the chunk count must agree with both
    ``meta.json`` and ``chunks.jsonl``, and the recorded identity must
    recompute. Any deviation raises :class:`ArtifactError`.
    """
    package_dir = Path(package_dir)
    manifest = read_manifest(package_dir / MANIFEST_NAME)

    for entry in manifest.files:
        path = package_dir / entry.name
        if not path.is_file():
            raise ArtifactError(f"package is missing {entry.name}")
        if path.stat().st_size != entry.size:
            raise ArtifactError(
                f"{entry.name} size mismatch: expected {entry.size}, "
                f"found {path.stat().st_size}"
            )
        actual = sha256_file(path)
        if actual != entry.sha256:
            raise ArtifactError(
                f"{entry.name} content changed: expected {entry.sha256}, found {actual}"
            )

    declared = {entry.name for entry in manifest.files}
    for item in sorted(package_dir.iterdir(), key=lambda candidate: candidate.name):
        if item.is_dir():
            raise ArtifactError(f"unexpected directory in package: {item.name!r}")
        if item.name not in ALLOWED_FILES:
            raise ArtifactError(f"unexpected file in package: {item.name!r}")
        if item.name != MANIFEST_NAME and item.name not in declared:
            raise ArtifactError(f"undeclared file in package: {item.name!r}")

    meta = _read_meta(package_dir)
    row_count = count_chunks(package_dir / CHUNKS_NAME)
    if row_count != manifest.chunk_count:
        raise ArtifactError(
            f"package declares {manifest.chunk_count} chunks but "
            f"{CHUNKS_NAME} has {row_count}"
        )
    if _require_int(meta.get("chunks"), "meta.chunks") != manifest.chunk_count:
        raise ArtifactError("meta.json chunk count disagrees with the manifest")
    model, dim = _embedding_shape(
        meta, has_vectors=EMBEDDINGS_NAME in declared
    )
    if model != manifest.embed_model or dim != manifest.dim:
        raise ArtifactError("meta.json embedding shape disagrees with the manifest")

    return manifest
