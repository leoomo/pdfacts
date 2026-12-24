"""glyphs() with TextRules.V2: the codes the content shows, read on QPDF's
tokens (docs/conventions.md, "Glyphs, words and lines").

Each file is built byte by byte. The expected values come from the
construction: the positions from the operators written, the widths from
/Widths or from Helvetica.afm's WX (A 667, B 667, space 278, hyphen 333), the
heights from the font's ascent and descent (Helvetica.afm: 718 and -207,
which span less than an em and are scaled to span one).
"""

from __future__ import annotations

import dataclasses
import math
import struct
import sys
import zlib
from collections.abc import Sequence
from pathlib import Path

import pytest

import pdfacts
from pdfacts import Glyph, LimitExceededError, Limits, Quad, TextRules, Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from test_inspection import at_offset_0

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build, build_with_object_stream, stream  # noqa: E402

HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
# A font with widths for the tab and the space: a code below 32 the encoding
# names no glyph for, and FirstChar 9 gives its width.
TABS = (
    b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Tabs /Encoding /WinAnsiEncoding"
    b" /FirstChar 9 /LastChar 32 /Widths [400 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 250]"
    b" /FontDescriptor 9 0 R >>"
)
TABS_DESCRIPTOR = (
    b"<< /Type /FontDescriptor /FontName /ABCDEF+Tabs /Flags 32 /FontBBox [0 -200 1000 900]"
    b" /ItalicAngle 0 /Ascent 900 /Descent -200 /CapHeight 700 /StemV 80 >>"
)


def page(
    content: bytes,
    *,
    rotate: int = 0,
    fonts: bytes = b"/F1 5 0 R",
    xobjects: bytes = b"",
    objects: dict[int, bytes] | None = None,
) -> bytes:
    resources = b"/Font << " + fonts + b" >>"
    if xobjects:
        resources += b" /XObject << " + xobjects + b" >>"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Rotate %d"
            b" /Contents 4 0 R /Resources << %s >> >>" % (rotate, resources),
            4: stream(content),
            5: HELVETICA,
            8: TABS,
            9: TABS_DESCRIPTOR,
            **(objects or {}),
        },
        1,
    )


def v2(data: bytes, limits: Limits | None = None):
    with pdfacts.open(data, limits=limits) as document:
        return pdfacts.glyphs(document, 0, rules=TextRules.V2)


def corners(glyph: Glyph) -> tuple[float, ...]:
    assert isinstance(glyph.quad, Quad)
    return tuple(
        round(v, 6)
        for p in (glyph.quad.p1, glyph.quad.p2, glyph.quad.p3, glyph.quad.p4)
        for v in (p.x, p.y)
    )


def rechecked(value):
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return type(value)(
            **{f.name: rechecked(getattr(value, f.name)) for f in dataclasses.fields(value)}
        )
    if isinstance(value, tuple):
        return tuple(rechecked(item) for item in value)
    return value


# --- positions, boxes, text ----------------------------------------------------------


def test_a_line_of_text():
    found = v2(page(b"BT /F1 10 Tf 100 700 Td (A B) Tj ET"))
    assert [g.text for g in found] == ["A", " ", "B"]
    # A: 667/1000 * 10; the space: 278/1000 * 10.
    assert [(round(g.origin.x, 6), g.origin.y) for g in found] == [
        (100.0, 700.0),
        (106.67, 700.0),
        (109.45, 700.0),
    ]
    assert all(
        (g.direction, g.size, g.upright, g.render_mode) == (0.0, 10.0, True, 0) for g in found
    )
    # From the origin to the advance; across, 718 and -207 scaled by 1000/925
    # to span the size of 10.
    low, high = -207 / 925 * 10, 718 / 925 * 10
    assert corners(found[0]) == tuple(
        round(v, 6)
        for v in (100, 700 + low, 106.67, 700 + low, 106.67, 700 + high, 100, 700 + high)
    )


def test_a_font_whose_ascent_and_descent_span_an_em_keeps_them():
    found = v2(page(b"BT /F8 10 Tf 0 0 Td (\t) Tj ET", fonts=b"/F8 8 0 R"))
    # 900 and -200 span more than an em: no scaling.
    assert corners(found[0]) == (0.0, -2.0, 4.0, -2.0, 4.0, 9.0, 0.0, 9.0)


def test_the_white_space_after_a_label_is_glyphs():
    found = v2(
        page(b"BT /F1 10 Tf 0 0 Td (A:) Tj /F8 10 Tf (\t \t) Tj ET", fonts=b"/F1 5 0 R /F8 8 0 R")
    )
    assert [g.text for g in found] == ["A", ":", "\t", " ", "\t"]
    # Helvetica: A 667, colon 278; the tab 400 and the space 250 of /Widths.
    xs = [round(g.origin.x, 6) for g in found]
    assert xs == [0.0, 6.67, 9.45, 13.45, 15.95]
    assert corners(found[-1])[2] == round(15.95 + 4.0, 6)


def test_the_content_order_is_kept():
    found = v2(page(b"BT /F1 10 Tf 300 0 Td (B) Tj -300 0 Td (A) Tj ET"))
    assert [(g.text, g.origin.x) for g in found] == [("B", 300.0), ("A", 0.0)]


def test_a_hyphen_at_the_end_of_a_line():
    found = v2(page(b"BT /F1 10 Tf 0 100 Td (A-) Tj 0 -20 Td (B-B) Tj ET"))
    assert [(g.text, g.hyphen) for g in found] == [
        ("A", False),
        ("-", True),
        ("B", False),
        ("-", False),
        ("B", False),
    ]


def test_a_soft_hyphen_at_the_end_of_a_line():
    to_unicode = stream(b"1 beginbfchar <41> <00AD> endbfchar")
    font = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Soft /FirstChar 65 /LastChar 65"
        b" /Widths [300] /ToUnicode 11 0 R /FontDescriptor 9 0 R >>"
    )
    found = v2(
        page(
            b"BT /F2 10 Tf 0 0 Td (A) Tj ET",
            fonts=b"/F2 10 0 R",
            objects={10: font, 11: to_unicode},
        )
    )
    assert [(g.text, g.hyphen) for g in found] == [("­", True)]


