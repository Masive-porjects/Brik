"""Cloudflare R2 object storage (S3-compatible).

R2 is the durable home of generated audio. The container disk is
ephemeral: a WAV written to ``outputs/`` disappears on redeploy,
and a mix that "finished" then 404s for the user. R2 keeps the bytes.

Design rules
------------
* **No credential defaults.** Every value comes from the environment
  (``config.Settings``). A credential in source is a leaked credential, and a
  silent default means an unconfigured deployment still appears to work.
* **Fail loud, not silent.** If the operator asked for R2 and the upload
  fails, that is an error -- NOT a quiet fall back to a local temp file that
  the next restart will delete. A "successful" mix whose file is already
  doomed is the worst possible outcome.
* **Lazy client.** The boto3 client is built on first use so importing this
  module never requires credentials (tests import it freely).
"""

from __future__ import annotations

import hashlib
import logging
import threading
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from audiomind.config import PRODUCTION_R2_BUCKET, settings

logger = logging.getLogger(__name__)

_client_lock = threading.Lock()
_client: Any = None


class StorageError(RuntimeError):
    """Raised when an object store operation cannot be completed.

    Its message names the object only through :func:`redact_key`: these
    messages reach logs and, historically, client error details.
    """


def redact_key(key: str | None) -> str:
    """A log-safe stand-in for an object key: truncated and hashed.

    Object keys are unguessable on purpose (R1.22k), so they are secrets: a
    key that reaches a log line or a response is enough to address the audio
    in a public bucket. INFO/WARNING/ERROR logs carry this form; the same key
    always maps to the same token, so log lines stay correlatable. The full
    key is only ever logged at DEBUG.
    """
    if not key:
        return "<no key>"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    leaf = key.rsplit("/", 1)[-1]
    suffix = leaf.rsplit(".", 1)[-1] if "." in leaf else ""
    return f"key#{digest}" + (f"(.{suffix})" if suffix else "")


class DeleteOutcome(StrEnum):
    """What a :func:`delete_file` call actually established.

    ``FAILED`` is not a synonym for "the object was already gone": it means the
    provider never confirmed the delete, so the object may still exist.
    """

    DELETED = "deleted"
    ABSENT = "absent"
    FAILED = "failed"


class ObjectPresence(StrEnum):
    """What an :func:`exists` call actually established.

    ``UNKNOWN`` is deliberately distinct from ``ABSENT``: a timeout, a dropped
    connection, a permission error or a 5xx says nothing about the object.
    """

    PRESENT = "present"
    ABSENT = "absent"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class DeleteResult:
    """Outcome of :func:`delete_file`, with the provider reason when it failed.

    ``error`` is ``None`` unless the call failed; it keeps the exception type
    and the provider's error code so a caller can decide whether to retry
    instead of parsing a log line.
    """

    outcome: DeleteOutcome
    key: str
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ExistsResult:
    """Outcome of :func:`exists`, with the provider reason when it is unknown."""

    presence: ObjectPresence
    key: str
    error: str | None = None


# Error codes that mean "this object does not exist". A HEAD response carries no
# body, so S3 reports ``404`` there instead of ``NoSuchKey``; R2 reports
# ``NoSuchKey``/``NotFound`` depending on the operation. A missing *bucket* is
# infrastructure, not absence, and is excluded below.
_ABSENT_OBJECT_CODES = frozenset({"404", "NoSuchKey", "NoSuchObject", "NotFound"})
_NOT_ABSENT_CODES = frozenset({"NoSuchBucket", "NoSuchBucketPolicy"})


def _is_confirmed_absent(exc: BaseException) -> bool:
    """Whether ``exc`` proves the *object* is gone, not merely that a call failed.

    Duck-typed on purpose: importing botocore here would drag the SDK into
    import time, which the lazy-client rule in the module docstring forbids and
    which the test harness relies on.
    """
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return False
    error = response.get("Error")
    if not isinstance(error, dict):
        return False
    code = error.get("Code")
    if isinstance(code, str) and code in _NOT_ABSENT_CODES:
        return False
    if isinstance(code, str) and code in _ABSENT_OBJECT_CODES:
        return True
    metadata = response.get("ResponseMetadata")
    status = metadata.get("HTTPStatusCode") if isinstance(metadata, dict) else None
    return status == 404


