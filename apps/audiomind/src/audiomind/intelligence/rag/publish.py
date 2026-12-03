"""Prepare and validate a versioned RAG index package — locally.

E1 stops at the local package: ``rag-index/{version}/`` plus the
``rag-index/current.json`` pointer. Remote transport is E2 and is deliberately
absent here.

This module imports no storage client and reads no credential: a local publish
must work on a machine that has no R2 access at all. The transport boundary is
the ``publish`` method on :class:`LocalPublisher`; a future ``R2Publisher`` can
implement the same shape by copying the already-validated package bytes, which
means preparation and validation never learn where the bytes end up.

The source index is read-only throughout: files are copied into a staging
directory, the staged copy is validated, and only then is it moved into place.
A failed publish leaves no version directory and no ``current.json``.
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from audiomind.intelligence.rag.manifest import (
    MANIFEST_NAME,
    ArtifactError,
    ArtifactManifest,
    build_manifest,
    read_manifest,
    sha256_file,
    utc_now,
    validate_package,
    write_manifest,
)

#: Name of the keyspace every artifact lives under.
ARTIFACT_ROOT = "rag-index"
CURRENT_NAME = "current.json"
_CURRENT_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class ArtifactPackage:
    """A validated artifact plus the exact bytes that must travel with it."""

    manifest: ArtifactManifest
    files: dict[str, bytes]


@dataclass(frozen=True)
class PublishResult:
    index_version: str
    content_sha256: str
    package_dir: Path
    current_path: Path
    file_count: int
    reused: bool


@dataclass(frozen=True)
class VerificationResult:
    manifest: ArtifactManifest
    package_dir: Path
    current: dict[str, Any] | None


def build_package(
    index_dir: Path,
    *,
    index_version: str | None = None,
    created_at: str | None = None,
) -> ArtifactPackage:
    """Hash the on-disk artifact and load the bytes it describes.

    The bytes are re-hashed after reading: a file that changes between the
    manifest pass and the copy is reported instead of being published under an
    identity it no longer matches.
    """
    manifest = build_manifest(
        index_dir, index_version=index_version, created_at=created_at
    )
    files: dict[str, bytes] = {}
    for entry in manifest.files:
        path = Path(index_dir) / entry.name
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ArtifactError(f"could not read {entry.name}: {exc}") from exc
        if len(data) != entry.size or sha256_file(path) != entry.sha256:
            raise ArtifactError(f"{entry.name} changed while the package was built")
        files[entry.name] = data
    return ArtifactPackage(manifest=manifest, files=files)


def _atomic_write(path: Path, data: bytes) -> None:
    """Write a small file so readers only ever see the old or the new bytes."""
    temporary = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex}")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _current_payload(manifest: ArtifactManifest, *, activated_at: str) -> dict[str, Any]:
    return {
        "schema_version": _CURRENT_SCHEMA_VERSION,
        "keyspace": ARTIFACT_ROOT,
        "index_version": manifest.index_version,
        "content_sha256": manifest.content_sha256,
        "chunk_count": manifest.chunk_count,
        "embed_model": manifest.embed_model,
        "dim": manifest.dim,
        # Relative to the directory that holds this pointer, so a reader never
        # has to guess how many leading segments to strip.
        "package": manifest.index_version,
        "activated_at": activated_at,
    }


class LocalPublisher:
    """Publish a validated package into a local directory tree.

    ``root`` is an output directory, never the source index. The layout written
    is exactly what a remote publisher would mirror:

        root/rag-index/{version}/chunks.jsonl | meta.json | [embeddings.npy] | MANIFEST.json
        root/rag-index/current.json
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @property
    def artifact_root(self) -> Path:
        return self.root / ARTIFACT_ROOT

    @property
    def current_path(self) -> Path:
        return self.artifact_root / CURRENT_NAME

    def publish(self, package: ArtifactPackage, *, force: bool = False) -> PublishResult:
        manifest = package.manifest
        self.artifact_root.mkdir(parents=True, exist_ok=True)
        target = self.artifact_root / manifest.index_version

        if target.exists():
            if not target.is_dir():
                raise ArtifactError(f"{target} exists and is not a directory")
            try:
                existing = validate_package(target)
            except ArtifactError as exc:
                if not force:
                    raise ArtifactError(
                        f"{manifest.index_version} already exists and is not a valid "
                        f"package ({exc}); pass force=True to replace it"
                    ) from exc
                existing = None
            if existing is not None:
                if existing.content_sha256 == manifest.content_sha256:
                    self._write_current(manifest)
                    return PublishResult(
                        index_version=manifest.index_version,
                        content_sha256=manifest.content_sha256,
                        package_dir=target,
                        current_path=self.current_path,
                        file_count=len(manifest.files),
                        reused=True,
                    )
                if not force:
                    raise ArtifactError(
                        f"{manifest.index_version} is already published with a "
                        "different content hash; choose another version or force=True"
                    )
            shutil.rmtree(target)

        staging = self.artifact_root / f".staging-{uuid.uuid4().hex}"
        staging.mkdir(parents=False, exist_ok=False)
        try:
            for entry in manifest.files:
                (staging / entry.name).write_bytes(package.files[entry.name])
            write_manifest(manifest, staging / MANIFEST_NAME)
            validate_package(staging)
            os.replace(staging, target)
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

        self._write_current(manifest)
        return PublishResult(
            index_version=manifest.index_version,
            content_sha256=manifest.content_sha256,
            package_dir=target,
            current_path=self.current_path,
            file_count=len(manifest.files),
            reused=False,
        )

    def _write_current(self, manifest: ArtifactManifest) -> None:
        payload = _current_payload(manifest, activated_at=utc_now())
        _atomic_write(
            self.current_path,
            (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        )


def _load_current(root: Path) -> dict[str, Any]:
    path = Path(root) / CURRENT_NAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ArtifactError(f"no {CURRENT_NAME} under {root}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"{CURRENT_NAME} is unreadable: {exc}") from exc
    if not isinstance(raw, dict):
        raise ArtifactError(f"{CURRENT_NAME} must contain a JSON object")
    if raw.get("schema_version") != _CURRENT_SCHEMA_VERSION:
        raise ArtifactError(
            f"unsupported {CURRENT_NAME} schema_version {raw.get('schema_version')!r}"
        )
    return raw


def verify_package(path: Path) -> VerificationResult:
    """Verify either a single version directory or an ``rag-index`` root.

    For a root, the pointer is followed and cross-checked against the package it
    names, so a stale or hand-edited ``current.json`` is an error rather than a
    silent downgrade.
    """
    path = Path(path)
    if (path / MANIFEST_NAME).is_file():
        return VerificationResult(
            manifest=validate_package(path), package_dir=path, current=None
        )

    current = _load_current(path)
    relative = Path(str(current.get("package", "")))
    if relative.is_absolute() or ".." in relative.parts:
        raise ArtifactError(f"current.json points outside the artifact root: {relative}")
    package_dir = path / relative
    manifest = validate_package(package_dir)
    if current.get("index_version") != manifest.index_version:
        raise ArtifactError(
            "current.json index_version disagrees with the package it points to"
        )
    if current.get("content_sha256") != manifest.content_sha256:
        raise ArtifactError(
            "current.json content_sha256 disagrees with the package it points to"
        )
    return VerificationResult(manifest=manifest, package_dir=package_dir, current=current)


def read_current(root: Path) -> dict[str, Any] | None:
    """Best-effort read of the pointer, for reporting after a publish."""
    try:
        return _load_current(Path(root) / ARTIFACT_ROOT)
    except ArtifactError:
        return None


__all__ = [
    "ARTIFACT_ROOT",
    "CURRENT_NAME",
    "ArtifactPackage",
    "LocalPublisher",
    "PublishResult",
    "VerificationResult",
    "build_package",
    "read_current",
    "read_manifest",
    "verify_package",
]
