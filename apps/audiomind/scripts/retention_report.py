"""Print the dry-run R2 retention report as JSON (R1.20, Bloque 2 U4).

Read-only: lists the bucket, reads sessions, jobs, project assets and the R2
ledger, and prints how many objects are REFERENCED, UNKNOWN or UNREFERENCED.
Nothing is deleted. ``--delete`` only shows what a deletion request answers:
it is refused while the owner's deletion decision is pending, whatever
``AUDIOMIND_RETENTION_DELETE_ENABLED`` says.

Usage (from ``apps/audiomind``, with the deployment's ``AUDIOMIND_*`` env)::

    PYTHONPATH=src python scripts/retention_report.py [--prefix P] [--objects] [--delete]

Object keys are printed only in redacted form.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prefix", default="", help="only list keys under this prefix")
    parser.add_argument(
        "--objects", action="store_true", help="include one redacted line per object"
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="ask for deletion (always refused until the owner decides)",
    )
    args = parser.parse_args(argv)

    from audiomind.services import retention_report

    sources = retention_report.collect_sources(prefix=args.prefix)
    report: dict[str, Any] = retention_report.build_report(
        sources, include_objects=args.objects
    )
    if args.delete:
        outcome = retention_report.delete_unreferenced(report)
        report["deletion_request"] = {
            "status": outcome.status,
            "deleted": outcome.deleted,
            "reason": outcome.reason,
        }
    json.dump(report, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