def test_text_turned_by_the_page_is_upright_as_the_page_is_shown():
    # A page turned by 90: text whose baseline points up is upright as shown.
    found = v2(page(b"BT /F1 10 Tf 0 1 -1 0 300 100 Tm (A) Tj ET", rotate=90))
    assert (found[0].direction, found[0].upright) == (90.0, True)
    found = v2(page(b"BT /F1 10 Tf 0 1 -1 0 300 100 Tm (A) Tj ET"))
    assert (found[0].direction, found[0].upright) == (90.0, False)


def test_the_render_mode_and_an_invalid_one():
    found = v2(page(b"BT /F1 10 Tf 3 Tr (A) Tj 9 Tr (A) Tj ET"))
    assert found[0].render_mode == 3
    assert found[1].render_mode == Unknown(
        UnknownReason.INVALID, "Tr sets a render mode ISO 32000-1 does not allow"
    )


# A real of 201 digits, which a float holds; two of them multiplied do not.
BIG = b"1" + b"0" * 200 + b".0"
BEYOND = Unknown(UnknownReason.UNREADABLE, "the glyph lies beyond what a float holds")


def test_a_glyph_beyond_what_a_float_holds():
    found = v2(page(BIG + b" 0 0 1 0 0 cm " + BIG + b" 0 0 1 0 0 cm BT /F1 10 Tf (A) Tj ET"))
    assert (found[0].origin, found[0].size, found[0].quad) == (BEYOND, BEYOND, BEYOND)
    found = v2(page(b"BT /F1 " + BIG + b" Tf [(A) -" + BIG + b" (A)] TJ ET"))
    assert found[1].origin == BEYOND


def test_a_box_beyond_what_a_float_holds_at_a_known_origin():
    huge = b"1" + b"0" * 100 + b".0"
    w_num = b"1" + b"0" * 300 + b".0"
    font = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+X /FirstChar 65 /LastChar 65"
        b" /Widths [" + w_num + b"] /FontDescriptor 9 0 R >>"
    )
    detail = (
        f"the file holds a run of {len(w_num)} number characters, "
        "more than 256, which PDFium may read cut short"
    )
    expected = Unknown(UnknownReason.ENGINES_DISAGREE, detail)
    with pdfacts.open(
        page(b"BT /F2 " + huge + b" Tf (A) Tj ET", fonts=b"/F2 10 0 R", objects={10: font})
    ) as document:
        assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == expected


def test_a_font_without_ascent_or_descent_and_one_whose_ascent_is_below():
    without = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+X /FirstChar 65 /LastChar 65"
        b" /Widths [500] >>"
    )
    below = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Y /FirstChar 65 /LastChar 65"
        b" /Widths [500] /FontDescriptor 11 0 R >>"
    )
    descriptor = (
        b"<< /Type /FontDescriptor /FontName /ABCDEF+Y /Flags 32 /Ascent -100 /Descent 0 >>"
    )
    found = v2(
        page(
            b"BT /F2 10 Tf (A) Tj /F3 10 Tf (A) Tj ET",
            fonts=b"/F2 10 0 R /F3 12 0 R",
            objects={10: without, 11: descriptor, 12: below},
        )
    )
    assert found[0].quad == Unknown(UnknownReason.UNREADABLE, "the font gives no ascent or descent")
    # An /Ascent below the baseline, and no /FontBBox to take the top from.
    assert found[1].quad == Unknown(
        UnknownReason.INVALID,
        "the font descriptor's /Ascent is not above the baseline, nor is the top of its /FontBBox",
    )


def test_a_stream_the_text_needs_that_qpdf_cannot_decode():
    font = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+X /FirstChar 65 /LastChar 65"
        b" /Widths [500] /ToUnicode 11 0 R >>"
    )
    broken = b"<< /Length 6 /Filter /FlateDecode >>\nstream\nabcdef\nendstream"
    found = v2(page(b"BT /F2 10 Tf (A) Tj ET", fonts=b"/F2 10 0 R", objects={10: font, 11: broken}))
    assert found.reason is UnknownReason.UNREADABLE
    assert found.detail.startswith("QPDF cannot read a stream the text needs")


def test_a_code_without_text():
    found = v2(page(b"BT /F1 10 Tf (\x01) Tj ET", fonts=b"/F1 8 0 R"))
    assert found[0].text == Unknown(UnknownReason.UNREADABLE, "the font maps the code to no text")


def test_a_type3_font():
    font = (
        b"<< /Type /Font /Subtype /Type3 /FontMatrix [0.001 0 0 -0.001 0 0]"
        b" /FontBBox [0 100 500 -700] /Encoding << /Differences [65 /A] >>"
        b" /FirstChar 65 /LastChar 65 /Widths [500] /CharProcs << /A 11 0 R >> /Resources << >> >>"
    )
    found = v2(
        page(
            b"BT /F3 10 Tf 0 0 Td (A) Tj ET",
            fonts=b"/F3 10 0 R",
            objects={10: font, 11: stream(b"500 0 d0")},
        )
    )
    # Width 500 * 0.001 = 0.5 of the size; the box's y values 100 and -700
    # through d = -0.001 give a descent of -0.1 and an ascent of 0.7, spanning
    # less than an em: scaled by 1/0.8.
    assert corners(found[0]) == (0.0, -1.25, 5.0, -1.25, 5.0, 8.75, 0.0, 8.75)


def test_two_bytes_of_identity_h():
    descendant = (
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /ABCDEF+Two /CIDSystemInfo"
        b" << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /DW 1000 /W [65 [600]]"
        b" /FontDescriptor 9 0 R >>"
    )
    font = (
        b"<< /Type /Font /Subtype /Type0 /BaseFont /ABCDEF+Two /Encoding /Identity-H"
        b" /DescendantFonts [11 0 R] /ToUnicode 12 0 R >>"
    )
    cmap = stream(b"1 beginbfrange <0041> <0042> <0061> endbfrange")
    found = v2(
        page(
            b"BT /F4 10 Tf 0 0 Td <00410042> Tj ET",
            fonts=b"/F4 10 0 R",
            objects={10: font, 11: descendant, 12: cmap},
        )
    )
    assert [(g.text, g.origin.x) for g in found] == [("a", 0.0), ("b", 6.0)]


