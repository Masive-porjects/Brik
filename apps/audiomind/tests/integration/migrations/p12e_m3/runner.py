"""P1.2-E.1 runner: validates the dsp_jobs Part 1 kept by the neutralized m3.

LOCAL DOCKER ONLY (container bm-p12e-m3-db), standard library only.

Input under test (--input):
  repo            the working-tree m3, executed byte for byte from the
                  read-only mount /migrations
  original-part1  Part 1 extracted from the preserved original
                  evidence/original/m3_8f2dbc9.git_blob.sql (streamed on stdin)
  <path>          any other file, e.g. a scratch mutant (streamed on stdin)

Modes: stop (-v ON_ERROR_STOP=1), single (-1 -v ON_ERROR_STOP=1),
continue (no ON_ERROR_STOP). Every case runs on a fresh database, twice.
Evidence goes to <evidence-root>/<label>/.

Usage (repository root):
  python -B apps/audiomind/tests/integration/migrations/p12e_m3/runner.py \
      --input repo --label post_edit_neutralized
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[5]
CONTAINER = "bm-p12e-m3-db"
IMAGE = "postgres:15.8-alpine"
M1 = "/migrations/20260930183000_create_dsp_jobs.sql"
M2 = "/migrations/20261002230400_create_sessions.sql"
M3_NAME = "20261005180000_repair_job_and_session_schema.sql"
ORIGINAL = HERE / "evidence" / "original" / "m3_8f2dbc9.git_blob.sql"
SQL = "/p12e_sql/"
MODES = ("stop", "single", "continue")

META_OK = ["jsonb", "NO", "'{}'::jsonb"]
LEASE_OK = ["timestamp with time zone", "YES", None]
TEXT_NULL = ["text", "YES", None]
INDEX_OK = ("CREATE INDEX dsp_jobs_lease_expires_at_idx ON public.dsp_jobs USING btree "
            "(lease_expires_at) WHERE (lease_expires_at IS NOT NULL)")
INDEX_COLLISION = "CREATE INDEX dsp_jobs_lease_expires_at_idx ON public.dsp_jobs USING btree (created_at)"
META_COMMENT = ("Submit-time job input (track_id, preset_id, ...) kept separate from result so a "
                "reader can tell what the job was asked to do from what it produced.")
LEASE_COMMENT = ("Worker heartbeat deadline. Null once the job reaches a terminal status; a reader "
                 "past this instant treats the job as dead and reclaimable.")

# --------------------------------------------------------------------- cases
# setup: files applied before the "before" snapshot.
# expect: final meta/lease column definition and index definition.
LEGACY = [SQL + "shape_legacy.sql"]
CASES: dict[str, dict] = {
    "A": {"title": "Fresh m1 output (Part 1 columns and index already present), no rows",
          "setup": [M1], "expect": (META_OK, LEASE_OK, INDEX_OK)},
    "A0": {"title": "Drift shape: m1 without meta, lease_expires_at and the lease index, no rows",
           "setup": LEGACY, "expect": (META_OK, LEASE_OK, INDEX_OK)},
    "B": {"title": "Fresh m1 output with 30 populated rows (meta and lease values set)",
          "setup": [M1, SQL + "seed_base.sql", SQL + "seed_meta.sql", SQL + "seed_lease.sql"],
          "expect": (META_OK, LEASE_OK, INDEX_OK)},
    "C": {"title": "Drift shape with 30 populated rows",
          "setup": LEGACY + [SQL + "seed_base.sql"], "expect": (META_OK, LEASE_OK, INDEX_OK)},
    "D": {"title": "Fresh m1 output, rows with NULL in every nullable column of each third row and NULL lease everywhere",
          "setup": [M1, SQL + "seed_base.sql"], "expect": (META_OK, LEASE_OK, INDEX_OK)},
    "E": {"title": "Compatible pre-existing meta + lease, lease index missing",
          "setup": LEGACY + [SQL + "addon_meta_ok.sql", SQL + "addon_lease_ok.sql", SQL + "seed_base.sql",
                             SQL + "seed_meta.sql", SQL + "seed_lease.sql"],
          "expect": (META_OK, LEASE_OK, INDEX_OK)},
    "F1": {"title": "Incompatible pre-existing meta (text, nullable)",
           "setup": LEGACY + [SQL + "addon_meta_text.sql", SQL + "seed_base.sql", SQL + "seed_meta_text.sql"],
           "expect": (TEXT_NULL, LEASE_OK, INDEX_OK)},
    "F2": {"title": "Incompatible pre-existing lease_expires_at (text)",
           "setup": LEGACY + [SQL + "addon_lease_text.sql", SQL + "seed_base.sql", SQL + "seed_lease_text.sql"],
           "expect": (META_OK, TEXT_NULL, INDEX_OK)},
    "F3": {"title": "Index name already taken by a different index definition",
           "setup": LEGACY + [SQL + "addon_meta_ok.sql", SQL + "addon_lease_ok.sql",
                              SQL + "addon_index_collision.sql", SQL + "seed_base.sql"],
           "expect": (META_OK, LEASE_OK, INDEX_COLLISION)},
    "G1": {"title": "Partial: only meta exists",
           "setup": LEGACY + [SQL + "addon_meta_ok.sql", SQL + "seed_base.sql", SQL + "seed_meta.sql"],
           "expect": (META_OK, LEASE_OK, INDEX_OK)},
    "G2": {"title": "Partial: only lease_expires_at exists (no index)",
           "setup": LEGACY + [SQL + "addon_lease_ok.sql", SQL + "seed_base.sql", SQL + "seed_lease.sql"],
           "expect": (META_OK, LEASE_OK, INDEX_OK)},
    "R0": {"title": "Sessions guard: no sessions table exists; m3 must not create one",
           "setup": [M1], "expect": (META_OK, LEASE_OK, INDEX_OK), "sessions": "absent"},
    "R1": {"title": "Sessions guard: OLD-shape sessions with 25 rows (P1.2-C D2R data-loss scenario)",
           "setup": [M1, SQL + "sessions_old_seeded.sql"], "expect": (META_OK, LEASE_OK, INDEX_OK),
           "sessions": "unchanged"},
    "R2": {"title": "Sessions guard: repository-shape sessions with 25 rows (P1.2-C E2/E3 scenario)",
           "setup": [M1, M2, SQL + "sessions_target_seed.sql"], "expect": (META_OK, LEASE_OK, INDEX_OK),
           "sessions": "unchanged"},
}
INJECT_SETUP = LEGACY + [SQL + "seed_base.sql", SQL + "inject.sql"]
STEP_DEPS = {1: set(), 2: set(), 3: {1}, 4: {2}, 5: {2}}


# --------------------------------------------------------------------- utils
def utc() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def canon(o: Any) -> str:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def run(cmd: list[str], stdin: bytes | None = None) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, input=stdin, capture_output=True)
    p.stdout = p.stdout.decode("utf-8", "replace")
    p.stderr = p.stderr.decode("utf-8", "replace")
    return p


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_json(path: Path, obj: Any) -> None:
    write(path, json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def extract_original_part1() -> bytes:
    text = ORIGINAL.read_bytes().decode("utf-8")
    start = text.index("-- ── Part 1:")
    end = text.index("-- ── Part 2:")
    return text[start:end].encode("utf-8")


class Input:
    def __init__(self, spec: str) -> None:
        self.spec = spec
        if spec == "repo":
            self.path = f"/migrations/{M3_NAME}"
            self.data = None
            self.bytes = (REPO / "supabase" / "migrations" / M3_NAME).read_bytes()
        else:
            self.path = "-"
            self.data = extract_original_part1() if spec == "original-part1" else Path(spec).read_bytes()
            self.bytes = self.data
        self.sha256 = sha(self.bytes)

    def cmd(self, db: str, mode: str, pgoptions: str | None = None) -> list[str]:
        cmd = ["docker", "exec"]
        if self.data is not None:
            cmd.append("-i")
        if pgoptions:
            cmd += ["-e", f"PGOPTIONS={pgoptions}"]
        cmd += [CONTAINER, "psql", "-X", "-U", "postgres", "-d", db,
                "-v", "VERBOSITY=verbose", "-e", "-b"]
        if mode in ("stop", "single"):
            cmd += ["-v", "ON_ERROR_STOP=1"]
        if mode == "single":
            cmd.append("-1")
        return cmd + ["-f", self.path]


def psql_file(db: str, path: str) -> subprocess.CompletedProcess:
    return run(["docker", "exec", CONTAINER, "psql", "-X", "-U", "postgres", "-d", db,
                "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=verbose", "-f", path])


def query_json(db: str, *, sql: str | None = None, file: str | None = None) -> Any:
    cmd = ["docker", "exec", CONTAINER, "psql", "-X", "-At", "-U", "postgres", "-d", db, "-v", "ON_ERROR_STOP=1"]
    cmd += ["-c", sql] if sql is not None else ["-f", file]
    p = run(cmd)
    if p.returncode != 0:
        raise RuntimeError(f"snapshot query failed: {p.stderr}")
    return json.loads(p.stdout)


def snapshot(db: str) -> dict:
    cat = query_json(db, file=SQL + "catalog.sql")
    data = {}
    for t in cat["tables"]:
        rows = query_json(db, sql=(f"select coalesce(jsonb_agg(to_jsonb(t) order by to_jsonb(t)::text),"
                                   f"'[]'::jsonb) from public.\"{t['name']}\" t"))
        data[t["name"]] = {"count": len(rows), "sha256": sha(canon(rows).encode()), "rows": rows}
    dump = run(["docker", "exec", CONTAINER, "pg_dump", "-U", "postgres", "--schema-only", "-d", db])
    return {"catalog": cat, "data": data, "schema": dump.stdout}


def coldef(cat: dict, table: str, col: str) -> list | None:
    for c in cat["columns"]:
        if c["table"] == table and c["column"] == col:
            return [c["type"], c["nullable"], c["default"]]
    return None


def index_def(cat: dict, name: str) -> str | None:
    return next((i["def"] for i in cat["indexes"] if i["name"] == name), None)


def comment(cat: dict, table: str, col: str) -> str | None:
    return next((c["comment"] for c in cat["comments"] if c["table"] == table and c["column"] == col), None)


def oid(cat: dict, name: str) -> int | None:
    return next((t["oid"] for t in cat["tables"] if t["name"] == name), None)


def rows_by_key(snap: dict, table: str, key: str) -> dict[str, dict]:
    return {r[key]: r for r in snap["data"].get(table, {"rows": []})["rows"]}


def preservation(before: dict, after: dict) -> dict:
    """Every pre-existing dsp_jobs column of every row must be unchanged."""
    b, a = rows_by_key(before, "dsp_jobs", "job_id"), rows_by_key(after, "dsp_jobs", "job_id")
    pre_cols = [c["column"] for c in before["catalog"]["columns"] if c["table"] == "dsp_jobs"]
    proj = lambda r: canon({k: r.get(k) for k in pre_cols})  # noqa: E731
    return {
        "rows_before": len(b), "rows_after": len(a),
        "lost": sorted(k for k in b if k not in a),
        "added": sorted(k for k in a if k not in b),
        "modified_preexisting_columns": sorted(k for k in b if k in a and proj(b[k]) != proj(a[k])),
        "preexisting_projection_sha256_before": sha(canon(sorted(proj(r) for r in b.values())).encode()),
        "preexisting_projection_sha256_after": sha(canon(sorted(proj(r) for r in a.values())).encode()),
    }


def chk(aid: str, desc: str, expected: Any, observed: Any) -> dict:
    return {"id": aid, "description": desc, "expected": expected, "observed": observed,
            "ok": canon(expected) == canon(observed)}


def sqlstates(stderr: str) -> list[str]:
    return re.findall(r"ERROR:\s+([0-9A-Z]{5}):", stderr)


# --------------------------------------------------------------------- execution
class Runner:
    def __init__(self, inp: Input, root: Path, run_id: str) -> None:
        self.inp, self.root, self.run_id = inp, root, run_id
        self.counter = 0

    def new_db(self, tag: str) -> str:
        self.counter += 1
        db = f"p12e_{self.run_id}_{self.counter:03d}_{tag}".lower()[:63]
        p = run(["docker", "exec", CONTAINER, "createdb", "-U", "postgres", "-T", "template0", db])
        if p.returncode != 0:
            raise RuntimeError(f"createdb {db}: {p.stderr}")
        return db

    def setup(self, db: str, files: list[str], out: Path) -> None:
        log = []
        for f in files:
            p = psql_file(db, f)
            log.append(f"== {f} exit={p.returncode}\n{p.stdout}{p.stderr}")
            if p.returncode != 0:
                write(out / "setup.log", "\n".join(log))
                raise RuntimeError(f"setup {f} failed: {p.stderr}")
        write(out / "setup.log", "\n".join(log))

    def apply(self, db: str, mode: str, out: Path, tag: str, pgoptions: str | None = None) -> dict:
        cmd = self.inp.cmd(db, mode, pgoptions)
        start = utc()
        p = run(cmd, self.inp.data)
        write(out / f"{tag}.stdout.log", p.stdout)
        write(out / f"{tag}.stderr.log", p.stderr)
        write(out / f"{tag}.exit_code.txt", f"{p.returncode}\n")
        return {"command": " ".join(cmd) + (" < input" if self.inp.data else ""), "utc_start": start,
                "utc_end": utc(), "exit_code": p.returncode, "sqlstates": sqlstates(p.stderr),
                "error_lines": [ln for ln in p.stderr.splitlines() if "ERROR:" in ln]}

    def save_snaps(self, out: Path, snaps: dict[str, dict]) -> None:
        for tag, s in snaps.items():
            write_json(out / f"catalog_{tag}.json", s["catalog"])
            write_json(out / f"data_{tag}.json", s["data"])
            write(out / f"schema_{tag}.sql", s["schema"])

    def finish(self, out: Path, result: dict) -> dict:
        write_json(out / "assertions.json", result)
        sums = [f"{sha(p.read_bytes())}  {p.relative_to(out).as_posix()}"
                for p in sorted(out.rglob("*")) if p.is_file() and p.name != "SHA256SUMS"]
        write(out / "SHA256SUMS", "\n".join(sums) + "\n")
        return result

    # ---- standard cases: run twice, expect clean success both times -------
    def case(self, cid: str, mode: str) -> dict:
        spec = CASES[cid]
        out = self.root / "cases" / f"{cid}_{mode}"
        db = self.new_db(f"{cid}_{mode}")
        error, a = None, []
        runs: dict[str, dict] = {}
        snaps: dict[str, dict] = {}
        try:
            self.setup(db, spec["setup"], out)
            snaps["before"] = snapshot(db)
            runs["run1"] = self.apply(db, mode, out, "run1")
            snaps["run1"] = snapshot(db)
            runs["run2"] = self.apply(db, mode, out, "run2")
            snaps["run2"] = snapshot(db)
            b, r1, r2 = snaps["before"], snaps["run1"], snaps["run2"]
            meta, lease, idx = spec["expect"]
            pres = preservation(b, r2)
            added_meta = coldef(b["catalog"], "dsp_jobs", "meta") is None
            added_lease = coldef(b["catalog"], "dsp_jobs", "lease_expires_at") is None
            a = [
                chk(f"{cid}-1", "run1 / run2 exit codes", [0, 0], [runs["run1"]["exit_code"], runs["run2"]["exit_code"]]),
                chk(f"{cid}-2", "no SQL errors in either run", [[], []], [runs["run1"]["sqlstates"], runs["run2"]["sqlstates"]]),
                chk(f"{cid}-3", "meta column definition [type, nullable, default]", meta, coldef(r2["catalog"], "dsp_jobs", "meta")),
                chk(f"{cid}-4", "lease_expires_at column definition", lease, coldef(r2["catalog"], "dsp_jobs", "lease_expires_at")),
                chk(f"{cid}-5", "lease index definition", idx, index_def(r2["catalog"], "dsp_jobs_lease_expires_at_idx")),
                chk(f"{cid}-6", "column comments set by Part 1", [META_COMMENT, LEASE_COMMENT],
                    [comment(r2["catalog"], "dsp_jobs", "meta"), comment(r2["catalog"], "dsp_jobs", "lease_expires_at")]),
                chk(f"{cid}-7", "rows before == after; none lost or added", [pres["rows_before"], [], []],
                    [pres["rows_after"], pres["lost"], pres["added"]]),
                chk(f"{cid}-8", "no pre-existing column value changed in any row", [], pres["modified_preexisting_columns"]),
                chk(f"{cid}-9", "pre-existing projection hash unchanged", pres["preexisting_projection_sha256_before"],
                    pres["preexisting_projection_sha256_after"]),
                chk(f"{cid}-10", "dsp_jobs OID unchanged (no table rewrite into a new relation)",
                    oid(b["catalog"], "dsp_jobs"), oid(r2["catalog"], "dsp_jobs")),
                chk(f"{cid}-11", "second run changes nothing (full catalog incl. OIDs and all data)", True,
                    canon(r1["catalog"]) == canon(r2["catalog"]) and canon(r1["data"]) == canon(r2["data"])),
                chk(f"{cid}-12", "constraints unchanged by Part 1", canon([c for c in b["catalog"]["constraints"]]),
                    canon([c for c in r2["catalog"]["constraints"]])),
                chk(f"{cid}-13", "tables in public unchanged (no table created or removed)",
                    sorted(t["name"] for t in b["catalog"]["tables"]), sorted(t["name"] for t in r2["catalog"]["tables"])),
            ]
            if added_meta and meta == META_OK:
                a.append(chk(f"{cid}-14", "added meta is '{}' for every pre-existing row", True,
                             all(r.get("meta") == {} for r in rows_by_key(r2, "dsp_jobs", "job_id").values())))
            if added_lease and lease == LEASE_OK:
                a.append(chk(f"{cid}-15", "added lease_expires_at is NULL for every pre-existing row", True,
                             all(r.get("lease_expires_at") is None for r in rows_by_key(r2, "dsp_jobs", "job_id").values())))
            if spec.get("sessions") == "absent":
                a.append(chk(f"{cid}-16", "no sessions table before or after", [False, False],
                             ["sessions" in b["data"], "sessions" in r2["data"]]))
            if spec.get("sessions") == "unchanged":
                a.append(chk(f"{cid}-17", "sessions OID unchanged", oid(b["catalog"], "sessions"), oid(r2["catalog"], "sessions")))
                a.append(chk(f"{cid}-18", "sessions rows and data hash unchanged",
                             [b["data"]["sessions"]["count"], b["data"]["sessions"]["sha256"]],
                             [r2["data"].get("sessions", {}).get("count"), r2["data"].get("sessions", {}).get("sha256")]))
                a.append(chk(f"{cid}-19", "sessions columns/constraints/indexes/comments unchanged", True,
                             all(canon([x for x in b["catalog"][k] if x.get("table") == "sessions"])
                                 == canon([x for x in r2["catalog"][k] if x.get("table") == "sessions"])
                                 for k in ("columns", "constraints", "indexes", "comments", "policies"))))
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        self.save_snaps(out, snaps)
        verdict = "INCOMPLETE" if error or not a else ("PASS" if all(x["ok"] for x in a) else "FAIL")
        return self.finish(out, {"case": cid, "mode": mode, "title": spec["title"], "database": db,
                                 "input": self.inp.spec, "input_sha256": self.inp.sha256, "setup": spec["setup"],
                                 "runs": runs, "assertions": a, "verdict": verdict, "error": error})

    # ---- I: failure injected at step k in run1, clean run2 ---------------
    @staticmethod
    def applied_steps(cat: dict) -> list[int]:
        s = []
        if coldef(cat, "dsp_jobs", "meta") is not None:
            s.append(1)
        if coldef(cat, "dsp_jobs", "lease_expires_at") is not None:
            s.append(2)
        if comment(cat, "dsp_jobs", "meta") == META_COMMENT:
            s.append(3)
        if comment(cat, "dsp_jobs", "lease_expires_at") == LEASE_COMMENT:
            s.append(4)
        if index_def(cat, "dsp_jobs_lease_expires_at_idx") is not None:
            s.append(5)
        return s

    @staticmethod
    def expected_after_injection(k: int, mode: str) -> tuple[list[int], int]:
        if mode == "single":
            return [], 3
        if mode == "stop":
            return list(range(1, k)), 3
        done: set[int] = set()
        for s in range(1, 6):
            if s != k and STEP_DEPS[s] <= done:
                done.add(s)
        return sorted(done), 0

    def injection(self, k: int, mode: str) -> dict:
        out = self.root / "injection" / f"I_s{k}_{mode}"
        db = self.new_db(f"i{k}_{mode}")
        error, a, runs, snaps = None, [], {}, {}
        try:
            self.setup(db, INJECT_SETUP, out)
            snaps["before"] = snapshot(db)
            runs["run1_injected"] = self.apply(db, mode, out, "run1_injected", pgoptions=f"-c p12e.fail_step=s{k}")
            snaps["run1"] = snapshot(db)
            runs["run2_clean"] = self.apply(db, mode, out, "run2_clean")
            snaps["run2"] = snapshot(db)
            exp_steps, exp_exit = self.expected_after_injection(k, mode)
            r1s = runs["run1_injected"]["sqlstates"]
            pres1, pres2 = preservation(snaps["before"], snaps["run1"]), preservation(snaps["before"], snaps["run2"])
            a = [
                chk(f"I{k}-1", "run1 exit code", exp_exit, runs["run1_injected"]["exit_code"]),
                chk(f"I{k}-2", "run1 raised the injected P0001", True, "P0001" in r1s),
                chk(f"I{k}-3", "steps applied after run1 (1 meta, 2 lease, 3/4 comments, 5 index)",
                    exp_steps, self.applied_steps(snaps["run1"]["catalog"])),
                chk(f"I{k}-4", "single-transaction run1 left the catalog identical (OIDs incl.)" if mode == "single"
                    else "run1 kept every pre-existing value", True,
                    canon(snaps["before"]["catalog"]) == canon(snaps["run1"]["catalog"]) if mode == "single"
                    else pres1["modified_preexisting_columns"] == [] and pres1["lost"] == []),
                chk(f"I{k}-5", "clean run2 exit code and no errors", [0, []],
                    [runs["run2_clean"]["exit_code"], runs["run2_clean"]["sqlstates"]]),
                chk(f"I{k}-6", "run2 completes every step", [1, 2, 3, 4, 5], self.applied_steps(snaps["run2"]["catalog"])),
                chk(f"I{k}-7", "rows and pre-existing values preserved after recovery", [30, [], [], []],
                    [pres2["rows_after"], pres2["lost"], pres2["added"], pres2["modified_preexisting_columns"]]),
                chk(f"I{k}-8", "final definitions", [META_OK, LEASE_OK, INDEX_OK],
                    [coldef(snaps["run2"]["catalog"], "dsp_jobs", "meta"),
                     coldef(snaps["run2"]["catalog"], "dsp_jobs", "lease_expires_at"),
                     index_def(snaps["run2"]["catalog"], "dsp_jobs_lease_expires_at_idx")]),
            ]
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        self.save_snaps(out, snaps)
        verdict = "INCOMPLETE" if error or not a else ("PASS" if all(x["ok"] for x in a) else "FAIL")
        return self.finish(out, {"case": f"I_s{k}", "mode": mode, "database": db, "input": self.inp.spec,
                                 "input_sha256": self.inp.sha256, "runs": runs, "assertions": a,
                                 "verdict": verdict, "error": error})

    # ---- J: two concurrent sessions ---------------------------------------
    def concurrency(self, variant: str, i: int) -> dict:
        out = self.root / "concurrency" / f"J_{variant}_{i}"
        db = self.new_db(f"j{variant}{i}")
        error, a, runs, snaps = None, [], {}, {}
        try:
            self.setup(db, LEGACY + [SQL + "seed_base.sql"], out)
            snaps["before"] = snapshot(db)
            results: dict[str, dict] = {}

            def worker(tag: str) -> None:
                results[tag] = self.apply(db, "stop", out, tag)

            holder = None
            if variant == "barrier":
                holder = threading.Thread(target=lambda: results.__setitem__(
                    "holder", {"exit_code": psql_file(db, SQL + "hold_lock.sql").returncode}))
                holder.start()
                time.sleep(0.7)
            ts = [threading.Thread(target=worker, args=(t,)) for t in ("session_a", "session_b")]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            if holder:
                holder.join()
            runs = results
            snaps["after"] = snapshot(db)
            pres = preservation(snaps["before"], snaps["after"])
            exits = [runs["session_a"]["exit_code"], runs["session_b"]["exit_code"]]
            states = sorted(set(runs["session_a"]["sqlstates"] + runs["session_b"]["sqlstates"]))
            a = [
                chk(f"J-{variant}{i}-1", "final definitions", [META_OK, LEASE_OK, INDEX_OK],
                    [coldef(snaps["after"]["catalog"], "dsp_jobs", "meta"),
                     coldef(snaps["after"]["catalog"], "dsp_jobs", "lease_expires_at"),
                     index_def(snaps["after"]["catalog"], "dsp_jobs_lease_expires_at_idx")]),
                chk(f"J-{variant}{i}-2", "rows and pre-existing values preserved", [30, [], [], []],
                    [pres["rows_after"], pres["lost"], pres["added"], pres["modified_preexisting_columns"]]),
                chk(f"J-{variant}{i}-3", "exactly one lease index", 1,
                    sum(1 for x in snaps["after"]["catalog"]["indexes"] if x["name"] == "dsp_jobs_lease_expires_at_idx")),
            ]
            # Pre-registered: state checks decide PASS/FAIL; a non-zero exit of
            # one session with a correct final state is reported as LIMITATION.
            state_ok = all(x["ok"] for x in a)
            verdict = ("PASS" if state_ok and exits == [0, 0] else
                       "LIMITATION" if state_ok else "FAIL")
            a.append(chk(f"J-{variant}{i}-4", "both sessions exit 0 (clean concurrent exit)", [0, 0], exits))
            runs["_sqlstates_union"] = states
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            verdict = "INCOMPLETE"
        self.save_snaps(out, snaps)
        return self.finish(out, {"case": f"J_{variant}_{i}", "database": db, "input": self.inp.spec,
                                 "input_sha256": self.inp.sha256, "runs": runs, "assertions": a,
                                 "verdict": verdict, "error": error})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--evidence-root", default=str(HERE / "evidence"))
    ap.add_argument("--cases", default=",".join(CASES))
    ap.add_argument("--modes", default=",".join(MODES))
    ap.add_argument("--injection", default="1")
    ap.add_argument("--concurrency", default="5")
    args = ap.parse_args()

    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = Path(args.evidence_root) / f"{run_id}_{args.label}"
    root.mkdir(parents=True, exist_ok=False)
    inp = Input(args.input)

    insp = json.loads(run(["docker", "inspect", CONTAINER]).stdout)[0]
    mounts = {m["Destination"]: m["RW"] for m in insp["Mounts"]}
    ports = insp["HostConfig"]["PortBindings"]
    repo_hashes = {p.name: sha(p.read_bytes()) for p in sorted((REPO / "supabase" / "migrations").glob("*.sql"))}
    in_container = run(["docker", "exec", CONTAINER, "sh", "-c", "cd /migrations && sha256sum *.sql"]).stdout
    container_hashes = {ln.split()[1]: ln.split()[0] for ln in in_container.splitlines() if ln.strip()}
    preflight = {
        "container": CONTAINER, "health": insp["State"].get("Health", {}).get("Status"),
        "migrations_mount_read_only": mounts.get("/migrations") is False,
        "p12e_sql_mount_read_only": mounts.get("/p12e_sql") is False,
        "host_ip_bindings": sorted({b["HostIp"] for v in ports.values() for b in v}),
        "container_migration_hashes_equal_host": container_hashes == repo_hashes,
    }
    write_json(root / "preflight.json", preflight)
    if not (preflight["health"] == "healthy" and preflight["migrations_mount_read_only"]
            and preflight["p12e_sql_mount_read_only"] and preflight["host_ip_bindings"] == ["127.0.0.1"]
            and preflight["container_migration_hashes_equal_host"]):
        write(root / "ABORTED.txt", "pre-flight failed; see preflight.json\n")
        return 2

    git = lambda *a: run(["git", "-C", str(REPO), *a]).stdout.strip()  # noqa: E731
    write(root / "input_under_test.sql", inp.bytes.decode("utf-8"))
    write(root / "ENV.txt", "\n".join([
        f"utc_start: {utc()}", f"label: {args.label}", f"input: {args.input}", f"input_sha256: {inp.sha256}",
        f"repo_branch: {git('rev-parse', '--abbrev-ref', 'HEAD')}", f"repo_head: {git('rev-parse', 'HEAD')}",
        f"container: {CONTAINER} (compose project bm-p12e-m3)",
        f"image: {run(['docker', 'image', 'inspect', '--format', '{{index .RepoDigests 0}}', IMAGE]).stdout.strip()}",
        f"psql: {run(['docker', 'exec', CONTAINER, 'psql', '--version']).stdout.strip()}",
        f"server: {run(['docker', 'exec', CONTAINER, 'psql', '-X', '-At', '-U', 'postgres', '-c', 'select version()']).stdout.strip()}",
        f"default_transaction_isolation: {run(['docker', 'exec', CONTAINER, 'psql', '-X', '-At', '-U', 'postgres', '-c', 'show default_transaction_isolation']).stdout.strip()}",
        "migration_sha256 (host == container):", *[f"  {h}  {n}" for n, h in repo_hashes.items()],
    ]) + "\n")

    r = Runner(inp, root, run_id[2:8] + run_id[9:15])
    results = []
    modes = [m for m in args.modes.split(",") if m]
    for cid in [c for c in args.cases.split(",") if c]:
        for mode in modes:
            results.append(r.case(cid, mode))
    if args.injection == "1":
        for k in range(1, 6):
            for mode in modes:
                results.append(r.injection(k, mode))
    for i in range(1, int(args.concurrency) + 1):
        for variant in ("natural", "barrier"):
            results.append(r.concurrency(variant, i))

    summary = {
        "label": args.label, "input": args.input, "input_sha256": inp.sha256, "utc_end": utc(),
        "migrations_unchanged_during_run": repo_hashes == {p.name: sha(p.read_bytes()) for p in
                                                           sorted((REPO / "supabase" / "migrations").glob("*.sql"))},
        "counts": {v: sum(1 for x in results if x["verdict"] == v) for v in sorted({x["verdict"] for x in results})},
        "results": [{"case": x["case"], "mode": x.get("mode"), "verdict": x["verdict"], "error": x["error"],
                     "failed": [y["id"] for y in x["assertions"] if not y["ok"]],
                     "exit_codes": {k: v.get("exit_code") for k, v in x["runs"].items() if isinstance(v, dict)},
                     "sqlstates": sorted({s for v in x["runs"].values() if isinstance(v, dict)
                                          for s in v.get("sqlstates", [])})}
                    for x in results],
    }
    write_json(root / "summary.json", summary)
    sums = [f"{sha(p.read_bytes())}  {p.relative_to(root).as_posix()}"
            for p in sorted(root.rglob("*")) if p.is_file() and p.name != "SHA256SUMS"]
    write(root / "SHA256SUMS", "\n".join(sums) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))
    for x in summary["results"]:
        print(f"{x['case']:12} {str(x['mode']):9} {x['verdict']:11} failed={x['failed']} exits={x['exit_codes']} sqlstates={x['sqlstates']}")
    print(f"evidence: {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
