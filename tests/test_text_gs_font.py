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
    data = page(b"BT /F1 10 Tf /G gs 10 100 Td (ii) Tj ET")
    assert read(data, TextRules.V3) == read(data, TextRules.V2)


@pytest.mark.parametrize("state", [b"/ca 0.5", b"/Font null"])
def test_a_state_without_a_font_leaves_the_font(state):
    assert pairs(page(b"BT /F1 10 Tf /G gs 10 100 Td (ii) Tj ET", state)) == [IN_HELVETICA]


@pytest.mark.parametrize("operands", [b"/Missing", b"7"])
def test_a_gs_that_names_no_state_leaves_the_font(operands):
    data = page(b"BT /F1 10 Tf " + operands + b" gs 10 100 Td (ii) Tj ET")
    assert pairs(data) == [IN_HELVETICA]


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


def test_a_step_in_a_font_whose_size_is_not_known_is_not_read():
    """The 1000 of the TJ is one size, whose the state does not say."""
    data = page(b"BT /F1 10 Tf 10 100 Td /G gs [1000] TJ /F1 10 Tf (ii) Tj ET", b"/Font [7 0 R]")
    assert read(data) == Unknown(UnknownReason.INVALID, NOT_A_FONT)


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
