"""The font a graphics state sets, with TextRules.V2 (ISO 32000-1, Table 58;
docs/conventions.md, "Glyphs, words and lines").

Each file is built byte by byte. The expected values come from the
construction: Helvetica's "i" is 222 thousandths wide, Courier's 600
(Helvetica.afm, Courier.afm).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import pdfacts
from pdfacts import TextRules, Unknown, UnknownReason
from pdfacts.backends import content_text
from pdfacts.backends import qpdf as qpdf_backend

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build, stream  # noqa: E402

HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
COURIER = b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>"
NOT_A_FONT = "the /Font of the graphics state is not an array of a reference to a font and a size"
IN_HELVETICA = (10.0, 2.22)
IN_COURIER = (20.0, 12.0)


def page(
    content: bytes, state: bytes = b"/Font [7 0 R 20]", objects: dict[int, bytes] | None = None
) -> bytes:
    """A page with the fonts /F1, Helvetica, and /F2, Courier, and the state /G."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R /F2 7 0 R >> /ExtGState << /G 6 0 R >>"
            b" /XObject << /X 8 0 R >> >> >>",
            4: stream(content),
            5: HELVETICA,
            6: b"<< /Type /ExtGState " + state + b" >>",
            7: COURIER,
            8: stream(b"BT 10 50 Td (ii) Tj ET", b"/Type /XObject /Subtype /Form /BBox [0 0 9 9]"),
            **(objects or {}),
        },
        1,
    )


def read(data: bytes, rules: TextRules = TextRules.V2):
    with pdfacts.open(data) as document:
        return pdfacts.glyphs(document, 0, rules=rules)


def pairs(data: bytes) -> list[tuple[float, float]]:
    """For each "ii" shown, the size and the step from the first to the second."""
    glyphs = read(data)
    assert isinstance(glyphs, tuple), glyphs
    assert [glyph.text for glyph in glyphs] == ["i"] * len(glyphs)
    return [
        (first.size, round(second.origin.x - first.origin.x, 6))
        for first, second in zip(glyphs[::2], glyphs[1::2], strict=True)
    ]


@pytest.mark.parametrize(
    ("content", "wanted"),
    [
        (b"BT /F1 10 Tf /G gs 10 100 Td (ii) Tj ET", [IN_COURIER]),
        (b"BT /G gs 10 100 Td (ii) Tj ET", [IN_COURIER]),
        (b"/G gs BT 10 100 Td (ii) Tj ET", [IN_COURIER]),
        (b"BT /G gs /F1 10 Tf 10 100 Td (ii) Tj ET", [IN_HELVETICA]),
        (
            b"BT /F1 10 Tf 10 100 Td (ii) Tj ET q /G gs BT 10 90 Td (ii) Tj ET Q"
            b" BT 10 80 Td (ii) Tj ET",
            [IN_HELVETICA, IN_COURIER, IN_HELVETICA],
        ),
        (b"/G gs /X Do", [IN_COURIER]),
    ],
    ids=["after Tf", "alone", "before BT", "before Tf", "in q and Q", "a form drawn after it"],
)
def test_a_gs_sets_the_font_and_the_size(content, wanted):
    assert pairs(page(content)) == wanted


def test_v3_reads_the_font_of_a_gs_as_well():
    glyphs = read(page(b"BT /F1 10 Tf /G gs 10 100 Td (ii) Tj ET"), TextRules.V3)
    assert [(glyph.size, round(glyph.origin.x, 6)) for glyph in glyphs] == [(20, 10), (20, 22)]


@pytest.mark.parametrize("state", [b"/ca 0.5", b"/Font null"])
def test_a_state_without_a_font_leaves_the_font(state):
    assert pairs(page(b"BT /F1 10 Tf /G gs 10 100 Td (ii) Tj ET", state)) == [IN_HELVETICA]


@pytest.mark.parametrize("operands", [b"/Missing", b"7", b"", b"0 " * 7])
def test_a_gs_that_names_no_state_leaves_the_font(operands):
    data = page(b"BT /F1 10 Tf " + operands + b" gs 10 100 Td (ii) Tj ET")
    assert pairs(data) == [IN_HELVETICA]


@pytest.mark.parametrize(
    "operands", [b"9 /G", b"/G /G", b"/G 9", b"/G" + b" 0" * 6, b"/G" + b" 0" * 7]
)
def test_a_gs_with_a_name_among_operands_it_does_not_take_may_set_a_font(operands):
    data = page(b"BT /F1 10 Tf " + operands + b" gs 10 100 Td (ii) Tj ET")
    assert read(data) == Unknown(
        UnknownReason.INVALID, "the gs of the content does not take one name"
    )