def test_the_facts_are_those_the_constructors_make():
    found = v2(page(b"BT /F1 10 Tf 2 Tc 50 Tz 100 700 Td [(A) -300 (B-)] TJ ET"))
    assert rechecked(found) == found
    assert repr(rechecked(found)) == repr(found)


# --- forms --------------------------------------------------------------------------


def form(content: bytes, entries: bytes = b"") -> bytes:
    return stream(content, b"/Type /XObject /Subtype /Form /BBox [0 0 600 800] " + entries)


def test_a_form_is_read_where_it_is_drawn_each_time():
    found = v2(
        page(
            b"q 1 0 0 1 10 0 cm /X1 Do Q q 1 0 0 1 0 50 cm /X1 Do Q",
            xobjects=b"/X1 10 0 R",
            objects={10: form(b"BT /F1 10 Tf (A) Tj ET", b"/Matrix [1 0 0 1 5 5]")},
        )
    )
    assert [(g.origin.x, g.origin.y) for g in found] == [(15.0, 5.0), (5.0, 55.0)]


def test_a_forms_matrix_comes_before_the_matrix_where_it_is_drawn():
    found = v2(
        page(
            b"q 1 0 0 1 100 0 cm /X1 Do Q",
            xobjects=b"/X1 10 0 R",
            objects={10: form(b"BT /F1 10 Tf 10 20 Td (AB) Tj ET", b"/Matrix [2 0 0 2 0 0]")},
        )
    )
    # (10, 20) scaled by 2, then moved by 100: (120, 40); B 667/1000 * 10 * 2
    # further, and the size 20.
    assert [(round(g.origin.x, 6), g.origin.y, g.size) for g in found] == [
        (120.0, 40.0, 20.0),
        (133.34, 40.0, 20.0),
    ]


def test_capital_td_sets_the_leading_that_t_star_and_quote_take():
    found = v2(page(b"BT /F1 10 Tf 0 100 Td 0 -14 TD (A) Tj T* (B) Tj (C) ' ET"))
    assert [(g.text, g.origin.y) for g in found] == [("A", 86.0), ("B", 72.0), ("C", 58.0)]


def test_double_quote_sets_the_word_spacing_then_the_character_spacing():
    found = v2(page(b'BT /F1 10 Tf 0 100 Td 14 TL 3 1 (A A) " ET'))
    # On the next line: A, then the space after 6.67 + 1, then A after the
    # space's 2.78 + 1 + 3.
    assert [(round(g.origin.x, 6), g.origin.y) for g in found] == [
        (0.0, 86.0),
        (7.67, 86.0),
        (14.45, 86.0),
    ]


def test_a_form_keeps_its_own_resources_and_takes_the_pages_without_them():
    fonts = b"/Font << /G 8 0 R >>"
    found = v2(
        page(
            b"/X1 Do /X2 Do",
            fonts=b"/F1 5 0 R /F8 8 0 R",
            xobjects=b"/X1 10 0 R /X2 11 0 R",
            objects={
                10: form(b"BT /G 10 Tf (\t) Tj ET", b"/Resources << " + fonts + b" >>"),
                11: form(b"BT /F1 10 Tf (A) Tj ET"),
            },
        )
    )
    assert [g.text for g in found] == ["\t", "A"]


def test_the_text_state_a_form_sets_ends_with_it():
    found = v2(
        page(
            b"BT /F1 10 Tf ET /X1 Do BT (AA) Tj ET",
            fonts=b"/F1 5 0 R /F8 8 0 R",
            xobjects=b"/X1 10 0 R",
            objects={10: form(b"BT /F8 10 Tf 5 Tc (\t) Tj ET")},
        )
    )
    # After the form, Helvetica at 10 again, without the form's spacing:
    # the second A 667/1000 * 10 after the first.
    assert [g.text for g in found] == ["\t", "A", "A"]
    assert [round(g.origin.x, 6) for g in found[1:]] == [0.0, 6.67]


def test_a_forms_extra_q_leaves_the_state_it_was_drawn_in():
    found = v2(
        page(
            b"1 0 0 1 50 0 cm q 1 0 0 1 100 0 cm /X1 Do BT /F1 10 Tf 0 0 Td (A) Tj ET Q",
            xobjects=b"/X1 10 0 R",
            objects={10: form(b"Q Q")},
        )
    )
    assert [g.origin.x for g in found] == [150.0]


def test_a_forms_matrix_that_is_not_six_numbers_is_invalid():
    found = v2(page(b"/X1 Do", xobjects=b"/X1 10 0 R", objects={10: form(b"", b"/Matrix [1 0 0]")}))
    assert found == Unknown(UnknownReason.INVALID, "a form whose /Matrix is not six numbers")


def test_a_form_that_draws_itself_is_invalid():
    found = v2(
        page(
            b"/X1 Do",
            xobjects=b"/X1 10 0 R",
            objects={10: form(b"/X1 Do", b"/Resources << /XObject << /X1 10 0 R >> >>")},
        )
    )
    assert found == Unknown(UnknownReason.INVALID, "a form draws itself")


def test_a_form_deeper_than_40_levels_is_unreadable():
    objects = {}
    for level in range(42):
        number = 10 + level
        inner = b"/X Do" if level < 41 else b"BT /F1 10 Tf (A) Tj ET"
        objects[number] = form(
            inner, b"/Resources << /XObject << /X %d 0 R >> /Font << /F1 5 0 R >> >>" % (number + 1)
        )
    found = v2(page(b"/X Do", xobjects=b"/X 10 0 R", objects=objects))
    assert found == Unknown(UnknownReason.UNREADABLE, "a form lies deeper than 40 levels")


