"""Durable project assets written by background jobs (Bloque 3B B4, ND4).

A delivered mix lives in the session layout (``mix_r2_key``), which a session
reset clears. For a session that belongs to a project, each mix published
under the session fence is copied into the project layout
(``{scope}/projects/{pid}/mix/{aid}.wav``) and registered as ONE
``audio_assets`` row per job: the asset id is a pure function of the job, so a
re-delivery upserts the same row instead of adding another.

Only the service role writes ``audio_assets.r2_key`` (Bloque 3B S2b). The
registration never raises: the mix is already delivered on the session, and
failing the job over the project bookkeeping would throw away a finished mix.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from audiomind.config import settings
from audiomind.services import object_keys, storage, supabase_client

logger = logging.getLogger(__name__)

#: A mix asset id is ``uuid5(namespace, job_key)``: one row per job.
_MIX_ASSET_NAMESPACE = uuid.UUID("3a9e7c51-0d2b-4f86-a1c4-5e8b2d7f9c03")


def mix_asset_id(job_key: str) -> str:
    """The asset id of the mix delivered by ``job_key`` (a job id or an agent run)."""
    return str(uuid.uuid5(_MIX_ASSET_NAMESPACE, job_key))


def _service_writer() -> Any | None:
    """Service-role client, or ``None`` when no service-role key is configured."""
    if not settings.supabase_service_role_key.strip():
        return None
    return supabase_client.get_supabase_client()


def register_session_mix(session_id: str, r2_key: str | None, job_key: str) -> str | None:
    """Copy a delivered session mix into its project and register the asset.

    Returns the asset id, or ``None`` when nothing was registered: the session
    has no project or no owner, the key is not in the owner's scope, or the
    copy or the row write failed (logged). The caller must call this only for
    a mix it actually published under the session fence.
    """
    try:
        from audiomind.api.upload import sessions

        session = sessions.get(session_id)
        project_id = getattr(session, "project_id", None)
        owner_id = getattr(session, "owner_id", None)
        if session is None or not project_id or not owner_id or not r2_key:
            return None
        if not object_keys.belongs_to_owner(r2_key, owner_id):
            logger.warning(
                "Mix of session %s is outside its owner's scope; not registered",
                session_id,
            )
            return None
        writer = _service_writer()
        if writer is None:
            logger.warning(
                "No service-role key: the mix of project %s is not registered", project_id
            )
            return None

        asset_id = mix_asset_id(job_key)
        dest_key = object_keys.project_mix_key(owner_id, project_id, asset_id)
        storage.copy_object(r2_key, dest_key)
        row = {
            "id": asset_id,
            "project_id": project_id,
            "user_id": owner_id,
            # Mixes keep kind='master' (the kind CHECK has no 'mix'); the role
            # comes from the key (``parse_asset_key``).
            "kind": "master",
            "type": "master",
            "r2_key": dest_key,
            "original_filename": session.original_filename,
            "format": "wav",
        }
        writer.table("audio_assets").upsert(row, on_conflict="id").execute()
        logger.info("Project %s registered mix asset %s", project_id, asset_id)
        return asset_id
    except Exception:
        logger.exception(
            "The mix of session %s is delivered but could not be registered "
            "on its project",
            session_id,
        )
        return None
