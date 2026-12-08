"""Pure asset-retention predicate: is an R2 key still referenced?

This module answers exactly one question: *given already-loaded records, does
anything still point at this key?* It is the reference half of retention. It
does **not** discover objects, decide a TTL, delete anything or talk to any
backend: a janitor built on top of it decides *when* to ask, and this module
decides *whether* the answer is safe.

Why three states instead of a boolean
-------------------------------------
``UNREFERENCED`` is an authorization to delete. It may only be returned when
every source was read completely. A failed Supabase read returns an empty
collection, and an empty collection is indistinguishable from "no rows" unless
the caller says so — that is why every source carries an explicit ``complete``
flag and why ``UNKNOWN`` exists. The rule this module enforces:

* a confirmed reference anywhere wins, even if another source is incomplete
  (evidence beats ignorance);
* no reference plus any incomplete source is ``UNKNOWN``, never
  ``UNREFERENCED``;
* a record whose shape cannot be read (a non-mapping ``result``, a non-string
  key, ...) makes its source incomplete: it may hide a reference, so skipping
  it would be the same mistake as treating a failed read as "no rows";
* only ``completed`` releases a job's input. ``error``, an unknown status or
  an expired lease does not prove the input is disposable (decision A1).

Purity
------
Only stdlib imports (``dataclasses``, ``datetime``, ``enum``, ``typing``). No
Supabase, no boto3, no filesystem, no HTTP, no environment reads, no logging, no
mutation, no clock: ``now`` is an argument (kept in the signature, although no
rule depended on it since lease expiry stopped releasing inputs; the soft-delete
grace reads it). The inputs are described by
structural protocols, so the real ``SessionData`` and ``JobRecord`` objects pass
without this module importing their (infrastructure-adjacent) modules, and
PostgREST asset rows pass as the mappings they already are.

Reference shapes covered (verified against the producers)
---------------------------------------------------------
* sessions — ``original_r2_key``, ``master_r2_key``, ``mix_r2_key``,
  ``preset_masters[*].r2_key`` (``models/audio.py``);
* projects — ``audio_assets.r2_key`` for every ``kind``: ``original``, ``stem``,
  ``master`` (``api/projects.py``, ``services/project_jobs.py``,
  ``services/separate_jobs.py``);
* jobs — ``result.r2_key`` (mix/master), ``result.stems[*].r2_key``
  (separation), ``result.audio[kind].r2_key`` and
  ``result.change_report.r2_key`` (agent), and ``meta.r2_key``, which is the
  job's *input* original (``services/project_jobs.py``).

Soft-deleted projects (Bloque 3B, owner decision 8)
---------------------------------------------------
A record that belongs to a soft-deleted project (an asset row by
``project_id``, a session by ``project_id``, a job by ``meta.project_id``)
keeps protecting its keys for :data:`PROJECT_DELETE_GRACE` after
``deleted_at``; such a reference carries ``grace_until``. Once the grace has
passed the record no longer counts as a reference. The deleted projects are
read with the assets (``AssetInventory.deleted_projects``); a project missing
from that map is live, which is the protective default.

Key-layout rules (``legacy/`` and pre-R1.22k prefixes always UNKNOWN, jobs in
flight, ``{scope}/beats/``, the ledger and listing completeness) live one layer
up, in ``services/retention_report.py``: this predicate only answers "does any
loaded record point at this exact key?".
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

#: The only job status that releases a job's input. Deliberately narrower than
#: ``job_store.TERMINAL_STATUSES``: ``error`` is terminal for the lease but not
#: evidence that the input is disposable (S1 rule 13, decision A1). Read as a
#: value on purpose (``JobStatus`` is a ``StrEnum``, so members compare equal):
#: importing ``job_store`` would drag ``config`` — and therefore the
#: environment — into a pure module.
_INPUT_RELEASING_JOB_STATUSES = frozenset({"completed"})

#: How long the objects of a soft-deleted project stay protected (Bloque 3B,
#: owner decision 8). Physical deletion stays off whatever this answers.
PROJECT_DELETE_GRACE = timedelta(days=30)


class ReferenceSource(StrEnum):
    """Where a reference was found. Used for provenance and for UNKNOWN causes."""

    SESSIONS = "sessions"
    PROJECTS = "projects"
    JOBS = "jobs"


class ReferenceStatus(StrEnum):
    """The three answers. ``UNKNOWN`` must never be read as ``UNREFERENCED``."""

    REFERENCED = "referenced"
    UNREFERENCED = "unreferenced"
    UNKNOWN = "unknown"


class PresetMasterRef(Protocol):
    """The only field of ``PresetMasterEntry`` this predicate reads."""

    @property
    def r2_key(self) -> str | None: ...


class SessionRef(Protocol):
    """The only fields of ``SessionData`` this predicate reads."""

    @property
    def session_id(self) -> str: ...

    @property
    def original_r2_key(self) -> str | None: ...

    @property
    def master_r2_key(self) -> str | None: ...

    @property
    def mix_r2_key(self) -> str | None: ...

    @property
    def preset_masters(self) -> Mapping[str, PresetMasterRef]: ...


class JobRef(Protocol):
    """The only fields of ``JobRecord`` this predicate reads."""

    @property
    def job_id(self) -> str: ...

    @property
    def status(self) -> str: ...

    @property
    def meta(self) -> Mapping[str, Any]: ...

    @property
    def result(self) -> Mapping[str, Any]: ...

    @property
    def lease_expires_at(self) -> datetime | None: ...


@dataclass(frozen=True, slots=True)
class SessionInventory:
    """Loaded sessions plus whether the read was complete.

    ``complete`` is required on purpose: defaulting it either way makes the
    dangerous answer (``UNREFERENCED``) or the useless one (``UNKNOWN``) the
    silent default for a caller that forgot to think about it.
    """

    sessions: Sequence[SessionRef]
    complete: bool


@dataclass(frozen=True, slots=True)
class AssetInventory:
    """``audio_assets`` rows as PostgREST returns them, plus read completeness.

    ``deleted_projects`` maps a soft-deleted project id to its ``deleted_at``.
    It only ever narrows protection after the grace period, so a project that
    could not be read is simply absent (treated as live).
    """

    assets: Sequence[Mapping[str, Any]]
    complete: bool
    deleted_projects: Mapping[str, datetime] = dataclass_field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class JobInventory:
    """Loaded ``dsp_jobs`` records plus whether the read was complete."""

    jobs: Sequence[JobRef]
    complete: bool


@dataclass(frozen=True, slots=True)
class RetainedReference:
    """One place that points at the key.

    ``record_id`` is the session id, asset id or job id; ``locator`` is the exact
    field, so a human (or a log line) can go straight to the row. Duplicates are
    kept individually: a key shared by four fields is four reasons to protect
    it, and collapsing them would hide which records would have to change first.
    ``grace_until`` is set when the record belongs to a soft-deleted project:
    the reference stops counting at that instant.
    """

    source: ReferenceSource
    record_id: str
    locator: str
    grace_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class RetentionVerdict:
    """The evaluation result. ``references`` is a *found* set, not a total."""

    key: str
    status: ReferenceStatus
    references: tuple[RetainedReference, ...]
    incomplete_sources: tuple[ReferenceSource, ...]

    @property
    def is_complete(self) -> bool:
        """Whether every source was read in full."""
        return not self.incomplete_sources

    @property
    def reference_count(self) -> int:
        """Number of confirmed references found so far."""
        return len(self.references)

    @property
    def count_is_exact(self) -> bool:
        """Whether ``reference_count`` is the total, not a known minimum.

        False means the inventory was incomplete, so more references may exist
        and the count is the minimum confirmed so far.
        """
        return self.is_complete

    @property
    def grace_until(self) -> datetime | None:
        """When the last reference expires, if every one is a grace reference.

        ``None`` when there is no reference or when at least one reference has
        no end date (a live record keeps the key indefinitely).
        """
        deadlines = [ref.grace_until for ref in self.references]
        if not deadlines or any(deadline is None for deadline in deadlines):
            return None
        return max(deadline for deadline in deadlines if deadline is not None)


class _MalformedRecordError(Exception):
    """A record whose shape cannot be read, so it may hide a reference.

    Raised by the extractors and caught per record by :func:`evaluate_key`,
    which then marks the record's source incomplete. Skipping the record
    instead would turn "could not read it" into "it references nothing", which
    is exactly the inference that authorizes a wrong deletion.
    """


def _key_value(value: Any) -> str | None:
    """Return the R2 key in ``value``, ``None`` when there is none.

    ``None`` and blank strings mean "no reference". Anything else that is not a
    string is unreadable, not absent.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise _MalformedRecordError(f"r2 key of type {type(value).__name__}")
    return value if value.strip() else None


