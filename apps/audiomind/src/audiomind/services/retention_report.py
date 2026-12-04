"""Dry-run retention report over the R2 bucket (R1.20, Bloque 2 U4).

Report only. This module lists the bucket, loads every reference source and
classifies each object with :func:`services.retention.evaluate_key` into
REFERENCED / UNKNOWN / UNREFERENCED. It never deletes: the deletion policy is
an owner decision still pending, so :func:`delete_unreferenced` refuses even
when ``settings.retention_delete_enabled`` is flipped on.

Sources and completeness
------------------------
Each source carries ``complete: bool``. An incomplete source (a failed read, a
truncated page, an unreadable row, a store that lives in another process)
turns every object nobody is known to reference into UNKNOWN -- never into
UNREFERENCED, which is the answer that would authorize a deletion:

* listing -- ``storage.list_keys`` (raises on any failure);
* sessions -- the in-memory dict plus the session backend;
* jobs -- the job store records;
* assets -- ``audio_assets`` rows (project originals, stems, masters) plus the
  soft-deleted projects (``projects.deleted_at``). A failed ``projects`` read
  leaves every project live, which only keeps more objects referenced;
* ledger -- ``r2_ledger`` (``superseded`` / ``orphaned`` history). The ledger
  lives on the container disk: a missing ledger while R2 is configured means
  the history was lost with the container, so it is incomplete, not empty.

Rules on top of the pure predicate
----------------------------------
* ``legacy/`` is ALWAYS UNKNOWN, even when referenced: those objects belong to
  unowned sessions and a background job may mint one after its session left
  memory (``object_keys.key_for_session``).
* The pre-R1.22k root prefixes (``mixes/``, ``masters/``, ``reports/``) are
  ALWAYS UNKNOWN: they may belong to sessions no longer loaded.
* An unrecognised prefix is UNKNOWN: a layout this module does not understand
  is not evidence of anything.
* An object nobody references, under a session (or project) that still has a
  job in flight, is UNKNOWN: the job may have uploaded it and not yet stamped
  the key on its result (a demo pruned while its job runs).
* ``{owner_scope}/beats/`` (the "Mis beats" manifest, plan ND5) is ALWAYS
  REFERENCED: a deleted beat is a tombstone in the manifest, not a row, so
  nothing else records whether its objects are still wanted.
* Objects of a soft-deleted project stay REFERENCED for 30 days after
  ``deleted_at`` (the report shows ``grace_until``), then are judged like any
  other object. Physical deletion stays off either way.

Object keys are secrets (R1.22k): the report carries ``storage.redact_key``
forms only, never a full key.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from audiomind.config import settings
from audiomind.services import r2_ledger, storage
from audiomind.services.retention import (
    AssetInventory,
    JobInventory,
    ReferenceStatus,
    SessionInventory,
    evaluate_key,
)

logger = logging.getLogger(__name__)

#: Job status that means "finished": anything else may still stamp a key.
_FINISHED_JOB_STATUSES = frozenset({"completed", "error"})

OWNER_SCOPE = "owner_scope"
DEMO = "demo"
LEGACY = "legacy"
OLD_PREFIX = "old_prefix"
PROJECTS = "projects"
OTHER = "other"
FAMILIES = (OWNER_SCOPE, DEMO, LEGACY, OLD_PREFIX, PROJECTS, OTHER)

#: Root prefixes written before owner-scoped keys (R1.22k).
OLD_ROOT_PREFIXES = frozenset({"mixes", "masters", "reports"})
_OWNER_SCOPE_SEGMENT = re.compile(r"^[0-9a-f]{32}$")

DELETION_NOT_IMPLEMENTED = "deletion not implemented: owner decision pending"


@dataclass(frozen=True, slots=True)
class ObjectListing:
    """Object keys in the bucket and whether the listing was complete."""

    keys: Sequence[str]
    complete: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class LedgerSnapshot:
    """R2 ledger entries and whether they are the whole history."""

    entries: Sequence[Mapping[str, Any]]
    complete: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ReportSources:
    """Everything the report reads. ``errors`` names why a source is incomplete."""

    listing: ObjectListing
    sessions: SessionInventory
    jobs: JobInventory
    assets: AssetInventory
    ledger: LedgerSnapshot
    errors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DeletionOutcome:
    """What a deletion request did. ``deleted`` is always 0 in this unit."""

    status: str
    deleted: int
    reason: str


def key_family(key: str) -> str:
    """Which key layout ``key`` belongs to (see the module docstring)."""
    head = key.split("/", 1)[0]
    if head == "legacy":
        return LEGACY
    if head == "demo":
        return DEMO
    if head == "projects":
        return PROJECTS
    if head in OLD_ROOT_PREFIXES:
        return OLD_PREFIX
    if _OWNER_SCOPE_SEGMENT.match(head):
        return OWNER_SCOPE
    return OTHER


def _is_beats_manifest(key: str) -> bool:
    """Whether ``key`` lives under ``{owner_scope}/beats/`` (plan ND5)."""
    parts = key.split("/")
    return len(parts) > 2 and parts[1] == "beats" and key_family(key) == OWNER_SCOPE


def _owner_segment(key: str) -> str | None:
    """The session id (or project id) a key is filed under, if any."""
    parts = key.split("/")
    return parts[1] if len(parts) > 2 and parts[1] else None


def _in_flight_owners(jobs: JobInventory) -> tuple[set[str], bool]:
    """Session and project ids that still have an unfinished job.

    Returns the ids plus whether every job could be read; an unreadable job
    may be in flight, so the caller treats that as an incomplete source.
    """
    owners: set[str] = set()
    intact = True
    for job in jobs.jobs:
        try:
            status = str(job.status)
            if status in _FINISHED_JOB_STATUSES:
                continue
            session_id = getattr(job, "session_id", None)
            if isinstance(session_id, str) and session_id:
                owners.add(session_id)
            meta = job.meta if isinstance(job.meta, Mapping) else {}
            project_id = meta.get("project_id")
            if isinstance(project_id, str) and project_id:
                owners.add(project_id)
        except Exception:  # noqa: BLE001 -- unreadable job => incomplete, never a crash
            intact = False
    return owners, intact


def _ledger_index(ledger: LedgerSnapshot) -> dict[str, set[str]]:
    """Ledger events per key."""
    index: dict[str, set[str]] = {}
    for entry in ledger.entries:
        key = entry.get("key")
        event = entry.get("event")
        if isinstance(key, str) and isinstance(event, str):
            index.setdefault(key, set()).add(event)
    return index


def classify(
    key: str,
    sources: ReportSources,
    *,
    now: datetime,
    in_flight: set[str],
    extra_incomplete: Sequence[str] = (),
) -> tuple[ReferenceStatus, list[str]]:
    """The state of one object and the reasons behind an UNKNOWN."""
    state, reasons, _ = _classify(
        key, sources, now=now, in_flight=in_flight, extra_incomplete=extra_incomplete
    )
    return state, reasons


def _classify(
    key: str,
    sources: ReportSources,
    *,
    now: datetime,
    in_flight: set[str],
    extra_incomplete: Sequence[str] = (),
) -> tuple[ReferenceStatus, list[str], datetime | None]:
    """:func:`classify` plus the soft-delete ``grace_until`` of a REFERENCED key."""
    family = key_family(key)
    if family == LEGACY:
        return ReferenceStatus.UNKNOWN, ["legacy_prefix"], None
    if family == OLD_PREFIX:
        return ReferenceStatus.UNKNOWN, ["old_prefix"], None
    if family == OTHER:
        return ReferenceStatus.UNKNOWN, ["unrecognized_prefix"], None
    if _is_beats_manifest(key):
        return ReferenceStatus.REFERENCED, [], None

    verdict = evaluate_key(
        key,
        sessions=sources.sessions,
        assets=sources.assets,
        jobs=sources.jobs,
        now=now,
    )
    if verdict.status is ReferenceStatus.REFERENCED:
        return ReferenceStatus.REFERENCED, [], verdict.grace_until

    reasons = [f"incomplete:{source}" for source in verdict.incomplete_sources]
    if not sources.listing.complete:
        reasons.append("incomplete:listing")
    if not sources.ledger.complete:
        reasons.append("incomplete:ledger")
    reasons.extend(f"incomplete:{name}" for name in extra_incomplete)
    owner = _owner_segment(key)
    if owner is not None and owner in in_flight:
        reasons.append("in_flight_job")
    if reasons:
        return ReferenceStatus.UNKNOWN, reasons, None
    return ReferenceStatus.UNREFERENCED, [], None


def build_report(
    sources: ReportSources,
    *,
    now: datetime | None = None,
    include_objects: bool = False,
) -> dict[str, Any]:
    """Classify every listed object. Pure apart from reading ``settings``."""
    instant = now or datetime.now(UTC)
    in_flight, jobs_intact = _in_flight_owners(sources.jobs)
    extra = () if jobs_intact else ("jobs",)
    ledger_events = _ledger_index(sources.ledger)

    by_state: Counter[str] = Counter({state.value: 0 for state in ReferenceStatus})
    by_family: dict[str, Counter[str]] = {
        family: Counter({state.value: 0 for state in ReferenceStatus})
        for family in FAMILIES
    }
    unknown_reasons: Counter[str] = Counter()
    ledger_by_state: dict[str, Counter[str]] = {
        r2_ledger.SUPERSEDED: Counter(),
        r2_ledger.ORPHANED: Counter(),
    }
    objects: list[dict[str, Any]] = []
    objects_in_grace = 0

    for key in sources.listing.keys:
        state, reasons, grace_until = _classify(
            key, sources, now=instant, in_flight=in_flight, extra_incomplete=extra
        )
        family = key_family(key)
        by_state[state.value] += 1
        if grace_until is not None:
            objects_in_grace += 1
        by_family[family][state.value] += 1
        unknown_reasons.update(reasons)
        events = sorted(ledger_events.get(key, ()))
        for event in events:
            if event in ledger_by_state:
                ledger_by_state[event][state.value] += 1
        if include_objects:
            objects.append(
                {
                    "key": storage.redact_key(key),
                    "family": family,
                    "state": state.value,
                    "reasons": reasons,
                    "ledger_events": events,
                    "grace_until": grace_until.isoformat() if grace_until else None,
                }
            )

    event_keys: dict[str, set[str]] = {}
    for key, key_events in ledger_events.items():
        for event in key_events:
            event_keys.setdefault(event, set()).add(key)

    report: dict[str, Any] = {
        "mode": "dry_run",
        "generated_at": instant.isoformat(),
        "deletion": {
            "enabled": bool(settings.retention_delete_enabled),
            "implemented": False,
            "performed": 0,
        },
        "sources": {
            "listing": {"complete": sources.listing.complete, "count": len(sources.listing.keys)},
            "sessions": {
                "complete": sources.sessions.complete,
                "count": len(sources.sessions.sessions),
            },
            "jobs": {
                "complete": sources.jobs.complete and jobs_intact,
                "count": len(sources.jobs.jobs),
            },
            "assets": {"complete": sources.assets.complete, "count": len(sources.assets.assets)},
            "ledger": {"complete": sources.ledger.complete, "count": len(sources.ledger.entries)},
        },
        "source_errors": dict(sources.errors),
        "objects_total": len(sources.listing.keys),
        "by_state": dict(by_state),
        "by_family": {family: dict(counts) for family, counts in by_family.items()},
        "unknown_reasons": dict(unknown_reasons),
        "deleted_projects": {
            "count": len(sources.assets.deleted_projects),
            "objects_in_grace": objects_in_grace,
        },
        "ledger": {
            "entries": len(sources.ledger.entries),
            "superseded_keys": len(event_keys.get(r2_ledger.SUPERSEDED, ())),
            "orphaned_keys": len(event_keys.get(r2_ledger.ORPHANED, ())),
            "listed_by_state": {
                event: dict(counts) for event, counts in ledger_by_state.items()
            },
        },
    }
    if include_objects:
        report["objects"] = objects
    return report


def delete_unreferenced(report: Mapping[str, Any]) -> DeletionOutcome:
    """Refuse to delete. Always.

    With the flag off (the default everywhere) nothing is attempted. With the
    flag on, deletion is still refused: the policy (grace period, which
    states qualify, ledger durability) is an owner decision that has not been
    taken, so a flipped flag must never be able to delete. This function never
    calls ``storage.delete_file``.
    """
    del report  # the report is not acted upon until the owner decides
    if not settings.retention_delete_enabled:
        return DeletionOutcome(
            status="disabled",
            deleted=0,
            reason="retention deletion is disabled (AUDIOMIND_RETENTION_DELETE_ENABLED)",
        )
    logger.warning("Retention deletion was requested but is not implemented; refusing")
    return DeletionOutcome(status="refused", deleted=0, reason=DELETION_NOT_IMPLEMENTED)


# ── production source readers ──────────────────────────────────────────────


def _read_listing(prefix: str) -> ObjectListing:
    try:
        return ObjectListing(keys=storage.list_keys(prefix), complete=True)
    except Exception as exc:  # noqa: BLE001 -- a failed listing is an incomplete source
        return ObjectListing(keys=[], complete=False, error=type(exc).__name__)


def _read_ledger() -> LedgerSnapshot:
    try:
        if not r2_ledger.ledger_path().exists() and settings.r2_is_configured:
            # The ledger lives on the container disk: missing while a bucket
            # exists means the history was lost, not that there is none.
            return LedgerSnapshot(entries=[], complete=False, error="ledger missing")
        return LedgerSnapshot(entries=r2_ledger.read(), complete=True)
    except Exception as exc:  # noqa: BLE001 -- unreadable ledger => incomplete
        return LedgerSnapshot(entries=[], complete=False, error=type(exc).__name__)


def read_table_paginated(
    client: Any, table: str, columns: str, *, page_size: int = 1000
) -> tuple[list[dict[str, Any]], bool]:
    """Every row of ``table``, and whether the read is provably complete.

    PostgREST caps a response (``max_rows``) without saying so, so a page
    shorter than requested is not proof of the end. The first page asks for
    an exact count, and the read is complete only when the rows collected
    match it. Any exception or malformed page makes it incomplete.
    """
    rows: list[dict[str, Any]] = []
    try:
        total: int | None = None
        start = 0
        while True:
            query = client.table(table).select(columns, count="exact" if total is None else None)
            response = query.range(start, start + page_size - 1).execute()
            data = getattr(response, "data", None)
            if not isinstance(data, list):
                return rows, False
            if total is None:
                count = getattr(response, "count", None)
                if not isinstance(count, int):
                    return rows, False
                total = count
            if not all(isinstance(row, dict) for row in data):
                return rows, False
            rows.extend(data)
            if len(rows) >= total or not data:
                break
            start += len(data)
        return rows, len(rows) == total
    except Exception as exc:  # noqa: BLE001 -- a failed read is an incomplete source
        logger.warning("Retention could not read %s: %s", table, type(exc).__name__)
        return rows, False


def _supabase_client() -> Any:
    from audiomind.services.supabase_client import get_supabase_client

    return get_supabase_client()


def _read_sessions() -> SessionInventory:
    from audiomind.api.upload import sessions as live_sessions
    from audiomind.models.audio import SessionData
    from audiomind.services.session_backend import (
        SupabaseSessionBackend,
        get_session_backend,
    )

    merged: dict[str, Any] = dict(live_sessions)
    try:
        backend = get_session_backend()
        if isinstance(backend, SupabaseSessionBackend):
            # ``load_all`` drops unreadable rows silently; read the table
            # here so a dropped row marks the source incomplete.
            rows, complete = read_table_paginated(
                _supabase_client(), SupabaseSessionBackend.TABLE, "session_id, payload"
            )
            for row in rows:
                try:
                    session = SessionData.model_validate(row.get("payload"))
                except Exception:  # noqa: BLE001 -- unreadable row => incomplete
                    complete = False
                    continue
                merged.setdefault(session.session_id, session)
            return SessionInventory(sessions=list(merged.values()), complete=complete)
        loaded = backend.load_all()
        if loaded is None:
            return SessionInventory(sessions=list(merged.values()), complete=False)
        for sid, session in loaded.items():
            merged.setdefault(sid, session)
        return SessionInventory(sessions=list(merged.values()), complete=True)
    except Exception as exc:  # noqa: BLE001 -- a failed read is an incomplete source
        logger.warning("Retention could not read the sessions: %s", type(exc).__name__)
        return SessionInventory(sessions=list(merged.values()), complete=False)


def _read_jobs(*, trust_in_memory_jobs: bool) -> JobInventory:
    from audiomind.services.job_store import (
        InMemoryJobStore,
        JobRecord,
        SupabaseJobStore,
        get_job_store,
    )

    try:
        store = get_job_store()
        if isinstance(store, InMemoryJobStore):
            # The in-memory store of THIS process. From a separate process
            # (the CLI script) it is empty while the server's jobs are
            # invisible, so it only counts when the caller runs in-process.
            records = list(store._jobs.values())  # noqa: SLF001 -- no public listing
            return JobInventory(jobs=records, complete=trust_in_memory_jobs)
        if isinstance(store, SupabaseJobStore):
            rows, complete = read_table_paginated(
                _supabase_client(), SupabaseJobStore.TABLE, "*"
            )
            jobs: list[Any] = []
            for row in rows:
                try:
                    jobs.append(JobRecord.model_validate(row))
                except Exception:  # noqa: BLE001 -- unreadable row => incomplete
                    complete = False
            return JobInventory(jobs=jobs, complete=complete)
    except Exception as exc:  # noqa: BLE001 -- a failed read is an incomplete source
        logger.warning("Retention could not read the jobs: %s", type(exc).__name__)
    return JobInventory(jobs=[], complete=False)


def _parse_instant(value: Any) -> datetime | None:
    """A timezone-aware ``timestamptz`` from PostgREST, or ``None``."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _read_deleted_projects(client: Any) -> dict[str, datetime]:
    """Soft-deleted project ids and their ``deleted_at``.

    Every failure narrows to "no project is deleted": a missing column (the
    migration is not applied yet), a failed read or an unreadable stamp keeps
    the project's objects referenced, which is the protective direction. The
    rows that were read are still used: a confirmed ``deleted_at`` is evidence.
    """
    rows, complete = read_table_paginated(client, "projects", "id, deleted_at")
    if not complete:
        logger.warning("Retention could not read every projects.deleted_at; those stay live")
    deleted: dict[str, datetime] = {}
    for row in rows:
        project_id = row.get("id")
        raw = row.get("deleted_at")
        if not isinstance(project_id, str) or raw is None:
            continue
        instant = _parse_instant(raw)
        if instant is None:
            logger.warning("Project %s has an unreadable deleted_at; kept live", project_id)
            continue
        deleted[project_id] = instant
    return deleted


