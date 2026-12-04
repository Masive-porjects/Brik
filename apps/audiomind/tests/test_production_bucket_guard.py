"""A non-production backend never writes to the production R2 bucket (Bloque 3A U1).

The local ``.env`` once pointed at ``brikmaster-outputs``, the production
bucket, so a developer machine could write into production. Writes (upload,
presigned PUT, delete) now fail closed unless ``AUDIOMIND_ENVIRONMENT`` is
``production``; reads stay allowed. The production Worker must declare the
environment, or production itself would refuse its own writes.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from audiomind.config import PRODUCTION_R2_BUCKET, settings
from audiomind.services import storage
from audiomind.services.storage import DeleteOutcome, StorageError

ORCHESTRATOR = Path(__file__).resolve().parents[2] / "orchestrator"
KEY = "0123456789abcdef0123456789abcdef/sid/uuid/masters/m.wav"


class _RecordingS3:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def upload_file(self, *_a: Any, **_k: Any) -> None:
        self.calls.append("upload")

    def head_object(self, **_k: Any) -> dict[str, int]:
        return {"ContentLength": 10}

    def generate_presigned_url(self, *_a: Any, **_k: Any) -> str:
        self.calls.append("presign")
        return "https://r2.test/put"

    def delete_object(self, **_k: Any) -> None:
        self.calls.append("delete")


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> _RecordingS3:
    fake = _RecordingS3()
    for field, value in (
        ("r2_endpoint", "https://acct.example"),
        ("r2_access_key_id", "id"),
        ("r2_secret_access_key", "secret"),
    ):
        monkeypatch.setattr(settings, field, value)
    monkeypatch.setattr(storage, "get_s3_client", lambda: fake)
    return fake


def _writes(tmp_path: Path) -> list[Any]:
    source = tmp_path / "m.wav"
    source.write_bytes(b"0123456789")
    return [
        lambda: storage.upload_file(str(source), KEY),
        lambda: storage.presigned_put_url(KEY),
    ]


@pytest.mark.parametrize("environment", ["development", "develop", "test", ""])
def test_non_production_refuses_writes_to_the_production_bucket(
    monkeypatch: pytest.MonkeyPatch, s3: _RecordingS3, tmp_path: Path, environment: str
) -> None:
    monkeypatch.setattr(settings, "r2_bucket", PRODUCTION_R2_BUCKET)
    monkeypatch.setattr(settings, "environment", environment)

    for write in _writes(tmp_path):
        with pytest.raises(StorageError, match="production bucket"):
            write()
    deleted = storage.delete_file(KEY)

    assert deleted.outcome is DeleteOutcome.FAILED
    assert "production bucket" in (deleted.error or "")
    assert s3.calls == []


def test_production_still_writes_to_its_bucket(
    monkeypatch: pytest.MonkeyPatch, s3: _RecordingS3, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "r2_bucket", PRODUCTION_R2_BUCKET)
    monkeypatch.setattr(settings, "environment", "production")

    for write in _writes(tmp_path):
        write()
    assert storage.delete_file(KEY).outcome is DeleteOutcome.DELETED
    assert s3.calls == ["upload", "presign", "delete"]


def test_development_writes_to_the_develop_bucket(
    monkeypatch: pytest.MonkeyPatch, s3: _RecordingS3, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "r2_bucket", "brikmaster-develop")
    monkeypatch.setattr(settings, "environment", "development")

    for write in _writes(tmp_path):
        write()
    assert s3.calls == ["upload", "presign"]


def test_reads_of_the_production_bucket_stay_allowed(
    monkeypatch: pytest.MonkeyPatch, s3: _RecordingS3
) -> None:
    monkeypatch.setattr(settings, "r2_bucket", PRODUCTION_R2_BUCKET)
    monkeypatch.setattr(settings, "environment", "development")

    assert storage.presigned_url(KEY) == "https://r2.test/put"


def test_environment_defaults_to_development() -> None:
    assert type(settings).model_fields["environment"].default == "development"


def _jsonc(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)
    return json.loads(text)


def test_the_production_worker_declares_production_and_develop_declares_develop() -> None:
    config = _jsonc(ORCHESTRATOR / "wrangler.jsonc")

    assert config["vars"]["AUDIOMIND_ENVIRONMENT"] == "production"
    assert config["env"]["develop"]["vars"]["AUDIOMIND_ENVIRONMENT"] == "develop"


def test_the_container_forwards_the_environment() -> None:
    source = (ORCHESTRATOR / "src" / "container.ts").read_text(encoding="utf-8")
    forwarded = source.split("FORWARDED_ENV_KEYS", 1)[1].split("] as const", 1)[0]

    assert '"AUDIOMIND_ENVIRONMENT"' in forwarded