def _optional_mapping(value: Any, field: str) -> Mapping[str, Any] | None:
    """``None`` for an absent field, the mapping itself, or malformed."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise _MalformedRecordError(f"{field} of type {type(value).__name__}")
    return value


def _job_holds_input(job: JobRef) -> bool:
    """Whether the job still protects its input.

    Only ``completed`` releases the input. Every other status keeps it:
    ``processing``; ``error``, because a failure is not evidence that the input
    is disposable (S1 rule 13, decision A1) -- the job may be retried or
    recovered; a status this module does not know (a new one, a casing
    variant) and a missing one. An expired lease keeps it too: it proves the
    worker stopped renewing the lease, not that the job is dead -- the worker
    may still be running, or the job may be recovered and re-run.
    """
    status = job.status
    return not (isinstance(status, str) and status in _INPUT_RELEASING_JOB_STATUSES)


def _session_references(session: SessionRef) -> Iterable[tuple[str, str]]:
    """``(locator, key)`` for every R2 pointer on one session."""
    for field in ("original_r2_key", "master_r2_key", "mix_r2_key"):
        key = _key_value(getattr(session, field, None))
        if key is not None:
            yield (field, key)
    # A project's stems (Bloque 3B S5); absent on sessions that predate them.
    stems = _optional_mapping(getattr(session, "stem_r2_keys", None), "stem_r2_keys") or {}
    for stem in sorted(stems):
        stem_key = _key_value(stems[stem])
        if stem_key is not None:
            yield (f"stem_r2_keys.{stem}", stem_key)
    yield from _preset_references(
        _optional_mapping(session.preset_masters, "preset_masters"), "preset_masters"
    )
    # Undo points ("Deshacer", Bloque 5): what a session had before a Brik
    # plan ran. Undo restores those pointers, so their objects are still in
    # use (Bloque 6B S11). Absent on records that predate them.
    checkpoints = (
        _optional_mapping(getattr(session, "brik_checkpoints", None), "brik_checkpoints") or {}
    )
    for record_id in sorted(checkpoints):
        snapshot = checkpoints[record_id]
        where = f"brik_checkpoints[{record_id}]"
        if not isinstance(snapshot, Mapping):
            raise _MalformedRecordError(f"{where} of type {type(snapshot).__name__}")
        for field in ("original_r2_key", "master_r2_key", "mix_r2_key"):
            key = _key_value(snapshot.get(field))
            if key is not None:
                yield (f"{where}.{field}", key)
        yield from _preset_references(
            _optional_mapping(snapshot.get("preset_masters"), f"{where}.preset_masters"),
            f"{where}.preset_masters",
        )


def _preset_references(
    presets: Mapping[str, Any] | None, where: str
) -> Iterable[tuple[str, str]]:
    """``(locator, key)`` for every per-preset master in ``presets``."""
    if presets is None:
        return
    # Sorted so the output order does not depend on dict insertion order.
    for preset_id in sorted(presets):
        entry = presets[preset_id]
        if isinstance(entry, Mapping):
            raw = entry.get("r2_key")
        elif hasattr(entry, "r2_key"):
            raw = entry.r2_key
        else:
            # A bare string, a number or an object without ``r2_key`` cannot be
            # read as a preset entry -- and may literally be the key.
            raise _MalformedRecordError(f"{where}[{preset_id}] of type {type(entry).__name__}")
        key = _key_value(raw)
        if key is not None:
            yield (f"{where}[{preset_id}].r2_key", key)


def _asset_references(row: Mapping[str, Any]) -> Iterable[tuple[str, str]]:
    """``(locator, key)`` for one ``audio_assets`` row."""
    key = _key_value(row.get("r2_key"))
    if key is None:
        return
    kind = row.get("kind")
    locator = f"audio_assets[{kind}].r2_key" if isinstance(kind, str) else "r2_key"
    yield (locator, key)


def _job_references(job: JobRef) -> Iterable[tuple[str, str]]:
    """``(locator, key)`` for one job: outputs always, inputs only while active."""
    result = _optional_mapping(job.result, "result")
    if result is not None:
        key = _key_value(result.get("r2_key"))
        if key is not None:
            yield ("result.r2_key", key)

        stems = result.get("stems")
        if stems is not None and not isinstance(stems, list):
            raise _MalformedRecordError(f"result.stems of type {type(stems).__name__}")
        for index, raw_stem in enumerate(stems or ()):
            stem = _optional_mapping(raw_stem, f"result.stems[{index}]")
            if stem is None:
                continue
            stem_key = _key_value(stem.get("r2_key"))
            if stem_key is None:
                continue
            name = stem.get("stem_name")
            label = name if isinstance(name, str) and name else str(index)
            yield (f"result.stems[{label}].r2_key", stem_key)

        audio = _optional_mapping(result.get("audio"), "result.audio")
        if audio is not None:
            for kind in sorted(audio):
                asset = _optional_mapping(audio[kind], f"result.audio[{kind}]")
                if asset is None:
                    continue
                audio_key = _key_value(asset.get("r2_key"))
                if audio_key is not None:
                    yield (f"result.audio[{kind}].r2_key", audio_key)

        report = _optional_mapping(result.get("change_report"), "result.change_report")
        if report is not None:
            report_key = _key_value(report.get("r2_key"))
            if report_key is not None:
                yield ("result.change_report.r2_key", report_key)

    # The input original is held until the job has completed. A completed job
    # keeps its output reference above, but no longer holds its input: the
    # session/asset row that submitted it is what protects that file. The meta
    # is read (and an unreadable one rejected) whatever the status: a record
    # that cannot be read never counts as one that holds no reference.
    meta = _optional_mapping(job.meta, "meta")
    input_key = _key_value(meta.get("r2_key")) if meta is not None else None
    if input_key is not None and _job_holds_input(job):
        yield ("meta.r2_key", input_key)


def _session_project(session: SessionRef) -> Any:
    return getattr(session, "project_id", None)


def _asset_project(row: Mapping[str, Any]) -> Any:
    return row.get("project_id")


def _job_project(job: JobRef) -> Any:
    meta = job.meta
    return meta.get("project_id") if isinstance(meta, Mapping) else None


@dataclass(frozen=True, slots=True)
class _Grace:
    """Soft-delete state at the evaluation instant."""

    deleted_projects: Mapping[str, datetime]
    now: datetime

    def deadline(self, project_id: Any) -> datetime | None:
        """``grace_until`` of a record's project, ``None`` if it is live."""
        if not isinstance(project_id, str):
            return None
        deleted_at = self.deleted_projects.get(project_id)
        return None if deleted_at is None else deleted_at + PROJECT_DELETE_GRACE


