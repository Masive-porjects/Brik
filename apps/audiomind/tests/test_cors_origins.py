"""CORS origin allowlist (R1.22l/U6).

The browser origins the backend accepts are the production Studio domains,
local development, and the Vercel previews of OUR project in OUR team. Any
other ``*.vercel.app`` site (anyone can deploy one) must be refused.
"""

from __future__ import annotations

import sys

sys.path.insert(0, "src")

import pytest
from fastapi.testclient import TestClient

from audiomind.config import VERCEL_PROJECT_NAME, VERCEL_TEAM_SLUG
from audiomind.main import app

client = TestClient(app)


def _allowed(origin: str) -> bool:
    response = client.options(
        "/health",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    return response.headers.get("access-control-allow-origin") == origin


@pytest.mark.parametrize(
    "origin",
    [
        "https://www.brikmusic.online",
        "https://brikmusic.online",
        f"https://{VERCEL_PROJECT_NAME}-a1b2c3d4e-{VERCEL_TEAM_SLUG}.vercel.app",
        f"https://{VERCEL_PROJECT_NAME}-git-feature-x-{VERCEL_TEAM_SLUG}.vercel.app",
    ],
)
def test_production_and_our_previews_are_allowed(origin: str) -> None:
    assert _allowed(origin)


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.vercel.app",
        "https://attacker-project-abc123-attacker-team.vercel.app",
        f"https://{VERCEL_PROJECT_NAME}-a1b2c3d4e-other-team.vercel.app",
        f"https://other-project-a1b2c3d4e-{VERCEL_TEAM_SLUG}.vercel.app",
        f"https://{VERCEL_PROJECT_NAME}-a1b2c3d4e-{VERCEL_TEAM_SLUG}.vercel.app.evil.com",
        f"http://{VERCEL_PROJECT_NAME}-a1b2c3d4e-{VERCEL_TEAM_SLUG}.vercel.app",
    ],
)
def test_other_vercel_sites_are_refused(origin: str) -> None:
    assert not _allowed(origin)
