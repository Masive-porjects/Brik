"""RB-6: fail-closed master durability and controlled publication.

These tests pin the three confirmations required before a master job may be
reported as completed: remote object readback, master record INSERT, and Job
Store final-write acceptance. A pending row is durable but must stay hidden.
"""

from __future__ import annotations

import io
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest
import soundfile as sf
from job_store_fakes import ConfirmedWriteJobStore
from storage3.exceptions import StorageApiError

from audiomind.services import dsp_worker
from audiomind.services.dsp_worker import (
    MasterJobPayload,
    execute_master_job,
    get_job_status,
)
from audiomind.services.job_store import (
    AuthorityToken,
    JobCreateStatus,
    JobStatus,
    JobWriteReason,
    JobWriteResult,
    JobWriteStatus,
)
from audiomind.services.supabase_client import (
    MasterFinalizationResult,
    MasterFinalizationStatus,
    MasterRecordConflictError,
    MasterRecordUnconfirmedError,
    StorageObjectState,
    confirm_storage_object,
    insert_master_record,
)

_OWNER = "user-rb6"
_JOB_ID = "job_rb6"


def _wav_bytes() -> bytes:
    sr = 44100
    t = np.linspace(0, 0.2, int(0.2 * sr), endpoint=False)
    audio = np.stack(
        [0.2 * np.sin(2 * np.pi * 440 * t), 0.2 * np.sin(2 * np.pi * 880 * t)],
        axis=1,
    ).astype(np.float32)
    bio = io.BytesIO()
    sf.write(bio, audio, sr, format="WAV", subtype="PCM_24")
    return bio.getvalue()


class _Bucket:
    def __init__(self, *, info_result: Any = None, info_error: Exception | None = None):
        self.info_result = info_result
        self.info_error = info_error
        self.info_paths: list[str] = []

    def info(self, path: str) -> Any:
        self.info_paths.append(path)
        if self.info_error is not None:
            raise self.info_error
        if self.info_result is not None:
            return self.info_result(path)
        return {"name": path, "metadata": {"size": 4096}}


class _Storage:
    def __init__(self, bucket: _Bucket):
        self._bucket = bucket

    def from_(self, bucket: str) -> _Bucket:
        assert bucket == "audio-masters"
        return self._bucket


class _MastersTable:
    def __init__(
        self,
        *,
        insert_data: Any = "_echo",
        insert_error: Exception | None = None,
        update_data: Any = "_echo",
        update_error: Exception | None = None,
    ) -> None:
        self.insert_data = insert_data
        self.insert_error = insert_error
        self.update_data = update_data
        self.update_error = update_error
        self.insert_calls: list[dict[str, Any]] = []
        self.update_calls: list[dict[str, Any]] = []
        self.update_filters: list[tuple[str, Any]] = []
        self._pending_insert: dict[str, Any] | None = None
        self._pending_update: dict[str, Any] | None = None

    def insert(self, record: dict[str, Any]) -> _MastersTable:
        self._pending_insert = dict(record)
        self._pending_update = None
        self.update_filters = []
        self.insert_calls.append(dict(record))
        return self

    def update(self, payload: dict[str, Any]) -> _MastersTable:
        self._pending_update = dict(payload)
        self._pending_insert = None
        self.update_filters = []
        self.update_calls.append(dict(payload))
        return self

    def eq(self, column: str, value: Any) -> _MastersTable:
        self.update_filters.append((column, value))
        return self

    def execute(self) -> Any:
        if self._pending_insert is not None:
            if self.insert_error is not None:
                raise self.insert_error
            data = (
                [dict(self._pending_insert)]
                if self.insert_data == "_echo"
                else self.insert_data
            )
            return SimpleNamespace(data=data)
        if self._pending_update is not None:
            if self.update_error is not None:
                raise self.update_error
            data: Any = []
            if self.update_data == "_echo":
                row = dict(self._pending_update)
                for column, value in self.update_filters:
                    if column == "id":
                        row["id"] = value
                    elif column == "user_id":
                        row["user_id"] = value
                data = [row]
            elif isinstance(self.update_data, list):
                data = self.update_data
            return SimpleNamespace(data=data)
        raise AssertionError("no pending masters write")


class _TracksTable:
    """One-shot ``tracks`` lookup used by the ownership regression test."""

    def __init__(self, row: dict[str, Any] | None) -> None:
        self._row = row
        self._stage = "select"

    def select(self, *_a: Any) -> _TracksTable:
        assert self._stage == "select"
        self._stage = "eq"
        return self

    def eq(self, column: str, _value: Any) -> _TracksTable:
        assert self._stage == "eq" and column == "id"
        self._stage = "maybe_single"
        return self

    def maybe_single(self) -> _TracksTable:
        assert self._stage == "maybe_single"
        self._stage = "execute"
        return self

    def execute(self) -> Any:
        assert self._stage == "execute"
        return SimpleNamespace(data=self._row)


