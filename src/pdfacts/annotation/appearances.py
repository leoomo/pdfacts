"""The appearance streams an annotation's /AP names, under a byte bound (#192).

Data is read through QPDF in a view of its own; warnings there stay out of
the document's and out of the other facts of the page.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pdfacts.annotation.reader import _LOST, _box_and_matrix
from pdfacts.backends.protocols import AppearanceStreamRow
from pdfacts.core.document import Document
from pdfacts.core.errors import LimitExceededError
from pdfacts.core.geometry import Matrix, Rect
from pdfacts.core.refs import AnnotationRef, ObjectRef, _is_int
from pdfacts.core.strings import Name, decode_name
from pdfacts.core.values import Unknown, UnknownReason

__all__ = ["AppearanceKind", "AppearanceStream", "appearances"]


class AppearanceKind(StrEnum):
    """Which /AP entry a stream is written under: /N, /R or /D."""

    NORMAL = "N"
    ROLLOVER = "R"
    DOWN = "D"


@dataclass(frozen=True, slots=True, kw_only=True)
class AppearanceStream:
    """One appearance stream (or one failed appearance entry) of an annotation's /AP.

    - `annotation`: the `AnnotationRef` of the annotation the item belongs to.
    - `kind`: the `/AP` entry (`AppearanceKind.NORMAL`, `ROLLOVER` or `DOWN`), or None
      where `/AP` or the entry itself was no kind or failed before its kind was read.
    - `state`: the `Name` of the state in a states dictionary, also where that state
      entry is not a stream or failed, or None for a stream directly under `/N`, `/R`
      or `/D` and where no state is named. An empty state key `/` is a `Name` with
      `raw=b''` (not None); a state key with no bytes (holding a null byte, as
      `/A#00B`) gives None.
    - `ref`: the `ObjectRef` of the stream, or None where no stream is named, the
      object is not a stream, or QPDF's reading step of the stream failed (warned
      or raised). Never a reference from a failed step. Kept where only `data`
      decoding failed or `max_bytes` was exceeded.
    - `bbox`: the stream's `/BBox` (`Rect` or `Unknown`), or None where no stream
      is named or QPDF's reading step failed. None whenever `ref` is None, and
      kept where only `data` is `Unknown`. An absent `/BBox` on a stream whose
      reading step stayed silent gives None with `ref` known.
    - `matrix`: the stream's `/Matrix` (`Matrix` or `Unknown`), or None where no
      stream is named or QPDF's reading step failed. None whenever `ref` is None,
      and kept where only `data` is `Unknown`. An absent `/Matrix` on a stream
      whose reading step stayed silent gives None with `ref` known.
    - `data`: the decoded stream bytes, or `Unknown` (`unreadable` where reading
      or decoding failed, `invalid-in-file` where the entry is not an appearance
      stream, or `not-read` where it exceeds the bound or has a filter or `/F`
      pdfacts does not read under the bound).

    Absent, failed and value are kept apart while reading: an entry that is null or a
    dangling reference read as null without warning is absent and gives no item; a
    reading that failed gives `Unknown` with reason `unreadable` and never a known `ref`.
    Two states naming one failed object both give `unreadable`. Where QPDF gives
    any warning while planning the page's appearances (page, ancestors, `/Annots`,
    entries, `/AP` or object streams), every planned item of that page is given
    one failed row (`kind`, `state`, `ref`, `bbox`, `matrix` None, `data` unknown
    `unreadable`). Where an entry of `/Annots` fails so that an `AnnotationRef`
    with its subtype name cannot be made, `appearances()` gives one whole-call
    `Unknown` (`unreadable`) instead of items.
    `max_bytes` bounds the decoded stream data read in one call: each distinct
    stream object is read and charged against the budget once, and every item
    naming it shares its bytes. With `/N` and `/R` naming one 3-byte stream and
    `max_bytes=3`, both items give all three bytes in `data` and the budget is
    then spent (for Flate, decoded to at most one byte more than the remaining
    bound). It is not a bound on the sum of `data` lengths over all items, on
    compressed input size, or on all decompression work.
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
        if self.ref is not None and not isinstance(self.ref, ObjectRef):
            raise TypeError(f"ref must be an ObjectRef or None, not {type(self.ref).__name__}")
        if self.bbox is not None and not isinstance(self.bbox, (Rect, Unknown)):
            raise TypeError(f"bbox must be a Rect, None or Unknown, not {type(self.bbox).__name__}")
        if self.matrix is not None and not isinstance(self.matrix, (Matrix, Unknown)):
            raise TypeError(
                f"matrix must be a Matrix, None or Unknown, not {type(self.matrix).__name__}"
            )
        if not isinstance(self.data, (bytes, Unknown)):
            raise TypeError(f"data must be bytes or Unknown, not {type(self.data).__name__}")
        if self.ref is None and isinstance(self.data, bytes):
            raise ValueError("data without the ref of the stream it is from")
        if self.ref is None and (self.bbox is not None or self.matrix is not None):
            raise ValueError("bbox or matrix without the ref of a stream")
        if self.kind is None and (self.state is not None or self.ref is not None):
            raise ValueError("kind None cannot have a state or a ref")


