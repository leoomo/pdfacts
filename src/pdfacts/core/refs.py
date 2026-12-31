"""References to what a fact belongs to in the file.

Every fact that corresponds to a PDF object carries one (docs/architecture.md,
rule 1). The object number comes from QPDF and is unknown when the engines do
not agree on the page, or QPDF cannot read it: a wrong object number is worse
than none (docs/conventions.md, "Object identity"). The inspection's
ObjectRef is the exception: read through QPDF alone, it is not checked
against PDFium as a page's or an annotation's object is; the checks open()
makes of the whole file apply to it ("Inspection").
"""

from __future__ import annotations

from dataclasses import dataclass

from pdfacts.core.text_rules import TextRules
from pdfacts.core.values import Unknown


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_object(ref: object, *, none: bool, unknown: bool) -> None:
    """The object_number, from 1, and the generation, from 0 to 65535 (ISO
    32000-2, 7.5.4), of a reference; whether they may be None, and Unknown."""
    if none and (ref.object_number is None) != (ref.generation is None):
        raise ValueError("object_number and generation are both None or neither")
    kinds = ["an int"] + ["None"] * none + ["Unknown"] * unknown
    expected = " or ".join([", ".join(kinds[:-1]), kinds[-1]] if kinds[1:] else kinds)
    for name, lowest in (("object_number", 1), ("generation", 0)):
        value = getattr(ref, name)
        if (none and value is None) or (unknown and isinstance(value, Unknown)):
            continue
        if not _is_int(value):
            raise TypeError(f"{name} must be {expected}, not {type(value).__name__}")
        value = int.__index__(value)
        object.__setattr__(ref, name, value)
        if value < lowest:
            raise ValueError(f"{name} must be at least {lowest}, not {value}")
        if name == "generation" and value > 65535:
            raise ValueError(f"generation is at most 65535, not {value}")


