"""Render to a unique temporary file, publish it with an atomic rename.

Bloque 3A T3 (spec S3, review #4 findings R4-2 and R4-4). Several renders of
one session can share a destination: every sync ``/process`` writes
``{sid}_mastered.wav``, every mix ``{sid}_mix.wav``, and the pre-built and
pre-render shortcuts copy into the same master file. With more than one DSP
slot, a stale render that already held a slot used to write that file AFTER
a newer request had published it, so the session pointed at the newer master
while the bytes on disk were the older ones.

A :class:`RenderTarget` splits the write from the publication:

* the DSP (or the copy) writes ONLY :attr:`RenderTarget.temp`, a unique
  ``<stem>.<hex>.part<suffix>`` next to the destination (same directory, so
  the rename stays on one volume; same suffix, so codecs keep working);
* the publisher calls :meth:`RenderTarget.promote` inside
  ``session_fencing.hold(...)``, in the same block that stamps the pointers,
  and only when its verdict lets it publish;
* :meth:`RenderTarget.discard` removes whatever was not promoted (a rejected
  or failed render), best effort.

``os.replace`` is atomic on one volume: a reader sees the old bytes or the new
ones, never a half-written file.
"""

from __future__ import annotations

import logging
import os
import uuid
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _same_file(left: str | Path, right: Path) -> bool:
    try:
        return Path(left).resolve() == right.resolve()
    except OSError:  # pragma: no cover - resolve() of a malformed path
        return False


@dataclass(frozen=True)
class RenderTarget:
    """Where one render writes (``temp``) and where it is published (``final``)."""

    final: Path
    temp: Path

    @classmethod
    def for_final(cls, final: str | Path) -> RenderTarget:
        """A fresh, unique temporary sibling of ``final``."""
        destination = Path(final).resolve()
        temp = destination.with_name(
            f"{destination.stem}.{uuid.uuid4().hex}.part{destination.suffix}"
        )
        return cls(final=destination, temp=temp)

    def elsewhere(self) -> RenderTarget:
        """The same temp file, published under a unique final name instead.

        For a render that may publish its own entry but must not replace
        :attr:`final` because that file is someone else's current master.
        """
        unique = self.final.with_name(
            f"{self.final.stem}.{uuid.uuid4().hex}{self.final.suffix}"
        )
        return RenderTarget(final=unique, temp=self.temp)

    def discard_after(self, future: Future[Any]) -> None:
        """Remove the temp file once ``future`` (the render) has finished.

        For a caller that leaves (an error, a cancelled request) while the
        render still runs: discarding right away would race the write.
        """
        future.add_done_callback(lambda _done: self.discard())

    def published_path(self, rendered: str | Path | None) -> Path:
        """The path to publish for a render that reported ``rendered``.

        The engine writes where it is told, so ``rendered`` is the temp file
        and the publication names :attr:`final`. An engine that reports a file
        of its own choosing is published as reported: there is nothing of
        ours to rename.
        """
        if rendered is None or _same_file(rendered, self.temp):
            return self.final
        return Path(rendered)

    def relocated(self, payload: Any) -> Any:
        """A copy of ``payload`` with every mention of the temp file renamed.

        Engine results name the file they wrote (the mix reports it twice:
        ``mix_path`` and ``versions["principal"]["path"]``); once promoted,
        that file lives at :attr:`final`. Only exact matches change.
        """
        if isinstance(payload, dict):
            return {key: self.relocated(value) for key, value in payload.items()}
        if isinstance(payload, list):
            return [self.relocated(value) for value in payload]
        if isinstance(payload, str) and payload == str(self.temp):
            return str(self.final)
        return payload

    def promote(self) -> None:
        """Rename the finished temp file over :attr:`final`.

        Call it under the fence, in the block that stamps the pointers. A
        temp file that was never written (an engine that wrote elsewhere) is
        left alone. Never awaits.
        """
        if self.temp.exists():
            os.replace(self.temp, self.final)

    def discard(self) -> None:
        """Remove the temp file if it is still there. Never raises."""
        try:
            self.temp.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Could not remove the unpublished render %s: %s", self.temp.name, exc)
