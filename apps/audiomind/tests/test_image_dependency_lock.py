"""The image must install the dependency versions the tests ran against.

The 2026-12-04 develop deploy built the image with ``pip install -e .``, which
resolves ``pyproject.toml``'s open ranges against PyPI on build day. It pulled
fastapi 0.165.1 with opentelemetry-api 1.46.0, a pair whose native telemetry
raises ``TypeError: get_logger() takes 1 positional argument`` on every
request, so ``/health`` and every other route answered 500. ``uv.lock`` pins
fastapi 0.141.1 (what pytest, ruff and mypy check), and the image never read it.

These tests read the Dockerfile as text: dependencies come from the frozen lock
and the project itself is installed without letting pip resolve anything else.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
DOCKERFILE = BACKEND_DIR / "Dockerfile"
LOCKFILE = BACKEND_DIR / "uv.lock"


def _dockerfile() -> str:
    if not DOCKERFILE.exists():  # pragma: no cover - ships with the repo
        pytest.skip(f"Dockerfile not found at {DOCKERFILE}")
    # Drop comments, then join continuation lines so one RUN reads as one command.
    lines = DOCKERFILE.read_text(encoding="utf-8").splitlines()
    code = "\n".join(line for line in lines if not line.lstrip().startswith("#"))
    return re.sub(r"\\\s*\n", " ", code)


def _pip_installs(text: str) -> list[str]:
    return re.findall(r"pip install[^&\n]*", text)


def test_the_lockfile_ships_with_the_backend() -> None:
    assert LOCKFILE.exists(), "uv.lock is missing: the image has nothing to pin to"


def test_the_image_copies_the_lockfile() -> None:
    assert re.search(r"^COPY [^\n]*\buv\.lock\b", _dockerfile(), re.MULTILINE), (
        "the Dockerfile never copies uv.lock into the build"
    )


def test_dependencies_come_from_the_frozen_lock() -> None:
    text = _dockerfile()
    assert re.search(r"uv (export|sync)[^\n]*--frozen", text), (
        "dependencies must be installed from uv.lock with --frozen, not resolved on build day"
    )


def test_no_pip_install_resolves_versions_on_its_own() -> None:
    """Every pip install either reads the exported lock, pins ==, or skips deps."""
    for command in _pip_installs(_dockerfile()):
        if " -r " in command or "--no-deps" in command:
            continue
        packages = [
            token
            for token in command.split()[2:]
            if not token.startswith("-")
        ]
        unpinned = [p for p in packages if "==" not in p]
        assert not unpinned, f"`{command.strip()}` resolves {unpinned} against PyPI on build day"
