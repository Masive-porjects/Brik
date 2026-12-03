"""Shared helpers for the P1 local PostgreSQL + PostgREST integration tests.

Everything here targets the isolated ``bm-p1-local`` Compose project on
127.0.0.1 only. The JWT secret and passwords are throwaway harness values that
also appear in ``docker-compose.yml``; they are not production credentials.

The tests are skipped unless ``BM_LOCAL_PG=1`` is set, so the regular suite
never needs Docker.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from typing import Any
from unittest.mock import MagicMock

import jwt
import pytest
from postgrest import SyncPostgrestClient

REST_URL = "http://127.0.0.1:30009"
DB_CONTAINER = "bm-p1-local-db"
JWT_SECRET = "p1-local-throwaway-jwt-secret-0123456789abcdef"

requires_local_pg = pytest.mark.skipif(
    os.environ.get("BM_LOCAL_PG") != "1",
    reason="set BM_LOCAL_PG=1 with the bm-p1-local Compose stack running",
)


def token(role: str = "service_role", secret: str = JWT_SECRET) -> str:
    return jwt.encode({"role": role}, secret, algorithm="HS256")


def rest_client(
    url: str = REST_URL, *, bearer: str | None = None, role: str = "service_role"
) -> SyncPostgrestClient:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {bearer or token(role)}",
    }
    return SyncPostgrestClient(url, headers=headers, timeout=5)


class WorkerClient:
    """What ``execute_master_job`` needs from a Supabase client.

    ``table`` is the real PostgREST client; ``storage`` is a stub because
    Supabase Storage is out of scope for P1 (no Storage service runs locally).
    """

    def __init__(self, rest: SyncPostgrestClient) -> None:
        self._rest = rest
        self.storage = MagicMock()
        self.storage.from_().create_signed_url.return_value = {
            "signedURL": "https://signed.invalid/master.wav"
        }

    def table(self, name: str) -> Any:
        return self._rest.table(name)


def psql(sql: str) -> str:
    """Run SQL as the postgres superuser inside the harness container."""
    done = subprocess.run(
        [
            "docker",
            "exec",
            DB_CONTAINER,
            "psql",
            "-U",
            "postgres",
            "-d",
            "bm_p1",
            "-At",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            sql,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def row_json(table: str, key: str, value: str) -> dict[str, Any] | None:
    """Independent read through psql (not PostgREST) of one row."""
    out = psql(
        f"select row_to_json(t)::text from public.{table} t where {key} = '{value}'"
    )
    return json.loads(out) if out else None


def count(table: str, key: str, value: str) -> int:
    return int(psql(f"select count(*) from public.{table} where {key} = '{value}'"))


def new_user() -> str:
    user_id = str(uuid.uuid4())
    psql(f"insert into auth.users (id) values ('{user_id}')")
    return user_id


def new_track(user_id: str) -> str:
    track_id = str(uuid.uuid4())
    psql(
        f"insert into public.tracks (id, user_id, status) "
        f"values ('{track_id}', '{user_id}', 'processing')"
    )
    return track_id


def master_row(
    master_id: str, user_id: str, track_id: str, **extra: Any
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": master_id,
        "track_id": track_id,
        "user_id": user_id,
        "name": "P1 synthetic master",
        "storage_path": f"{user_id}/{track_id}/master_{master_id}.wav",
        "format": "wav",
        "file_size_bytes": 1234,
        "status": "completed",
    }
    row.update(extra)
    return row