def test_text_forty_forms_deep_is_read():
    objects = {}
    for level in range(40):
        number = 10 + level
        inner = b"/X Do" if level < 39 else b"BT /F1 10 Tf (A) Tj ET"
        objects[number] = form(
            inner, b"/Resources << /XObject << /X %d 0 R >> /Font << /F1 5 0 R >> >>" % (number + 1)
        )
    found = v2(page(b"/X Do", xobjects=b"/X 10 0 R", objects=objects))
    assert [g.text for g in found] == ["A"]


def test_an_image_draws_no_text_and_an_inline_image_is_passed_over():
    image = stream(
        b"\x00",
        b"/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray"
        b" /BitsPerComponent 8",
    )
    found = v2(
        page(
            b"/I1 Do BI /W 1 /H 1 /CS /G /BPC 8 ID \x00 EI BT /F1 10 Tf (A) Tj ET",
            xobjects=b"/I1 10 0 R",
            objects={10: image},
        )
    )
    assert [g.text for g in found] == ["A"]


# --- what makes the page's text unknown ----------------------------------------------


@pytest.mark.parametrize(
    ("content", "detail"),
    [
        (b"BT (A) Tj ET", "the content shows text before Tf or gs sets a font"),
        (b"BT /F9 10 Tf (A) Tj ET", "Tf names a font the resources do not hold"),
        (b"BT /F1 10 Tf 5 Tj ET", "Tj with operands ISO 32000-1 does not allow"),
        (b"BT /F1 Tf (A) Tj ET", "Tf with operands ISO 32000-1 does not allow"),
        (b"BT /F1 10 Tf [(A) /N] TJ ET", "TJ with operands ISO 32000-1 does not allow"),
        (b"BT /F1 10 Tf 1.5 Tr (A) Tj ET", "Tr with operands ISO 32000-1 does not allow"),
        (b"1 0 0 cm", "cm with operands ISO 32000-1 does not allow"),
    ],
)
def test_text_written_against_the_specification_is_invalid(content, detail):
    assert v2(page(content)) == Unknown(UnknownReason.INVALID, detail)


def test_a_font_pdfacts_does_not_read():
    font = (
        b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-V"
        b" /DescendantFonts [11 0 R] >>"
    )
    descendant = b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /X >>"
    found = v2(
        page(b"BT /F4 10 Tf <0041> Tj ET", fonts=b"/F4 10 0 R", objects={10: font, 11: descendant})
    )
    assert found == Unknown(UnknownReason.NOT_READ, "pdfacts does not read the CMap /Identity-V")


def test_a_font_entry_written_against_the_specification():
    font = b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+X /FirstChar 32 /Widths 5 >>"
    found = v2(page(b"BT /F2 10 Tf (A) Tj ET", fonts=b"/F2 10 0 R", objects={10: font}))
    assert found == Unknown(
        UnknownReason.INVALID, "a font whose /Widths ISO 32000-1 does not allow"
    )


@pytest.mark.parametrize(
    "content",
    [
        stream(b"BT /F1 12 Tf 10 10 Td (abc Tj ET"),
        b"<< /Length 5 >>\nstream\nBT /F1 12 Tf 10 10 Td (ab) Tj ET\nendstream",
    ],
    ids=["an unterminated string", "a wrong /Length"],
)
def test_content_qpdf_warns_about_is_unreadable_and_its_warning_stays_inside(content, recwarn):
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> >> >>",
            4: content,
            5: HELVETICA,
        },
        1,
    )
    found = v2(data)
    assert isinstance(found, Unknown) and found.reason is UnknownReason.UNREADABLE
    assert not [w for w in recwarn if "stream" in str(w.message)]


def test_every_value_from_qpdf_unknown_leaves_the_text_unknown():
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 5 0 R"
            b" /Resources << /Font << /F1 6 0 R >> >> /UserUnit 9 0 R >>",
            5: stream(b"BT /F1 10 Tf (A) Tj ET"),
            6: HELVETICA,
        },
        [(9, b"2"), (9, b"3")],
        {9: 0},
        1,
    )
    with pdfacts.open(data) as document:
        found = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert found == document._qpdf_unknown
        assert found.reason is UnknownReason.INVALID


# --- fonts read once for the document ------------------------------------------------

# The data of a /ToUnicode stream, and the same data as a Flate stream that
# ends before it should: a stored block that promises all its bytes and holds
# all but three, with no checksum. QPDF decodes what is there and warns, each
# time it decodes the stream.
CMAP = b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap endcmap end end"
CUT_FLATE = b"\x78\x01\x01" + struct.pack("<HH", len(CMAP), len(CMAP) ^ 0xFFFF) + CMAP[:-3]
WITH_TO_UNICODE = (
    b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding"
    b" /ToUnicode 7 0 R >>"
)


def pages(
    contents: Sequence[bytes],
    *,
    fonts: Sequence[bytes] | None = None,
    resources: Sequence[bytes] | None = None,
    objects: dict[int, bytes] | None = None,
) -> bytes:
    """A file with a page for each of `contents`. A page knows /F1 as the
    indirect font 5, or, with `fonts`, as that page's value for /F1 (a
    dictionary written in its resources, or another object); with
    `resources`, its whole /Resources are that page's."""
    # The pages are the objects from 10, their contents those from 20; the
    # objects below 10 are the fonts.
    assert len(contents) < 10
    numbers = [10 + index for index in range(len(contents))]
    made: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [%s] /Count %d >>"
        % (b" ".join(b"%d 0 R" % number for number in numbers), len(contents)),
        5: HELVETICA,
        8: TABS,
        9: TABS_DESCRIPTOR,
        **(objects or {}),
    }
    for index, (number, content) in enumerate(zip(numbers, contents, strict=True)):
        font = fonts[index] if fonts is not None else b"5 0 R"
        own = resources[index] if resources is not None else b"<< /Font << /F1 %s >> >>" % font
        made[number] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents %d 0 R"
            b" /Resources %s >>" % (number + 10, own)
        )
        made[number + 10] = content if content.startswith(b"<<") else stream(content)
    return build(made, 1)


def read_pages(data: bytes, count: int):
    """glyphs() of the first `count` pages of one document."""
    with pdfacts.open(data) as document:
        return [pdfacts.glyphs(document, index, rules=TextRules.V2) for index in range(count)]


