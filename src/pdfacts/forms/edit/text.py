"""Plan one self-contained normal appearance without consulting a viewer."""

from __future__ import annotations

import math
import re
from bisect import bisect_left
from itertools import accumulate, pairwise

from pdfacts.annotation.appearances import AppearanceStream
from pdfacts.annotation.model import AnnotationAppearance
from pdfacts.backends.adobe_fonts import GLYPH_LIST, STANDARD_FONTS, WIN_ANSI_ENCODING
from pdfacts.backends.protocols import StrokeResources, TextStream, TextStyle
from pdfacts.core.errors import FillFailedError
from pdfacts.core.geometry import DeviceColour, Matrix, Rect
from pdfacts.core.values import Unknown
from pdfacts.forms.edit.choices import Selection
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


def _named_border(
    data: bytes, stroke: StrokeResources, box: Rect, *, multiline: bool, list_box: bool
) -> tuple[bytes, float]:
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
    rest, other = _decoration(data[end:], multiline=multiline, width=width, list_box=list_box)
    return data[:end] + rest, max(width, other)


_LIST_MARK = b"\n%pdfacts-list-1\n"
_BLUE = b"q 0.08 0.32 0.64 rg "
_HIGHLIGHT = re.compile(re.escape(_BLUE) + rb"(?:\d+(?:\.\d+)? ){4}re f Q\n")


def _decoration(
    data: bytes, *, multiline: bool, width: float = 1, list_box: bool = False
) -> tuple[bytes, float]:
    """Keep resource-independent path art before one final variable-text span."""
    bad = "unsupported decoration or variable text in the normal appearance"
    if len(data) > 65536:
        raise FillFailedError(detail=bad)
    start = end = None
    saved = []
    border = 0.0
    pos = 0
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
        if token == b"/Tx" and start is None and not saved and not operands:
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
            # Only our own marked list span can have these highlights
            # before its text. Other painted paths inside /Tx still fail.
            if list_box and data.startswith(_LIST_MARK, pos):
                pos += len(_LIST_MARK)
                while highlight := _HIGHLIGHT.match(data, pos):
                    pos = highlight.end()
        elif token == b"EMC" and inside and not in_text and not operands and not saved:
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
            if token == b"q":
                saved.append(width)
            elif token == b"Q":
                if not saved:
                    raise FillFailedError(detail=bad)
                width = saved.pop()
            elif multiline and token == b"w":
                width = float(operands[0])
                if not math.isfinite(width) or width < 0:
                    raise FillFailedError(detail=bad)
            elif multiline and token in (b"S", b"s", b"B", b"b"):
                # A painted frame can be wider than the widget's /BS.
                border = max(border, width)
        operands.clear()
    if saved or operands or inside or (start is not None and end is None):
        raise FillFailedError(detail=bad)
    if start is None:
        return data + b"\n", border
    return data[:start], border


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


def _encoded(value: str, style: TextStyle) -> tuple[bytes, list[int], int, int, int]:
    """Character codes, advances, bottom, top and extra side bearing in 1/1000 em."""
    font = style.embedded
    if font is not None:
        # Characters were checked as a batch. Identity-H maps each
        # two-byte code to the corresponding one-based CID.
        indices = [bisect_left(font.characters, char) for char in value]
        codes = b"".join((index + 1).to_bytes(2) for index in indices)
        widths = [font.widths[index] for index in indices]
        return codes, widths, font.bbox[1], font.bbox[3], font.overhang
    try:
        codes = value.encode("cp1252")
    except UnicodeEncodeError as error:
        raise FillFailedError(detail="text is outside WinAnsi") from error
    _, _, (left, bottom, _, top), metrics, _ = STANDARD_FONTS[style.font]
    widths = []
    for char, code in zip(value, codes, strict=True):
        glyph = WIN_ANSI_ENCODING[code]
        if glyph not in metrics or GLYPH_LIST.get(glyph) != char:
            raise FillFailedError(detail="the font cannot display a requested character")
        widths.append(metrics[glyph])
    return codes, widths, bottom, top, -left


def _units(value: str) -> list[int | None]:
    """End offsets into the printable characters. None ends a hard line."""
    ends = []
    offset = 0
    # After validation the only supported characters at or above U+3000
    # are Han and East Asian punctuation. Each can wrap independently.
    for token in re.findall(r"\r\n|[^ \r\n\u3000-\uffff]+|.", value, re.S):
        if token[0] in "\r\n":
            ends.append(None)
        else:
            offset += len(token)
            ends.append(offset)
    return ends


