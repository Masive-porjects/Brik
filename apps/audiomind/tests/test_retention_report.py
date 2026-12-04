"""Dry-run retention report (R1.20, Bloque 2 U4).

The report classifies every object of a FAKE bucket. The dangerous answer is
UNREFERENCED (it would authorize a deletion), so the cases below pin that:

* one unreadable source makes every non-REFERENCED object UNKNOWN;
* ``legacy/`` and the pre-R1.22k root prefixes are always UNKNOWN;
* a demo pruned while its job runs never comes out UNREFERENCED;
* the deletion flag is OFF by default and deletion is refused even when ON.

Hermetic: no test reaches R2 or Supabase.
"""

from __future__ import annotations

import importlib.util
import io
import json
import uuid
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from audiomind.api import upload as upload_mod
from audiomind.config import Settings, settings
from audiomind.models.audio import PresetMasterEntry, SessionData
from audiomind.services import object_keys, r2_ledger, retention_report, storage
from audiomind.services.job_store import InMemoryJobStore, JobRecord, JobStatus
from audiomind.services.retention import (
    AssetInventory,
    JobInventory,
    ReferenceStatus,
    SessionInventory,
)
from audiomind.services.retention_report import (
    LedgerSnapshot,
    ObjectListing,
    ReportSources,
    build_report,
    classify,
    collect_sources,
    delete_unreferenced,
    key_family,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
SCOPE = "f" * 32

# A fake bucket: one object per interesting case.
SESSION_MASTER = f"{SCOPE}/s1/u1/masters/s1_mastered.wav"
SESSION_ORIGINAL = f"{SCOPE}/s1/u0/originals/original.wav"
SESSION_SUPERSEDED = f"{SCOPE}/s1/u2/masters/old_mastered.wav"
JOB_MIX = f"{SCOPE}/s2/u3/mixes/s2_mix.wav"
PROJECT_ORIGINAL = "projects/p1/original/a1.wav"
DEMO_ORPHAN = "demo/s9/u4/mixes/s9_mix.wav"
LEGACY_REFERENCED = "legacy/s3/u5/masters/s3_mastered.wav"
OLD_MIX = "mixes/s4_mix.wav"
STRAY = "tmp/whatever.bin"
BUCKET = [
    SESSION_MASTER,
    SESSION_ORIGINAL,
    SESSION_SUPERSEDED,
    JOB_MIX,
    PROJECT_ORIGINAL,
    DEMO_ORPHAN,
    LEGACY_REFERENCED,
    OLD_MIX,
    STRAY,
]


def _sources(**overrides: Any) -> ReportSources:
    session = SessionData(
        session_id="s1",
        original_r2_key=SESSION_ORIGINAL,
        master_r2_key=SESSION_MASTER,
    )
    legacy_owner = SessionData(session_id="s3", master_r2_key=LEGACY_REFERENCED)
    job = JobRecord(
        job_id="job-mix",
        kind="mix",
        status=JobStatus.COMPLETED,
        session_id="s2",
        result={"r2_key": JOB_MIX},
    )
    asset = {"id": "a1", "project_id": "p1", "kind": "original", "r2_key": PROJECT_ORIGINAL}
    ledger = [
        {"event": "superseded", "key": SESSION_SUPERSEDED, "replaced_by": SESSION_MASTER},
        {"event": "orphaned", "key": DEMO_ORPHAN},
    ]
    fields: dict[str, Any] = {
        "listing": ObjectListing(keys=list(BUCKET), complete=True),
        "sessions": SessionInventory(sessions=[session, legacy_owner], complete=True),
        "jobs": JobInventory(jobs=[job], complete=True),
        "assets": AssetInventory(assets=[asset], complete=True),
        "ledger": LedgerSnapshot(entries=ledger, complete=True),
    }
    fields.update(overrides)
    return ReportSources(**fields)


def _states(report: dict[str, Any]) -> dict[str, str]:
    """Redacted key -> state, for asserting per object."""
    return {obj["key"]: obj["state"] for obj in report["objects"]}


def _state_of(report: dict[str, Any], key: str) -> str:
    return _states(report)[storage.redact_key(key)]


# ── counts on a fake bucket ────────────────────────────────────────────────


def test_report_counts_every_state_and_family_on_a_fake_bucket() -> None:
    report = build_report(_sources(), now=NOW, include_objects=True)

    assert report["mode"] == "dry_run"
    assert report["objects_total"] == 9
    assert report["by_state"] == {"referenced": 4, "unknown": 3, "unreferenced": 2}
    assert report["by_family"]["owner_scope"] == {
        "referenced": 3,
        "unknown": 0,
        "unreferenced": 1,
    }
    assert report["by_family"]["projects"]["referenced"] == 1
    assert report["by_family"]["demo"] == {"referenced": 0, "unknown": 0, "unreferenced": 1}
    assert report["by_family"]["legacy"] == {"referenced": 0, "unknown": 1, "unreferenced": 0}
    assert report["by_family"]["old_prefix"]["unknown"] == 1
    assert report["by_family"]["other"]["unknown"] == 1
    assert report["unknown_reasons"] == {
        "legacy_prefix": 1,
        "old_prefix": 1,
        "unrecognized_prefix": 1,
    }
    assert report["ledger"]["superseded_keys"] == 1
    assert report["ledger"]["orphaned_keys"] == 1
    assert report["ledger"]["listed_by_state"]["superseded"] == {"unreferenced": 1}
    assert _state_of(report, SESSION_SUPERSEDED) == "unreferenced"
    assert all(source["complete"] for source in report["sources"].values())


def test_report_never_carries_a_full_key() -> None:
    report = build_report(_sources(), now=NOW, include_objects=True)

    text = json.dumps(report)
    for key in BUCKET:
        assert key not in text


# ── one unreadable source → every non-REFERENCED object is UNKNOWN ─────────


@pytest.mark.parametrize(
    "override",
    [
        {"ledger": LedgerSnapshot(entries=[], complete=False, error="LedgerError")},
        {"jobs": JobInventory(jobs=[], complete=False)},
        {"listing": ObjectListing(keys=list(BUCKET), complete=False)},
        {"assets": AssetInventory(assets=[], complete=False)},
        {"sessions": SessionInventory(sessions=[], complete=False)},
    ],
    ids=["ledger-corrupt", "jobs-read-error", "listing-error", "assets-read-error", "sessions"],
)
def test_one_unreadable_source_turns_every_unreferenced_object_unknown(
    override: dict[str, Any],
) -> None:
    report = build_report(_sources(**override), now=NOW, include_objects=True)

    assert report["by_state"]["unreferenced"] == 0
    for obj in report["objects"]:
        assert obj["state"] in {"referenced", "unknown"}


def test_a_confirmed_reference_survives_an_unreadable_source() -> None:
    report = build_report(
        _sources(ledger=LedgerSnapshot(entries=[], complete=False)),
        now=NOW,
        include_objects=True,
    )

    assert _state_of(report, SESSION_MASTER) == "referenced"
    assert _state_of(report, JOB_MIX) == "referenced"


def test_an_unreadable_job_record_makes_the_jobs_source_incomplete() -> None:
    broken = SimpleNamespace(job_id="j", status="processing", meta=None, result="not a map")
    report = build_report(
        _sources(jobs=JobInventory(jobs=[broken], complete=True)),  # type: ignore[list-item]
        now=NOW,
        include_objects=True,
    )

    assert report["by_state"]["unreferenced"] == 0


# ── legacy/ and old prefixes are always UNKNOWN ────────────────────────────


def test_legacy_prefix_is_unknown_even_when_referenced() -> None:
    state, reasons = classify(
        LEGACY_REFERENCED, _sources(), now=NOW, in_flight=set()
    )

    assert state is ReferenceStatus.UNKNOWN
    assert reasons == ["legacy_prefix"]


@pytest.mark.parametrize("key", ["mixes/a.wav", "masters/b.wav", "reports/c.json"])
def test_pre_r122k_root_prefixes_are_unknown(key: str) -> None:
    state, _ = classify(key, _sources(), now=NOW, in_flight=set())

    assert key_family(key) == "old_prefix"
    assert state is ReferenceStatus.UNKNOWN


# ── a demo pruned while its job runs ───────────────────────────────────────


def test_demo_pruned_during_a_job_is_referenced_by_the_job_result() -> None:
    demo_key = "demo/s7/u7/mixes/s7_mix.wav"
    running = JobRecord(
        job_id="job-demo",
        kind="mix",
        status=JobStatus.PROCESSING,
        session_id="s7",
        result={"r2_key": demo_key},
    )
    sources = _sources(
        listing=ObjectListing(keys=[demo_key], complete=True),
        jobs=JobInventory(jobs=[running], complete=True),
    )

    report = build_report(sources, now=NOW)

    assert report["by_state"] == {"referenced": 1, "unknown": 0, "unreferenced": 0}


def test_demo_pruned_before_its_job_stamped_the_key_is_unknown() -> None:
    # The job uploaded the mix but has not written its result yet, and the
    # demo session was pruned from memory: nothing points at the object.
    demo_key = "demo/s8/u8/mixes/s8_mix.wav"
    running = JobRecord(
        job_id="job-demo", kind="mix", status=JobStatus.PROCESSING, session_id="s8"
    )
    sources = _sources(
        listing=ObjectListing(keys=[demo_key], complete=True),
        jobs=JobInventory(jobs=[running], complete=True),
    )

    report = build_report(sources, now=NOW, include_objects=True)

    assert report["by_state"]["unreferenced"] == 0
    assert report["objects"][0]["reasons"] == ["in_flight_job"]


def test_key_minted_after_the_session_left_memory_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(upload_mod, "sessions", {})
    key = object_keys.key_for_session("gone-session", "mixes", "gone_mix.wav")
    sources = _sources(
        listing=ObjectListing(keys=[key], complete=True),
        sessions=SessionInventory(sessions=[], complete=True),
        jobs=JobInventory(jobs=[], complete=True),
    )

    report = build_report(sources, now=NOW)

    assert key.startswith("legacy/")
    assert report["by_state"] == {"referenced": 0, "unknown": 1, "unreferenced": 0}


def test_project_key_with_a_job_in_flight_is_unknown() -> None:
    key = "projects/p9/master/m1.wav"
    running = JobRecord(
        job_id="job-p", kind="project_master", meta={"project_id": "p9"}
    )
    sources = _sources(
        listing=ObjectListing(keys=[key], complete=True),
        jobs=JobInventory(jobs=[running], complete=True),
    )

    report = build_report(sources, now=NOW)

    assert report["by_state"]["unknown"] == 1


# ── deletion flag ──────────────────────────────────────────────────────────


def test_deletion_flag_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AUDIOMIND_RETENTION_DELETE_ENABLED", raising=False)

    assert Settings(_env_file=None).retention_delete_enabled is False  # type: ignore[call-arg]
    assert build_report(_sources(), now=NOW)["deletion"] == {
        "enabled": False,
        "implemented": False,
        "performed": 0,
    }


def test_deletion_flag_reads_its_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDIOMIND_RETENTION_DELETE_ENABLED", "true")

    assert Settings(_env_file=None).retention_delete_enabled is True  # type: ignore[call-arg]


@pytest.mark.parametrize("enabled", [False, True])
def test_deletion_is_refused_whatever_the_flag(
    monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(storage, "delete_file", lambda key: calls.append(key))
    monkeypatch.setattr(settings, "retention_delete_enabled", enabled)
    report = build_report(_sources(), now=NOW)

    outcome = delete_unreferenced(report)

    assert outcome.deleted == 0
    assert calls == []
    if enabled:
        assert outcome.status == "refused"
        assert outcome.reason == retention_report.DELETION_NOT_IMPLEMENTED
    else:
        assert outcome.status == "disabled"


# ── production readers ─────────────────────────────────────────────────────


def _complete_readers(**overrides: Any) -> dict[str, Any]:
    base = _sources()
    readers: dict[str, Any] = {
        "listing": lambda: base.listing,
        "sessions": lambda: base.sessions,
        "jobs": lambda: base.jobs,
        "assets": lambda: base.assets,
        "ledger": lambda: base.ledger,
    }
    readers.update(overrides)
    return readers


def test_a_failed_listing_is_an_incomplete_source(monkeypatch: pytest.MonkeyPatch) -> None:
    # conftest leaves R2 unconfigured: list_keys raises StorageError.
    readers = _complete_readers()
    del readers["listing"]

    sources = collect_sources(readers=readers)

    assert sources.listing.complete is False
    assert sources.errors["listing"] == "StorageError"


def test_a_reader_that_raises_is_isolated_and_incomplete() -> None:
    def boom() -> Any:
        raise RuntimeError("assets read error")

    sources = collect_sources(readers=_complete_readers(assets=boom))

    assert sources.assets.complete is False
    assert sources.errors == {"assets": "RuntimeError"}
    assert sources.sessions.complete is True


def test_a_corrupt_ledger_is_an_incomplete_source() -> None:
    r2_ledger.record("orphaned", "k", session_id="s")
    with r2_ledger.ledger_path().open("a", encoding="utf-8") as handle:
        handle.write("{not json\n")
    readers = _complete_readers()
    del readers["ledger"]

    sources = collect_sources(readers=readers)

    assert sources.ledger.complete is False


def test_a_missing_ledger_is_incomplete_when_r2_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("r2_endpoint", "r2_access_key_id", "r2_secret_access_key", "r2_bucket"):
        monkeypatch.setattr(settings, name, "configured")
    readers = _complete_readers()
    del readers["ledger"]

    assert not r2_ledger.ledger_path().exists()
    assert collect_sources(readers=readers).ledger.complete is False


def test_a_missing_ledger_is_empty_without_r2() -> None:
    readers = _complete_readers()
    del readers["ledger"]

    ledger = collect_sources(readers=readers).ledger

    assert ledger.complete is True
    assert list(ledger.entries) == []


def test_in_memory_jobs_of_another_process_are_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from audiomind.services import job_store

    store = InMemoryJobStore()
    store.create("mix", session_id="s1")
    monkeypatch.setattr(job_store, "_store", store)

    assert retention_report._read_jobs(trust_in_memory_jobs=False).complete is False
    in_process = retention_report._read_jobs(trust_in_memory_jobs=True)
    assert in_process.complete is True
    assert len(in_process.jobs) == 1


def test_sessions_merge_memory_and_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    from audiomind import session_store

    persisted = SessionData(session_id="persisted", master_r2_key="x")
    session_store.save_sessions({"persisted": persisted})
    monkeypatch.setattr(upload_mod, "sessions", {"live": SessionData(session_id="live")})

    inventory = retention_report._read_sessions()

    assert inventory.complete is True
    assert {s.session_id for s in inventory.sessions} == {"live", "persisted"}


class _FakeTable:
    """PostgREST stand-in: honours ``range`` and caps pages at ``max_rows``."""

    def __init__(self, rows: list[dict[str, Any]], max_rows: int, count: int | None) -> None:
        self._rows = rows
        self._max_rows = max_rows
        self._count = count
        self._start = 0
        self._end = 0

    def select(self, *_columns: str, count: str | None = None) -> _FakeTable:
        return self

    def range(self, start: int, end: int) -> _FakeTable:
        self._start, self._end = start, end
        return self

    def execute(self) -> Any:
        stop = min(self._end + 1, self._start + self._max_rows)
        return SimpleNamespace(data=self._rows[self._start : stop], count=self._count)


class _FakeClient:
    def __init__(self, table: _FakeTable) -> None:
        self._table = table

    def table(self, _name: str) -> _FakeTable:
        return self._table


def test_paginated_read_survives_a_server_row_cap() -> None:
    rows = [{"id": str(i)} for i in range(25)]
    client = _FakeClient(_FakeTable(rows, max_rows=10, count=25))

    read, complete = retention_report.read_table_paginated(client, "t", "*", page_size=100)

    assert complete is True
    assert read == rows


def test_paginated_read_without_an_exact_count_is_incomplete() -> None:
    client = _FakeClient(_FakeTable([{"id": "1"}], max_rows=10, count=None))

    _, complete = retention_report.read_table_paginated(client, "t", "*")

    assert complete is False


def test_assets_without_supabase_are_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retention_report, "_supabase_client", lambda: None)

    assert retention_report._read_assets().complete is False


# ── storage.list_keys ──────────────────────────────────────────────────────


class _ListingClient:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self._pages = pages
        self.calls: list[dict[str, Any]] = []

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self._pages[len(self.calls) - 1]


def test_list_keys_follows_every_page(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _ListingClient(
        [
            {"Contents": [{"Key": "a"}], "IsTruncated": True, "NextContinuationToken": "t1"},
            {"Contents": [{"Key": "b"}], "IsTruncated": False},
        ]
    )
    monkeypatch.setattr(storage, "get_s3_client", lambda: client)

    assert storage.list_keys("demo/") == ["a", "b"]
    assert client.calls[1]["ContinuationToken"] == "t1"
    assert client.calls[0]["Prefix"] == "demo/"


@pytest.mark.parametrize(
    "pages",
    [
        [{"Contents": [{"Key": "a"}], "IsTruncated": True}],
        [{"Contents": [{"Size": 3}], "IsTruncated": False}],
        ["not a page"],
    ],
    ids=["truncated-without-token", "entry-without-key", "malformed-page"],
)
def test_list_keys_raises_on_a_partial_listing(
    monkeypatch: pytest.MonkeyPatch, pages: list[Any]
) -> None:
    monkeypatch.setattr(storage, "get_s3_client", lambda: _ListingClient(pages))

    with pytest.raises(storage.StorageError):
        storage.list_keys()


def test_list_keys_wraps_a_provider_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Broken:
        def list_objects_v2(self, **_kwargs: Any) -> Any:
            raise TimeoutError("slow")

    monkeypatch.setattr(storage, "get_s3_client", lambda: _Broken())

    with pytest.raises(storage.StorageError):
        storage.list_keys()


# ── the CLI prints the report as JSON ──────────────────────────────────────


def test_script_prints_the_report_as_json(monkeypatch: pytest.MonkeyPatch) -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "retention_report.py"
    spec = importlib.util.spec_from_file_location("retention_report_cli", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(retention_report, "collect_sources", lambda **_k: _sources())

    out = io.StringIO()
    with redirect_stdout(out):
        assert module.main(["--delete"]) == 0

    printed = json.loads(out.getvalue())
    assert printed["by_state"]["unreferenced"] == 2
    assert printed["deletion_request"]["deleted"] == 0
    assert printed["deletion_request"]["status"] == "disabled"


def test_superseded_keys_from_a_real_write_reach_the_report() -> None:
    session = SessionData(
        session_id=str(uuid.uuid4()),
        master_r2_key=SESSION_MASTER,
        preset_masters={"warm": PresetMasterEntry(preset_id="warm", r2_key=None)},
    )
    r2_ledger.record_superseded(
        session, [SESSION_SUPERSEDED], replaced_by=SESSION_MASTER, reason="master_replaced"
    )
    sources = _sources(ledger=LedgerSnapshot(entries=r2_ledger.read(), complete=True))

    report = build_report(sources, now=NOW)

    assert report["ledger"]["superseded_keys"] == 1
    assert report["ledger"]["orphaned_keys"] == 0


# ── soft-deleted projects and "Mis beats" (Bloque 3B B5, ND5) ──────────────


DELETED_AT = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
DELETED_PROJECT_KEY = f"{SCOPE}/projects/pdel/original/a9.wav"
BEAT_KEY = f"{SCOPE}/beats/b1/beat.wav"


def _deleted_project_sources() -> ReportSources:
    asset = {"id": "a9", "project_id": "pdel", "kind": "original", "r2_key": DELETED_PROJECT_KEY}
    return _sources(
        listing=ObjectListing(keys=[DELETED_PROJECT_KEY, BEAT_KEY], complete=True),
        assets=AssetInventory(
            assets=[asset], complete=True, deleted_projects={"pdel": DELETED_AT}
        ),
    )


def _object(report: dict[str, Any], key: str) -> dict[str, Any]:
    redacted = storage.redact_key(key)
    return next(obj for obj in report["objects"] if obj["key"] == redacted)


def test_retention_keeps_deleted_project_assets_within_30_days() -> None:
    within = build_report(
        _deleted_project_sources(), now=DELETED_AT + timedelta(days=10), include_objects=True
    )
    after = build_report(
        _deleted_project_sources(), now=DELETED_AT + timedelta(days=30), include_objects=True
    )

    kept = _object(within, DELETED_PROJECT_KEY)
    assert kept["state"] == "referenced"
    assert kept["grace_until"] == (DELETED_AT + timedelta(days=30)).isoformat()
    assert within["deleted_projects"] == {"count": 1, "objects_in_grace": 1}
    released = _object(after, DELETED_PROJECT_KEY)
    assert released["state"] == "unreferenced"
    assert released["grace_until"] is None
    assert after["deleted_projects"] == {"count": 1, "objects_in_grace": 0}


def test_beats_manifest_is_always_referenced() -> None:
    report = build_report(
        _deleted_project_sources(), now=DELETED_AT + timedelta(days=90), include_objects=True
    )

    beat = _object(report, BEAT_KEY)
    assert beat["state"] == "referenced"
    assert beat["grace_until"] is None


@pytest.mark.parametrize("enabled", [False, True])
def test_retention_never_deletes_with_flag_off(
    monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    """A project past its grace is UNREFERENCED, and still nothing is deleted."""
    calls: list[str] = []
    monkeypatch.setattr(storage, "delete_file", lambda key: calls.append(key))
    monkeypatch.setattr(settings, "retention_delete_enabled", enabled)
    report = build_report(
        _deleted_project_sources(), now=DELETED_AT + timedelta(days=45), include_objects=True
    )
    assert _object(report, DELETED_PROJECT_KEY)["state"] == "unreferenced"

    outcome = delete_unreferenced(report)

    assert outcome.deleted == 0
    assert calls == []
    assert report["deletion"]["performed"] == 0


class _ProjectsAndAssetsClient:
    """Answers ``audio_assets`` and ``projects`` reads; projects may fail."""

    def __init__(self, projects: list[dict[str, Any]] | None) -> None:
        asset = {"id": "a9", "project_id": "pdel", "kind": "original", "r2_key": "k"}
        self._tables: dict[str, list[dict[str, Any]] | None] = {
            "audio_assets": [asset],
            "projects": projects,
        }

    def table(self, name: str) -> Any:
        rows = self._tables[name]
        if rows is None:
            raise RuntimeError("column projects.deleted_at does not exist")
        return _FakeTable(rows, max_rows=1000, count=len(rows))


def test_assets_reader_loads_soft_deleted_projects(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _ProjectsAndAssetsClient(
        [
            {"id": "pdel", "deleted_at": "2026-11-20T09:00:00+00:00"},
            {"id": "plive", "deleted_at": None},
            {"id": "pbad", "deleted_at": "not a date"},
        ]
    )
    monkeypatch.setattr(retention_report, "_supabase_client", lambda: fake)

    inventory = retention_report._read_assets()

    assert inventory.complete is True
    assert len(inventory.assets) == 1
    # An unreadable stamp is not trusted: that project stays protected.
    assert inventory.deleted_projects == {"pdel": DELETED_AT}


def test_assets_reader_without_the_deleted_at_column_protects_everything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        retention_report, "_supabase_client", lambda: _ProjectsAndAssetsClient(None)
    )

    inventory = retention_report._read_assets()

    assert inventory.complete is True
    assert inventory.deleted_projects == {}
