"""The name of a glyph's font and its fill colour, with TextRules.V2
(docs/conventions.md, "Glyphs, words and lines").

Each file is built byte by byte; names and colours are those it writes.
"""

from __future__ import annotations

import dataclasses
import math
import os
import subprocess
import sys
import tracemalloc
import zlib
from pathlib import Path

import pytest

import pdfacts
from pdfacts import DisplayColour, Name, NameEncoding, TextRules, Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.pdfium import PdfiumDocument
from pdfacts.backends.protocols import EngineFailure, FailureKind
from pdfacts.backends.qpdf import _QuietView

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build, build_with_object_stream, stream  # noqa: E402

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
        # PixelFormat spaces that are none of patterns.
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


# --- What PDFium may read otherwise -------------------------------------------------------

# A name of 87 bytes; written as LONG it is too long for PDFium, which stops
# within its last bytes and finds SHORT.
WHOLE = b"/" + b"Z" * 85 + b"XY"
SHORT = WHOLE[:-1]
LONG = b"/" + b"#5A" * 84 + b"ZXY"
A_RED = stream(b"BT /F1 10 Tf 1 0 0 rg (a) Tj ET", FORM)
B_BLUE = stream(b"BT /F1 10 Tf 0 0 1 rg (b) Tj ET", FORM)


def resources(entries: bytes) -> bytes:
    return b"<< /Font << /F1 5 0 R >> " + entries + b" >>"


def test_a_form_whose_name_pdfium_cuts():
    """PDFium draws the blue b, at the place of the red a."""
    names = resources(b"/XObject << " + WHOLE + b" 7 0 R " + SHORT + b" 8 0 R >>")
    data = file(LONG + b" Do", objects={3: names, 7: A_RED, 8: B_BLUE})
    assert [glyph.text for glyph in read(data, rules=TextRules.V1)] == ["b"]
    assert [glyph.text for glyph in read(data)] == ["a"]
    assert reasons(data) == {UNREADABLE}


@pytest.mark.parametrize("op", [b"cs", b"CS"])
def test_a_colour_space_whose_name_pdfium_cuts(op):
    names = b"/ColorSpace << " + WHOLE + b" /DeviceRGB " + SHORT + b" /Pattern >>"
    data = file(LONG + b" " + op + b" BT /F1 10 Tf (a) Tj ET", objects={3: resources(names)})
    assert reasons(data) == {UNREADABLE}


def test_a_name_of_84_bytes_is_read_by_both():
    name = b"/" + b"Z" * 84
    names = resources(
        b"/XObject << " + name + b" 7 0 R >> /ColorSpace << " + name + b" /DeviceRGB >>"
    )
    data = file(name + b" cs " + name + b" Do", objects={3: names, 7: A_RED})
    assert colours(data) == [RED]


def test_a_form_that_one_engine_draws():
    """/Y named with another generation is now refused on open by rule A (#220):
    every value from QPDF is unknown (`engines-disagree`)."""
    x = A_RED.replace(b"/Subtype /Form", b"/Subtype (/Form)")
    names = resources(b"/XObject << /X 7 0 R /Y 8 1 R >>")
    data = file(b"/X Do /Y Do", objects={3: names, 7: x, 8: B_BLUE})
    detail = (
        "object 3 0 refers to 8 1 R, and the cross-reference gives object 8 "
        "with generation 0: QPDF reads null, PDFium object 8"
    )
    expected = Unknown(UnknownReason.ENGINES_DISAGREE, detail)
    with pdfacts.open(data) as document:
        assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == expected
        assert pdfacts.glyphs(document, 0, rules=TextRules.V3) == expected


def test_a_form_in_an_object_stream():
    """PDFium reads the stream, which sets a pattern colour; QPDF a dictionary."""
    form = stream(b"/Pattern cs 0 0 4 4 re f", FORM)
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources " + resources(b"/XObject << /X 6 0 R >>") + b" >>",
            4: stream(b"BT /F1 10 Tf 1 0 0 rg (a) Tj ET /X Do"),
            5: HELVETICA,
        },
        [(6, form)],
        {6: 0},
        1,
    )
    assert [glyph.text for glyph in read(data)] == ["a"]
    assert reasons(data) == {UNREADABLE}