def _wrap(ends: list[int | None], offsets: list[int], room: int) -> list[tuple[int, int]]:
    """Greedily pack whole units. Split only runs wider than an empty line."""
    lines = []
    start = cursor = 0
    for end in ends:
        if end is None:
            lines.append((start, cursor))
            start = cursor
            continue
        if offsets[end] - offsets[start] > room:
            if cursor > start:
                lines.append((start, cursor))
                start = cursor
            if offsets[end] - offsets[start] > room:
                # Each individual glyph was checked against room already.
                for i in range(cursor, end):
                    if offsets[i + 1] - offsets[start] > room:
                        lines.append((start, i))
                        start = i
        cursor = end
    lines.append((start, cursor))
    return lines


def _multiline_span(
    value: str,
    style: TextStyle,
    width: float,
    height: float,
    border: float,
    ceiling: float = 12,
) -> bytes:
    printable = value.replace("\r", "").replace("\n", "")
    codes, widths, bottom, top, overhang = _encoded(printable, style)
    ends = _units(value)
    offsets = list(accumulate(widths, initial=0))
    widest = max(widths, default=0)
    padding = max(overhang, 200)
    box = top - bottom
    pitch = max(box, 1200)
    # Work in millionths of a user unit, the precision written by
    # _numbers. An exact fit at a thousandth must not lose a size step.
    inner_width = round((width - 2 * border - 0.1) * 1_000_000)
    inner_height = round((height - 2 * border - 0.1) * 1_000_000)

    def layout(size: float) -> list[tuple[int, int]] | None:
        # Compare integer advances in thousandths of an em. Keep the
        # original font box above and below every baseline, even blank ones.
        if size < 4:
            return None
        scale = round(size * 1_000_000)
        room = inner_width * 1000 // scale - 2 * padding
        if room < widest:
            return None
        lines = _wrap(ends, offsets, room)
        if (box + (len(lines) - 1) * pitch) * scale > inner_height * 1000:
            return None
        return lines

    size = style.size or ceiling
    lines = layout(size)
    if not style.size and lines is None:
        # Larger type can only reduce the available width in ems and
        # increase the required height. At most 13 more linear probes.
        lo, hi = 4000, round(ceiling * 1000) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            trial = layout(mid / 1000)
            if trial is None:
                hi = mid - 1
            else:
                lines, size = trial, mid / 1000
                lo = mid + 1
    if lines is None:
        raise FillFailedError(detail="the multiline text does not fit the widget")
    if not codes:
        return b"/Tx BMC EMC"
    size = round(size, 6)
    inset = border + padding * size / 1000
    stride = 2 if style.embedded is not None else 1
    data = bytearray(b"/Tx BMC q BT /Body " + _numbers(size) + b" Tf " + _colour(style.colour))
    for row, (start, end) in enumerate(lines):
        if start == end:
            continue
        advance = (offsets[end] - offsets[start]) * size / 1000
        x = inset + (width - 2 * inset - advance) * style.alignment / 2
        y = height - border - 0.05 - (top + row * pitch) * size / 1000
        shown = codes[start * stride : end * stride].hex().encode()
        data.extend(b" 1 0 0 1 " + _numbers(x, y) + b" Tm <" + shown + b"> Tj")
        if len(data) > 65536:
            raise FillFailedError(detail="text appearance exceeds 64 KiB")
    return bytes(data) + b" ET Q EMC"


def _span(
    value: str,
    style: TextStyle,
    width: float,
    height: float,
    border: float,
    multiline: bool,
    ceiling: float = 12,
) -> bytes:
    if style.embedded is None and (
        style.font not in STANDARD_FONTS or style.font in ("Symbol", "ZapfDingbats")
    ):
        raise FillFailedError(detail="unsupported text font")
    if not value:
        return b"/Tx BMC EMC"
    if len(value) > 4096 or (style.max_length is not None and len(value) > style.max_length):
        raise FillFailedError(detail="text exceeds /MaxLen or the 4096-character limit")
    if multiline:
        return _multiline_span(value, style, width, height, border, ceiling)
    codes, widths, bottom, top, overhang = _encoded(value, style)
    advance = sum(widths)
    # The entire font box includes the accents above the ascender. Leave
    # room for side bearings as well as the advances used for alignment.
    line = (top - bottom) / 1000
    padding = max(overhang / 1000, 0.2)
    available = min(
        (width - 2 * border - 0.1) / (advance / 1000 + 2 * padding),
        (height - 2 * border - 0.1) / line,
    )
    # The stored ceiling is already an exact thousandth, so the size is
    # the smaller of it and the floor of what fits: flooring the product
    # alone, without a round, keeps float noise just below a thousandth
    # from rounding the size above what fits.
    size = style.size or min(ceiling, math.floor(available * 1000) / 1000)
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


