"""The annotations of a page other than widgets, their own dictionary's values.

The rules are those of docs/conventions.md, "Annotations" (M5b). The
dictionary is read through QPDF; the colour is as written, for PDFium's
colour interface does not answer /C (measured, 2026-10-09).
"""

# No `from __future__ import annotations` here: this module defines a function
# of that name, and a type checker takes the future import for the export
# (#252). The public signature is written as strings, as the future import
# would make it, so that docs/reference.md shows it as it is written.
from pdfacts.annotation.model import Annotation, AnnotationAppearance
from pdfacts.backends.protocols import (
    AnnotationEntry,
    QuietAnnotation,
    SelectedAppearance,
    Written,
)
from pdfacts.core.document import Document
from pdfacts.core.errors import LimitExceededError
from pdfacts.core.geometry import DeviceColour, Matrix, Rect
from pdfacts.core.refs import AnnotationRef, ObjectRef
from pdfacts.core.strings import decode_name, decode_text_string
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.core.written import flags_of, matrix_of, rect_of

__all__ = ["annotations"]

_INVALID = UnknownReason.INVALID
_UNREADABLE = UnknownReason.UNREADABLE
_DISAGREE = UnknownReason.ENGINES_DISAGREE
_LOST = Unknown(_UNREADABLE, "QPDF warns that it mis-read an object of the file")


def annotations(document: "Document", page_index: int) -> "tuple[Annotation, ...] | Unknown":
    """The annotations of the page other than widgets, in /Annots order.

    Each with its place and object, its rectangle and flags, and its
    /Contents, its /C colour and the appearance its /AP selects, as the file
    writes them. Or why they are unknown.

    Raises TypeError, the errors of `pages[i]`, and LimitExceededError for
    deadline_seconds and max_items_per_page (docs/conventions.md, "Errors").
    """
    if not isinstance(document, Document):
        raise TypeError(f"a document of pdfacts, not {type(document).__name__}")
    page = document.pages[page_index]  # the index checks of Document._page
    with document._access() as access:
        if access.qpdf_unknown is not None:
            return access.qpdf_unknown
        if isinstance(page.ref.object_number, Unknown):
            return page.ref.object_number
        count = access.annotation_count(page_index)
        if count is None:
            if access.lost_a_value():
                return _LOST
            return Unknown(_INVALID, "/Annots is not an array")
        theirs = access.pdfium_annotation_count(page_index)
        if access.max_items_per_page is not None and max(count, theirs) > access.max_items_per_page:
            raise LimitExceededError(
                limit="max_items_per_page",
                allowed=access.max_items_per_page,
                found=max(count, theirs),
            )
        found = access.annotations_other(page_index)
        if access.lost_a_value():
            return _LOST
        if count != theirs:
            return Unknown(
                _DISAGREE, f"QPDF finds {count} annotations on the page, PDFium {theirs}"
            )
        quiet = [
            access.annotation_quiet(
                page_index,
                entry.annotation.index,
                _objgen_of(entry.annotation),
                page_only=True,
            )
            for entry in found
        ]
    return tuple(
        _annotation(entry, page_index, one_quiet)
        for entry, one_quiet in zip(found, quiet, strict=True)
    )


def _objgen_of(entry: AnnotationEntry) -> tuple[int, int] | None:
    """The (number, generation) of an indirect /Annots entry, None for a direct one."""
    if entry.object_number is None or entry.generation is None:
        return None
    return (entry.object_number, entry.generation)


def _annotation(entry, page_index: int, quiet: QuietAnnotation | str) -> Annotation:
    """One annotation's facts from QPDF's plain data, unchecked. Of `quiet`
    only /P is taken, or why it is unreadable."""
    values = entry.entries
    appearance = _appearance(entry.appearance)
    return Annotation(
        ref=AnnotationRef(
            page_index=page_index,
            annotation_index=entry.annotation.index,
            kind=decode_name(entry.annotation.subtype).text,
            object_number=entry.annotation.object_number,
            generation=entry.annotation.generation,
        ),
        rect=_rect(values.get(b"Rect")),
        annotation_flags=_flags(values.get(b"F")),
        contents=_contents(values.get(b"Contents")),
        colour=_colour(values.get(b"C")),
        appearance=appearance,
        written_page=(
            Unknown(_UNREADABLE, quiet) if isinstance(quiet, str) else _written_page(quiet[3])
        ),
    )


