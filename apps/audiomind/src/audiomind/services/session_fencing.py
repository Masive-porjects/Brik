"""Session-level fencing for master and mix publication (Bloque 2b T2b).

A render takes seconds to minutes and runs off the request (a DSP thread, a
background job). Meanwhile the session can move on: the user resets it, asks
for another master, or the janitor deletes it. Without a fence, the late
render still writes its pointers (``mastered_path``, ``master_r2_key``, a
preset entry, the mix) over the newer state.

Every session gets two counters, in memory only (jobs are in-process, so a
restart kills them together with this state):

* ``epoch`` -- bumped by :func:`invalidate` (``POST /session/{id}/reset``).
  :func:`forget` (session deleted or pruned) drops the state; a later lookup
  starts from a fresh epoch drawn from a process-wide counter, so a token
  taken before the delete never matches again.
* ``generation`` -- bumped by :func:`acquire`, once per request that will set
  the ACTIVE master pointer (sync ``/process``, a preset render or switch-back,
  the pre-render playback route, an album track).

A :class:`FenceToken` captures ``session_id``, ``owner_id``, ``epoch`` and
``generation``. Publishers check it right before stamping, with no ``await``
between the check and the stamp, inside :func:`hold`:

* the ACTIVE pointer (``mastered_path``, ``master_r2_key`` and the session
  status that goes with them) needs the same session, the same owner, and a
  current epoch AND generation: only the newest master request publishes;
* an ENTRY (a preset cache entry, the mix, the agent's treatment) needs the
  same session, the same owner and a current epoch: a newer master request
  does not invalidate a finished preset render, a reset or delete does;
* the PRE-RENDER cache (``_prerender_cache``: factory presets rendered from
  the original) needs the same session and owner, and no delete since the
  token: a reset keeps the original, so it does not fence the cache off.

:func:`snapshot` captures the current values without bumping the generation,
for background jobs (mix, agent) that a newer master request must not stop.

A rejected publisher publishes nothing. Any key it already uploaded is the
caller's to record in ``r2_ledger`` as superseded (reason ``stale_fence``).
"""

from __future__ import annotations

import itertools
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

#: Reentrant: :func:`hold` keeps it while the ``may_publish_*`` checks take it.
_lock = threading.RLock()

#: Process-wide source of epochs, so a session that is forgotten and looked
#: up again never reuses an epoch an old token captured.
_epochs = itertools.count(1)


@dataclass
class _FenceState:
    epoch: int
    generation: int = 0
    #: The epoch the state was created with. It never changes, so it tells
    #: one lifetime of a session id from the next (a delete, then a lookup).
    born: int = 0


_states: dict[str, _FenceState] = {}


@dataclass(frozen=True)
class FenceToken:
    """What a publisher captured when it started."""

    session_id: str
    owner_id: str | None
    epoch: int
    generation: int
    born: int = 0


@dataclass(frozen=True)
class FenceVerdict:
    """What a token may publish right now (see :func:`hold`)."""

    active: bool
    entry: bool
    cache: bool = True


def _state_for(session_id: str) -> _FenceState:
    """The state of ``session_id``, created on first use. Caller holds the lock."""
    state = _states.get(session_id)
    if state is None:
        epoch = next(_epochs)
        state = _FenceState(epoch=epoch, born=epoch)
        _states[session_id] = state
    return state


def _token(session: Any, state: _FenceState) -> FenceToken:
    return FenceToken(
        session_id=str(session.session_id),
        owner_id=getattr(session, "owner_id", None),
        epoch=state.epoch,
        generation=state.generation,
        born=state.born,
    )


def acquire(session: Any) -> FenceToken:
    """Bump the active generation and return the token that now owns it."""
    with _lock:
        state = _state_for(str(session.session_id))
        state.generation += 1
        return _token(session, state)


def snapshot(session: Any) -> FenceToken:
    """Capture the current fence without taking the active generation."""
    with _lock:
        return _token(session, _state_for(str(session.session_id)))


def entry_only(session: Any) -> FenceToken:
    """A token that may publish ENTRIES only, never the active master.

    For background renders that fill a preset entry while the user listens to
    another master (the preview warm-up): a reset or delete fences it off like
    any entry publisher, and its generation (-1) never matches the live one,
    so it can never move ``mastered_path`` or ``master_r2_key``.
    """
    with _lock:
        state = _state_for(str(session.session_id))
        return FenceToken(
            session_id=str(session.session_id),
            owner_id=getattr(session, "owner_id", None),
            epoch=state.epoch,
            generation=-1,
            born=state.born,
        )


def invalidate(session_id: str) -> None:
    """Fence off every token of ``session_id`` taken so far (a reset)."""
    with _lock:
        _state_for(session_id).epoch = next(_epochs)


def forget(session_id: str) -> None:
    """Drop the state of a deleted session; its old tokens never match again."""
    with _lock:
        _states.pop(session_id, None)


def _same_session(token: FenceToken, session: Any) -> _FenceState | None:
    """The live state when ``session`` is the token's session and owner."""
    if session is None or str(getattr(session, "session_id", "")) != token.session_id:
        return None
    if getattr(session, "owner_id", None) != token.owner_id:
        return None
    return _states.get(token.session_id)


def may_publish_entry(token: FenceToken, session: Any) -> bool:
    """Same session and owner, and no reset or delete since the token."""
    with _lock:
        state = _same_session(token, session)
        return state is not None and state.epoch == token.epoch


def may_publish_active(token: FenceToken, session: Any) -> bool:
    """:func:`may_publish_entry` and no newer active-master request either."""
    with _lock:
        state = _same_session(token, session)
        return (
            state is not None
            and state.epoch == token.epoch
            and state.generation == token.generation
        )


def may_publish_cache(token: FenceToken, session: Any) -> bool:
    """Same session and owner, and no delete since the token (a reset is fine)."""
    with _lock:
        state = _same_session(token, session)
        return state is not None and state.born == token.born


@contextmanager
def hold(token: FenceToken | None, session: Any) -> Iterator[FenceVerdict]:
    """Check ``token`` and keep the fence closed while the caller stamps.

    The lock is held for the whole ``with`` body, so :func:`acquire`,
    :func:`invalidate` and :func:`forget` cannot slip between the check and
    the stamp, whether the publisher is a DSP thread or the event loop. The
    body must therefore be short and must never ``await``.

    ``token=None`` is the unfenced legacy caller (direct helper calls in
    tests): everything is allowed, exactly as before fencing existed.
    """
    with _lock:
        if token is None:
            yield FenceVerdict(active=True, entry=True, cache=True)
            return
        yield FenceVerdict(
            active=may_publish_active(token, session),
            entry=may_publish_entry(token, session),
            cache=may_publish_cache(token, session),
        )


def clear() -> None:
    """Forget every session (tests)."""
    with _lock:
        _states.clear()
