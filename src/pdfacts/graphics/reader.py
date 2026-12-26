"""The graphics reader: the paths and images a page draws (docs/conventions.md, "Paths and images").

Every value comes from PDFium, which interprets the content. QPDF decides
which annotation appearance PDFium would draw, gives what PDFium does not
(its /Rect, /BBox and /Matrix; whether a pattern colour is set; and, where
one is, the colour QPDF reads for each side of each path, and how a subpath
was written), and the two are checked against each other before an
appearance's objects, a colour or `written_as` is used.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from pdfacts.backends.protocols import (
    AnnotationAppearance,
    AppearanceDrawing,
    Components,
    DrawnImage,
    DrawnPath,
    Painted,
    SelectedAppearance,
    Transform,
    WalkedPath,
    Written,
)
from pdfacts.core.document import Document
from pdfacts.core.errors import LimitExceededError
from pdfacts.core.geometry import Matrix, Point, Quad
from pdfacts.core.refs import AnnotationRef, GraphicRef
from pdfacts.core.strings import decode_name
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.core.written import flags_of, matrix_of, rect_of
from pdfacts.graphics.images import ColourSpace, Image
from pdfacts.graphics.paths import (
    Dash,
    DisplayColour,
    FillRule,
    LineCap,
    LineJoin,
    Path,
    Segment,
    SegmentKind,
    Subpath,
    SubpathSource,
)

__all__ = ["images", "paths"]

_INVALID = UnknownReason.INVALID
_UNREADABLE = UnknownReason.UNREADABLE
_DISAGREE = UnknownReason.ENGINES_DISAGREE

# PDFium's FPDF_* codes, named here so the reader imports no engine.
_SEGMENT_MOVE = 2
_SEGMENT_LINE = 0
_SEGMENT_CURVE = 1
_FILL = {0: None, 1: FillRule.EVEN_ODD, 2: FillRule.NONZERO}
_CAP = {0: LineCap.BUTT, 1: LineCap.ROUND, 2: LineCap.SQUARE}
_JOIN = {0: LineJoin.MITER, 1: LineJoin.ROUND, 2: LineJoin.BEVEL}
_COLOUR_SPACES = {
    1: ColourSpace.DEVICE_GRAY,
    2: ColourSpace.DEVICE_RGB,
    3: ColourSpace.DEVICE_CMYK,
    4: ColourSpace.CAL_GRAY,
    5: ColourSpace.CAL_RGB,
    6: ColourSpace.LAB,
    7: ColourSpace.ICC_BASED,
    8: ColourSpace.SEPARATION,
    9: ColourSpace.DEVICE_N,
    10: ColourSpace.INDEXED,
}
# PDFDocEncoding as FPDFAnnot_GetAP maps each byte of an appearance (measured,
# issue G3): undefined bytes become U+0000.
_PDFIUM_TEXT = [chr(code) for code in range(256)]
_PDFIUM_TEXT[0x18:0x20] = "˘ˇˆ˙˝˛˚˜"
_PDFIUM_TEXT[0x80:0x9F] = "•†‡…—–ƒ⁄‹›−‰„“”‘’‚™ﬁﬂŁŒŠŸŽıłœšž"
_PDFIUM_TEXT[0xA0] = "€"
for _code in (0x7F, 0x9F, 0xAD):
    _PDFIUM_TEXT[_code] = "\x00"


def paths(document: Document, page_index: int) -> tuple[Path, ...] | Unknown:
    """The paths the page draws, in drawing order; or why they are unknown.

    Where QPDF reads a listed operator with operands wrong in type or count,
    the whole page gives `Unknown` with reason `invalid-in-file`. On a page
    or selected appearance that sets a pattern colour, a colour-operator
    fault keeps the documented pattern colour answer and does not hide a
    later fault in a non-colour operator.

    An exception in the operand scan gives whole-page `Unknown` with reason
    `unreadable`, unless the affected annotation's facts are already unknown.
    This includes a parser limit that leaves content unread and a finding
    that PDFium reads an operator where QPDF still reads a dictionary or
    array, even if the operator has valid operands. A content parse warning
    alone does not stop the scan. See docs/conventions.md, "Paths and images".

    `images()` is unaffected by this check. Subpaths carry `written_as`, how
    QPDF's walk read their origin, independent of `shape`, `rect` and `quad`.

    Raises TypeError, the errors of `pages[i]`, and LimitExceededError for
    deadline_seconds and max_items_per_page (docs/conventions.md, "Errors").
    """
    read = _read(document, page_index, for_paths=True)
    return read if isinstance(read, Unknown) else tuple(read.paths)


def images(document: Document, page_index: int) -> tuple[Image, ...] | Unknown:
    """The images the page places, in drawing order; or why they are unknown.

    Raises TypeError, the errors of `pages[i]`, and LimitExceededError for
    deadline_seconds and max_items_per_page (docs/conventions.md, "Errors").
    """
    read = _read(document, page_index)
    return read if isinstance(read, Unknown) else tuple(read.images)


_PATH_COLOUR_OPS = frozenset(("g", "G", "rg", "RG", "k", "K", "cs", "CS", "sc", "SC", "scn", "SCN"))


def _path_operand_unknown(
    findings, page_pattern, appearances, unknown_annotations: set[int]
) -> Unknown | None:
    """The Unknown paths() gives from operand scan findings, or None.

    `unreadable` (an exception stopped the scan of a scope) comes first and
    is never exempted by a pattern colour — except for an annotation scope
    whose annotation's facts are already unknown (`unknown_annotations`,
    the `/Annots` positions given an unknown placeholder by `_Out.unknown`),
    where that annotation's documented placeholder above stands (review 221).
    Then the first `invalid-in-file` fault that is not a colour-operator
    fault on a scope that sets a pattern colour (each annotation judged by
    its own appearance's `uses_pattern`, never the page's pattern flag)."""
    for f in findings:
        if f.reason == "unreadable":
            if f.appearance_index is not None and f.appearance_index in unknown_annotations:
                continue
            return Unknown(_UNREADABLE, f.detail)
    for f in findings:
        if f.reason != "invalid-in-file":
            continue
        if f.operator in _PATH_COLOUR_OPS:
            if f.appearance_index is None:
                pattern_here = page_pattern is True
            else:
                pattern_here = any(
                    entry.annotation.index == f.appearance_index
                    and entry.appearance is not None
                    and entry.appearance.uses_pattern is True
                    for entry in appearances
                )
            if pattern_here:
                continue
        return Unknown(_INVALID, f.detail)
    return None


def _read(document: Document, page_index: int, *, for_paths: bool = False) -> _Out | Unknown:
    if not isinstance(document, Document):
        raise TypeError(f"a document of pdfacts, not {type(document).__name__}")
    page = document.pages[page_index]  # the index checks of Document._page
    path_findings: tuple = ()
    with document._access() as access:
        if access.qpdf_unknown is not None:
            return access.qpdf_unknown
        if isinstance(page.ref.object_number, Unknown):
            return page.ref.object_number
        count = access.annotation_count(page_index)
        if count is None:
            return Unknown(_INVALID, "/Annots is not an array")
        theirs = access.pdfium_annotation_count(page_index)
        cap = access.max_items_per_page
        if cap is not None and max(count, theirs) > cap:
            raise LimitExceededError(
                limit="max_items_per_page", allowed=cap, found=max(count, theirs)
            )
        if count != theirs:
            return Unknown(
                _DISAGREE, f"QPDF finds {count} annotations on the page, PDFium {theirs}"
            )
        content = access.page_drawing(page_index, cap, images_only=not for_paths)
        if content.stopped:
            raise LimitExceededError(limit="max_items_per_page", allowed=cap, found=cap + 1)
        left = None if cap is None else cap - len(content.objects)
        drawings = access.appearance_drawings(page_index, left, images_only=not for_paths)
        if any(d is not None and d.drawing.stopped for d in drawings):
            raise LimitExceededError(limit="max_items_per_page", allowed=cap, found=cap + 1)
        # Read QPDF's facts in fresh prepared views made for this call (#243):
        # the pattern check and the appearance selection share one fresh view in
        # that fixed order (content first), while each content's and each
        # appearance's colours are read in a view of their own. Nothing is read
        # from QPDF's unwalked view, so no earlier call can have spent a warning.
        with access.colour_pairing():
            pattern = access.page_uses_pattern(page_index)
            appearances = access.appearances(page_index)
            painted = (
                access.page_painted(page_index, _paths_in(content.objects))
                if pattern and not content.too_deep
                else None
            )
            # The colours QPDF reads for the appearances that set a pattern colour.
            painted_appearances = {
                entry.annotation.index: access.appearance_painted(
                    page_index, entry.annotation.index, _paths_in(drawing.drawing.objects)
                )
                for entry in appearances
                if entry.appearance is not None
                and entry.appearance.uses_pattern
                and entry.annotation.index < len(drawings)
                and (drawing := drawings[entry.annotation.index]) is not None
                and not drawing.drawing.too_deep
            }
        if for_paths:
            path_findings = access.path_operand_fault(page_index)
        # `written_as` walks come after every colour and pattern question, in a
        # QPDF view opened for this read, so nothing they read changes a colour
        # or a warning, and the next read opens its own view. Only paths() asks
        # for them; images() never enters a session or runs the walk.
        n_paths = _paths_in(content.objects)
        walk = None
        walk_appearances: dict[int, tuple[WalkedPath, ...] | None] = {}
        if for_paths and not content.too_deep:
            with access.written_walk_session():
                if n_paths:
                    walk = access.page_path_walk(page_index, n_paths)
                walk_appearances = {
                    entry.annotation.index: access.appearance_path_walk(
                        page_index, entry.annotation.index, _paths_in(drawing.drawing.objects)
                    )
                    for entry in appearances
                    if entry.appearance is not None
                    and entry.annotation.index < len(drawings)
                    and (drawing := drawings[entry.annotation.index]) is not None
                    and not drawing.drawing.too_deep
                    and _paths_in(drawing.drawing.objects) > 0
                }
    if content.too_deep:
        return Unknown(_UNREADABLE, _TOO_DEEP)
    out = _Out(page_index, for_paths)
    out.add_drawing(content.objects, pattern, painted, walk)
    for entry in appearances:
        drawing = (
            drawings[entry.annotation.index] if entry.annotation.index < len(drawings) else None
        )
        page_unknown = _annotation(
            entry,
            drawing,
            out,
            painted_appearances.get(entry.annotation.index),
            walk_appearances.get(entry.annotation.index),
        )
        if page_unknown is not None:
            return page_unknown
    if for_paths:
        found_unknown = _path_operand_unknown(
            path_findings, pattern, appearances, out.unknown_annotations
        )
        if found_unknown is not None:
            return found_unknown
    return out


class _Out:
    """The facts made so far, and the next drawing index."""

    def __init__(self, page_index: int, for_paths: bool) -> None:
        self.page_index = page_index
        self.for_paths = for_paths
        self.next_index = 0
        self.paths: list[Path] = []
        self.images: list[Image] = []
        # Positions in /Annots whose facts are already unknown placeholders.
        self.unknown_annotations: set[int] = set()

    def add_drawing(
        self,
        objects: Sequence[DrawnPath | DrawnImage | None],
        pattern: bool | None,
        painted: tuple[Painted, ...] | None,
        walk: tuple[WalkedPath, ...] | None,
        annotation: AnnotationRef | None = None,
        flags: int | None | Unknown = None,
        placement: Transform | None = None,
    ) -> None:
        first = self.next_index
        self.next_index += len(objects)
        colours = _colours(pattern, painted, objects) if self.for_paths else None
        walk_items = _pair_walk(walk, objects) if self.for_paths else None
        for i, obj in enumerate(objects):
            if obj is None:
                # A path counted by PDFium on an images-only read.
                assert not self.for_paths
                continue
            matrix = obj.matrix
            if placement is not None and matrix is not None:
                matrix = _then(matrix, placement)
            ref = GraphicRef(
                page_index=self.page_index, annotation=annotation, drawing_index=first + i
            )
            if isinstance(obj, DrawnPath):
                assert colours is not None and walk_items is not None
                self.paths.append(_path(obj, matrix, ref, flags, colours[i], walk_items[i]))
            else:
                self.images.append(_image(obj, matrix, ref, flags))

    def unknown(self, annotation: AnnotationRef, why: Unknown) -> None:
        """One path and one image standing for an annotation whose graphics are unknown.

        Every value is unknown with the reason, the flags included: where the
        engines disagree, they may disagree on the flags.
        """
        # Unknown appearances always reserve the path slot before the image.
        first = self.next_index
        self.next_index += 2
        if self.for_paths:
            self.unknown_annotations.add(annotation.annotation_index)
            self.paths.append(
                Path(
                    ref=GraphicRef(
                        page_index=self.page_index, annotation=annotation, drawing_index=first
                    ),
                    subpaths=why,
                    fill=why,
                    stroke=why,
                    fill_colour=why,
                    stroke_colour=why,
                    line_width=why,
                    dash=why,
                    line_cap=why,
                    line_join=why,
                    annotation_flags=why,
                    written_line_width=why,
                    matrix=why,
                    form_depth=why,
                    clip_count=why,
                )
            )
        self.images.append(
            Image(
                ref=GraphicRef(
                    page_index=self.page_index, annotation=annotation, drawing_index=first + 1
                ),
                corners=why,
                pixel_width=why,
                pixel_height=why,
                colour_space=why,
                bits_per_pixel=why,
                annotation_flags=why,
            )
        )


def _annotation(
    entry: AnnotationAppearance,
    drawing: AppearanceDrawing | None,
    out: _Out,
    painted: tuple[Painted, ...] | None,
    walk: tuple[WalkedPath, ...] | None = None,
) -> Unknown | None:
    """The graphics of one annotation's appearance, checked and placed on the page.

    None, or why none of the page's graphics are known: PDFium draws an
    annotation that has no /Subtype to name it by in a reference, or one whose
    /Subtype is a name without bytes.
    """
    selected = entry.appearance
    drawn = drawing is not None and (
        bool(drawing.drawing.objects) or drawing.appearance_text != "" or drawing.drawing.too_deep
    )
    subtype = entry.annotation.subtype
    if isinstance(subtype, str):
        if drawn:
            return Unknown(
                _INVALID,
                f"PDFium draws annotation {entry.annotation.index} of the page, whose {subtype}",
            )
        return None
    if not subtype:
        if drawn:
            return Unknown(
                _INVALID,
                f"PDFium draws annotation {entry.annotation.index} of the page,"
                " which has no /Subtype to name it by",
            )
        return None
    annotation = AnnotationRef(
        page_index=out.page_index,
        annotation_index=entry.annotation.index,
        kind=decode_name(subtype).text,
        object_number=entry.annotation.object_number,
        generation=entry.annotation.generation,
    )
    flags = _flags(entry.flags)
    if entry.undecided is not None:
        out.unknown(annotation, Unknown(_UNREADABLE, entry.undecided))
        return None
    if selected is None:
        # QPDF selects no appearance: accepted only where PDFium draws none.
        if drawn:
            out.unknown(
                annotation, Unknown(_DISAGREE, "PDFium draws an appearance where QPDF selects none")
            )
        return None
    why = _check(entry, selected, drawing)
    if why is None and drawing is not None and drawing.drawing.too_deep:
        why = Unknown(_UNREADABLE, _TOO_DEEP)
    placement = why if why is not None else _placement(entry, selected)
    if isinstance(placement, Unknown) or drawing is None:
        out.unknown(annotation, placement if isinstance(placement, Unknown) else _GONE)
        return None
    out.add_drawing(
        drawing.drawing.objects, selected.uses_pattern, painted, walk, annotation, flags, placement
    )
    return None


def _check(
    entry: AnnotationAppearance, selected: SelectedAppearance, drawing: AppearanceDrawing | None
) -> Unknown | None:
    """Whether PDFium draws the appearance QPDF selects; the reason where it does not."""
    if drawing is None:
        return Unknown(_DISAGREE, "PDFium gives no annotation at this index")
    if selected.data is None:
        return Unknown(_UNREADABLE, "QPDF cannot decode the appearance stream")
    if drawing.appearance_text != "".join(_PDFIUM_TEXT[byte] for byte in selected.data):
        return Unknown(_DISAGREE, "PDFium draws another appearance for this annotation")
    written = entry.flags
    if written is None or written.kind == "integer":
        ours = 0 if written is None else written.data % 2**32
        if ours != drawing.flags % 2**32:
            return Unknown(_DISAGREE, "PDFium reads other annotation flags")
    return None


def _flags(written: Written | None) -> int | Unknown:
    return flags_of(written, absent=0, detail="the /F of the annotation is not a 32-bit integer")


def _placement(entry: AnnotationAppearance, selected: SelectedAppearance) -> Transform | Unknown:
    """The appearance's space onto the page (ISO 32000-1, 12.5.5).

    Its /Matrix, then its /BBox, transformed, scaled and moved onto /Rect.
    """
    rect = rect_of(
        entry.rect,
        absent="the /Rect of the annotation is not four numbers",
        detail="the /Rect of the annotation is not four numbers",
    )
    if isinstance(rect, Unknown):
        return rect
    bbox = rect_of(
        selected.bbox,
        absent="the /BBox of the appearance is not four numbers",
        detail="the /BBox of the appearance is not four numbers",
    )
    if isinstance(bbox, Unknown):
        return bbox
    if selected.matrix is None:
        matrix = Matrix(1, 0, 0, 1, 0, 0)
    else:
        matrix = matrix_of(
            selected.matrix,
            absent="the /Matrix of the appearance is not six numbers",
            detail="the /Matrix of the appearance is not six numbers",
        )
        if isinstance(matrix, Unknown):
            return matrix
    try:
        box = matrix.apply_rect(bbox)
        if box.width == 0 or box.height == 0:
            return Unknown(_INVALID, "the box of the appearance has no area")
        sx, sy = rect.width / box.width, rect.height / box.height
        onto = matrix.then(Matrix(sx, 0, 0, sy, rect.x0 - box.x0 * sx, rect.y0 - box.y0 * sy))
    except ValueError:
        # Matrix and Rect refuse what is not finite.
        return Unknown(_INVALID, "the placement of the appearance is not finite in user space")
    return (onto.a, onto.b, onto.c, onto.d, onto.e, onto.f)


# Why a side of a path is unknown where a pattern colour is set in its
# content and QPDF does not confirm the colour PDFium reports (_confirmed).
_UNREAD_FILL = Unknown(
    _UNREADABLE,
    "a pattern colour is set here, and QPDF does not confirm the colour PDFium reports"
    " for the fill",
)
_UNREAD_STROKE = Unknown(
    _UNREADABLE,
    "a pattern colour is set here, and QPDF does not confirm the colour PDFium reports"
    " for the stroke",
)
# Why every colour of a content is unknown where QPDF cannot tell whether a
# pattern colour is set.
_UNSCANNED = Unknown(
    _UNREADABLE,
    "QPDF cannot read the content, or warns that it misread an object of the file,"
    " or reads a name without bytes in it, to see whether a pattern colour is set",
)
# Why every colour of a content is unknown where a pattern colour is set and
# QPDF cannot read its colours path by path.
_UNPAIRED = Unknown(
    _UNREADABLE,
    "a pattern colour or colour space is set here, PDFium reports a colour of its own,"
    " and QPDF cannot read the content's colours path by path",
)
# Why a fill and a stroke are known, or unknown.
_Colours = tuple[Unknown | None, Unknown | None]


def _paths_in(objects: Sequence[DrawnPath | DrawnImage | None]) -> int:
    # None is a counted path when only images were requested.
    return sum(not isinstance(obj, DrawnImage) for obj in objects)


# Why every subpath of a content is Unknown where QPDF's walk refuses it, or
# does not pair with PDFium's paths one for one.
_WALK_UNREAD = Unknown(_UNREADABLE, "QPDF's walk does not read the subpaths of this content")
_WALK_DISAGREE = Unknown(_DISAGREE, "QPDF and PDFium read different paths for this content")
_SUBPATH_DISAGREE = Unknown(_DISAGREE, "QPDF and PDFium read different subpaths for this path")


def _pair_walk(
    walk: tuple[WalkedPath, ...] | None, objects: Sequence[DrawnPath | DrawnImage | None]
) -> list[WalkedPath | Unknown]:
    """WalkedPath for each DrawnPath of `objects` where QPDF's walk pairs with
    PDFium's paths one for one (painting and path first point within the
    colours' tolerance), else an Unknown for every item."""
    if walk is None:
        return [_WALK_UNREAD] * len(objects)
    drawn = [obj for obj in objects if isinstance(obj, DrawnPath)]
    if len(walk) != len(drawn) or not all(
        _paired(w, path) for w, path in zip(walk, drawn, strict=True)
    ):
        return [_WALK_DISAGREE] * len(objects)
    items: list[WalkedPath | Unknown] = []
    paths_iter = iter(walk)
    for obj in objects:
        items.append(next(paths_iter) if isinstance(obj, DrawnPath) else _WALK_DISAGREE)
    return items


