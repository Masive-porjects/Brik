"""Beta usage report (Bloque 5C, E): container seconds per user and job type.

Admin only, read only. It reports what :mod:`audiomind.services.usage_meter`
recorded for one month of the environment it runs in; no plans or limits.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from audiomind.api.ab_review import caller_is_admin
from audiomind.services import usage_meter

router = APIRouter(tags=["admin-usage"])


@router.get("/admin/usage")
def usage_report(
    admin: Annotated[bool, Depends(caller_is_admin)],
    month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")],
) -> dict[str, Any]:
    if not admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo para administradores.")
    return usage_meter.monthly_report(month)