def test_every_process_reads_the_colour_spaces_in_one_order(tmp_path):
    """Ten broken spaces of the first page spend the view; whether /Good, which
    both pages set, was read before them may not change from run to run."""
    broken = range(40, 50)
    spaces = b" ".join(b"/S%d [%d 0 R /DeviceRGB]" % (n - 40, n) for n in broken)
    names = resources(
        b"/XObject << /X 7 0 R >> /ColorSpace << /Good /DeviceGray " + spaces + b" >>"
    )
    form = stream(b"/Good cs BT /F1 10 Tf 1 0 0 rg (a) Tj ET", FORM + b"/Resources 3 0 R")
    first = b" ".join(b"/S%d cs" % n for n in range(10)) + b" /X Do"
    objects = {3: names, 7: form, **{n: b"<< /A 1 /A 2 >>" for n in broken}}
    path = tmp_path / "spaces.pdf"
    path.write_bytes(file(first, b"/X Do", objects=objects))
    script = (
        "import sys, pdfacts, pathlib\n"
        "with pdfacts.open(pathlib.Path(sys.argv[1]).read_bytes()) as document:\n"
        "    for page in (0, 1):\n"
        "        print(pdfacts.glyphs(document, page, rules=pdfacts.TextRules.V2)[0].fill_colour)\n"
    )
    answers = {
        subprocess.run(
            [sys.executable, "-c", script, str(path)],
            env={**os.environ, "PYTHONHASHSEED": str(seed)},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for seed in (1, 2, 3, 4, 5, 6)
    }
    assert len(answers) == 1, answers


def test_a_refused_page_is_not_asked_for_its_colours(monkeypatch):
    asked = []
    monkeypatch.setattr(PdfiumDocument, "page_text_paints", lambda *a: asked.append(a) or ())
    limits = pdfacts.Limits(max_items_per_page=1)
    with pdfacts.open(file(b"BT /F1 10 Tf (abc) Tj ET"), limits=limits) as document:
        with pytest.raises(pdfacts.LimitExceededError):
            pdfacts.glyphs(document, 0, rules=TextRules.V2)
    assert asked == []


# --- PDFium's text and the operators, one for one -----------------------------------------


def test_text_placed_by_a_font_with_cut_widths():
    """PDFium takes 500 for the width 500.8: after 100 codes at size 10 its text
    lies 0.8 units before the place the file gives."""
    (*_, last) = read(file(b"BT /F2 10 Tf (" + b"a" * 100 + b") Tj 1 0 0 rg (a) Tj ET"))
    assert last.origin.x == pytest.approx(500.8)
    assert last.fill_colour == RED


@pytest.mark.parametrize("x", [0, 10_000])
@pytest.mark.parametrize("angle", [0, 45, 90])
@pytest.mark.parametrize(("codes", "known"), [(120, True), (130, False)])
def test_the_distance_allowed_is_a_tenth_of_the_size(x, angle, codes, known):
    """0.008 units for each code at size 10: 0.96 and 1.04, in any direction."""
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    matrix = b"%.9f %.9f %.9f %.9f %d 0 Tm" % (cos, sin, -sin, cos, x)
    content = b"BT /F2 10 Tf " + matrix + b" (" + b"a" * codes + b") Tj 1 0 0 rg (a) Tj ET"
    *_, last = read(file(content))
    if known:
        assert last.fill_colour == RED
    else:
        assert isinstance(last.fill_colour, Unknown)
        assert last.fill_colour.reason is UnknownReason.ENGINES_DISAGREE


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


# --- Contents the engines split differently -------------------------------------------

DRAWN_RED = stream(b"BT /F1 10 Tf 1 0 0 rg (a) Tj ET", FORM)
DRAWN_BLUE = stream(b"BT /F1 10 Tf 0 0 1 rg (b) Tj ET", FORM)
TEXT = b"BT /F1 10 Tf (a) Tj ET "


@pytest.mark.parametrize(
    ("raw", "escaped"), [(b"\xff", b"#FF"), (b"\x80", b"#80"), (b"\x0b", b"#0B")]
)
def test_a_byte_one_engine_takes_for_white_space_leaves_the_colours_unknown(raw, escaped):
    names = {
        3: resources(b"/XObject << /Y 8 0 R /Y%b 7 0 R >>" % escaped),
        7: DRAWN_RED,
        8: DRAWN_BLUE,
    }
    assert reasons(file(b"/Y%b Do" % raw, objects=names)) == {UNREADABLE}
    # Written with its number, the byte is a part of the name for both.
    assert colours(file(b"/Y%b Do" % escaped, objects=names)) == [RED]
    # In a form too.
    outer = stream(b"/Y%b Do" % raw, FORM)
    assert reasons(file(b"/Z Do", objects={
        3: resources(b"/XObject << /Y 8 0 R /Y%b 7 0 R /Z 11 0 R >>" % escaped),
        7: DRAWN_RED, 8: DRAWN_BLUE, 11: outer,
    })) == {UNREADABLE}  # fmt: skip


def test_a_colour_space_named_with_such_a_byte():
    spaces = {3: resources(b"/ColorSpace << /Y /Pattern /Y#FF /DeviceRGB >>")}
    assert reasons(file(b"/Y\xff cs " + TEXT, objects=spaces)) == {UNREADABLE}


@pytest.mark.parametrize(
    "beside",
    [
        rb"(%b) pop",
        rb"(a(%b)\)\\) pop",
        b"% (%b\n",
        b"<< /K (%b) >> pop",
    ],
)
@pytest.mark.parametrize("byte", [b"\x0b", b"\x80", b"\xff"])
def test_such_a_byte_in_a_string_or_a_comment_costs_nothing(beside, byte):
    content = beside.replace(b"%b", byte) + b" 1 0 0 rg " + TEXT
    assert colours(file(content)) == [RED]


@pytest.mark.parametrize("before", [b"(a) pop", b"% (\n", b"<41> pop", b"(\\() pop << /K 1 >> pop"])
def test_such_a_byte_after_a_string_or_a_comment(before):
    assert reasons(file(before + b" 1 0 0\x0brg " + TEXT)) == {UNREADABLE}


def test_an_inline_image_leaves_the_colours_unknown():
    """Its 13 samples hold an EI at which one engine ends it."""
    image = b"BI /W 13 /H 1 /BPC 8 /CS /G ID Z EI /X Do %a EI /Y Do\n"
    assert reasons(file(image, objects={7: DRAWN_RED, 8: DRAWN_BLUE})) == {UNREADABLE}


PIXEL = b"BI /IM true /W 1 /H 1 /BPC 1 ID \x00\nEI "


@pytest.mark.parametrize(
    "image",
    [
        PIXEL,
        b"BI /Width 9 /Height 2 /ImageMask true /D [1 0] /I false ID abcd EI ",
        b"BI /W 3 /H 1 /BPC 8 ID \x01 \r\n EI ",
        b"BI/IM true/W 1/H 1/D[1 0]\nID \xff\nEI\n",
        b"BI /W 16 /H 1 ID (% EI ",
    ],
)
def test_an_image_whose_size_says_where_it_ends_costs_nothing(image):
    content = b"1 0 0 rg " + image + TEXT + image + b"/Y Do"
    objects = {8: DRAWN_BLUE}
    assert colours(file(content, objects=objects)) == [RED, BLUE]
    # PDFium finds both texts too.
    found = read(file(content, objects=objects), rules=TextRules.V1)
    assert "".join(glyph.text for glyph in found) == "ab"


@pytest.mark.parametrize(
    "image",
    [
        b"BI /IM true /W 1 /H 1 /F /RL ID \x00\nEI ",
        b"BI /W 1 /H 1 /CS /G /BPC 8 ID \x00\nEI ",
        b"BI /IM true /W 17 /H 1 ID \x00\nEI ",
        b"BI /IM true /W 1 /H 1 ID \x00a\nEI ",
        b"BI /W 1 /H 1 /D [1 0]ID \x00\nEI ",
        b"BI /IM true /#57 1 /H 1 ID \x00\nEI ",
        b"BI /IM true /W " + b"0" * 256 + b"1 /H 1 ID \x00\nEI ",
        b"BI /F /RL % BI\n/W 1 /H 1 ID \x00\nEI ",
        b"BI /IM true /W 1 /W 9 /H 1 ID \x00\nEI ",
        b"BI /IM true /W 1 /H 1 /K 2 ID \x00\nEI ",
        b"BI /IM true /W 1 /H 1 x /K ID \x00\nEI ",
        b"BI /IM true /W 1 ID \x00\nEI ",
        b"BI /W 1 /H 0 ID \x00\nEI ",
        b"BI /W 1 /H -1 ID \x00\nEI ",
        b"BI /W true /H 1 ID \x00\nEI ",
        b"BI /IM true /W 1 /H 1 ID%\x00\nEI ",
        b"BI /W 1 /H 1 " + b"/I true " * 9 + b"ID \x00\nEI ",
    ],
)
def test_another_image_leaves_the_colours_unknown(image):
    if image.startswith(b"BI /IM true /W " + b"0" * 256):
        # Header number over 255 bytes in content -> rule B (#220) unknown text.
        expected = Unknown(
            UNREADABLE,
            "the content writes a number of more than 255 bytes, of which PDFium reads 255",
        )
        with pdfacts.open(file(b"1 0 0 rg " + image + TEXT)) as document:
            assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == expected
            assert pdfacts.glyphs(document, 0, rules=TextRules.V3) == expected
        return
    assert reasons(file(b"1 0 0 rg " + image + TEXT)) == {UNREADABLE}


def test_a_name_that_draws_nothing_for_qpdf():
    """A reference of a generation the object has not now triggers rule A (#220)."""
    broken = {
        3: resources(b"/XObject << /Y 8 1 R >>"),
        8: stream(b"/Pattern cs 0 0 1 1 re f", FORM),
    }
    detail = (
        "object 3 0 refers to 8 1 R, and the cross-reference gives object 8 "
        "with generation 0: QPDF reads null, PDFium object 8"
    )
    with pdfacts.open(file(b"1 0 0 rg " + TEXT + b"/Y Do", objects=broken)) as document:
        assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == Unknown(
            UnknownReason.ENGINES_DISAGREE, detail
        )


def test_an_image_pdfium_ends_before_qpdf_does():
    """The width is spelled so that the engines read two numbers or keys."""
    drawn = {7: DRAWN_RED, 8: DRAWN_BLUE}
    content_key = b"BI /#57 112 /H 1 /IM true ID Z EI /Y Do [ \x01 EI /X Do"
    assert reasons(file(content_key, objects=drawn)) == {UNREADABLE}
    long_w = b"/W " + b"0" * 256 + b"112"
    content_long = b"BI " + long_w + b" /H 1 /IM true ID Z EI /Y Do [ \x01 EI /X Do"
    expected_b = Unknown(
        UnknownReason.UNREADABLE,
        "the content writes a number of more than 255 bytes, of which PDFium reads 255",
    )
    with pdfacts.open(file(content_long, objects=drawn)) as document:
        assert pdfacts.glyphs(document, 0, rules=TextRules.V2) == expected_b
        assert pdfacts.glyphs(document, 0, rules=TextRules.V3) == expected_b
    names = {3: resources(b"/XObject << /Y 8 0 R /Y#FF 7 0 R >>"), **drawn}
    for after in (b"%", b"("):
        content = b"BI /W 1 /H 1 /D [1 0]ID" + after + b"Z EI /Y\xff Do"
        assert reasons(file(content, objects=names)) == {UNREADABLE}


def test_a_comment_at_the_end_of_one_stream_of_several():
    """Both engines go on with it in the next stream, to the end of its line."""
    objects = {
        21: b"[11 0 R 12 0 R]",
        11: stream(b"1 0 0 rg % red"),
        12: stream(b"0 0 1 rg\n" + TEXT),
    }
    assert colours(file(b"", objects=objects)) == [RED]
    objects[11] = stream(b"1 0 0 rg % red\n")
    assert colours(file(b"", objects=objects)) == [BLUE]
    objects[11] = stream(b"0 1 0 rg (100%) pop")
    assert colours(file(b"", objects=objects)) == [BLUE]


@pytest.mark.parametrize(
    "empty",
    [stream(zlib.compress(b""), b"/Filter /FlateDecode"), stream(b">", b"/Filter /ASCIIHexDecode")],
    ids=["flate", "hex"],
)
def test_a_part_that_nothing_comes_out_of(empty):
    """PDFium reads what is in the file in its place, so it finds other tokens."""
    drawn = {21: b"[11 0 R 12 0 R 13 0 R]", 7: DRAWN_RED, 8: DRAWN_BLUE}
    drawn[11] = stream(b"BI")
    drawn[13] = stream(b"/W 112 /H 1 /IM true ID Z EI /Y Do [ \x01 EI /X Do")
    assert reasons(file(b"", objects={**drawn, 12: empty})) == {UNREADABLE}
    # One that is empty in the file, or holds a space, is nothing for both.
    nothings = [stream(b""), stream(b"", b"/Filter []"), stream(b"", b"/Filter /FlateDecode")]
    nothings.append(stream(zlib.compress(b" "), b"/Filter /FlateDecode"))
    for nothing in nothings:
        assert colours(file(b"", objects={**drawn, 12: nothing})) == [RED]


def test_a_part_whose_code_pdfium_reads():
    drawn = {21: b"[11 0 R 12 0 R]", 7: DRAWN_RED, 8: DRAWN_BLUE, 12: stream(b"/X Do")}
    drawn[11] = stream(b"> /Y Do %", b"/Filter /ASCIIHexDecode")
    assert reasons(file(b"", objects=drawn)) == {UNREADABLE}


@pytest.mark.parametrize(
    ("raw", "colour"),
    [
        (zlib.compress(b""), [RED]),
        (b"H\x89\x02\x080\0\0\0\0\x01", [RED]),
        # PDFium reads a word that is an operator, or a delimiter.
        (b"x\x9c\x03\0\0\0\0\x01 q", None),
        (b"x\x9c\x03\0\0\0\0\x01 (", None),
        (b"x\x9c\x03\0\0\0\0\x01 1", None),
    ],
)
def test_an_empty_first_part_costs_nothing(raw, colour):
    objects = {
        21: b"[13 0 R 11 0 R 12 0 R]",
        13: stream(b" "),
        11: stream(raw, b"/Filter /FlateDecode"),
        12: stream(b"/X Do"),
        7: DRAWN_RED,
    }
    data = file(b"", objects=objects)
    if colour is None:
        assert reasons(data) == {UNREADABLE}
    else:
        assert colours(data) == colour


def test_the_words_of_an_empty_part():
    """A word for PDFium that is an operator has printable characters alone."""
    alike = qpdf_backend._NO_OPERATOR.fullmatch
    for byte in range(256):
        word = bytes((byte,))
        blank, printable = word in b"\0\t\n\f\r \x80\xff", 0x21 <= byte <= 0x7E
        assert bool(alike(word)) == (not printable)
        assert bool(alike(b"\x01" + word)) == (blank or word not in b"()<>[]{}/%")
        assert bool(alike(word + b"\x01")) == (blank or word not in b"()<>[]{}/%")
        assert bool(alike(b"q" + word)) == (not blank and not printable)


def test_the_header_of_an_image_is_read_to_its_second_key_only():
    content = b"BI " + b"/Width 100000000 " * 100_000 + b"/H 1 ID x EI "
    start = len(content) - 5
    tracemalloc.start()
    try:
        assert not qpdf_backend._ends_alike(content, 0, start, start + 2)
        assert tracemalloc.get_traced_memory()[1] < 20_000
    finally:
        tracemalloc.stop()


def test_words_and_lines_do_not_look_at_the_content_again(monkeypatch):
    looked = []
    real = qpdf_backend._read_alike
    monkeypatch.setattr(
        qpdf_backend, "_read_alike", lambda *given: looked.append(given[1]) or real(*given)
    )
    objects = {7: stream(PIXEL + TEXT, FORM)}
    with pdfacts.open(file(PIXEL + TEXT + b"/X Do " * 3, objects=objects)) as document:
        pdfacts.words(document, 0, rules=TextRules.V2)
        pdfacts.lines(document, 0, rules=TextRules.V3)
        assert looked == []
        found = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        pdfacts.glyphs(document, 0, rules=TextRules.V3)
    # The form's content and the page's, each once.
    assert looked == [(7, 0), (20, 0)]
    assert [glyph.fill_colour for glyph in found] == [BLACK] * 4