def _collect(
    records: Iterable[Any],
    extract: Callable[[Any], Iterable[tuple[str, str]]],
    key: str,
    source: ReferenceSource,
    record_id_of: Callable[[Any], str],
    found: list[RetainedReference],
    *,
    project_of: Callable[[Any], Any],
    grace: _Grace,
) -> bool:
    """Append every match to ``found``; return False if any record was unreadable.

    A malformed record still contributes the matches read before the bad
    field: those references are real, and evidence beats ignorance.

    A record of a soft-deleted project contributes its matches with
    ``grace_until`` until that instant, and nothing afterwards.

    Any exception while reading one record (a malformed shape, mixed-type keys
    that cannot be sorted, a missing attribute) means that record could not be
    inspected. It is reported as an incomplete source rather than raised, so
    one bad record neither hides a reference nor aborts the whole evaluation.
    """
    intact = True
    for record in records:
        try:
            record_id = record_id_of(record)
            grace_until = grace.deadline(project_of(record))
            if grace_until is not None and grace.now >= grace_until:
                continue
            for locator, candidate in extract(record):
                if candidate == key:
                    found.append(RetainedReference(source, record_id, locator, grace_until))
        except Exception:  # noqa: BLE001 -- unreadable record => UNKNOWN, never a crash
            intact = False
    return intact