def _colours(
    uses_pattern: bool | None,
    painted: tuple[Painted, ...] | None,
    objects: Sequence[DrawnPath | DrawnImage | None],
) -> list[_Colours]:
    """Why the fill and the stroke of each of `objects` are unknown, None
    where they are known.

    Where a pattern colour is set in the content, the paths QPDF reads are
    taken one by one with PDFium's, in drawing order, and a side's colour is
    known only where QPDF reads the colour PDFium reports for it; where QPDF
    reads other paths than PDFium makes, painted otherwise or from another
    first point, or cannot read them, the colours of all of them are
    unknown, as where QPDF cannot read the content.
    """
    if uses_pattern is None:
        return [(_UNSCANNED, _UNSCANNED)] * len(objects)
    if not uses_pattern:
        return [(None, None)] * len(objects)
    drawn = [obj for obj in objects if isinstance(obj, DrawnPath)]
    if painted is None or len(painted) != len(drawn) or not all(map(_paired, painted, drawn)):
        return [(_UNPAIRED, _UNPAIRED)] * len(objects)
    sides = iter(painted)
    out: list[_Colours] = []
    for obj in objects:
        if isinstance(obj, DrawnPath):
            path = next(sides)
            out.append(
                (
                    None if _confirmed(path.fill, obj.fill_colour) else _UNREAD_FILL,
                    None if _confirmed(path.stroke, obj.stroke_colour) else _UNREAD_STROKE,
                )
            )
        else:
            out.append((None, None))
    return out


