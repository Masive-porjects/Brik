"""Verify the FULL hosted master flow, including the downloaded file.

Usage (all variables are mandatory, there are no defaults):

  BASE_URL=https://<worker>.workers.dev \
  AUTH_TOKEN=<supabase access token> \
  INPUT_AUDIO_FILE=path/to/input.wav \
  python apps/audiomind/scripts/master_full_flow_probe.py

On top of ``master_probe.py`` it checks the contract around the result:
the master asset is listed in the project, the download is a non-trivial WAV,
the job poll exposes no R2 key, and a call without the token is refused.
"""

from __future__ import annotations

import pathlib
import sys

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from project_flow import (  # noqa: E402
    ProbeError,
    ProjectFlow,
    config_from_env,
    required_env,
)

MIN_MASTER_BYTES = 44 + 1024  # WAV header plus some audio


def main() -> int:
    base, token = config_from_env()
    source = pathlib.Path(required_env("INPUT_AUDIO_FILE", "path to a local audio file"))
    flow = ProjectFlow(base, token)
    checks: list[tuple[str, bool]] = []
    try:
        run = flow.run_master(source.read_bytes(), source.name, project_name="full-flow-probe")
        master = flow.fetch(run.download_url)
        checks.append(("master is a RIFF/WAVE file", master[:4] == b"RIFF" and master[8:12] == b"WAVE"))
        checks.append((f"master has at least {MIN_MASTER_BYTES} bytes", len(master) >= MIN_MASTER_BYTES))
        checks.append(("job poll exposes no R2 key", "r2_key" not in str(run.job)))
        anonymous = httpx.get(f"{base}/api/projects/{run.project_id}/assets", timeout=60.0)
        checks.append(("anonymous call is refused (401)", anonymous.status_code == 401))
    except ProbeError as exc:
        print(f"FAIL: {exc}")
        return 1
    for label, ok in checks:
        print(f"{'OK  ' if ok else 'FAIL'} {label}")
    return 0 if all(ok for _, ok in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