def _quiet_facts(quiet: QuietAnnotation | str, made: dict[tuple, tuple]) -> tuple:
    """The contents, the colour, the appearance and the written page of a
    widget. `made` holds the facts of the page's other widgets: a value they
    share is one object, and is decoded once."""
    if isinstance(quiet, str):
        return (Unknown(_UNREADABLE, quiet),) * 4
    *shared, page = quiet
    facts = []
    for decode, value in zip((_contents, _colour, _appearance), shared, strict=True):
        key = (decode, id(value))
        if key not in made:
            # With the value, whose id holds for as long as it is there.
            made[key] = decode(value), value
        facts.append(made[key][0])
    return (*facts, _written_page(page))


def _written_page(value: tuple[int, int] | str | None) -> ObjectRef | None | Unknown:
    """The fact for the /P of a QuietAnnotation."""
    if value is None:
        return None
    if isinstance(value, str):
        return Unknown(_INVALID, value)
    return ObjectRef(object_number=value[0], generation=value[1])


def _rect(written: Written | None):
    return rect_of(
        written,
        absent="/Rect is absent",
        detail="/Rect is not an array of four numbers",
    )


def _flags(written: Written | None):
    return flags_of(
        written,
        # An absent /F is 0, the default ISO 32000-1 (12.5.2) gives it, as the
        # paths and widgets readers read it (#254).
        absent=0,
        detail="the /F of the annotation is not a 32-bit integer",
    )


def _contents(written: Written | None) -> str | Unknown | None:
    if written is None:
        return None
    if written.kind != "string":
        return Unknown(_INVALID, "/Contents is not a string")
    return decode_text_string(written.data)


def _colour(written: Written | None) -> DeviceColour | Unknown | None:
    if written is None:
        return None
    if written.kind != "array":
        return Unknown(_INVALID, "/C is not an array")
    numbers = []
    for item in written.data:
        if item.kind not in ("integer", "real"):
            return Unknown(_INVALID, "/C is not an array of numbers")
        numbers.append(float(item.data))
    if len(numbers) not in (0, 1, 3, 4):
        return Unknown(_INVALID, "/C has not 0, 1, 3 or 4 components")
    for number in numbers:
        if not 0 <= number <= 1:
            return Unknown(_INVALID, "a component of /C is not between 0 and 1")
    return DeviceColour(tuple(numbers))


def _box_and_matrix(
    bbox: Written | str | None, matrix: Written | str | None
) -> tuple[Rect | None | Unknown, Matrix | None | Unknown]:
    """/BBox and /Matrix of an appearance stream, by AnnotationAppearance's rules."""
    box = (
        Unknown(_UNREADABLE, bbox)
        if isinstance(bbox, str)
        else rect_of(bbox, absent=None, detail="the /BBox of the appearance is not four numbers")
    )
    mat = (
        Unknown(_UNREADABLE, matrix)
        if isinstance(matrix, str)
        else matrix_of(
            matrix, absent=None, detail="the /Matrix of the appearance is not six numbers"
        )
    )
    return box, mat


def _appearance(selected: SelectedAppearance | str | None) -> AnnotationAppearance | Unknown | None:
    if selected is None or isinstance(selected, str):
        return None if selected is None else Unknown(_UNREADABLE, selected)
    box, matrix = _box_and_matrix(selected.bbox, selected.matrix)
    return AnnotationAppearance(
        # A stream is always an indirect object: its object number and
        # generation are those of the stream.
        ref=ObjectRef(object_number=selected.object_number, generation=selected.generation),
        bbox=box,
        matrix=matrix,
    )
