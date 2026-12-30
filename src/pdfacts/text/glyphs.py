"""Glyphs: what one place of a page's text draws, made from the characters PDFium reads.

docs/conventions.md, "Glyphs, words and lines", states the rules in prose;
each is pinned by a test on constructed values. Every coordinate is in user
space.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, fields
from decimal import Decimal

from pdfacts.backends.protocols import ContentGlyph, TextCharacter, TextPaint
from pdfacts.core.geometry import DisplayColour, Point, Quad, _finite_float
from pdfacts.core.made import finite_point, made, maker, quad
from pdfacts.core.refs import GlyphRef, _is_int
from pdfacts.core.strings import Name, decode_name
from pdfacts.core.text_rules import TextRules
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.text.angles import degrees_of

# The baseline of an upright glyph runs left to right as the page is shown,
# within this many degrees.
UPRIGHT_DEGREES = 1.0

_UNREADABLE = UnknownReason.UNREADABLE
_INVALID = UnknownReason.INVALID
_NOT_READ = UnknownReason.NOT_READ

_BEYOND = Unknown(_UNREADABLE, "the glyph lies beyond what a float holds")
_NO_EXTENT = Unknown(_UNREADABLE, "the glyph matrix has no extent")

# The alphas where the glyph's rule set does not read them (TextRules.V1):
# one Unknown object, shared by every glyph of the rule set.
_ALPHAS_NOT_READ = Unknown(_NOT_READ, "the glyph's rule set does not read the alphas")
# Likewise the name of the font and the fill colour.
_FONT_NOT_READ = Unknown(_NOT_READ, "the glyph's rule set does not read the font's name")
_COLOUR_NOT_READ = Unknown(_NOT_READ, "the glyph's rule set does not read the fill colour")

_NO_COLOUR = Unknown(_UNREADABLE, "PDFium gives no colour")
_UNPAIRED = Unknown(
    UnknownReason.ENGINES_DISAGREE, "PDFium does not make the text QPDF's tokens show"
)

# Below it a number above 0 comes near what a float holds as 0.
_LEAST_ALPHA = Decimal("1e-300")

# The render modes that fill nothing, and that stroke nothing (ISO 32000-1,
# Table 106).
_NO_FILL = (1, 3, 5, 7)
_NO_STROKE = (0, 3, 4, 7)


def _known(value: object, kinds: tuple[type, ...], name: str) -> None:
    if isinstance(value, Unknown):
        return
    if not isinstance(value, kinds):
        allowed = " or ".join(kind.__name__ for kind in kinds)
        raise TypeError(f"{name} must be {allowed} or Unknown, not {type(value).__name__}")


def _text(value: object, name: str) -> None:
    _known(value, (str,), name)
    if isinstance(value, str) and not value:
        raise ValueError(f"{name} is not empty")


@dataclass(frozen=True, slots=True, kw_only=True)
class Glyph:
    """What one place of a page's text draws: a character PDFium reads from the
    content, or several it gives at one origin, a ligature it expanded.

    - `ref`: The page, the place in the content order and the rule set that
      counts it.
    - `text`: The characters as the font or PDFium maps the code, with
      `TextRules.V1` U+0002 for a hyphen at the end of a line; unknown where
      no character is found for a code.
    - `origin`: Where the glyph begins on the baseline, in user space.
    - `direction`: The angle of the baseline, in degrees counterclockwise from
      the x axis, from 0 up to 360.
    - `size`: The font size across the baseline, in user space.
    - `quad`: The advance box, a quadrilateral, its corners in the order: the start of the
      baseline at the descent, its end at the descent, its end at the ascent,
      its start at the ascent; known only where the origin, the direction and
      the size are.
    - `upright`: Whether the baseline runs left to right as the page is shown,
      within one degree; known only where the direction is.
    - `render_mode`: 0 to 7 as `Tr` sets it; 3 and 7 paint nothing.
    - `hyphen`: Whether it is a hyphen at the end of a line: as PDFium says
      with `TextRules.V1`; a hyphen that nothing but white space follows on
      its line with `V2` and `V3`.
    - `fill_alpha`, `stroke_alpha`: From 0 to 1, the alpha constants the glyph
      is filled and stroked with, times those of the transparency groups it is
      drawn in; None where the render mode does not fill or not stroke.
      They are not the opacity of the text on the page: a pattern, the
      content of a Type 3 glyph and what lies over the text are not looked at.
    - `font_name`: The `/BaseFont` of the font as the file writes it, a
      subset's prefix included. None where the font has none.
    - `fill_colour`: The colour the content fills the glyph with, as PDFium
      converts it for display, the way of `Path.fill_colour`. None where the
      render mode does not fill, unknown on a page that sets a pattern colour.

    `TextRules.V1` does not read the alphas, the font's name and the colour:
    they are unknown, `not-read`.
    """

    ref: GlyphRef
    text: str | Unknown
    origin: Point | Unknown
    direction: float | Unknown
    size: float | Unknown
    quad: Quad | Unknown
    upright: bool | Unknown
    render_mode: int | Unknown
    hyphen: bool | Unknown
    fill_alpha: float | None | Unknown = _ALPHAS_NOT_READ
    stroke_alpha: float | None | Unknown = _ALPHAS_NOT_READ
    font_name: Name | None | Unknown = _FONT_NOT_READ
    fill_colour: DisplayColour | None | Unknown = _COLOUR_NOT_READ

    def __post_init__(self) -> None:
        if not isinstance(self.ref, GlyphRef):
            raise TypeError(f"ref must be a GlyphRef, not {type(self.ref).__name__}")
        _text(self.text, "text")
        _known(self.origin, (Point,), "origin")
        _known(self.quad, (Quad,), "quad")
        _known(self.upright, (bool,), "upright")
        _known(self.hyphen, (bool,), "hyphen")
        for name in ("direction", "size"):
            value = getattr(self, name)
            if not isinstance(value, Unknown):
                object.__setattr__(self, name, _finite_float(value, name))
        if not isinstance(self.direction, Unknown) and not 0 <= self.direction < 360:
            raise ValueError(f"direction is from 0 up to 360, not {self.direction}")
        if not isinstance(self.size, Unknown) and self.size <= 0:
            raise ValueError(f"size is above 0, not {self.size}")
        if not isinstance(self.render_mode, Unknown):
            if not _is_int(self.render_mode):
                raise TypeError(
                    f"render_mode must be an int or Unknown, not {type(self.render_mode).__name__}"
                )
            if not 0 <= self.render_mode <= 7:
                raise ValueError(f"render_mode is 0 to 7, not {self.render_mode}")
        if self.font_name is not None:
            _known(self.font_name, (Name,), "font_name")
        if self.fill_colour is not None:
            _known(self.fill_colour, (DisplayColour,), "fill_colour")
        for name in ("fill_alpha", "stroke_alpha"):
            value = getattr(self, name)
            if value is None or isinstance(value, Unknown):
                continue
            alpha = _finite_float(value, name)
            if not 0 <= alpha <= 1:
                raise ValueError(f"{name} is from 0 to 1, not {alpha}")
            object.__setattr__(self, name, alpha)
        if not isinstance(self.render_mode, Unknown):
            for name, paints in (
                ("fill_alpha", self.render_mode not in _NO_FILL),
                ("stroke_alpha", self.render_mode not in _NO_STROKE),
                ("fill_colour", self.render_mode not in _NO_FILL),
            ):
                value = getattr(self, name)
                if paints and value is None:
                    raise ValueError(
                        f"{name} is None only where the render mode paints nothing with it"
                    )
                if not paints and isinstance(value, float | DisplayColour):
                    raise ValueError(f"{name} is known only where the render mode paints with it")
        if isinstance(self.direction, Unknown) and not isinstance(self.upright, Unknown):
            raise ValueError("upright follows from the direction, which is unknown")
        if not isinstance(self.quad, Unknown) and any(
            isinstance(v, Unknown) for v in (self.origin, self.direction, self.size)
        ):
            raise ValueError("the quad follows from the origin, the direction and the size")


def glyphs_of(
    page_index: int, rotation: int, characters: Sequence[TextCharacter]
) -> tuple[Glyph, ...]:
    """The page's glyphs from its characters in content order.

    Characters one after another at one origin are one glyph, unless one of
    them is white space: a glyph of white space stands alone. `rotation` is
    the page's, 0, 90, 180 or 270, for whether a glyph is upright.
    """
    clusters: list[list[TextCharacter]] = []
    for character in characters:
        if (
            clusters
            and character.origin is not None
            and character.origin == clusters[-1][0].origin
            and not _space(character)
            and not any(_space(c) for c in clusters[-1])
        ):
            clusters[-1].append(character)
        else:
            clusters.append([character])
    return tuple(
        _glyph(page_index, index, rotation, cluster) for index, cluster in enumerate(clusters)
    )


def _space(character: TextCharacter) -> bool:
    """White space as str.isspace() takes it, of a code PDFium maps."""
    return character.map_error is False and chr(character.code).isspace()


def _text_of(cluster: list[TextCharacter]) -> str | Unknown:
    if any(c.map_error is not False for c in cluster):
        return Unknown(_UNREADABLE, "PDFium finds no character for a code")
    units = "".join(chr(c.code) for c in cluster)
    try:
        # PDFium gives a character beyond U+FFFF as the two halves of a
        # surrogate pair, at one origin.
        return units.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
    except UnicodeDecodeError:
        return Unknown(_UNREADABLE, "PDFium gives half of a surrogate pair")


def _glyph(page_index: int, index: int, rotation: int, cluster: list[TextCharacter]) -> Glyph:
    first = cluster[0]
    origin: Point | Unknown
    if first.origin is None:
        origin = Unknown(_UNREADABLE, "PDFium gives no origin")
    elif all(map(math.isfinite, first.origin)):
        origin = finite_point(*first.origin)
    else:
        origin = _BEYOND
    direction, size, along, across = _frame(first)
    box: Quad | Unknown
    if isinstance(origin, Unknown) or isinstance(along, Unknown):
        box = origin if isinstance(origin, Unknown) else along
    elif isinstance(across, Unknown):
        box = across
    elif any(c.loose_box is None for c in cluster):
        box = Unknown(_UNREADABLE, "PDFium gives no box")
    elif first.ascent is None or first.descent is None:
        box = Unknown(_UNREADABLE, "PDFium gives no ascent or descent of the font")
    else:
        box = _box(origin, along, across, size, cluster, first.ascent, first.descent)
    upright: bool | Unknown = direction
    if not isinstance(direction, Unknown):
        shown = (direction - rotation) % 360
        upright = min(shown, 360 - shown) <= UPRIGHT_DEGREES
    render_mode: int | Unknown = (
        first.render_mode
        if first.render_mode is not None
        else Unknown(_UNREADABLE, "PDFium gives no render mode")
    )
    hyphen: bool | Unknown = any(c.hyphen for c in cluster)
    if any(c.hyphen is None for c in cluster):
        hyphen = Unknown(_UNREADABLE, "PDFium does not say whether it is a line-end hyphen")
    return made(
        Glyph,
        ref=made(GlyphRef, page_index=page_index, glyph_index=index, rules=TextRules.V1),
        text=_text_of(cluster),
        origin=origin,
        direction=direction,
        size=size,
        quad=box,
        upright=upright,
        render_mode=render_mode,
        hyphen=hyphen,
        fill_alpha=_ALPHAS_NOT_READ,
        stroke_alpha=_ALPHAS_NOT_READ,
        font_name=_FONT_NOT_READ,
        fill_colour=_COLOUR_NOT_READ,
    )


def _frame(
    character: TextCharacter,
) -> tuple[
    float | Unknown, float | Unknown, tuple[float, float] | Unknown, tuple[float, float] | Unknown
]:
    """The direction in degrees, the size across the baseline, the unit
    vector along the baseline, and the signed unit vector across it, of the
    glyph matrix: PDFium's matrix scaled by the font size. Across is the
    image of text space's ascent, turned the way a font size below 0 turns
    the baseline, so a mirror and a turn of the same advance keep their
    ascents on opposite sides."""
    if character.matrix is None or character.font_size is None:
        why = Unknown(_UNREADABLE, "PDFium gives no matrix or no font size")
        return why, why, why, why
    a, b, c, d = character.matrix[:4]
    sign = 1.0 if character.font_size > 0 else -1.0
    length = math.hypot(a, b)
    area = abs(a * d - b * c)
    if not (math.isfinite(length) and math.isfinite(area) and math.isfinite(character.font_size)):
        return _BEYOND, _BEYOND, _BEYOND, _BEYOND
    size = abs(character.font_size) * area / length if length else 0.0
    if size == 0:
        return _NO_EXTENT, _NO_EXTENT, _NO_EXTENT, _NO_EXTENT
    if not math.isfinite(size):
        return _BEYOND, _BEYOND, _BEYOND, _BEYOND
    unit = (sign * a / length, sign * b / length)
    # The signed transverse axis: the perpendicular of the baseline, turned
    # round where the matrix's area is negative, for the ascent lies on the
    # side the handedness of the matrix names.
    transverse = (-unit[1], unit[0]) if a * d - b * c >= 0 else (unit[1], -unit[0])
    return degrees_of(*unit), size, unit, transverse


def _box(
    origin: Point,
    along: tuple[float, float],
    across: tuple[float, float],
    size: float | Unknown,
    cluster: list[TextCharacter],
    ascent: float,
    descent: float,
) -> Quad | Unknown:
    """The advance box: along the baseline, the extent of PDFium's loose
    boxes; across, the descent and the ascent of the font at the glyph's
    size, on the sides the signed transverse axis names."""
    assert not isinstance(size, Unknown)
    ux, uy = along
    corners = [
        (x, y)
        for c in cluster
        for x in (c.loose_box[0], c.loose_box[2])  # type: ignore[index]
        for y in (c.loose_box[1], c.loose_box[3])  # type: ignore[index]
    ]
    projected = [(x - origin.x) * ux + (y - origin.y) * uy for x, y in corners]
    start, end = min(projected), max(projected)
    low, high = descent * size, ascent * size
    vx, vy = across
    places = [
        (origin.x + u * ux + v * vx, origin.y + u * uy + v * vy)
        for u, v in ((start, low), (end, low), (end, high), (start, high))
    ]
    if not all(math.isfinite(z) for place in (*corners, *places) for z in place):
        return _BEYOND
    return quad(*(finite_point(x, y) for x, y in places))


# --- TextRules.V2 ---------------------------------------------------------------------


def content_glyphs_of(page_index: int, rotation: int, codes: Sequence[ContentGlyph]) -> list[Glyph]:
    """The page's glyphs of TextRules.V2: one for each code the content
    shows, in content order, white space included (docs/conventions.md,
    "Glyphs, words and lines"). Whether a glyph is a hyphen at the end of its
    line follows from the lines; it is False here, and the reader sets it, as
    it does the fill colour (set_fill_colours).
    """
    # One Name for a font's glyphs, which are given one object of its bytes.
    names: dict[int, Name | Unknown | None] = {}
    glyphs = []
    # What the glyphs of one shown string have in common is worked out for the
    # first of them: the linear part of the matrix gives `turn`, the render mode
    # and the alphas give `paint`.
    linear = turn = mode = fill = stroke = paint = None
    for index, code in enumerate(codes):
        a, b, c, d, e, f = code.matrix
        if turn is None or linear != (a, b, c, d):
            linear = (a, b, c, d)
            turn = _turn(a, b, c, d, rotation)
        if (
            paint is None
            or code.render_mode != mode
            or code.fill_alpha is not fill
            or code.stroke_alpha is not stroke
        ):
            mode, fill, stroke = code.render_mode, code.fill_alpha, code.stroke_alpha
            paint = _paint(mode, fill, stroke)
        written = code.font_name
        if id(written) not in names:
            names[id(written)] = (
                decode_name(written)
                if isinstance(written, bytes)
                else written and Unknown(UnknownReason(written[0]), written[1])
            )
        text: str | Unknown
        if code.text_invalid:
            text = _NOT_UTF_16
        else:
            text = code.text or _NO_TEXT
        origin = finite_point(e, f) if math.isfinite(e) and math.isfinite(f) else _BEYOND
        direction, size, upright, along, length, across = turn
        box: Quad | Unknown
        if isinstance(size, Unknown):
            box = size
        elif isinstance(origin, Unknown):
            box = origin
        else:
            box = _content_box(origin, along, across, size, code.width * length, code)
        render_mode, fill_alpha, stroke_alpha = paint
        glyphs.append(
            _make_glyph(
                _make_ref(page_index, index, TextRules.V2),
                text,
                origin,
                direction,
                size,
                box,
                upright,
                render_mode,
                False,
                fill_alpha,
                stroke_alpha,
                names[id(written)],
                _COLOUR_NOT_READ,
            )
        )
    return glyphs


def set_fill_colours(
    glyphs: Sequence[Glyph],
    shows: Sequence[tuple[int, float, float]],
    paints: Sequence[TextPaint] | Unknown,
) -> None:
    """Give glyphs no caller has yet the colour PDFium fills them with.

    `shows` are the operators that show the glyphs, `paints` what PDFium makes
    of them. They are taken one by one, and each pair has to begin at the same
    place; else no colour of the page is known."""
    if not isinstance(paints, Unknown) and not (
        len(paints) == len(shows)
        and all(_same_place(glyphs, show, paint) for show, paint in zip(shows, paints, strict=True))
    ):
        paints = _UNPAIRED
    ends = [first for first, _, _ in shows[1:]] + [len(glyphs)]
    for position, ((first, _, _), end) in enumerate(zip(shows, ends, strict=True)):
        colour: DisplayColour | Unknown
        if isinstance(paints, Unknown):
            colour = paints
        elif (channels := paints[position].fill_colour) is None:
            colour = _NO_COLOUR
        else:
            colour = DisplayColour(*channels)
        for glyph in glyphs[first:end]:
            mode = glyph.render_mode
            if isinstance(mode, Unknown):
                filled = mode
            else:
                filled = None if mode in _NO_FILL else colour
            object.__setattr__(glyph, "fill_colour", filled)


def _same_place(glyphs: Sequence[Glyph], show: tuple[int, float, float], paint: TextPaint) -> bool:
    """Whether the text begins at one place. PDFium cuts the widths of a font to
    whole thousandths, so that text placed by the text before it lies up to a
    thousandth of the size further back for each code of that (measured): a
    tenth of the size is allowed. PDFium's 32-bit floats need a distance for
    small text too."""
    first = show[0]
    size = glyphs[first].size if first < len(glyphs) else 0.0
    allowed = 0.0 if isinstance(size, Unknown) else size / 10
    return paint.origin is not None and math.dist(show[1:], paint.origin) <= max(allowed, 2e-3)


# The fields of each, in their order.
_make_glyph = maker(Glyph)
_put_page, _put_index, _put_rules = (GlyphRef.__dict__[f.name].__set__ for f in fields(GlyphRef))


def _make_ref(page_index: int, index: int, rules: TextRules) -> GlyphRef:
    """A reference for each code, written as in maker without the loop."""
    ref = object.__new__(GlyphRef)
    _put_page(ref, page_index)
    _put_index(ref, index)
    _put_rules(ref, rules)
    return ref


_NOT_UTF_16 = Unknown(_INVALID, "the font's ToUnicode maps the code to bytes that are not UTF-16BE")
_NO_TEXT = Unknown(_UNREADABLE, "the font maps the code to no text")

type _Turn = tuple[
    float | Unknown,
    float | Unknown,
    bool | Unknown,
    tuple[float, float],
    float,
    tuple[float, float],
]


def _turn(a: float, b: float, c: float, d: float, rotation: int) -> _Turn:
    """What a glyph's matrix but for its translation says: the direction, the size
    and whether the glyph is upright; the unit vector along the baseline, the
    length there of one unit of text space, and the signed unit vector across
    it, the image of text space's ascent."""
    length = math.hypot(a, b)
    area = abs(a * d - b * c)
    if not (math.isfinite(length) and math.isfinite(area)):
        return _BEYOND, _BEYOND, _BEYOND, (0.0, 0.0), 0.0, _BEYOND
    # Two numbers above 0 can have a quotient that is 0, or infinite, to a float.
    size = area / length if length else 0.0
    if size == 0:
        return _NO_EXTENT, _NO_EXTENT, _NO_EXTENT, (0.0, 0.0), 0.0, _NO_EXTENT
    if not math.isfinite(size):
        return _BEYOND, _BEYOND, _BEYOND, (0.0, 0.0), 0.0, _BEYOND
    ux, uy = a / length, b / length
    direction = degrees_of(ux, uy)
    shown = (direction - rotation) % 360
    upright = min(shown, 360 - shown) <= UPRIGHT_DEGREES
    # The signed transverse axis: the perpendicular of the baseline, turned
    # round where the matrix's area is negative, for the ascent lies on the
    # side the handedness of the matrix names.
    transverse = (-uy, ux) if a * d - b * c >= 0 else (uy, -ux)
    return direction, size, upright, (ux, uy), length, transverse