@dataclass(frozen=True, slots=True, kw_only=True)
class PageRef:
    """Which page: its index, and its object in the file when that is known.

    - `page_index`: From 0.
    - `object_number`, `generation`: The page's object, from 1, and its
      generation, from 0 to 65535.
    """

    page_index: int
    object_number: int | Unknown
    generation: int | Unknown

    def __post_init__(self) -> None:
        if not _is_int(self.page_index):
            raise TypeError(f"page_index must be an int, not {type(self.page_index).__name__}")
        object.__setattr__(self, "page_index", int.__index__(self.page_index))
        if self.page_index < 0:
            raise ValueError(f"a page index starts at 0, not {self.page_index}")
        _check_object(self, none=False, unknown=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class AnnotationRef:
    """Which annotation: its page and place in /Annots, and its object.

    - `page_index`: From 0.
    - `annotation_index`: The position in the page's `/Annots`, from 0.
    - `kind`: The `/Subtype` as text, not empty.
    - `object_number`, `generation`: The annotation's object, from 1, and its
      generation, from 0 to 65535; both None for an annotation written
      directly into `/Annots`.
    """

    page_index: int
    annotation_index: int
    kind: str
    object_number: int | None | Unknown
    generation: int | None | Unknown

    def __post_init__(self) -> None:
        for name in ("page_index", "annotation_index"):
            value = getattr(self, name)
            if not _is_int(value):
                raise TypeError(f"{name} must be an int, not {type(value).__name__}")
            value = int.__index__(value)
            object.__setattr__(self, name, value)
            if value < 0:
                raise ValueError(f"{name} starts at 0, not {value}")
        if not isinstance(self.kind, str):
            raise TypeError(f"kind must be a str, not {type(self.kind).__name__}")
        # A subclass, such as a StrEnum member, is kept as the plain text.
        object.__setattr__(self, "kind", str.__str__(self.kind))
        if not self.kind:
            raise ValueError("kind is the /Subtype as text, not empty")
        _check_object(self, none=True, unknown=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class FieldRef:
    """Which field: its object in the file, or its place where it has none.

    - `object_number`, `generation`: The field's object, from 1, and its
      generation, from 0 to 65535; both None for a field written directly into
      `/Fields`, a `/Kids` or an `/Annots`.
    - `path`: The way to a field without an object number: its index in
      `/Fields`, then one index for each `/Kids`. Unknown for one a widget
      holds directly, whose place is not looked for. None for every other field.

    Where the object number or the path is unknown, two equal references need
    not stand for the same field.
    """

    object_number: int | None | Unknown
    generation: int | None | Unknown
    path: tuple[int, ...] | None | Unknown

    def __post_init__(self) -> None:
        _check_object(self, none=True, unknown=True)
        if self.object_number is not None:
            if self.path is not None:
                raise ValueError("path is None for a field that has an object number")
            return
        if self.path is None:
            raise ValueError("path is not None for a field that has no object number")
        if isinstance(self.path, Unknown):
            return
        if not isinstance(self.path, tuple) or not all(_is_int(index) for index in self.path):
            raise TypeError("path must be a tuple of ints, None or Unknown")
        # A subclass of tuple or of int is kept as a plain tuple of plain ints.
        object.__setattr__(self, "path", tuple(int.__index__(index) for index in self.path))
        if not self.path or min(self.path) < 0:
            raise ValueError("path holds at least one index, and each starts at 0")


@dataclass(frozen=True, slots=True, kw_only=True)
class ObjectRef:
    """An object of the file: its number and its generation.

    - `object_number`, `generation`: From 1, and from 0 to 65535.
    """

    object_number: int
    generation: int

    def __post_init__(self) -> None:
        _check_object(self, none=False, unknown=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class GraphicRef:
    """Which path or image: its page, what draws it, and its place in the drawing order.

    The drawing order counts the paths and images of a page together: first
    the page's content, forms drawn where they are drawn, then the normal
    appearance of each annotation in /Annots order.

    - `page_index`: From 0.
    - `annotation`: The `AnnotationRef` of the annotation whose appearance
      draws it; None for the page's content.
    - `drawing_index`: The place in the drawing order, from 0.
    """

    page_index: int
    annotation: AnnotationRef | None
    drawing_index: int

    def __post_init__(self) -> None:
        for name in ("page_index", "drawing_index"):
            value = getattr(self, name)
            if not _is_int(value):
                raise TypeError(f"{name} must be an int, not {type(value).__name__}")
            value = int.__index__(value)
            object.__setattr__(self, name, value)
            if value < 0:
                raise ValueError(f"{name} starts at 0, not {value}")
        if not (self.annotation is None or isinstance(self.annotation, AnnotationRef)):
            raise TypeError(
                f"annotation must be an AnnotationRef or None, not {type(self.annotation).__name__}"
            )
        if self.annotation is not None and self.annotation.page_index != self.page_index:
            raise ValueError("the annotation is on another page")


@dataclass(frozen=True, slots=True, kw_only=True)
class GlyphRef:
    """Which glyph: its page and its place in the content order of the page's glyphs.

    `rules` names the rule set that numbers the glyphs, for V1 and V2 do not
    read the same ones. V3 reads the codes of V2 in the same order, so its
    glyphs have the same references, which say V2; V3 never stands here.

    - `page_index`: From 0.
    - `glyph_index`: The place in the content order, from 0.
    - `rules`: `TextRules.V1` or `V2`.
    """

    page_index: int
    glyph_index: int
    rules: TextRules

    def __post_init__(self) -> None:
        for name in ("page_index", "glyph_index"):
            value = getattr(self, name)
            if not _is_int(value):
                raise TypeError(f"{name} must be an int, not {type(value).__name__}")
            value = int.__index__(value)
            object.__setattr__(self, name, value)
            if value < 0:
                raise ValueError(f"{name} starts at 0, not {value}")
        if type(self.rules) is not TextRules:
            raise TypeError(f"rules must be a TextRules, not {type(self.rules).__name__}")
        if self.rules is TextRules.V3:
            raise ValueError("the glyphs of V3 are those of V2, which their references name")
