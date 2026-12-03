"""End-to-end probe against a DEPLOYED AudioMind service with a synthetic track.

Usage (all variables are mandatory, there are no defaults):

  BASE_URL=https://<worker>.workers.dev \
  AUTH_TOKEN=<supabase access token> \
  python apps/audiomind/scripts/e2e_flow_probe.py

No local DSP and no input file: it synthesizes a short stereo WAV, then runs
project -> presigned upload -> ``POST /api/projects/{id}/jobs/master`` ->
poll -> master asset -> presigned download over HTTP (see ``project_flow.py``).
"""

from __future__ import annotations

import io
import json
import math
import pathlib
import struct
import sys
import wave

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from project_flow import ProbeError, ProjectFlow, config_from_env  # noqa: E402

SECONDS = 6
RATE = 44_100
CHANNELS = 2


def make_wav() -> bytes:
    """Build a small stereo WAV: 220 Hz + 330 Hz with a slow tremolo."""
    frames = bytearray()
    for i in range(RATE * SECONDS):
        tremolo = 0.65 + 0.35 * math.sin(2 * math.pi * 1.5 * i / RATE)
        left = int(12000 * tremolo * math.sin(2 * math.pi * 220 * i / RATE))
        right = int(9000 * tremolo * math.sin(2 * math.pi * 330 * i / RATE))
        frames += struct.pack("<hh", left, right)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(CHANNELS)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(bytes(frames))
    return buffer.getvalue()


def main() -> int:
    base, token = config_from_env()
    try:
        run = ProjectFlow(base, token).run_master(
            make_wav(), "e2e-probe.wav", project_name="e2e-flow-probe"
        )
    except ProbeError as exc:
        print(f"FAIL: {exc}")
        return 1
    print(json.dumps({
        "project_id": run.project_id,
        "job_id": run.job_id,
        "status": run.job.get("status"),
        "master_bytes": run.master_bytes,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