def evaluate_key(
    key: str,
    *,
    sessions: SessionInventory,
    assets: AssetInventory,
    jobs: JobInventory,
    now: datetime,
) -> RetentionVerdict:
    """Decide whether ``key`` is still referenced by any known record.

    Args:
        key: the exact R2 object key. Compared literally — no normalisation, so
            a key is never confused with a lookalike.
        sessions: loaded sessions and whether the read completed.
        assets: ``audio_assets`` rows, whether the read completed, and the
            soft-deleted projects (their records stop counting after the grace).
        jobs: loaded ``dsp_jobs`` records and whether the read completed.
        now: evaluation instant. Passed in so the predicate is deterministic and
            testable without freezing the clock.

    Returns:
        A :class:`RetentionVerdict`. ``REFERENCED`` when at least one confirmed
        reference exists — even if another source is incomplete. ``UNREFERENCED``
        only when every source was read in full and none points at the key.
        ``UNKNOWN`` otherwise, which callers must treat as protected.

    Raises:
        ValueError: when ``key`` is blank. An empty key is a caller bug, and
            answering it with ``UNREFERENCED`` would authorize deleting nothing
            while looking like an answer.
    """
    if not key.strip():
        raise ValueError("evaluate_key requires a non-blank R2 key")

    found: list[RetainedReference] = []
    grace = _Grace(deleted_projects=assets.deleted_projects, now=now)

    sessions_intact = _collect(
        sessions.sessions,
        _session_references,
        key,
        ReferenceSource.SESSIONS,
        lambda session: session.session_id,
        found,
        project_of=_session_project,
        grace=grace,
    )
    assets_intact = _collect(
        assets.assets,
        _asset_references,
        key,
        ReferenceSource.PROJECTS,
        lambda row: row.get("id") if isinstance(row.get("id"), str) else "",
        found,
        project_of=_asset_project,
        grace=grace,
    )
    jobs_intact = _collect(
        jobs.jobs,
        _job_references,
        key,
        ReferenceSource.JOBS,
        lambda job: job.job_id,
        found,
        project_of=_job_project,
        grace=grace,
    )

    incomplete: list[ReferenceSource] = []
    if not (sessions.complete and sessions_intact):
        incomplete.append(ReferenceSource.SESSIONS)
    if not (assets.complete and assets_intact):
        incomplete.append(ReferenceSource.PROJECTS)
    if not (jobs.complete and jobs_intact):
        incomplete.append(ReferenceSource.JOBS)

    if found:
        status = ReferenceStatus.REFERENCED
    elif incomplete:
        status = ReferenceStatus.UNKNOWN
    else:
        status = ReferenceStatus.UNREFERENCED

    return RetentionVerdict(
        key=key,
        status=status,
        references=tuple(found),
        incomplete_sources=tuple(incomplete),
    )
