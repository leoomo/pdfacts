"""The appearance streams an annotation's /AP names, under a byte bound (#192).

Data is read through QPDF in a view of its own; warnings there stay out of
the document's and out of the other facts of the page.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pdfacts.annotation.reader import _box_and_matrix, annotations
from pdfacts.backends.protocols import AppearanceStreamRow
from pdfacts.core.document import Document
from pdfacts.core.geometry import Matrix, Rect
from pdfacts.core.refs import AnnotationRef, ObjectRef, _is_int
from pdfacts.core.strings import Name, decode_name
from pdfacts.core.values import Unknown, UnknownReason

__all__ = ["AppearanceKind", "AppearanceStream", "appearances"]


_UNREADABLE = UnknownReason.UNREADABLE


class AppearanceKind(StrEnum):
    """Which /AP entry a stream is written under: /N, /R or /D."""

    NORMAL = "N"
    ROLLOVER = "R"
    DOWN = "D"


@dataclass(frozen=True, slots=True, kw_only=True)
class AppearanceStream:
    """One appearance stream of one annotation's /AP.

    `bbox` and `matrix` are the stream's /BBox and /Matrix as in
    `AnnotationAppearance`; `data` is its bytes read and decoded under the
    bound, or `Unknown`. Length and digest follow from `data`.
    """

    annotation: AnnotationRef
    kind: AppearanceKind | None
    state: Name | None
    ref: ObjectRef | None
    bbox: Rect | None | Unknown
    matrix: Matrix | None | Unknown
    data: bytes | Unknown

    def __post_init__(self) -> None:
        if not isinstance(self.annotation, AnnotationRef):
            raise TypeError(
                f"annotation must be an AnnotationRef, not {type(self.annotation).__name__}"
            )
        if self.kind is not None and not isinstance(self.kind, AppearanceKind):
            raise TypeError(
                f"kind must be an AppearanceKind or None, not {type(self.kind).__name__}"
            )
        if self.state is not None and not isinstance(self.state, Name):
            raise TypeError(f"state must be a Name or None, not {type(self.state).__name__}")
        if self.ref is not None and not isinstance(self.ref, (ObjectRef, Unknown)):
            raise TypeError(
                f"ref must be an ObjectRef, None or Unknown, not {type(self.ref).__name__}"
            )
        if self.bbox is not None and not isinstance(self.bbox, (Rect, Unknown)):
            raise TypeError(f"bbox must be a Rect, None or Unknown, not {type(self.bbox).__name__}")
        if self.matrix is not None and not isinstance(self.matrix, (Matrix, Unknown)):
            raise TypeError(
                f"matrix must be a Matrix, None or Unknown, not {type(self.matrix).__name__}"
            )
        if not isinstance(self.data, (bytes, Unknown)):
            raise TypeError(f"data must be bytes or Unknown, not {type(self.data).__name__}")


def _row_facts(
    rows: tuple[AppearanceStreamRow, ...], page_index: int
) -> tuple[AppearanceStream, ...]:
    """The public rows, decoding a shared state name or stream's facts once."""
    names: dict[bytes, Name] = {}
    parts: dict[
        tuple[int, int], tuple[Rect | None | Unknown, Matrix | None | Unknown, bytes | Unknown]
    ] = {}
    out: list[AppearanceStream] = []
    for row in rows:
        annotation = AnnotationRef(
            page_index=page_index,
            annotation_index=row.annotation.index,
            kind=decode_name(row.annotation.subtype).text,
            object_number=row.annotation.object_number,
            generation=row.annotation.generation,
        )
        if row.state is None:
            state = None
        else:
            state = names.get(row.state)
            if state is None:
                state = names[row.state] = decode_name(row.state)
        key = row.ref
        part = parts.get(key) if key is not None else None
        if part is None:
            box, matrix = _box_and_matrix(row.bbox, row.matrix)
            data: bytes | Unknown = (
                Unknown(UnknownReason(row.reason), row.detail)
                if row.reason is not None and row.detail is not None
                else row.data
                if isinstance(row.data, bytes)
                else Unknown(_UNREADABLE, "not read")
            )
            part = (box, matrix, data)
            if key is not None:
                parts[key] = part
        box, matrix, data = part
        out.append(
            AppearanceStream(
                annotation=annotation,
                kind=AppearanceKind(row.kind) if row.kind is not None else None,
                state=state,
                ref=ObjectRef(object_number=key[0], generation=key[1]) if key is not None else None,
                bbox=box,
                matrix=matrix,
                data=data,
            )
        )
    return tuple(out)


def appearances(
    document: Document, page_index: int, max_bytes: int
) -> tuple[AppearanceStream, ...] | Unknown:
    """The appearance streams the /AP of each annotation of the page names.

    Order: /Annots, then N, R, D, then the state names in byte order; widgets
    included. All data read in the call together is bounded by `max_bytes`
    (an int of at least 0, never a bool). Unknown where `annotations()` is
    unknown for the page as a whole, with that same unknown.
    """
    if not isinstance(document, Document):
        raise TypeError(f"a document of pdfacts, not {type(document).__name__}")
    if not _is_int(max_bytes):
        raise TypeError(f"max_bytes must be an int, not {type(max_bytes).__name__}")
    if max_bytes < 0:
        raise ValueError(f"max_bytes is at least 0, not {max_bytes}")

    listed = annotations(document, page_index)
    if isinstance(listed, Unknown):
        return listed
    with document._access() as access:
        rows = access.appearance_streams(page_index, max_bytes)
    document._deadline()
    return _row_facts(rows, page_index)
