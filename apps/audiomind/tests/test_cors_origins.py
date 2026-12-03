"""CORS origin allowlist (R1.22 U6, Bloque 2 U0).

The browser origins the backend accepts are the production Studio domains,
local development, and exactly two shapes of preview of OUR Vercel project in
OUR team:

* deployment: ``https://wave-ia-studio-<9 lower-case alphanumerics>-waveiamusic-3974.vercel.app``
* branch alias: ``https://wave-ia-studio-git-<branch>-waveiamusic-3974.vercel.app``

Any other ``*.vercel.app`` site (anyone can deploy one) must be refused.
"""

from __future__ import annotations

import re
import sys

sys.path.insert(0, "src")

import pytest
from fastapi.testclient import TestClient

from audiomind.config import VERCEL_PROJECT_NAME, VERCEL_TEAM_SLUG, settings
from audiomind.main import app

client = TestClient(app)


def _allowed(origin: str) -> bool:
    response = client.options(
        "/health",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    return response.headers.get("access-control-allow-origin") == origin


def test_the_team_and_project_are_ours() -> None:
    assert VERCEL_TEAM_SLUG == "waveiamusic-3974"
    assert VERCEL_PROJECT_NAME == "wave-ia-studio"


@pytest.mark.parametrize(
    "origin",
    [
        "https://www.brikmusic.online",
        "https://brikmusic.online",
        "https://wave-ia-studio.vercel.app",
        "https://wave-ia-studio-adfuidc3g-waveiamusic-3974.vercel.app",
        "https://wave-ia-studio-git-develop-waveiamusic-3974.vercel.app",
        "https://wave-ia-studio-git-feature-x-waveiamusic-3974.vercel.app",
    ],
)
def test_production_and_our_previews_are_allowed(origin: str) -> None:
    assert _allowed(origin)


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.vercel.app",
        "https://attacker-project-abc123-attacker-team.vercel.app",
        # Deployment shape: the hash is exactly 9 characters and has no hyphen,
        # so another team whose slug ends in our slug cannot pass.
        "https://wave-ia-studio-abc-evil-waveiamusic-3974.vercel.app",
        "https://wave-ia-studio-adfuidc3g-x-waveiamusic-3974.vercel.app",
        "https://wave-ia-studio-adfuidc3-waveiamusic-3974.vercel.app",
        "https://wave-ia-studio-adfuidc3gg-waveiamusic-3974.vercel.app",
        "https://wave-ia-studio-ADFUIDC3G-waveiamusic-3974.vercel.app",
        "https://wave-ia-studio-adfuidc3g-other-team.vercel.app",
        "https://other-project-adfuidc3g-waveiamusic-3974.vercel.app",
        "https://wave-ia-studio-adfuidc3g-waveiamusic-3974.vercel.app.evil.com",
        "http://wave-ia-studio-adfuidc3g-waveiamusic-3974.vercel.app",
        "https://wave-ia-studio-git--waveiamusic-3974.vercel.app",
        "https://wave-ia-studio.vercel.app.evil.com",
    ],
)
def test_other_vercel_sites_are_refused(origin: str) -> None:
    assert not _allowed(origin)


def test_the_regex_has_exactly_the_two_preview_shapes() -> None:
    pattern = re.compile(settings.cors_origin_regex)
    assert pattern.fullmatch("https://wave-ia-studio-adfuidc3g-waveiamusic-3974.vercel.app")
    assert pattern.fullmatch("https://wave-ia-studio-git-develop-waveiamusic-3974.vercel.app")
    assert not pattern.fullmatch("https://wave-ia-studio.vercel.app")  # exact list, not regex