def _paired(read: Painted, path: DrawnPath) -> bool:
    """Whether QPDF's path is PDFium's: painted alike, from the same first
    point, which PDFium holds in single precision (measured, C1)."""
    if (path.fill_mode, path.stroke) != (read.fill_mode, read.stroked) or not path.segments:
        return False
    _, x, y, _ = path.segments[0]
    return _near(read.first[0], x) and _near(read.first[1], y)


def _near(written: float, held: float) -> bool:
    return math.isclose(written, held, rel_tol=1e-6, abs_tol=1e-4)


# The colours PDFium reports for a coloured tiling pattern, a grey of 191,
# and for a shading pattern or numbers in a Pattern colour space, white
# (measured, C1). Where a pattern colour is set, neither is known anywhere in
# the content: a pattern hidden from QPDF, by what the engines read otherwise
# without a warning, still has its colour unknown (the maintainer's decision
# of 2026-10-06).
_MADE_UP = frozenset(((191, 191, 191), (255, 255, 255)))


def _confirmed(components: Components | None, reported: tuple[int, int, int, int] | None) -> bool:
    """Whether QPDF reads the colour PDFium reports, and it is none PDFium
    makes up for a pattern; or PDFium reports none, which _display gives as
    unknown."""
    if reported is None:
        return True
    if components is None:
        return False
    colour = _rgb(components)
    return colour == reported[:3] and colour not in _MADE_UP


