"""P1.2-C migration validation runner. LOCAL DOCKER ONLY, standard library only.

Applies the repository migrations BYTE FOR BYTE (read-only bind mount at
/migrations inside container bm-p12c-mig-db) to throwaway databases, one fresh
database per scenario, under explicit transaction / error-handling modes:

  stop      psql -v ON_ERROR_STOP=1 -f f        (autocommit, stop at first error)
  single    psql -1 -v ON_ERROR_STOP=1 -f f ... (one transaction)
  continue  psql -f f ...                       (autocommit, continue after error)

Every scenario records stdout/stderr/exit codes, schema/data/catalog snapshots,
assertions and a SHA256SUMS. Nothing outside this directory's evidence/ is written.

Usage (from the repository root):
    python -B apps/audiomind/tests/integration/migrations/runner.py
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
MIG_DIR = REPO / "supabase" / "migrations"
EVIDENCE_ROOT = HERE / "evidence"
CONTAINER = "bm-p12c-mig-db"
IMAGE = "postgres:15.8-alpine"

EXPECTED_INVENTORY = [
    "20260930183000_create_dsp_jobs.sql",
    "20261002230400_create_sessions.sql",
    "20261005180000_repair_job_and_session_schema.sql",
    "20261005220000_add_masters_status_column.sql",
    "20261008120000_create_project_document.sql",
    "20261008140000_create_project_documents.sql",
]
M = {f"m{i + 1}": f"/migrations/{name}" for i, name in enumerate(EXPECTED_INVENTORY)}
S = {
    "stubs": "/harness_sql/00_stubs.sql",
    "assumed": "/harness_sql/01_assumed_schema.sql",
    "old_shape": "/harness_sql/scenarios/old_sessions_shape.sql",
    "seed_old": "/harness_sql/scenarios/seed_sessions_old.sql",
    "seed_new": "/harness_sql/scenarios/seed_sessions_new.sql",
    "seed_masters": "/harness_sql/scenarios/seed_masters_null_status.sql",
    "ctl_fail": "/harness_sql/scenarios/control_fail.sql",
}
CATALOG_SQL = "/harness_sql/support/catalog.sql"

NEW_SESSIONS = ["session_id", "status", "payload", "created_at", "updated_at"]
OLD_SESSIONS = ["id", "data", "created_at", "updated_at"]
DOC_TABLES = ["audio_assets", "project_documents", "project_states", "projects"]
VERIFIED_NOTICE = "AudioMind job + session schema verified"
RECREATE_NOTICE = "public.sessions is empty and wrong-shaped; recreating it"


# --------------------------------------------------------------------------- utils
def utc() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_json(path: Path, obj: Any) -> None:
    write(path, json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n")


def psql_cmd(db: str, mode: str, files: list[str]) -> list[str]:
    cmd = ["docker", "exec", CONTAINER, "psql", "-X", "-U", "postgres", "-d", db,
           "-v", "VERBOSITY=verbose", "-e", "-b"]
    if mode in ("stop", "single"):
        cmd += ["-v", "ON_ERROR_STOP=1"]
    if mode == "single":
        cmd += ["-1"]
    for f in files:
        cmd += ["-f", f]
    return cmd


def query_json(db: str, *, sql: str | None = None, file: str | None = None) -> Any:
    cmd = ["docker", "exec", CONTAINER, "psql", "-X", "-At", "-U", "postgres", "-d", db,
           "-v", "ON_ERROR_STOP=1"]
    cmd += ["-c", sql] if sql is not None else ["-f", file]
    p = run(cmd)
    if p.returncode != 0:
        raise RuntimeError(f"snapshot query failed ({p.returncode}): {p.stderr}")
    return json.loads(p.stdout)


def snapshot(db: str) -> dict:
    catalog = query_json(db, file=CATALOG_SQL)
    data = {}
    for t in catalog["tables"]:
        rows = query_json(
            db,
            sql=(f'select coalesce(jsonb_agg(to_jsonb(t) order by to_jsonb(t)::text), '
                 f"'[]'::jsonb) from public.\"{t['name']}\" t"),
        )
        data[t["name"]] = {"count": len(rows), "sha256": sha_bytes(canon(rows).encode()),
                           "rows": rows}
    dump = run(["docker", "exec", CONTAINER, "pg_dump", "-U", "postgres",
                "--schema-only", "-d", db])
    if dump.returncode != 0:
        raise RuntimeError(f"pg_dump failed: {dump.stderr}")
    return {"catalog": catalog, "data": data, "schema": dump.stdout}


# ------------------------------------------------------------- catalog accessors
def tables(cat: dict) -> list[str]:
    return sorted(t["name"] for t in cat["tables"])


def oid(cat: dict, name: str) -> int | None:
    return next((t["oid"] for t in cat["tables"] if t["name"] == name), None)


def rls(cat: dict, name: str) -> bool | None:
    return next((t["rls"] for t in cat["tables"] if t["name"] == name), None)


def cols(cat: dict, name: str) -> list[str]:
    return [c["column"] for c in cat["columns"] if c["table"] == name]


def constraint_names(cat: dict, name: str) -> list[str]:
    return sorted(c["name"] for c in cat["constraints"] if c["table"] == name)


def structure(cat: dict) -> dict:
    """Catalog without OIDs: comparable across drop/recreate."""
    out = dict(cat)
    out["tables"] = [{k: v for k, v in t.items() if k != "oid"} for t in cat["tables"]]
    return out


def structure_diff(a: dict, b: dict) -> list[str]:
    sa, sb = structure(a), structure(b)
    return sorted(k for k in sa if canon(sa[k]) != canon(sb.get(k)))


def row_key(row: dict) -> str:
    for k in ("id", "session_id", "job_id"):
        if k in row:
            return f"{k}={row[k]}"
    return canon(row)


def integrity(ref: dict, after: dict) -> dict:
    """Per-table row-level comparison: lost / modified / added rows by key."""
    report = {}
    for name, ref_t in ref["data"].items():
        if ref_t["count"] == 0:
            continue
        after_rows = after["data"].get(name, {"rows": []})["rows"]
        ref_map = {row_key(r): canon(r) for r in ref_t["rows"]}
        aft_map = {row_key(r): canon(r) for r in after_rows}
        report[name] = {
            "rows_before": ref_t["count"],
            "rows_after": len(after_rows),
            "sha256_before": ref_t["sha256"],
            "sha256_after": after["data"].get(name, {}).get("sha256"),
            "table_present_after": name in after["data"],
            "lost": sorted(k for k in ref_map if k not in aft_map),
            "modified": sorted(k for k in ref_map if k in aft_map and ref_map[k] != aft_map[k]),
            "added": sorted(k for k in aft_map if k not in ref_map),
        }
    return report


# ------------------------------------------------------------------- scenarios
class Ctx:
    def __init__(self) -> None:
        self.steps: dict[str, dict] = {}
        self.catalogs: dict[str, dict] = {}
        self.before: dict = {}
        self.after: dict = {}
        self.mid: dict | None = None
        self.integrity: dict = {}

    def exit(self, label: str) -> int | str:
        rec = self.steps[label]
        return "NOT_RUN" if rec["status"] == "NOT_RUN" else rec["exit_code"]

    def states(self, label: str) -> list[str]:
        return self.steps[label].get("sqlstates", [])

    def err(self, label: str) -> str:
        return self.steps[label].get("stderr", "")

    def notice(self, label: str, text: str) -> bool:
        """True only if a server NOTICE line carries `text` (psql -b also echoes
        the failing statement's source to stderr, so a plain substring search
        would match the literal inside the DO block)."""
        return any("NOTICE:" in ln and text in ln for ln in self.err(label).splitlines())

    def cat(self, label: str) -> dict:
        return self.catalogs[label]


def chk(aid: str, desc: str, expected: Any, observed: Any) -> dict:
    return {"id": aid, "description": desc, "expected": expected,
            "observed": observed, "ok": observed == expected}


def step(label: str, mode: str, *files: str, mid: bool = False) -> dict:
    return {"label": label, "mode": mode, "files": list(files), "mid": mid}


BASE = [step("setup_stubs", "stop", S["stubs"]), step("setup_assumed", "stop", S["assumed"])]


def a_assert(c: Ctx) -> list[dict]:
    b, a = c.cat("m2"), c.after["catalog"]
    return [
        chk("A1", "m1 exit code", 0, c.exit("m1")),
        chk("A2", "m2 exit code", 0, c.exit("m2")),
        chk("A3", "m3 exit code (psql script error under ON_ERROR_STOP)", 3, c.exit("m3")),
        chk("A4", "m3 raised SQLSTATE 42601 (Part 3 syntax error)", True, "42601" in c.states("m3")),
        chk("A5", "m4..m6 not executed after the failure", ["NOT_RUN"] * 3,
            [c.exit("m4"), c.exit("m5"), c.exit("m6")]),
        chk("A6", "sessions drop+recreate from m3 persisted (OID after m2 != after m3)", True,
            oid(b, "sessions") is not None and oid(a, "sessions") is not None
            and oid(b, "sessions") != oid(a, "sessions")),
        chk("A7", "sessions has the repository shape", NEW_SESSIONS, cols(a, "sessions")),
        chk("A8", "sessions RLS enabled", True, rls(a, "sessions")),
        chk("A9", "dsp_jobs has meta and lease_expires_at", True,
            {"meta", "lease_expires_at"} <= set(cols(a, "dsp_jobs"))),
        chk("A10", "masters.status absent (m4 never ran)", False, "status" in cols(a, "masters")),
        chk("A11", "project tables absent (m5/m6 never ran)", [],
            sorted(set(DOC_TABLES) & set(tables(a)))),
        chk("A12", "Part 3 verification notice never emitted", False,
            c.notice("m3", VERIFIED_NOTICE)),
    ]


def b1_assert(c: Ctx) -> list[dict]:
    a = c.after["catalog"]
    return [
        chk("B1-1", "single-transaction exit code", 3, c.exit("all")),
        chk("B1-2", "SQLSTATE 42601 raised (m3 Part 3)", True, "42601" in c.states("all")),
        chk("B1-3", "catalog after == catalog before, OIDs included (full rollback)", True,
            canon(c.before["catalog"]) == canon(a)),
        chk("B1-4", "dsp_jobs absent", False, "dsp_jobs" in tables(a)),
        chk("B1-5", "sessions absent", False, "sessions" in tables(a)),
        chk("B1-6", "project tables absent", [], sorted(set(DOC_TABLES) & set(tables(a)))),
    ]


def b2_assert(c: Ctx) -> list[dict]:
    a = c.after["catalog"]
    return [
        chk("B2-1", "m1 exit code", 0, c.exit("m1")),
        chk("B2-2", "m2 exit code", 0, c.exit("m2")),
        chk("B2-3", "m3 exit code", 3, c.exit("m3")),
        chk("B2-4", "m3 SQLSTATE 42601", True, "42601" in c.states("m3")),
        chk("B2-5", "m4..m6 not executed", ["NOT_RUN"] * 3, [c.exit("m4"), c.exit("m5"), c.exit("m6")]),
        chk("B2-6", "m3 drop+recreate rolled back (sessions OID after m3 == after m2)", True,
            oid(c.cat("m2"), "sessions") is not None
            and oid(c.cat("m2"), "sessions") == oid(a, "sessions")),
        chk("B2-7", "catalog after m3 == catalog after m2 (m3 fully rolled back)", True,
            canon(c.cat("m2")) == canon(a)),
        chk("B2-8", "masters.status absent", False, "status" in cols(a, "masters")),
    ]


def c_assert(c: Ctx) -> list[dict]:
    bc, a = c.before["catalog"], c.after["catalog"]
    return [
        chk("C1", "m2 exit code", 0, c.exit("m2")),
        chk("C2", "m2 left the wrong-shaped sessions untouched (OID unchanged)", True,
            oid(bc, "sessions") == oid(c.cat("m2"), "sessions")),
        chk("C3", "m2 is a silent no-op: sessions still old shape after m2", OLD_SESSIONS,
            cols(c.cat("m2"), "sessions")),
        chk("C4", "m3 exit code", 3, c.exit("m3")),
        chk("C5", "m3 SQLSTATE 42601", True, "42601" in c.states("m3")),
        chk("C6", "m3 emitted the 'empty and wrong-shaped; recreating' notice", True,
            c.notice("m3", RECREATE_NOTICE)),
        chk("C7", "sessions OID changed (dropped and recreated)", True,
            oid(bc, "sessions") != oid(a, "sessions") and oid(a, "sessions") is not None),
        chk("C8", "sessions has the repository shape", NEW_SESSIONS, cols(a, "sessions")),
        chk("C9", "sessions constraints", ["sessions_pkey", "sessions_status_check"],
            constraint_names(a, "sessions")),
        chk("C10", "sessions RLS enabled", True, rls(a, "sessions")),
        chk("C11", "Part 3 verification notice never emitted", False, c.notice("m3", VERIFIED_NOTICE)),
    ]


def _session_integrity(c: Ctx) -> dict:
    return c.integrity.get("sessions", {})


def d1_assert(c: Ctx) -> list[dict]:
    bc, a, si = c.before["catalog"], c.after["catalog"], _session_integrity(c)
    return [
        chk("D1-1", "m2 exit code", 0, c.exit("m2")),
        chk("D1-2", "m3 exit code (guard abort)", 3, c.exit("m3")),
        chk("D1-3", "m3 SQLSTATE P0001 (guard RAISE)", True, "P0001" in c.states("m3")),
        chk("D1-4", "guard reports the synthetic row count", True,
            "has 25 row(s) and the wrong schema" in c.err("m3")),
        chk("D1-5", "sessions OID unchanged", True, oid(bc, "sessions") == oid(a, "sessions")),
        chk("D1-6", "sessions still old shape", OLD_SESSIONS, cols(a, "sessions")),
        chk("D1-7", "rows before/after", [25, 25], [si.get("rows_before"), si.get("rows_after")]),
        chk("D1-8", "data hash unchanged", True,
            si.get("sha256_before") is not None and si.get("sha256_before") == si.get("sha256_after")),
        chk("D1-9", "no lost or modified rows", [[], []], [si.get("lost"), si.get("modified")]),
    ]


def d2_assert(c: Ctx) -> list[dict]:
    bc, a, si = c.before["catalog"], c.after["catalog"], _session_integrity(c)
    return [
        chk("D2-1", "m2 exit code", 0, c.exit("m2")),
        chk("D2-2", "m3 exit code reported by a continue-on-error runner", 0, c.exit("m3")),
        chk("D2-3", "m3 hit the guard error (P0001) and kept going", True, "P0001" in c.states("m3")),
        chk("D2-4", "m3 then hit the Part 3 syntax error (42601)", True, "42601" in c.states("m3")),
        chk("D2-5", "sessions OID changed (DROP executed after the guard failed)", True,
            oid(bc, "sessions") != oid(a, "sessions") and oid(a, "sessions") is not None),
        chk("D2-6", "sessions recreated with the repository shape", NEW_SESSIONS, cols(a, "sessions")),
        chk("D2-7", "rows before/after", [25, 0], [si.get("rows_before"), si.get("rows_after")]),
        chk("D2-8", "all 25 synthetic rows lost", 25, len(si.get("lost", []))),
    ]


def e1_assert(c: Ctx) -> list[dict]:
    b, r1, a = c.before["catalog"], c.cat("m3_run1"), c.after["catalog"]
    o = [oid(b, "sessions"), oid(r1, "sessions"), oid(a, "sessions")]
    return [
        chk("E1-1", "m3 run 1 exit code", 3, c.exit("m3_run1")),
        chk("E1-2", "m3 run 2 exit code", 3, c.exit("m3_run2")),
        chk("E1-3", "both runs SQLSTATE 42601", [True, True],
            ["42601" in c.states("m3_run1"), "42601" in c.states("m3_run2")]),
        chk("E1-4", "structure after run 1 == after run 2 (OIDs excluded)", True,
            canon(structure(r1)) == canon(structure(a))),
        chk("E1-5", "sessions OID differs on every run (object identity not stable)", 3,
            len({x for x in o if x is not None})),
    ]


def e2_assert(c: Ctx) -> list[dict]:
    bc, a, si = c.before["catalog"], c.after["catalog"], _session_integrity(c)
    return [
        chk("E2-1", "sessions already has the repository shape before m3", NEW_SESSIONS,
            cols(bc, "sessions")),
        chk("E2-2", "m3 exit code", 3, c.exit("m3")),
        chk("E2-3", "m3 SQLSTATE P0001: guard refuses a correctly-shaped populated table", True,
            "P0001" in c.states("m3")),
        chk("E2-4", "guard message claims the wrong schema", True,
            "has 25 row(s) and the wrong schema" in c.err("m3")),
        chk("E2-5", "sessions OID unchanged", True, oid(bc, "sessions") == oid(a, "sessions")),
        chk("E2-6", "no lost or modified rows", [[], []], [si.get("lost"), si.get("modified")]),
        chk("E2-7", "data hash unchanged", True,
            si.get("sha256_before") is not None and si.get("sha256_before") == si.get("sha256_after")),
    ]


def e3_assert(c: Ctx) -> list[dict]:
    bc, a, si = c.before["catalog"], c.after["catalog"], _session_integrity(c)
    return [
        chk("E3-1", "m3 exit code reported by a continue-on-error runner", 0, c.exit("m3")),
        chk("E3-2", "m3 SQLSTATEs include P0001 and 42601", [True, True],
            ["P0001" in c.states("m3"), "42601" in c.states("m3")]),
        chk("E3-3", "sessions OID changed", True,
            oid(bc, "sessions") != oid(a, "sessions") and oid(a, "sessions") is not None),
        chk("E3-4", "rows before/after", [25, 0], [si.get("rows_before"), si.get("rows_after")]),
        chk("E3-5", "all 25 synthetic rows lost", 25, len(si.get("lost", []))),
    ]


def cr_assert(c: Ctx) -> list[dict]:
    bc, a = c.before["catalog"], c.after["catalog"]
    return [
        chk("CR1", "sessions old shape before m3", OLD_SESSIONS, cols(bc, "sessions")),
        chk("CR2", "m3 exit code", 3, c.exit("m3")),
        chk("CR3", "m3 SQLSTATE 42601 (Part 3)", True, "42601" in c.states("m3")),
        chk("CR4", "m3 emitted the 'empty and wrong-shaped; recreating' notice", True,
            c.notice("m3", RECREATE_NOTICE)),
        chk("CR5", "sessions OID changed (dropped and recreated)", True,
            oid(bc, "sessions") != oid(a, "sessions") and oid(a, "sessions") is not None),
        chk("CR6", "sessions has the repository shape", NEW_SESSIONS, cols(a, "sessions")),
        chk("CR7", "sessions constraints", ["sessions_pkey", "sessions_status_check"],
            constraint_names(a, "sessions")),
        chk("CR8", "sessions RLS enabled", True, rls(a, "sessions")),
        chk("CR9", "dsp_jobs has meta and lease_expires_at", True,
            {"meta", "lease_expires_at"} <= set(cols(a, "dsp_jobs"))),
        chk("CR10", "Part 3 verification notice never emitted", False, c.notice("m3", VERIFIED_NOTICE)),
    ]


def d1r_assert(c: Ctx) -> list[dict]:
    bc, a, si = c.before["catalog"], c.after["catalog"], _session_integrity(c)
    return [
        chk("D1R-1", "m3 exit code (guard abort)", 3, c.exit("m3")),
        chk("D1R-2", "m3 SQLSTATE P0001 only (stopped at the guard)", ["P0001"], c.states("m3")),
        chk("D1R-3", "guard reports the synthetic row count", True,
            "has 25 row(s) and the wrong schema" in c.err("m3")),
        chk("D1R-4", "sessions OID unchanged", True, oid(bc, "sessions") == oid(a, "sessions")),
        chk("D1R-5", "sessions still old shape", OLD_SESSIONS, cols(a, "sessions")),
        chk("D1R-6", "rows before/after", [25, 25], [si.get("rows_before"), si.get("rows_after")]),
        chk("D1R-7", "data hash unchanged", True,
            si.get("sha256_before") is not None and si.get("sha256_before") == si.get("sha256_after")),
        chk("D1R-8", "no lost or modified rows", [[], []], [si.get("lost"), si.get("modified")]),
        chk("D1R-9", "Part 1 (dsp_jobs) still applied before the guard: columns present", True,
            {"meta", "lease_expires_at"} <= set(cols(a, "dsp_jobs"))),
    ]


def d2r_assert(c: Ctx) -> list[dict]:
    bc, a, si = c.before["catalog"], c.after["catalog"], _session_integrity(c)
    return [
        chk("D2R-1", "m3 exit code reported by a continue-on-error runner", 0, c.exit("m3")),
        chk("D2R-2", "m3 SQLSTATEs in order: guard P0001, then Part 3 42601", ["P0001", "42601"],
            c.states("m3")),
        chk("D2R-3", "sessions OID changed (DROP executed after the guard failed)", True,
            oid(bc, "sessions") != oid(a, "sessions") and oid(a, "sessions") is not None),
        chk("D2R-4", "sessions recreated with the repository shape", NEW_SESSIONS, cols(a, "sessions")),
        chk("D2R-5", "rows before/after", [25, 0], [si.get("rows_before"), si.get("rows_after")]),
        chk("D2R-6", "all 25 synthetic rows lost", 25, len(si.get("lost", []))),
    ]


E4_ORDER = ["m1", "m2", "m4", "m5", "m6"]


def e4_assert(c: Ctx) -> list[dict]:
    mid, a = c.mid["catalog"], c.after["catalog"]
    masters_mid = {r["id"]: r for r in c.mid["data"]["masters"]["rows"]}
    masters_after = {r["id"]: r for r in c.after["data"]["masters"]["rows"]}
    c201, c202 = "00000000-0000-4000-8000-00000000c201", "00000000-0000-4000-8000-00000000c202"
    others_equal = all(
        c.mid["data"][t]["sha256"] == c.after["data"].get(t, {}).get("sha256")
        for t in c.mid["data"] if t != "masters"
    )
    return [
        chk("E4-1", "pass 1 exit codes (m1,m2,m4,m5,m6)", [0] * 5, [c.exit(f"p1_{m}") for m in E4_ORDER]),
        chk("E4-2", "pass 2 exit codes (m1,m2,m4,m5,m6)", [0] * 5, [c.exit(f"p2_{m}") for m in E4_ORDER]),
        chk("E4-3", "structure identical after pass 2 (columns, constraints, indexes, policies, comments, RLS)",
            [], structure_diff(mid, a)),
        chk("E4-4", "table OIDs unchanged by pass 2", True,
            canon(sorted((t["name"], t["oid"]) for t in mid["tables"]))
            == canon(sorted((t["name"], t["oid"]) for t in a["tables"]))),
        chk("E4-5", "policy count (4 tables x 4 policies)", 16, len(a["policies"])),
        chk("E4-6", "re-run of m4 rewrote masters.status NULL -> 'completed' (data not idempotent)",
            [None, "completed"],
            [masters_mid.get(c201, {}).get("status"), masters_after.get(c201, {}).get("status")]),
        chk("E4-7", "non-NULL masters.status untouched", ["error", "error"],
            [masters_mid.get(c202, {}).get("status"), masters_after.get(c202, {}).get("status")]),
        chk("E4-8", "all other tables' data hashes unchanged", True, others_equal),
        chk("E4-9", "no rows lost", [], sorted(k for t in c.integrity.values() for k in t["lost"])),
    ]


def f1_assert(c: Ctx) -> list[dict]:
    a = c.after["catalog"]
    return [
        chk("F1-1", "exit codes m1, control, m2", [0, 3, "NOT_RUN"],
            [c.exit("m1"), c.exit("ctl_fail"), c.exit("m2")]),
        chk("F1-2", "control failure SQLSTATE P0001", True, "P0001" in c.states("ctl_fail")),
        chk("F1-3", "m1 survives (dsp_jobs present)", True, "dsp_jobs" in tables(a)),
        chk("F1-4", "m2 never ran (sessions absent)", False, "sessions" in tables(a)),
    ]


def f2_assert(c: Ctx) -> list[dict]:
    a = c.after["catalog"]
    return [
        chk("F2-1", "single-transaction exit code", 3, c.exit("all")),
        chk("F2-2", "control failure SQLSTATE P0001", True, "P0001" in c.states("all")),
        chk("F2-3", "catalog after == catalog before, OIDs included (full rollback)", True,
            canon(c.before["catalog"]) == canon(a)),
        chk("F2-4", "dsp_jobs absent (m1 rolled back)", False, "dsp_jobs" in tables(a)),
    ]


def f3_assert(c: Ctx) -> list[dict]:
    a = c.after["catalog"]
    return [
        chk("F3-1", "exit code reported by a continue-on-error runner", 0, c.exit("all")),
        chk("F3-2", "control failure SQLSTATE P0001 was raised", True, "P0001" in c.states("all")),
        chk("F3-3", "m1 persisted (dsp_jobs present)", True, "dsp_jobs" in tables(a)),
        chk("F3-4", "m2 ran after the failure (sessions present)", True, "sessions" in tables(a)),
    ]


SCENARIOS: list[dict] = [
    {"id": "A", "title": "Empty base, autocommit, ON_ERROR_STOP=1 per file; sequence stops at first failure",
     "setup": BASE, "steps": [step(k, "stop", v) for k, v in M.items()], "sequence_stop": True,
     "expected_failure": True, "assert": a_assert},
    {"id": "B1", "title": "Empty base, all six files in ONE transaction (psql -1 -v ON_ERROR_STOP=1)",
     "setup": BASE, "steps": [step("all", "single", *M.values())], "sequence_stop": True,
     "expected_failure": True, "assert": b1_assert},
    {"id": "B2", "title": "Empty base, one transaction PER FILE (psql -1 each); sequence stops at first failure",
     "setup": BASE, "steps": [step(k, "single", v) for k, v in M.items()], "sequence_stop": True,
     "expected_failure": True, "assert": b2_assert},
    {"id": "C", "title": "Old-shape EMPTY sessions, then m2 + m3 (ON_ERROR_STOP=1)",
     "setup": BASE + [step("setup_m1", "stop", M["m1"]), step("setup_old_shape", "stop", S["old_shape"])],
     "steps": [step("m2", "stop", M["m2"]), step("m3", "stop", M["m3"])], "sequence_stop": True,
     "expected_failure": True, "assert": c_assert},
    {"id": "D1", "title": "Old-shape sessions with 25 synthetic rows, m2 + m3 with ON_ERROR_STOP=1",
     "setup": BASE + [step("setup_m1", "stop", M["m1"]), step("setup_old_shape", "stop", S["old_shape"]),
                      step("setup_seed_old", "stop", S["seed_old"])],
     "steps": [step("m2", "stop", M["m2"]), step("m3", "stop", M["m3"])], "sequence_stop": True,
     "expected_failure": True, "assert": d1_assert},
    {"id": "D2", "title": "Old-shape sessions with 25 synthetic rows, m2 + m3 with a CONTINUE-after-error runner",
     "setup": BASE + [step("setup_m1", "stop", M["m1"]), step("setup_old_shape", "stop", S["old_shape"]),
                      step("setup_seed_old", "stop", S["seed_old"])],
     "steps": [step("m2", "continue", M["m2"]), step("m3", "continue", M["m3"])], "sequence_stop": False,
     "expected_failure": True, "assert": d2_assert},
    {"id": "CR", "title": "Old-shape EMPTY sessions, repair m3 ONLY (ON_ERROR_STOP=1)",
     "setup": BASE + [step("setup_m1", "stop", M["m1"]), step("setup_old_shape", "stop", S["old_shape"])],
     "steps": [step("m3", "stop", M["m3"])], "sequence_stop": True,
     "expected_failure": True, "assert": cr_assert},
    {"id": "D1R", "title": "Old-shape sessions with 25 synthetic rows, repair m3 ONLY (ON_ERROR_STOP=1)",
     "setup": BASE + [step("setup_m1", "stop", M["m1"]), step("setup_old_shape", "stop", S["old_shape"]),
                      step("setup_seed_old", "stop", S["seed_old"])],
     "steps": [step("m3", "stop", M["m3"])], "sequence_stop": True,
     "expected_failure": True, "assert": d1r_assert},
    {"id": "D2R", "title": "Old-shape sessions with 25 synthetic rows, repair m3 ONLY (CONTINUE-after-error)",
     "setup": BASE + [step("setup_m1", "stop", M["m1"]), step("setup_old_shape", "stop", S["old_shape"]),
                      step("setup_seed_old", "stop", S["seed_old"])],
     "steps": [step("m3", "continue", M["m3"])], "sequence_stop": False,
     "expected_failure": True, "assert": d2r_assert},
    {"id": "E1", "title": "Re-run m3 twice over the repository-shaped EMPTY sessions (ON_ERROR_STOP=1)",
     "setup": BASE + [step("setup_m1", "stop", M["m1"]), step("setup_m2", "stop", M["m2"])],
     "steps": [step("m3_run1", "stop", M["m3"]), step("m3_run2", "stop", M["m3"])], "sequence_stop": False,
     "expected_failure": True, "assert": e1_assert},
    {"id": "E2", "title": "Re-run m3 over repository-shaped sessions with 25 synthetic rows (ON_ERROR_STOP=1)",
     "setup": BASE + [step("setup_m1", "stop", M["m1"]), step("setup_m2", "stop", M["m2"]),
                      step("setup_seed_new", "stop", S["seed_new"])],
     "steps": [step("m3", "stop", M["m3"])], "sequence_stop": True,
     "expected_failure": True, "assert": e2_assert},
    {"id": "E3", "title": "Re-run m3 over repository-shaped sessions with 25 synthetic rows (CONTINUE-after-error)",
     "setup": BASE + [step("setup_m1", "stop", M["m1"]), step("setup_m2", "stop", M["m2"]),
                      step("setup_seed_new", "stop", S["seed_new"])],
     "steps": [step("m3", "continue", M["m3"])], "sequence_stop": False,
     "expected_failure": True, "assert": e3_assert},
    {"id": "E4", "title": "Re-run of every non-repair migration (m1,m2,m4,m5,m6) twice; masters seeded between passes",
     "setup": BASE,
     "steps": [step(f"p1_{m}", "stop", M[m]) for m in E4_ORDER]
              + [step("seed_masters", "stop", S["seed_masters"], mid=True)]
              + [step(f"p2_{m}", "stop", M[m]) for m in E4_ORDER],
     "sequence_stop": True, "expected_failure": False, "assert": e4_assert},
    {"id": "F1", "title": "Controlled failure between m1 and m2, autocommit ON_ERROR_STOP=1 per file",
     "setup": BASE, "steps": [step("m1", "stop", M["m1"]), step("ctl_fail", "stop", S["ctl_fail"]),
                              step("m2", "stop", M["m2"])],
     "sequence_stop": True, "expected_failure": False, "assert": f1_assert},
    {"id": "F2", "title": "Controlled failure between m1 and m2, ONE transaction (psql -1)",
     "setup": BASE, "steps": [step("all", "single", M["m1"], S["ctl_fail"], M["m2"])],
     "sequence_stop": True, "expected_failure": False, "assert": f2_assert},
    {"id": "F3", "title": "Controlled failure between m1 and m2, CONTINUE-after-error in one psql session",
     "setup": BASE, "steps": [step("all", "continue", M["m1"], S["ctl_fail"], M["m2"])],
     "sequence_stop": False, "expected_failure": False, "assert": f3_assert},
]


# ------------------------------------------------------------------ execution
def exec_step(db: str, st: dict, out: Path, idx: int) -> dict:
    cmd = psql_cmd(db, st["mode"], st["files"])
    start = utc()
    p = run(cmd)
    rec = {
        "label": st["label"], "mode": st["mode"], "files": st["files"],
        "command": " ".join(cmd), "utc_start": start, "utc_end": utc(),
        "status": "RUN", "exit_code": p.returncode,
        "sqlstates": re.findall(r"ERROR:\s+([0-9A-Z]{5}):", p.stderr),
        "error_lines": [ln for ln in p.stderr.splitlines() if "ERROR:" in ln],
        "stdout": p.stdout, "stderr": p.stderr,
    }
    base = out / "steps" / f"{idx:02d}_{st['label']}"
    write(base.with_suffix(".stdout.log"), p.stdout)
    write(base.with_suffix(".stderr.log"), p.stderr)
    write(base.with_suffix(".exit_code.txt"), f"{p.returncode}\n")
    return rec


def classify(sc: dict, assertions: list[dict], integ: dict, error: str | None) -> str:
    if error is not None or any(a["observed"] is None for a in assertions):
        return "INCOMPLETE"
    if any(t["lost"] for t in integ.values()):
        return "DATA_LOSS_CONFIRMED"
    if not all(a["ok"] for a in assertions):
        return "FAIL"
    return "EXPECTED_FAILURE" if sc["expected_failure"] else "PASS"


def run_scenario(sc: dict, run_id: str, root: Path, env_common: str) -> dict:
    out = root / sc["id"]
    db = f"p12c_{sc['id'].lower()}_{run_id}"
    c = Ctx()
    logs_out, logs_err, exits, cmds = [], [], [], []
    error = None
    assertions: list[dict] = []
    created = run(["docker", "exec", CONTAINER, "createdb", "-U", "postgres", "-T", "template0", db])
    cmds.append(f"docker exec {CONTAINER} createdb -U postgres -T template0 {db}")
    try:
        if created.returncode != 0:
            raise RuntimeError(f"createdb failed: {created.stderr}")
        idx = 0
        for st in sc["setup"]:
            idx += 1
            rec = exec_step(db, st, out, idx)
            c.steps[st["label"]] = rec
            cmds.append(rec["command"])
            exits.append(f"{st['label']}: {rec['exit_code']}")
            logs_out.append(f"===== [{idx:02d}] {st['label']} ({st['mode']}) {rec['utc_start']}\n{rec['stdout']}")
            logs_err.append(f"===== [{idx:02d}] {st['label']} ({st['mode']}) {rec['utc_start']}\n{rec['stderr']}")
            if rec["exit_code"] != 0:
                raise RuntimeError(f"setup step {st['label']} failed")
        c.before = snapshot(db)
        stopped = False
        for st in sc["steps"]:
            idx += 1
            if stopped:
                c.steps[st["label"]] = {"label": st["label"], "status": "NOT_RUN", "exit_code": None,
                                        "files": st["files"], "mode": st["mode"]}
                exits.append(f"{st['label']}: NOT_RUN")
                continue
            rec = exec_step(db, st, out, idx)
            c.steps[st["label"]] = rec
            cmds.append(rec["command"])
            exits.append(f"{st['label']}: {rec['exit_code']}")
            logs_out.append(f"===== [{idx:02d}] {st['label']} ({st['mode']}) {rec['utc_start']}\n{rec['stdout']}")
            logs_err.append(f"===== [{idx:02d}] {st['label']} ({st['mode']}) {rec['utc_start']}\n{rec['stderr']}")
            c.catalogs[st["label"]] = query_json(db, file=CATALOG_SQL)
            write_json(out / "steps" / f"{idx:02d}_{st['label']}.catalog.json", c.catalogs[st["label"]])
            if st["mid"]:
                c.mid = snapshot(db)
            if rec["exit_code"] != 0 and sc["sequence_stop"]:
                stopped = True
        c.after = snapshot(db)
        c.integrity = integrity(c.mid or c.before, c.after)
        assertions = sc["assert"](c)
    except Exception as exc:  # recorded, scenario becomes INCOMPLETE
        error = f"{type(exc).__name__}: {exc}"

    verdict = classify(sc, assertions, c.integrity, error)
    write(out / "ENV.txt", env_common + f"scenario: {sc['id']} - {sc['title']}\ndatabase: {db}\n"
          "commands:\n" + "".join(f"  {x}\n" for x in cmds))
    write(out / "stdout.log", "\n".join(logs_out))
    write(out / "stderr.log", "\n".join(logs_err))
    write(out / "exit_code.txt", "\n".join(exits) + "\n")
    for tag, snap in (("before", c.before), ("mid", c.mid), ("after", c.after)):
        if snap:
            write(out / f"schema_{tag}.sql", snap["schema"])
            write_json(out / f"data_{tag}.json", snap["data"])
            write_json(out / f"catalog_{tag}.json", snap["catalog"])
    steps_meta = {k: {kk: vv for kk, vv in v.items() if kk not in ("stdout", "stderr")}
                  for k, v in c.steps.items()}
    result = {
        "scenario": sc["id"], "title": sc["title"], "database": db, "verdict": verdict,
        "error": error, "expected_failure": sc["expected_failure"],
        "assertions": assertions, "integrity": c.integrity, "steps": steps_meta,
        "observations": {
            "structure_diff_before_vs_after": structure_diff(c.before["catalog"], c.after["catalog"])
            if c.before and c.after else None,
        },
    }
    write_json(out / "assertions.json", result)
    sums = [f"{sha_bytes(p.read_bytes())}  {p.relative_to(out).as_posix()}"
            for p in sorted(out.rglob("*")) if p.is_file() and p.name != "SHA256SUMS"]
    write(out / "SHA256SUMS", "\n".join(sums) + "\n")
    return result


def migration_hashes() -> dict[str, str]:
    return {p.name: sha_bytes(p.read_bytes()) for p in sorted(MIG_DIR.glob("*.sql"))}


def main() -> int:
    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dt%H%M%Sz")
    root = EVIDENCE_ROOT / run_id.upper()
    root.mkdir(parents=True, exist_ok=False)

    inventory = sorted(p.name for p in MIG_DIR.glob("*.sql"))
    hashes_before = migration_hashes()
    write(root / "migrations_sha256_before.txt",
          "".join(f"{h}  supabase/migrations/{n}\n" for n, h in hashes_before.items()))
    if inventory != EXPECTED_INVENTORY:
        write(root / "ABORTED.txt", f"inventory mismatch: {inventory}\n")
        return 2

    # Pre-flight isolation checks.
    insp = json.loads(run(["docker", "inspect", CONTAINER]).stdout)[0]
    mounts = {m["Destination"]: m["RW"] for m in insp["Mounts"]}
    ports = insp["HostConfig"]["PortBindings"]
    in_container = run(["docker", "exec", CONTAINER, "sh", "-c", "cd /migrations && sha256sum *.sql"]).stdout
    container_hashes = {ln.split()[1]: ln.split()[0] for ln in in_container.splitlines() if ln.strip()}
    preflight = {
        "migrations_mount_read_only": mounts.get("/migrations") is False,
        "harness_sql_mount_read_only": mounts.get("/harness_sql") is False,
        "host_ip_bindings": sorted({b["HostIp"] for v in ports.values() for b in v}),
        "container_hashes_equal_host": container_hashes == hashes_before,
        "health": insp["State"].get("Health", {}).get("Status"),
    }
    write_json(root / "preflight.json", preflight)
    if not (preflight["migrations_mount_read_only"] and preflight["harness_sql_mount_read_only"]
            and preflight["host_ip_bindings"] == ["127.0.0.1"]
            and preflight["container_hashes_equal_host"] and preflight["health"] == "healthy"):
        write(root / "ABORTED.txt", "pre-flight isolation check failed; see preflight.json\n")
        return 2

    git = lambda *a: run(["git", "-C", str(REPO), *a]).stdout.strip()  # noqa: E731
    env_common = "\n".join([
        f"utc: {utc()}",
        f"run_id: {run_id}",
        f"repo_branch: {git('rev-parse', '--abbrev-ref', 'HEAD')}",
        f"repo_head: {git('rev-parse', 'HEAD')}",
        f"container: {CONTAINER} (compose project bm-p12c-mig)",
        f"image: {IMAGE} {run(['docker', 'image', 'inspect', '--format', '{{index .RepoDigests 0}}', IMAGE]).stdout.strip()}",
        f"psql: {run(['docker', 'exec', CONTAINER, 'psql', '--version']).stdout.strip()}",
        f"server: {run(['docker', 'exec', CONTAINER, 'psql', '-X', '-At', '-U', 'postgres', '-c', 'select version()']).stdout.strip()}",
        "migration_sha256:",
        *[f"  {h}  {n}" for n, h in hashes_before.items()],
    ]) + "\n"
    write(root / "ENV.txt", env_common)

    results = [run_scenario(sc, run_id, root, env_common) for sc in SCENARIOS]

    hashes_after = migration_hashes()
    write(root / "migrations_sha256_after.txt",
          "".join(f"{h}  supabase/migrations/{n}\n" for n, h in hashes_after.items()))
    summary = {
        "run_id": run_id, "utc_end": utc(),
        "migrations_unchanged": hashes_after == hashes_before,
        "scenarios": {r["scenario"]: {
            "verdict": r["verdict"], "error": r["error"],
            "failed_assertions": [a["id"] for a in r["assertions"] if not a["ok"]],
            "exit_codes": {k: v.get("exit_code") if v.get("status") != "NOT_RUN" else "NOT_RUN"
                           for k, v in r["steps"].items() if not k.startswith("setup_")},
        } for r in results},
    }
    write_json(root / "summary.json", summary)
    sums = [f"{sha_bytes(p.read_bytes())}  {p.relative_to(root).as_posix()}"
            for p in sorted(root.rglob("*")) if p.is_file() and p.name != "SHA256SUMS"]
    write(root / "SHA256SUMS", "\n".join(sums) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"evidence: {root}")
    return 0 if summary["migrations_unchanged"] else 1


if __name__ == "__main__":
    sys.exit(main())
