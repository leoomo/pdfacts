"""Facts pdfacts computes itself, made without their constructors' checks
(pdfacts.core.made; ROADMAP.md, M4b).

Every fact the text reader makes must be one its public constructor makes
from the same values: equal, of the same repr, and passing every check. The
inputs are constructed; the reference is the constructor itself.
"""

from __future__ import annotations

import dataclasses
import math
import random
import sys
from decimal import Decimal
from pathlib import Path

import pytest

import pdfacts
from pdfacts.backends.protocols import ContentGlyph, TextCharacter
from pdfacts.core.geometry import Point, Quad, Rect
from pdfacts.core.made import finite_point, made, maker, point, quad, rect
from pdfacts.core.refs import GlyphRef
from pdfacts.core.text_rules import TextRules
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.text.glyphs import Glyph, content_glyphs_of, glyphs_of
from pdfacts.text.layout import Line, Word, words_and_lines

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build, stream  # noqa: E402


def rechecked(value):
    """`value` made again through the public constructors, all the way down."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields = {f.name: rechecked(getattr(value, f.name)) for f in dataclasses.fields(value)}
        return type(value)(**fields)
    if isinstance(value, tuple):
        return tuple(rechecked(item) for item in value)
    return value


def assert_as_constructed(facts) -> None:
    for fact in facts:
        again = rechecked(fact)
        assert again == fact
        assert repr(again) == repr(fact)


# --- the constructors of pdfacts.core.made -------------------------------------------


def test_point_is_the_constructors():
    assert point(1.5, -2.0) == Point(1.5, -2.0)
    assert repr(point(-0.0, 3.0)) == repr(Point(-0.0, 3.0)) == "Point(x=0.0, y=3.0)"


def test_finite_point_is_the_constructors_for_what_is_finite():
    found = finite_point(1.5, -2.0)
    assert type(found) is Point
    assert (found.x, found.y) == (1.5, -2.0)
    assert found == Point(1.5, -2.0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        found.x = 3.0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("x", "y", "written"),
    [
        (-0.0, 3.0, "Point(x=0.0, y=3.0)"),
        (3.0, -0.0, "Point(x=3.0, y=0.0)"),
        (-0.0, -0.0, "Point(x=0.0, y=0.0)"),
    ],
)
def test_finite_point_turns_negative_zero_into_zero_as_the_constructor(x, y, written):
    assert repr(finite_point(x, y)) == repr(Point(x, y)) == written


@pytest.mark.parametrize("bad", [math.inf, -math.inf, math.nan])
@pytest.mark.parametrize("where", ["x", "y"])
def test_point_refuses_what_is_not_finite_as_the_constructor(bad, where):
    values = {"x": 1.0, "y": 1.0, where: bad}
    with pytest.raises(ValueError) as checked:
        Point(**values)
    with pytest.raises(ValueError) as unchecked:
        point(**values)
    assert str(unchecked.value) == str(checked.value)


def test_rect_puts_the_corners_in_order_as_the_constructor():
    assert rect(5.0, 7.0, 1.0, -0.0) == Rect(5.0, 7.0, 1.0, -0.0)
    assert repr(rect(5.0, 7.0, 1.0, -0.0)) == repr(Rect(5.0, 7.0, 1.0, -0.0))


@pytest.mark.parametrize("where", ["x0", "y0", "x1", "y1"])
def test_rect_refuses_what_is_not_finite_as_the_constructor(where):
    values = {"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0, where: math.inf}
    with pytest.raises(ValueError) as checked:
        Rect(**values)
    with pytest.raises(ValueError) as unchecked:
        rect(**values)
    assert str(unchecked.value) == str(checked.value)


def test_quad_and_made_hold_every_field():
    corners = [Point(float(i), float(-i)) for i in range(4)]
    assert quad(*corners) == Quad(*corners)
    ref = made(GlyphRef, page_index=2, glyph_index=5, rules=TextRules.V1)
    assert ref == GlyphRef(page_index=2, glyph_index=5, rules=TextRules.V1)
    assert repr(ref) == repr(GlyphRef(page_index=2, glyph_index=5, rules=TextRules.V1))


def test_a_maker_takes_every_field_in_order():
    make = maker(GlyphRef)
    ref = GlyphRef(page_index=2, glyph_index=5, rules=TextRules.V2)
    assert make(2, 5, TextRules.V2) == ref
    assert repr(make(2, 5, TextRules.V2)) == repr(ref)
    for values in ((), (2, 5), (2, 5, TextRules.V2, None)):
        with pytest.raises(ValueError, match="zip"):
            make(*values)


def test_a_fact_made_without_checks_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        point(1.0, 2.0).x = 3.0  # type: ignore[misc]


# --- the text reader's facts ---------------------------------------------------------


def character(rng: random.Random, x: float, y: float, matrix, size: float) -> TextCharacter:
    code = rng.choice([0x20, 0x41, 0x61, 0xE4, 0x2D, 0xFB01])
    return TextCharacter(
        code=code,
        map_error=rng.random() < 0.05,
        origin=(x, y) if rng.random() > 0.03 else None,
        matrix=matrix,
        font_size=size,
        loose_box=(x - 0.2, y - 2.0, x + 5.0, y + 7.0) if rng.random() > 0.03 else None,
        ascent=0.9 if rng.random() > 0.03 else None,
        descent=-0.2,
        render_mode=rng.choice([0, 0, 0, 3, 7, None]),
        hyphen=rng.choice([False, False, True, None]),
    )


@pytest.mark.parametrize("seed", range(40))
def test_glyphs_words_and_lines_are_as_constructed(seed):
    """Lines of characters at angles, with negative zero, unknown values and
    characters drawn at one origin, as the reader's rules meet them."""
    rng = random.Random(seed)
    angle = rng.choice([0.0, 90.0, 180.0, 270.0, 0.5, 33.0])
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    size = rng.choice([1.0, 7.5, 12.0, -10.0])
    matrix = (c, s, -s, c, 0.0, 0.0)
    characters = []
    for line in range(rng.randint(1, 4)):
        x, y = -0.0, 700.0 - 14.0 * line
        for _ in range(rng.randint(1, 30)):
            characters.append(character(rng, x, y, matrix, size))
            if rng.random() > 0.1:
                x += rng.choice([0.0, 5.0, 5.2, 9.0, 40.0])
    rotation = rng.choice([0, 90, 180, 270])
    glyphs = glyphs_of(seed % 3, rotation, characters)
    words, lines = words_and_lines(seed % 3, glyphs)
    assert_as_constructed(glyphs)
    assert_as_constructed(words)
    assert_as_constructed(lines)
    assert all(type(g) is Glyph for g in glyphs)
    assert all(type(w) is Word for w in words) and all(type(x) is Line for x in lines)


