"""Plan one self-contained normal appearance without consulting a viewer."""

from __future__ import annotations

import math
import re
from bisect import bisect_left

from pdfacts.annotation.appearances import AppearanceStream
from pdfacts.annotation.model import AnnotationAppearance
from pdfacts.backends.adobe_fonts import GLYPH_LIST, STANDARD_FONTS, WIN_ANSI_ENCODING
from pdfacts.backends.protocols import StrokeResources, TextStream, TextStyle
from pdfacts.core.errors import FillFailedError
from pdfacts.core.geometry import DeviceColour, Matrix, Rect
from pdfacts.core.values import Unknown
from pdfacts.forms.model import Widget

# A small grammar, not a search for the bytes "EMC". Strings can contain
# operators. Unknown syntax must never turn into art we silently discard.
_TOKEN = re.compile(
    rb"[\x00\t\n\f\r ]+|/[a-zA-Z0-9._,+-]+|[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
    rb"|[a-zA-Z]+\*?|<[a-fA-F0-9 \r\n]*>|\((?:[^()\\]|\\.)*+\)",
    re.S,
)
_ART = {
    b"q": 0,
    b"Q": 0,
    b"w": 1,
    b"J": 1,
    b"j": 1,
    b"M": 1,
    b"re": 4,
    b"m": 2,
    b"l": 2,
    b"c": 6,
    b"h": 0,
    b"f": 0,
    b"f*": 0,
    b"F": 0,
    b"S": 0,
    b"s": 0,
    b"B": 0,
    b"b": 0,
    b"G": 1,
    b"RG": 3,
    b"K": 4,
}
_COLOURS = {b"g": 1, b"rg": 3, b"k": 4}
_TEXT = {
    b"q": 0,
    b"Q": 0,
    b"re": 4,
    b"W": 0,
    b"n": 0,
    b"BT": 0,
    b"ET": 0,
    b"Tf": 2,
    b"Td": 2,
    b"Tm": 6,
    b"TL": 1,
    b"Tj": 1,
}


