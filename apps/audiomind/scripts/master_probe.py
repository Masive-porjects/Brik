"""Master one local audio file through the hosted project flow.

Usage (all variables are mandatory, there are no defaults):

  BASE_URL=https://<worker>.workers.dev \
  AUTH_TOKEN=<supabase access token> \
  INPUT_AUDIO_FILE=path/to/input.wav \
  python apps/audiomind/scripts/master_probe.py

It runs ``POST /api/projects/{id}/jobs/master`` end to end (see
``project_flow.py``) and prints a JSON summary. ``POST /api/jobs/master`` was
removed in R1.22f; this probe no longer uses it.
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from project_flow import (  # noqa: E402
    ProbeError,
    ProjectFlow,
    config_from_env,
    required_env,
)


def main() -> int:
    base, token = config_from_env()
    source = pathlib.Path(required_env("INPUT_AUDIO_FILE", "path to a local audio file"))
    data = source.read_bytes()
    try:
        run = ProjectFlow(base, token).run_master(
            data, source.name, project_name="master-probe"
        )
    except ProbeError as exc:
        print(f"FAIL: {exc}")
        return 1
    print(json.dumps({
        "project_id": run.project_id,
        "job_id": run.job_id,
        "status": run.job.get("status"),
        "master_asset_id": run.master_asset_id,
        "master_bytes": run.master_bytes,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