def get_s3_client() -> Any:
    """Build (once) and return the boto3 S3 client pointed at R2.

    Raises ``StorageError`` when R2 is not fully configured: callers must
    decide explicitly whether to degrade, they must not do it by accident.
    """
    global _client
    if _client is not None:
        return _client

    if not settings.r2_is_configured:
        missing = [
            name
            for name, value in (
                ("r2_endpoint", settings.r2_endpoint),
                ("r2_access_key_id", settings.r2_access_key_id),
                ("r2_secret_access_key", settings.r2_secret_access_key),
                ("r2_bucket", settings.r2_bucket),
            )
            if not value
        ]
        raise StorageError(
            f"Cloudflare R2 is not configured; missing: {', '.join(missing)}. "
            "Set AUDIOMIND_R2_ENDPOINT, AUDIOMIND_R2_ACCESS_KEY_ID, "
            "AUDIOMIND_R2_SECRET_ACCESS_KEY and AUDIOMIND_R2_BUCKET."
        )

    with _client_lock:
        if _client is None:
            try:
                import boto3
                from botocore.config import Config
            except ImportError as exc:  # pragma: no cover - dependency guard
                raise StorageError(
                    "boto3 is required for R2 storage. Install it with "
                    "`pip install boto3`."
                ) from exc

            # R2 needs path-style addressing against the account endpoint and
            # no SigV4 chunked upload quirks; retries cover transient 5xx.
            _client = boto3.client(
                "s3",
                endpoint_url=settings.r2_endpoint,
                aws_access_key_id=settings.r2_access_key_id,
                aws_secret_access_key=settings.r2_secret_access_key,
                region_name="auto",
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    retries={"max_attempts": 3, "mode": "standard"},
                ),
            )
            logger.info("R2 client ready for bucket %s", settings.r2_bucket)
    return _client


def reset_client() -> None:
    """Drop the cached client. Used by tests that change settings."""
    global _client
    with _client_lock:
        _client = None


def build_key(prefix: str, *parts: str) -> str:
    """Compose a stable, collision-free object key.

    The session/job id keeps two runs of the same track apart, so a re-mix
    overwrites only its own output instead of the previously served WAV.
    """
    segments = [str(part).strip("/") for part in (prefix, *parts) if part]
    return "/".join(segment for segment in segments if segment)


def refuse_production_writes() -> None:
    """Fail closed when a non-production backend targets the production bucket.

    Reads stay allowed; uploads, presigned PUTs and deletes call this first.
    """
    environment = (settings.environment or "").strip().lower()
    if settings.r2_bucket == PRODUCTION_R2_BUCKET and environment != "production":
        raise StorageError(
            f"Refusing to write to the production bucket {PRODUCTION_R2_BUCKET!r} from "
            f"environment {settings.environment or '<unset>'!r}. Point AUDIOMIND_R2_BUCKET "
            "at a non-production bucket (e.g. brikmaster-develop); only the production "
            "Worker sets AUDIOMIND_ENVIRONMENT=production."
        )


def upload_file(
    local_path: str,
    key: str,
    content_type: str = "audio/wav",
) -> str:
    """Upload a local file to R2 and return its key.

    The upload is verified with ``head_object`` instead of trusting the
    response: a silently-truncated audio file that the client then tries to
    stream is a far worse failure than an explicit error at write time.
    """
    refuse_production_writes()
    client = get_s3_client()
    try:
        client.upload_file(
            local_path,
            settings.r2_bucket,
            key,
            ExtraArgs={"ContentType": content_type},
        )
        head = client.head_object(Bucket=settings.r2_bucket, Key=key)
    except Exception as exc:
        logger.debug("R2 upload of %s failed for key %s: %s", redact_key(key), key, exc)
        raise StorageError(
            f"R2 upload failed for {redact_key(key)}: {type(exc).__name__}"
        ) from exc

    size = int(head.get("ContentLength", 0))
    if size <= 0:
        raise StorageError(f"R2 stored an empty object for {redact_key(key)}")
    logger.debug("R2 upload of %s is key %s", redact_key(key), key)
    logger.info("Uploaded %s to R2 (%d bytes)", redact_key(key), size)
    return key


#: Upper bound for every read URL handed to a client (R1.22k). Session audio
#: is never served through a permanent public URL; a presigned URL that leaks
#: stops working within this window.
MAX_PRESIGNED_READ_SECONDS = 15 * 60