def _data_of(row: AppearanceStreamRow) -> bytes | Unknown:
    """The stream's bytes, or its Unknown from the row's reason and detail."""
    if row.data is not None:
        return row.data
    if row.reason is not None:
        return Unknown(UnknownReason(row.reason), row.detail)
    raise ValueError("an AppearanceStreamRow has neither data nor a reason")


def _row_facts(
    rows: tuple[AppearanceStreamRow, ...], page_index: int
) -> tuple[AppearanceStream, ...]:
    """The public rows; shared names and stream facts are made once per call."""
    names: dict[bytes, Name] = {}
    kinds: dict[bytes, str] = {}
    refs: dict[int, AnnotationRef] = {}
    parts: dict[
        tuple[int, int], tuple[Rect | None | Unknown, Matrix | None | Unknown, bytes | Unknown]
    ] = {}
    out: list[AppearanceStream] = []
    for row in rows:
        entry = row.annotation
        annotation = refs.get(entry.index)
        if annotation is None:
            subtype = entry.subtype
            kind_text = kinds.get(subtype)
            if kind_text is None:
                kind_text = kinds[subtype] = decode_name(subtype).text
            annotation = refs[entry.index] = AnnotationRef(
                page_index=page_index,
                annotation_index=entry.index,
                kind=kind_text,
                object_number=entry.object_number,
                generation=entry.generation,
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
            part = (box, matrix, _data_of(row))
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
    included. `max_bytes` (an int of at least 0, never a bool) bounds the
    decoded stream data read in one call, each distinct stream object counted
    once: items naming the same stream share its data (with `/N` and `/R`
    naming one 3-byte stream and `max_bytes=3`, both items have those three
    bytes in `data`). Which steps read streams and how the budget is spent do
    not depend on the order of `/Annots`. Where the page's list of annotations
    is unknown it gives the same `Unknown` as `annotations()`: an `Unknown` of
    QPDF's file values or of the page's object number is forwarded unchanged
    (its reason and detail are kept, so its reason can be `invalid-in-file` or
    `engines-disagree`); `invalid-in-file` is given where `/Annots` is not an
    array (and QPDF has lost no value), `engines-disagree` where QPDF and PDFium
    count different entries, and `unreadable` where QPDF has warned that it
    misread an object of the file. It also gives `Unknown` with reason
    `unreadable` where an entry of `/Annots` fails so that an `AnnotationRef`
    with its subtype name cannot be made, where the written bytes of `/Annots`
    cannot be bound unambiguously to its entries (their byte spans are never
    taken by array position), or where the eight quiet views of the call run
    out (detail saying the views are spent); `/AP` itself is read only in quiet
    views.
    The deadline (`deadline_seconds`) is also checked on a page already loaded.
    """
    if not isinstance(document, Document):
        raise TypeError(f"a document of pdfacts, not {type(document).__name__}")
    if not _is_int(max_bytes):
        raise TypeError(f"max_bytes must be an int, not {type(max_bytes).__name__}")
    if max_bytes < 0:
        raise ValueError(f"max_bytes is at least 0, not {max_bytes}")

    page = document.pages[page_index]  # the page and its index checks, as annotations()
    with document._access() as access:
        if access.qpdf_unknown is not None:
            return access.qpdf_unknown
        if isinstance(page.ref.object_number, Unknown):
            return page.ref.object_number
        count = access.annotation_count(page_index)
        if count is None:
            if access.lost_a_value():
                return _LOST
            return Unknown(UnknownReason.INVALID, "/Annots is not an array")
        theirs = access.pdfium_annotation_count(page_index)
        if access.max_items_per_page is not None and max(count, theirs) > access.max_items_per_page:
            raise LimitExceededError(
                limit="max_items_per_page",
                allowed=access.max_items_per_page,
                found=max(count, theirs),
            )
        if access.lost_a_value():
            return _LOST
        if count != theirs:
            return Unknown(
                UnknownReason.ENGINES_DISAGREE,
                f"QPDF finds {count} annotations on the page, PDFium {theirs}",
            )
        rows = access.appearance_streams(page_index, max_bytes)
        if access.lost_a_value():
            return _LOST
        if isinstance(rows, str):
            return Unknown(UnknownReason.UNREADABLE, rows)
    document._deadline()
    return _row_facts(rows, page_index)
