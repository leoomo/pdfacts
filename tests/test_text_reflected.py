"""Reflected text: quads that keep the sign of the transverse axis (#651).

Every corner comes from the construction: the origin and the matrix from the
content or the constructed character, the advance from the font's width at
the size Tf sets, the ascent and descent from the font descriptor, and the
signed transverse axis from the matrix's y column turned the way the size
turns the baseline. Nothing is taken from PDFium's or pdfacts's output.
"""

import pytest

import pdfacts
import synthetic.builder as builder
from pdfacts.backends.protocols import TextCharacter
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.text.glyphs import glyphs_of
from synthetic.cases import _text_file

ORIGIN = (100.0, 200.0)
# The Gate font: widths of 1000, an ascent of 800 and a descent of -200, per
# mille of the size. At size 10 one glyph advances 10 and spans -2 to 8
# across the baseline.
ADVANCE = 10.0
ASCENT = 0.8
DESCENT = -0.2


def character(matrix, font_size=10.0, loose_box=None, origin=ORIGIN):
    """One constructed character of A, with the ascent and descent the font
    descriptor states and a loose box from the construction."""
    return TextCharacter(
        code=ord("A"),
        map_error=False,
        hyphen=False,
        origin=origin,
        matrix=matrix + origin,
        font_size=font_size,
        loose_box=loose_box,
        render_mode=0,
        ascent=ASCENT,
        descent=DESCENT,
    )


def axes(matrix, font_size=10.0):
    """The signed unit vectors of the construction: along the baseline, the
    image of text space's x axis turned by the sign of the size; across it,
    the image of its y axis turned the same way."""
    a, b, c, d = matrix
    sign = 1.0 if font_size > 0 else -1.0
    along_length = (a * a + b * b) ** 0.5
    across_length = (c * c + d * d) ** 0.5
    along = (sign * a / along_length, sign * b / along_length)
    normal = (sign * c / across_length, sign * d / across_length)
    return along, normal


def points(quad):
    """The four corners of a quad as plain tuples."""
    return tuple((corner.x, corner.y) for corner in (quad.p1, quad.p2, quad.p3, quad.p4))


def reflected(matrix, font_size=10.0, origin=ORIGIN, advance=ADVANCE):
    """The loose box of a reflected glyph, from the construction: the
    extent the advance and the signed axes give, as a rectangle. The sign
    of the size lives in the axes; the ascent and the descent scale by its
    magnitude."""
    along, normal = axes(matrix, font_size)
    magnitude = abs(font_size)
    low, high = DESCENT * magnitude, ASCENT * magnitude
    x, y = origin
    places = [
        (x + start * along[0] + side * normal[0], y + start * along[1] + side * normal[1])
        for (start, side) in ((0.0, low), (advance, low), (advance, high), (0.0, high))
    ]
    xs = [place[0] for place in places]
    ys = [place[1] for place in places]
    return (min(xs), min(ys), max(xs), max(ys))


def test_v1_non_reflected_text_is_unchanged():
    """The control: upright text keeps the quad it always had."""
    matrix = (1.0, 0.0, 0.0, 1.0)
    box = (100.0, 198.0, 110.0, 208.0)
    (glyph,) = glyphs_of(0, 0, [character(matrix, loose_box=box)])
    assert points(glyph.quad) == pytest.approx(
        [(100.0, 198.0), (110.0, 198.0), (110.0, 208.0), (100.0, 208.0)]
    )


@pytest.mark.parametrize(
    ("label", "matrix", "font_size", "box"),
    [
        ("a y reflection", (1.0, 0.0, 0.0, -1.0), 10.0, None),
        ("an x mirror", (-1.0, 0.0, 0.0, 1.0), 10.0, None),
        ("a negative size", (1.0, 0.0, 0.0, 1.0), -10.0, None),
        ("a 180-degree turn", (-1.0, 0.0, 0.0, -1.0), 10.0, None),
    ],
)
def test_v1_reflected_quads_come_from_the_construction(label, matrix, font_size, box):
    """Under a reflecting matrix the ascent lies on the side the signed
    transverse axis names, and every corner follows from the construction."""
    if box is None:
        box = reflected(matrix, font_size)
    (glyph,) = glyphs_of(0, 0, [character(matrix, font_size, loose_box=box)])
    along, normal = axes(matrix, font_size)
    magnitude = abs(font_size)
    low, high = DESCENT * magnitude, ASCENT * magnitude
    x, y = ORIGIN
    places = [
        (x + start * along[0] + side * normal[0], y + start * along[1] + side * normal[1])
        for (start, side) in ((0.0, low), (ADVANCE, low), (ADVANCE, high), (0.0, high))
    ]
    assert points(glyph.quad) == pytest.approx(places)