def presigned_url(
    key: str,
    expires_in: int = MAX_PRESIGNED_READ_SECONDS,
    attachment_name: str | None = None,
) -> str:
    """Time-limited download URL. Works with a fully private bucket.

    ``expires_in`` is clamped to :data:`MAX_PRESIGNED_READ_SECONDS`: no caller
    can mint a longer-lived read URL. With ``attachment_name`` the storage
    answers ``Content-Disposition: attachment`` under that name, so a browser
    saves the file: the ``download`` attribute of a link is ignored for a
    cross-origin URL. The name is the caller's own (never user input).
    """
    expires_in = max(1, min(int(expires_in), MAX_PRESIGNED_READ_SECONDS))
    params = {"Bucket": settings.r2_bucket, "Key": key}
    if attachment_name:
        params["ResponseContentDisposition"] = f'attachment; filename="{attachment_name}"'
    client = get_s3_client()
    try:
        url: str = client.generate_presigned_url(
            "get_object",
            Params=params,
            ExpiresIn=expires_in,
        )
        return url
    except Exception as exc:
        logger.debug("Presign of %s failed for key %s: %s", redact_key(key), key, exc)
        raise StorageError(f"Could not presign {redact_key(key)}: {type(exc).__name__}") from exc


def presigned_put_url(
    key: str,
    content_type: str = "audio/wav",
    expires_in: int = 900,
) -> str:
    """Time-limited upload (PUT) URL for a browser direct-to-R2 upload.

    This is the write twin of :func:`presigned_url`. The Studio browser sends
    the audio bytes straight to R2 with an HTTP PUT instead of routing a
    60 MB WAV through the FastAPI container, which on Railway Free (512 MB)
    is what pushed the OOM killer into the mastering path. The key is chosen
    by the caller (deterministic, e.g. ``projects/{id}/originals/{asset}.wav``)
    so the follow-up "register asset" call can name the same object without
    the server ever seeing the bytes.

    ``ContentType`` is part of the signature, so the browser must PUT with the
    exact same header it was presigned for or R2 rejects the request.
    """
    refuse_production_writes()
    client = get_s3_client()
    try:
        url: str = client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": settings.r2_bucket,
                "Key": key,
                "ContentType": content_type,
            },
            ExpiresIn=expires_in,
        )
        return url
    except Exception as exc:
        logger.debug("Presign PUT of %s failed for key %s: %s", redact_key(key), key, exc)
        raise StorageError(
            f"Could not presign PUT for {redact_key(key)}: {type(exc).__name__}"
        ) from exc


def download_to(key: str, local_path: str) -> str:
    """Fetch an object from R2 to a local path and return it."""
    client = get_s3_client()
    try:
        client.download_file(settings.r2_bucket, key, local_path)
    except Exception as exc:
        logger.debug("R2 download of %s failed for key %s: %s", redact_key(key), key, exc)
        raise StorageError(
            f"R2 download failed for {redact_key(key)}: {type(exc).__name__}"
        ) from exc
    return local_path


def delete_file(key: str) -> DeleteResult:
    """Delete an object and report exactly what the provider established.

    S3 and R2 answer ``DELETE`` with 204 whether or not the key existed, so a
    successful call means "the object is no longer served", not "it was there".
    ``ABSENT`` is therefore only returned when the provider itself answers
    with a not-found error, which most providers do not do for ``DELETE``.

    This function never raises and never turns a failure into a success: an
    unconfigured client, a permission error, a timeout or a 5xx all come back as
    ``FAILED`` with ``error`` populated, because the object may still exist.
    """
    try:
        refuse_production_writes()
        client = get_s3_client()
        client.delete_object(Bucket=settings.r2_bucket, Key=key)
    except Exception as exc:
        if _is_confirmed_absent(exc):
            logger.info("R2 delete of %r: provider reports it absent", redact_key(key))
            return DeleteResult(DeleteOutcome.ABSENT, key)
        logger.warning(
            "R2 delete failed for %r: %s: %s", redact_key(key), type(exc).__name__, exc
        )
        return DeleteResult(
            DeleteOutcome.FAILED, key, f"{type(exc).__name__}: {exc}"
        )
    logger.info("Deleted %r from R2", redact_key(key))
    return DeleteResult(DeleteOutcome.DELETED, key)


class ObjectNotFoundError(StorageError):
    """The provider itself answered that the object does not exist."""


def put_bytes(
    key: str,
    data: bytes,
    content_type: str = "application/octet-stream",
) -> str:
    """Write ``data`` to ``key`` and return the key, verified like :func:`upload_file`.

    For small server-side objects (a manifest, an already-loaded WAV) that do
    not need a local file. Guarded by :func:`refuse_production_writes`.
    """
    refuse_production_writes()
    client = get_s3_client()
    try:
        client.put_object(
            Bucket=settings.r2_bucket, Key=key, Body=data, ContentType=content_type
        )
        head = client.head_object(Bucket=settings.r2_bucket, Key=key)
    except Exception as exc:
        logger.debug("R2 put of %s failed for key %s: %s", redact_key(key), key, exc)
        raise StorageError(
            f"R2 put failed for {redact_key(key)}: {type(exc).__name__}"
        ) from exc
    if int(head.get("ContentLength", -1)) != len(data):
        raise StorageError(f"R2 stored a short object for {redact_key(key)}")
    return key