@pytest.fixture
def font_reads(monkeypatch):
    """The fonts the QPDF backend reads: one entry each time it does."""
    reads: list[object] = []
    original = qpdf_backend.font_of

    def counting(entries):
        reads.append(entries)
        return original(entries)

    monkeypatch.setattr(qpdf_backend, "font_of", counting)
    return reads


def test_an_indirect_font_is_read_once_for_as_many_pages_as_use_it(font_reads):
    two = b"BT /F1 10 Tf 0 0 Td (AB) Tj ET"
    found = read_pages(pages([b"BT /F1 10 Tf 0 0 Td (A) Tj ET", two, two]), 3)
    assert [[g.text for g in page_] for page_ in found] == [["A"], ["A", "B"], ["A", "B"]]
    # The later pages take A's width, 667 of 1000 at size 10, from the font
    # the first read.
    assert [[g.origin.x for g in page_] for page_ in found[1:]] == [[0.0, 6.67]] * 2
    assert len(font_reads) == 1


def test_a_direct_font_is_read_for_each_page(font_reads):
    widths = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Tabs /Encoding /WinAnsiEncoding"
        b" /FirstChar 65 /LastChar 66 /Widths [500 600] /FontDescriptor 9 0 R >>"
    )
    show = b"BT /F1 10 Tf 0 0 Td (AB) Tj ET"
    found = read_pages(pages([show, show], fonts=[HELVETICA, widths]), 2)
    # Both pages name their font /F1, in resources of the same kind, and each
    # has its own: A is 667 wide in the first and 500 in the second.
    assert [[g.origin.x for g in page_] for page_ in found] == [[0.0, 6.67], [0.0, 5.0]]
    assert len(font_reads) == 2


def test_a_font_whose_read_makes_qpdf_warn_is_read_again_by_each_page(font_reads):
    objects = {5: WITH_TO_UNICODE, 7: stream(CUT_FLATE, b"/Filter /FlateDecode")}
    show = b"BT /F1 10 Tf 0 0 Td (A) Tj ET"
    found = read_pages(pages([show, show], objects=objects), 2)
    # "unreadable", docs/conventions.md: QPDF warns while it reads the content, as it does each
    # time it decodes the cut stream.
    warns = Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content")
    assert found == [warns, warns]
    # A page QPDF warns of is read twice, to tell what it says again (#242): two pages, two
    # reads each.
    assert len(font_reads) == 4


def test_a_warning_given_once_while_a_font_was_read_leaves_the_next_page_unreadable(font_reads):
    # "unreadable", docs/conventions.md: a wrong /Length is a warning that names an object, QPDF
    # mis-read it. It warns once, as it reads the stream while the first page is read; that page
    # and the next say the same (#242).
    objects = {5: WITH_TO_UNICODE, 7: b"<< /Length 5 >>\nstream\n" + CMAP + b"\nendstream"}
    show = b"BT /F1 10 Tf 0 0 Td (A) Tj ET"
    found = read_pages(pages([show, show], objects=objects), 2)
    assert found == [
        Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file"),
        Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file"),
    ]
    # Each page reads the font twice, in a view of its own: the first page's view, and the font
    # read from it, are gone once QPDF warned of the stream there (#244).
    assert len(font_reads) == 4


def test_a_font_whose_object_warned_once_is_not_kept_from_the_second_read():
    # Object 7 (the font's /ToUnicode) is listed at offset 0: rule A's uncertain
    # span refuses the document on open (#220, round 3) before text is read.
    show = b"BT /F1 10 Tf (A) Tj ET"
    data = at_offset_0(pages([show, show], objects={5: WITH_TO_UNICODE, 7: stream(CMAP)}), 7)
    reads = [(0, TextRules.V2), (1, TextRules.V2), (0, TextRules.V3), (0, TextRules.V2)]
    with pdfacts.open(data) as document:
        answers = [pdfacts.glyphs(document, index, rules=rules) for index, rules in reads]
    assert answers == [offset_0_rule_a_unknown(7)] * 4


@pytest.mark.parametrize(
    "first", [pdfacts.glyphs, pdfacts.words, pdfacts.lines], ids=["glyphs", "words", "lines"]
)
def test_what_a_page_says_of_a_mis_read_object_is_the_same_whatever_was_read_first(first):
    # The wrong /Length is in the content of the page itself: QPDF warns of it once, when the
    # first of the three reads the page (#242).
    content = b"BT /F1 10 Tf 0 0 Td (A) Tj ET"
    data = page(content, objects={4: b"<< /Length 5 >>\nstream\n" + content + b"\nendstream"})
    lost = Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file")
    with pdfacts.open(data) as document:
        answers = [first(document, 0, rules=TextRules.V2)]
        # The rules alternate, so that each read reads the page again.
        answers += [
            read(document, 0, rules=rules)
            for read in (pdfacts.glyphs, pdfacts.words, pdfacts.lines)
            for rules in (TextRules.V3, TextRules.V2)
        ]
    assert answers == [lost] * 7


