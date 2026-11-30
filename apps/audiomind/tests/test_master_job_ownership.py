"""``POST /jobs/master`` is scoped to the verified caller.

The master worker reads ``tracks`` and Storage with the server client, so the
body's ``user_id``, ``track_id`` and ``input_storage_path`` are client input.
The route replaces ``user_id`` with the verified identity, applies the same
ownership rule as a session to the track's recorded owner and to the storage
path prefix, and fails closed (503) when the owner cannot be verified.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from job_store_fakes import ConfirmedWriteJobStore

import audiomind.api.jobs as jobs_mod
from audiomind.api.ownership import ANONYMOUS_OPERATION_DENIED
from audiomind.config import settings
from audiomind.main import app
from audiomind.services import job_store as job_store_mod
from audiomind.services import supabase_client
from audiomind.services.dsp_worker import MasterJobResult
from audiomind.services.safe_fetch import validate_safe_url as real_validate_safe_url

client = TestClient(app)

USER_A = "user-a"
USER_B = "user-b"
A = {"Authorization": "Bearer tok-a"}
B = {"Authorization": "Bearer tok-b"}


class _FakeAuth:
    def get_user(self, token: str) -> Any:
        user_id = {"tok-a": USER_A, "tok-b": USER_B}.get(token)
        if user_id is None:
            raise RuntimeError("invalid JWT")
        return SimpleNamespace(user=SimpleNamespace(id=user_id))


class _Query:
    def __init__(self, tracks: dict[str, Any], fail: bool) -> None:
        self._tracks = tracks
        self._fail = fail
        self._id: str | None = None

    def select(self, *_a: Any) -> _Query:
        return self

    def eq(self, column: str, value: str) -> _Query:
        assert column == "id"
        self._id = value
        return self

    def maybe_single(self) -> _Query:
        return self

    def execute(self) -> Any:
        if self._fail:
            raise RuntimeError("PostgREST unavailable")
        return SimpleNamespace(data=self._tracks.get(self._id or ""))


class _FakeClient:
    def __init__(self, tracks: dict[str, Any], fail: bool = False) -> None:
        self.auth = _FakeAuth()
        self._tracks = tracks
        self._fail = fail

    def table(self, name: str) -> _Query:
        assert name == "tracks"
        return _Query(self._tracks, self._fail)


TRACK_A = str(uuid.uuid4())


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"tracks": {TRACK_A: {"user_id": USER_A}}, "fail": False}
    executed: list[Any] = []
    state["executed"] = executed

    def _client(*_a: Any, **_k: Any) -> _FakeClient:
        return _FakeClient(state["tracks"], state["fail"])

    monkeypatch.setattr(supabase_client, "get_supabase_client", _client)
    monkeypatch.setattr(settings, "license_key", "")
    # These tests cover ownership, not DNS; pin the safe-fetch validator out.
    monkeypatch.setattr(jobs_mod, "validate_safe_url", lambda _url: None)
    store = ConfirmedWriteJobStore()
    monkeypatch.setattr(job_store_mod, "_store", store)
    state["store"] = store

    def _execute(payload: Any, job_id: str, **_kwargs: Any) -> Any:
        # RB-7 passes the granted generation/operation through to execution.
        executed.append(payload.model_copy())
        return MasterJobResult(
            success=True,
            job_id=job_id,
            track_id=payload.track_id,
            master_id="m-1",
            status="completed",
        )

    monkeypatch.setattr(jobs_mod, "execute_master_job", _execute)
    monkeypatch.setattr(
        jobs_mod, "finalize_master_job", lambda payload, result, _jid, **_k: result
    )
    monkeypatch.setattr(
        jobs_mod,
        "run_async_master_job",
        lambda payload, _jid, **_kwargs: executed.append(payload),
    )
    return state


def _post(body: dict[str, Any], headers: dict[str, str] | None = None) -> Any:
    payload = {"track_id": TRACK_A, "input_audio_url": "https://example.com/a.wav"}
    payload.update(body)
    return client.post("/api/jobs/master", json=payload, headers=headers or {})


def test_owner_runs_and_body_user_id_is_replaced(env: dict[str, Any]) -> None:
    resp = _post({"user_id": USER_B, "is_async": False}, A)

    assert resp.status_code == 200, resp.text
    assert [p.user_id for p in env["executed"]] == [USER_A]


def test_async_job_records_the_verified_owner(env: dict[str, Any]) -> None:
    resp = _post({"user_id": USER_B, "is_async": True}, A)

    assert resp.status_code == 200, resp.text
    jid = resp.json()["job_id"]
    record = env["store"].get(jid)
    assert record is not None
    assert record.meta == {"track_id": TRACK_A, "user_id": USER_A}
    assert client.get(f"/api/jobs/master/{jid}", headers=A).status_code == 200
    assert client.get(f"/api/jobs/master/{jid}", headers=B).status_code == 404
    assert client.get(f"/api/jobs/master/{jid}").status_code == 404


@pytest.mark.parametrize(
    "headers", [pytest.param(B, id="foreign"), pytest.param({}, id="anonymous")]
)
def test_owned_track_is_404_for_anyone_else(
    env: dict[str, Any], headers: dict[str, str]
) -> None:
    resp = _post({"user_id": USER_A, "is_async": True}, headers)

    assert resp.status_code == 404
    expected = ANONYMOUS_OPERATION_DENIED if not headers else "Track not found"
    assert resp.json()["detail"] == expected
    assert env["executed"] == []
    assert env["store"]._jobs == {}


def test_unknown_track_is_404_for_an_authenticated_caller(env: dict[str, Any]) -> None:
    resp = _post({"track_id": str(uuid.uuid4()), "is_async": False}, A)

    assert resp.status_code == 404
    assert env["executed"] == []


def test_unknown_track_mutation_is_denied_for_an_anonymous_caller(
    env: dict[str, Any],
) -> None:
    resp = _post({"track_id": str(uuid.uuid4()), "user_id": USER_A, "is_async": False})

    # Ownerless jobs are not on the anonymous mutation allowlist.
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == ANONYMOUS_OPERATION_DENIED
    assert env["executed"] == []
    assert env["store"]._jobs == {}


@pytest.mark.parametrize(
    "path",
    [
        f"{USER_B}/{TRACK_A}.wav",
        f"/{USER_B}/{TRACK_A}.wav",
        f"{USER_A}/../{USER_B}/{TRACK_A}.wav",
        f"{USER_A}//x.wav",
        "orphan.wav",
    ],
)
def test_storage_path_outside_the_callers_prefix_is_404(
    env: dict[str, Any], path: str
) -> None:
    resp = _post({"input_audio_url": None, "input_storage_path": path}, A)

    assert resp.status_code == 404
    assert env["executed"] == []


def test_own_storage_path_is_allowed(env: dict[str, Any]) -> None:
    resp = _post(
        {
            "input_audio_url": None,
            "input_storage_path": f"{USER_A}/{TRACK_A}.wav",
            "is_async": False,
        },
        A,
    )
    assert resp.status_code == 200, resp.text


def test_anonymous_storage_path_is_404(env: dict[str, Any]) -> None:
    resp = _post({"input_audio_url": None, "input_storage_path": f"{USER_A}/x.wav"})

    assert resp.status_code == 404
    assert resp.json()["detail"] == ANONYMOUS_OPERATION_DENIED
    assert env["executed"] == []


@pytest.mark.parametrize(
    "url",
    [f"{USER_B}/trk-b.wav", f"audio-originals:{USER_B}/trk-b.wav", "/etc/passwd"],
)
def test_non_http_audio_url_is_404(env: dict[str, Any], url: str) -> None:
    # The worker reads a non-http source as a path in the originals bucket.
    resp = _post({"input_audio_url": url, "is_async": False}, A)

    assert resp.status_code == 404
    assert env["executed"] == []


@pytest.mark.parametrize(
    "path",
    [
        f"{USER_A}/x:{USER_B}/trk-b.wav",
        f"audio-originals:{USER_B}/trk-b.wav",
        f"{USER_A}/%2e%2e/{USER_B}/trk-b.wav",
        f"{USER_A}/..%2F{USER_B}/trk-b.wav",
        f"{USER_A}\\..\\{USER_B}\\trk-b.wav",
    ],
)
def test_storage_path_that_the_download_would_rewrite_is_404(
    env: dict[str, Any], path: str
) -> None:
    # The download strips everything before the first ':' and the storage
    # server may decode '%' or treat '\\' as a separator.
    resp = _post({"input_audio_url": None, "input_storage_path": path}, A)

    assert resp.status_code == 404
    assert env["executed"] == []


@pytest.mark.parametrize(
    "url",
    [
        f"HTTP://x/{USER_B}/trk-b.wav",
        f"Https://x/{USER_B}/trk-b.wav",
        f" http://x/{USER_B}/trk-b.wav",
        f"\thttps://x/{USER_B}/trk-b.wav",
        f"http://x/\t{USER_B}/trk-b.wav",
    ],
)
def test_audio_url_the_worker_would_not_treat_as_http_is_404(
    env: dict[str, Any], url: str
) -> None:
    # The worker's http check is case-sensitive and does not strip: any other
    # spelling is read as a storage path, so the exact string must be checked.
    resp = _post({"input_audio_url": url, "is_async": False}, A)

    assert resp.status_code == 404
    assert env["executed"] == []


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/a.wav",
        "https://localhost/a.wav",
        "https://example.com/a.wav",
    ],
)
def test_authenticated_caller_cannot_submit_an_unsafe_audio_url(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any], url: str
) -> None:
    monkeypatch.setattr(jobs_mod, "validate_safe_url", real_validate_safe_url)

    resp = _post({"input_audio_url": url, "is_async": False}, A)

    assert resp.status_code == 404, resp.text
    assert env["executed"] == []
    assert env["store"]._jobs == {}


@pytest.mark.parametrize(
    "path",
    [
        f"//{USER_A}/{USER_B}/trk-b.wav",
        f"/{USER_A}/trk-a.wav",
        f" {USER_A}/trk-a.wav",
        f"{USER_A}/trk-a.wav ",
        # yarl deletes tab/newline/CR, turning these segments into '..'.
        f"{USER_A}/.\t./{USER_B}/trk-b.wav",
        f"{USER_A}/.\n./{USER_B}/trk-b.wav",
        f"{USER_A}/..\r/{USER_B}/trk-b.wav",
        f"{USER_A}/trk\x00a.wav",
        f"{USER_A}/trk\x7fa.wav",
    ],
)
def test_storage_path_not_read_verbatim_is_404(env: dict[str, Any], path: str) -> None:
    # storage3 parses a leading '//' as a URL host and drops it, so the path
    # read would not be the path checked. Only the exact relative form passes.
    resp = _post({"input_audio_url": None, "input_storage_path": path}, A)

    assert resp.status_code == 404
    assert env["executed"] == []


def test_failed_owner_lookup_fails_closed(env: dict[str, Any]) -> None:
    env["fail"] = True

    resp = _post({"is_async": True}, A)
    assert resp.status_code == 503

    # An anonymous caller is stopped by the mutation allowlist first.
    resp = _post({"is_async": True})
    assert resp.status_code == 404
    assert resp.json()["detail"] == ANONYMOUS_OPERATION_DENIED
    assert env["executed"] == []
    assert env["store"]._jobs == {}


@pytest.mark.parametrize(
    "row", [["not", "a", "row"], {"user_id": None}, {"user_id": ""}]
)
def test_unreadable_track_row_never_grants_access(
    env: dict[str, Any], row: Any
) -> None:
    env["tracks"][TRACK_A] = row

    for headers in (A, {}):
        resp = _post({"is_async": True}, headers)
        assert resp.status_code in (404, 503)
    assert env["executed"] == []


def test_real_token_without_a_server_client_fails_closed(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]
) -> None:
    def _client(token: str | None = None) -> Any:
        # The token validates, but no server client exists to read ``tracks``.
        return _FakeClient({}) if token else None

    monkeypatch.setattr(supabase_client, "get_supabase_client", _client)

    resp = _post({"is_async": True}, A)

    assert resp.status_code == 503
    assert env["executed"] == []
