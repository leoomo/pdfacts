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

    `ref` is the object the appearance stream is written in. `bbox` is the
    /BBox of the appearance, in the appearance's own space; `matrix` its
    /Matrix, as a PDF matrix. None for the parts the stream does not name;
    unknown, invalid-in-file, where a part is written and is not exactly
    four, or six, finite numbers — a boolean is no number. One bad part
    leaves the others and the object known.
    """

    ref: ObjectRef
    # /BBox and /Matrix of the appearance stream, as written.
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
    """One annotation of a page, its place and its own dictionary's flags.

    Widget extends it with the form's view of the same thing. `Unknown`
    compares by value, so two unknown values are equal.
    """

    ref: AnnotationRef
    # The rectangle as QPDF reads it, in user space; PDFium gives zeros for a
    # /Rect it cannot use, so it is not asked.
    rect: Rect | Unknown
    # /F as written, an int from 0 to 2^32 - 1.
    annotation_flags: int | Unknown
    # /Contents, the text a markup annotation carries, decoded as "Text
    # strings and names" decodes; None where absent, Unknown where it is
    # not a string or QPDF cannot read it. Read as written on widgets too.
    contents: str | Unknown | None = None
    # /C, the colour to draw the annotation in: 0, 1, 3 or 4 components,
    # each from 0 to 1. None where absent, unknown where it is of another
    # shape; PDFium's colour interface does not answer it (measured), so
    # it is as written.
    colour: DeviceColour | Unknown | None = None
    # The appearance the /AP of the annotation selects, as the forms
    # reader selects one: None where /AP selects none (or is absent),
    # unknown where QPDF cannot tell which one PDFium draws or it cannot
    # be read.
    appearance: AnnotationAppearance | Unknown | None = None
    # /P as the file writes it: the ObjectRef of the dictionary it refers
    # to (which need not be a page), None where /P is absent, null or refers
    # to no object, Unknown where it is anything but a reference to a
    # dictionary. Never compared with the page that lists the annotation.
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
