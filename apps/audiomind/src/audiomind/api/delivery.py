"""Full-master delivery through a signed R2 URL (preview-30s S8, S10).

``GET /session/{id}/download/wav`` streams the whole WAV (around 57 MB)
through the container and the Worker proxy, and the browser waits for the
last byte with no feedback. ``GET /session/{id}/download-url/wav`` answers
instead with a short-lived signed URL to the SAME master in R2: the browser
downloads it straight from the bucket and shows its own progress.

Authorization is exactly the one of ``/download``: an owned session, the
admin-only gate (role gating S3) and the license. The master is resolved
with the same precedence and errors (``_resolve_master_file``). A master
with no durable key yet is uploaded first with ``_persist_master_to_r2``,
under a fence that can never move the active master.

The route is dark (404) while ``settings.preview_30s`` is off. Without R2,
or when the upload or the signature fails, it answers 503: the studio then
falls back to the streamed ``/download``, which stays unchanged (S9).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from audiomind.api.admin_gate import require_full_access
from audiomind.api.license import require_license
from audiomind.api.mastering import _persist_master_to_r2, _resolve_master_file
from audiomind.api.preview import require_preview_feature
from audiomind.api.session_access import OwnedSession
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.services import session_fencing, stage_metrics, storage

logger = logging.getLogger(__name__)

router = APIRouter()

#: Lifetime of the signed URL: the longest read URL storage mints.
DELIVERY_URL_SECONDS = storage.MAX_PRESIGNED_READ_SECONDS

#: The answer of ``/download`` when there is no master to deliver.
NO_MASTER = "No mastered audio available. Process first."

R2_UNAVAILABLE = (
    "The full master cannot be prepared for a direct download right now. "
    "Use GET /session/{id}/download/wav."
)


class DeliveryUrlOut(BaseModel):
    """A signed URL that downloads the full master as an attachment."""

    url: str
    filename: str
    expires_in: int
    size_bytes: int


def delivery_filename(session: SessionData) -> str:
    """The name ``/download/wav`` gives the file ("beatRap.wav" ->
    "BeatRapMasterizado.wav"), ASCII only: it goes into a response header
    that storage signs, so no character of the upload's name may break it.
    """
    if session.original_filename:
        stem = Path(session.original_filename).stem
        display_name = f"{stem[:1].upper()}{stem[1:]}Masterizado"
    else:
        display_name = "BrikMasterStudioFinal"
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", display_name) or "BrikMasterStudioFinal"
    return f"{safe}.wav"


async def _durable_key(session: SessionData, preset_id: str | None, source: Path) -> str:
    """The R2 key of the master at ``source``, uploading it first if it has none.

    A preset master is persisted under an entry-only fence: it stamps the
    entry's key (and ``master_r2_key`` only while the active master is that
    very file), never moves the active master, and a reset or delete during
    the upload stamps nothing. The legacy master (no ``preset_id``) uses a
    snapshot of the active fence, so a newer master request wins.
    """
    if preset_id:
        entry = session.preset_masters.get(preset_id)
        if entry is None:
            # The entry went away while the file was re-hydrated (a reset).
            raise HTTPException(status_code=404, detail=NO_MASTER)
        if entry.r2_key:
            return entry.r2_key
        key = await _persist_master_to_r2(
            session,
            source,
            preset_id=preset_id,
            token=session_fencing.entry_only(session),
            entry_path=str(source),
            entry_source=entry.source,
        )
    elif session.master_r2_key:
        return session.master_r2_key
    else:
        # The legacy master was published earlier: a newer master published
        # during this upload keeps its own key (require_active_source).
        key = await _persist_master_to_r2(
            session,
            source,
            token=session_fencing.snapshot(session),
            require_active_source=True,
        )
    if not key:
        raise HTTPException(status_code=503, detail=R2_UNAVAILABLE)
    return key


@router.get(
    "/session/{session_id}/download-url/wav",
    response_model=DeliveryUrlOut,
    dependencies=[Depends(require_full_access)],
)
async def download_url(
    session_id: str,
    session: OwnedSession,
    _feature: None = Depends(require_preview_feature),
    preset_id: str | None = Query(default=None),
    _: object = Depends(require_license),
) -> DeliveryUrlOut:
    """Sign a short-lived URL that downloads the full WAV master.

    Same guards, precedence and "no master" answer as
    ``GET /session/{id}/download/wav``; the file is the same one too, so the
    30 s preview, ``/download`` and this URL deliver identical bytes.
    """
    return await deliver_url(session, preset_id)


async def deliver_url(session: SessionData, preset_id: str | None) -> DeliveryUrlOut:
    """The body of every signed-URL route (session or project), timed (S13).

    The route itself carries the guards; this only resolves, persists and signs.
    """
    # S13: timed until the URL is signed (re-hydration and R2 upload
    # included); the browser's download from R2 happens after.
    with stage_metrics.stage(
        "download.url", session_id=session.session_id, preset_id=preset_id
    ) as timed:
        delivery = await _sign_delivery(session, preset_id)
        timed.label(size_bytes=delivery.size_bytes)
    return delivery


async def _sign_delivery(session: SessionData, preset_id: str | None) -> DeliveryUrlOut:
    """The body of :func:`download_url` (same answers, same errors)."""
    source = await _resolve_master_file(
        session,
        preset_id,
        missing_detail=NO_MASTER,
    )
    if not settings.r2_is_configured:
        raise HTTPException(status_code=503, detail=R2_UNAVAILABLE)
    key = await _durable_key(session, preset_id, source)
    filename = delivery_filename(session)
    try:
        url = storage.presigned_url(
            key, expires_in=DELIVERY_URL_SECONDS, attachment_name=filename
        )
    except storage.StorageError as exc:
        logger.warning(
            "Could not sign the full master of session %s: %s", session.session_id, exc
        )
        raise HTTPException(status_code=503, detail=R2_UNAVAILABLE) from exc
    return DeliveryUrlOut(
        url=url,
        filename=filename,
        expires_in=DELIVERY_URL_SECONDS,
        size_bytes=source.stat().st_size,
    )