def compressed_object_in_a_cut_stream() -> bytes:
    """A page drawing /X, object 9, kept in an object stream whose Flate data is cut:
    QPDF warns of the stream once, by its offset alone, as it first reads object 9.
    The page's content stream dictionary has a broken hex value <zz>, which QPDF
    mis-reads once (a duplicate key no longer serves as mis-read since #195)."""
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 5 0 R "
            b"/Resources << /XObject << /X 9 0 R >> >> >>",
            5: b"<< /Length 5 /Extra <zz> >>\nstream\n/X Do\nendstream",
        },
        [(9, b"null")],
        {9: 0},
        1,
    )
    start, end = data.index(b"7 0 obj"), data.index(b"8 0 obj")
    cut = zlib.compress(b"9 0 null ")[:-2]
    head = data[:start] + b"7 0 obj\n"
    head += stream(cut, b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode") + b"\nendobj\n"
    # The cross-reference stream gives the object stream's new length as the place of
    # what follows it.
    tail = data[end:].replace(struct.pack(">BIH", 1, end, 0), struct.pack(">BIH", 1, len(head), 0))
    return head + tail.replace(b"startxref\n%d" % end, b"startxref\n%d" % len(head))


@pytest.mark.parametrize(
    "rules",
    [(TextRules.V2, TextRules.V3, TextRules.V2), (TextRules.V3, TextRules.V2, TextRules.V3)],
)
def test_a_warning_given_once_by_an_offset_alone_counts_as_once(rules):
    # Review of #242: a warning without an object can be given once as well; the page is read
    # again, and only what QPDF says again counts as a warning of the content.
    lost = Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file")
    with pdfacts.open(compressed_object_in_a_cut_stream()) as document:
        answers = [
            read(document, 0, rules=rule)
            for read, rule in zip(
                (pdfacts.lines, pdfacts.glyphs, pdfacts.words), rules, strict=True
            )
        ]
        assert any("output may still be valid" in warning for warning in document.warnings)
    assert answers == [lost] * 3


def offset_0_rule_a_unknown(number: int) -> Unknown:
    """Rule A (#220) refuses an object whose xref offset 0 holds `%PDF-`, not `n g obj`."""
    return Unknown(
        UnknownReason.ENGINES_DISAGREE,
        f"object {number} 0 cannot be checked for numbers and generations: "
        "no matching n g obj header at its cross-reference offset",
    )


def test_a_warning_of_an_object_given_once_does_not_count_as_one_of_the_content():
    # Object 6 is listed at offset 0: rule A's uncertain span makes every value
    # from QPDF unknown on open (#220), including all six text reads. The content
    # stream also carries main's broken hex value <zz> (#195).
    shown = b"/X Do"
    content4 = b"<< /Length 5 /Extra <zz> >>\nstream\n/X Do\nendstream"
    data = at_offset_0(
        page(shown, xobjects=b"/X 6 0 R", objects={4: content4, 6: b"null"}),
        6,
    )
    refusal = offset_0_rule_a_unknown(6)
    with pdfacts.open(data) as document:
        answers = [
            read(document, 0, rules=rules)
            for read in (pdfacts.glyphs, pdfacts.words, pdfacts.lines)
            for rules in (TextRules.V2, TextRules.V3)
        ]
        assert document.warnings[0] == refusal.detail
    assert answers == [refusal] * 6


def test_a_warning_of_an_object_given_once_real_offset():
    # Same construction as main's #242/#195 test with object 6 at its real xref
    # offset, where rule A finds a matching header and clean span: QPDF warns of
    # it once, and the content stream's broken hex value <zz> mis-reads (#195).
    shown = b"/X Do"
    content4 = b"<< /Length 5 /Extra <zz> >>\nstream\n/X Do\nendstream"
    data = page(shown, xobjects=b"/X 6 0 R", objects={4: content4, 6: b"null"})
    lost = Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file")
    with pdfacts.open(data) as document:
        answers = [
            read(document, 0, rules=rules)
            for read in (pdfacts.glyphs, pdfacts.words, pdfacts.lines)
            for rules in (TextRules.V2, TextRules.V3)
        ]
    assert answers == [lost] * 6


CONTENT_WARNS = Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content")


def test_a_page_whose_read_warns_once_of_an_object_is_unknown_every_time():
    # Object 6 is listed at offset 0: rule A's uncertain span refuses on open.
    refusal = offset_0_rule_a_unknown(6)
    with pdfacts.open(object_at_offset_0_drawn_by(1)) as document:
        answers = [
            read(document, 0, rules=rules)
            for read in (pdfacts.glyphs, pdfacts.words, pdfacts.lines)
            for rules in (TextRules.V2, TextRules.V3)
        ]
        assert document.warnings[0] == refusal.detail
    assert answers == [refusal] * 6


@pytest.mark.parametrize("order", [(0, 1, 0, 1), (1, 0, 1, 0)], ids=["first", "second"])
def test_pages_that_resolve_an_object_warned_of_once_are_unknown_in_any_order(order):
    refusal = offset_0_rule_a_unknown(6)
    with pdfacts.open(object_at_offset_0_drawn_by(2)) as document:
        assert [pdfacts.glyphs(document, i, rules=TextRules.V2) for i in order] == [refusal] * 4


@pytest.mark.parametrize("order", [(0, 1, 0), (1, 0, 0)], ids=["own-first", "other-first"])
def test_a_page_that_warns_once_of_an_object_says_so_after_another_page_mis_read_one(order):
    # Object 6 is listed at xref offset 0, where its header does not stand:
    # rule A's uncertain span makes all QPDF values Unknown(engines-disagree).
    data = at_offset_0(
        pages(
            [b"/X Do", stream(b"q Q", b"/Length 3")],
            resources=[b"<< /XObject << /X 6 0 R >> >>", b"<< >>"],
            objects={6: b"null"},
        ),
        6,
    )
    refusal = offset_0_rule_a_unknown(6)
    with pdfacts.open(data) as document:
        answers = [pdfacts.glyphs(document, index, rules=TextRules.V2) for index in order]
    assert answers == [refusal] * 3


def object_at_offset_0_drawn_by(count: int) -> bytes:
    """`count` pages drawing /X, object 6, listed at xref offset 0 (#220 rule A)."""
    return at_offset_0(
        pages(
            [b"/X Do"] * count,
            resources=[b"<< /XObject << /X 6 0 R >> >>"] * count,
            objects={6: b"null"},
        ),
        6,
    )


def warning_pages_not_kept() -> bytes:
    """Two pages drawing a cut stream whose spans pass rule A on open (#220)
    while QPDF's warning on it closes the text view after each read."""
    return cut_object_stream_drawn_as_a_form(b"/X Do /Z Do")


def test_a_view_of_the_text_that_heard_a_warning_once_is_closed(monkeypatch):
    from pdfacts.backends import qpdf as qpdf_backend

    inputs = []
    real = qpdf_backend._opened

    def opened(data, password, into, **options):
        view = real(data, password, into, **options)
        inputs.append(into[-1])
        return view

    monkeypatch.setattr(qpdf_backend, "_opened", opened)
    with pdfacts.open(warning_pages_not_kept()) as document:
        for index in (0, 1):
            pdfacts.glyphs(document, index, rules=TextRules.V2)
        # The two views of open(), and a view of the text for each page, closed
        # once the page had read it, for it heard the warning.
        assert len(inputs) == 4
        assert [one.closed for one in inputs] == [False, False, True, True]
    assert all(one.closed for one in inputs)


def interrupt_at(monkeypatch, name: str, call: int) -> None:
    """A KeyboardInterrupt from the `call`-th call of `name` in the QPDF backend."""
    from pdfacts.backends import qpdf as qpdf_backend

    real = getattr(qpdf_backend, name)
    calls = 0

    def interrupting(*given, **options):
        nonlocal calls
        calls += 1
        if calls == call:
            raise KeyboardInterrupt
        return real(*given, **options)

    monkeypatch.setattr(qpdf_backend, name, interrupting)


def test_a_read_broken_off_leaves_no_view_whose_warnings_were_heard(monkeypatch):
    # Review of #244: broken off as the second read begins, after the first heard the warning,
    # the view was read again by the next call, which heard nothing.
    with pdfacts.open(warning_pages_not_kept()) as document:
        with monkeypatch.context() as patched:
            interrupt_at(patched, "_read_text", 2)
            with pytest.raises(KeyboardInterrupt):
                pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == CONTENT_WARNS


@pytest.mark.parametrize("times", [1, 3])
def test_a_close_of_the_view_broken_off_is_finished_by_the_next(monkeypatch, times):
    # Review of #244: the inputs of a view whose close was broken off stay listed, and repeated
    # interrupts do not pile up views.
    from pdfacts.backends import qpdf as qpdf_backend

    inputs = []
    real = qpdf_backend._opened

    def opened(data, password, into, **options):
        view = real(data, password, into, **options)
        inputs.append(into[-1])
        return view

    monkeypatch.setattr(qpdf_backend, "_opened", opened)
    with pdfacts.open(warning_pages_not_kept()) as document:
        for _ in range(times):
            with monkeypatch.context() as patched:
                interrupt_at(patched, "close_each", 1)
                with pytest.raises(KeyboardInterrupt):
                    pdfacts.glyphs(document, 0, rules=TextRules.V2)
            # The view and its input, not yet closed, still listed.
            assert len(document._qpdf._text_unclosed) == 2
        assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == CONTENT_WARNS
        assert document._qpdf._text_unclosed == []
    assert all(one.closed for one in inputs)


def cut_object_stream_drawn_as_a_form(content: bytes) -> bytes:
    """Two pages that draw object 9, null in an object stream; page 0 also draws
    object 7, that object stream, as a form whose data is cut. Resolving 9 makes
    QPDF warn once of the cut stream; drawing 7 makes it say the same words on
    every read of it."""
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 5 0 R"
            b" /Resources << /XObject << /X 9 0 R /Z 7 0 R >> >> >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 6 0 R"
            b" /Resources << /XObject << /X 9 0 R >> >> >>",
            5: stream(content),
            6: stream(b"/X Do"),
        },
        [(9, b"null")],
        {9: 0},
        1,
    )
    start, end = data.index(b"7 0 obj"), data.index(b"8 0 obj")
    cut = zlib.compress(b"9 0 null ")[:-2]
    head = (
        data[:start]
        + b"7 0 obj\n"
        + stream(
            cut,
            b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode /Subtype /Form /BBox [0 0 10 10]",
        )
        + b"\nendobj\n"
    )
    tail = data[end:].replace(struct.pack(">BIH", 1, end, 0), struct.pack(">BIH", 1, len(head), 0))
    return head + tail.replace(b"startxref\n%d" % end, b"startxref\n%d" % len(head))


