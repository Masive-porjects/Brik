"""P1 / E1 validation of SupabaseJobStore against real PostgreSQL + PostgREST.

``dsp_jobs`` comes from the repository migrations (verified schema). What is
proven: the conditional UPDATE filters (status + lease) as evaluated by a real
PostgREST, and how failures are reported.

What is NOT claimed: E1 has no fencing token and no exclusive claim. Two
workers holding the same live job can both write successfully, and the
read-then-write merge of ``meta``/``result`` can lose a concurrent write. The
concurrency tests below document exactly that.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from p1_local_support import (
    psql,
    requires_local_pg,
    rest_client,
    row_json,
    token,
)

from audiomind.services.job_store import (
    AuthorityToken,
    JobCreateStatus,
    JobStatus,
    JobWriteStatus,
    SupabaseJobStore,
)

pytestmark = requires_local_pg


def _store(**kwargs) -> SupabaseJobStore:
    return SupabaseJobStore(rest_client(**kwargs))


def _new_job(store: SupabaseJobStore, **meta) -> str:
    created = store.create("p1test", meta={"origin": "p1", **meta})
    assert created.status is JobCreateStatus.WRITE_CONFIRMED, created.error
    assert created.record is not None
    return created.record.job_id


def _set(job_id: str, sql_assignments: str) -> None:
    psql(f"update public.dsp_jobs set {sql_assignments} where job_id = '{job_id}'")


def _row(job_id: str) -> dict:
    row = row_json("dsp_jobs", "job_id", job_id)
    assert row is not None
    return row


def _lease(job_id: str) -> datetime | None:
    raw = psql(
        f"select extract(epoch from lease_expires_at) from public.dsp_jobs "
        f"where job_id = '{job_id}'"
    )
    return datetime.fromtimestamp(float(raw), UTC) if raw else None


# --- Baseline ---------------------------------------------------------------


def test_probe_accepts_the_migrated_table() -> None:
    SupabaseJobStore.probe(rest_client())


def test_create_is_confirmed_and_persisted() -> None:
    job_id = _new_job(_store())

    row = _row(job_id)
    assert row["status"] == "processing"
    assert row["meta"] == {"origin": "p1"}
    lease = _lease(job_id)
    assert lease is not None and lease > datetime.now(UTC)


# --- Conditional UPDATE -----------------------------------------------------


def test_update_on_a_live_job_succeeds_merges_meta_and_renews_the_lease() -> None:
    store = _store()
    job_id = _new_job(store)
    _set(job_id, "lease_expires_at = now() + interval '5 seconds'")
    old_lease = _lease(job_id)

    outcome = store.update(
        job_id, token=AuthorityToken.from_record(record), progress=40, stage="p1-stage", meta={"extra": 1}
    )

    assert outcome.status is JobWriteStatus.SUCCESS
    row = _row(job_id)
    assert row["progress"] == 40
    assert row["stage"] == "p1-stage"
    assert row["meta"] == {"origin": "p1", "extra": 1}
    new_lease = _lease(job_id)
    assert old_lease is not None and new_lease is not None and new_lease > old_lease


def test_update_on_a_missing_job_is_rejected_and_creates_nothing() -> None:
    outcome = _store().update("p1test_does_not_exist", progress=5)

    assert outcome.status is JobWriteStatus.REJECTED
    assert row_json("dsp_jobs", "job_id", "p1test_does_not_exist") is None


def test_terminal_job_rejects_update_and_heartbeat_and_stays_unchanged() -> None:
    store = _store()
    job_id = _new_job(store)
    finished = store.update(job_id, status=JobStatus.COMPLETED, result={"ok": True})
    assert finished.status is JobWriteStatus.SUCCESS
    assert _lease(job_id) is None
    before = _row(job_id)

    assert store.update(job_id, progress=10).status is JobWriteStatus.REJECTED
    # heartbeat has no pre-read: this rejection comes from the server-side
    # status filter alone.
    assert store.heartbeat(job_id).status is JobWriteStatus.REJECTED
    assert _row(job_id) == before


def test_expired_lease_is_rejected_by_the_server_side_filter() -> None:
    store = _store()
    job_id = _new_job(store)
    _set(job_id, "lease_expires_at = now() - interval '60 seconds'")
    before = _row(job_id)

    # heartbeat: no Python pre-check, so only the PostgREST `or` filter decides.
    assert store.heartbeat(job_id).status is JobWriteStatus.REJECTED
    assert store.update(job_id, progress=99).status is JobWriteStatus.REJECTED
    assert _row(job_id) == before


def test_null_lease_on_a_processing_job_counts_as_live() -> None:
    store = _store()
    job_id = _new_job(store)
    _set(job_id, "lease_expires_at = null")

    assert store.heartbeat(job_id).status is JobWriteStatus.SUCCESS
    assert _lease(job_id) is not None
    _set(job_id, "lease_expires_at = null")
    assert store.update(job_id, progress=12).status is JobWriteStatus.SUCCESS
    assert _row(job_id)["progress"] == 12


def test_live_lease_or_filter_semantics_on_real_postgrest() -> None:
    store = _store()
    null_job, future_job, past_job = (_new_job(store) for _ in range(3))
    _set(null_job, "lease_expires_at = null")
    _set(future_job, "lease_expires_at = now() + interval '10 minutes'")
    _set(past_job, "lease_expires_at = now() - interval '10 minutes'")

    response = (
        rest_client()
        .table("dsp_jobs")
        .select("job_id")
        .in_("job_id", [null_job, future_job, past_job])
        .or_(SupabaseJobStore._live_lease_filter(datetime.now(UTC)))
        .execute()
    )

    assert sorted(r["job_id"] for r in response.data) == sorted([null_job, future_job])


# --- Persistence failures are reported, never hidden ---------------------------


def test_unreachable_postgrest_is_reported_as_failure() -> None:
    dead = SupabaseJobStore(rest_client("http://127.0.0.1:1"))

    created = dead.create("p1test")
    assert created.status is JobCreateStatus.WRITE_FAILED
    assert dead.update("p1test_x", progress=1).status is JobWriteStatus.ERROR
    assert dead.heartbeat("p1test_x").status is JobWriteStatus.ERROR
    # Documented pre-existing behaviour: get() swallows the failure as None.
    assert dead.get("p1test_x") is None


def test_rejected_jwt_is_an_error_not_a_lost_lease() -> None:
    job_id = _new_job(_store())
    forged = _store(bearer=token(secret="not-the-harness-secret-0123456789abcdef"))

    assert forged.heartbeat(job_id).status is JobWriteStatus.ERROR
    assert forged.update(job_id, progress=3).status is JobWriteStatus.ERROR


def test_rls_denial_with_anon_role_is_indistinguishable_from_not_live() -> None:
    """LIMITATION (documented, not a guarantee).

    dsp_jobs has RLS on and no policies. A client using the anon role sees
    zero rows, so a write is reported as REJECTED, the same outcome as a lost
    lease, instead of ERROR. A misconfigured key therefore looks like lost
    authority.
    """
    store = _store()
    job_id = _new_job(store)
    before = _row(job_id)
    anon = _store(role="anon")

    assert anon.heartbeat(job_id).status is JobWriteStatus.REJECTED
    assert anon.update(job_id, progress=7).status is JobWriteStatus.REJECTED
    assert _row(job_id) == before


# --- Concurrency (documents the absence of fencing/exclusivity) ----------------


def _paused_after_read(store: SupabaseJobStore, barrier: threading.Barrier) -> None:
    original = store._fetch

    def fetch(job_id: str):
        record = original(job_id)
        barrier.wait(timeout=10)
        return record

    store._fetch = fetch  # type: ignore[method-assign]


def test_two_writers_both_succeed_and_a_meta_merge_is_lost() -> None:
    """LIMITATION: no exclusivity and no fencing in E1.

    Both writers read the same base, both pass the server filter (the job is
    live for both), so both report SUCCESS and the second full-``meta`` patch
    overwrites the first writer's key.
    """
    job_id = _new_job(_store())
    barrier = threading.Barrier(2)
    writers = [_store(), _store()]
    for writer in writers:
        _paused_after_read(writer, barrier)
    outcomes: dict[str, JobWriteStatus] = {}

    def run(name: str, writer: SupabaseJobStore) -> None:
        outcomes[name] = writer.update(job_id, meta={name: True}).status

    threads = [
        threading.Thread(target=run, args=(f"w{i}", w)) for i, w in enumerate(writers)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    assert outcomes == {"w0": JobWriteStatus.SUCCESS, "w1": JobWriteStatus.SUCCESS}
    meta = _row(job_id)["meta"]
    assert meta["origin"] == "p1"
    assert ("w0" in meta) != ("w1" in meta), f"expected exactly one key lost: {meta}"


def test_terminal_write_closes_the_window_for_a_writer_that_read_live() -> None:
    """Server-side guarantee: after a terminal write lands, a writer whose
    pre-read saw the job live is still rejected by the status filter."""
    job_id = _new_job(_store())
    barrier = threading.Barrier(2)
    finished = threading.Event()
    finisher, late = _store(), _store()
    _paused_after_read(finisher, barrier)
    _paused_after_read(late, barrier)
    late_original = late._fetch

    def late_fetch(jid: str):
        record = late_original(jid)
        finished.wait(timeout=10)
        return record

    late._fetch = late_fetch  # type: ignore[method-assign]
    results: dict[str, JobWriteStatus] = {}

    def finish() -> None:
        results["finisher"] = finisher.update(job_id, status=JobStatus.COMPLETED).status
        finished.set()

    def progress() -> None:
        results["late"] = late.update(job_id, progress=55).status

    threads = [threading.Thread(target=finish), threading.Thread(target=progress)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    assert results == {
        "finisher": JobWriteStatus.SUCCESS,
        "late": JobWriteStatus.REJECTED,
    }
    row = _row(job_id)
    assert row["status"] == "completed"
    assert row["progress"] != 55
    assert row["lease_expires_at"] is None


def test_expiry_between_pre_read_and_write_is_caught_by_the_server() -> None:
    """The Python pre-read sees a live lease; the lease expires before the
    UPDATE; the server-side `or` filter rejects the write."""
    store = _store()
    job_id = _new_job(store)
    original = store._fetch

    def fetch_then_expire(jid: str):
        record = original(jid)
        _set(jid, "lease_expires_at = now() - interval '1 second'")
        return record

    store._fetch = fetch_then_expire  # type: ignore[method-assign]
    before_progress = _row(job_id)["progress"]

    assert store.update(job_id, progress=77).status is JobWriteStatus.REJECTED
    assert _row(job_id)["progress"] == before_progress
