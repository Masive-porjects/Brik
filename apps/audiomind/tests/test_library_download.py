"""Library master download through the backend (album-flow-and-download-gating S2).

"el usuario administrador permitirá descargar en todo lado, pero el usuario
normal no podrá descargar nada". The library used to sign its master URL in
the browser, so only the UI hid the button. The backend now signs it, after
the admin gate (``tests/test_role_gating.py``) and only for the caller's own
storage path.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.api import library
from audiomind.api.auth import UserContext, get_user_context
from audiomind.main import app

client = TestClient(app)

USER = "user-a"
ROUTE = "/api/library/masters/download"

pytestmark = pytest.mark.usefixtures("as_admin")


class _Bucket:
    def __init__(self, calls: list[tuple[str, str, int, dict[str, Any]]], name: str) -> None:
        self._calls = calls
        self._name = name

    def create_signed_url(self, path: str, expires_in: int, options: dict[str, Any]) -> dict[str, str]:
        self._calls.append((self._name, path, expires_in, options))
        return {"signedURL": f"https://sb.example/{self._name}/{path}?token=t"}


class _Storage:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int, dict[str, Any]]] = []

    def from_(self, name: str) -> _Bucket:
        return _Bucket(self.calls, name)


class _Client:
    def __init__(self) -> None:
        self.storage = _Storage()


@pytest.fixture
def signer(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Client]:
    fake = _Client()
    monkeypatch.setattr(library, "_service_client", lambda: fake)
    app.dependency_overrides[get_user_context] = lambda: UserContext(user_id=USER, token="tok")
    yield fake
    app.dependency_overrides.pop(get_user_context, None)


def _get(path: str, filename: str = "Mi canción.wav") -> Any:
    return client.get(ROUTE, params={"path": path, "filename": filename})


def test_an_admin_gets_a_download_url_of_their_own_master(signer: _Client) -> None:
    resp = _get(f"{USER}/track-1/master_1.wav")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["url"].startswith("https://sb.example/audio-masters/")
    assert body["expires_in"] == library.DOWNLOAD_TTL_SECONDS
    assert signer.storage.calls == [
        ("audio-masters", f"{USER}/track-1/master_1.wav", library.DOWNLOAD_TTL_SECONDS,
         {"download": "Mi canción.wav"}),
    ]


def test_a_master_kept_in_the_originals_bucket_is_signed_there(signer: _Client) -> None:
    resp = _get(f"audio-originals:{USER}/track-1/master_1.wav")

    assert resp.status_code == 200, resp.text
    assert [(c[0], c[1]) for c in signer.storage.calls] == [
        ("audio-originals", f"{USER}/track-1/master_1.wav"),
    ]


@pytest.mark.parametrize(
    "path",
    [
        "user-b/track-1/master_1.wav",
        "audio-originals:user-b/track-1/master_1.wav",
        f"{USER}/../user-b/master_1.wav",
        f"{USER}",
        f"/{USER}/track-1/master_1.wav",
        # storage3 decodes percent-escapes and collapses ".." after this check.
        f"{USER}/%2e%2e/user-b/track-1/master_1.wav",
        f"{USER}/a%2F..%2F..%2Fuser-b%2Fm.wav",
        f"audio-originals:{USER}/%2E%2E/user-b/m.wav",
        f"{USER}/t\\..\\..\\user-b\\m.wav",
        f"{USER}/t/m.wav?x=1",
        f"{USER}/t/m.wav#frag",
    ],
)
def test_a_path_outside_the_callers_folder_is_404_and_never_signed(
    path: str, signer: _Client
) -> None:
    resp = _get(path)

    assert resp.status_code == 404, resp.text
    assert signer.storage.calls == []
