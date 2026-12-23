"""The edit session (docs/architecture.md, rules 3 and 4; M5b).

A change is expressed as an operation; an edit session collects operations
and applies them in one step, reopening the result and checking every
operation against its expected outcome. recover() and decrypt() stay as
they are (M5a): each is one operation applied alone, and what they do is
expressible here beside them.
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from pdfacts.core.decryption import _decrypted
from pdfacts.core.document import _deadline, classified, open
from pdfacts.core.errors import DamagedFileError
from pdfacts.core.limits import Limits
from pdfacts.core.recovery import _recovered

__all__ = ["Decrypt", "EditSession", "Edited", "Rewrite"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Edited:
    """A file written by the edit session, checked against its operations."""

    # The written file.
    data: bytes = field(repr=False)
    # Pages in the written file.
    page_count: int
    # What QPDF reported while it read and wrote.
    warnings: tuple[str, ...]


class EditSession:
    """Operations on one file, applied and checked when apply() is called.

    The input is classified as open() classifies it, with its errors and
    its limits, when apply() is called. The operations are applied in the
    order they were given; each is checked against its expected outcome
    before the written file is returned, and a file that failed a check is
    never returned. The session shares the functions of the operations it
    names: `Rewrite` alone, and an empty session, is recover()'s write and
    its checks; a `Decrypt` is decrypt()'s write and its whole check; a
    `Decrypt` with a `Rewrite` beside it on a damaged input rebuilds as
    recover() does and then decrypts what was rebuilt, checked as decrypt()
    checks it.
    """

    def __init__(self, data: bytes, *, password: str | None = None) -> None:
        if not isinstance(data, bytes):
            raise TypeError(f"data must be bytes, not {type(data).__name__}")
        self._data = data
        self._password = password
        self._operations: list[Rewrite | Decrypt] = []

    def add(self, operation: Rewrite | Decrypt) -> EditSession:
        """One more operation, applied after those given before it."""
        if not isinstance(operation, (Rewrite, Decrypt)):
            raise TypeError(
                f"an operation is a Rewrite or a Decrypt, not {type(operation).__name__}"
            )
        self._operations.append(operation)
        return self

    def apply(
        self,
        *,
        limits: Limits | None = None,
        _clock: Callable[[], float] = time.monotonic,
    ) -> Edited:
        """Write the file with every operation applied, and check each.

        The session itself is left as it is: apply() works on a snapshot of
        the operations, and an empty session stays empty.

        The errors are the operations' own, in the order the steps run: for
        `Rewrite` RecoveryFailedError, for `Decrypt` NotEncryptedError (from
        pdfacts) and DecryptionFailedError; a password that does not open a
        damaged encrypted input is PasswordRequiredError, as for `Rewrite`
        alone; EngineError when an engine fails otherwise. LimitExceededError
        for max_bytes on the input and max_pages and max_objects on the
        result, and for deadline_seconds, which counts from the start of
        apply() and is checked after the last check and the closing of the
        result, as the shared functions check it on the way. An empty
        session writes the file anew as it is, checked as `Rewrite` checks it.
        """
        operations = tuple(self._operations) or (Rewrite(),)
        started = _clock()
        limits = classified(self._data, self._password, limits)
        deadline = _deadline(limits.deadline_seconds, started, _clock)
        if not any(isinstance(operation, Decrypt) for operation in operations):
            rewritten = _recovered(self._data, self._password, limits, deadline)
            deadline()
            return Edited(
                data=rewritten.data,
                page_count=rewritten.page_count,
                warnings=rewritten.warnings,
            )
        try:
            decrypted = _decrypted(self._data, self._password, limits, deadline)
        except DamagedFileError:
            if not (
                any(isinstance(operation, Rewrite) for operation in operations)
                and _input_opens(self._data, self._password, limits) is False
            ):
                raise
            rebuilt = _recovered(self._data, self._password, limits, deadline)
            # The rebuilt bytes are not the input: max_bytes holds the input.
            decrypted = _decrypted(
                rebuilt.data,
                self._password,
                dataclasses.replace(limits, max_bytes=None),
                deadline,
            )
        deadline()
        return Edited(data=decrypted.data, page_count=decrypted.page_count, warnings=())


def _input_opens(data: bytes, password: str | None, limits: Limits) -> bool:
    """Whether open() accepts the input itself, as opposed to a page of it:
    DamagedFileError from a page of a file open() accepted is the page's,
    not the input's, and is never rebuilt on the session's own account."""
    try:
        with open(data, password=password, limits=limits):
            return True
    except DamagedFileError:
        return False


@dataclass(frozen=True, slots=True)
class Rewrite:
    """QPDF rebuilds the file and writes it anew (recover()'s operation)."""


@dataclass(frozen=True, slots=True)
class Decrypt:
    """QPDF writes the file anew without its encryption (decrypt()'s operation)."""
