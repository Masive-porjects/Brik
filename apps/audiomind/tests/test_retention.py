"""Hermetic tests for the pure retention predicate.

``evaluate_key`` decides whether an R2 key is still referenced. The dangerous
answer is ``UNREFERENCED``: it authorizes deletion. Every case below pins the
exact state, and the incomplete-inventory cases prove that a failed read can
never degrade into "no references".

Hermetic by construction: the predicate receives already-loaded records. No test
opens a socket, reads credentials, touches R2/Supabase or depends on the wall
clock -- ``now`` is always passed in.
"""

import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, "src")

import pytest

from audiomind.models.audio import PresetMasterEntry, SessionData
from audiomind.services.job_store import JobRecord, JobStatus
from audiomind.services.retention import (
    AssetInventory,
    JobInventory,
    ReferenceSource,
    ReferenceStatus,
    RetainedReference,
    RetentionVerdict,
    SessionInventory,
    evaluate_key,
)

_KEY = "sessions/abc/original.wav"
_OTHER_KEY = "sessions/zzz/other.wav"
_NOW = datetime(2026, 11, 13, 12, 0, 0, tzinfo=UTC)


def _sessions(*records: SessionData, complete: bool = True) -> SessionInventory:
    return SessionInventory(sessions=list(records), complete=complete)


def _assets(*rows: dict[str, Any], complete: bool = True) -> AssetInventory:
    return AssetInventory(assets=list(rows), complete=complete)


def _jobs(*records: JobRecord, complete: bool = True) -> JobInventory:
    return JobInventory(jobs=list(records), complete=complete)


def _evaluate(
    key: str = _KEY,
    *,
    sessions: SessionInventory | None = None,
    assets: AssetInventory | None = None,
    jobs: JobInventory | None = None,
    now: datetime = _NOW,
) -> RetentionVerdict:
    return evaluate_key(
        key,
        sessions=sessions if sessions is not None else _sessions(),
        assets=assets if assets is not None else _assets(),
        jobs=jobs if jobs is not None else _jobs(),
        now=now,
    )


def _locators(verdict: RetentionVerdict) -> tuple[tuple[ReferenceSource, str], ...]:
    return tuple((ref.source, ref.locator) for ref in verdict.references)


# ── 1-4: sessions ──────────────────────────────────────────────────────────


def test_original_referenced_by_session_original_r2_key():
    verdict = _evaluate(
        sessions=_sessions(SessionData(session_id="s1", original_r2_key=_KEY))
    )

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.references == (
        RetainedReference(ReferenceSource.SESSIONS, "s1", "original_r2_key"),
    )
    assert verdict.reference_count == 1
    assert verdict.is_complete
    assert verdict.count_is_exact


def test_mix_referenced_by_session_mix_r2_key():
    verdict = _evaluate(
        sessions=_sessions(SessionData(session_id="s1", mix_r2_key=_KEY))
    )

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == ((ReferenceSource.SESSIONS, "mix_r2_key"),)


def test_master_referenced_by_session_master_r2_key():
    verdict = _evaluate(
        sessions=_sessions(SessionData(session_id="s1", master_r2_key=_KEY))
    )

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == ((ReferenceSource.SESSIONS, "master_r2_key"),)


def test_master_referenced_by_session_preset_masters():
    session = SessionData(
        session_id="s1",
        preset_masters={
            "preset-a": PresetMasterEntry(preset_id="preset-a", r2_key=_KEY),
            "preset-b": PresetMasterEntry(preset_id="preset-b", r2_key=_OTHER_KEY),
        },
    )

    verdict = _evaluate(sessions=_sessions(session))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == (
        (ReferenceSource.SESSIONS, "preset_masters[preset-a].r2_key"),
    )


# ── 5-6: projects ──────────────────────────────────────────────────────────


def test_project_original_referenced_by_audio_assets():
    row = {"id": "asset-1", "project_id": "proj-1", "kind": "original", "r2_key": _KEY}

    verdict = _evaluate(assets=_assets(row))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.references == (
        RetainedReference(
            ReferenceSource.PROJECTS, "asset-1", "audio_assets[original].r2_key"
        ),
    )


def test_project_stem_referenced_by_audio_assets():
    row = {
        "id": "asset-2",
        "project_id": "proj-1",
        "kind": "stem",
        "stem_name": "vocals",
        "r2_key": _KEY,
    }

    verdict = _evaluate(assets=_assets(row))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == (
        (ReferenceSource.PROJECTS, "audio_assets[stem].r2_key"),
    )


