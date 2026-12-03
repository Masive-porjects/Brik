"""Shared client for the hosted-validation probes (Bloque 2 U7).

The probes drive the real, authenticated project flow that replaced
``POST /api/jobs/master`` (removed in R1.22f):

1. ``POST /api/projects`` creates a project owned by the token's user.
2. ``POST /api/projects/{id}/assets/presign`` registers an ``original`` asset
   and returns a short-lived PUT URL; the probe uploads the bytes to it.
3. ``POST /api/projects/{id}/jobs/master`` starts the master job for that
   asset; ``GET /api/jobs/master/{job_id}`` is polled until it ends.
4. The ``master`` asset of the project is resolved and
   ``GET /api/projects/{id}/assets/{asset_id}/download`` mints a short-lived
   download URL, which the probe fetches.

Configuration comes ONLY from the environment, with no defaults:

* ``BASE_URL``   - the backend origin, e.g. ``https://<worker>.workers.dev``.
* ``AUTH_TOKEN`` - a Supabase access token of the test user. It is sent in the
  ``Authorization`` header only, never in a URL, and never printed.
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from typing import Any

import httpx

POLL_INTERVAL_SECONDS = 3.0
POLL_TIMEOUT_SECONDS = 1800.0
TERMINAL_STATUSES = {"completed", "error", "failed", "cancelled"}


class ProbeError(RuntimeError):
    """A step of the flow did not behave as the contract says."""


def required_env(name: str, hint: str) -> str:
    """The value of ``name``, or exit with a usage message (no defaults)."""
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"{name} is required ({hint}). There is no default.")
    return value


def config_from_env() -> tuple[str, str]:
    base = required_env("BASE_URL", "backend origin, e.g. https://<worker>.workers.dev")
    token = required_env("AUTH_TOKEN", "Supabase access token of the test user")
    return base.rstrip("/"), token


@dataclass
class MasterRun:
    project_id: str
    original_asset_id: str
    job_id: str
    job: dict[str, Any]
    master_asset_id: str
    download_url: str
    master_bytes: int


class ProjectFlow:
    """One authenticated session against ``base`` for the probe steps."""

    def __init__(self, base: str, token: str, client: httpx.Client | None = None) -> None:
        self.base = base.rstrip("/")
        self._api = client or httpx.Client(timeout=120.0, follow_redirects=True)
        self._auth = {"Authorization": f"Bearer {token}"}

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._api.request(
            method, f"{self.base}{path}", headers=self._auth, **kwargs
        )
        if response.status_code >= 400:
            raise ProbeError(f"{method} {path} -> {response.status_code}: {response.text[:300]}")
        return response.json() if response.content else None

    def create_project(self, name: str) -> str:
        return str(self._call("POST", "/api/projects", json={"name": name})["id"])

    def upload_original(self, project_id: str, data: bytes, filename: str) -> str:
        if not data:
            raise ProbeError("the input audio is empty")
        presigned = self._call(
            "POST",
            f"/api/projects/{project_id}/assets/presign",
            json={"kind": "original", "original_filename": filename, "content_type": "audio/wav"},
        )
        # The PUT goes straight to the bucket: no bearer, only the signed URL.
        put = self._api.put(
            presigned["put_url"], content=data, headers={"Content-Type": presigned["content_type"]}
        )
        if put.status_code >= 400:
            raise ProbeError(f"PUT to the presigned URL -> {put.status_code}")
        return str(presigned["asset_id"])

    def submit_master(self, project_id: str, asset_id: str) -> str:
        submitted = self._call(
            "POST", f"/api/projects/{project_id}/jobs/master", json={"asset_id": asset_id}
        )
        return str(submitted["job_id"])

    def wait_for_job(self, job_id: str, *, sleep: Any = time.sleep) -> dict[str, Any]:
        deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
        while True:
            job: dict[str, Any] = self._call("GET", f"/api/jobs/master/{job_id}")
            if str(job.get("status")) in TERMINAL_STATUSES:
                return job
            if time.monotonic() > deadline:
                raise ProbeError(f"job {job_id} did not finish in {POLL_TIMEOUT_SECONDS:.0f}s")
            sleep(POLL_INTERVAL_SECONDS)

    def master_asset_id(self, project_id: str) -> str:
        assets = self._call("GET", f"/api/projects/{project_id}/assets")
        masters = [a for a in assets if a.get("kind") == "master"]
        if not masters:
            raise ProbeError("the completed job registered no master asset")
        return str(masters[-1]["id"])

    def download_url(self, project_id: str, asset_id: str) -> str:
        out = self._call("GET", f"/api/projects/{project_id}/assets/{asset_id}/download")
        return str(out["download_url"])

    def fetch(self, url: str) -> bytes:
        response = self._api.get(url)
        if response.status_code >= 400:
            raise ProbeError(f"download -> {response.status_code}")
        return response.content

    def run_master(self, data: bytes, filename: str, *, project_name: str) -> MasterRun:
        project_id = self.create_project(project_name)
        asset_id = self.upload_original(project_id, data, filename)
        job_id = self.submit_master(project_id, asset_id)
        job = self.wait_for_job(job_id)
        if job.get("status") != "completed":
            raise ProbeError(f"job {job_id} ended as {job.get('status')}: {job.get('error')}")
        if "r2_key" in str(job):
            raise ProbeError("the job poll exposed an R2 key (contract: never)")
        master_id = self.master_asset_id(project_id)
        url = self.download_url(project_id, master_id)
        master = self.fetch(url)
        if not master:
            raise ProbeError("the downloaded master is empty")
        return MasterRun(project_id, asset_id, job_id, job, master_id, url, len(master))
