"""Annotation: what a file says about one annotation of a page."""

from __future__ import annotations

from dataclasses import dataclass

from pdfacts.core.geometry import DeviceColour, Matrix, Rect
from pdfacts.core.refs import AnnotationRef, ObjectRef
from pdfacts.core.values import Unknown

__all__ = ["Annotation", "AnnotationAppearance"]


@dataclass(frozen=True, slots=True, kw_only=True)
class AnnotationAppearance:
    """The appearance an annotation's /AP selects, as the file writes it.

    - `ref`: The object of the appearance stream.
    - `bbox`: Its `/BBox`, in the appearance's own space. None where the stream
      has none; unknown where it is not four finite numbers.
    - `matrix`: Its `/Matrix`. None where the stream has none; unknown where it
      is not six finite numbers.
    """

    ref: ObjectRef
    bbox: Rect | Unknown | None = None
    matrix: Matrix | Unknown | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.ref, ObjectRef):
            raise TypeError(f"ref must be an ObjectRef, not {type(self.ref).__name__}")
        if not (self.bbox is None or isinstance(self.bbox, (Rect, Unknown))):
            raise TypeError(f"bbox must be a Rect, None or Unknown, not {type(self.bbox).__name__}")
        if not (self.matrix is None or isinstance(self.matrix, (Matrix, Unknown))):
            raise TypeError(
                f"matrix must be a Matrix, None or Unknown, not {type(self.matrix).__name__}"
            )


@dataclass(frozen=True, slots=True, kw_only=True)
class Annotation:
    """One annotation of a page, as its own dictionary has it. A Widget is one
    too, with the form's view of it besides.

    - `ref`: Which annotation: its page, its place in `/Annots`, its kind and
      its object.
    - `rect`: The `/Rect`, in user space.
    - `annotation_flags`: The `/F` as written, from 0 to 2^32 - 1. Where it is
      absent, 0 for a widget and unknown for any other annotation.
    - `contents`: The `/Contents`, decoded. None where it is absent, unknown
      where it is not a string.
    - `colour`: The `/C`, of 0, 1, 3 or 4 components. None where it is absent,
      unknown where it has another form.
    - `appearance`: The normal appearance the `/AP` selects. None where it
      selects none, unknown where QPDF cannot tell which one PDFium draws.
    - `written_page`: The object the `/P` refers to, which need not be a page and
      is not compared with the page that lists the annotation. None where `/P`
      is absent or refers to nothing, unknown where it is no reference to a
      dictionary.

    Two unknown values with the same reason and detail are equal.
    """

    ref: AnnotationRef
    rect: Rect | Unknown
    annotation_flags: int | Unknown
    contents: str | Unknown | None = None
    colour: DeviceColour | Unknown | None = None
    appearance: AnnotationAppearance | Unknown | None = None
    written_page: ObjectRef | None | Unknown = None

    def __post_init__(self) -> None:
        if not isinstance(self.ref, AnnotationRef):
            raise TypeError(f"ref must be an AnnotationRef, not {type(self.ref).__name__}")
        if not (isinstance(self.rect, Rect) or isinstance(self.rect, Unknown)):
            raise TypeError(f"rect must be a Rect or Unknown, not {type(self.rect).__name__}")
        if not isinstance(self.annotation_flags, Unknown):
            if type(self.annotation_flags) is not int:
                raise TypeError(
                    f"annotation_flags must be an int, not {type(self.annotation_flags).__name__}"
                )
            if not 0 <= self.annotation_flags <= 2**32 - 1:
                raise ValueError(
                    f"annotation_flags is a 32-bit flag field, not {self.annotation_flags}"
                )
        for name, kind in (
            ("contents", str),
            ("colour", DeviceColour),
            ("appearance", AnnotationAppearance),
            ("written_page", ObjectRef),
        ):
            value = getattr(self, name)
            if not (value is None or isinstance(value, (kind, Unknown))):
                raise TypeError(
                    f"{name} must be a {kind.__name__}, None or Unknown, not {type(value).__name__}"
                )
