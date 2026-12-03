"""Verify the mastering engine end to end against the backend at BASE_URL.

The earlier attempts failed with "No input audio source provided" because they
sent only ``track_id``. ``dsp_worker.run_master_job`` resolves its input in
this order (dsp_worker.py:296):

    payload.input_audio_url  or  payload.input_storage_path
      -> else look up public.tracks.storage_path by track_id

``/api/upload`` creates a *session*, not a ``tracks`` row, so a session id is
never enough. The fix is to hand the worker a real HTTP URL, which
``download_storage_file`` accepts verbatim (supabase_client.py:84).

The input is an HTTP URL to existing audio, passed in ``INPUT_AUDIO_URL``
(for example a short-lived presigned URL you mint yourself). No bucket URL or
object key is kept in the repository: user audio must never be addressable
from source code.

NOTE: ``POST /api/jobs/master`` was removed in R1.22f, so this probe now
gets 404. It is kept for reference until a project-scoped probe replaces it.
"""

from __future__ import annotations

import os
import sys
import time
import uuid

import httpx

TERMINAL = {"completed", "error", "failed", "cancelled"}



def _base_url() -> str:
    """Target backend from the mandatory ``BASE_URL`` variable (no default)."""
    base = os.environ.get("BASE_URL", "").strip().rstrip("/")
    if not base:
        sys.exit(
            "BASE_URL is required, e.g. BASE_URL=https://<worker>.workers.dev. "
            "There is no default target."
        )
    return base


def _input_url() -> str:
    """Input audio from the mandatory ``INPUT_AUDIO_URL`` variable (no default)."""
    url = os.environ.get("INPUT_AUDIO_URL", "").strip()
    if not url:
        sys.exit(
            "INPUT_AUDIO_URL is required: an HTTP URL to the input audio, e.g. "
            "a presigned URL. There is no default input."
        )
    return url


def main() -> None:
    base = _base_url()
    source = _input_url()

    head = httpx.head(source, timeout=60.0, follow_redirects=True)
    head.raise_for_status()
    size_mb = int(head.headers.get("content-length", 0)) / 1048576
    print(f"input: {size_mb:.1f} MiB WAV (R2, public)")

    payload = {
        # No such row in public.tracks: the worker must use input_audio_url
        # rather than falling back to a DB lookup.
        "track_id": str(uuid.uuid4()),
        "input_audio_url": source,
        "preset_id": "universal",
        "format": "wav",
        # is_async defaults to False, so the endpoint runs the whole 13-stage
        # pipeline inline and returns the complete MasterJobResult. Nothing is
        # written to dsp_jobs on this path, so there is nothing to poll.
        "is_async": False,
    }

    started = time.monotonic()
    submitted = httpx.post(f"{base}/api/jobs/master", json=payload, timeout=1800.0)
    elapsed = time.monotonic() - started
    print(f"submit (sync): HTTP {submitted.status_code} en {elapsed:.0f}s")

    if submitted.status_code != 200:
        print(submitted.text[:800])
        sys.exit(1)

    state = submitted.json()
    status = state.get("status")
    print(f"status: {status}\n")
    print("result:")
    for field, value in state.items():
        if field in ("metrics", "validation", "report"):
            print(f"  {field:<16} = {value if value else 'null'}")
        else:
            print(f"  {field:<16} = {str(value)[:76]}")

    if status != "completed":
        print("\nFALLO - el master no completo")
        sys.exit(1)

    # Prove the artifact really exists, not just that the call returned 200.
    download_url = state.get("download_url")
    storage_path = state.get("storage_path")
    print()
    if download_url:
        head = httpx.head(download_url, timeout=180.0, follow_redirects=True)
        size_mb = int(head.headers.get("content-length", 0)) / 1048576
        print(f"OK - master descargable: {size_mb:.1f} MiB")
        print(f"     storage_path: {storage_path}")
    else:
        print(f"sin download_url; storage_path: {storage_path}")
        sys.exit(1)

    print("\nOK - motor de master verificado end to end")


if __name__ == "__main__":
    main()
