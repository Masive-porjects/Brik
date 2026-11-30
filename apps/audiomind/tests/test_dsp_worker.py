"""Tests for the stateless DSP mastering worker and jobs API (Fase 6)."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient
from job_store_fakes import ConfirmedWriteJobStore

from audiomind.api import jobs as jobs_mod
from audiomind.api.auth import DEV_USER_ID
from audiomind.api.errors import public_error_detail
from audiomind.main import app
from audiomind.models.audio import MasteringParameters
from audiomind.services import dsp_worker as dsp_worker_module
from audiomind.services import supabase_client
from audiomind.services.dsp_worker import (
    MasterJobPayload,
    MasterJobResult,
    build_job_parameters,
    execute_master_job,
    finalize_master_job,
)
from audiomind.services.job_store import AuthorityToken, set_job_store
from audiomind.services.supabase_client import (
    MasterFinalizationResult,
    MasterFinalizationStatus,
)


def _test_token(job_id: str = "job_strict") -> AuthorityToken:
    """A syntactically valid authority for tests that target DSP/ownership, not fencing."""
    return AuthorityToken(job_id, 1, "00000000-0000-0000-0000-000000000000")


def _create_synthetic_wav_bytes(duration_sec: float = 0.5, sr: int = 44100) -> bytes:
    """Create in-memory bytes of a valid stereo WAV audio file."""
    import io

    rng = np.random.default_rng(42)
    samples = int(duration_sec * sr)
    # Stereo sinusoidal signal + gentle noise
    t = np.linspace(0, duration_sec, samples, endpoint=False)
    left = 0.2 * np.sin(2 * np.pi * 440 * t) + rng.normal(0, 0.02, samples)
    right = 0.2 * np.sin(2 * np.pi * 880 * t) + rng.normal(0, 0.02, samples)
    audio = np.stack([left, right], axis=1).astype(np.float32)

    bio = io.BytesIO()
    sf.write(bio, audio, sr, format="WAV", subtype="PCM_24")
    return bio.getvalue()


class TestBuildJobParameters:
    def test_preset_mapping(self):
        payload = MasterJobPayload(
            track_id=str(uuid.uuid4()),
            preset_id="fuego",
        )
        params = build_job_parameters(payload)
        assert params.compression_ratio == 4.0
        assert params.limiter_ceiling_db == -1.0
        assert params.output_bit_depth == 24

    def test_platform_target_override(self):
        payload = MasterJobPayload(
            track_id=str(uuid.uuid4()),
            preset_id="universal",
            platform_target="apple_music",
        )
        params = build_job_parameters(payload)
        assert params.target_lufs_db == -16.0
        assert params.limiter_ceiling_db == -1.0

    def test_user_parameter_overrides(self):
        payload = MasterJobPayload(
            track_id=str(uuid.uuid4()),
            preset_id="cinta",
            parameters=MasteringParameters(saturation_drive_db=5.5),
        )
        params = build_job_parameters(payload)
        assert params.saturation_drive_db == 5.5


class TestExecuteMasterJob:
    def test_missing_source_fails_gracefully(self):
        payload = MasterJobPayload(
            track_id=str(uuid.uuid4()),
            user_id=str(uuid.uuid4()),
        )
        result = execute_master_job(payload, client=None, token=_test_token())
        assert result.success is False
        assert result.status == "error"
        assert "No input audio source" in (result.error or "")

    @patch("audiomind.services.dsp_worker.download_storage_file")
    @patch("audiomind.services.dsp_worker.upload_storage_file")
    @patch("audiomind.services.dsp_worker.insert_master_record")
    @patch("audiomind.services.dsp_worker.update_track_status")
    @patch("audiomind.services.dsp_worker.log_track_event")
    def test_execute_master_job_success(
        self,
        mock_log,
        mock_track_status,
        mock_save_master,
        mock_upload,
        mock_download,
    ):
        wav_bytes = _create_synthetic_wav_bytes(0.3)
        mock_download.return_value = wav_bytes
        mock_upload.return_value = "audio-masters/test_user/test_track/master_123.wav"

        mock_client = MagicMock()
        # RB-6: upload must be proved by a real Storage info() readback.
        mock_client.storage.from_().info.side_effect = lambda path: {
            "name": path,
            "metadata": {"size": 4096},
        }
        mock_save_master.side_effect = lambda _client, record: dict(record)

        track_id = str(uuid.uuid4())
        user_id = str(uuid.uuid4())
        payload = MasterJobPayload(
            track_id=track_id,
            user_id=user_id,
            input_storage_path=f"{user_id}/{track_id}.wav",
            preset_id="natural",
            platform_target="spotify",
            format="wav",
        )

        result = execute_master_job(payload, client=mock_client, token=_test_token())

        assert result.success is True
        # RB-6: the durable row is pending until the Job Store accepts the
        # final write; availability is granted by finalize_master_job().
        assert result.status == "pending"
        assert result.track_id == track_id
        assert result.storage_path == (
            "audio-masters/test_user/test_track/master_123.wav"
        )

        assert result.metrics is not None
        assert result.metrics.integrated_lufs is not None
        assert result.metrics.true_peak_db is not None
        # No signed URL is carried in the job result: availability is a
        # separate, publication-gated read path.
        assert result.download_url is None

        mock_download.assert_called_once()
        mock_upload.assert_called_once()
        mock_save_master.assert_called_once()
        # publish / track status / event belong to finalization, not execution.
        mock_track_status.assert_not_called()
        mock_log.assert_not_called()


class TestJobsApiEndpoints:
    @pytest.fixture(autouse=True)
    def _confirmed_store(self):
        """Async submits dispatch only after a durably confirmed creation.

        The plain in-memory store answers ``CREATED_LOCAL`` on purpose, so the
        endpoint refuses with a 503 before queueing anything.
        """
        set_job_store(ConfirmedWriteJobStore())
        yield
        set_job_store(None)

    @pytest.fixture
    def client(self, monkeypatch):
        """Use a verified test identity; ownership/DNS are tested elsewhere."""

        class _Auth:
            def get_user(self, token):
                return SimpleNamespace(user=SimpleNamespace(id=DEV_USER_ID))

        fake_client = SimpleNamespace(auth=_Auth())
        monkeypatch.setattr(
            supabase_client, "get_supabase_client", lambda *_a, **_k: fake_client
        )
        monkeypatch.setattr(jobs_mod, "_authorize_master_payload", lambda *_a, **_k: None)
        test_client = TestClient(app)
        test_client.headers["Authorization"] = "Bearer phase1-test"
        return test_client

    def test_jobs_health(self, client):
        resp = client.get("/api/jobs/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["subsystem"] == "dsp-worker"

    @patch("audiomind.api.jobs.finalize_master_job")
    @patch("audiomind.api.jobs.execute_master_job")
    def test_submit_master_job_sync(self, mock_exec, mock_finalize, client):
        track_id = str(uuid.uuid4())
        mock_exec.return_value = MasterJobResult(
            success=True,
            job_id="job_test123",
            track_id=track_id,
            master_id="master_abc",
            status="pending",
            storage_path="audio-masters/test.wav",
        )
        mock_finalize.return_value = mock_exec.return_value.model_copy(
            update={"status": "completed"}
        )

        resp = client.post(
            "/api/jobs/master",
            json={
                "track_id": track_id,
                "input_audio_url": "https://example.com/audio.wav",
                "preset_id": "universal",
                "is_async": False,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["job_id"] == "job_test123"
        assert data["status"] == "completed"

    @patch("audiomind.api.jobs.execute_master_job")
    def test_submit_master_job_reports_pipeline_failure(self, mock_exec, client):
        """A failed mastering pipeline is a 500 with the generic public detail.

        The worker's own reason (e.g. the missing-input case) stays an internal
        diagnostic; the client only ever sees the sanitized body.
        """
        track_id = str(uuid.uuid4())
        mock_exec.return_value = MasterJobResult(
            success=False,
            job_id="job_fail123",
            track_id=track_id,
            master_id="",
            status="error",
            error=f"No input audio source provided or found for track {track_id}",
        )

        resp = client.post(
            "/api/jobs/master",
            json={
                "track_id": track_id,
                "preset_id": "universal",
                "is_async": False,
            },
        )

        assert resp.status_code == 500
        assert resp.json()["detail"] == public_error_detail()

    @patch("audiomind.api.jobs.execute_master_job")
    def test_submit_master_job_reports_exception(self, mock_exec, client):
        """An exception becomes a generic 500 body; the detail never echoes it."""
        mock_exec.side_effect = RuntimeError("ffmpeg exploded")

        resp = client.post(
            "/api/jobs/master",
            json={
                "track_id": str(uuid.uuid4()),
                "input_audio_url": "https://example.com/audio.wav",
                "is_async": False,
            },
        )

        assert resp.status_code == 500
        assert resp.json()["detail"] == public_error_detail()

    @patch("audiomind.api.jobs.run_async_master_job")
    def test_submit_master_job_async(self, mock_async_run, client):

        track_id = str(uuid.uuid4())
        resp = client.post(
            "/api/jobs/master",
            json={
                "track_id": track_id,
                "input_audio_url": "https://example.com/audio.wav",
                "preset_id": "fuego",
                "is_async": True,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "processing"
        assert "job_id" in data
        assert data["track_id"] == track_id

    def test_get_master_job_not_found(self, client):
        resp = client.get("/api/jobs/master/job_nonexistent_999")
        assert resp.status_code == 404


class UnexpectedCall(BaseException):
    """Tripwire for any interaction the strict doubles did not authorize.

    Derived from BaseException, not Exception, because production wraps some
    I/O boundaries in ``except Exception: pass``; an Exception-derived signal
    could be silently swallowed there.
    """


class WriteLedger:
    """Attempt and completion record for every worker I/O boundary."""

    _TRACKED = (
        "download",
        "upload",
        "info",
        "insert",
        "publish",
        "status",
        "event",
        "signed_url",
        "process_audio",
        "track_lookup",
    )
    _SENSITIVE = ("upload", "insert", "status", "event")

    def __init__(self):
        for name in self._TRACKED:
            setattr(self, name, [])
        self.completed = {name: [] for name in self._TRACKED}

    def attempt(self, name, **details):
        """Register the intent BEFORE the operation is executed."""
        if name not in self._TRACKED:
            raise UnexpectedCall(f"untracked ledger operation: {name}")
        entry = dict(details)
        getattr(self, name).append(entry)
        return entry

    def complete(self, name, entry):
        self.completed[name].append(dict(entry))

    @property
    def sensitive(self):
        """Only the ownership-sensitive write families that were attempted."""
        return {
            name: list(getattr(self, name))
            for name in self._SENSITIVE
            if getattr(self, name)
        }

    @property
    def dsp_started(self):
        return bool(self.download or self.process_audio)


def _require_exact_kwargs(kwargs, expected, operation):
    if set(kwargs) != set(expected):
        raise UnexpectedCall(
            f"{operation}: kwargs {sorted(kwargs)} != expected {sorted(expected)}"
        )


class _StrictQuery:
    """One-shot PostgREST query chain with an enforced call order."""

    _COLUMNS = "storage_path, user_id, title"

    def __init__(self, ledger, track_row, lookup_error):
        self._ledger = ledger
        self._track_row = track_row
        self._lookup_error = lookup_error
        self._stage = "select"

    def _advance(self, expected, next_stage):
        if self._stage != expected:
            raise UnexpectedCall(
                f"query out of order: expected {expected!r}, got {self._stage!r}"
            )
        self._stage = next_stage
        return self

    def select(self, columns):
        if columns != self._COLUMNS:
            raise UnexpectedCall(f"unexpected select columns: {columns!r}")
        return self._advance("select", "eq")

    def eq(self, column, value):
        if column != "id":
            raise UnexpectedCall(f"unexpected eq column: {column!r}")
        self._ledger.attempt("track_lookup", column=column, value=value)
        return self._advance("eq", "maybe_single")

    def maybe_single(self):
        return self._advance("maybe_single", "execute")

    def execute(self):
        self._advance("execute", "done")
        if self._lookup_error is not None:
            raise self._lookup_error
        return SimpleNamespace(data=self._track_row)

    def __getattr__(self, name):
        raise UnexpectedCall(f"unexpected query attribute: {name!r}")


class _StrictBucket:
    def __init__(self, ledger):
        self._ledger = ledger

    def info(self, path):
        if not isinstance(path, str):
            raise UnexpectedCall("info expects (str path)")
        entry = self._ledger.attempt("info", path=path)
        self._ledger.complete("info", entry)
        return {"name": path, "metadata": {"size": 4096}}

    def create_signed_url(self, path, ttl):
        if not isinstance(path, str) or not isinstance(ttl, int):
            raise UnexpectedCall("create_signed_url expects (str path, int ttl)")
        self._ledger.attempt("signed_url", path=path, ttl=ttl)
        return {"signedURL": "https://signed.example.com/master.wav"}

    def __getattr__(self, name):
        raise UnexpectedCall(f"unexpected storage bucket attribute: {name!r}")


class _StrictStorage:
    def __init__(self, ledger):
        self._ledger = ledger

    def from_(self, bucket):
        if not isinstance(bucket, str) or not bucket:
            raise UnexpectedCall(f"unexpected storage bucket: {bucket!r}")
        return _StrictBucket(self._ledger)

    def __getattr__(self, name):
        raise UnexpectedCall(f"unexpected storage attribute: {name!r}")


class StrictClient:
    """Explicit Supabase double: only the two production call sites exist."""

    def __init__(self, ledger, *, track_row=None, lookup_error=None):
        self._ledger = ledger
        self._track_row = track_row
        self._lookup_error = lookup_error
        self.storage = _StrictStorage(ledger)

    def table(self, name):
        if name != "tracks":
            raise UnexpectedCall(f"unexpected table: {name!r}")
        return _StrictQuery(self._ledger, self._track_row, self._lookup_error)

    def __getattr__(self, name):
        raise UnexpectedCall(f"unexpected client attribute: {name!r}")


@contextmanager
def _strict_master_io(ledger, *, audio_bytes=None):
    """Patch worker I/O with strict callables; keep the real DSP engine."""
    wav_bytes = audio_bytes or _create_synthetic_wav_bytes(0.3)
    real_process_audio = dsp_worker_module.process_audio

    def download(*args, **kwargs):
        if args:
            raise UnexpectedCall("download_storage_file: positional args")
        _require_exact_kwargs(
            kwargs, ("source", "bucket", "client"), "download_storage_file"
        )
        entry = ledger.attempt(
            "download", source=kwargs["source"], bucket=kwargs["bucket"]
        )
        ledger.complete("download", entry)
        return wav_bytes

    def upload(*args, **kwargs):
        if args:
            raise UnexpectedCall("upload_storage_file: positional args")
        _require_exact_kwargs(
            kwargs,
            ("file_bytes", "destination_path", "bucket", "content_type", "client"),
            "upload_storage_file",
        )
        entry = ledger.attempt(
            "upload",
            destination_path=kwargs["destination_path"],
            bucket=kwargs["bucket"],
            content_type=kwargs["content_type"],
            file_size=len(kwargs["file_bytes"]),
        )
        ledger.complete("upload", entry)
        return f"audio-masters/{kwargs['destination_path']}"

    def insert(*args, **kwargs):
        if kwargs or len(args) != 2:
            raise UnexpectedCall("insert_master_record expects (client, record)")
        record = args[1]
        entry = ledger.attempt(
            "insert", user_id=record.get("user_id"), track_id=record.get("track_id")
        )
        ledger.complete("insert", entry)
        # RB-6: the INSERT response must prove the row exists.
        return dict(record)

    def status(*args, **kwargs):
        if kwargs or len(args) != 3:
            raise UnexpectedCall(
                "update_track_status expects (client, track_id, status)"
            )
        entry = ledger.attempt("status", track_id=args[1], status=args[2])
        ledger.complete("status", entry)

    def event(*args, **kwargs):
        if len(args) != 1:
            raise UnexpectedCall("log_track_event expects (client, **kwargs)")
        _require_exact_kwargs(
            kwargs,
            ("user_id", "track_id", "event_type", "details"),
            "log_track_event",
        )
        entry = ledger.attempt(
            "event", user_id=kwargs["user_id"], event_type=kwargs["event_type"]
        )
        ledger.complete("event", entry)

    def process(*args, **kwargs):
        if args:
            raise UnexpectedCall("process_audio: positional args")
        _require_exact_kwargs(
            kwargs, ("input_path", "output_path", "params"), "process_audio"
        )
        entry = ledger.attempt("process_audio", input_path=str(kwargs["input_path"]))
        result = real_process_audio(*args, **kwargs)
        ledger.complete("process_audio", entry)
        return result

    with (
        patch("audiomind.services.dsp_worker.download_storage_file", new=download),
        patch("audiomind.services.dsp_worker.upload_storage_file", new=upload),
        patch("audiomind.services.dsp_worker.insert_master_record", new=insert),
        patch("audiomind.services.dsp_worker.update_track_status", new=status),
        patch("audiomind.services.dsp_worker.log_track_event", new=event),
        patch("audiomind.services.dsp_worker.process_audio", new=process),
    ):
        yield


def _finalize_strict(payload, result, client, ledger, job_id="job_strict"):
    """Finalize with a confirmed Job Store and strict publication boundary.

    Ownership tests use this after ``execute_master_job`` so the deferred
    availability side effects (publish, track status, event) stay observable
    through the same ledger as the persistence writes.
    """
    store = ConfirmedWriteJobStore()
    created = store.create("master", meta={"track_id": payload.track_id}, job_id=job_id)
    token = AuthorityToken.from_record(created.record)

    def finalize(*args, **kwargs):
        # The client is the sole positional argument; everything else is an
        # explicit keyword so the ownership fields cannot be silently dropped.
        if len(args) != 1 or args[0] is not client:
            raise UnexpectedCall("finalize_master_record client mismatch")
        entry = ledger.attempt(
            "publish", user_id=kwargs["user_id"], master_id=kwargs["master_id"]
        )
        ledger.complete("publish", entry)
        return MasterFinalizationResult(
            status=MasterFinalizationStatus.SUCCESS,
            master_id=kwargs["master_id"],
            job_status="completed",
        )

    with (
        patch("audiomind.services.dsp_worker.get_job_store", return_value=store),
        patch("audiomind.services.dsp_worker.finalize_master_record", new=finalize),
    ):
        return finalize_master_job(payload, result, job_id, token=token, client=client)


class TestMasterOwnershipInvariant:
    """U1: the verified submitter is the sole master-owner authority.

    All I/O boundaries use strict doubles: undeclared calls raise
    ``UnexpectedCall`` instead of being absorbed by a permissive mock.
    """

    USER_A = "user-a"
    USER_B = "user-b"

    @staticmethod
    def _payload(track_id, user_id):
        # No input source on purpose: the worker must resolve it from the
        # track row, the only place the removed backfill could fire.
        return MasterJobPayload(
            track_id=track_id,
            user_id=user_id,
            preset_id="natural",
            format="wav",
        )

    @staticmethod
    def _env(track_row=None, lookup_error=None):
        ledger = WriteLedger()
        client = StrictClient(ledger, track_row=track_row, lookup_error=lookup_error)
        return client, ledger

    @classmethod
    def _owned_row(cls, track_id, owner, storage_path=None):
        return {
            "storage_path": storage_path or f"{owner}/{track_id}.wav",
            "user_id": owner,
            "title": "Track",
        }

    def test_track_owner_mismatch_is_rejected_before_insert(self):
        track_id = str(uuid.uuid4())
        client, ledger = self._env(
            self._owned_row(track_id, self.USER_A, f"{self.USER_B}/{track_id}.wav")
        )
        payload = self._payload(track_id, self.USER_B)

        with _strict_master_io(ledger):
            result = execute_master_job(payload, client=client, token=_test_token())

        assert result.success is False
        assert result.status == "error"
        assert result.error == public_error_detail()
        assert ledger.insert == []
        assert ledger.sensitive == {}
        assert ledger.process_audio == []

    def test_missing_payload_user_id_never_backfills_from_track(self):
        track_id = str(uuid.uuid4())
        client, ledger = self._env(self._owned_row(track_id, self.USER_A))
        payload = self._payload(track_id, None)

        with _strict_master_io(ledger):
            result = execute_master_job(payload, client=client, token=_test_token())

        assert payload.user_id is None
        # RB-6: DSP may run, but without a verified owner nothing durable can
        # be proved, so the job fails closed instead of reporting completed.
        assert result.success is False
        assert result.status == "error"
        assert ledger.insert == []
        assert ledger.event == []
        assert ledger.upload == []
        assert ledger.status == [{"track_id": track_id, "status": "error"}]
        assert ledger.process_audio  # real DSP ran, but nothing was persisted

    def test_unverifiable_track_owner_fails_closed_for_persistent_job(self):
        track_id = str(uuid.uuid4())
        client, ledger = self._env(
            {"storage_path": f"{self.USER_A}/{track_id}.wav", "title": "Track"}
        )
        payload = self._payload(track_id, self.USER_A)

        with _strict_master_io(ledger):
            result = execute_master_job(payload, client=client, token=_test_token())

        assert result.success is False
        assert result.status == "error"
        assert result.error == public_error_detail()
        assert ledger.insert == []
        assert ledger.sensitive == {}

    def test_ownership_failure_emits_no_sensitive_writes(self):
        """A + D: rejection precedes DSP and every sensitive write."""
        track_id = str(uuid.uuid4())
        client, ledger = self._env(
            self._owned_row(track_id, self.USER_A, f"{self.USER_B}/{track_id}.wav")
        )
        payload = self._payload(track_id, self.USER_B)

        with _strict_master_io(ledger):
            result = execute_master_job(payload, client=client, token=_test_token())

        assert result.success is False
        assert result.status == "error"
        assert result.error == public_error_detail()
        assert ledger.sensitive == {}
        assert not any(
            ledger.completed[name] for name in ("upload", "insert", "status", "event")
        )
        assert ledger.download == []
        assert ledger.process_audio == []
        assert not ledger.dsp_started
        assert ledger.track_lookup == [{"column": "id", "value": track_id}]

    def test_matching_submitter_and_track_owner_succeeds(self):
        track_id = str(uuid.uuid4())
        client, ledger = self._env(self._owned_row(track_id, self.USER_A))
        payload = self._payload(track_id, self.USER_A)

        with _strict_master_io(ledger):
            result = execute_master_job(payload, client=client, token=_test_token())
            assert result.success is True
            assert result.status == "pending"
            # Availability side effects happen only after finalization.
            final = _finalize_strict(payload, result, client, ledger)

        assert final.success is True
        assert final.status == "completed"
        assert len(ledger.insert) == 1
        assert len(ledger.publish) == 1
        assert ledger.status == [{"track_id": track_id, "status": "completed"}]
        assert len(ledger.event) == 1
        assert ledger.process_audio  # DSP is real, not a stub

    def test_master_and_event_use_the_same_authoritative_owner(self):
        track_id = str(uuid.uuid4())
        client, ledger = self._env(self._owned_row(track_id, self.USER_A))
        payload = self._payload(track_id, self.USER_A)

        with _strict_master_io(ledger):
            result = execute_master_job(payload, client=client, token=_test_token())
            _finalize_strict(payload, result, client, ledger)

        assert ledger.insert[0]["user_id"] == self.USER_A
        assert ledger.publish[0]["user_id"] == self.USER_A
        assert ledger.event[0]["user_id"] == self.USER_A
        assert ledger.upload[0]["destination_path"].startswith(f"{self.USER_A}/")

    def test_track_lookup_exception_fails_closed_without_dsp_or_writes(self):
        """B + D: a lookup failure must not leak internals or allow writes."""
        track_id = str(uuid.uuid4())
        client, ledger = self._env(lookup_error=RuntimeError("PostgREST unavailable"))
        payload = self._payload(track_id, self.USER_A)

        with _strict_master_io(ledger):
            result = execute_master_job(payload, client=client, token=_test_token())

        assert result.success is False
        assert result.status == "error"
        assert result.error == public_error_detail()
        assert "PostgREST unavailable" not in result.error
        assert self.USER_A not in result.error
        assert track_id not in result.error
        assert "storage" not in result.error.lower()
        assert ledger.sensitive == {}
        assert ledger.download == []
        assert ledger.process_audio == []
        assert ledger.track_lookup == [{"column": "id", "value": track_id}]

    @pytest.mark.parametrize(
        "bad_owner",
        [
            pytest.param("", id="empty"),
            pytest.param(["x"], id="list"),
            pytest.param(999, id="int"),
            pytest.param(None, id="none"),
        ],
    )
    def test_malformed_track_owner_fails_closed(self, bad_owner):
        """C1 + D: an unverifiable owner cannot authorize persistence."""
        track_id = str(uuid.uuid4())
        client, ledger = self._env(
            {
                "storage_path": f"source/{track_id}.wav",
                "user_id": bad_owner,
                "title": "Track",
            }
        )
        payload = self._payload(track_id, self.USER_A)

        with _strict_master_io(ledger):
            result = execute_master_job(payload, client=client, token=_test_token())

        assert result.success is False
        assert result.status == "error"
        assert result.error == public_error_detail()
        assert ledger.sensitive == {}
        assert ledger.download == []
        assert ledger.process_audio == []

    @pytest.mark.parametrize(
        "track_row",
        [
            pytest.param(None, id="none-row"),
            pytest.param({}, id="empty-dict"),
            pytest.param(["not", "a", "row"], id="non-dict"),
            pytest.param({"storage_path": None, "user_id": "user-a"}, id="null-path"),
            pytest.param({"user_id": "user-a"}, id="missing-path"),
        ],
    )
    def test_unusable_track_row_stops_before_dsp(self, track_row):
        """C2: unusable rows keep the existing source-error contract."""
        track_id = str(uuid.uuid4())
        client, ledger = self._env(track_row=track_row)
        payload = self._payload(track_id, self.USER_A)

        with _strict_master_io(ledger):
            result = execute_master_job(payload, client=client, token=_test_token())

        assert result.success is False
        assert result.status == "error"
        assert result.error == (
            f"No input audio source provided or found for track {track_id}"
        )
        assert ledger.sensitive == {}
        assert ledger.download == []
        assert ledger.process_audio == []

    def test_strict_harness_rejects_undeclared_interactions(self):
        """E: the tripwire must fail loudly and survive ``except Exception``."""
        ledger = WriteLedger()
        client = StrictClient(ledger, track_row=None)

        assert issubclass(UnexpectedCall, BaseException)
        assert not issubclass(UnexpectedCall, Exception)

        with pytest.raises(UnexpectedCall):
            client.table("masters")
        with pytest.raises(UnexpectedCall):
            client.rpc("anything")
        with pytest.raises(UnexpectedCall):
            _StrictQuery(ledger, None, None).eq("id", "x")
        with pytest.raises(UnexpectedCall):
            _StrictQuery(ledger, None, None).select("user_id")
