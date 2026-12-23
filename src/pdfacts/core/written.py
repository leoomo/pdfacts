"""What a value written in the file is, as a fact of pdfacts: a rectangle,
a matrix, a flag field.

One place decides, for the annotations reader, the forms reader and the
graphics reader (issue #201): a value of another type than the fact takes
is unknown, `invalid-in-file`, and never an error. A boolean is no number.
Absent stays with the reader: the readers do not agree on what absence
means, and the conventions say it per fact.

The numbers are as QPDF reads them: integers into 64 bits, reals as floats.
"""

from __future__ import annotations

from pdfacts.backends.protocols import Written
from pdfacts.core.geometry import Matrix, Rect
from pdfacts.core.values import Unknown, UnknownReason

_INVALID = UnknownReason.INVALID


def numbers_of(written: Written | None, count: int) -> list[float] | None:
    """`count` numbers as written, as floats; None for anything else, a
    boolean among them included."""
    if written is None or written.kind != "array" or len(written.data) != count:
        return None
    if not all(item.kind in ("integer", "real") for item in written.data):
        return None
    return [float(item.data) for item in written.data]


def rect_of(written: Written | None, *, absent: str | None, detail: str) -> Rect | None | Unknown:
    """The rectangle the file writes, its corners in order; None where
    `written` is None and `absent` is None; unknown with `absent` where it
    is None; unknown with `detail` where the file writes anything but
    exactly four numbers."""
    if written is None:
        return None if absent is None else Unknown(_INVALID, absent)
    numbers = numbers_of(written, 4)
    if numbers is None:
        return Unknown(_INVALID, detail)
    try:
        return Rect(*numbers)
    except ValueError:
        return Unknown(_INVALID, detail)


def matrix_of(
    written: Written | None, *, absent: str | None, detail: str
) -> Matrix | None | Unknown:
    """The matrix the file writes, as a PDF matrix; None where `written` is
    None and `absent` is None; unknown with `absent` where it is None;
    unknown with `detail` where the file writes anything but exactly six
    numbers."""
    if written is None:
        return None if absent is None else Unknown(_INVALID, absent)
    numbers = numbers_of(written, 6)
    if numbers is None:
        return Unknown(_INVALID, detail)
    try:
        return Matrix(*numbers)
    except ValueError:
        return Unknown(_INVALID, detail)


def flags_of(
    written: Written | None, *, absent: int | Unknown, detail: str
) -> int | None | Unknown:
    """The flag field the file writes, as written; `absent` where
    `written` is None; unknown with `detail` where the file writes anything
    but an integer of 32 bits."""
    if written is None:
        return absent
    if written.kind == "integer" and 0 <= written.data <= 2**32 - 1:
        return written.data
    return Unknown(_INVALID, detail)
