"""Static guard: every ``{session_id}`` / ``{job_id}`` route checks ownership.

``session_id`` and ``job_id`` are identifiers, not credentials. A new route
that addresses one without going through the shared ownership helpers in
``api/ownership.py`` fails here, before it can ship.

A route is guarded when its dependency tree contains
``require_session_owner`` (session routes) or a ``JobOwnerGuard`` (job
routes), or when its endpoint calls a shared helper itself (the few routes
whose 404 detail or dev fallback predate the dependency).
"""

from __future__ import annotations

import inspect
from typing import Any

from fastapi.dependencies.models import Dependant

from audiomind.api.ownership import JobOwnerGuard, require_session_owner
from audiomind.main import app

#: Shared helpers an endpoint may call directly instead of declaring the
#: dependency. They all end in ``require_owner``.
_INLINE_HELPERS = (
    "get_owned_session(",
    "_get_owned_session(",
    "_require_session_owner(",
    "require_owner(",
)


def _calls(dependant: Dependant) -> list[object]:
    found: list[object] = []
    for dep in dependant.dependencies:
        found.append(dep.call)
        found += _calls(dep)
    return found


def _walk(routes: list[Any]) -> list[Any]:
    """Every effective HTTP route, including those inside included routers."""
    found: list[Any] = []
    for route in routes:
        if hasattr(route, "effective_candidates"):
            found += _walk(list(route.effective_candidates()))
        elif hasattr(route, "dependant") and hasattr(route, "path"):
            found.append(route)
    return found


def _routes(param: str) -> list[Any]:
    return [r for r in _walk(list(app.routes)) if param in r.path]


def _calls_inline_helper(route: Any) -> bool:
    source = inspect.getsource(route.endpoint)
    return any(helper in source for helper in _INLINE_HELPERS)


def test_every_session_route_is_guarded() -> None:
    routes = _routes("{session_id}")
    assert len(routes) >= 25, "expected the session routes to be discovered"
    unguarded = [
        f"{sorted(r.methods)} {r.path}"
        for r in routes
        if require_session_owner not in _calls(r.dependant)
        and not _calls_inline_helper(r)
    ]
    assert unguarded == []


def test_every_job_route_is_guarded() -> None:
    routes = _routes("{job_id}")
    assert len(routes) >= 5, "expected the job routes to be discovered"
    unguarded = [
        f"{sorted(r.methods)} {r.path}"
        for r in routes
        if not any(isinstance(call, JobOwnerGuard) for call in _calls(r.dependant))
    ]
    assert unguarded == []

