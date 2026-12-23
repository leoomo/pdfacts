"""The name of a glyph's font and its fill colour, with TextRules.V2
(docs/conventions.md, "Glyphs, words and lines").

Each file is built byte by byte; names and colours are those it writes.
"""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import pytest

import pdfacts
from pdfacts import DisplayColour, Name, NameEncoding, TextRules, Unknown, UnknownReason
from pdfacts.backends.pdfium import PdfiumDocument
from pdfacts.backends.protocols import EngineFailure, FailureKind
from pdfacts.backends.qpdf import _QuietView

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build, stream  # noqa: E402

BLACK = DisplayColour(0, 0, 0, 255)
RED = DisplayColour(255, 0, 0, 255)
BLUE = DisplayColour(0, 0, 255, 255)
HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
# A font whose "a" is 500.8 thousandths wide.
WIDE = b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Wide /FirstChar 97 /LastChar 97"
WIDE += b" /Widths [500.8] /Encoding /WinAnsiEncoding >>"
FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 600 800] "
SPACES = b"/ColorSpace << /P /Pattern /A [/Pattern /DeviceRGB] /G /DeviceGray /B 9 0 R >> "
UNREADABLE = UnknownReason.UNREADABLE
INVALID = UnknownReason.INVALID


def file(*contents: bytes, objects: dict[int, bytes] | None = None) -> bytes:
    """A page for each of `contents`; /F1 is object 5, Helvetica, /F2 object 6."""
    kids = b" ".join(b"%d 0 R" % (20 + 2 * n) for n in range(len(contents)))
    pages: dict[int, bytes] = {}
    for n, content in enumerate(contents):
        pages[20 + 2 * n] = b"<< /Type /Page /Parent 2 0 R /Contents %d 0 R >>" % (21 + 2 * n)
        pages[21 + 2 * n] = stream(content)
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids ["
            + kids
            + b"] /Count %d" % len(contents)
            + b" /MediaBox [0 0 600 800] /Resources 3 0 R >>",
            3: b"<< /Font << /F1 5 0 R /F2 6 0 R >> /XObject << /X 7 0 R /Y 8 0 R >> "
            + SPACES
            + b"/ExtGState << /H << /ca 0.5 >> >> >>",
            5: HELVETICA,
            6: WIDE,
            7: stream(b"BT /F1 10 Tf 5 5 Td (x) Tj ET", FORM + b"/Matrix [2 0 0 2 30 40]"),
            8: stream(b"BT /F1 10 Tf (y) Tj ET", FORM + b"/Group << /S /Transparency >>"),
            9: b"[/Separation /Spot /DeviceGray 10 0 R]",
            10: b"<< /FunctionType 2 /Domain [0 1] /C0 [1] /C1 [0] /N 1 >>",
            **pages,
            **(objects or {}),
        },
        1,
    )


def read(data: bytes, page: int = 0, rules: TextRules = TextRules.V2) -> tuple[pdfacts.Glyph, ...]:
    with pdfacts.open(data) as document:
        glyphs = pdfacts.glyphs(document, page, rules=rules)
    assert isinstance(glyphs, tuple), glyphs
    return glyphs


def colours(data: bytes, page: int = 0) -> list[object]:
    return [glyph.fill_colour for glyph in read(data, page)]


def reasons(data: bytes, page: int = 0) -> set[object]:
    return {getattr(colour, "reason", colour) for colour in colours(data, page)}


# --- The name of the font ------------------------------------------------------------


@pytest.mark.parametrize("rules", [TextRules.V2, TextRules.V3])
def test_the_name_is_base_font_as_written(rules):
    glyphs = read(file(b"BT /F1 10 Tf (a) Tj /F2 10 Tf (a) Tj ET"), rules=rules)
    assert [glyph.font_name for glyph in glyphs] == [
        Name(b"Helvetica", "Helvetica", NameEncoding.UTF8),
        Name(b"ABCDEF+Wide", "ABCDEF+Wide", NameEncoding.UTF8),
    ]


@pytest.mark.parametrize(
    ("entry", "wanted"),
    [
        (b"/BaseFont /Caf#e9", Name(b"Caf\xe9", "Café", NameEncoding.LATIN1)),
        (b"", None),
        (b"/BaseFont (Wide)", Unknown(INVALID, "the font's /BaseFont is not a name")),
    ],
)
def test_other_values_of_base_font(entry, wanted):
    font = WIDE.replace(b"/BaseFont /ABCDEF+Wide", entry)
    (glyph,) = read(file(b"BT /F2 10 Tf (a) Tj ET", objects={6: font}))
    assert (glyph.text, glyph.font_name) == ("a", wanted)


