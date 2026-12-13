# ruff: noqa: F811 -- pytest fixtures imported from the project album, session and job tests
"""Album flow T4 (odd/tasks/album-flow-and-download-gating.md, S5 and S6).

S5: "si es necesario mezclar el álbum primero se debe poder hacer". One album
track is mixed on ITS session (``jobs/session-mix?asset_id=``), and the album
process masters that track from its delivered mix (``source: "mix"``).
S6: every owner pre-listens to each mastered track: a signed PLAYBACK URL of
the track's album master (``album/media/{asset_id}``), never an attachment
(downloads stay admin-only, S2).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import audiomind.api.batch as batch_mod
from audiomind.api import upload as upload_mod
from audiomind.config import settings
from audiomind.main import app
from audiomind.models.audio import ProcessingStatus, SessionData
from audiomind.services import storage
from audiomind.services.job_store import InMemoryJobStore
from tests.test_project_album import ASSET_2, BASE, _second_track
from tests.test_project_dsp import _env as _dsp_env  # noqa: F401  (autouse fixture)
from tests.test_project_jobs_api import _jobs, common_user  # noqa: F401  (fixtures)
from tests.test_project_sessions import _R2, ASSET, PROJECT, _seed, db, r2  # noqa: F401
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401
from tests.test_session_fencing import _analysis

client = TestClient(app)

#: The real signer, kept before ``_dsp_env`` swaps it for a stub.
_REAL_PRESIGNED_URL = storage.presigned_url

MIX = f"/api/projects/{PROJECT}/jobs/session-mix"


class _Signer:
    """An S3 client that records the parameters of every signed URL."""

    def __init__(self) -> None:
        self.params: list[dict[str, str]] = []

    def generate_presigned_url(
        self, op: str, Params: dict[str, str], ExpiresIn: int  # noqa: N803
    ) -> str:
        self.params.append(dict(Params))
        return f"https://r2.test/{Params['Key']}"


@pytest.fixture
def signer(monkeypatch: pytest.MonkeyPatch) -> _Signer:
    fake = _Signer()
    monkeypatch.setattr(storage, "presigned_url", _REAL_PRESIGNED_URL)
    monkeypatch.setattr(storage, "get_s3_client", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def engine(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The album engine without DSP; records every call's keyword arguments."""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(batch_mod, "_measure_input_lra", lambda _s: 6.0)

    def _process(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        Path(kwargs["output_path"]).write_bytes(b"RIFF-album")
        return {"integrated_lufs": kwargs["params"].target_lufs_db, "lra": 6.0, "warnings": []}

    monkeypatch.setattr(batch_mod, "process_audio", _process)
    monkeypatch.setattr(batch_mod, "analyze_audio", lambda *_a, **_k: _analysis(), raising=False)
    return calls


def _open_album(db: _FakeClient) -> dict[str, SessionData]:
    """Seed a two-track album (ASSET_2 is the newest) and open both sessions."""
    _seed(db)
    _second_track(db)
    for asset in (ASSET, ASSET_2):
        resp = client.post(
            f"/api/projects/{PROJECT}/session", headers=_auth("tok_a"), json={"asset_id": asset}
        )
        assert resp.status_code == 201, resp.text
    by_asset = {
        str(s.project_asset_id): s for s in upload_mod.sessions.values() if s.project_id == PROJECT
    }
    for session in by_asset.values():
        session.analysis = _analysis()
        session.status = ProcessingStatus.UPLOADED
    return by_asset


def _process() -> Any:
    return client.post(
        f"{BASE}/process", headers=_auth("tok_a"), json={"asset_ids": [ASSET, ASSET_2]}
    )


def _deliver_mix(session: SessionData) -> str:
    mix = settings.output_dir / f"{session.session_id}_mix.wav"
    mix.write_bytes(b"RIFF-mix")
    session.mix_path = str(mix)
    session.mix_status = "completed"
    session.mix_metadata = {"headroom_db": -6.0}
    return str(mix)


# ── S6: pre-listen to each mastered track ───────────────────────────────


def test_album_track_media_is_not_ready_before_mastering(
    db: _FakeClient, r2: _R2, signer: _Signer
) -> None:
    _open_album(db)

    resp = client.get(f"{BASE}/media/{ASSET_2}", headers=_auth("tok_a"))

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == "not_ready"
    assert signer.params == []


def test_album_track_media_signs_its_own_master_for_playback(
    db: _FakeClient, r2: _R2, signer: _Signer, common_user: None
) -> None:
    """A common (non-admin) owner listens: a signed URL, never an attachment."""
    by_asset = _open_album(db)
    assert _process().status_code == 200

    resp = client.get(f"{BASE}/media/{ASSET_2}", headers=_auth("tok_a"))

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"url", "expires_in"}
    assert body["expires_in"] > 0
    own = by_asset[ASSET_2].master_r2_key
    assert own and own != by_asset[ASSET].master_r2_key
    assert [p["Key"] for p in signer.params] == [own]
    assert all("ResponseContentDisposition" not in p for p in signer.params)
    assert body["url"] == f"https://r2.test/{own}"


