"""The hosted-validation probes drive the authenticated project flow (Bloque 2 U7).

Runs the shared probe client against an in-process fake backend
(httpx.MockTransport): the probes must use ``POST /projects/{id}/jobs/master``
(never the removed ``POST /api/jobs/master``), send the token only in the
Authorization header, and refuse to start without BASE_URL / AUTH_TOKEN.
"""

from __future__ import annotations

import json
import pathlib
import sys

import httpx
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import project_flow  # noqa: E402

TOKEN = "tok-test"
BASE = "https://backend.test"


def _fake_backend(calls: list[tuple[str, str, str | None]]) -> httpx.MockTransport:
    state = {"polls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append((request.method, str(request.url), request.headers.get("authorization")))
        if request.url.host == "bucket.test":
            if request.method == "PUT":
                assert "authorization" not in request.headers, "no bearer to the bucket"
                return httpx.Response(200)
            return httpx.Response(200, content=b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 2000)
        if (request.method, path) == ("POST", "/api/projects"):
            return httpx.Response(201, json={"id": "p1"})
        if path == "/api/projects/p1/assets/presign":
            return httpx.Response(200, json={
                "asset_id": "a1", "project_id": "p1", "put_url": "https://bucket.test/put?sig=1",
                "content_type": "audio/wav", "expires_in": 900,
            })
        if path == "/api/projects/p1/jobs/master":
            assert json.loads(request.content) == {"asset_id": "a1"}
            return httpx.Response(202, json={"job_id": "j1", "project_id": "p1"})
        if path == "/api/jobs/master/j1":
            state["polls"] += 1
            status = "completed" if state["polls"] > 1 else "processing"
            return httpx.Response(200, json={"job_id": "j1", "status": status, "result": {}})
        if path == "/api/projects/p1/assets":
            return httpx.Response(200, json=[{"id": "a1", "kind": "original"}, {"id": "m1", "kind": "master"}])
        if path == "/api/projects/p1/assets/m1/download":
            return httpx.Response(200, json={"download_url": "https://bucket.test/get?sig=2"})
        return httpx.Response(404, json={"detail": "Not Found"})

    return httpx.MockTransport(handler)


def test_master_run_uses_the_project_job_route_with_bearer_auth(monkeypatch) -> None:
    calls: list[tuple[str, str, str | None]] = []
    client = httpx.Client(transport=_fake_backend(calls))
    monkeypatch.setattr(project_flow.time, "sleep", lambda _s: None)
    flow = project_flow.ProjectFlow(BASE, TOKEN, client=client)

    run = flow.run_master(b"RIFF....WAVE", "in.wav", project_name="probe")

    assert (run.project_id, run.job_id, run.master_asset_id) == ("p1", "j1", "m1")
    assert run.master_bytes > 0
    urls = [url for _m, url, _a in calls]
    assert f"{BASE}/api/projects/p1/jobs/master" in urls
    assert not any(url.endswith("/api/jobs/master") for url in urls), "removed route"
    api_calls = [(u, a) for _m, u, a in calls if u.startswith(BASE)]
    assert all(a == f"Bearer {TOKEN}" for _u, a in api_calls)
    assert not any(TOKEN in u for _m, u, _a in calls), "token never in a URL"


def test_a_job_poll_that_exposes_a_key_fails_the_probe(monkeypatch) -> None:
    calls: list[tuple[str, str, str | None]] = []
    backend = _fake_backend(calls)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/jobs/master/j1":
            return httpx.Response(200, json={"status": "completed", "result": {"r2_key": "x"}})
        return backend.handler(request)  # type: ignore[attr-defined]

    monkeypatch.setattr(project_flow.time, "sleep", lambda _s: None)
    flow = project_flow.ProjectFlow(
        BASE, TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    with pytest.raises(project_flow.ProbeError, match="R2 key"):
        flow.run_master(b"RIFF", "in.wav", project_name="probe")


@pytest.mark.parametrize("missing", ["BASE_URL", "AUTH_TOKEN"])
def test_probes_have_no_default_target_or_token(monkeypatch, missing: str) -> None:
    monkeypatch.setenv("BASE_URL", BASE)
    monkeypatch.setenv("AUTH_TOKEN", TOKEN)
    monkeypatch.delenv(missing)
    with pytest.raises(SystemExit) as info:
        project_flow.config_from_env()
    assert missing in str(info.value)


def test_no_probe_calls_the_removed_master_route() -> None:
    scripts = pathlib.Path(project_flow.__file__).parent
    for name in ("master_probe.py", "master_full_flow_probe.py", "e2e_flow_probe.py"):
        text = (scripts / name).read_text(encoding="utf-8")
        assert "/api/jobs/master\"" not in text and "jobs/master\", json" not in text, name
        assert "from project_flow import" in text, name