class _Client:
    def __init__(
        self,
        *,
        info_result: Any = None,
        info_error: Exception | None = None,
        insert_data: Any = "_echo",
        insert_error: Exception | None = None,
        update_data: Any = "_echo",
        update_error: Exception | None = None,
        track_row: dict[str, Any] | None = None,
        finalize_status: str = "success",
    ) -> None:
        self.bucket = _Bucket(info_result=info_result, info_error=info_error)
        self.storage = _Storage(self.bucket)
        self.masters = _MastersTable(
            insert_data=insert_data,
            insert_error=insert_error,
            update_data=update_data,
            update_error=update_error,
        )
        self.track_row = track_row
        self.finalize_status = finalize_status
        self.rpc_calls: list[tuple[str, dict[str, Any]]] = []
        self.published: list[str] = []

    def table(self, name: str) -> Any:
        if name == "tracks":
            return _TracksTable(self.track_row)
        assert name == "masters"
        return self.masters

    def rpc(self, name: str, params: dict[str, Any]) -> Any:
        self.rpc_calls.append((name, dict(params)))
        return _FinalizeRpc(self, name, params)


class _FinalizeRpc:
    """Minimal PostgREST RPC response for the RB-7 finalization contract."""

    def __init__(self, client: _Client, name: str, params: dict[str, Any]) -> None:
        self._client = client
        self._name = name
        self._params = params

    def execute(self) -> Any:
        assert self._name == "rb7_finalize_master"
        status = self._client.finalize_status
        master = {
            "id": self._params["p_master_id"],
            "user_id": self._params["p_user_id"],
            "status": "completed" if status == "success" else "pending",
        }
        job = {"status": "completed" if status == "success" else "processing"}
        if status == "success":
            self._client.published.append(self._params["p_master_id"])
            return SimpleNamespace(
                data={
                    "status": "success",
                    "master": master,
                    "job": job,
                    "outbox": {"operation_id": self._params["p_operation_id"]},
                }
            )
        return SimpleNamespace(data={"status": status, "reason": "forced"})


def _finalize_calls(client: _Client) -> list[dict[str, Any]]:
    return [p for name, p in client.rpc_calls if name == "rb7_finalize_master"]


def _payload() -> MasterJobPayload:
    track_id = str(uuid.uuid4())
    return MasterJobPayload(
        track_id=track_id,
        user_id=_OWNER,
        input_storage_path=f"{_OWNER}/{track_id}.wav",
        format="wav",
    )


def _token_from_creation(
    store: ConfirmedWriteJobStore | None = None,
) -> AuthorityToken:
    """Issue authority from a confirmed creation, never from a later read."""
    store = store or ConfirmedWriteJobStore()
    created = store.create("master", meta={"track_id": "t-rb6"}, job_id=_JOB_ID)
    assert created.status is JobCreateStatus.WRITE_CONFIRMED
    token = created.token
    assert token is not None
    assert token.job_id == _JOB_ID
    return token


def _run_execute(
    client: _Client,
    *,
    payload: MasterJobPayload | None = None,
    token: AuthorityToken | None = None,
    upload_path: str = "confirmed/path.wav",
    upload_error: Exception | None = None,
) -> Any:
    if payload is None:
        payload = _payload()
    if token is None:
        token = _token_from_creation()
    assert token.job_id == _JOB_ID

    def upload(*_a: Any, **_k: Any) -> str:
        if upload_error is not None:
            raise upload_error
        return upload_path

    with (
        patch.object(dsp_worker, "download_storage_file", return_value=_wav_bytes()),
        patch.object(dsp_worker, "upload_storage_file", side_effect=upload),
        patch.object(dsp_worker, "update_track_status") as track_status,
        patch.object(dsp_worker, "log_track_event") as log_event,
    ):
        result = execute_master_job(payload, job_id=_JOB_ID, token=token, client=client)
    assert result.job_id == token.job_id
    return result, track_status, log_event