@pytest.mark.parametrize("order", [(0, 1), (1, 0)], ids=["drawing-first", "other-first"])
def test_a_warning_said_once_and_again_in_the_same_words_still_closes_the_view(order):
    # Review of #244: the first read heard the words twice, the second once; compared as
    # sets, they matched, and the view that had resolved object 9 was read from again.
    with pdfacts.open(cut_object_stream_drawn_as_a_form(b"/X Do /Z Do")) as document:
        answers = {index: pdfacts.glyphs(document, index, rules=TextRules.V2) for index in order}
    assert answers == {0: CONTENT_WARNS, 1: CONTENT_WARNS}


def test_a_close_of_the_document_broken_off_closes_the_view_of_the_text_on_the_next(monkeypatch):
    # Review of #244: broken off before the views were closed, the close kept the view's
    # input and lost the view, which no further close closed.
    document = pdfacts.open(page(b"q Q"))
    pdfacts.words(document, 0, rules=TextRules.V2)
    view = document._qpdf._text_reader
    closed = []
    real = view.close
    monkeypatch.setattr(view, "close", lambda: (closed.append(view), real())[1])
    with monkeypatch.context() as patched:
        interrupt_at(patched, "close_each", 1)
        with pytest.raises(KeyboardInterrupt):
            document.close()
    assert closed == []
    document.close()
    assert closed == [view]


def test_another_reader_that_resolved_the_object_first_changes_no_answer():
    # paths() reads the page's content on QPDF's view of the values (page_painted).
    with pdfacts.open(warning_pages_not_kept()) as document:
        pdfacts.paths(document, 0)
        assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == CONTENT_WARNS


@pytest.mark.parametrize("order", [(0, 1), (1, 0)], ids=["own-first", "other-first"])
def test_a_page_whose_content_warns_says_so_after_another_page_mis_read_an_object(order):
    # Page 0 makes QPDF warn of its content each time it is read; page 1's content
    # stream dictionary has a broken hex value <zz>, which QPDF warns of once
    # (#242, review; #195 relaxed duplicate keys, not broken hex strings).
    p1_content = b"<< /Length 3 /Extra <zz> >>\nstream\nq Q\nendstream"
    data = pages([b"BT ET )", p1_content])
    expected = {
        0: Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content"),
        1: Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file"),
    }
    with pdfacts.open(data) as document:
        for rules in (TextRules.V2, TextRules.V3, TextRules.V2):
            for index in order:
                assert pdfacts.words(document, index, rules=rules) == expected[index]