def _read_assets() -> AssetInventory:
    client = _supabase_client()
    if client is None:
        # Without Supabase the project assets cannot be read at all.
        return AssetInventory(assets=[], complete=False)
    rows, complete = read_table_paginated(client, "audio_assets", "id, project_id, kind, r2_key")
    return AssetInventory(
        assets=rows, complete=complete, deleted_projects=_read_deleted_projects(client)
    )


def collect_sources(
    *,
    prefix: str = "",
    trust_in_memory_jobs: bool = False,
    readers: Mapping[str, Callable[[], Any]] | None = None,
) -> ReportSources:
    """Read every source, each isolated: one failure never hides another."""
    defaults: dict[str, Callable[[], Any]] = {
        "listing": lambda: _read_listing(prefix),
        "sessions": _read_sessions,
        "jobs": lambda: _read_jobs(trust_in_memory_jobs=trust_in_memory_jobs),
        "assets": _read_assets,
        "ledger": _read_ledger,
    }
    chosen = {**defaults, **(readers or {})}
    empty: dict[str, Any] = {
        "listing": ObjectListing(keys=[], complete=False),
        "sessions": SessionInventory(sessions=[], complete=False),
        "jobs": JobInventory(jobs=[], complete=False),
        "assets": AssetInventory(assets=[], complete=False),
        "ledger": LedgerSnapshot(entries=[], complete=False),
    }
    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for name, reader in chosen.items():
        try:
            values[name] = reader()
        except Exception as exc:  # noqa: BLE001 -- isolate each source
            values[name] = empty[name]
            errors[name] = type(exc).__name__
        if not values[name].complete and name not in errors:
            errors[name] = getattr(values[name], "error", None) or "incomplete"
    return ReportSources(
        listing=values["listing"],
        sessions=values["sessions"],
        jobs=values["jobs"],
        assets=values["assets"],
        ledger=values["ledger"],
        errors=errors,
    )