def _paint(
    mode: int, fill: Decimal | tuple[str, str], stroke: Decimal | tuple[str, str]
) -> tuple[int | Unknown, float | None | Unknown, float | None | Unknown]:
    """The render mode, the fill alpha and the stroke alpha of a glyph."""
    render_mode: int | Unknown = mode
    if not 0 <= mode <= 7:
        render_mode = Unknown(_INVALID, "Tr sets a render mode ISO 32000-1 does not allow")
    return (
        render_mode,
        _glyph_alpha(fill, render_mode, render_mode not in _NO_FILL),
        _glyph_alpha(stroke, render_mode, render_mode not in _NO_STROKE),
    )


def _glyph_alpha(
    value: Decimal | tuple[str, str], mode: int | Unknown, paints: bool
) -> float | None | Unknown:
    """A glyph's alpha from the content's. What the render mode says comes
    first: a side it does not paint has no alpha, whatever the state holds."""
    if isinstance(mode, Unknown):
        return mode
    if not paints:
        return None
    if isinstance(value, tuple):
        return Unknown(UnknownReason(value[0]), value[1])
    if 0 < value < _LEAST_ALPHA:
        return Unknown(_UNREADABLE, "the alphas multiply to a number above 0 and below 1e-300")
    return float(value)


def _content_box(
    origin: Point,
    along: tuple[float, float],
    across: tuple[float, float],
    size: float,
    advance: float,
    code: ContentGlyph,
) -> Quad | Unknown:
    """From the origin to the advance along the baseline; across, from the
    descent to the ascent at the glyph's size, both scaled so that they span
    one em where they span less, on the sides the signed transverse axis
    names. Unknown where the font's heights are invalid."""
    if code.heights_invalid is not None:
        return Unknown(_INVALID, code.heights_invalid)
    if code.ascent is None or code.descent is None:
        return Unknown(_UNREADABLE, "the font gives no ascent or descent")
    span = code.ascent - code.descent
    if span <= 0:
        return Unknown(_INVALID, "the font's ascent is not above its descent")
    scale = 1.0 / span if span < 1 else 1.0
    low, high = code.descent * scale * size, code.ascent * scale * size
    start, end = (0.0, advance) if advance >= 0 else (advance, 0.0)
    ux, uy = along
    x, y = origin.x, origin.y
    if ux == 1.0 and uy == 0.0 and across == (0.0, 1.0):
        # Horizontal text has just two distinct coordinates on each axis.
        left, right, bottom, top = x + start, x + end, y + low, y + high
        if not all(map(math.isfinite, (left, right, bottom, top))):
            return _BEYOND
        return quad(
            finite_point(left, bottom),
            finite_point(right, bottom),
            finite_point(right, top),
            finite_point(left, top),
        )
    vx, vy = across
    # The corners, from the origin along the baseline and then across it.
    x0, y0, x1, y1 = x + start * ux, y + start * uy, x + end * ux, y + end * uy
    xs = (x0 + low * vx, x1 + low * vx, x1 + high * vx, x0 + high * vx)
    ys = (y0 + low * vy, y1 + low * vy, y1 + high * vy, y0 + high * vy)
    if not (all(map(math.isfinite, xs)) and all(map(math.isfinite, ys))):
        return _BEYOND
    return quad(*map(finite_point, xs, ys))