def _rgb(components: Components) -> tuple[int, ...]:
    """The colour PDFium reports for the components g or rg set: each within
    0 and 1, times 255, rounded half up, a grey in all three channels
    (measured, C1)."""
    channels = tuple(math.floor(min(1.0, max(0.0, c)) * 255 + 0.5) for c in components)
    return channels * 3 if len(channels) == 1 else channels


def _then(first: Transform, second: Transform) -> Transform:
    a1, b1, c1, d1, e1, f1 = first
    a2, b2, c2, d2, e2, f2 = second
    return (
        a2 * a1 + c2 * b1,
        b2 * a1 + d2 * b1,
        a2 * c1 + c2 * d1,
        b2 * c1 + d2 * d1,
        a2 * e1 + c2 * f1 + e2,
        b2 * e1 + d2 * f1 + f2,
    )


def _point(matrix: Transform, x: float, y: float) -> Point:
    a, b, c, d, e, f = matrix
    return Point(a * x + c * y + e, b * x + d * y + f)


def _subpaths(
    obj: DrawnPath,
    matrix: Transform | None,
    walk: WalkedPath | Unknown | None = None,
) -> tuple[Subpath, ...] | Unknown:
    if matrix is None:
        return _NO_MATRIX
    points = obj.segments
    if points is None:
        return Unknown(_UNREADABLE, "PDFium gives no segment or point at an index it counts")
    groups: list[list[Segment]] = []
    raw_firsts: list[tuple[float, float]] = []
    i = 0
    try:
        while i < len(points):
            kind, x, y, closes = points[i]
            if kind == _SEGMENT_MOVE:
                groups.append([Segment(SegmentKind.MOVE, (_point(matrix, x, y),), closes)])
                raw_firsts.append((x, y))
                i += 1
                continue
            if not groups:
                return Unknown(_UNREADABLE, "PDFium gives a path that does not begin with a move")
            if groups[-1][-1].closes:
                # h ended the subpath; the next begins where it began (ISO
                # 32000-1, 8.5.2.1), and PDFium gives no move for it.
                groups.append([Segment(SegmentKind.MOVE, (groups[-1][0].end,))])
                raw_firsts.append(raw_firsts[-1])
            if kind == _SEGMENT_LINE:
                groups[-1].append(Segment(SegmentKind.LINE, (_point(matrix, x, y),), closes))
                i += 1
            elif (
                kind == _SEGMENT_CURVE
                and i + 2 < len(points)
                and all(points[j][0] == _SEGMENT_CURVE for j in (i + 1, i + 2))
            ):
                three = tuple(_point(matrix, px, py) for _, px, py, _ in points[i : i + 3])
                groups[-1].append(Segment(SegmentKind.CURVE, three, points[i + 2][3]))
                i += 3
            else:
                return Unknown(_UNREADABLE, "PDFium gives a segment pdfacts cannot read")
    except ValueError:
        return Unknown(_INVALID, "a point of the path is not finite in user space")
    sources = _walk_sources(walk, groups, raw_firsts)
    return tuple(
        Subpath(tuple(group), written_as=source)
        for group, source in zip(groups, sources, strict=True)
    )


