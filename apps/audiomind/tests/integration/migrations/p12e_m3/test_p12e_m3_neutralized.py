"""Static guard for the neutralized m3 (20261005180000_repair_job_and_session_schema.sql).

The original file recreated ``public.sessions`` behind a guard that an
executor continuing after errors could bypass (P1.2-C reproduced the data
loss). The neutralized file keeps only the additive ``dsp_jobs`` Part 1. These
tests pin exactly that: no ``sessions`` statement, no destructive statement,
and the five Part 1 statements unchanged.

No database is needed. ``P12E_M3_PATH`` overrides the file under test so the
same checks can be pointed at scratch mutants.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

M3 = Path(
    os.environ.get(
        "P12E_M3_PATH",
        Path(__file__).resolve().parents[6]
        / "supabase"
        / "migrations"
        / "20261005180000_repair_job_and_session_schema.sql",
    )
)

# The five executable statements of the original Part 1 (commit 8f2dbc9),
# whitespace-normalized. Any change to a retained definition fails here.
EXPECTED_STATEMENTS = [
    "alter table public.dsp_jobs add column if not exists meta jsonb not null default '{}'::jsonb",
    "alter table public.dsp_jobs add column if not exists lease_expires_at timestamptz",
    "comment on column public.dsp_jobs.meta is 'Submit-time job input (track_id, preset_id, ...) "
    "kept separate from result so a reader can tell what the job was asked to do from what it produced.'",
    "comment on column public.dsp_jobs.lease_expires_at is 'Worker heartbeat deadline. Null once the job "
    "reaches a terminal status; a reader past this instant treats the job as dead and reclaimable.'",
    "create index if not exists dsp_jobs_lease_expires_at_idx on public.dsp_jobs (lease_expires_at) "
    "where lease_expires_at is not null",
]


def _text() -> str:
    assert M3.exists(), f"missing migration: {M3}"
    return M3.read_text(encoding="utf-8")


def _executable_sql() -> str:
    """The file with every ``--`` comment removed. None of the retained string
    literals contains ``--``, so a line-level strip is exact here."""
    return "\n".join(line.split("--", 1)[0] for line in _text().splitlines())


def _statements() -> list[str]:
    """Split on ``;`` outside single-quoted literals (a retained comment string
    contains a semicolon)."""
    statements, current, quoted = [], [], False
    for char in _executable_sql():
        if char == "'":
            quoted = not quoted
        if char == ";" and not quoted:
            statements.append("".join(current))
            current = []
        else:
            current.append(char)
    statements.append("".join(current))
    return [" ".join(s.split()) for s in statements if s.strip()]


def test_contains_exactly_the_original_part1_statements() -> None:
    assert _statements() == EXPECTED_STATEMENTS


def test_no_executable_statement_mentions_sessions() -> None:
    assert "sessions" not in _executable_sql().lower()


@pytest.mark.parametrize(
    "forbidden",
    [r"\bdrop\b", r"\btruncate\b", r"\bdelete\b", r"\bupdate\b", r"\binsert\b",
     r"\brename\b", r"\bcreate\s+table\b", r"\bdo\s+\$", r"\balter\s+column\b"],
)
def test_no_destructive_or_procedural_statement(forbidden: str) -> None:
    assert re.search(forbidden, _executable_sql(), re.IGNORECASE) is None


def test_every_statement_is_guarded_or_a_comment() -> None:
    for statement in _statements():
        assert statement.startswith("comment on column") or "if not exists" in statement, statement


def test_header_documents_the_neutralization() -> None:
    header = _text().split("-- ── Part 1:", 1)[0]
    assert "NEUTRALIZED MIGRATION" in header
    assert "8f2dbc9" in header
    assert "a66fa91f6d40b9a44287822417e99953c97748a1" in header
    assert "separate, explicitly approved" in " ".join(header.replace("--", " ").split())