def test_project_master_asset_row_also_counts():
    """``kind='master'`` rows are written by ``project_jobs`` -- not skipped."""
    row = {"id": "asset-3", "project_id": "proj-1", "kind": "master", "r2_key": _KEY}

    verdict = _evaluate(assets=_assets(row))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == (
        (ReferenceSource.PROJECTS, "audio_assets[master].r2_key"),
    )


# ── 7-11: jobs ─────────────────────────────────────────────────────────────


def test_job_result_referenced_by_dsp_jobs_result():
    job = JobRecord(
        job_id="job-1",
        kind="mix",
        status=JobStatus.COMPLETED,
        result={"r2_key": _KEY, "download_url": "https://invalid/x"},
    )

    verdict = _evaluate(jobs=_jobs(job))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.references == (
        RetainedReference(ReferenceSource.JOBS, "job-1", "result.r2_key"),
    )


def test_job_input_referenced_by_dsp_jobs_meta():
    job = JobRecord(
        job_id="job-1",
        kind="mix",
        status=JobStatus.PROCESSING,
        meta={"r2_key": _KEY, "project_id": "proj-1"},
        lease_expires_at=_NOW + timedelta(minutes=5),
    )

    verdict = _evaluate(jobs=_jobs(job))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == ((ReferenceSource.JOBS, "meta.r2_key"),)


def test_processing_job_with_live_lease_protects_its_input():
    """The scenario the janitor must never get wrong: an in-flight job is
    reading this exact object right now."""
    job = JobRecord(
        job_id="job-live",
        kind="mix",
        status=JobStatus.PROCESSING,
        meta={"r2_key": _KEY},
        lease_expires_at=_NOW + timedelta(seconds=30),
    )

    verdict = _evaluate(jobs=_jobs(job), now=_NOW)

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.references == (
        RetainedReference(ReferenceSource.JOBS, "job-live", "meta.r2_key"),
    )


def test_error_job_with_result_reference_stays_protected():
    """A failed job can still have delivered an object. The failure alone is
    not a reason to forget the reference."""
    job = JobRecord(
        job_id="job-err",
        kind="mix",
        status=JobStatus.ERROR,
        error="DSP exploded",
        meta={"r2_key": _OTHER_KEY},
        result={"r2_key": _KEY},
        lease_expires_at=_NOW - timedelta(hours=1),
    )

    verdict = _evaluate(jobs=_jobs(job), now=_NOW)

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.references == (
        RetainedReference(ReferenceSource.JOBS, "job-err", "result.r2_key"),
    )


@pytest.mark.parametrize(
    "lease",
    [_NOW + timedelta(minutes=5), _NOW - timedelta(hours=1), None],
    ids=["lease-live", "lease-expired", "no-lease"],
)
def test_error_job_keeps_its_input_protected(lease: Any):
    """A1 (user decision, 2026-11-19): a job in ``error`` keeps protecting its
    input. A failure is not evidence that the input is disposable (S1 rule 13):
    the job may be retried or recovered, and the input is often the user's
    original. An expired lease releases nothing either (rule 15)."""
    job = JobRecord(
        job_id="job-err",
        kind="mix",
        status=JobStatus.ERROR,
        meta={"r2_key": _KEY},
        result={},
        lease_expires_at=lease,
    )

    verdict = _evaluate(jobs=_jobs(job), now=_NOW)

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.references == (
        RetainedReference(ReferenceSource.JOBS, "job-err", "meta.r2_key"),
    )


def test_completed_job_input_policy_is_unchanged():
    """Only a completed job releases its input pointer; its outputs stay
    referenced. Nothing else pointing at the input, complete inventory:
    ``UNREFERENCED`` for the input, ``REFERENCED`` for the output."""
    job = JobRecord(
        job_id="job-done",
        kind="mix",
        status=JobStatus.COMPLETED,
        meta={"r2_key": _KEY},
        result={"r2_key": _OTHER_KEY},
    )

    input_verdict = _evaluate(jobs=_jobs(job), now=_NOW)
    output_verdict = _evaluate(key=_OTHER_KEY, jobs=_jobs(job), now=_NOW)

    assert input_verdict.status is ReferenceStatus.UNREFERENCED
    assert input_verdict.is_complete
    assert output_verdict.status is ReferenceStatus.REFERENCED
    assert output_verdict.references == (
        RetainedReference(ReferenceSource.JOBS, "job-done", "result.r2_key"),
    )


