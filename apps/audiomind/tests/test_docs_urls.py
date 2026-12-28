"""The interactive API docs are off in production and on everywhere else."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from audiomind.config import docs_urls

DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


@pytest.mark.parametrize(
    ("environment", "status"), [("production", 404), ("develop", 200), ("development", 200)]
)
def test_docs_are_public_only_outside_production(environment: str, status: int) -> None:
    client = TestClient(FastAPI(**docs_urls(environment)))
    assert [client.get(path).status_code for path in DOCS_PATHS] == [status] * 3
