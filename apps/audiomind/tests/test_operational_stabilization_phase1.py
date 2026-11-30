"""Production-only API documentation policy.

The two contracts below pin the ``main.py`` docs gate: API documentation is
served in every non-production environment and withheld in ``production``.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import audiomind.main as main_mod
from audiomind.main import app


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ("production", (None, None, None)),
        ("development", ("/docs", "/redoc", "/openapi.json")),
        ("test", ("/docs", "/redoc", "/openapi.json")),
    ],
)
def test_api_docs_are_disabled_only_in_production(
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    expected: tuple[str | None, str | None, str | None],
) -> None:
    monkeypatch.setattr(main_mod.settings, "environment", environment)

    assert main_mod._api_docs_urls() == expected


def test_app_registers_docs_policy_at_startup() -> None:
    assert (app.docs_url, app.redoc_url, app.openapi_url) == main_mod._api_docs_urls()
    assert TestClient(app).get("/health").status_code == 200