def test_v1_the_mirror_and_the_turn_raise_on_opposite_sides():
    """A mirror and a 180-degree turn both advance to the left; their
    ascents lie on opposite sides of the baseline."""
    mirrored = glyphs_of(
        0, 0, [character((-1.0, 0.0, 0.0, 1.0), loose_box=reflected((-1.0, 0.0, 0.0, 1.0)))]
    )[0]
    turned = glyphs_of(
        0, 0, [character((-1.0, 0.0, 0.0, -1.0), loose_box=reflected((-1.0, 0.0, 0.0, -1.0)))]
    )[0]
    assert points(mirrored.quad)[0] == pytest.approx((100.0, 198.0))
    assert points(turned.quad)[0] == pytest.approx((100.0, 202.0))


def test_v1_a_rotated_page_keeps_the_quad():
    """The page's rotation turns how the page is shown, not the quad in
    user space."""
    matrix = (1.0, 0.0, 0.0, -1.0)
    box = reflected(matrix)
    (glyph,) = glyphs_of(0, 90, [character(matrix, loose_box=box)])
    assert points(glyph.quad) == pytest.approx(
        [(100.0, 202.0), (110.0, 202.0), (110.0, 192.0), (100.0, 192.0)]
    )


@pytest.mark.parametrize("rules", ["v1", "v2", "v3"])
def test_a_rotated_page_keeps_the_reflected_quad_in_user_space(rules):
    """On a page turned by 90, the reflected quad stays where user space
    puts it: the rotation turns how the page is shown, not the corners."""
    content = b"BT /F1 10 Tf 1 0 0 -1 100 200 Tm (AB) Tj ET"
    with pdfacts.open(_text_file(content, b"/Rotate 90")) as document:
        glyphs = pdfacts.glyphs(document, 0, rules=rules)
    assert not isinstance(glyphs, Unknown)
    assert points(glyphs[0].quad) == pytest.approx(
        [(100.0, 202.0), (110.0, 202.0), (110.0, 192.0), (100.0, 192.0)]
    )


def test_v1_a_singular_matrix_gives_unknown():
    (glyph,) = glyphs_of(
        0, 0, [character((1.0, 0.0, 0.0, 0.0), loose_box=(100.0, 198.0, 110.0, 208.0))]
    )
    assert isinstance(glyph.quad, Unknown)
    # A singular matrix has no extent: the quad is unknown, not a guess.
    assert glyph.quad.reason == UnknownReason.UNREADABLE
    assert glyph.quad.detail == "the glyph matrix has no extent"


@pytest.mark.parametrize("rules", ["v2", "v3"])
@pytest.mark.parametrize(
    ("label", "content", "corners"),
    [
        (
            "non-reflected",
            b"BT /F1 10 Tf 100 200 Td (AB) Tj ET",
            ((100.0, 198.0), (110.0, 198.0), (110.0, 208.0), (100.0, 208.0)),
        ),
        (
            "a y reflection",
            b"BT /F1 10 Tf 1 0 0 -1 100 200 Tm (AB) Tj ET",
            ((100.0, 202.0), (110.0, 202.0), (110.0, 192.0), (100.0, 192.0)),
        ),
        (
            "an x mirror",
            b"BT /F1 10 Tf -1 0 0 1 100 200 Tm (AB) Tj ET",
            ((100.0, 198.0), (90.0, 198.0), (90.0, 208.0), (100.0, 208.0)),
        ),
        (
            "a negative size",
            b"BT /F1 -10 Tf 100 200 Td (AB) Tj ET",
            ((100.0, 202.0), (90.0, 202.0), (90.0, 192.0), (100.0, 192.0)),
        ),
        (
            "a 180-degree turn",
            b"BT /F1 10 Tf -1 0 0 -1 100 200 Tm (AB) Tj ET",
            ((100.0, 202.0), (90.0, 202.0), (90.0, 192.0), (100.0, 192.0)),
        ),
    ],
)
def test_v2_and_v3_reflected_quads_come_from_the_construction(rules, label, content, corners):
    """Under every rule set that gives quads, the corners of a glyph under a
    reflecting matrix follow from the construction."""
    with pdfacts.open(_text_file(content, b"")) as document:
        glyphs = pdfacts.glyphs(document, 0, rules=rules)
    assert not isinstance(glyphs, Unknown)
    first = glyphs[0]
    assert first.text == "A"
    assert points(first.quad) == pytest.approx(list(corners))


