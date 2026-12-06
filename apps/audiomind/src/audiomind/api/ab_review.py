"""Blind A/B review batches (Bloque 5C, B).

The owner compares two renders of the same song without knowing which is
which. ``scripts/render_eq_ab.py`` uploads ``ab/<batch>/manifest.json`` and
``<pair>_A.flac`` / ``<pair>_B.flac``; the key stays on the owner's machine,
never in the bucket, so nothing served here can reveal it.

Admins only (``public.is_admin()`` with the caller's token). Links follow the
bucket's own policy: presigned for 15 minutes at most, never public.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status

from audiomind.api.auth import UserContext, get_user_context
from audiomind.config import settings
from audiomind.services import storage, supabase_client

router = APIRouter(tags=["ab-review"])

_BATCH = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def caller_is_admin(ctx: Annotated[UserContext, Depends(get_user_context)]) -> bool:
    """True when Supabase says the caller is an admin; any failure is a no."""
    client = supabase_client.get_supabase_client(ctx.token)
    if client is None:
        return bool(settings.allow_dev_auth)  # local dev identity only
    try:
        return bool(client.rpc("is_admin").execute().data)
    except Exception:
        return False


@router.get("/ab/{batch}")
def ab_batch(batch: str, admin: Annotated[bool, Depends(caller_is_admin)]) -> dict[str, Any]:
    if not admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo para administradores.")
    if not _BATCH.match(batch):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No existe esa comparación.")
    try:
        manifest = json.loads(storage.read_bytes(f"ab/{batch}/manifest.json"))
    except storage.ObjectNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No existe esa comparación.") from None
    expires = storage.MAX_PRESIGNED_READ_SECONDS
    pairs = [
        {
            "pair": item["pair"],
            "title": item.get("title", item["pair"]),
            "lufs": item.get("lufs"),
            "a_url": storage.presigned_url(f"ab/{batch}/{item['pair']}_A.flac", expires_in=expires),
            "b_url": storage.presigned_url(f"ab/{batch}/{item['pair']}_B.flac", expires_in=expires),
        }
        for item in manifest.get("pairs", [])
    ]
    return {"batch": batch, "expires_in": expires, "pairs": pairs}