def _walk_sources(
    walk: WalkedPath | Unknown | None,
    groups: list[list[Segment]],
    raw_firsts: list[tuple[float, float]],
) -> list[SubpathSource | Unknown]:
    """`written_as` of each subpath of one PDFium path: the walk's kinds where
    subpath count and first points agree and an `re` origin is matched by four
    closed line edges in PDFium's segments, else Unknown with a reason."""
    count = len(groups)
    if isinstance(walk, WalkedPath):
        same = len(walk.subpaths) == count and all(
            _near(wx, rx) and _near(wy, ry)
            for (wx, wy, _), (rx, ry) in zip(walk.subpaths, raw_firsts, strict=True)
        )
        if same:
            return [_re_source(groups[i], kind) for i, (_, _, kind) in enumerate(walk.subpaths)]
        return [_SUBPATH_DISAGREE] * count
    if isinstance(walk, Unknown):
        return [walk] * count
    return [_WALK_UNREAD] * count


def _re_source(group: list[Segment], kind: str) -> SubpathSource | Unknown:
    if kind != "re":
        return SubpathSource.SEGMENTS
    return SubpathSource.RECTANGLE if _four_closed_edges(group) else _SUBPATH_DISAGREE


def _four_closed_edges(group: list[Segment]) -> bool:
    """Whether PDFium's subpath is a move and four straight segments, only
    the last marked closed, returning to the move's point."""
    if len(group) != 5 or group[0].kind is not SegmentKind.MOVE or group[0].closes:
        return False
    if any(seg.kind is not SegmentKind.LINE or seg.closes for seg in group[1:-1]):
        return False
    last = group[-1]
    if last.kind is not SegmentKind.LINE or not last.closes:
        return False
    start, end = group[0].end, last.end
    return _near(start.x, end.x) and _near(start.y, end.y)