# ── 12-16: completeness ────────────────────────────────────────────────────


def test_key_absent_from_all_complete_sources_is_unreferenced():
    session = SessionData(session_id="s1", original_r2_key=_OTHER_KEY)
    asset = {"id": "asset-1", "kind": "original", "r2_key": _OTHER_KEY}
    job = JobRecord(
        job_id="job-1",
        kind="mix",
        status=JobStatus.COMPLETED,
        result={"r2_key": _OTHER_KEY},
    )

    verdict = _evaluate(
        sessions=_sessions(session), assets=_assets(asset), jobs=_jobs(job)
    )

    assert verdict.status is ReferenceStatus.UNREFERENCED
    assert verdict.key == _KEY
    assert verdict.references == ()
    assert verdict.incomplete_sources == ()
    assert verdict.is_complete
    assert verdict.count_is_exact


def test_incomplete_sessions_without_known_reference_is_unknown():
    verdict = _evaluate(sessions=_sessions(complete=False))

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.references == ()
    assert verdict.incomplete_sources == (ReferenceSource.SESSIONS,)
    assert not verdict.is_complete
    assert not verdict.count_is_exact


def test_incomplete_projects_without_known_reference_is_unknown():
    """The failed-read case: PostgREST returns an empty list, and an empty list
    must not be read as proof of absence."""
    verdict = _evaluate(assets=_assets(complete=False))

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.incomplete_sources == (ReferenceSource.PROJECTS,)
    assert not verdict.count_is_exact


def test_incomplete_jobs_without_known_reference_is_unknown():
    verdict = _evaluate(jobs=_jobs(complete=False))

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.incomplete_sources == (ReferenceSource.JOBS,)


def test_unknown_source_plus_confirmed_reference_is_referenced():
    """Evidence beats ignorance: the key is protected, but the count is only a
    known minimum because the asset read never completed."""
    session = SessionData(session_id="s1", mix_r2_key=_KEY)

    verdict = _evaluate(sessions=_sessions(session), assets=_assets(complete=False))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.references == (
        RetainedReference(ReferenceSource.SESSIONS, "s1", "mix_r2_key"),
    )
    assert verdict.incomplete_sources == (ReferenceSource.PROJECTS,)
    assert not verdict.is_complete
    assert not verdict.count_is_exact


# ── 17-19: shared, empty and duplicated references ─────────────────────────


def test_shared_key_counts_every_reference():
    session = SessionData(
        session_id="s1",
        original_r2_key=_KEY,
        master_r2_key=_KEY,
        mix_r2_key=_KEY,
        preset_masters={"p1": PresetMasterEntry(preset_id="p1", r2_key=_KEY)},
    )
    asset = {"id": "asset-1", "kind": "original", "r2_key": _KEY}
    job = JobRecord(
        job_id="job-1",
        kind="mix",
        status=JobStatus.COMPLETED,
        result={"r2_key": _KEY},
    )

    verdict = _evaluate(
        sessions=_sessions(session), assets=_assets(asset), jobs=_jobs(job)
    )

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.reference_count == 6
    assert verdict.count_is_exact
    assert _locators(verdict) == (
        (ReferenceSource.SESSIONS, "original_r2_key"),
        (ReferenceSource.SESSIONS, "master_r2_key"),
        (ReferenceSource.SESSIONS, "mix_r2_key"),
        (ReferenceSource.SESSIONS, "preset_masters[p1].r2_key"),
        (ReferenceSource.PROJECTS, "audio_assets[original].r2_key"),
        (ReferenceSource.JOBS, "result.r2_key"),
    )


def test_empty_inputs_with_complete_sources_are_unreferenced():
    verdict = evaluate_key(
        _KEY, sessions=_sessions(), assets=_assets(), jobs=_jobs(), now=_NOW
    )

    assert verdict.status is ReferenceStatus.UNREFERENCED
    assert verdict.key == _KEY
    assert verdict.references == ()
    assert verdict.reference_count == 0
    assert verdict.incomplete_sources == ()
    assert verdict.is_complete
    assert verdict.count_is_exact


