"""PDFium's own fonts in place of those a file does not embed (issue #241).

PDFium has one variable font without serifs and one with, for the whole process, and
leaves them as the glyph drawn last needed them. What a new process gives is what
every process has to give, but for the width of two characters, which
test_the_two_characters_of_another_width has. The referee is PDFium itself in a new
process, read with pypdfium2.
"""

import gc
import json
import subprocess
import sys

import pypdfium2
import pypdfium2.raw as pdfium_c
import pytest

import pdfacts
from pdfacts.core import runtime
from synthetic import cases
from synthetic.builder import PageSpec, build, document, stream

# Every character of WinAnsiEncoding but the space, what a string has to escape,
# and N and N with a tilde.
CODES = bytes(
    code
    for code in range(33, 256)
    if code not in b"()\\N\xd1" and code not in (127, 129, 141, 143, 144, 157, 160, 173)
)
SANS, SERIF = (b"Verdana", 32), (b"Georgia", 34)


def text(
    font: tuple[bytes, int], width: int | None, weight: int = 400, codes: bytes = CODES
) -> bytes:
    """A page with `codes` in a font that is not embedded. Each is said to be `width`
    thousandths wide."""
    name, flags = font
    widths = b"" if width is None else b"/Widths [%s]" % (b"%d " % width * 223)
    entry = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /%s /Encoding /WinAnsiEncoding "
        b"/FirstChar 33 /LastChar 255 %s /FontDescriptor << /Type /FontDescriptor "
        b"/FontName /%s /Flags %d /FontWeight %d /ItalicAngle 0 /Ascent 900 /Descent -200 "
        b"/CapHeight 700 /FontBBox [0 -200 1000 900] >> >>"
    ) % (name, widths, name, flags, weight)
    shown = b"BT /F1 1000 Tf (%s) Tj ET" % codes
    return document([PageSpec(b"/MediaBox [0 0 300000 1000]", shown)], font=entry)


READ = """
import ctypes, json, sys
import pypdfium2
import pypdfium2.raw as pdfium_c
# The policy pdfacts installs, written here without it: a font info whose
# callbacks are all null, so that PDFium uses no font of the host.
info = pdfium_c.FPDF_SYSFONTINFO()
info.version = 1
pdfium_c.FPDF_SetSystemFontInfo(info)
page = pypdfium2.PdfDocument(sys.stdin.buffer.read())[0]
text = page.get_textpage()
found = []
for n in range(text.count_chars()):
    left, _, right, _ = text.get_charbox(n, loose=True)
    x, y = ctypes.c_double(), ctypes.c_double()
    pdfium_c.FPDFText_GetCharOrigin(text.raw, n, x, y)
    found.append((left, right, x.value))
print(json.dumps(found))
"""


def in_a_new_process(data: bytes) -> list[tuple[float, ...]]:
    """For each character, the left and right of its loose box and its origin's x,
    as PDFium gives them in a process that has drawn nothing, read with pypdfium2:
    TextRules.V1 is PDFium's reading (docs/conventions.md)."""
    done = subprocess.run([sys.executable, "-c", READ], input=data, capture_output=True, check=True)
    return [tuple(found) for found in json.loads(done.stdout)]


def boxes(data: bytes) -> list[tuple[float, ...]]:
    """The same of each glyph of TextRules.V1, which takes along the baseline the
    extent of PDFium's loose box."""
    with pdfacts.open(data) as opened:
        found = pdfacts.glyphs(opened, 0)
    return [(g.box.p1.x, g.box.p3.x, g.origin.x) for g in found]


def draw(data: bytes) -> bytes:
    with pdfacts.open(data) as opened:
        return opened.pages[0].render(scale=0.01).data


@pytest.mark.parametrize("font", [SANS, SERIF], ids=["sans", "serif"])
@pytest.mark.parametrize("width", [None, 600], ids=["no widths", "widths"])
def test_what_was_drawn_before_changes_no_box(font, width):
    data = text(font, width)
    expected = in_a_new_process(data)
    assert len(expected) == len(CODES)
    for drawn in (200, 1000, None):
        for other in (SANS, SERIF):
            draw(text(other, drawn, weight=900))
            assert boxes(data) == expected


def test_the_two_characters_of_another_width():
    """No weight and width PDFium can be told give the font without serifs exactly the
    shape it has in a new process: N and N with a tilde are a thousandth of the size
    narrower, always. Without /Widths, each moves the glyphs after it as far."""
    data = text(SANS, None, codes=b"NH\xd1B")
    new, given = in_a_new_process(data), boxes(data)
    widths = [[right - left for left, right, _ in found] for found in (new, given)]
    assert [a - b for a, b in zip(widths[0], widths[1], strict=True)] == [1, 0, 1, 0]
    origins = [[origin for _, _, origin in found] for found in (new, given)]
    assert [a - b for a, b in zip(origins[0], origins[1], strict=True)] == [0, 1, 1, 2]
    draw(text(SANS, 1000))
    assert boxes(data) == given


@pytest.mark.parametrize("font", [SANS, SERIF], ids=["sans", "serif"])
def test_nor_what_other_code_draws_and_keeps_open(font):
    """PDFium keeps what it drew while a font that uses it is open."""
    data = text(font, 600)
    expected = in_a_new_process(data)
    held = []
    for width in (200, 1000, 200, 1000):
        # Its text object holds the font, and that the outlines made so far.
        page = pypdfium2.PdfDocument(text(font, width))[0]
        page.render(scale=0.01)
        held.append(page)
        assert boxes(data) == expected
        assert boxes(data) == expected