@pytest.mark.parametrize(
    ("font", "extra"),
    [
        (b"<< >>", {}),
        (COURIER[:-2] + b"/Widths [100] >>", {}),
        (COURIER.replace(b"/WinAnsiEncoding", b"9 0 R"), {9: b"<< /A ) >>"}),
    ],
    ids=["no font", "widths without a first code", "an encoding QPDF warns of"],
)
def test_a_font_no_text_is_shown_with_is_not_read(font, extra):
    data = page(
        b"q /G gs Q BT /F1 10 Tf 10 100 Td (ii) Tj /G gs /F1 10 Tf 0 -20 Td (ii) Tj ET /G gs",
        objects={7: font, **extra},
    )
    assert pairs(data) == [IN_HELVETICA] * 2
    with pdfacts.open(data) as document:
        pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert document.warnings == ()


VERTICAL = {
    7: b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-V"
    b" /DescendantFonts [9 0 R] >>",
    9: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /X >>",
}


@pytest.mark.parametrize("rules", [TextRules.V2, TextRules.V3])
def test_a_step_of_a_font_that_writes_vertically_is_not_taken_for_a_horizontal_one(rules):
    """A number of TJ moves down the page where the font writes vertically
    (ISO 32000-1, Table 109), which pdfacts does not read."""
    data = page(b"BT 10 100 Td /G gs [1000] TJ /F1 10 Tf (ii) Tj ET", objects=VERTICAL)
    found = read(data, rules)
    assert isinstance(found, Unknown)
    assert found.reason is UnknownReason.NOT_READ
    assert "/Identity-V" in found.detail


@pytest.mark.parametrize(
    "between", [b"[0] TJ /F1 10 Tf", b"[1000] TJ /F1 10 Tf 0 0 Td", b"[1000] TJ ET BT /F1 10 Tf"]
)
def test_a_step_that_moves_no_text_needs_no_font(between):
    data = page(b"BT /G gs " + between + b" (ii) Tj ET", objects=VERTICAL)
    assert pairs(data) == [IN_HELVETICA]


def test_a_step_at_size_zero_needs_no_font():
    data = page(b"BT 10 100 Td /G gs [1000] TJ /F1 10 Tf (ii) Tj ET", b"/Font [7 0 R 0]", VERTICAL)
    assert pairs(data) == [IN_HELVETICA]


def test_the_font_of_a_gs_is_asked_for_once_for_many_steps(monkeypatch):
    asked = []
    font = qpdf_backend._font_of_state
    monkeypatch.setattr(
        qpdf_backend, "_font_of_state", lambda at, fonts: asked.append(at) or font(at, fonts)
    )
    data = page(b"BT 10 100 Td /G gs [" + b"1 " * 1000 + b"] TJ /F1 10 Tf (ii) Tj ET")
    assert pairs(data) == [IN_HELVETICA]
    assert asked == [(7, 0)]


def test_a_step_with_the_font_of_a_gs_that_shows_no_text_itself():
    glyphs = read(page(b"BT 10 100 Td /G gs [-1000] TJ /F1 10 Tf (i) Tj ET"))
    assert [glyph.origin.x for glyph in glyphs] == [30.0]


WRONG = [
    b"/F1",
    b"5 0 R",
    b"[]",
    b"[7 0 R]",
    b"[7 0 R 20 0]",
    b"[20 7 0 R]",
    b"[/F2 20]",
    b"[null 20]",
    b"[99 0 R 20]",
    b"[7 0 R null]",
    b"[7 0 R (20)]",
    b"[7 0 R true]",
    b"[" + COURIER + b" 20]",
]


@pytest.mark.parametrize("font", WRONG)
def test_no_text_is_read_with_the_font_before_a_state_whose_font_is_wrong(font):
    data = page(b"BT /F1 10 Tf /G gs 10 100 Td (ii) Tj ET", b"/Font " + font)
    assert read(data) == Unknown(UnknownReason.INVALID, NOT_A_FONT)


@pytest.mark.parametrize("font", WRONG)
def test_a_font_set_after_it_makes_the_text_known(font):
    for after in (b"/F1 10 Tf", b"Q /F1 10 Tf", b"Q"):
        data = page(b"/F1 10 Tf q /G gs BT " + after + b" 10 100 Td (ii) Tj ET", b"/Font " + font)
        assert pairs(data) == [IN_HELVETICA]