def _scale(matrix: Transform) -> float | None:
    """How the transform scales a length, where it scales every direction alike.

    Alike within a thousandth: PDFium keeps 32-bit floats, and an appearance's
    box and /Rect rarely have exactly one ratio (measured over the corpus,
    issue G5: of 7727 appearance streams, 2503 are scaled evenly, 4949 within
    a thousandth, 275 by more). The scale is then the geometric mean of the
    two, within half a thousandth of either.
    """
    a, b, c, d, _, _ = matrix
    x, y = math.hypot(a, b), math.hypot(c, d)
    larger = max(x, y)
    if abs(x - y) > 1e-3 * larger or abs(a * c + b * d) > 1e-3 * larger * larger:
        return None
    return math.sqrt(x * y)


def _path(
    obj: DrawnPath,
    matrix: Transform | None,
    ref: GraphicRef,
    flags: int | None | Unknown,
    colour: _Colours,
    walk: WalkedPath | Unknown | None = None,
) -> Path:
    fill: FillRule | None | Unknown
    stroke: bool | Unknown
    if obj.fill_mode is None or obj.stroke is None:
        fill = stroke = Unknown(_UNREADABLE, "PDFium gives no draw mode for the path")
    else:
        fill = _FILL.get(obj.fill_mode, Unknown(_UNREADABLE, "PDFium gives an unknown fill mode"))
        stroke = obj.stroke
    if stroke is False:
        width, dash, cap, join = None, None, None, None
        stroke_colour: DisplayColour | None | Unknown = None
    elif isinstance(stroke, Unknown):
        width = dash = cap = join = stroke_colour = stroke
    else:
        scale: float | None | Unknown = _NO_MATRIX if matrix is None else _scale(matrix)
        width = _width(obj.width, scale)
        dash = _dash(obj, scale)
        cap = _CAP.get(obj.cap, Unknown(_UNREADABLE, "PDFium gives no line cap"))
        join = _JOIN.get(obj.join, Unknown(_UNREADABLE, "PDFium gives no line join"))
        stroke_colour = _display(obj.stroke_colour, colour[1])
    written_width: float | None | Unknown
    if stroke is False:
        written_width = None
    elif isinstance(stroke, Unknown):
        written_width = stroke
    else:
        written_width = _written_width(obj.width)
    if fill is None:
        fill_colour: DisplayColour | None | Unknown = None
    elif isinstance(fill, Unknown):
        fill_colour = fill
    else:
        fill_colour = _display(obj.fill_colour, colour[0])
    return Path(
        ref=ref,
        subpaths=_subpaths(obj, matrix, walk),
        fill=fill,
        stroke=stroke,
        fill_colour=fill_colour,
        stroke_colour=stroke_colour,
        line_width=width,
        dash=dash,
        line_cap=cap,
        line_join=join,
        annotation_flags=flags,
        written_line_width=written_width,
        matrix=_matrix_value(matrix),
        form_depth=obj.form_depth,
        clip_count=(
            obj.clip_count
            if obj.clip_count is not None
            else Unknown(_UNREADABLE, "PDFium gives no clip count for the path")
        ),
    )


