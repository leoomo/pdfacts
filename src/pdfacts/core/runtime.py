"""Engine start, font policy and the lock that serializes engine calls.

PDFium is initialized once per process, its font configuration belongs to the
process, and it must not be called from several threads at once
(docs/architecture.md, "Process-wide constraints"). This module holds that
state. It starts no processes and limits neither time nor memory; isolation
between documents is the caller's job.
"""

from __future__ import annotations

import os
import threading
import weakref
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from enum import StrEnum

from pdfacts.backends import pdfium
from pdfacts.core.errors import ConfigurationError


class FontPolicy(StrEnum):
    """Which fonts PDFium may use for a font the file does not embed.

    - `EMBEDDED_ONLY`: Only fonts embedded in the file and the engine's
      built-in substitutes.
    """

    EMBEDDED_ONLY = "embedded-only"


# Every call into an engine, PDFium or QPDF, happens while this is held. The
# backends do not take it; the core does, once per operation, through engine().
# start() takes it directly.
engine_lock = threading.RLock()

# A fork copies the lock as it is: held by another thread, it would stay held in
# the child for ever (#205). So the thread that forks takes it first, which
# waits for the engine call of another thread. A fork from within an engine
# call of the same thread is not made safe by this (docs/architecture.md).
if hasattr(os, "register_at_fork"):
    os.register_at_fork(
        before=engine_lock.acquire,
        after_in_parent=engine_lock.release,
        after_in_child=engine_lock.release,
    )

# The close of every document that is open, by a weak reference to it, and the
# references whose document is gone.
_closes: dict[weakref.ref, Callable[[], None]] = {}
_gone: list[weakref.ref] = []


@contextmanager
def engine() -> Iterator[None]:
    """Hold the engine lock; first close the documents nobody closed."""
    with engine_lock:
        _close_the_gone()
        yield


def close_when_gone(owner: object, close: Callable[[], None]) -> weakref.ref:
    """Have `close` run once `owner` was collected, by the next holder of
    engine(), unless closed() was told of the reference before.

    The garbage collector runs in any thread and at any point, so it cannot
    wait for the lock, and what it calls can be interrupted anywhere. So it
    runs no code of this library: it appends the reference to a list. `close`
    can be repeated. It raises only an interrupt or a MemoryError, which go up
    from the operation that runs it and leave it to be run again.
    """
    reference = weakref.ref(owner, _gone.append)
    _closes[reference] = close
    return reference


def closed(reference: weakref.ref) -> None:
    """The owner was closed: nothing is left to run."""
    _closes.pop(reference, None)


class _Run:
    """One run of _close_the_gone(). It lives as long as the call that holds it."""


_run: weakref.ref[_Run] | None = None


def _close_the_gone() -> None:
    global _run
    # Not again from within a close, as a signal handler might: the engine may
    # still need what the close under way has not yet released. The run is known
    # by a weak reference: where an interrupt strikes just before `_run` is
    # reset, the run is over once its frame is gone.
    if not _gone or (_run is not None and _run() is not None):
        return
    run = _Run()
    try:
        _run = weakref.ref(run)
        while _gone:
            close = _closes.get(_gone[0])
            if close is not None:
                close()
            closed(_gone[0])
            del _gone[0]
    finally:
        _run = None


_requested = FontPolicy.EMBEDDED_ONLY
_active: FontPolicy | None = None


def configure(*, font_policy: FontPolicy | str = FontPolicy.EMBEDDED_ONLY) -> None:
    """Choose the font policy before the runtime starts.

    After the start, asking for the active policy again does nothing, and
    asking for another one raises ConfigurationError.
    """
    global _requested
    policy = FontPolicy(font_policy)
    with engine_lock:
        if _active is not None:
            if policy is not _active:
                raise ConfigurationError(
                    f"the font policy {_active} is active; it cannot change to {policy} "
                    "in this process"
                )
            return
        _requested = policy


def start() -> None:
    """Install the font policy. Idempotent.

    Every operation that reads a document has to call it first, so that a
    caller of the library never has to.
    """
    global _active
    with engine_lock:
        if _active is not None:
            return
        pdfium.install_font_policy(_requested.value)
        _active = _requested


def active_font_policy() -> FontPolicy | None:
    """The installed policy, or None before the start."""
    return _active
