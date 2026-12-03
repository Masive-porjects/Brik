"""Opaque owner scope in R2 keys (Bloque 2 U2, review #2 finding 8).

The first key segment used to be the owner's Supabase user id in clear, so a
shared presigned link told its recipient the sharer's account id. It is now an
HMAC-SHA256 of the owner id under a server secret, truncated: stable for the
same owner (keys stay grouped per user for retention), meaningless outside the
server. Keys already written keep working because readers use the stored key.
"""

from __future__ import annotations

import hashlib
import hmac
import sys
import uuid

sys.path.insert(0, "src")

import pytest

from audiomind.config import settings
from audiomind.services import object_keys, storage

OWNER = "8b0d9c1e-1f2a-4b3c-9d4e-5f6a7b8c9d0e"
SECRET = "s" * 48


@pytest.fixture
def secret(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(settings, "object_key_secret", SECRET)
    return SECRET


def _r2_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    for field, value in {
        "r2_endpoint": "https://acct.r2.cloudflarestorage.com",
        "r2_access_key_id": "id",
        "r2_secret_access_key": "secret",
        "r2_bucket": "bucket",
    }.items():
        monkeypatch.setattr(settings, field, value)


def test_scope_is_the_truncated_hmac_of_the_owner(secret) -> None:
    key = object_keys.session_object_key("sid", OWNER, False, "masters", "a.wav")
    expected = hmac.new(secret.encode(), OWNER.encode(), hashlib.sha256).hexdigest()[:32]
    assert key.split("/")[0] == expected
    assert OWNER not in key


def test_scope_is_stable_per_owner_and_distinct_across_owners(secret) -> None:
    a1 = object_keys.owner_scope(OWNER)
    a2 = object_keys.owner_scope(OWNER)
    b = object_keys.owner_scope(str(uuid.uuid4()))
    assert a1 == a2 != b


def test_scope_depends_on_the_secret(monkeypatch) -> None:
    monkeypatch.setattr(settings, "object_key_secret", "a" * 40)
    first = object_keys.owner_scope(OWNER)
    monkeypatch.setattr(settings, "object_key_secret", "b" * 40)
    assert object_keys.owner_scope(OWNER) != first


def test_demo_and_legacy_scopes_are_unchanged(secret) -> None:
    assert object_keys.session_object_key("sid", None, True, "mixes", "m.wav").startswith("demo/sid/")
    assert object_keys.session_object_key("sid", None, False, "mixes", "m.wav").startswith(
        "legacy/sid/"
    )


@pytest.mark.parametrize("value", ["", "too-short"])
def test_a_real_deployment_without_a_secret_refuses_to_build_keys(monkeypatch, value) -> None:
    """Fail closed: never fall back to the owner id in clear."""
    _r2_configured(monkeypatch)
    monkeypatch.setattr(settings, "object_key_secret", value)
    with pytest.raises(storage.StorageError):
        object_keys.session_object_key("sid", OWNER, False, "masters", "a.wav")


def test_a_real_deployment_with_a_secret_builds_opaque_keys(monkeypatch, secret) -> None:
    _r2_configured(monkeypatch)
    key = object_keys.session_object_key("sid", OWNER, False, "masters", "a.wav")
    assert OWNER not in key


def test_without_r2_a_dev_secret_is_used(monkeypatch) -> None:
    monkeypatch.setattr(settings, "object_key_secret", "")
    for field in ("r2_endpoint", "r2_access_key_id", "r2_secret_access_key", "r2_bucket"):
        monkeypatch.setattr(settings, field, "")
    key = object_keys.session_object_key("sid", OWNER, False, "masters", "a.wav")
    assert OWNER not in key
