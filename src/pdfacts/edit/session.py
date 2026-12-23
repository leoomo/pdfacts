"""The edit session (docs/architecture.md, rules 3 and 4; M5b).

A change is expressed as an operation; an edit session collects operations
and applies them in one step, reopening the result and checking every
operation against its expected outcome. recover() and decrypt() stay as
they are (M5a): each is one operation applied alone, and what they do is
expressible here beside them.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from pdfacts.core.decryption import _check_encrypted, _decrypted_checked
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
    """Operations on one file, applied in one write when apply() is called.

    The input is classified as open() classifies it, with its errors and
    its limits, when apply() is called. The operations are applied in the
    order they were given; each is checked against its expected outcome
    before the written file is returned, and a file that failed a check is
    never returned. The session shares the functions of the operations it
    names: `Rewrite` alone, and an empty session, is recover()'s write and
    its checks; a `Decrypt` on an intact input is decrypt()'s write and its
    whole check; a `Decrypt` with a `Rewrite` beside it on a damaged input
    rebuilds as recover() does, refuses the rebuilt file that is not
    encrypted, and then decrypts what was rebuilt, checked as decrypt()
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

        The errors are the operations' own, in their order: for `Rewrite`
        RecoveryFailedError, for `Decrypt` NotEncryptedError (from pdfacts)
        and DecryptionFailedError; a password that does not open a damaged
        encrypted input is PasswordRequiredError, as for `Rewrite` alone;
        EngineError when an engine fails otherwise. LimitExceededError for
        max_bytes on the input and max_pages and max_objects on the result,
        and for deadline_seconds, which counts from the start of apply() and
        is checked after the last check and the closing of the result, as
        the shared functions check it on the way. An empty session writes
        the file anew as it is, checked as `Rewrite` checks it.
        """
        operations = tuple(self._operations) or (Rewrite(),)
        started = _clock()
        limits = classified(self._data, self._password, limits)
        deadline = _deadline(limits.deadline_seconds, started, _clock)
        decrypting = any(isinstance(operation, Decrypt) for operation in operations)
        rewriting = any(isinstance(operation, Rewrite) for operation in operations)
        if decrypting:
            damaged = self._check_decrypt_input(rewriting)
        else:
            # `Rewrite` alone is recover()'s write and its checks.
            rewritten = _recovered(self._data, self._password, limits, deadline)
            return Edited(
                data=rewritten.data,
                page_count=rewritten.page_count,
                warnings=rewritten.warnings,
            )
        if damaged is not None:
            # A damaged input is rebuilt first, by recover()'s write and its
            # checks; a rebuilt file that is not encrypted is refused before
            # the decryption writes anything. What was rebuilt opens, so
            # decrypt()'s write and its whole check apply to it: this
            # sequence, not a write of its own, is what the session adds.
            rebuilt = _recovered(self._data, self._password, limits, deadline)
            source_data, source_password = rebuilt.data, self._password
        else:
            source_data, source_password = self._data, self._password
        with _decrypted_checked(source_data, source_password, limits, deadline) as (
            written,
            source,
        ):
            found = (written.data, source.page_count, written.warnings)
        deadline()
        return Edited(data=found[0], page_count=found[1], warnings=found[2])

    def _check_decrypt_input(self, rewriting: bool) -> DamagedFileError | None:
        """The Decrypt operation's reading of its input: a password that does
        not open it and a file that is not encrypted are refused before
        anything is written. A damaged input is refused too — unless a
        Rewrite stands beside the Decrypt, which is there to rebuild it; the
        DamagedFileError is returned then, and the damaged path takes its
        shape."""
        try:
            source = open(self._data, password=self._password)
        except DamagedFileError as error:
            if rewriting:
                return error
            raise
        with source:
            _check_encrypted(source)
        return None


@dataclass(frozen=True, slots=True)
class Rewrite:
    """QPDF rebuilds the file and writes it anew (recover()'s operation)."""


@dataclass(frozen=True, slots=True)
class Decrypt:
    """QPDF writes the file anew without its encryption (decrypt()'s operation)."""
