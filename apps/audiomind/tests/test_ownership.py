"""Unit tests for the shared resource ownership contract."""

from __future__ import annotations

import sys

sys.path.insert(0, "src")

import pytest
from fastapi import HTTPException

from audiomind.api.auth import UserContext
from audiomind.api.ownership import require_owner


def test_owner_is_authorized() -> None:
    require_owner("user-a", UserContext(user_id="user-a", token="tok-a"), "Missing")


def test_foreign_owner_is_hidden_with_404() -> None:
    with pytest.raises(HTTPException) as raised:
        require_owner(
            "user-a", UserContext(user_id="user-b", token="tok-b"), "Missing"
        )

    assert raised.value.status_code == 404
    assert raised.value.detail == "Missing"


def test_anonymous_demo_resource_is_available_to_anonymous_caller() -> None:
    require_owner(None, None, "Missing", is_demo=True)


def test_legacy_unowned_resource_is_hidden_from_anonymous_caller() -> None:
    """owner_id=None without is_demo is a pre-ownership row, not a demo."""
    with pytest.raises(HTTPException) as raised:
        require_owner(None, None, "Missing")

    assert raised.value.status_code == 404
    assert raised.value.detail == "Missing"


def test_authenticated_user_cannot_claim_a_demo_resource() -> None:
    with pytest.raises(HTTPException) as raised:
        require_owner(
            None, UserContext(user_id="user-a", token="tok-a"), "Missing", is_demo=True
        )

    assert raised.value.status_code == 404


def test_songstarter_dev_fallback_can_be_opted_into_explicitly() -> None:
    require_owner(
        None,
        UserContext(user_id="dev-user", token=None),
        "Missing",
        allow_dev_fallback=True,
    )


def test_dev_fallback_is_not_anonymous_outside_songstarter_contract() -> None:
    with pytest.raises(HTTPException) as raised:
        require_owner(None, UserContext(user_id="dev-user", token=None), "Missing")

    assert raised.value.status_code == 404


def test_authenticated_user_cannot_claim_anonymous_resource() -> None:
    with pytest.raises(HTTPException) as raised:
        require_owner(None, UserContext(user_id="user-a", token="tok-a"), "Missing")

    assert raised.value.status_code == 404
    assert raised.value.detail == "Missing"
