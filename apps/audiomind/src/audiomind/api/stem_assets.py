"""Durable stems of a project: they outlive the DSP session.

A split uploads each stem to a key kept on the session (``stem_r2_keys``),
which dies with the session: a container restart or the session sweep left
the stems in storage but unreachable (``409 session_not_open``), and the
Studio showed empty players. Each stem is also copied, server-side, to a
project key ``{scope}/projects/{pid}/stems/{original_asset_id}/{stem}.wav``
and registered as an ``audio_assets`` row (``kind='stem'``, ``stem_name``),
one per (project, original, stem): its id is a pure function of the three, so
a second split never adds rows.

Registering is best effort: without the service role, or when a copy fails,
the split still answers and the session's stems still play; it is logged.
Reads are checked against the owner's opaque scope like every signed key.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import HTTPException

from audiomind.api.projects import _data, _key_writer
from audiomind.processing.splitter import STEM_NAMES
from audiomind.services import object_keys, storage

logger = logging.getLogger(__name__)

#: uuid5 namespace: a stem asset id is a pure function of (project, original, stem).
_STEM_ASSET_NAMESPACE = uuid.UUID("4c2e8f61-93a7-4d0b-8e15-6a9b2f7c1d34")


def stem_asset_id(project_id: str, original_asset_id: str, stem: str) -> str:
    """The ``audio_assets`` id of one stem of one original of a project."""
    return str(uuid.uuid5(_STEM_ASSET_NAMESPACE, f"{project_id}:{original_asset_id}:{stem}"))


def stem_asset_key(owner_id: str, project_id: str, original_asset_id: str, stem: str) -> str:
    """The durable project key a stem is copied to."""
    return object_keys.project_asset_key(
        owner_id, project_id, "stems", original_asset_id, f"{stem}.wav"
    )


def stored_stem_keys(project_id: str, owner_id: str, original_asset_id: str) -> dict[str, str]:
    """The registered stems of one original, by name: only keys in the owner's scope.

    Empty when nothing is registered or the database cannot be read (the
    caller then falls back to the session, as before).
    """
    try:
        reader: Any = _key_writer()
    except HTTPException:
        return {}
    keys: dict[str, str] = {}
    try:
        for stem in STEM_NAMES:
            resp = (
                reader.table("audio_assets")
                .select("*")
                .eq("id", stem_asset_id(project_id, original_asset_id, stem))
                .eq("project_id", project_id)
                .eq("user_id", owner_id)
                .limit(1)
                .execute()
            )
            rows = _data(resp)
            if not rows or rows[0].get("kind") != "stem":
                continue
            key = str(rows[0].get("r2_key") or "")
            if object_keys.belongs_to_owner(key, owner_id):
                keys[stem] = key
    except Exception as exc:  # noqa: BLE001 -- a read failure is "nothing stored"
        logger.warning("Stored stems of project %s could not be read: %s", project_id, exc)
        return {}
    return keys


def persist_stem_assets(
    project_id: str,
    owner_id: str,
    original_asset_id: str,
    original_filename: str | None,
    session_keys: dict[str, str],
) -> None:
    """Copy each session stem to its project key and register it (best effort)."""
    try:
        writer: Any = _key_writer()
    except HTTPException:
        logger.warning("Stems of project %s not registered: no service role", project_id)
        return
    stored = stored_stem_keys(project_id, owner_id, original_asset_id)
    for stem, source_key in session_keys.items():
        if stem in stored or stem not in STEM_NAMES:
            continue
        try:
            dest_key = stem_asset_key(owner_id, project_id, original_asset_id, stem)
            storage.copy_object(source_key, dest_key)
            writer.table("audio_assets").upsert(
                {
                    "id": stem_asset_id(project_id, original_asset_id, stem),
                    "project_id": project_id,
                    "user_id": owner_id,
                    "kind": "stem",
                    # Develop keeps a legacy NOT NULL ``type`` column; it mirrors ``kind``.
                    "type": "stem",
                    "stem_name": stem,
                    "r2_key": dest_key,
                    "original_filename": original_filename,
                    "format": "wav",
                },
                on_conflict="id",
            ).execute()
        except Exception as exc:  # noqa: BLE001 -- the session's stem still plays
            logger.warning("Stem %s of project %s not registered: %s", stem, project_id, exc)