def test_duplicate_reference_in_the_same_source_is_kept_individually():
    """Two sessions pointing at the same key are two reasons to protect it.
    They are not deduplicated, and the order follows the inventory."""
    first = SessionData(session_id="s1", original_r2_key=_KEY)
    second = SessionData(session_id="s2", original_r2_key=_KEY)

    verdict = _evaluate(sessions=_sessions(first, second))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.references == (
        RetainedReference(ReferenceSource.SESSIONS, "s1", "original_r2_key"),
        RetainedReference(ReferenceSource.SESSIONS, "s2", "original_r2_key"),
    )
    assert verdict.reference_count == 2


# ── 20: controlled time ────────────────────────────────────────────────────


def test_evaluation_time_is_an_input_not_the_system_clock():
    """The same record yields different verdicts depending on the instant the
    caller passes -- deterministic, and independent of ``datetime.now()``."""
    job = JobRecord(
        job_id="job-lease",
        kind="mix",
        status=JobStatus.PROCESSING,
        meta={"r2_key": _KEY},
        lease_expires_at=_NOW + timedelta(minutes=5),
    )

    before_expiry = _evaluate(jobs=_jobs(job), now=_NOW)
    after_expiry = _evaluate(jobs=_jobs(job), now=_NOW + timedelta(minutes=10))
    repeated = _evaluate(jobs=_jobs(job), now=_NOW)

    assert before_expiry.status is ReferenceStatus.REFERENCED
    # An expired lease proves the worker stopped renewing, not that the job is
    # dead: it may still be running or be recovered. The input stays protected.
    assert after_expiry.status is ReferenceStatus.REFERENCED
    assert _locators(after_expiry) == ((ReferenceSource.JOBS, "meta.r2_key"),)
    assert repeated == before_expiry


def test_job_without_lease_is_treated_as_alive():
    """A processing job that has not been leased yet still needs its input;
    the safe direction is to protect it."""
    job = JobRecord(
        job_id="job-queued",
        kind="mix",
        status=JobStatus.PROCESSING,
        meta={"r2_key": _KEY},
    )

    verdict = _evaluate(jobs=_jobs(job), now=_NOW)

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == ((ReferenceSource.JOBS, "meta.r2_key"),)


@pytest.mark.parametrize("status", [None, "", "queued", "PROCESSING", 7])
def test_unknown_job_status_keeps_its_input_protected(status: Any):
    """Only a known terminal status releases the input; anything the predicate
    does not recognise is treated as possibly still running."""
    job = SimpleNamespace(
        job_id="job-odd-status",
        status=status,
        meta={"r2_key": _KEY},
        result={},
        lease_expires_at=_NOW - timedelta(hours=1),
    )

    verdict = _evaluate(jobs=_jobs(job))  # type: ignore[arg-type]

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == ((ReferenceSource.JOBS, "meta.r2_key"),)


# ── malformed records never authorize deletion ─────────────────────────────