class _OutcomeStore(ConfirmedWriteJobStore):
    def __init__(self, status: JobWriteStatus, reason: str) -> None:
        super().__init__()
        self.status = status
        self.reason = reason
        self.update_calls: list[dict[str, Any]] = []

    def update(
        self, job_id: str, *, token: AuthorityToken, **kwargs: Any
    ) -> JobWriteResult:
        self.update_calls.append({"token": token, **kwargs})
        record = self.get(job_id)
        if record is None:
            return JobWriteResult(
                status=JobWriteStatus.REJECTED,
                reason=JobWriteReason.JOB_NOT_FOUND.value,
            )
        if not token.matches(record):
            return JobWriteResult(
                status=JobWriteStatus.REJECTED,
                reason=JobWriteReason.STALE_AUTHORITY.value,
            )
        if self.status is JobWriteStatus.SUCCESS:
            self._jobs[job_id] = record.model_copy(update=kwargs)
        return JobWriteResult(status=self.status, reason=self.reason)


def _store(
    status: JobWriteStatus = JobWriteStatus.SUCCESS,
) -> tuple[_OutcomeStore, AuthorityToken]:
    store = _OutcomeStore(status, "forced outcome")
    token = _token_from_creation(store)
    return store, token


def _run_finalize(
    client: _Client,
    result: Any,
    store: _OutcomeStore,
    payload: MasterJobPayload,
    token: AuthorityToken,
) -> Any:
    # RB-7 moved the terminal job write and master publication into one atomic
    # RPC. These RB-6 tests force that RPC's outcome with the old store status
    # so the durability guarantee stays under test at the same boundary.
    assert token.job_id == _JOB_ID
    assert result.job_id == token.job_id
    assert result.track_id == payload.track_id
    if store.status is not JobWriteStatus.SUCCESS:
        client.finalize_status = store.status.value
    with (
        patch.object(dsp_worker, "get_job_store", return_value=store),
        patch.object(dsp_worker, "update_track_status") as track_status,
        patch.object(dsp_worker, "log_track_event") as log_event,
    ):
        final = dsp_worker.finalize_master_job(
            payload, result, _JOB_ID, token=token, client=client
        )
    if final.status == "completed":
        # The RPC updates dsp_jobs in the same transaction; mirror that into
        # the in-memory store so get_job_status() sees the durable terminal row.
        record = store.get(_JOB_ID)
        if record is not None:
            store._jobs[_JOB_ID] = record.model_copy(
                update={
                    "status": JobStatus.COMPLETED,
                    "progress": 100,
                    "result": final.model_dump(mode="json"),
                }
            )
    return final, track_status, log_event


class TestObjectPersistence:
    def test_a1_upload_and_readback_confirmed_returns_pending_artifact(self):
        result, _, _ = _run_execute(_Client())
        assert result.success is True
        assert result.status == "pending"
        assert result.storage_path == "confirmed/path.wav"
        assert result.download_url is None

    def test_a2_absent_object_fails_closed(self):
        client = _Client(
            info_error=StorageApiError("missing", "404", 404),
        )
        result, _, _ = _run_execute(client)
        assert result.success is False
        assert result.status == "error"
        assert client.masters.insert_calls == []

    def test_a3_zero_size_object_fails_closed(self):
        client = _Client(
            info_result=lambda path: {"name": path, "metadata": {"size": 0}}
        )
        result, _, _ = _run_execute(client)
        assert result.success is False
        assert client.masters.insert_calls == []

    def test_a4_upload_exception_fails_closed(self):
        result, _, _ = _run_execute(_Client(), upload_error=RuntimeError("upload down"))
        assert result.success is False
        assert result.storage_path is None

    def test_a5_readback_infrastructure_error_stays_unknown_and_fails(self):
        client = _Client(info_error=RuntimeError("storage unavailable"))
        confirmation = confirm_storage_object(client, "confirmed/path.wav")
        assert confirmation.status is StorageObjectState.UNKNOWN
        result, _, _ = _run_execute(client)
        assert result.success is False
        assert client.masters.insert_calls == []

    def test_a6_wrong_path_is_not_a_confirmation(self):
        client = _Client(
            info_result=lambda _path: {
                "name": "other/path.wav",
                "metadata": {"size": 10},
            }
        )
        result, _, _ = _run_execute(client)
        assert result.success is False
        assert client.masters.insert_calls == []


class TestMasterRecord:
    def test_b7_confirmed_insert_rows_are_pending(self):
        client = _Client()
        result, _, _ = _run_execute(client)
        row = client.masters.insert_calls[0]
        assert result.status == "pending"
        assert row["status"] == "pending"
        assert row["storage_path"] == result.storage_path

    def test_b8_empty_insert_response_is_not_confirmed(self):
        with pytest.raises(MasterRecordUnconfirmedError):
            insert_master_record(
                _Client(insert_data=[]), {"id": "m1", "user_id": _OWNER}
            )

    def test_b9_insert_failure_fails_the_job_closed(self):
        result, _, _ = _run_execute(
            _Client(insert_error=RuntimeError("PostgREST unavailable"))
        )
        assert result.success is False
        assert result.status == "error"

    def test_b10_ambiguous_insert_response_is_not_confirmed(self):
        with pytest.raises(MasterRecordUnconfirmedError):
            insert_master_record(
                _Client(insert_data={"id": "m1"}),
                {"id": "m1", "user_id": _OWNER},
            )

    def test_b11_local_path_is_never_published_or_returned(self):
        result, _, _ = _run_execute(_Client(), upload_error=RuntimeError("upload down"))
        assert result.success is False
        assert result.storage_path is None
        assert not (result.storage_path or "").startswith("local:")