def _named_border(data: bytes, stroke: StrokeResources, box: Rect) -> tuple[bytes, float]:
    """A named stroke followed by a translated, closed border rectangle.

    Check the path against the box and use its actual width for text fit.
    Preserve the original numbers, operators and resources unchanged.
    """
    bad = "unsupported named text border"
    commands = iter(re.finditer(rb"[^\0\t\n\f\r ]+", data))

    def take(expected: bytes) -> int:
        token = next(commands, None)
        if token is None or token[0] != expected:
            raise FillFailedError(detail=bad)
        return token.end()

    def number() -> float:
        token = next(commands, None)
        if token is None or not re.fullmatch(rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", token[0]):
            raise FillFailedError(detail=bad)
        value = float(token[0])
        if not math.isfinite(value):
            raise FillFailedError(detail=bad)
        return value

    take(stroke.space.encode())
    take(b"CS")
    if not all(0 <= number() <= 1 for _ in range(3)):
        raise FillFailedError(detail=bad)
    take(b"SCN")
    width = number()
    take(b"w")
    take(stroke.state.encode())
    take(b"gs")
    take(b"q")
    if not 0 < width < min(box.width, box.height) or [number() for _ in range(4)] != [1, 0, 0, 1]:
        raise FillFailedError(detail=bad)
    dx, dy = number(), number()
    take(b"cm")
    inset = width / 2
    corners = [
        (inset, box.height - inset),
        (box.width - inset, box.height - inset),
        (box.width - inset, inset),
        (inset, inset),
    ]
    for i, (x, y) in enumerate(corners):
        if abs(number() + dx - x) > 0.01 or abs(number() + dy - y) > 0.01:
            raise FillFailedError(detail=bad)
        take(b"l" if i else b"m")
    take(b"h")
    take(b"S")
    end = take(b"Q")
    return data[:end] + _decoration(data[end:]), width


def _decoration(data: bytes) -> bytes:
    """Keep resource-independent path art before one final variable-text span."""
    bad = "unsupported decoration or variable text in the normal appearance"
    if len(data) > 65536:
        raise FillFailedError(detail=bad)
    start = end = None
    depth = pos = 0
    inside = in_text = False
    clip = None
    operands = []
    while pos < len(data):
        match = _TOKEN.match(data, pos)
        if not match:
            raise FillFailedError(detail=bad)
        token = match[0]
        pos = match.end()
        if token[0] in b"\0\t\n\f\r ":
            continue
        # A regular character does not delimit an operator, name or number.
        if (
            end is not None
            or (token[-1] not in b")>" and pos < len(data) and data[pos] not in b"\0\t\n\f\r /(<")
            or (clip is not None and token != clip)
        ):
            raise FillFailedError(detail=bad)
        if token == b"/Tx" and start is None and not depth and not operands:
            start = match.start()
        if token[0] in b"/(<+-.0123456789":
            operands.append(token)
            if len(operands) > 6:
                raise FillFailedError(detail=bad)
            continue
        if (
            token == b"BMC"
            and operands == [b"/Tx"]
            and start is not None
            and not inside
            and end is None
        ):
            inside = True
        elif token == b"EMC" and inside and not in_text and not operands and depth == 0:
            end = pos
            inside = False
        else:
            allowed = _TEXT if inside else _ART
            if len(operands) != allowed.get(token, _COLOURS.get(token)):
                raise FillFailedError(detail=bad)
            if token == b"Tj":
                if operands[0][0] not in b"(<":
                    raise FillFailedError(detail=bad)
            elif token == b"Tf":
                if not operands[0].startswith(b"/") or operands[1][0] in b"/(<":
                    raise FillFailedError(detail=bad)
            elif any(item[0] in b"/(<" for item in operands):
                raise FillFailedError(detail=bad)
            if inside and token not in _COLOURS:
                if in_text != (token in (b"Tf", b"Td", b"Tm", b"TL", b"Tj", b"ET")):
                    raise FillFailedError(detail=bad)
                if token == b"BT":
                    in_text = True
                elif token == b"ET":
                    in_text = False
                elif token == b"re":
                    clip = b"W"
                elif token in (b"W", b"n"):
                    if token != clip:
                        raise FillFailedError(detail=bad)
                    clip = b"n" if token == b"W" else None
            depth += (token == b"q") - (token == b"Q")
            if depth < 0:
                raise FillFailedError(detail=bad)
        operands.clear()
    if depth or operands or inside or (start is not None and end is None):
        raise FillFailedError(detail=bad)
    if start is None:
        return data + b"\n"
    return data[:start]


def _numbers(*numbers: float) -> bytes:
    return b" ".join((f"{n:.6f}".rstrip("0").rstrip(".")).encode() for n in numbers)


def _colour(components: tuple[float, ...], *, stroke: bool = False) -> bytes:
    op = {1: b"g", 3: b"rg", 4: b"k"}[len(components)]
    return _numbers(*components) + b" " + (op.upper() if stroke else op)


def _frame(widget: Widget, width: float, height: float, border: float) -> bytes:
    result = b""
    bg, bc = widget.background_colour, widget.border_colour
    if isinstance(bg, Unknown) or isinstance(bc, Unknown):
        raise FillFailedError(detail="unknown text decoration")
    if isinstance(bg, DeviceColour) and bg.components:
        result += b"q " + _colour(bg.components) + b" 0 0 " + _numbers(width, height) + b" re f Q\n"
    if isinstance(bc, DeviceColour) and bc.components and border:
        rect = _numbers(border / 2, border / 2, width - border, height - border)
        result += b"q " + _colour(bc.components, stroke=True) + b" " + _numbers(border) + b" w "
        result += rect + b" re S Q\n"
    return result


def _encoded(value: str, style: TextStyle) -> tuple[bytes, int, int, int, int]:
    """Character codes, advance, bottom, top and extra side bearing in 1/1000 em."""
    font = style.embedded
    if font is not None:
        # Characters were checked as a batch. Identity-H maps each
        # two-byte code to the corresponding one-based CID.
        indices = [bisect_left(font.characters, char) for char in value]
        codes = b"".join((index + 1).to_bytes(2) for index in indices)
        advance = sum(font.widths[index] for index in indices)
        return codes, advance, font.bbox[1], font.bbox[3], font.overhang
    try:
        codes = value.encode("cp1252")
    except UnicodeEncodeError as error:
        raise FillFailedError(detail="text is outside WinAnsi") from error
    _, _, (left, bottom, _, top), metrics, _ = STANDARD_FONTS[style.font]
    advance = 0
    for char, code in zip(value, codes, strict=True):
        glyph = WIN_ANSI_ENCODING[code]
        if glyph not in metrics or GLYPH_LIST.get(glyph) != char:
            raise FillFailedError(detail="the font cannot display a requested character")
        advance += metrics[glyph]
    return codes, advance, bottom, top, -left


def _span(value: str, style: TextStyle, width: float, height: float, border: float) -> bytes:
    if style.embedded is None and (
        style.font not in STANDARD_FONTS or style.font in ("Symbol", "ZapfDingbats")
    ):
        raise FillFailedError(detail="unsupported text font")
    if not value:
        return b"/Tx BMC EMC"
    if len(value) > 4096 or (style.max_length is not None and len(value) > style.max_length):
        raise FillFailedError(detail="text exceeds /MaxLen or the 4096-character limit")
    codes, advance, bottom, top, overhang = _encoded(value, style)
    # The entire font box includes the accents above the ascender. Leave
    # room for side bearings as well as the advances used for alignment.
    line = (top - bottom) / 1000
    padding = max(overhang / 1000, 0.2)
    available = min(
        (width - 2 * border - 0.1) / (advance / 1000 + 2 * padding),
        (height - 2 * border - 0.1) / line,
    )
    size = style.size or math.floor(min(12, available) * 1000) / 1000
    if size > available or size < 4:
        raise FillFailedError(detail="the text does not fit the widget")
    inset = border + padding * size
    x = inset + (width - 2 * inset - size * advance / 1000) * style.alignment / 2
    y = (height - (top + bottom) * size / 1000) / 2
    return (
        b"/Tx BMC q BT /Body "
        + _numbers(size)
        + b" Tf "
        + _colour(style.colour)
        + b" 1 0 0 1 "
        + _numbers(x, y)
        + b" Tm <"
        + codes.hex().encode()
        + b"> Tj ET Q EMC"
    )


def appearance(
    widget: Widget, rows: list[AppearanceStream], style: TextStyle, value: str, *, written: bool
) -> TextStream:
    """Build from the input. On reopen return the actual selected stream."""
    assert isinstance(widget.rect, Rect) and isinstance(widget.annotation_flags, int)
    if (
        widget.states is not None
        or widget.state is not None
        or widget.annotation_flags & (1 | 2 | 32)
    ):
        raise FillFailedError(detail="hidden or state-dependent text widget")
    width, height = round(widget.rect.width, 6), round(widget.rect.height, 6)
    if not (0 < width <= 100000 and 0 < height <= 100000):
        raise FillFailedError(detail="unsupported text rectangle")
    bs = widget.border
    if isinstance(bs, Unknown) or (bs and bs.style and bs.style.raw != b"S"):
        raise FillFailedError(detail="unsupported text border")
    if isinstance(widget.border_colour, Unknown) or isinstance(widget.background_colour, Unknown):
        raise FillFailedError(detail="unknown text decoration")
    has_border = widget.border_colour is not None and bool(widget.border_colour.components)
    border = bs.width if bs and bs.width is not None else float(has_border)
    if border * 2 >= min(width, height):
        raise FillFailedError(detail="text border fills the rectangle")
    stroke = style.strokes.get((widget.ref.object_number, widget.ref.generation))
    if not rows and widget.appearance is None and not written:
        before = _frame(widget, width, height, border)
    else:
        if len(rows) != 1:
            raise FillFailedError(detail="expected one normal text appearance")
        row = rows[0]
        if (
            row.ref is None
            or row.state is not None
            or row.matrix not in (None, Matrix(1, 0, 0, 1, 0, 0))
            or not isinstance(row.bbox, Rect)
            or row.bbox.x0 != 0
            or row.bbox.y0 != 0
            or not isinstance(row.data, bytes)
            or widget.appearance
            != AnnotationAppearance(ref=row.ref, bbox=row.bbox, matrix=row.matrix)
        ):
            raise FillFailedError(detail="unverifiable normal text appearance")
        if written:
            return TextStream(row.bbox.width, row.bbox.height, row.data, stroke)
        if stroke is None:
            before = _decoration(row.data)
        else:
            if len(row.data) > 65536:
                raise FillFailedError(detail="text appearance exceeds 64 KiB")
            before, line_width = _named_border(row.data, stroke, row.bbox)
            border = max(border, line_width)
        if before.strip():
            # Keep the coordinate system of painted art. Without decoration
            # the new appearance can use the widget's exact dimensions.
            if abs(row.bbox.width - width) > 0.1 or abs(row.bbox.height - height) > 0.1:
                raise FillFailedError(detail="text appearance does not fit the widget")
            width, height = row.bbox.width, row.bbox.height
    data = before + _span(value, style, width, height, border)
    if len(data) > 65536:
        raise FillFailedError(detail="text appearance exceeds 64 KiB")
    return TextStream(width, height, data, stroke)