def test_a_type_0_font_gives_its_own_name():
    objects = {
        6: b"<< /Type /Font /Subtype /Type0 /BaseFont /Own /Encoding /Identity-H"
        b" /DescendantFonts [11 0 R] >>",
        11: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Descendant /FontDescriptor 12 0 R"
        b" /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>",
        12: b"<< /Type /FontDescriptor /FontName /Descendant /Flags 4 /Ascent 800 /Descent -200 >>",
    }
    (glyph,) = read(file(b"BT /F2 10 Tf <0041> Tj ET", objects=objects))
    assert glyph.font_name == Name(b"Own", "Own", NameEncoding.UTF8)


# --- The fill colour ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "wanted"),
    [
        (b"BT /F1 10 Tf (a) Tj ET", [BLACK]),
        (b"BT /F1 10 Tf 1 0 0 rg (ab) Tj 0 0 1 rg (c) Tj ET", [RED, RED, BLUE]),
        (b"q 1 0 0 rg BT /F1 10 Tf (a) Tj ET Q BT /F1 10 Tf (b) Tj ET", [RED, BLACK]),
        (b"BT /F1 10 Tf 1 0 0 RG (a) Tj ET", [BLACK]),
        # The operators that show nothing make no text object.
        (b"BT /F1 10 Tf 1 0 0 rg () Tj [()] TJ [9] TJ [] TJ 0 0 1 rg (a) Tj ET", [BLUE]),
        (b"BT /F1 10 Tf [90 () 50 (a) 200 () (b)] TJ 1 0 0 rg (c) ' ET", [BLACK, BLACK, RED]),
        (b"BT /F1 10 Tf 5 Ts 80 Tz 1 0 0 rg [90 (a)] TJ 1 0 .2 1 7 9 Tm (b) Tj ET", [RED, RED]),
        # A form's own, and one drawn with the colour of the page.
        (b"1 0 0 rg /X Do 0 0 1 rg /X Do BT /F1 10 Tf (a) Tj ET", [RED, BLUE, BLUE]),
        # Colour spaces that are none of patterns.
        (b"/G cs 0 sc BT /F1 10 Tf (a) Tj ET", [BLACK]),
        (b"/B cs 1 scn BT /F1 10 Tf (a) Tj ET", [BLACK]),
        # The alpha is that of the state, without the groups'.
        (b"/H gs BT /F1 10 Tf (a) Tj ET", [DisplayColour(0, 0, 0, 128)]),
        (b"/H gs /Y Do", [BLACK]),
    ],
)
def test_the_colour_is_the_one_the_content_sets(content, wanted):
    assert colours(file(content)) == wanted


def test_none_where_the_render_mode_does_not_fill():
    shown = b"".join(b"%d Tr (a) Tj " % mode for mode in range(8))
    wanted = [None if mode in (1, 3, 5, 7) else RED for mode in range(8)]
    assert colours(file(b"BT /F1 10 Tf 1 0 0 rg " + shown + b"ET")) == wanted


def test_unknown_with_the_render_mode():
    (glyph,) = read(file(b"BT /F1 10 Tf 9 Tr (a) Tj ET"))
    assert isinstance(glyph.render_mode, Unknown)
    assert glyph.fill_colour == glyph.render_mode


@pytest.mark.parametrize(
    "sets",
    [
        b"/Pattern cs",
        b"/P cs",
        b"/A CS",
        b"/A cs 1 0 0 /Q scn",
        b"/G cs /Q SCN",
    ],
)
def test_a_pattern_anywhere_leaves_every_colour_of_the_page_unknown(sets):
    text = b"BT /F1 10 Tf 1 0 0 rg (a) Tj ET "
    data = file(text + sets, text)
    assert reasons(data) == {UNREADABLE}
    assert [glyph.text for glyph in read(data)] == ["a"]
    assert colours(data, 1) == [RED]


def test_a_pattern_a_form_sets():
    form = stream(b"/P cs BT /F1 10 Tf (x) Tj ET", FORM)
    text = b"BT /F1 10 Tf (a) Tj ET /X Do"
    assert reasons(file(text, objects={7: form})) == {UNREADABLE}
    # The form's own resources give the name another space.
    own = FORM + b"/Resources << /Font << /F1 5 0 R >> /ColorSpace << /P /DeviceGray >> >>"
    form = stream(b"/P cs BT /F1 10 Tf (x) Tj ET", own)
    assert colours(file(text, objects={7: form})) == [BLACK, BLACK]


def test_a_default_colour_space_that_is_a_pattern():
    with_default = {
        3: b"<< /Font << /F1 5 0 R >> /ColorSpace << /DefaultGray [/Pattern /DeviceGray] >> >>"
    }
    content = b"BT /F1 10 Tf /DeviceGray cs 0 sc (a) Tj ET"
    assert reasons(file(content, objects=with_default)) == {UNREADABLE}