def content_glyph(matrix, width=0.5) -> ContentGlyph:
    return ContentGlyph(
        text="A",
        text_invalid=False,
        matrix=matrix,
        width=width,
        ascent=0.9,
        descent=-0.2,
        heights_invalid=None,
        render_mode=0,
        font_name=b"Helvetica",
        fill_alpha=1.0,
        stroke_alpha=1.0,
    )


@pytest.mark.parametrize(("width", "left", "right"), [(0.5, 20, 25), (-0.5, 15, 20), (0, 20, 20)])
def test_horizontal_box_from_signed_advance(width, left, right):
    code = content_glyph((10.0, 0.0, 0.0, 10.0, 20.0, 30.0), width)
    (glyph,) = content_glyphs_of(2, 0, [code])
    assert glyph.ref == GlyphRef(page_index=2, glyph_index=0, rules=TextRules.V2)
    assert glyph.quad == Quad(Point(left, 28), Point(right, 28), Point(right, 39), Point(left, 39))


@pytest.mark.parametrize(("e", "f"), [(-0.0, 5.0), (5.0, -0.0), (-0.0, -0.0)])
@pytest.mark.parametrize(
    "turn", [(1.0, 0.0, 0.0, 1.0), (-1.0, 0.0, 0.0, -1.0), (0.0, 1.0, -1.0, 0.0)]
)
def test_a_content_glyph_at_negative_zero_is_as_constructed(e, f, turn):
    """The origin, whose -0.0 is 0.0 as the constructor makes it; no corner can be -0.0."""
    (glyph,) = content_glyphs_of(0, 0, [content_glyph((*turn, e, f))])
    assert glyph.origin == Point(e, f)
    assert repr(glyph.origin) == repr(Point(e, f))
    assert isinstance(glyph.quad, Quad)
    assert_as_constructed([glyph])


