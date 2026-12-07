"""Blind A/B review batches (Bloque 5C, B).

The owner compares renders of the same song without knowing which is which.
``scripts/render_eq_ab.py`` uploads ``ab/<batch>/manifest.json`` and
``<pair>_A.flac`` / ``<pair>_B.flac``; ``scripts/quality_bench.py`` (Bloque 6,
Q0) adds a ``sides`` list per song (A, B, C: original, Brik, Moi in a random
order). The key stays on the owner's machine, never in the bucket, so nothing
served here can reveal it.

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
_SIDE = re.compile(r"^[A-H]$")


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

    def url(pair: str, side: str) -> str:
        return storage.presigned_url(f"ab/{batch}/{pair}_{side}.flac", expires_in=expires)

    pairs = []
    for item in manifest.get("pairs", []):
        pair = item["pair"]
        # 5C pairs carry no ``sides``: they are A and B. Bench songs (Bloque 6
        # Q0) list theirs; only single capital letters are ever signed.
        sides = [s for s in item.get("sides", ["A", "B"]) if _SIDE.match(str(s))]
        links = [{"side": side, "url": url(pair, side)} for side in sides]
        by_side = {link["side"]: link["url"] for link in links}
        pairs.append({
            "pair": pair,
            "title": item.get("title", pair),
            "lufs": item.get("lufs"),
            "sides": links,
            # Kept for clients that still read the 5C shape.
            "a_url": by_side.get("A"),
            "b_url": by_side.get("B"),
        })
    return {"batch": batch, "expires_in": expires, "pairs": pairs}