def _job_ns(**overrides: Any) -> SimpleNamespace:
    fields: dict[str, Any] = {
        "job_id": "job-malformed",
        "status": JobStatus.COMPLETED,
        "meta": {},
        "result": {},
        "lease_expires_at": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


@pytest.mark.parametrize(
    "result",
    [
        f'{{"r2_key": "{_KEY}"}}',  # JSON text instead of an object
        [{"r2_key": _KEY}],
        {"stems": "not-a-list"},
        {"stems": ["not-a-mapping"]},
        {"audio": ["not-a-mapping"]},
        {"audio": {"wav": "not-a-mapping"}},
        {"change_report": "not-a-mapping"},
        {"r2_key": 123},
        {"stems": [{"r2_key": 123}]},
    ],
)
def test_malformed_job_result_makes_jobs_unknown(result: Any):
    """A result whose shape cannot be read may hide a reference to the key."""
    verdict = _evaluate(jobs=_jobs(_job_ns(result=result)))  # type: ignore[arg-type]

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.incomplete_sources == (ReferenceSource.JOBS,)


def test_malformed_meta_of_an_active_job_makes_jobs_unknown():
    job = _job_ns(status=JobStatus.PROCESSING, meta=f'{{"r2_key": "{_KEY}"}}')

    verdict = _evaluate(jobs=_jobs(job))  # type: ignore[arg-type]

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.incomplete_sources == (ReferenceSource.JOBS,)


@pytest.mark.parametrize("status", [JobStatus.COMPLETED, JobStatus.ERROR])
@pytest.mark.parametrize("meta", [[_KEY], _KEY, {"r2_key": 123}])
def test_malformed_meta_of_a_terminal_job_makes_jobs_unknown(status: Any, meta: Any):
    """An unreadable record is unreadable whatever its status: it may hold the
    key, so it never reads as ``UNREFERENCED``."""
    job = _job_ns(status=status, meta=meta)

    verdict = _evaluate(jobs=_jobs(job))  # type: ignore[arg-type]

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.incomplete_sources == (ReferenceSource.JOBS,)


@pytest.mark.parametrize(
    "overrides",
    [
        {"preset_masters": "not-a-mapping"},
        {"preset_masters": {"warm": SimpleNamespace(r2_key=123)}},
        {"original_r2_key": 123},
    ],
)
def test_malformed_session_makes_sessions_unknown(overrides: dict[str, Any]):
    fields: dict[str, Any] = {
        "session_id": "sess-malformed",
        "original_r2_key": None,
        "master_r2_key": None,
        "mix_r2_key": None,
        "preset_masters": {},
    }
    fields.update(overrides)

    verdict = _evaluate(sessions=_sessions(SimpleNamespace(**fields)))  # type: ignore[arg-type]

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.incomplete_sources == (ReferenceSource.SESSIONS,)


def test_malformed_asset_key_makes_projects_unknown():
    verdict = _evaluate(assets=_assets({"id": "asset-1", "kind": "stem", "r2_key": 123}))

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.incomplete_sources == (ReferenceSource.PROJECTS,)


def test_malformed_record_does_not_hide_a_confirmed_reference():
    """A readable reference elsewhere still wins over an unreadable record."""
    session = SessionData(session_id="sess-ok", original_r2_key=_KEY)

    verdict = _evaluate(
        sessions=_sessions(session),
        jobs=_jobs(_job_ns(result="garbage")),  # type: ignore[arg-type]
    )

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.incomplete_sources == (ReferenceSource.JOBS,)


def test_absent_optional_fields_are_not_malformed():
    """``None`` and blank keys mean "no reference", not "unreadable"."""
    job = _job_ns(result={"r2_key": None, "stems": None, "audio": None})
    session = SimpleNamespace(
        session_id="sess-empty",
        original_r2_key="",
        master_r2_key=None,
        mix_r2_key=None,
        preset_masters={},
    )

    verdict = _evaluate(
        sessions=_sessions(session),  # type: ignore[arg-type]
        assets=_assets({"id": "a", "r2_key": None}),
        jobs=_jobs(job),  # type: ignore[arg-type]
    )

    assert verdict.status is ReferenceStatus.UNREFERENCED


@pytest.mark.parametrize(
    "entry",
    ["k/a.wav", 7, SimpleNamespace(label="no r2_key attribute")],
    ids=["str-entry", "int-entry", "object-without-r2_key"],
)
def test_unreadable_preset_entry_makes_sessions_unknown(entry: Any):
    session = SimpleNamespace(
        session_id="sess-preset",
        original_r2_key=None,
        master_r2_key=None,
        mix_r2_key=None,
        preset_masters={"warm": entry},
    )

    verdict = _evaluate(sessions=_sessions(session))  # type: ignore[arg-type]

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.incomplete_sources == (ReferenceSource.SESSIONS,)


def test_record_that_cannot_be_read_at_all_marks_only_its_source_unknown():
    """Mixed-type keys or a missing attribute must not crash the evaluation:
    the record is unreadable, so its source is incomplete, and other keys can
    still be evaluated."""
    mixed_keys = _job_ns(result={"audio": {1: {"r2_key": "x"}, "wav": {"r2_key": "y"}}})
    no_job_id = SimpleNamespace(status="completed", meta={}, result={})
    not_a_row = "not-a-mapping"

    verdict = _evaluate(
        assets=_assets(not_a_row),  # type: ignore[arg-type]
        jobs=_jobs(mixed_keys, no_job_id),  # type: ignore[arg-type]
    )

    assert verdict.status is ReferenceStatus.UNKNOWN
    assert verdict.incomplete_sources == (
        ReferenceSource.PROJECTS,
        ReferenceSource.JOBS,
    )


# ── guard ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_key_is_rejected(blank: str):
    """A blank key would otherwise look like a key that nothing references."""
    with pytest.raises(ValueError, match="non-blank"):
        evaluate_key(
            blank, sessions=_sessions(), assets=_assets(), jobs=_jobs(), now=_NOW
        )


# ── soft-deleted projects: 30-day grace (Bloque 3B B5) ─────────────────────


_DELETED_AT = datetime(2026, 11, 1, 12, 0, 0, tzinfo=UTC)
_PROJECT_ASSET = {"id": "a1", "project_id": "p1", "kind": "original", "r2_key": _KEY}


def _deleted(*rows: dict[str, Any], deleted_at: datetime = _DELETED_AT) -> AssetInventory:
    return AssetInventory(assets=list(rows), complete=True, deleted_projects={"p1": deleted_at})


def test_deleted_project_asset_stays_referenced_within_the_grace():
    now = _DELETED_AT + timedelta(days=29, hours=23)

    verdict = _evaluate(assets=_deleted(_PROJECT_ASSET), now=now)

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.grace_until == _DELETED_AT + timedelta(days=30)


def test_deleted_project_asset_is_released_after_the_grace():
    now = _DELETED_AT + timedelta(days=30)

    verdict = _evaluate(assets=_deleted(_PROJECT_ASSET), now=now)

    assert verdict.status is ReferenceStatus.UNREFERENCED
    assert verdict.references == ()
    assert verdict.grace_until is None


def test_expired_grace_releases_the_projects_sessions_and_jobs_too():
    now = _DELETED_AT + timedelta(days=31)
    session = SessionData(session_id="s1", project_id="p1", master_r2_key=_KEY)
    job = JobRecord(
        job_id="j1",
        kind="master",
        status=JobStatus.COMPLETED,
        meta={"project_id": "p1"},
        result={"r2_key": _KEY},
    )

    verdict = _evaluate(
        sessions=_sessions(session), assets=_deleted(), jobs=_jobs(job), now=now
    )

    assert verdict.status is ReferenceStatus.UNREFERENCED


def test_a_live_reference_outlives_the_deleted_projects_grace():
    now = _DELETED_AT + timedelta(days=5)
    live = SessionData(session_id="s9", original_r2_key=_KEY)

    verdict = _evaluate(sessions=_sessions(live), assets=_deleted(_PROJECT_ASSET), now=now)

    assert verdict.status is ReferenceStatus.REFERENCED
    # One reference has no end date, so the key has no grace deadline.
    assert verdict.grace_until is None


def test_live_project_asset_has_no_grace_deadline():
    verdict = _evaluate(assets=_assets(_PROJECT_ASSET))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert verdict.grace_until is None


def test_stem_referenced_by_session_stem_r2_keys():
    """A project's stems (Bloque 3B S5) are pointers of their session."""
    verdict = _evaluate(
        sessions=_sessions(SessionData(session_id="s1", stem_r2_keys={"vocals": _KEY}))
    )

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == ((ReferenceSource.SESSIONS, "stem_r2_keys.vocals"),)


def test_session_keys_include_stems():
    from audiomind.services.r2_ledger import session_keys

    session = SessionData(session_id="s1", mix_r2_key="m", stem_r2_keys={"bass": "b", "vocals": "v"})

    assert session_keys(session) == {"m", "b", "v"}


# ── Bloque 6B S11: an undo point ("Deshacer") is a reference ─────────────────


def test_a_master_held_only_by_an_undo_checkpoint_is_referenced():
    session = SessionData(
        session_id="s1",
        master_r2_key=_OTHER_KEY,
        brik_checkpoints={"rec1": {"master_r2_key": _KEY, "mix_r2_key": None, "taken_at": "x"}},
    )

    verdict = _evaluate(sessions=_sessions(session))

    assert verdict.status is ReferenceStatus.REFERENCED
    assert _locators(verdict) == (
        (ReferenceSource.SESSIONS, "brik_checkpoints[rec1].master_r2_key"),
    )


def test_a_preset_master_held_by_an_undo_checkpoint_is_referenced():
    session = SessionData(
        session_id="s1",
        brik_checkpoints={"rec1": {"preset_masters": {"warm": {"r2_key": _KEY}}}},
    )

    verdict = _evaluate(sessions=_sessions(session))

    assert _locators(verdict) == (
        (ReferenceSource.SESSIONS, "brik_checkpoints[rec1].preset_masters[warm].r2_key"),
    )


def test_an_unreadable_checkpoint_keeps_the_key_protected():
    session = SimpleNamespace(
        session_id="s1",
        original_r2_key=None,
        master_r2_key=None,
        mix_r2_key=None,
        preset_masters={},
        brik_checkpoints={"rec1": "not a snapshot"},
    )

    verdict = _evaluate(sessions=_sessions(session))  # type: ignore[arg-type]

    assert verdict.status is ReferenceStatus.UNKNOWN