@pytest.mark.parametrize(
    "changed",
    [
        {"origin": (math.inf, 0.0)},
        {"origin": (0.0, math.nan)},
        # With no matrix there is no box to compute, so only the origin is checked.
        {"origin": (math.inf, 0.0), "matrix": None},
        {"origin": (0.0, math.nan), "matrix": None},
        # The far end of the box lies beyond what a float holds.
        {"origin": (-1.7e308, 0.0), "loose_box": (1.7e308, -2.0, 1.7e308, 7.0)},
    ],
    ids=[
        "an infinite origin",
        "an origin that is not a number",
        "an infinite origin and no box",
        "an origin that is not a number and no box",
        "a box beyond a float",
    ],
)
def test_what_pdfium_gives_beyond_a_float_is_unknown(changed):
    """No Point is made of it, and no ValueError goes to the caller (#235)."""
    values = {
        "code": 0x41,
        "map_error": False,
        "hyphen": False,
        "origin": (0.0, 0.0),
        "matrix": (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        "font_size": 10.0,
        "loose_box": (0.0, -2.0, 5.0, 7.0),
        "ascent": 0.9,
        "descent": -0.2,
        "render_mode": 0,
    }
    (glyph,) = glyphs_of(0, 0, [TextCharacter(**{**values, **changed})])
    beyond = Unknown(UnknownReason.UNREADABLE, "the glyph lies beyond what a float holds")
    assert glyph.quad == beyond
    if "loose_box" not in changed:
        assert glyph.origin == beyond
    assert_as_constructed([glyph])


def page(content: bytes, rotate: int = 0) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Rotate %d"
            b" /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>" % rotate,
            4: stream(content),
            5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
        1,
    )


@pytest.mark.parametrize(
    "content",
    [
        b"BT /F1 12 Tf 10 250 Td (Two words) Tj 0 -14 Td (and a line) Tj ET",
        b"BT /F1 9 Tf 0 1 -1 0 150 20 Tm (turned) Tj ET",
        b"BT /F1 10 Tf 2 Tc 30 Tz 0 0 Td (spaced out) Tj ET",
        b"BT /F1 11 Tf 20 100 Td [(W) 120 (ave) -300 (gap)] TJ ET",
        b"BT /F1 0.5 Tf -0 -0 Td (tiny at zero) Tj ET",
    ],
)
@pytest.mark.parametrize("rotate", [0, 90])
def test_what_the_reader_gives_is_as_constructed(content, rotate):
    with pdfacts.open(page(content, rotate)) as document:
        found = pdfacts.glyphs(document, 0)
        assert found
        assert_as_constructed(found)
        assert_as_constructed(pdfacts.words(document, 0))
        assert_as_constructed(pdfacts.lines(document, 0))


@pytest.mark.parametrize("seed", range(20))
def test_a_glyph_is_the_same_whatever_was_shown_before_it(seed):
    """What the glyphs of a string share is not taken for the next string's."""
    rng = random.Random(seed)
    one = Decimal(1)
    alphas = [one, Decimal("0.5"), Decimal(0), Decimal("1e-400"), ("not-read", "a soft mask")]
    codes = [
        ContentGlyph(
            text=rng.choice(["A", " ", None]),
            text_invalid=False,
            matrix=(*rng.choice(LINEAR), rng.choice([1.0, inf]), 7.0),
            width=rng.choice([0.5, -0.25]),
            ascent=rng.choice([0.9, 0.7, None]),
            descent=rng.choice([-0.2, 0.7]),
            heights_invalid=rng.choice([None, None, "the heights"]),
            render_mode=rng.choice([0, 1, 2, 3, 9]),
            fill_alpha=rng.choice(alphas),
            stroke_alpha=rng.choice(alphas),
            font_name=rng.choice([b"One", b"Two", None, ("invalid-in-file", "no name")]),
        )
        for _ in range(300)
    ]
    glyphs = content_glyphs_of(0, 90, codes)
    assert [glyph.ref.glyph_index for glyph in glyphs] == list(range(300))
    for glyph, code in zip(glyphs, codes, strict=True):
        (alone,) = content_glyphs_of(0, 90, [code])
        assert dataclasses.replace(alone, ref=glyph.ref) == glyph


inf = math.inf
LINEAR = [
    (10.0, 0.0, 0.0, 10.0),
    (10.0, 0.0, 0.0, 12.0),
    (10.0, 0.0, 3.0, 10.0),
    (0.0, 10.0, -10.0, 0.0),
    (0.0, 0.0, 0.0, 10.0),
    (inf, 0.0, 0.0, 10.0),
]
