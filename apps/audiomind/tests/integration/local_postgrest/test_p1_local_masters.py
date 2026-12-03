"""P1 / P0 validation against a real PostgreSQL + PostgREST (local only).

``public.masters`` here is the DOCUMENTED schema from REPORT_FASE_5.md (an
assumption, see sql/01_assumed_tracks_masters.sql), not a verified production
table. What these tests prove is the behaviour of the P0 code against a real
PostgREST and a real primary-key constraint, not the production schema.
"""

from __future__ import annotations

import inspect
import io
import uuid
from unittest.mock import patch

import numpy as np
import pytest
import soundfile as sf
from p1_local_support import (
    WorkerClient,
    count,
    master_row,
    new_track,
    new_user,
    psql,
    requires_local_pg,
    rest_client,
    row_json,
)
from postgrest.exceptions import APIError

from audiomind.services import dsp_worker, supabase_client
from audiomind.services.dsp_worker import MasterJobPayload, execute_master_job
from audiomind.services.supabase_client import (
    MasterRecordConflictError,
    insert_master_record,
)

pytestmark = requires_local_pg


def _wav_bytes() -> bytes:
    sr = 44100
    t = np.linspace(0, 0.3, int(0.3 * sr), endpoint=False)
    audio = np.stack(
        [0.2 * np.sin(2 * np.pi * 440 * t), 0.2 * np.sin(2 * np.pi * 660 * t)],
        axis=1,
    ).astype(np.float32)
    bio = io.BytesIO()
    sf.write(bio, audio, sr, format="WAV", subtype="PCM_24")
    return bio.getvalue()


def _run_worker(user_id: str, track_id: str):
    payload = MasterJobPayload(
        track_id=track_id,
        user_id=user_id,
        input_storage_path=f"{user_id}/{track_id}.wav",
        format="wav",
    )
    with (
        patch.object(dsp_worker, "download_storage_file", return_value=_wav_bytes()),
        patch.object(dsp_worker, "upload_storage_file", return_value="bucket/p1.wav"),
    ):
        return execute_master_job(
            payload, job_id="job_p1_local", client=WorkerClient(rest_client())
        )


def test_masters_id_is_the_primary_key() -> None:
    pk = psql(
        "select pg_get_constraintdef(oid) from pg_constraint "
        "where conrelid = 'public.masters'::regclass and contype = 'p'"
    )
    assert pk == "PRIMARY KEY (id)"


def test_insert_master_record_performs_a_real_insert() -> None:
    user_id = new_user()
    track_id = new_track(user_id)
    master_id = str(uuid.uuid4())

    stored = insert_master_record(
        rest_client(), master_row(master_id, user_id, track_id)
    )

    assert stored["id"] == master_id
    assert count("masters", "id", master_id) == 1
    db_row = row_json("masters", "id", master_id)
    assert db_row is not None
    assert db_row["user_id"] == user_id


def test_duplicate_uuid_raises_real_23505_and_leaves_the_original_untouched() -> None:
    owner = new_user()
    owner_track = new_track(owner)
    attacker = new_user()
    attacker_track = new_track(attacker)
    master_id = str(uuid.uuid4())
    insert_master_record(rest_client(), master_row(master_id, owner, owner_track))
    before = row_json("masters", "id", master_id)

    with pytest.raises(MasterRecordConflictError) as caught:
        insert_master_record(
            rest_client(),
            master_row(
                master_id,
                attacker,
                attacker_track,
                storage_path="attacker/overwrite.wav",
                name="overwrite attempt",
            ),
        )

    cause = caught.value.__cause__
    assert isinstance(cause, APIError)
    assert cause.code == "23505"
    assert "masters_pkey" in (cause.message or "")
    assert row_json("masters", "id", master_id) == before
    assert count("masters", "id", master_id) == 1


def test_persistence_path_contains_no_upsert_on_masters() -> None:
    helper = inspect.getsource(insert_master_record)
    assert '.table("masters").insert(' in helper
    assert "upsert" not in helper.split('"""')[-1]  # code after the docstring
    assert ".upsert(" not in inspect.getsource(dsp_worker)
    assert not hasattr(supabase_client, "create_or_update_master_record")


def test_worker_persists_a_row_under_the_server_generated_id() -> None:
    user_id = new_user()
    track_id = new_track(user_id)

    result = _run_worker(user_id, track_id)

    assert result.success is True
    assert uuid.UUID(result.master_id).version == 4
    db_row = row_json("masters", "id", result.master_id)
    assert db_row is not None
    assert db_row["user_id"] == user_id
    assert db_row["track_id"] == track_id
    assert db_row["status"] == "completed"
    assert (
        psql(f"select status from public.tracks where id = '{track_id}'") == "completed"
    )


def test_worker_collision_fails_closed_against_the_real_primary_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    victim = new_user()
    victim_track = new_track(victim)
    colliding = str(uuid.uuid4())
    insert_master_record(rest_client(), master_row(colliding, victim, victim_track))
    before = row_json("masters", "id", colliding)

    caller = new_user()
    caller_track = new_track(caller)
    monkeypatch.setattr(dsp_worker, "_new_master_id", lambda: colliding)

    result = _run_worker(caller, caller_track)

    assert result.success is False
    assert result.status == "error"
    assert row_json("masters", "id", colliding) == before
    assert count("masters", "id", colliding) == 1
    assert (
        psql(f"select status from public.tracks where id = '{caller_track}'") == "error"
    )