def test_a_second_state_makes_the_text_known():
    data = page(
        b"BT /G gs /H gs 10 100 Td (ii) Tj ET",
        b"/Font [7 0 R]",
        {
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /ExtGState << /G 6 0 R /H << /Font [7 0 R 20] >> >> >> >>",
        },
    )
    assert pairs(data) == [IN_COURIER]


def test_text_after_a_step_of_unknown_size_is_not_read():
    """The 1000 of the TJ is one size, and the state does not say which."""
    data = page(b"BT /F1 10 Tf 10 100 Td /G gs [1000] TJ /F1 10 Tf (ii) Tj ET", b"/Font [7 0 R]")
    assert read(data) == Unknown(UnknownReason.INVALID, NOT_A_FONT)


@pytest.mark.parametrize(
    "after",
    [
        b"[1000] TJ ET BT /F1 10 Tf 10 100 Td",
        b"[1000] TJ /F1 10 Tf 0 0 Td",
        b"[1000] TJ /F1 10 Tf 0 TL T*",
        b"[1000] TJ /F1 10 Tf 1 0 0 1 10 100 Tm",
        b"[0] TJ /F1 10 Tf",
        b"() Tj /F1 10 Tf",
        b"[()] TJ /F1 10 Tf",
    ],
)
def test_text_whose_place_does_not_depend_on_the_unknown_font_is_known(after):
    data = page(b"BT 10 100 Td /G gs " + after + b" (ii) Tj ET", b"/Font [7 0 R]")
    assert pairs(data) == [IN_HELVETICA]
    assert read(data)[0].origin == pdfacts.Point(10.0, 100.0)


# QPDF warns of an object whose value it cannot read.
BROKEN = b"<< /A ) >>"


@pytest.mark.parametrize("objects", [{6: BROKEN}, {7: BROKEN}], ids=["the state", "the font"])
def test_a_state_qpdf_warns_of_may_have_set_a_font(objects):
    data = page(b"BT /F1 10 Tf /G gs 10 100 Td (ii) Tj ET", objects=objects)
    found = read(data)
    assert isinstance(found, Unknown)
    assert found.reason is UnknownReason.UNREADABLE
    assert pairs(page(b"BT /G gs /F1 10 Tf 10 100 Td (ii) Tj ET", objects=objects)) == [
        IN_HELVETICA
    ]


def test_a_broken_soft_mask_costs_no_font():
    data = page(
        b"BT /F1 10 Tf /G gs 10 100 Td (ii) Tj ET",
        b"/Font [7 0 R 20] /SMask 9 0 R",
        {9: BROKEN},
    )
    assert pairs(data) == [IN_COURIER]
    assert all(isinstance(glyph.fill_alpha, Unknown) for glyph in read(data))


def test_a_font_is_read_once_for_tf_and_gs(monkeypatch):
    reads = []
    entries = qpdf_backend._font_entries

    def counted(font):
        reads.append(font.objgen)
        return entries(font)

    monkeypatch.setattr(qpdf_backend, "_font_entries", counted)
    data = page(b"BT 10 100 Td /F2 20 Tf (ii) Tj /G gs (ii) Tj /F2 20 Tf /G gs (ii) Tj ET")
    assert pairs(data) == [IN_COURIER] * 3
    assert reads == [(7, 0)]


def test_v1_has_the_size_of_the_state_and_the_width_of_the_font_before():
    """A gap of PDFium, recorded in the conventions: 0.222 of 20 is 4.44."""
    first, second = read(page(b"BT /F1 10 Tf /G gs 10 100 Td (ii) Tj ET"), TextRules.V1)
    assert first.size == 20.0
    assert second.origin.x - first.origin.x == pytest.approx(4.44, abs=1e-3)


def test_a_saved_state_holds_every_part_of_the_state():
    state = content_text._State()
    for name in state.__slots__:
        setattr(state, name, object())
    saved = state.copy()
    assert all(getattr(saved, name) is getattr(state, name) for name in state.__slots__)


def test_a_number_of_a_tj_after_a_q():
    """The font is the one set before the q."""
    plain, saved = (
        read(page(b"/F1 10 Tf " + q + b" BT 10 100 Td [(i) -100 (i)] TJ ET")) for q in (b"", b"q")
    )
    assert [glyph.origin for glyph in saved] == [glyph.origin for glyph in plain]
    assert saved[1].origin.x == pytest.approx(10 + 2.22 + 1)