@pytest.mark.parametrize("rules", ["v1", "v2", "v3"])
def test_the_word_and_line_boxes_inherit_the_orientation(rules):
    """The word's box holds the reflected quads of its glyphs, under every
    rule set that gives quads. With V1 the word takes both glyphs; with V2
    and V3 the white space between them joins the line, so the line's box
    reaches 120 where V1's stops at 110."""
    content = b"BT /F1 10 Tf 1 0 0 -1 100 200 Tm (AB) Tj ET"
    with pdfacts.open(_text_file(content, b"")) as document:
        words = pdfacts.words(document, 0, rules=rules)
        lines = pdfacts.lines(document, 0, rules=rules)
    assert (words[0].box.x0, words[0].box.y0, words[0].box.x1, words[0].box.y1) == pytest.approx(
        (100.0, 192.0, 120.0, 202.0)
    )
    assert (lines[0].box.x0, lines[0].box.y0, lines[0].box.x1, lines[0].box.y1) == pytest.approx(
        (100.0, 192.0, 120.0, 202.0)
    )


def test_v2_a_reflected_form_gives_the_composed_matrix():
    """Text in a form mirrored in y: the glyph matrix carries the form's
    matrix, and the quad keeps the signed transverse axis of the whole."""
    from synthetic.cases import LIGATURE_MAP, TEXT_DESCRIPTOR, TEXT_FONT

    body = b"BT /F2 10 Tf 0 0 Td (A) Tj ET"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        3: builder.stream(b"q 1 0 0 1 100 200 cm /Fx Do Q"),
        4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 3 0 R"
        b" /Resources << /XObject << /Fx 5 0 R >> >> >>",
        5: builder.stream(
            body,
            b"/Type /XObject /Subtype /Form /BBox [0 0 400 300] /Matrix [1 0 0 -1 0 0]"
            b" /Resources << /Font << /F2 8 0 R >> >>",
        ),
        6: TEXT_DESCRIPTOR,
        7: TEXT_FONT + b" >>",
        8: TEXT_FONT + b" /ToUnicode 9 0 R >>",
        9: LIGATURE_MAP,
    }
    with pdfacts.open(builder.build(objects, 1)) as document:
        for rules in ("v1", "v2", "v3"):
            glyphs = pdfacts.glyphs(document, 0, rules=rules)
            assert not isinstance(glyphs, Unknown)
            assert glyphs[0].text == "fi"
            assert points(glyphs[0].quad) == pytest.approx(
                [(100.0, 202.0), (110.0, 202.0), (110.0, 192.0), (100.0, 192.0)]
            )


def test_v2_a_singular_matrix_gives_unknown():
    content = b"BT /F1 10 Tf 1 0 0 0 100 200 Tm (AB) Tj ET"
    with pdfacts.open(_text_file(content, b"")) as document:
        glyphs = pdfacts.glyphs(document, 0, rules="v2")
    assert all(
        isinstance(glyph.quad, Unknown)
        and glyph.quad.reason == UnknownReason.UNREADABLE
        and glyph.quad.detail == "the glyph matrix has no extent"
        for glyph in glyphs
    )


def test_v2_a_rotated_page_keeps_the_quad():
    """A page turned by 90 shows the reflected text as it does unturned:
    the quad stays in user space."""
    content = b"BT /F1 10 Tf 1 0 0 -1 100 200 Tm (AB) Tj ET"
    with pdfacts.open(_text_file(content, b"/Rotate 90")) as document:
        glyphs = pdfacts.glyphs(document, 0, rules="v2")
    assert points(glyphs[0].quad) == pytest.approx(
        [(100.0, 202.0), (110.0, 202.0), (110.0, 192.0), (100.0, 192.0)]
    )
