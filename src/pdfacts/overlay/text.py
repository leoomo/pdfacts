"""One horizontal line and the two independent text reads that check it."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from math import isclose, isfinite
from types import MappingProxyType

from pdfacts.backends.adobe_fonts import STANDARD_FONTS, WIN_ANSI_BOXES
from pdfacts.backends.protocols import EmbeddedFont, PageTextRun
from pdfacts.core.document import Document
from pdfacts.core.errors import FillFailedError, OverlayFailedError
from pdfacts.core.font_programs import encoded, programs_for_text
from pdfacts.core.geometry import DeviceColour, DisplayColour, Point, Rect
from pdfacts.core.text_rules import TextRules
from pdfacts.core.values import Unknown
from pdfacts.overlay.common import check_placement, inside, numbers
from pdfacts.overlay.slots import Slot
from pdfacts.text.glyphs import Glyph
from pdfacts.text.reader import glyphs


@dataclass(frozen=True, slots=True)
class PlaceText:
    """Place a single line above page content, below annotations.

    - `page_index`: Page from zero.
    - `at`: First glyph's baseline origin in user space.
    - `text`: One to 4096 characters without CR or LF.
    - `font`: Standard Latin face name or TrueType bytes with pdfacts[fonts].
    - `size`: Font size in user space, from 1 to 1000 inclusive.
    - `subset`: Embed only the required part of a supplied TrueType font.
    - `colour`: Device grey, RGB or CMYK. Defaults to black.
    """

    page_index: int
    at: Point
    text: str
    font: str | bytes = field(kw_only=True, repr=False)
    size: float = field(kw_only=True)
    subset: bool = field(kw_only=True, default=False)
    colour: DeviceColour = field(kw_only=True, default=DeviceColour((0.0,)))

    def __post_init__(self) -> None:
        check_placement(self.page_index, self.colour)
        if not isinstance(self.at, Point):
            raise TypeError("at must be a Point")
        if not isinstance(self.text, str):
            raise TypeError("text must be a string")
        if not 1 <= len(self.text) <= 4096 or "\r" in self.text or "\n" in self.text:
            raise ValueError("expected one line of 1 to 4096 characters")
        if type(self.font) not in (str, bytes):
            raise TypeError("font must be a standard face name or TrueType bytes")
        if type(self.subset) is not bool or (self.subset and not isinstance(self.font, bytes)):
            raise TypeError("subset must be a bool and only TrueType bytes can be subset")
        if not isinstance(self.size, (int, float)) or isinstance(self.size, bool):
            raise TypeError("size must be a number")
        if not 1 <= self.size <= 1000 or not isfinite(self.size):
            raise ValueError("size must be finite and between 1 and 1000")
        object.__setattr__(self, "size", float(self.size))


@dataclass(frozen=True, slots=True)
class LinePlan:
    run: PageTextRun
    text: str
    origins: tuple[Point, ...]
    box: Rect


def _plan(op: PlaceText, fonts: Mapping[bytes, EmbeddedFont], area: Rect) -> LinePlan:
    if isinstance(op.font, bytes):
        embedded = fonts[op.font]
        face = embedded.name
        ascent, descent = embedded.ascent, embedded.descent
    else:
        embedded = None
        face = op.font
        if face not in STANDARD_FONTS or face in ("Symbol", "ZapfDingbats"):
            raise OverlayFailedError(detail="expected a standard Latin face")
        ascent, descent = STANDARD_FONTS[face][:2]
    if ascent is None or descent is None or not descent <= 0 < ascent:
        raise OverlayFailedError(detail="unreliable font ascent or descent")
    codes, widths, *_ = encoded(op.text, face, embedded)
    x, y = op.at.x, op.at.y
    scale = op.size / 1000
    left, bottom, right, top = x, y + descent * scale, x + sum(widths) * scale, y + ascent * scale
    origins = []
    offset = 0
    for i, (char, width) in enumerate(zip(op.text, widths, strict=True)):
        start = x + offset * scale
        origins.append(Point(start, y))
        if embedded is None:
            bounds = WIN_ANSI_BOXES[face][codes[i]]
            if bounds is None:
                raise OverlayFailedError(detail="unavailable glyph bounds")
        else:
            # Identity-H CIDs are one-based indices into this batch.
            cid = int.from_bytes(codes[2 * i : 2 * i + 2], "big")
            bounds = embedded.ink[cid - 1]
            if bounds is None:
                raise OverlayFailedError(detail="unproved TrueType glyph origin")
        if bounds == (0, 0, 0, 0):
            if char != " ":
                raise OverlayFailedError(detail="unavailable glyph bounds")
        else:
            x0, y0, x1, y1 = bounds
            left = min(left, start + x0 * scale)
            bottom = min(bottom, y + y0 * scale)
            right = max(right, start + x1 * scale)
            top = max(top, y + y1 * scale)
        offset += width
    box = Rect(left, bottom, right, top)
    if not inside(box, area):
        raise OverlayFailedError(detail="text outside the visible box")
    components = op.colour.components
    colour = {1: b"g", 3: b"rg", 4: b"k"}[len(components)]
    operators = b" ".join(
        (
            numbers(op.size),
            b"Tf",
            numbers(*components),
            colour,
            b"1 0 0 1",
            numbers(x, y),
            b"Tm",
            b"<" + codes.hex().encode() + b">",
            b"Tj",
        )
    )
    return LinePlan(
        PageTextRun(embedded or face, operators, op.size, components), op.text, tuple(origins), box
    )


def _requested_run(op: PlaceText, fonts: Mapping[bytes, EmbeddedFont]) -> PageTextRun:
    """Bind the saved commands to the caller, independent of _plan."""
    font = fonts[op.font] if isinstance(op.font, bytes) else op.font
    if isinstance(font, str):
        codes = op.text.encode("cp1252")
    else:
        identities = {char: cid for cid, char in enumerate(font.characters, 1)}
        codes = b"".join(identities[char].to_bytes(2) for char in op.text)
    colour = op.colour.components
    paint = {1: b"g", 3: b"rg", 4: b"k"}[len(colour)]
    expected = (
        numbers(op.size)
        + b" Tf "
        + numbers(*colour)
        + b" "
        + paint
        + b" 1 0 0 1 "
        + numbers(op.at.x, op.at.y)
        + b" Tm <"
        + codes.hex().encode()
        + b"> Tj"
    )
    return PageTextRun(font, expected, op.size, colour)


def plan_lines(
    doc: Document, operations: tuple[Slot[PlaceText], ...], deadline: Callable[[], None]
) -> tuple[tuple[Slot[PlaceText], tuple[LinePlan, PageTextRun]], ...]:
    try:
        fonts = MappingProxyType(
            programs_for_text(
                doc,
                (
                    (op.font, op.subset, op.text, False)
                    for op in (slot.source for slot in operations)
                    if isinstance(op.font, bytes)
                ),
                deadline,
                overlay=True,
            )
        )
        plans = []
        for slot in operations:
            op = slot.source
            deadline()
            line = _plan(op, fonts, doc.pages[op.page_index].geometry.visible_box)
            plans.append((slot, (line, _requested_run(op, fonts))))
        return tuple(plans)
    except FillFailedError as error:
        raise OverlayFailedError(detail=error.detail) from error


type TextFacts = dict[TextRules, tuple[Glyph, ...]]


def read_text(doc: Document, index: int) -> TextFacts:
    result = {}
    for rules in (TextRules.V2, TextRules.V1):
        found = glyphs(doc, index, rules=rules)
        if isinstance(found, Unknown):
            raise OverlayFailedError(detail=f"cannot verify {rules.name} glyphs: {found.detail}")
        result[rules] = found
    return result


def verify_text(doc: Document, index: int, before: TextFacts, lines: list[LinePlan]) -> None:
    text = "".join(line.text for line in lines)
    after = read_text(doc, index)
    for rules, old in before.items():
        chars = after[rules]
        if chars[: len(old)] != old or len(chars) != len(old) + len(text):
            raise OverlayFailedError(detail=f"{rules.name} original glyphs or glyph count changed")
        origins = ((pt, line.run) for line in lines for pt in line.origins)
        for glyph, char, (at, run) in zip(chars[len(old) :], text, origins, strict=True):
            if glyph.text != char:
                raise OverlayFailedError(detail=f"{rules.name} placed characters differ")
            if glyph.render_mode != 0:
                raise OverlayFailedError(detail="placed glyph render mode differs")
            if rules is not TextRules.V2:
                continue
            if (
                isinstance(glyph.size, Unknown)
                or not isclose(glyph.size, run.size, rel_tol=1e-6)
                or glyph.fill_alpha != 1
                or not isinstance(glyph.fill_colour, DisplayColour)
                or glyph.fill_colour.alpha != 255
            ):
                raise OverlayFailedError(detail="V2 placed size or opaque fill differs")
            # The saved device operator is exact. A CMYK display conversion
            # is engine-dependent and cannot be inferred from its components.
            if len(run.colour) != 4:
                rgb = run.colour * 3 if len(run.colour) == 1 else run.colour
                actual = glyph.fill_colour
                if any(
                    abs(c * 255 - v) > 0.501
                    for c, v in zip(rgb, (actual.red, actual.green, actual.blue), strict=True)
                ):
                    raise OverlayFailedError(detail="V2 placed colour differs")
            if (
                isinstance(glyph.origin, Unknown)
                or abs(glyph.origin.x - at.x) > 0.01
                or abs(glyph.origin.y - at.y) > 0.01
            ):
                raise OverlayFailedError(detail="V2 placed origins differ")
