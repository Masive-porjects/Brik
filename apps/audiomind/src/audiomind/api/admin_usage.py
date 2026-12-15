"""Beta usage report (Bloque 5C, E): container seconds per user and job type.

Admin only, read only. It reports what :mod:`audiomind.services.usage_meter`
recorded for one month of the environment it runs in; no plans or limits.

``GET /admin/stage-metrics`` (preview-30s S13) reports, with the same admin
check, the in-memory per-stage aggregate of
:mod:`audiomind.services.stage_metrics` for this container since it started.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from audiomind.api.ab_review import caller_is_admin
from audiomind.services import stage_metrics, usage_meter

router = APIRouter(tags=["admin-usage"])


@router.get("/admin/usage")
def usage_report(
    admin: Annotated[bool, Depends(caller_is_admin)],
    month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")],
) -> dict[str, Any]:
    if not admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo para administradores.")
    return usage_meter.monthly_report(month)


@router.get("/admin/stage-metrics")
def stage_metrics_report(
    admin: Annotated[bool, Depends(caller_is_admin)],
) -> dict[str, Any]:
    if not admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo para administradores.")
    return stage_metrics.snapshot()
