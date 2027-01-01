"""Plan page marks, text and images and check them on the reopened file."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from math import isclose

from pdfacts.backends.protocols import (
    ImagePlacement,
    PageAdditions,
    PageImage,
    PageRun,
    PageTextRun,
)
from pdfacts.core.document import Document, _open
from pdfacts.core.errors import LimitError, OverlayFailedError, PdfactsError
from pdfacts.core.geometry import DeviceColour, DisplayColour, Rect
from pdfacts.core.limits import Limits
from pdfacts.core.values import Unknown
from pdfacts.graphics.images import ColourSpace, Image
from pdfacts.graphics.paths import FillRule, LineCap, LineJoin, Path
from pdfacts.graphics.reader import images, paths
from pdfacts.overlay.common import check_placement, inside, numbers
from pdfacts.overlay.image import PlaceImage, prepare
from pdfacts.overlay.slots import Slot, checked_bindings
from pdfacts.overlay.text import LinePlan, PlaceText, plan_lines, read_text, verify_text

__all__ = ["MarkKind", "OverlayFailedError", "PlaceImage", "PlaceMark", "PlaceText"]


class MarkKind(StrEnum):
    """The shape painted by PlaceMark.

    - `CHECK`: A two-stroke tick with a round join.
    - `CROSS`: Two diagonals.
    - `FILL`: An inset solid rectangle.
    """

    CHECK = "check"
    CROSS = "cross"
    FILL = "fill"


@dataclass(frozen=True, slots=True)
class PlaceMark:
    """Paint a mark above page content, below annotations.

    - `page_index`: Page from zero.
    - `rect`: A positive area in user space inside the visible box.
    - `kind`: The shape to draw.
    - `colour`: Opaque device grey, RGB or CMYK. Defaults to black.
    """

    page_index: int
    rect: Rect
    kind: MarkKind
    colour: DeviceColour = field(default=DeviceColour((0.0,)), kw_only=True)

    def __post_init__(self) -> None:
        check_placement(self.page_index, self.colour)
        if not isinstance(self.rect, Rect):
            raise TypeError("rect must be a Rect")
        if not self.rect.width or not self.rect.height:
            raise ValueError("the mark needs a positive width and height")
        if not isinstance(self.kind, MarkKind):
            raise TypeError("kind must be a MarkKind")


def _geometry(mark: PlaceMark) -> tuple[tuple[tuple[float, float], ...], ...]:
    box = mark.rect
    w, h = box.width, box.height
    if mark.kind is MarkKind.FILL:
        d = 0.15 * min(w, h)
        x, y = box.x0 + d, box.y0 + d
        right, top = box.x1 - d, box.y1 - d
        return (((x, y), (right, y), (right, top), (x, top), (x, y)),)

    def point(x: float, y: float) -> tuple[float, float]:
        return box.x0 + x * w, box.y0 + y * h

    if mark.kind is MarkKind.CHECK:
        return ((point(0.15, 0.55), point(0.40, 0.25), point(0.85, 0.80)),)
    return ((point(0.15, 0.15), point(0.85, 0.85)), (point(0.15, 0.85), point(0.85, 0.15)))


def _operators(mark: PlaceMark) -> bytes:
    shape = _geometry(mark)
    colour = mark.colour.components
    op = {1: b"g", 3: b"rg", 4: b"k"}[len(colour)]
    start = b"q " + numbers(*colour) + b" "
    if mark.kind is MarkKind.FILL:
        (x, y), _, (right, top), _, _ = shape[0]
        return start + op + b" " + numbers(x, y, right - x, top - y) + b" re f Q\n"
    width = 0.12 * min(mark.rect.width, mark.rect.height)
    segments = b" ".join(
        numbers(*pt) + (b" l" if i else b" m") for line in shape for i, pt in enumerate(line)
    )
    return start + op.upper() + b" " + numbers(width) + b" w 1 J 1 j " + segments + b" S Q\n"


def _expected_mark(mark: PlaceMark) -> bytes:
    """Rebuild the allowed tokens from the request, independent of _operators."""
    components = mark.colour.components
    points = _geometry(mark)
    tokens = [b"q", numbers(*components)]
    if mark.kind is MarkKind.FILL:
        x, y = points[0][0]
        right, top = points[0][2]
        tokens.extend(
            (
                {1: b"g", 3: b"rg", 4: b"k"}[len(components)],
                numbers(x, y, right - x, top - y),
                b"re",
                b"f",
            )
        )
    else:
        tokens.extend(
            (
                {1: b"G", 3: b"RG", 4: b"K"}[len(components)],
                numbers(min(mark.rect.width, mark.rect.height) * 0.12),
                b"w",
                b"1 J",
                b"1 j",
            )
        )
        for first, *rest in points:
            tokens.extend((numbers(*first), b"m"))
            for end in rest:
                tokens.extend((numbers(*end), b"l"))
        tokens.append(b"S")
    return b" ".join([*tokens, b"Q\n"])


def _read(doc: Document, index: int) -> tuple[Path, ...]:
    found = paths(doc, index)
    if isinstance(found, Unknown):
        raise OverlayFailedError(detail=f"cannot verify paths on page {index}: {found.detail}")
    return found


def _matches(path: Path, mark: PlaceMark) -> bool:
    if (
        isinstance(path.subpaths, Unknown)
        or path.ref.annotation is not None
        or path.clip_count != 0
        or path.form_depth != 0
    ):
        return False
    paint = path.fill_colour if mark.kind is MarkKind.FILL else path.stroke_colour
    # Compare device components in the saved operators. PDFium reports a
    # display conversion here, including for CMYK.
    if not isinstance(paint, DisplayColour) or paint.alpha != 255 or path.dash is not None:
        return False
    radius = 0.0
    if mark.kind is MarkKind.FILL:
        if path.fill != FillRule.NONZERO or path.stroke is not False or len(path.subpaths) != 1:
            return False
    else:
        radius = 0.06 * min(mark.rect.width, mark.rect.height)
        if (
            path.stroke is not True
            or path.fill is not None
            or path.line_cap != LineCap.ROUND
            or path.line_join != LineJoin.ROUND
            or not isinstance(path.line_width, float)
            or not isclose(path.line_width, 2 * radius, rel_tol=1e-6)
            or len(path.subpaths) != (2 if mark.kind is MarkKind.CROSS else 1)
        ):
            return False
        radius = path.line_width / 2
    for sub, line in zip(path.subpaths, _geometry(mark), strict=True):
        if len(sub.segments) != len(line):
            return False
        for seg, (x, y) in zip(sub.segments, line, strict=True):
            pt = seg.end
            if (
                len(seg.points) != 1
                or not isclose(pt.x, x, rel_tol=1e-6, abs_tol=1e-4)
                or not isclose(pt.y, y, rel_tol=1e-6, abs_tol=1e-4)
                or not inside(
                    Rect(pt.x - radius, pt.y - radius, pt.x + radius, pt.y + radius), mark.rect
                )
            ):
                return False
    return True


def _read_images(doc: Document, index: int) -> tuple[Image, ...]:
    found = images(doc, index)
    if isinstance(found, Unknown):
        raise OverlayFailedError(detail=f"cannot verify images on page {index}: {found.detail}")
    return found


def _image_matches(found: Image, rect: Rect, image: PageImage) -> bool:
    corners = found.corners
    if isinstance(corners, Unknown):
        return False
    return (
        found.ref.annotation is None
        and (found.pixel_width, found.pixel_height) == (image.width, image.height)
        and found.colour_space
        == (ColourSpace.DEVICE_GRAY if image.grey else ColourSpace.DEVICE_RGB)
        and all(
            isclose(point.x, x, rel_tol=1e-6) and isclose(point.y, y, rel_tol=1e-6)
            for point, x, y in (
                (corners.p1, rect.x0, rect.y0),
                (corners.p2, rect.x1, rect.y0),
                (corners.p3, rect.x1, rect.y1),
                (corners.p4, rect.x0, rect.y1),
            )
        )
    )


def _inserted[T: (Path, Image)](
    before: tuple[T, ...], after: tuple[T, ...], count: int, shift: int
) -> tuple[T, ...]:
    # GraphicRef counts annotation appearances after the page content.
    # A full rewrite can renumber their objects.
    at = next((i for i, path in enumerate(before) if path.ref.annotation is not None), len(before))
    end = at + count
    if len(after) != len(before) + count or before[:at] != after[:at]:
        raise OverlayFailedError(detail="written drawings do not match the placement")
    for old, new in zip(before[at:], after[end:], strict=True):
        a, b = old.ref.annotation, new.ref.annotation
        if (
            a is None
            or b is None
            or a.annotation_index != b.annotation_index
            or a.kind != b.kind
            or new.ref.drawing_index != old.ref.drawing_index + shift
            or replace(old, ref=new.ref) != new
        ):
            raise OverlayFailedError(detail="an annotation drawing changed")

    return after[at:end]


def _bind_images(
    ops: list[Slot[PlaceImage]], names: set[str], deadline: Callable[[], None]
) -> tuple[tuple[Slot[PlaceImage], PageImage], ...]:
    bound = []
    number = 0
    for slot in ops:
        number += 1
        while (name := f"/PdfactsIm{number}") in names:
            number += 1
        bound.append((slot, prepare(slot.source.image, name, deadline)))
    return tuple(bound)


type _Placement = Slot[PlaceMark] | Slot[PlaceImage] | Slot[PlaceText]
type _Lines = Mapping[Slot[PlaceText], tuple[LinePlan, PageTextRun]]
type _Images = Mapping[Slot[PlaceImage], PageImage]


def _plan(
    ops: list[_Placement], bound: _Images, lines: _Lines, deadline: Callable[[], None]
) -> tuple[PageRun, ...]:
    runs: list[PageRun] = []
    for slot in ops:
        deadline()
        op = slot.source
        if isinstance(op, PlaceMark):
            runs.append(_operators(op))
        elif isinstance(op, PlaceText):
            runs.append(lines[slot][0].run)
        else:
            image = bound[slot]
            r = op.rect
            matrix = numbers(r.width, 0, 0, r.height, r.x0, r.y0)
            runs.append(
                ImagePlacement(b"q " + matrix + b" cm " + image.name.encode() + b" Do Q\n", image)
            )
    return tuple(runs)


def _requested_page(
    ops: tuple[_Placement, ...], bound: _Images, lines: _Lines
) -> tuple[PageRun, ...]:
    """Build the proof from the frozen caller order and the checked slot identities."""
    expected: list[PageRun] = []
    for slot in ops:
        op = slot.source
        if isinstance(op, PlaceMark):
            expected.append(_expected_mark(op))
        elif isinstance(op, PlaceText):
            expected.append(lines[slot][1])
        else:
            box = op.rect
            image = bound[slot]
            command = b" ".join(
                (
                    b"q",
                    numbers(box.x1 - box.x0),
                    b"0 0",
                    numbers(box.y1 - box.y0),
                    numbers(box.x0, box.y0),
                    b"cm",
                    image.name.encode("ascii"),
                    b"Do Q\n",
                )
            )
            expected.append(ImagePlacement(command, image))
    return tuple(expected)


def placed(
    data: bytes,
    password: str | None,
    limits: Limits,
    deadline: Callable[[], None],
    operations: tuple[PlaceMark | PlaceImage | PlaceText, ...],
) -> tuple[bytes, int]:
    by_page: dict[int, list[_Placement]] = {}
    with _open(data, password, limits, deadline) as source:
        count = source.page_count
        geometries = {}
        for index, op in enumerate(operations):
            deadline()
            i = op.page_index
            if not 0 <= i < count:
                raise OverlayFailedError(detail="page index out of range")
            page = source.pages[i]
            if isinstance(page.ref.object_number, Unknown):
                raise OverlayFailedError(detail="cannot establish page identity")
            if not isinstance(op, PlaceText) and not inside(op.rect, page.geometry.visible_box):
                raise OverlayFailedError(detail="placement outside the visible box")
            geometries[i] = page.geometry
            by_page.setdefault(i, []).append(Slot(index, op))
        # Keep caller order independent of mutable planning inputs.
        groups = {i: tuple(items) for i, items in by_page.items()}
        text_slots = tuple(
            slot
            for items in groups.values()
            for slot in items
            if isinstance(slot.source, PlaceText)
        )
        plans = checked_bindings(text_slots, plan_lines(source, text_slots, deadline), operations)
        image_pages = {op.page_index for op in operations if isinstance(op, PlaceImage)}
        lines: dict[int, list[LinePlan]] = {}
        for slot in text_slots:
            lines.setdefault(slot.source.page_index, []).append(plans[slot][0])
        requested: PageAdditions = {}
        with source._access() as access:
            names = access.image_names(image_pages) if image_pages else {}
            bindings = {}
            additions: PageAdditions = {}
            for i, items in groups.items():
                slots = tuple(slot for slot in items if isinstance(slot.source, PlaceImage))
                pairs = _bind_images(list(slots), names.get(i, set()), deadline)
                bound = checked_bindings(slots, pairs, operations)
                bindings[i] = bound
                requested[i] = _requested_page(items, bound, plans)
                additions[i] = _plan(list(items), bound, plans, deadline)
            written, expected = access.write_pages(additions.copy())
        deadline()
        original = {
            i: _read(source, i)
            for i, items in groups.items()
            if any(isinstance(item.source, PlaceMark) for item in items)
        }
        texts = {i: read_text(source, i) for i in lines}
        prior_images = {i: _read_images(source, i) for i in image_pages}
    try:
        with _open(written, None, limits, deadline) as result:
            if result.page_count != count:
                raise OverlayFailedError(detail="the page count changed")
            for i in groups:
                page = result.pages[i]
                if (
                    isinstance(page.ref.object_number, Unknown)
                    or page.geometry != geometries[i]
                    or any(
                        not inside(slot.source.rect, page.geometry.visible_box)
                        for slot in groups[i]
                        if not isinstance(slot.source, PlaceText)
                    )
                    or any(
                        not inside(line.box, page.geometry.visible_box) for line in lines.get(i, ())
                    )
                ):
                    raise OverlayFailedError(detail=f"cannot confirm geometry of written page {i}")
            with result._access() as access:
                access.verify_pages(requested, expected)
            for i in groups:
                deadline()
                items = groups[i]
                # Only paths and images occupy drawing indices before annotations.
                shift = len(items) - len(lines.get(i, ()))
                if i in lines:
                    verify_text(result, i, texts[i], lines[i])
                if i in original:
                    expected_marks = [s.source for s in items if isinstance(s.source, PlaceMark)]
                    added = _inserted(original[i], _read(result, i), len(expected_marks), shift)
                    if not all(
                        _matches(path, mark)
                        for path, mark in zip(added, expected_marks, strict=True)
                    ):
                        raise OverlayFailedError(detail="written paths do not match the placement")
                if i in image_pages:
                    slots = tuple(slot for slot in items if isinstance(slot.source, PlaceImage))
                    found = _inserted(prior_images[i], _read_images(result, i), len(slots), shift)
                    if not all(
                        _image_matches(img, slot.source.rect, bindings[i][slot])
                        for img, slot in zip(found, slots, strict=True)
                    ):
                        raise OverlayFailedError(detail="written images do not match the placement")
    except (LimitError, OverlayFailedError):
        raise
    except PdfactsError as error:
        raise OverlayFailedError(detail="cannot verify the written file") from error
    return written, count
