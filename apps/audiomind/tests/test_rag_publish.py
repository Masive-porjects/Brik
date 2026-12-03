"""Publisher tests for the local RAG artifact package (E1).

No R2, no boto3, no credentials: the publisher's whole job here is to prepare,
validate and place a package in a directory tree that mirrors the future
remote layout.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from audiomind.intelligence.rag import manifest as manifest_mod
from audiomind.intelligence.rag import publish as publish_mod
from audiomind.intelligence.rag.__main__ import main
from audiomind.intelligence.rag.chunk import Chunk
from audiomind.intelligence.rag.index import RagIndex
from audiomind.intelligence.rag.manifest import (
    MANIFEST_NAME,
    ArtifactError,
    sha256_file,
)
from audiomind.intelligence.rag.publish import (
    ARTIFACT_ROOT,
    CURRENT_NAME,
    LocalPublisher,
    build_package,
    read_current,
    verify_package,
)


def _write_index(root: Path, *, text: str | None = None, count: int = 2) -> Path:
    chunks = [
        Chunk(
            chunk_id=f"book#{i}",
            book_id="book",
            chapter="Cap. 1",
            page_start=i + 1,
            page_end=i + 2,
            pdf_start=i,
            pdf_end=i + 1,
            text=text or f"texto sintético {i}",
        )
        for i in range(count)
    ]
    RagIndex(chunks).save(root, None)
    return root


def _snapshot(root: Path) -> dict[str, str]:
    return {
        entry.name: sha256_file(entry)
        for entry in sorted(root.iterdir(), key=lambda item: item.name)
        if entry.is_file()
    }


class TestPublishLayout:
    def test_creates_versioned_layout_and_pointer(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        out = tmp_path / "dist"
        result = LocalPublisher(out).publish(
            build_package(index_dir, index_version="v1")
        )

        package_dir = out / ARTIFACT_ROOT / "v1"
        assert result.reused is False
        assert result.package_dir == package_dir
        assert (package_dir / "chunks.jsonl").is_file()
        assert (package_dir / "meta.json").is_file()
        assert (package_dir / MANIFEST_NAME).is_file()
        assert result.current_path == out / ARTIFACT_ROOT / CURRENT_NAME
        assert result.file_count == 2
        assert result.content_sha256 == build_package(index_dir).manifest.content_sha256

    def test_current_json_names_the_package(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        out = tmp_path / "dist"
        LocalPublisher(out).publish(build_package(index_dir, index_version="v1"))

        current = json.loads((out / ARTIFACT_ROOT / CURRENT_NAME).read_text("utf-8"))
        assert current["schema_version"] == 1
        assert current["keyspace"] == ARTIFACT_ROOT
        assert current["index_version"] == "v1"
        assert current["package"] == "v1"
        assert current["chunk_count"] == 2
        assert current["embed_model"] is None
        assert current["activated_at"]
        assert len(current["content_sha256"]) == 64

    def test_package_has_no_local_paths(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        out = tmp_path / "dist"
        LocalPublisher(out).publish(build_package(index_dir, index_version="v1"))
        payload = (out / ARTIFACT_ROOT / "v1" / MANIFEST_NAME).read_text("utf-8")
        assert str(tmp_path) not in payload
        assert "\\" not in payload

    def test_source_index_is_untouched(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index", count=3)
        before = _snapshot(index_dir)
        out = tmp_path / "dist"
        LocalPublisher(out).publish(build_package(index_dir, index_version="v1"))
        LocalPublisher(out).publish(build_package(index_dir, index_version="v2"))
        assert _snapshot(index_dir) == before
        assert MANIFEST_NAME not in before


class TestPublishRepeatability:
    def test_republishing_identical_content_is_reused(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        out = tmp_path / "dist"
        publisher = LocalPublisher(out)
        first = publisher.publish(build_package(index_dir, index_version="v1"))
        second = publisher.publish(build_package(index_dir, index_version="v1"))
        assert first.reused is False
        assert second.reused is True
        assert second.content_sha256 == first.content_sha256

    def test_same_version_with_different_content_is_refused(self, tmp_path: Path):
        out = tmp_path / "dist"
        publisher = LocalPublisher(out)
        publisher.publish(build_package(_write_index(tmp_path / "a"), index_version="v1"))
        with pytest.raises(ArtifactError, match="already published"):
            publisher.publish(
                build_package(_write_index(tmp_path / "b", text="otro"), index_version="v1")
            )

    def test_force_replaces_a_version(self, tmp_path: Path):
        out = tmp_path / "dist"
        publisher = LocalPublisher(out)
        publisher.publish(build_package(_write_index(tmp_path / "a"), index_version="v1"))
        replacement = build_package(
            _write_index(tmp_path / "b", text="otro"), index_version="v1"
        )
        result = publisher.publish(replacement, force=True)
        assert result.reused is False
        assert result.content_sha256 == replacement.manifest.content_sha256
        assert (
            verify_package(out / ARTIFACT_ROOT / "v1").manifest.content_sha256
            == replacement.manifest.content_sha256
        )

    def test_second_version_advances_the_pointer(self, tmp_path: Path):
        out = tmp_path / "dist"
        publisher = LocalPublisher(out)
        publisher.publish(build_package(_write_index(tmp_path / "a"), index_version="v1"))
        publisher.publish(build_package(_write_index(tmp_path / "b"), index_version="v2"))
        current = read_current(out)
        assert current is not None
        assert current["index_version"] == "v2"
        assert verify_package(out / ARTIFACT_ROOT).manifest.index_version == "v2"


class TestPublishFailure:
    def test_failed_validation_writes_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        index_dir = _write_index(tmp_path / "index")
        out = tmp_path / "dist"

        def boom(_: Path) -> None:
            raise ArtifactError("simulated validation failure")

        monkeypatch.setattr(publish_mod, "validate_package", boom)
        with pytest.raises(ArtifactError, match="simulated"):
            LocalPublisher(out).publish(build_package(index_dir, index_version="v1"))

        assert not (out / ARTIFACT_ROOT / "v1").exists()
        assert not (out / ARTIFACT_ROOT / CURRENT_NAME).exists()
        staging = [p for p in (out / ARTIFACT_ROOT).iterdir() if p.name.startswith(".staging-")]
        assert staging == []

    def test_missing_index_directory_is_an_explicit_error(self, tmp_path: Path):
        with pytest.raises(ArtifactError, match="does not exist"):
            build_package(tmp_path / "nope")

    def test_empty_index_is_refused(self, tmp_path: Path):
        index_dir = _write_index(tmp_path / "index")
        (index_dir / "chunks.jsonl").write_text("", encoding="utf-8")
        with pytest.raises(ArtifactError):
            build_package(index_dir)


class TestVerify:
    def test_verify_accepts_root_and_version_dir(self, tmp_path: Path):
        out = tmp_path / "dist"
        LocalPublisher(out).publish(
            build_package(_write_index(tmp_path / "index"), index_version="v1")
        )
        from_root = verify_package(out / ARTIFACT_ROOT)
        from_version = verify_package(out / ARTIFACT_ROOT / "v1")
        assert from_root.manifest.content_sha256 == from_version.manifest.content_sha256
        assert from_root.current is not None
        assert from_version.current is None

    def test_verify_rejects_stale_pointer(self, tmp_path: Path):
        out = tmp_path / "dist"
        LocalPublisher(out).publish(
            build_package(_write_index(tmp_path / "index"), index_version="v1")
        )
        pointer = out / ARTIFACT_ROOT / CURRENT_NAME
        current = json.loads(pointer.read_text("utf-8"))
        current["content_sha256"] = "0" * 64
        pointer.write_text(json.dumps(current), encoding="utf-8")
        with pytest.raises(ArtifactError, match="disagrees"):
            verify_package(out / ARTIFACT_ROOT)

    def test_verify_rejects_pointer_escape(self, tmp_path: Path):
        root = tmp_path / ARTIFACT_ROOT
        root.mkdir(parents=True)
        (root / CURRENT_NAME).write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "index_version": "v1",
                    "content_sha256": "0" * 64,
                    "package": "../../outside",
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(ArtifactError, match="outside the artifact root"):
            verify_package(root)

    def test_missing_pointer_is_explicit(self, tmp_path: Path):
        root = tmp_path / ARTIFACT_ROOT
        root.mkdir(parents=True)
        with pytest.raises(ArtifactError, match="no current.json"):
            verify_package(root)


class TestCommandLine:
    def test_publish_and_verify_commands(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        index_dir = _write_index(tmp_path / "index")
        out = tmp_path / "dist"
        main(
            [
                "publish",
                "--index-dir",
                str(index_dir),
                "--out",
                str(out),
                "--index-version",
                "v-cli",
            ]
        )
        published = capsys.readouterr().out
        assert "publicado: rag-index/v-cli" in published
        assert (out / ARTIFACT_ROOT / "v-cli" / MANIFEST_NAME).is_file()

        main(["verify", "--package", str(out / ARTIFACT_ROOT)])
        verified = capsys.readouterr().out
        assert "OK: v-cli" in verified
        assert "chunks: 2" in verified

    def test_dry_run_writes_nothing(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        index_dir = _write_index(tmp_path / "index")
        out = tmp_path / "dist"
        main(["publish", "--index-dir", str(index_dir), "--out", str(out), "--dry-run"])
        printed = capsys.readouterr().out
        assert '"content_sha256"' in printed
        assert "dry-run: nada escrito" in printed
        assert not out.exists()

    def test_cli_error_is_an_explicit_exit(self, tmp_path: Path):
        with pytest.raises(SystemExit) as excinfo:
            main(
                [
                    "publish",
                    "--index-dir",
                    str(tmp_path / "missing"),
                    "--out",
                    str(tmp_path / "dist"),
                ]
            )
        assert excinfo.value.code != 0


class TestNoRemoteDependency:
    def _imports(self, module: object) -> set[str]:
        source = Path(module.__file__).read_text(encoding="utf-8")  # type: ignore[attr-defined]
        tree = ast.parse(source)
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
        return names

    def test_publish_path_never_imports_storage(self):
        forbidden = (
            "boto3",
            "botocore",
            "supabase",
            "audiomind.services.storage",
            "audiomind.config",
        )
        for module in (publish_mod, manifest_mod):
            imports = self._imports(module)
            for prefix in forbidden:
                assert not any(
                    name == prefix or name.startswith(prefix + ".") for name in imports
                ), f"{module.__name__} must not import {prefix}"

    def test_local_publish_needs_no_r2_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        for name in (
            "AUDIOMIND_R2_ENDPOINT",
            "AUDIOMIND_R2_ACCESS_KEY_ID",
            "AUDIOMIND_R2_SECRET_ACCESS_KEY",
            "AUDIOMIND_R2_BUCKET",
        ):
            monkeypatch.delenv(name, raising=False)
        out = tmp_path / "dist"
        LocalPublisher(out).publish(
            build_package(_write_index(tmp_path / "index"), index_version="v1")
        )
        assert (out / ARTIFACT_ROOT / CURRENT_NAME).is_file()