_TOO_DEEP = "a form is drawn deeper than PDFium reads forms, 40 levels"
_GONE = Unknown(_DISAGREE, "PDFium gives no annotation at this index")
_NO_MATRIX = Unknown(_UNREADABLE, "PDFium gives no matrix for the object or a form that holds it")
_UNEVEN = Unknown(_UNREADABLE, "the transform scales the line width unevenly")
_TOO_LARGE = Unknown(_INVALID, "a length of the line is not finite in user space")


def _width(value: float | None, scale: float | None | Unknown) -> float | Unknown:
    if value is None:
        return Unknown(_UNREADABLE, "PDFium gives no line width")
    if value < 0:
        return Unknown(_INVALID, "the file writes a negative line width")
    return _length(value, scale)


def _written_width(value: float | None) -> float | Unknown:
    """The stroke width in the path's own space, before any matrix."""
    if value is None:
        return Unknown(_UNREADABLE, "PDFium gives no line width")
    if value < 0:
        return Unknown(_INVALID, "the file writes a negative line width")
    if not math.isfinite(value):
        return Unknown(_UNREADABLE, "PDFium gives a line width that is not finite")
    return float(value)


def _matrix_value(matrix: Transform | None) -> Matrix | Unknown:
    if matrix is None:
        return _NO_MATRIX
    try:
        return Matrix(*matrix)
    except ValueError:
        return Unknown(_UNREADABLE, "the matrix of the path is not finite")