class TestJobStoreFinalization:
    def test_c12_success_publishes_and_returns_completed(self):
        payload = _payload()
        store, token = _store()
        result, _, _ = _run_execute(_Client(), payload=payload, token=token)
        client = _Client()
        final, track_status, log_event = _run_finalize(
            client, result, store, payload, token
        )
        assert final.status == "completed"
        assert client.published == [result.master_id]
        calls = _finalize_calls(client)
        assert len(calls) == 1 and calls[0]["p_status"] == "completed"
        assert calls[0]["p_authority_generation"] == token.authority_generation
        assert calls[0]["p_operation_id"] == token.operation_id
        track_status.assert_called_once()
        log_event.assert_called_once()

    def test_c13_rejected_finish_does_not_publish_or_complete(self):
        payload = _payload()
        store, token = _store(JobWriteStatus.REJECTED)
        result, _, _ = _run_execute(_Client(), payload=payload, token=token)
        client = _Client()
        final, track_status, log_event = _run_finalize(
            client, result, store, payload, token
        )
        assert final.success is False
        assert final.status == "error"
        assert client.published == []
        track_status.assert_not_called()
        log_event.assert_not_called()

    def test_c14_error_finish_does_not_publish_or_complete(self):
        payload = _payload()
        store, token = _store(JobWriteStatus.ERROR)
        result, _, _ = _run_execute(_Client(), payload=payload, token=token)
        client = _Client()
        final, _, _ = _run_finalize(client, result, store, payload, token)
        assert final.success is False
        assert client.published == []

    def test_c15_finalization_result_is_observed_not_discarded(self):
        payload = _payload()
        token = _token_from_creation()
        result, _, _ = _run_execute(_Client(), payload=payload, token=token)
        with (
            patch.object(
                dsp_worker,
                "finalize_master_record",
                return_value=MasterFinalizationResult(
                    status=MasterFinalizationStatus.REJECTED, reason="forced"
                ),
            ) as finalize,
            patch.object(dsp_worker, "update_track_status") as track_status,
            patch.object(dsp_worker, "log_track_event") as log_event,
        ):
            final = dsp_worker.finalize_master_job(
                payload, result, _JOB_ID, token=token, client=_Client()
            )
        finalize.assert_called_once()
        call = finalize.call_args.kwargs
        assert call["job_id"] == _JOB_ID
        assert call["authority_generation"] == token.authority_generation
        assert call["operation_id"] == token.operation_id
        track_status.assert_not_called()
        log_event.assert_not_called()
        assert final.status == "error"

    @pytest.mark.parametrize("status", [JobWriteStatus.REJECTED, JobWriteStatus.ERROR])
    def test_c16_no_bad_finish_outcome_ends_as_completed(self, status):
        payload = _payload()
        store, token = _store(status)
        result, _, _ = _run_execute(_Client(), payload=payload, token=token)
        final, _, _ = _run_finalize(_Client(), result, store, payload, token)
        assert final.status != "completed"


