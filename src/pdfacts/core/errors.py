"""The errors that pdfacts raises.

An error about the input, a limit, a password, the state of a document, or an
engine that fails while it reads is a PdfactsError; a wrong argument raises
TypeError or ValueError, and a page index outside the document IndexError
(docs/conventions.md, "Errors"). The attributes of an error are given as
keywords and are available under the same names; the message is built from
them. MemoryError is never caught and never wrapped.
"""

from __future__ import annotations

from typing import Any

from pdfacts.core.capabilities import Capability
from pdfacts.core.values import Unknown

# PDFium accepts up to 1024 bytes before "%PDF-", and refuses 1025 (measured);
# the header is looked for in the first 1024 + len(b"%PDF-") bytes.
HEADER_SEARCH_BYTES = 1029


def _with_detail(text: str, detail: str) -> str:
    if not isinstance(detail, str):
        raise TypeError(f"detail must be a string, not {type(detail).__name__}")
    return f"{text}: {detail}" if detail else text


def _rebuild(cls: type[PdfactsError], args: tuple[Any, ...]) -> PdfactsError:
    error = cls.__new__(cls)
    Exception.__init__(error, *args)
    return error


class PdfactsError(Exception):
    """Base class of the errors pdfacts raises about a file, a limit, a
    password, a document's state or an engine; not of an argument's."""

    def __init__(self, message: str, **fields: object) -> None:
        super().__init__(message)
        for name, value in fields.items():
            setattr(self, name, value)

    def __reduce__(self) -> tuple[Any, ...]:
        # The attributes are keyword-only, which the default pickling cannot
        # pass back to __init__. The arguments of the exception are passed as
        # they are, and every attribute, including notes added with
        # add_note(), travels as state.
        return (_rebuild, (type(self), self.args), dict(vars(self)))


class InputError(PdfactsError):
    """The bytes are not a PDF file that can be read as it is."""


class EmptyInputError(InputError):
    """The input has no byte."""

    def __init__(self) -> None:
        super().__init__("the input is empty: 0 bytes")


class NotPdfError(InputError):
    """The input has no `%PDF-` header where both engines look for one."""

    def __init__(self) -> None:
        super().__init__(
            f"not a PDF file: no %PDF- header in the first {HEADER_SEARCH_BYTES} bytes"
        )


class DamagedFileError(InputError):
    """The file has a PDF header and cannot be read as it is written.

    `recover()` can rebuild many such files.

    - `detail`: What failed, for people.
    """

    detail: str

    def __init__(self, *, detail: str) -> None:
        super().__init__(
            _with_detail("the file has a PDF header but cannot be read", detail), detail=detail
        )


class PasswordRequiredError(PdfactsError):
    """The file is encrypted, and the password is missing or wrong.

    - `password_was_given`: Whether there was one, which then is wrong.
    """

    password_was_given: bool

    def __init__(self, *, password_was_given: bool) -> None:
        message = "the password given is wrong" if password_was_given else "a password is needed"
        super().__init__(message, password_was_given=password_was_given)


class LimitError(PdfactsError):
    """A limit set by the caller was exceeded or could not be checked.

    - `limit`: The name of the field of `Limits`.
    - `allowed`: The value the caller gave it.
    """

    limit: str
    allowed: int | float

    def __init__(self, message: str, *, limit: str, allowed: int | float, **fields: object) -> None:
        super().__init__(message, limit=limit, allowed=allowed, **fields)


class LimitExceededError(LimitError):
    """A limit set by the caller was exceeded.

    - `found`: What was found when it was, which can be less than the whole.
      For `max_content_bytes_per_page` it is always `allowed` plus one, because
      the pre-load walk stops at the first stream that passes what is left of
      the limit and does not measure the bytes after it. When both
      `max_forms_per_page` and `max_content_bytes_per_page` are checked in one
      pre-load walk and `max_forms_per_page` passes first, `found` is the form
      count at the stream where the walk stopped.
    """

    found: int | float

    def __init__(self, *, limit: str, allowed: int | float, found: int | float) -> None:
        super().__init__(
            f"limit {limit} exceeded: {found} found, {allowed} allowed",
            limit=limit,
            allowed=allowed,
            found=found,
        )


