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
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from enum import StrEnum

from pdfacts.backends import pdfium
from pdfacts.core.errors import ConfigurationError


class FontPolicy(StrEnum):
    # Only fonts embedded in the file and the engine's built-in substitutes.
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

# The closes of documents that were dropped without close().
_deferred: list[Callable[[], None]] = []


@contextmanager
def engine() -> Iterator[None]:
    """Hold the engine lock; first run the closes finalizers handed over."""
    with engine_lock:
        while _deferred:
            close = _deferred[0]
            close()
            # Only now: one that was interrupted is run again. A signal handler
            # that used pdfacts meanwhile may have run and removed it.
            with suppress(ValueError):
                _deferred.remove(close)
        yield


def close_later(close: Callable[[], None]) -> None:
    """Have the next holder of engine() run `close`.

    For finalizers. The garbage collector runs them in any thread and at any
    point, so they must not wait for the lock; nor do they take it when it is
    free, for an interrupt that comes just then would leave it taken for ever.
    `close` can be repeated. It raises only an interrupt or a MemoryError,
    which go up from the operation that runs it.
    """
    _deferred.append(close)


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