def read_bytes(key: str) -> bytes:
    """The whole object at ``key``. Read-only.

    Raises :class:`ObjectNotFoundError` only when the provider confirms the
    object is absent, and :class:`StorageError` for every other failure, so a
    caller never mistakes an outage for "this object does not exist".
    """
    try:
        client = get_s3_client()
        response = client.get_object(Bucket=settings.r2_bucket, Key=key)
        body = response["Body"]
        data = body.read()
    except StorageError:
        raise
    except Exception as exc:
        if _is_confirmed_absent(exc):
            raise ObjectNotFoundError(f"R2 object {redact_key(key)} does not exist") from exc
        logger.debug("R2 read of %s failed for key %s: %s", redact_key(key), key, exc)
        raise StorageError(
            f"R2 read failed for {redact_key(key)}: {type(exc).__name__}"
        ) from exc
    return bytes(data)


def copy_object(source_key: str, dest_key: str) -> str:
    """Server-side copy inside the bucket; returns ``dest_key``.

    The bytes never pass through the container. Guarded by
    :func:`refuse_production_writes` and verified with ``head_object``.
    """
    refuse_production_writes()
    client = get_s3_client()
    try:
        client.copy_object(
            Bucket=settings.r2_bucket,
            Key=dest_key,
            CopySource={"Bucket": settings.r2_bucket, "Key": source_key},
        )
        head = client.head_object(Bucket=settings.r2_bucket, Key=dest_key)
    except Exception as exc:
        logger.debug(
            "R2 copy %s -> %s failed: %s", redact_key(source_key), redact_key(dest_key), exc
        )
        raise StorageError(
            f"R2 copy to {redact_key(dest_key)} failed: {type(exc).__name__}"
        ) from exc
    if int(head.get("ContentLength", 0)) <= 0:
        raise StorageError(f"R2 copy produced an empty object for {redact_key(dest_key)}")
    return dest_key


def list_keys(prefix: str = "", *, page_size: int = 1000) -> list[str]:
    """Every object key under ``prefix``, across all pages.

    Raises :class:`StorageError` on ANY failure -- an unconfigured client, a
    permission error, a timeout, a malformed page. A partial listing must never
    pass for a complete one: retention would classify the objects it never
    saw as nonexistent. Read-only.
    """
    try:
        client = get_s3_client()
        keys: list[str] = []
        kwargs: dict[str, Any] = {
            "Bucket": settings.r2_bucket,
            "Prefix": prefix,
            "MaxKeys": page_size,
        }
        while True:
            page = client.list_objects_v2(**kwargs)
            if not isinstance(page, dict):
                raise StorageError("R2 listing returned a malformed page")
            for item in page.get("Contents") or []:
                key = item.get("Key") if isinstance(item, dict) else None
                if not isinstance(key, str) or not key:
                    raise StorageError("R2 listing returned an entry without a key")
                keys.append(key)
            if not page.get("IsTruncated"):
                return keys
            token = page.get("NextContinuationToken")
            if not isinstance(token, str) or not token:
                raise StorageError("R2 listing is truncated without a continuation token")
            kwargs["ContinuationToken"] = token
    except StorageError:
        raise
    except Exception as exc:
        logger.debug("R2 listing failed: %s", exc)
        raise StorageError(f"R2 listing failed: {type(exc).__name__}") from exc


def exists(key: str) -> ExistsResult:
    """Check whether an object exists, distinguishing "absent" from "unknown".

    Only a not-found answer from the provider yields ``ABSENT``. A timeout, a
    dropped connection, a permission error, a 5xx, an unconfigured client or any
    unexpected exception yields ``UNKNOWN`` with ``error`` populated: turning
    those into ``ABSENT`` is what makes a garbage collector delete live audio.
    """
    try:
        client = get_s3_client()
        client.head_object(Bucket=settings.r2_bucket, Key=key)
    except Exception as exc:
        if _is_confirmed_absent(exc):
            return ExistsResult(ObjectPresence.ABSENT, key)
        logger.warning(
            "R2 existence check failed for %r: %s: %s", redact_key(key), type(exc).__name__, exc
        )
        return ExistsResult(
            ObjectPresence.UNKNOWN, key, f"{type(exc).__name__}: {exc}"
        )
    return ExistsResult(ObjectPresence.PRESENT, key)
