"""Blind A/B review page backend (Bloque 5C, B).

``GET /api/ab/{batch}`` lists the pairs of one batch with short-lived links
(15 min, the bucket's own policy), only for admins. The key that says which
side is which is never in the bucket, so the route cannot leak it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.api import ab_review
from audiomind.api.auth import UserContext, get_user_context
from audiomind.main import app
from audiomind.services import storage

client = TestClient(app)
MANIFEST = {"preset": "universal", "pairs": [{"pair": "01", "title": "Atlanta", "lufs": -14.0}]}


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    objects = {"ab/eq-5c/manifest.json": json.dumps(MANIFEST).encode()}

    def read_bytes(key: str) -> bytes:
        if key not in objects:
            raise storage.ObjectNotFoundError(key)
        return objects[key]

    monkeypatch.setattr(storage, "read_bytes", read_bytes)
    monkeypatch.setattr(storage, "presigned_url", lambda key, expires_in=900: f"https://r2/{key}?ttl={expires_in}")
    return objects


@pytest.fixture
def as_user():
    def use(admin: bool) -> None:
        app.dependency_overrides[get_user_context] = lambda: UserContext(user_id="u1", token="t")
        app.dependency_overrides[ab_review.caller_is_admin] = lambda: admin

    yield use
    app.dependency_overrides.pop(get_user_context, None)
    app.dependency_overrides.pop(ab_review.caller_is_admin, None)


def test_an_admin_gets_both_sides_with_short_links(bucket: Any, as_user: Any) -> None:
    as_user(True)

    response = client.get("/api/ab/eq-5c")

    assert response.status_code == 200
    body = response.json()
    assert body["expires_in"] == 900
    pair = body["pairs"][0]
    assert pair["pair"] == "01"
    assert pair["title"] == "Atlanta"
    assert pair["a_url"] == "https://r2/ab/eq-5c/01_A.flac?ttl=900"
    assert pair["b_url"] == "https://r2/ab/eq-5c/01_B.flac?ttl=900"
    # Nothing in the answer tells which side is the corrected EQ.
    text = response.text.lower()
    assert "corrected" not in text and "current" not in text


def test_a_5c_pair_without_sides_lists_a_and_b(bucket: Any, as_user: Any) -> None:
    as_user(True)

    pair = client.get("/api/ab/eq-5c").json()["pairs"][0]

    assert pair["sides"] == [
        {"side": "A", "url": "https://r2/ab/eq-5c/01_A.flac?ttl=900"},
        {"side": "B", "url": "https://r2/ab/eq-5c/01_B.flac?ttl=900"},
    ]


def test_a_bench_song_lists_every_side_it_has(bucket: Any, as_user: Any) -> None:
    """Bloque 6 Q0: original, Brik and Moi of one song, lettered at random."""
    bucket["ab/bench-q0/manifest.json"] = json.dumps({"kind": "bench", "pairs": [
        {"pair": "01", "title": "Vintage", "lufs": -15.2, "sides": ["A", "B", "C"]},
        {"pair": "02", "title": "cis", "lufs": -16.0, "sides": ["A", "B"]},
    ]}).encode()
    as_user(True)

    pairs = client.get("/api/ab/bench-q0").json()["pairs"]

    assert [s["side"] for s in pairs[0]["sides"]] == ["A", "B", "C"]
    assert pairs[0]["sides"][2]["url"] == "https://r2/ab/bench-q0/01_C.flac?ttl=900"
    assert [s["side"] for s in pairs[1]["sides"]] == ["A", "B"]


def test_a_side_outside_the_letters_is_never_signed(bucket: Any, as_user: Any) -> None:
    bucket["ab/odd/manifest.json"] = json.dumps({"pairs": [
        {"pair": "01", "title": "x", "sides": ["A", "../../secret", "b", "Z"]},
    ]}).encode()
    as_user(True)

    pair = client.get("/api/ab/odd").json()["pairs"][0]

    assert [s["side"] for s in pair["sides"]] == ["A"]
    assert "secret" not in json.dumps(pair)


def test_anyone_else_is_refused(bucket: Any, as_user: Any) -> None:
    as_user(False)

    assert client.get("/api/ab/eq-5c").status_code == 403


def test_a_guest_is_refused(bucket: Any) -> None:
    assert client.get("/api/ab/eq-5c").status_code == 401


@pytest.mark.parametrize("batch", ["nope", "..%2Fsecret", "UPPER"])
def test_an_unknown_or_odd_batch_is_not_found(bucket: Any, as_user: Any, batch: str) -> None:
    as_user(True)

    assert client.get(f"/api/ab/{batch}").status_code == 404


def test_is_admin_asks_supabase_with_the_callers_token(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class _Rpc:
        def __init__(self, data: Any) -> None:
            self.data = data

        def execute(self) -> Any:
            return self

    class _Client:
        def rpc(self, name: str) -> _Rpc:
            seen["rpc"] = name
            return _Rpc(True)

    def get_client(token: str | None = None) -> _Client:
        seen["token"] = token
        return _Client()

    monkeypatch.setattr(ab_review.supabase_client, "get_supabase_client", get_client)

    assert ab_review.caller_is_admin(UserContext(user_id="u1", token="tok")) is True
    assert seen == {"token": "tok", "rpc": "is_admin"}


def test_is_admin_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Broken:
        def rpc(self, name: str) -> Any:
            raise RuntimeError("down")

    monkeypatch.setattr(ab_review.supabase_client, "get_supabase_client", lambda token=None: _Broken())

    assert ab_review.caller_is_admin(UserContext(user_id="u1", token="tok")) is False
