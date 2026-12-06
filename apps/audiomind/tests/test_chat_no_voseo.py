"""Beta copy rule (Bloque 5, R5): the chat speaks neutral Spanish, no voseo."""

from __future__ import annotations

import re
from pathlib import Path

import audiomind

VOSEO = re.compile(
    r"\b(querés|podés|tenés|sabés|hacé|elegí|probá|mirá|fijate|reformulás|subí|cargá|tocá|mové|respondé|movés|respondés)\b",
    re.IGNORECASE,
)
CHAT_SOURCES = ["api/agent.py", "processing/agentic_loop.py", "services/agent_jobs.py"]


def _string_literals(source: str) -> list[str]:
    # Only text the user can read: string literals, not comments.
    return re.findall(r'"(?:[^"\\]|\\.)*"', source)


def test_the_chat_copy_has_no_voseo() -> None:
    root = Path(audiomind.__file__).parent
    offenders = [
        (name, literal)
        for name in CHAT_SOURCES
        for literal in _string_literals((root / name).read_text(encoding="utf-8"))
        if VOSEO.search(literal)
    ]
    assert offenders == []