def test_album_track_media_of_another_owner_is_404(
    db: _FakeClient, r2: _R2, signer: _Signer
) -> None:
    _open_album(db)
    assert _process().status_code == 200

    foreign_caller = client.get(f"{BASE}/media/{ASSET_2}", headers=_auth("tok_b"))

    assert foreign_caller.status_code == 404, foreign_caller.text
    assert signer.params == []


def test_album_track_media_of_a_foreign_asset_is_404(
    db: _FakeClient, r2: _R2, signer: _Signer
) -> None:
    _seed(db)
    _second_track(db, owner="user-b")

    resp = client.get(f"{BASE}/media/{ASSET_2}", headers=_auth("tok_a"))

    assert resp.status_code == 404, resp.text
    assert signer.params == []


# ── S5: mix one album track ─────────────────────────────────────────────


def test_session_mix_with_asset_id_mixes_that_track(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore, common_user: None
) -> None:
    by_asset = _open_album(db)

    resp = client.post(f"{MIX}?asset_id={ASSET}", headers=_auth("tok_a"), json={})

    assert resp.status_code == 202, resp.text
    record = _jobs.get(resp.json()["job_id"])
    assert record is not None
    assert record.session_id == by_asset[ASSET].session_id
    assert record.meta["project_id"] == PROJECT
    assert by_asset[ASSET].session_id not in resp.text
    polled = client.get(resp.json()["poll_url"], headers=_auth("tok_a"))
    assert polled.status_code == 200, polled.text
    assert by_asset[ASSET].session_id not in polled.text


def test_session_mix_without_asset_id_still_mixes_the_newest_original(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore
) -> None:
    by_asset = _open_album(db)

    resp = client.post(MIX, headers=_auth("tok_a"), json={})

    assert resp.status_code == 202, resp.text
    record = _jobs.get(resp.json()["job_id"])
    assert record is not None
    assert record.session_id == by_asset[ASSET_2].session_id


def test_session_mix_of_a_foreign_asset_is_404_and_queues_nothing(
    db: _FakeClient, r2: _R2, _jobs: InMemoryJobStore
) -> None:
    _seed(db)
    _second_track(db, owner="user-b")

    resp = client.post(f"{MIX}?asset_id={ASSET_2}", headers=_auth("tok_a"), json={})

    assert resp.status_code == 404, resp.text
    assert _jobs.list_for_project("user-a", PROJECT, active_only=False) == []


# ── S5 → S6: master from the delivered mix ──────────────────────────────


def test_album_process_masters_a_mixed_track_from_its_mix(
    db: _FakeClient, r2: _R2, engine: list[dict[str, Any]]
) -> None:
    by_asset = _open_album(db)
    mix_path = _deliver_mix(by_asset[ASSET])

    resp = _process()

    assert resp.status_code == 200, resp.text
    assert [t["source"] for t in resp.json()["tracks"]] == ["mix", "original"]
    mixed, original = engine
    assert mixed["input_path"] == mix_path
    assert mixed["mix_metadata"] == {"headroom_db": -6.0}
    assert original["input_path"] == by_asset[ASSET_2].original_path
    assert "mix_metadata" not in original
    assert mix_path not in resp.text


def test_album_process_without_a_mix_masters_the_originals(
    db: _FakeClient, r2: _R2, engine: list[dict[str, Any]]
) -> None:
    by_asset = _open_album(db)
    # A mix that never completed is not a source.
    by_asset[ASSET].mix_status = "processing"

    resp = _process()

    assert resp.status_code == 200, resp.text
    assert [t["source"] for t in resp.json()["tracks"]] == ["original", "original"]
    assert [c["input_path"] for c in engine] == [
        by_asset[ASSET].original_path,
        by_asset[ASSET_2].original_path,
    ]
