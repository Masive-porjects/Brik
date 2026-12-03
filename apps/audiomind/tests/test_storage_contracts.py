"""Contract tests for ``services/storage.py::delete_file`` and ``::exists``.

The tri-state results are the precondition for any storage janitor. A collector
that cannot tell "the provider confirmed the object is gone" from "the provider
never answered" deletes live audio, so each case below pins the exact state and
proves that a failure never degrades into a success.

Hermetic by construction: every case drives a fake client over the real
``storage`` module. No test reads credentials, opens a socket or touches R2.
"""

import sys
from typing import Any

sys.path.insert(0, "src")

import pytest
from botocore.exceptions import (
    ClientError,
    ConnectionClosedError,
    EndpointConnectionError,
    ReadTimeoutError,
)

from audiomind.config import settings
from audiomind.services import storage
from audiomind.services.storage import (
    DeleteOutcome,
    DeleteResult,
    ExistsResult,
    ObjectPresence,
)

_KEY = "sessions/abc/master.wav"
_BUCKET = "contract-test-bucket"
_ENDPOINT = "https://r2.invalid"


def _provider_error(code: str, status: int) -> ClientError:
    """A botocore ``ClientError`` shaped exactly like the provider's payload."""
    return ClientError(
        {
            "Error": {"Code": code, "Message": f"stubbed {code}"},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "HeadObject",
    )


class _FakeClient:
    """Records the call it received and raises the exception the test selected."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error
        self.deleted: list[tuple[str, str]] = []
        self.headed: list[tuple[str, str]] = []

    def delete_object(self, **kwargs: str) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        self.deleted.append((kwargs["Bucket"], kwargs["Key"]))
        return {}

    def head_object(self, **kwargs: str) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        self.headed.append((kwargs["Bucket"], kwargs["Key"]))
        return {"ContentLength": 1}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> _FakeClient:
    """Replace the real boto3 client and pin the bucket name for assertions."""
    fake = _FakeClient()
    monkeypatch.setattr(storage, "get_s3_client", lambda: fake)
    monkeypatch.setattr(settings, "r2_bucket", _BUCKET)
    return fake


def _failing_client(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> _FakeClient:
    fake = _FakeClient(error)
    monkeypatch.setattr(storage, "get_s3_client", lambda: fake)
    monkeypatch.setattr(settings, "r2_bucket", _BUCKET)
    return fake


def _unconfigured_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make client construction fail the way an unconfigured deployment does."""

    def _raise() -> _FakeClient:
        raise storage.StorageError("Cloudflare R2 is not configured; missing: r2_bucket")

    monkeypatch.setattr(storage, "get_s3_client", _raise)


# ───────────────────────── delete_file: DELETED ────────────────────────────


def test_delete_confirmed_by_provider_is_deleted(client: _FakeClient) -> None:
    result = storage.delete_file(_KEY)

    assert isinstance(result, DeleteResult)
    assert result.outcome is DeleteOutcome.DELETED
    assert result.key == _KEY
    assert result.error is None
    assert client.deleted == [(_BUCKET, _KEY)]


# ───────────────────────── delete_file: ABSENT ─────────────────────────────


def test_delete_of_absent_object_when_provider_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only a provider not-found answer means ABSENT -- not a bare success.

    S3 and R2 return 204 for a missing key, so this branch is for providers that
    actually distinguish it. The distinction matters: a janitor that reads a
    plain success as "it existed and is gone" double-counts its work.
    """
    error = _provider_error("NoSuchKey", 404)
    _failing_client(monkeypatch, error)

    result = storage.delete_file(_KEY)

    assert result.outcome is DeleteOutcome.ABSENT
    assert result.error is None


# ───────────────────────── delete_file: FAILED ─────────────────────────────


def test_delete_timeout_is_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    _failing_client(monkeypatch, ReadTimeoutError(endpoint_url=_ENDPOINT))

    result = storage.delete_file(_KEY)

    assert result.outcome is DeleteOutcome.FAILED
    assert result.error is not None
    assert "ReadTimeoutError" in result.error


@pytest.mark.parametrize(
    "error",
    [
        EndpointConnectionError(endpoint_url=_ENDPOINT),
        ConnectionClosedError(endpoint_url=_ENDPOINT),
    ],
    ids=["endpoint-unreachable", "connection-closed"],
)
def test_delete_connection_error_is_failed(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    _failing_client(monkeypatch, error)

    result = storage.delete_file(_KEY)

    assert result.outcome is DeleteOutcome.FAILED
    assert result.error is not None
    assert type(error).__name__ in result.error


def test_delete_permission_error_is_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _failing_client(monkeypatch, _provider_error("AccessDenied", 403))

    result = storage.delete_file(_KEY)

    assert result.outcome is DeleteOutcome.FAILED
    assert result.error is not None
    assert "AccessDenied" in result.error


def test_delete_unexpected_provider_error_is_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _failing_client(monkeypatch, RuntimeError("provider returned nonsense"))

    result = storage.delete_file(_KEY)

    assert result.outcome is DeleteOutcome.FAILED
    assert result.error is not None
    assert "RuntimeError" in result.error


def test_delete_without_configured_client_is_failed_and_does_not_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A configuration error is a failed delete, not an exception to the caller."""
    _unconfigured_client(monkeypatch)

    result = storage.delete_file(_KEY)

    assert result.outcome is DeleteOutcome.FAILED
    assert result.error is not None
    assert "StorageError" in result.error


# ──────────────────────────── exists: PRESENT ──────────────────────────────


def test_exists_present_object_is_present(client: _FakeClient) -> None:
    result = storage.exists(_KEY)

    assert isinstance(result, ExistsResult)
    assert result.presence is ObjectPresence.PRESENT
    assert result.key == _KEY
    assert result.error is None
    assert client.headed == [(_BUCKET, _KEY)]


# ───────────────────────────── exists: ABSENT ─────────────────────────────


def test_exists_with_no_such_key_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _failing_client(monkeypatch, _provider_error("NoSuchKey", 404))

    result = storage.exists(_KEY)

    assert result.presence is ObjectPresence.ABSENT
    assert result.error is None


def test_exists_head_404_without_body_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A HEAD response carries no body, so S3 reports the bare code ``404``."""
    _failing_client(monkeypatch, _provider_error("404", 404))

    result = storage.exists(_KEY)

    assert result.presence is ObjectPresence.ABSENT


def test_exists_with_missing_bucket_is_unknown_not_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing bucket is an infrastructure fault and never means "absent"."""
    _failing_client(monkeypatch, _provider_error("NoSuchBucket", 404))

    result = storage.exists(_KEY)

    assert result.presence is ObjectPresence.UNKNOWN
    assert result.error is not None
    assert "NoSuchBucket" in result.error


# ───────────────────────────── exists: UNKNOWN ────────────────────────────


def test_exists_timeout_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    _failing_client(monkeypatch, ReadTimeoutError(endpoint_url=_ENDPOINT))

    result = storage.exists(_KEY)

    assert result.presence is ObjectPresence.UNKNOWN
    assert result.error is not None
    assert "ReadTimeoutError" in result.error


@pytest.mark.parametrize(
    "error",
    [
        EndpointConnectionError(endpoint_url=_ENDPOINT),
        ConnectionClosedError(endpoint_url=_ENDPOINT),
    ],
    ids=["endpoint-unreachable", "connection-closed"],
)
def test_exists_connection_error_is_unknown(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    _failing_client(monkeypatch, error)

    result = storage.exists(_KEY)

    assert result.presence is ObjectPresence.UNKNOWN
    assert result.error is not None
    assert type(error).__name__ in result.error


def test_exists_permission_error_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _failing_client(monkeypatch, _provider_error("AccessDenied", 403))

    result = storage.exists(_KEY)

    assert result.presence is ObjectPresence.UNKNOWN
    assert result.error is not None
    assert "AccessDenied" in result.error


@pytest.mark.parametrize(
    ("code", "status"),
    [("ServiceUnavailable", 503), ("InternalError", 500)],
    ids=["503-service-unavailable", "500-internal-error"],
)
def test_exists_server_error_is_unknown(
    monkeypatch: pytest.MonkeyPatch, code: str, status: int
) -> None:
    _failing_client(monkeypatch, _provider_error(code, status))

    result = storage.exists(_KEY)

    assert result.presence is ObjectPresence.UNKNOWN
    assert result.error is not None
    assert code in result.error


def test_exists_unexpected_exception_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _failing_client(monkeypatch, RuntimeError("provider returned nonsense"))

    result = storage.exists(_KEY)

    assert result.presence is ObjectPresence.UNKNOWN
    assert result.error is not None
    assert "RuntimeError" in result.error


def test_exists_without_configured_client_is_unknown_not_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _unconfigured_client(monkeypatch)

    result = storage.exists(_KEY)

    assert result.presence is ObjectPresence.UNKNOWN
    assert result.error is not None
    assert "StorageError" in result.error