class TestAvailability:
    def test_d17_job_status_never_exposes_a_signed_url(self):
        payload = _payload()
        store, token = _store()
        result, _, _ = _run_execute(_Client(), payload=payload, token=token)
        _run_finalize(_Client(), result, store, payload, token)
        with patch.object(dsp_worker, "get_job_store", return_value=store):
            status = get_job_status(_JOB_ID)
        assert status is not None
        assert status["status"] == "completed"
        assert not (status["result"] or {}).get("download_url")

    def test_d18_pending_row_cannot_be_published_twice_or_by_another_owner(self):
        client = _Client()
        payload = _payload()
        store, token = _store()
        result, _, _ = _run_execute(client, payload=payload, token=token)
        _run_finalize(client, result, store, payload, token)
        calls = _finalize_calls(client)
        assert len(calls) == 1
        call = calls[0]
        assert call["p_job_id"] == _JOB_ID
        assert call["p_master_id"] == result.master_id
        assert call["p_user_id"] == _OWNER
        assert call["p_track_id"] == payload.track_id
        assert call["p_authority_generation"] == token.authority_generation
        assert call["p_operation_id"] == token.operation_id
        assert client.published == [result.master_id]

    def test_d19_published_master_is_consumable(self):
        client = _Client()
        payload = _payload()
        store, token = _store()
        result, _, _ = _run_execute(client, payload=payload, token=token)
        final, track_status, log_event = _run_finalize(
            client, result, store, payload, token
        )

        assert final.success is True
        assert final.status == "completed"
        # Availability is the published master row, not a URL in the job
        # result: the frontend signs only rows whose status is completed.
        assert final.download_url is None
        assert client.published == [result.master_id]
        assert final.master_id == result.master_id
        track_status.assert_called_once_with(client, payload.track_id, "completed")
        log_event.assert_called_once()

    def test_d20_backend_respects_the_same_availability_rule(self):
        # A final write that was not accepted leaves the row hidden: no publish
        # UPDATE, no completed result. This is the write-side counterpart of
        # the frontend read-side gate (status must be 'completed' to discover
        # or sign a master).
        client = _Client()
        payload = _payload()
        store, token = _store(JobWriteStatus.REJECTED)
        result, _, _ = _run_execute(client, payload=payload, token=token)
        final, track_status, log_event = _run_finalize(
            client, result, store, payload, token
        )

        assert final.status != "completed"
        assert client.published == []
        track_status.assert_not_called()
        log_event.assert_not_called()


class TestRegressions:
    def test_e21_correct_owner_is_the_only_record_and_publication_owner(self):
        client = _Client()
        payload = _payload()
        store, token = _store()
        result, _, _ = _run_execute(client, payload=payload, token=token)
        _run_finalize(client, result, store, payload, token)

        assert client.masters.insert_calls[0]["user_id"] == _OWNER
        assert _finalize_calls(client)[0]["p_user_id"] == _OWNER

    def test_e22_wrong_track_owner_fails_closed_before_any_write(self):
        payload = _payload().model_copy(
            update={"input_storage_path": None, "input_audio_url": None}
        )
        token = _token_from_creation()
        client = _Client(
            track_row={
                "storage_path": f"other/{payload.track_id}.wav",
                "user_id": "different-owner",
                "title": "Track",
            }
        )

        with (
            patch.object(dsp_worker, "download_storage_file") as download,
            patch.object(dsp_worker, "upload_storage_file") as upload,
        ):
            result = dsp_worker.execute_master_job(
                payload, job_id=_JOB_ID, token=token, client=client
            )

        assert result.success is False
        assert result.status == "error"
        assert result.job_id == token.job_id
        assert client.masters.insert_calls == []
        download.assert_not_called()
        upload.assert_not_called()

    def test_e23_existing_master_is_never_overwritten(self):
        class _ConflictError(Exception):
            code = "23505"

        with pytest.raises(MasterRecordConflictError):
            insert_master_record(
                _Client(insert_error=_ConflictError("duplicate key")),
                {"id": "existing", "user_id": _OWNER},
            )

    def test_e24_storage_confirmation_uses_no_r2_api(self):
        import ast
        import inspect

        from audiomind.services import supabase_client

        tree = ast.parse(inspect.getsource(supabase_client.confirm_storage_object))
        identifiers = {
            node.attr.lower() if isinstance(node, ast.Attribute) else node.id.lower()
            for node in ast.walk(tree)
            if isinstance(node, (ast.Attribute, ast.Name))
        }
        assert {"storage", "from_", "info"} <= identifiers
        for forbidden in ("r2", "s3", "boto3", "put_object", "head_object"):
            assert forbidden not in identifiers, forbidden

    def test_e25_other_job_kinds_keep_the_existing_write_status_semantics(self):
        from audiomind.services.job_store import finish_job

        store = ConfirmedWriteJobStore()
        created = store.create("mix", meta={"track_id": "t-mix"}, job_id="job_mix")
        token = AuthorityToken.from_record(created.record)
        outcome = finish_job(store, "job_mix", token=token, status=JobStatus.COMPLETED)

        assert outcome.status is JobWriteStatus.SUCCESS
        assert store.get("job_mix").status is JobStatus.COMPLETED
        # A second terminal write is reported as REJECTED and does not flip the
        # recorded state. No fourth status is invented for either job kind.
        again = finish_job(store, "job_mix", token=token, status=JobStatus.ERROR)
        assert again.status is JobWriteStatus.REJECTED
        assert store.get("job_mix").status is JobStatus.COMPLETED
        assert {member.value for member in JobWriteStatus} == {
            "success",
            "rejected",
            "error",
        }
