"""PDFium's own fonts in place of those a file does not embed (issue #241).

PDFium has one variable font without serifs and one with, for the whole process, and
leaves them as the glyph drawn last needed them. What a new process gives is what
every process has to give, but for the width of two characters, which
test_the_two_characters_of_another_width has.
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
from synthetic.builder import PageSpec, document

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
import json, sys
import pdfacts
from pdfacts.backends import pdfium
pdfium._reset_substitutes = lambda: None
with pdfacts.open(sys.stdin.buffer.read()) as opened:
    found = pdfacts.glyphs(opened, 0)
print(json.dumps([(g.box.p1.x, g.box.p1.y, g.box.p3.x, g.box.p3.y) for g in found]))
"""


def in_a_new_process(data: bytes) -> list[tuple[float, ...]]:
    """The boxes of a process that has drawn nothing and reset nothing."""
    done = subprocess.run([sys.executable, "-c", READ], input=data, capture_output=True, check=True)
    return [tuple(box) for box in json.loads(done.stdout)]


def boxes(data: bytes) -> list[tuple[float, ...]]:
    with pdfacts.open(data) as opened:
        found = pdfacts.glyphs(opened, 0)
    return [(g.box.p1.x, g.box.p1.y, g.box.p3.x, g.box.p3.y) for g in found]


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
    shape it has in a new process: these two are a thousandth narrower, always."""
    data = text(SANS, None, codes=b"N\xd1")
    new, given = in_a_new_process(data), boxes(data)
    widths = [[box[2] - box[0] for box in found] for found in (new, given)]
    assert widths[1] == [width - 1 for width in widths[0]]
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