def test_a_font_whose_read_warns_is_read_once_for_each_page_however_often_tf_names_it(font_reads):
    objects = {5: WITH_TO_UNICODE, 7: stream(CUT_FLATE, b"/Filter /FlateDecode")}
    show = b"BT /F1 10 Tf 0 0 Td (A) Tj /F1 12 Tf (B) Tj /F1 14 Tf (C) Tj ET"
    found = read_pages(pages([show, show], objects=objects), 2)
    warns = Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content")
    assert found == [warns, warns]
    # Two pages, six Tf: one read for each read of a page, and a page QPDF warns of is read
    # twice (#242).
    assert len(font_reads) == 4


TIMES = b"<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman /Encoding /WinAnsiEncoding >>"


def test_pages_that_name_different_fonts_by_one_name_read_each_their_own(font_reads):
    show = b"BT /F1 10 Tf 0 0 Td (AA) Tj ET"
    found = read_pages(pages([show, show], fonts=[b"5 0 R", b"6 0 R"], objects={6: TIMES}), 2)
    # The advance of A at size 10, from the AFM files: 667 in Helvetica, 722 in Times-Roman.
    assert [[round(g.origin.x, 6) for g in page_] for page_ in found] == [[0.0, 6.67], [0.0, 7.22]]
    assert len(font_reads) == 2


def test_one_font_under_two_names_and_in_the_resources_of_a_form_is_read_once(font_reads):
    inner = form(b"BT /G 10 Tf 0 0 Td (A) Tj ET", b"/Resources << /Font << /G 5 0 R >> >>")
    show = b"BT /F1 10 Tf 0 0 Td (A) Tj /F9 12 Tf (A) Tj ET /Fm Do"
    own = b"<< /Font << /F1 5 0 R /F9 5 0 R >> /XObject << /Fm 30 0 R >> >>"
    found = read_pages(pages([show, show], resources=[own, own], objects={30: inner}), 2)
    assert [[g.text for g in page_] for page_ in found] == [["A", "A", "A"]] * 2
    assert len(font_reads) == 1


def test_a_direct_font_that_three_tf_name_is_read_once_for_its_page(font_reads):
    show = b"BT /F1 10 Tf 0 0 Td (A) Tj /F1 12 Tf (A) Tj /F1 14 Tf (A) Tj ET"
    (found,) = read_pages(pages([show], fonts=[HELVETICA]), 1)
    assert [g.text for g in found] == ["A", "A", "A"]
    assert len(font_reads) == 1


@pytest.mark.parametrize(
    ("between", "shown"),
    [
        (b"BT ET", ()),
        (
            b"BT 5 Tj ET",
            Unknown(UnknownReason.INVALID, "Tj with operands ISO 32000-1 does not allow"),
        ),
        (b"BT ET )", Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content")),
    ],
    ids=["no text", "text that is invalid", "content QPDF warns about"],
)
def test_a_font_is_kept_for_the_next_page_and_no_longer(font_reads, between, shown):
    show = b"BT /F1 10 Tf 0 0 Td (A) Tj ET"
    found = read_pages(pages([show, between, show, show]), 4)
    assert found[1] == shown
    assert [[g.text for g in page_] for page_ in (found[0], found[2], found[3])] == [["A"]] * 3
    # Read for page 0, dropped when page 1 ended without it, read again for
    # page 2, which page 3 takes over.
    assert len(font_reads) == 2


def test_a_warning_given_before_a_font_is_read_is_the_pages_and_not_the_fonts(font_reads):
    # The stray ) is read, and warned of, before the first Tf is: "unreadable", docs/conventions.md,
    # QPDF warns while it reads the content.
    found = read_pages(
        pages([b"BT /F1 10 Tf 0 0 Td (A) Tj ET )", b"BT /F1 10 Tf 0 0 Td (B) Tj ET"]), 2
    )
    assert found[0] == Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content")
    assert [g.text for g in found[1]] == ["B"]
    assert len(font_reads) == 1


# --- limits and arguments -----------------------------------------------------------


def test_the_codes_count_against_the_item_limit():
    data = page(b"BT /F1 10 Tf (AB) Tj ET")
    assert len(v2(data, Limits(max_items_per_page=2))) == 2
    with pytest.raises(LimitExceededError):
        v2(data, Limits(max_items_per_page=1))


def test_the_forms_are_counted_before_the_text_is_read():
    data = page(
        b"/X1 Do /X1 Do", xobjects=b"/X1 10 0 R", objects={10: form(b"BT /F1 10 Tf (A) Tj ET")}
    )
    with pytest.raises(LimitExceededError):
        v2(data, Limits(max_forms_per_page=1))


def test_the_rules_by_their_value_and_v1_by_default():
    data = page(b"BT /F1 10 Tf (A B) Tj ET")
    with pdfacts.open(data) as document:
        assert pdfacts.glyphs(document, 0, rules="v2") == pdfacts.glyphs(
            document, 0, rules=TextRules.V2
        )
        first = pdfacts.glyphs(document, 0)
        assert (
            first
            == pdfacts.glyphs(document, 0, rules=TextRules.V1)
            == pdfacts.glyphs(document, 0, rules="v1")
        )
        assert [g.text for g in first] == ["A", " ", "B"]
        assert pdfacts.glyphs(document, 0, rules=TextRules.V3) == pdfacts.glyphs(
            document, 0, rules="v3"
        )
        with pytest.raises(ValueError):
            pdfacts.glyphs(document, 0, rules="v4")


def test_no_glyph_takes_the_c_librarys_trigonometry(monkeypatch):
    data = page(b"BT /F1 10 Tf 0.9998 0.0175 -0.0175 0.9998 100 100 Tm (AB) Tj ET", rotate=90)
    before = v2(data)

    def fails(*arguments):
        raise AssertionError("the C library's trigonometry was taken")

    for name in ("atan", "atan2", "sin", "cos", "tan"):
        monkeypatch.setattr(math, name, fails)
    assert v2(data) == before
