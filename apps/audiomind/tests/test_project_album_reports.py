# ruff: noqa: F811 -- pytest fixtures imported from the project album, session and job tests
"""Album mix/master steps T3 (odd/tasks/album-mix-master-steps.md, S3).

S3: "me des un reporte de como esta mezclando una cancion y como la esta
masterizando" and "el usuario solo podra escuchar las diferencias entre mezcla
y master en la plataforma". Each mastered album track answers its own mastering
report, every owner can listen to a track's mix, master and original, a partial
master keeps the album-wide offsets (L8), and the album verdict reads the
spectrum like the single-track one (L4).
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from audiomind.api import project_album as project_album_mod
from audiomind.main import app
from audiomind.models.audio import SessionData
from audiomind.processing.album import negotiate_targets
from audiomind.services import object_keys
from tests.test_project_album import ASSET_2, BASE
from tests.test_project_album_mix import (  # noqa: F401  (fixtures and helpers)
    _deliver_mix,
    _open_album,
    _Signer,
    engine,
    signer,
)
from tests.test_project_dsp import _env as _dsp_env  # noqa: F401  (autouse fixture)
from tests.test_project_jobs_api import _jobs, common_user  # noqa: F401  (fixtures)
from tests.test_project_sessions import _R2, ASSET, PROJECT, db, r2  # noqa: F401
from tests.test_projects_api import _auth, _FakeClient, fake_db  # noqa: F401
from tests.test_session_fencing import _analysis

client = TestClient(app)


def _process(asset_ids: list[str], **extra: Any) -> Any:
    return client.post(
        f"{BASE}/process", headers=_auth("tok_a"), json={"asset_ids": asset_ids, **extra}
    )


# ── L8: a partial master keeps the album-wide offsets ──────────────────


def test_negotiate_targets_uses_the_given_album_median() -> None:
    # Track LRA 12 against an album median of 9: +0.75 dB → round(-13.25, 1).
    assert negotiate_targets([12.0], base_lufs_db=-14.0, median_lu=9.0) == [-13.2]


def test_negotiate_targets_without_a_median_still_uses_its_own() -> None:
    assert negotiate_targets([12.0], base_lufs_db=-14.0) == [-14.0]


def test_partial_master_is_offset_against_the_album_median(
    db: _FakeClient, r2: _R2, engine: list[dict[str, Any]]
) -> None:
    _open_album(db)

    # The stub measures LRA 6; against the album median 10: -1.0 dB.
    resp = _process([ASSET_2], target_lufs_db=-14.0, lra_median_lu=10.0)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["lra_median_lu"] == 10.0
    assert [t["negotiated_target_lufs_db"] for t in body["tracks"]] == [-15.0]
    assert [c["params"].target_lufs_db for c in engine] == [-15.0]


def test_partial_master_without_an_album_median_keeps_the_subset_median(
    db: _FakeClient, r2: _R2, engine: list[dict[str, Any]]
) -> None:
    _open_album(db)

    resp = _process([ASSET_2], target_lufs_db=-14.0)

    assert resp.status_code == 200, resp.text
    assert resp.json()["lra_median_lu"] == 6.0
    assert [t["negotiated_target_lufs_db"] for t in resp.json()["tracks"]] == [-14.0]


# ── S3: the master report of each track ────────────────────────────────


def test_each_mastered_track_answers_its_mastering_report(
    db: _FakeClient, r2: _R2, engine: list[dict[str, Any]]
) -> None:
    by_asset = _open_album(db)

    resp = _process([ASSET, ASSET_2])

    assert resp.status_code == 200, resp.text
    tracks = resp.json()["tracks"]
    assert [t["asset_id"] for t in tracks] == [ASSET, ASSET_2]
    for track, asset in zip(tracks, (ASSET, ASSET_2), strict=True):
        report = track["mastering_report"]
        assert report is not None
        assert report == by_asset[asset].mastering_report.model_dump(mode="json")
        assert report["lufs_i"] == track["output_lufs_db"]


def test_a_failed_track_has_no_mastering_report(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_album(db)

    def _boom(**_kwargs: Any) -> dict[str, Any]:
        raise OSError("disk full")

    monkeypatch.setattr("audiomind.api.batch.process_audio", _boom)

    resp = _process([ASSET])

    assert resp.status_code == 200, resp.text
    (track,) = resp.json()["tracks"]
    assert track["within_tolerance"] is False
    assert track["mastering_report"] is None


# ── S3: listen to the mix, the master and the original ─────────────────


def _media(asset: str, kind: str | None = None) -> Any:
    query = f"?kind={kind}" if kind else ""
    return client.get(f"{BASE}/media/{asset}{query}", headers=_auth("tok_a"))


def _store_mix_key(session: SessionData) -> str:
    _deliver_mix(session)
    key = object_keys.project_mix_key("user-a", PROJECT, str(session.project_asset_id))
    session.mix_r2_key = key
    return key


def test_a_common_owner_listens_to_a_track_mix(
    db: _FakeClient, r2: _R2, signer: _Signer, common_user: None
) -> None:
    by_asset = _open_album(db)
    key = _store_mix_key(by_asset[ASSET])

    resp = _media(ASSET, "mix")

    assert resp.status_code == 200, resp.text
    assert resp.json()["url"] == f"https://r2.test/{key}"
    assert [p["Key"] for p in signer.params] == [key]
    assert all("ResponseContentDisposition" not in p for p in signer.params)


def test_a_track_without_a_delivered_mix_is_not_ready(
    db: _FakeClient, r2: _R2, signer: _Signer
) -> None:
    by_asset = _open_album(db)
    _store_mix_key(by_asset[ASSET])
    by_asset[ASSET].mix_status = "processing"

    resp = _media(ASSET, "mix")

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == "not_ready"
    assert signer.params == []


def test_a_common_owner_listens_to_a_track_original(
    db: _FakeClient, r2: _R2, signer: _Signer, common_user: None
) -> None:
    by_asset = _open_album(db)
    key = by_asset[ASSET_2].original_r2_key
    assert key

    resp = _media(ASSET_2, "original")

    assert resp.status_code == 200, resp.text
    assert [p["Key"] for p in signer.params] == [key]
    assert all("ResponseContentDisposition" not in p for p in signer.params)


def test_the_master_stays_the_default_medium(
    db: _FakeClient, r2: _R2, signer: _Signer, engine: list[dict[str, Any]]
) -> None:
    by_asset = _open_album(db)
    assert _process([ASSET, ASSET_2]).status_code == 200

    explicit = _media(ASSET_2, "master")
    default = _media(ASSET_2)

    assert explicit.status_code == default.status_code == 200
    master = by_asset[ASSET_2].master_r2_key
    assert [p["Key"] for p in signer.params] == [master, master]


def test_an_unknown_medium_is_422(db: _FakeClient, r2: _R2, signer: _Signer) -> None:
    _open_album(db)

    resp = _media(ASSET, "stem")

    assert resp.status_code == 422, resp.text
    assert signer.params == []


def test_the_mix_of_another_owner_is_404(db: _FakeClient, r2: _R2, signer: _Signer) -> None:
    by_asset = _open_album(db)
    _store_mix_key(by_asset[ASSET])

    resp = client.get(f"{BASE}/media/{ASSET}?kind=mix", headers=_auth("tok_b"))

    assert resp.status_code == 404, resp.text
    assert signer.params == []


# ── L4: the album verdict reads the spectrum like the single track ─────


def test_the_album_verdict_hears_a_clear_tonal_imbalance(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch
) -> None:
    by_asset = _open_album(db)
    # A finished-mix crest (12-16 dB) routes to master_only on loudness alone.
    for session in by_asset.values():
        session.analysis = _analysis().model_copy(
            update={"crest_factor_db": 14.0, "dynamic_range_db": 8.0}
        )
    # ASSET's spectrum is almost flat: far from typical released music.
    flat = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    typical = [25.3, 16.6, 9.7, 3.2, -4.5, -10.5, -14.8, -22.3]
    bands = {
        by_asset[ASSET].original_path: flat,
        by_asset[ASSET_2].original_path: typical,
    }
    monkeypatch.setattr(
        project_album_mod, "_band_energies", lambda path, _sr: bands.get(path)
    )

    resp = client.post(
        f"{BASE}/negotiate", headers=_auth("tok_a"), json={"asset_ids": [ASSET, ASSET_2]}
    )

    assert resp.status_code == 200, resp.text
    first, second = (t["analysis"] for t in resp.json()["tracks"])
    assert first["needs_mix"] is True
    assert first["recommended_path"] == "mix_then_master"
    assert second["needs_mix"] is False
    assert second["recommended_path"] == "master_only"


def test_an_unreadable_spectrum_still_routes_by_loudness(
    db: _FakeClient, r2: _R2, monkeypatch: pytest.MonkeyPatch
) -> None:
    by_asset = _open_album(db)
    for session in by_asset.values():
        session.analysis = _analysis().model_copy(
            update={"crest_factor_db": 14.0, "dynamic_range_db": 8.0}
        )
    monkeypatch.setattr(project_album_mod, "_band_energies", lambda _path, _sr: None)

    resp = client.post(
        f"{BASE}/negotiate", headers=_auth("tok_a"), json={"asset_ids": [ASSET, ASSET_2]}
    )

    assert resp.status_code == 200, resp.text
    assert [t["analysis"]["needs_mix"] for t in resp.json()["tracks"]] == [False, False]