def _dash(obj: DrawnPath, scale: float | None | Unknown) -> Dash | None | Unknown:
    if obj.dash is None:
        return Unknown(_UNREADABLE, "PDFium gives no dash array")
    if not obj.dash:
        return None
    if obj.dash_phase is None:
        return Unknown(_UNREADABLE, "PDFium gives no dash phase")
    if any(v < 0 for v in obj.dash):
        return Unknown(_INVALID, "the file writes a negative dash length")
    if not any(obj.dash):
        return Unknown(_INVALID, "the file writes a dash whose lengths are all 0")
    lengths = [_length(v, scale) for v in obj.dash]
    phase = _length(obj.dash_phase, scale)
    for value in (*lengths, phase):
        if isinstance(value, Unknown):
            return value
    if not any(lengths):
        return Unknown(_UNREADABLE, "the transform makes every length of the dash 0")
    return Dash(tuple(lengths), phase)  # type: ignore[arg-type]


def _length(value: float, scale: float | None | Unknown) -> float | Unknown:
    """A length of the line in user space."""
    if isinstance(scale, Unknown):
        return scale
    if scale is None:
        return _UNEVEN
    length = value * scale
    return length if math.isfinite(length) else _TOO_LARGE


def _display(
    value: tuple[int, int, int, int] | None, colour: Unknown | None
) -> DisplayColour | Unknown:
    if colour is not None:
        return colour
    if value is None:
        return Unknown(_UNREADABLE, "PDFium gives no colour")
    return DisplayColour(*value)


def _image(
    obj: DrawnImage, matrix: Transform | None, ref: GraphicRef, flags: int | None | Unknown
) -> Image:
    corners: Quad | Unknown
    if matrix is None:
        corners = _NO_MATRIX
    else:
        try:
            corners = Quad(
                _point(matrix, 0, 0),
                _point(matrix, 1, 0),
                _point(matrix, 1, 1),
                _point(matrix, 0, 1),
            )
        except ValueError:
            corners = Unknown(_INVALID, "a corner of the image is not finite in user space")
    if obj.width is None or obj.height is None or obj.bits_per_pixel is None:
        none = Unknown(_UNREADABLE, "PDFium gives no metadata for the image")
        return Image(
            ref=ref,
            corners=corners,
            pixel_width=none,
            pixel_height=none,
            colour_space=none,
            bits_per_pixel=none,
            annotation_flags=flags,
        )
    decoded: ColourSpace | None | Unknown
    bits: int | Unknown
    if obj.bits_per_pixel == 0:
        # Measured (issue G4): what PDFium cannot decode it reports with no
        # colour space and 0 bits per pixel; an image in a Pattern colour
        # space, which no image may have, is among it (PDFium 161.0.8216.0).
        decoded = bits = Unknown(_UNREADABLE, "PDFium cannot decode the image")
    else:
        decoded, bits = _colour_space(obj.colour_space), obj.bits_per_pixel
    return Image(
        ref=ref,
        corners=corners,
        pixel_width=_pixels(obj.width, "width"),
        pixel_height=_pixels(obj.height, "height"),
        colour_space=decoded,
        bits_per_pixel=bits,
        annotation_flags=flags,
    )


def _pixels(value: int, name: str) -> int | Unknown:
    if 1 <= value <= 2**31 - 1:
        return value
    return Unknown(_INVALID, f"the image's {name} is not a whole number of pixels from 1")


def _colour_space(code: int | None) -> ColourSpace | None | Unknown:
    if code == 0:
        return None
    if code in _COLOUR_SPACES:
        return _COLOUR_SPACES[code]
    return Unknown(_UNREADABLE, f"PDFium gives a colour space pdfacts does not know: {code}")