class LimitUncheckedError(LimitError):
    """A limit was set and could not be checked; it does not count as passed.

    - `reason`: The `Unknown` that stands for the value to check.
    """

    reason: Unknown

    def __init__(self, *, limit: str, allowed: int | float, reason: Unknown) -> None:
        if not isinstance(reason, Unknown):
            raise TypeError(f"reason must be an Unknown, not {type(reason).__name__}")
        super().__init__(
            f"limit {limit} ({allowed} allowed) could not be checked: "
            + _with_detail(f"the value is unknown ({reason.reason})", reason.detail),
            limit=limit,
            allowed=allowed,
            reason=reason,
        )


class RecoveryFailedError(PdfactsError):
    """`recover()` could not rebuild the file, or the result failed a check.

    - `detail`: What failed, for people.
    """

    detail: str

    def __init__(self, *, detail: str) -> None:
        super().__init__(_with_detail("the file could not be recovered", detail), detail=detail)


class NotEncryptedError(PdfactsError):
    """`decrypt()` was given a file without encryption."""

    def __init__(self) -> None:
        super().__init__("the file is not encrypted: there is nothing to decrypt")


class DecryptionFailedError(PdfactsError):
    """`decrypt()` could not write the file, or the result failed a check.

    - `detail`: What failed, for people.
    """

    detail: str

    def __init__(self, *, detail: str) -> None:
        super().__init__(_with_detail("the file could not be decrypted", detail), detail=detail)


class FillFailedError(PdfactsError):
    """The session cannot safely fill the requested fields or verify its result.

    - `detail`: What prevented the fill, for people.
    """

    detail: str

    def __init__(self, *, detail: str) -> None:
        super().__init__(_with_detail("the form could not be filled", detail), detail=detail)


class PageEditFailedError(PdfactsError):
    """The session cannot edit pages or verify the written file.

    - `detail`: What prevented the page edit, for people.
    """

    detail: str

    def __init__(self, *, detail: str) -> None:
        super().__init__(_with_detail("pages could not be edited", detail), detail=detail)


class OverlayFailedError(PdfactsError):
    """The session cannot place content or verify the written pages.

    - `detail`: What prevented the placement, for people.
    """

    detail: str

    def __init__(self, *, detail: str) -> None:
        super().__init__(_with_detail("content could not be placed", detail), detail=detail)


class FlattenFailedError(PdfactsError):
    """The session cannot flatten a whole form or verify the resulting copy.

    - `detail`: What prevented flattening, for people.
    """

    detail: str

    def __init__(self, *, detail: str) -> None:
        super().__init__(_with_detail("the form could not be flattened", detail), detail=detail)


class UnsupportedError(PdfactsError):
    """This version of pdfacts does not have the capability.

    - `capability`: Which `Capability`.
    """

    capability: Capability

    def __init__(self, *, capability: Capability | str) -> None:
        # Capability(...) accepts a member or its value and rejects anything else.
        member = Capability(capability)
        super().__init__(f"this version of pdfacts does not support {member}", capability=member)


class ClosedError(PdfactsError):
    """A document, or something of it, was used after `close()`."""

    def __init__(self) -> None:
        super().__init__("the document or page was used after it was closed")


class ConfigurationError(PdfactsError):
    """The runtime was configured, after its start, with another font policy
    than the active one."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class EngineError(PdfactsError):
    """An engine failed in a way that none of the other errors describes."""

    engine: str
    detail: str

    def __init__(self, *, engine: str, detail: str) -> None:
        super().__init__(_with_detail(f"{engine} failed", detail), engine=engine, detail=detail)