def test_a_broken_colour_space_costs_the_colours_alone():
    """Nor the text and the colours of the next page, however many use it."""
    text = b"BT /F1 10 Tf 1 0 0 rg (a) Tj ET "
    pages = [text + b"/B cs"] * (_QuietView.BOUND + 2) + [text + b"/G cs", b"/H gs " + text]
    data = file(*pages, objects={9: b"[/ICCBased << /A 1 /A 2 >>]"})
    with pdfacts.open(data) as document:
        for page in range(len(pages)):
            glyphs = pdfacts.glyphs(document, page, rules=TextRules.V2)
            assert isinstance(glyphs, tuple), glyphs
            (glyph,) = glyphs
            if page < len(pages) - 2:
                assert isinstance(glyph.fill_colour, Unknown)
                assert glyph.fill_colour.reason is UNREADABLE
            else:
                assert not isinstance(glyph.fill_colour, Unknown)
        assert glyph.fill_alpha == 0.5
        assert document.warnings == ()


# --- PDFium's text and the operators, one for one -----------------------------------------


def test_text_placed_by_a_font_with_cut_widths():
    """PDFium takes 500 for the width 500.8: after 100 codes at size 10 its text
    lies 0.8 units before the place the file gives."""
    (*_, last) = read(file(b"BT /F2 10 Tf (" + b"a" * 100 + b") Tj 1 0 0 rg (a) Tj ET"))
    assert last.origin.x == pytest.approx(500.8)
    assert last.fill_colour == RED


@pytest.mark.parametrize(
    "change",
    [
        lambda paints: paints[:-1],
        lambda paints: (*paints, paints[-1]),
        lambda paints: paints[::-1],
        lambda paints: (paints[0], type(paints[1])(None, paints[1].fill_colour)),
    ],
)
def test_text_that_is_not_the_same_has_no_colour(monkeypatch, change):
    paints = PdfiumDocument.page_text_paints
    monkeypatch.setattr(PdfiumDocument, "page_text_paints", lambda *a: change(paints(*a)))
    data = file(b"BT /F1 10 Tf 1 0 0 rg (a) Tj 3 Tr (b) Tj ET")
    first, second = read(data)
    assert isinstance(first.fill_colour, Unknown)
    assert first.fill_colour.reason is UnknownReason.ENGINES_DISAGREE
    assert (first.text, second.text, second.fill_colour) == ("a", "b", None)


def test_a_page_pdfium_cannot_read_keeps_its_text(monkeypatch):
    def fails(self, index):
        raise EngineFailure(FailureKind.OTHER, "no page")

    monkeypatch.setattr(PdfiumDocument, "page_text_paints", fails)
    (glyph,) = read(file(b"BT /F1 10 Tf (a) Tj ET"))
    assert glyph.text == "a"
    assert glyph.fill_colour == Unknown(UNREADABLE, "PDFium cannot read the page: no page")


# --- Which readers ask for the colours ----------------------------------------------------


def test_words_and_lines_do_not_read_the_colours(monkeypatch):
    asked = []
    paints = PdfiumDocument.page_text_paints
    monkeypatch.setattr(
        PdfiumDocument, "page_text_paints", lambda *a: asked.append(a[1]) or paints(*a)
    )
    with pdfacts.open(file(b"BT /F1 10 Tf 1 0 0 rg (a-) Tj ET")) as document:
        pdfacts.lines(document, 0, rules=TextRules.V2)
        pdfacts.words(document, 0, rules=TextRules.V2)
        assert asked == []
        after = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == after
        assert asked == [0]
    with pdfacts.open(file(b"BT /F1 10 Tf 1 0 0 rg (a-) Tj ET")) as document:
        assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == after
    assert [(glyph.fill_colour, glyph.hyphen) for glyph in after] == [(RED, False), (RED, True)]


def test_v1_gives_not_read():
    (glyph,) = read(file(b"BT /F1 10 Tf (a) Tj ET"), rules=TextRules.V1)
    for value in (glyph.font_name, glyph.fill_colour):
        assert isinstance(value, Unknown)
        assert value.reason is UnknownReason.NOT_READ


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"font_name": "Helvetica"}, TypeError),
        ({"fill_colour": (0, 0, 0, 255)}, TypeError),
        ({"fill_colour": None}, ValueError),
        ({"fill_colour": BLACK, "fill_alpha": None, "render_mode": 3}, ValueError),
    ],
)
def test_a_glyph_refuses(changes, error):
    (glyph,) = read(file(b"BT /F1 10 Tf (a) Tj ET"))
    with pytest.raises(error):
        dataclasses.replace(glyph, **changes)