def _list_span(
    choice: Selection,
    style: TextStyle,
    width: float,
    height: float,
    border: float,
    ceiling: float = 12,
) -> bytes:
    """Whole rows, top down. The selection must fit one common viewport."""
    labels = choice.labels
    assert labels
    if style.embedded is None and (
        style.font not in STANDARD_FONTS or style.font in ("Symbol", "ZapfDingbats")
    ):
        raise FillFailedError(detail="unsupported list font")
    codes, widths, bottom, top, overhang = _encoded(choice.text, style)
    padding = max(overhang / 1000, 0.2)
    pitch = max(1.25, (top - bottom) / 1000 + 0.1)
    offsets = list(accumulate((len(s) for s in labels), initial=0))
    advances = [sum(widths[a:b]) / 1000 for a, b in pairwise(offsets)]
    first = choice.indices[0] if choice.indices else 0
    last = choice.indices[-1] if choice.indices else 0
    inner = height - 2 * border - 0.1
    available = min(
        (width - 2 * border - 0.1) / (max(advances) + 2 * padding),
        inner / (pitch * (last - first + 1)),
    )
    # The stored ceiling is already an exact thousandth, so the size is
    # the smaller of it and the floor of what fits: flooring the product
    # alone, without a round, keeps float noise just below a thousandth
    # from rounding the size above what fits.
    size = style.size or min(ceiling, math.floor(available * 1000) / 1000)
    if size < 4 or size > available:
        raise FillFailedError(detail="the list labels or selection do not fit the widget")
    step = pitch * size
    capacity = math.floor(inner / step + 1e-9)
    start = choice.viewport(capacity)
    if not start <= first <= last < start + capacity:
        raise FillFailedError(detail="list widgets cannot show the same selected rows")
    inset = border + padding * size
    selected = set(choice.indices)
    data = bytearray(b"/Tx BMC" + _LIST_MARK)
    lines = bytearray(b"q BT /Body " + _numbers(size) + b" Tf")
    stride = 2 if style.embedded is not None else 1
    for i in range(start, min(len(labels), start + capacity)):
        base = height - border - 0.05 - (i + 1 - start) * step
        if i in selected:
            data.extend(_BLUE + _numbers(border, base, width - 2 * border, step) + b" re f Q\n")
        x = inset + (width - 2 * inset - advances[i] * size) * style.alignment / 2
        y = base + (step - (top + bottom) * size / 1000) / 2
        shown = codes[stride * offsets[i] : stride * offsets[i + 1]]
        lines.extend(b" " + (b"1 g" if i in selected else _colour(style.colour)))
        lines.extend(b" 1 0 0 1 " + _numbers(x, y) + b" Tm <" + shown.hex().encode() + b"> Tj")
        if len(data) + len(lines) > 65536:
            raise FillFailedError(detail="list appearance exceeds 64 KiB")
    return bytes(data + lines) + b" ET Q EMC"


def appearance(
    widget: Widget,
    rows: list[AppearanceStream],
    style: TextStyle,
    value: str,
    *,
    multiline: bool,
    written: bool,
    choice: Selection | None = None,
    ceiling: float = 12,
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
    list_box = choice is not None and choice.labels is not None
    measure = multiline or choice is not None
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
            before, line_width = _decoration(row.data, multiline=measure, list_box=list_box)
        else:
            if len(row.data) > 65536:
                raise FillFailedError(detail="text appearance exceeds 64 KiB")
            before, line_width = _named_border(
                row.data, stroke, row.bbox, multiline=measure, list_box=list_box
            )
        border = max(border, line_width)
        if measure and 2 * border >= min(width, height):
            raise FillFailedError(detail="text border fills the rectangle")
        if before.strip():
            # Keep the coordinate system of painted art. Without decoration
            # the new appearance can use the widget's exact dimensions.
            if abs(row.bbox.width - width) > 0.1 or abs(row.bbox.height - height) > 0.1:
                raise FillFailedError(detail="text appearance does not fit the widget")
            width, height = row.bbox.width, row.bbox.height
    if choice is not None and choice.labels is not None:
        data = before + _list_span(choice, style, width, height, border, ceiling)
    else:
        # Leave space for a viewer's dropdown control at the right edge.
        room = width if choice is None else width - min(18, height)
        data = before + _span(value, style, room, height, border, multiline, ceiling)
    if len(data) > 65536:
        raise FillFailedError(detail="text appearance exceeds 64 KiB")
    return TextStream(width, height, data, stroke)