def test_a_page_is_drawn_the_same_again():
    """The widths of this font are PDFium's, taken as the page is loaded."""
    data = cases.verdana_text().data
    with pdfacts.open(data) as opened:
        first = opened.pages[0].render().data
    for width in (200, 1000):
        draw(text(SANS, width, weight=900))
        with pdfacts.open(data) as opened:
            assert opened.pages[0].render().data == first
            assert opened.pages[0].render().data == first


@pytest.mark.parametrize("fails", [False, True])
def test_what_resets_the_fonts_is_closed(monkeypatch, fails):
    """Also when PDFium cannot, which is a failure of the call."""
    held = {"pages": 0, "documents": 0}

    def counted(name, kind, step):
        call = getattr(pdfium_c, name)

        def counting(*given):
            held[kind] += step
            return call(*given)

        monkeypatch.setattr(pdfium_c, name, counting)

    with pdfacts.open(text(SANS, 600)) as opened:
        gc.collect()
        with runtime.engine():
            pass
        counted("FPDF_LoadPage", "pages", 1)
        counted("FPDF_ClosePage", "pages", -1)
        counted("FPDF_LoadMemDocument64", "documents", 1)
        counted("FPDF_CloseDocument", "documents", -1)
        if fails:
            monkeypatch.setattr(pdfium_c, "FPDFFont_GetGlyphPath", lambda *given: None)
            with pytest.raises(pdfacts.PdfactsError, match="substitute fonts"):
                pdfacts.glyphs(opened, 0)
        else:
            assert pdfacts.glyphs(opened, 0)
        assert held == {"pages": 0, "documents": 0}


def descriptor_font(name: bytes, flags: int, weight: int, angle: int) -> bytes:
    """A font that is not embedded, with widths 0, a weight and a slant of its own."""
    return (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /%s /Encoding /WinAnsiEncoding "
        b"/FirstChar 72 /LastChar 72 /Widths [0] /FontDescriptor << /Type /FontDescriptor "
        b"/FontName /%s /Flags %d /FontWeight %d /ItalicAngle %d /Ascent 900 /Descent -200 "
        b"/CapHeight 700 /FontBBox [0 -200 1000 900] >> >>"
    ) % (name, name, flags, weight, angle)


def test_a_file_that_knew_the_next_slants_would_keep_the_fonts_as_drawn():
    """Why the slants begin where no file can know: PDFium keeps the outlines of the
    reset by glyph, weight, width and slant, and a file can write the same. One that
    wrote the slants the reset takes next would take their places first. An engine
    upgrade that keeps outlines otherwise makes this fail."""
    from pdfacts.backends import pdfium

    data = text(SANS, 600, codes=b"H")
    expected = in_a_new_process(data)
    following = pdfium._slant
    fonts = b" ".join(b"/A%d %d 0 R" % (n, 5 + n) for n in range(30))
    shown = b"BT 1 Tr 22 22 Td " + b" ".join(b"/A%d 24 Tf (H) Tj" % n for n in range(30)) + b" ET"
    other = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 900 100] /Contents 4 0 R "
            b"/Resources << /Font << %s >> >> >>" % fonts,
            4: stream(shown),
            # The weight of the reset, and the slants it takes next.
            **{5 + n: descriptor_font(b"Verdana", 32, 469, -(following + n)) for n in range(30)},
        },
        1,
    )
    with pdfacts.open(other) as held:
        held.pages[0].render()
        draw(text(SANS, 1000, 900, b"H"))
        assert boxes(data) != expected


SLANT = "from pdfacts.backends import pdfium; print(pdfium._slant)"


def test_each_process_begins_its_slants_elsewhere():
    found = {
        subprocess.run([sys.executable, "-c", SLANT], capture_output=True, check=True).stdout
        for _ in range(3)
    }
    assert len(found) == 3


@pytest.mark.parametrize(
    "where", ["FPDFPage_GetObject", "FPDFTextObj_GetFont", "FPDFFont_GetGlyphPath"]
)
def test_an_interrupt_while_resetting_leaves_nothing_open(monkeypatch, where):
    """Once a handle is held. Between a load's return and the name that holds it, an
    interrupt leaks the handle, as it does where open() loads a document."""
    from pdfacts.backends import pdfium

    counts = {"documents": 0, "pages": 0}
    for name, kind, step in (
        ("FPDF_LoadMemDocument64", "documents", 1),
        ("FPDF_CloseDocument", "documents", -1),
        ("FPDF_LoadPage", "pages", 1),
        ("FPDF_ClosePage", "pages", -1),
    ):
        call = getattr(pdfium_c, name)

        def counting(*given, call=call, kind=kind, step=step):
            found = call(*given)
            if found or step < 0:
                counts[kind] += step
            return found

        monkeypatch.setattr(pdfium_c, name, counting)
    real = getattr(pdfium_c, where)

    def interrupted(*given):
        real(*given)
        raise KeyboardInterrupt

    monkeypatch.setattr(pdfium_c, where, interrupted)
    with runtime.engine(), pytest.raises(KeyboardInterrupt):
        pdfium._reset_substitutes()
    assert counts == {"documents": 0, "pages": 0}
