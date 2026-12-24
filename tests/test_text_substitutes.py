"""PDFium's own fonts in place of those a file does not embed (issue #241).

PDFium has one variable font without serifs and one with, for the whole process,
and leaves them as the glyph drawn last needed them. The expected values are the
construction's, or a relation: the same boxes whatever was drawn before. How the
boxes compare with those of a process that has drawn nothing is measured on the
corpus, outside the tests (the pull request of #241).
"""

import gc
import inspect
import sys

import pypdfium2
import pypdfium2.raw as pdfium_c
import pytest

import pdfacts
from pdfacts.backends import pdfium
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


def boxes(data: bytes) -> list[tuple[float, ...]]:
    """For each glyph of TextRules.V1, the left and right of its box along the
    baseline and its origin's x."""
    with pdfacts.open(data) as opened:
        found = pdfacts.glyphs(opened, 0)
    return [(g.quad.p1.x, g.quad.p3.x, g.origin.x) for g in found]


def draw(data: bytes) -> bytes:
    with pdfacts.open(data) as opened:
        return opened.pages[0].render(scale=0.01).data


@pytest.mark.parametrize("font", [SANS, SERIF], ids=["sans", "serif"])
@pytest.mark.parametrize("width", [None, 600], ids=["no widths", "widths"])
def test_what_was_drawn_before_changes_no_box(font, width):
    data = text(font, width)
    expected = boxes(data)
    assert len(expected) == len(CODES)
    if width is not None:
        # The origins, from the construction: 600 thousandths of 1000 apart.
        assert [origin for _, _, origin in expected] == [600.0 * n for n in range(len(CODES))]
    for drawn in (200, 1000, None):
        for other in (SANS, SERIF):
            draw(text(other, drawn, weight=900))
            assert boxes(data) == expected


@pytest.mark.parametrize("font", [SANS, SERIF], ids=["sans", "serif"])
def test_nor_what_other_code_draws_and_keeps_open(font):
    """PDFium keeps what it drew while a font that uses it is open."""
    data = text(font, 600)
    expected = boxes(data)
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


HANDLES = (
    ("FPDF_LoadMemDocument64", "FPDF_CloseDocument"),
    ("FPDF_LoadPage", "FPDF_ClosePage"),
    ("FPDFText_LoadPage", "FPDFText_ClosePage"),
)


def count_handles(monkeypatch) -> dict[str, int]:
    """The handles of documents, pages and text pages held, counted from here."""
    held = dict.fromkeys((load for load, _ in HANDLES), 0)
    for load, close in HANDLES:
        for name, step in ((load, 1), (close, -1)):
            call = getattr(pdfium_c, name)

            def counting(*given, call=call, load=load, step=step):
                found = call(*given)
                if found or step < 0:
                    held[load] += step
                return found

            monkeypatch.setattr(pdfium_c, name, counting)
    return held


@pytest.mark.parametrize(
    "fails", [None, "FPDFFont_GetGlyphPath", "FPDFText_CountChars"], ids=["none", "set", "measure"]
)
def test_what_sets_and_measures_the_fonts_is_closed(monkeypatch, fails):
    """Also when PDFium cannot, which is a failure of the call."""
    with pdfacts.open(text(SANS, 600)) as opened:
        gc.collect()
        with runtime.engine():
            pass
        # As the first time: the fonts are set, and measured.
        monkeypatch.setattr(pdfium, "_settled", None)
        held = count_handles(monkeypatch)
        if fails:
            monkeypatch.setattr(pdfium_c, fails, lambda *given: None)
            with pytest.raises(pdfacts.PdfactsError, match="substitute fonts"):
                pdfacts.glyphs(opened, 0)
        else:
            assert pdfacts.glyphs(opened, 0)
        assert set(held.values()) == {0}


def descriptor_font(name: bytes, flags: int, weight: int, angle: int) -> bytes:
    """A font that is not embedded, with widths 0, a weight and a slant of its own."""
    return (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /%s /Encoding /WinAnsiEncoding "
        b"/FirstChar 72 /LastChar 72 /Widths [0] /FontDescriptor << /Type /FontDescriptor "
        b"/FontName /%s /Flags %d /FontWeight %d /ItalicAngle %d /Ascent 900 /Descent -200 "
        b"/CapHeight 700 /FontBBox [0 -200 1000 900] >> >>"
    ) % (name, name, flags, weight, angle)


# The name, flags and weight of a font PDFium gives each of its two fonts.
WITHOUT_SERIFS = (b"Verdana", 32, 469)
WITH_SERIFS = (b"Georgia", 34, 375)


def holding_the_slants(first: int, count: int, font=WITHOUT_SERIFS) -> bytes:
    """A file whose fonts take the places of PDFium's outlines for the slants
    `first` to `first + count - 1`: the weight of one of the two fonts, the one
    without serifs unless `font` says otherwise, widths 0, and those slants,
    drawn as outlines (Tr 1)."""
    fonts = b" ".join(b"/A%d %d 0 R" % (n, 5 + n) for n in range(count))
    shown = b"BT 1 Tr 22 22 Td " + b" ".join(b"/A%d 24 Tf (H) Tj" % n for n in range(count))
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 900 100] /Contents 4 0 R "
            b"/Resources << /Font << %s >> >> >>" % fonts,
            4: stream(shown + b" ET"),
            **{5 + n: descriptor_font(*font, -(first + n)) for n in range(count)},
        },
        1,
    )


def settled() -> None:
    """The fonts measured and set once, as before any page after the first."""
    with pdfacts.open(text(SANS, 600, codes=b"H")) as opened:
        pdfacts.glyphs(opened, 0)
    assert pdfium._settled is not None


def test_a_file_that_knew_the_next_slants_changes_no_box(monkeypatch):
    """PDFium keeps the outlines of the fonts by glyph, weight, width and slant, and
    a file can write the same; the slants it took are found by the measurement
    after each, and passed. An engine upgrade that keeps outlines otherwise makes
    the count of tries fail."""
    data = text(SANS, 600, codes=b"H")
    expected = boxes(data)
    settled()
    monkeypatch.setattr(pdfium, "_slant", 1000)
    tried = []
    real = pdfium._set_substitutes
    monkeypatch.setattr(pdfium, "_set_substitutes", lambda: tried.append(pdfium._slant) or real())
    with pdfacts.open(holding_the_slants(1000, 3)) as held:
        held.pages[0].render()
        draw(text(SANS, 1000, 900, b"H"))
        assert boxes(data) == expected
    # Three slants held, and the fourth set the fonts.
    assert tried[:4] == [1000, 1001, 1002, 1003]


def test_a_file_that_held_more_slants_than_are_tried_is_a_failure(monkeypatch):
    settled()
    monkeypatch.setattr(pdfium, "_slant", 5000)
    with pdfacts.open(holding_the_slants(5000, pdfium._TRIES)) as held:
        held.pages[0].render()
        draw(text(SANS, 1000, 900, b"H"))
        with pdfacts.open(text(SANS, 600, codes=b"H")) as opened:
            with pytest.raises(pdfacts.PdfactsError, match="substitute fonts"):
                pdfacts.glyphs(opened, 0)


@pytest.mark.parametrize(
    ("face", "font"), [(SANS, WITHOUT_SERIFS), (SERIF, WITH_SERIFS)], ids=["sans", "serif"]
)
def test_the_first_time_a_slant_that_sets_nothing_is_not_taken_for_the_setting(
    monkeypatch, face, font
):
    """Review of #241: the first time, the boxes after the fonts are set count only
    where each font's differ from those after the fonts were set otherwise. Here
    another user of PDFium holds the slant of the first try for one font; the
    second try sets them. The glyphs of the font with serifs come after those of
    the other, and move with them: their sizes tell whether it was set."""
    data = text(face, 600, codes=b"H")
    expected = boxes(data)
    monkeypatch.setattr(pdfium, "_settled", None)
    monkeypatch.setattr(pdfium, "_slant", 7000)
    # The tries take 7000 to set otherwise, 7001 to set, 7002 and 7003 likewise.
    held = pypdfium2.PdfDocument(holding_the_slants(7001, 1, font))[0]
    held.render()
    other = pypdfium2.PdfDocument(text(face, 1000, 900, b"H"))[0]
    other.render(scale=0.01)
    assert boxes(data) == expected
    assert pdfium._slant == 7004
    draw(text(face, 200, 900, b"H"))
    assert boxes(data) == expected


def test_the_slants_go_on_from_1_after_the_last(monkeypatch):
    monkeypatch.setattr(pdfium, "_slant", pdfium._MOST_SLANT)
    with runtime.engine():
        pdfium._set_substitutes()
        assert pdfium._slant == 1
        pdfium._set_substitutes()
        assert pdfium._slant == 2


def test_the_fonts_are_set_where_they_were_changed_and_only_there(monkeypatch):
    """PDFium keeps one more outline each time they are set, while a font that
    uses it is open: a page loaded again sets nothing."""
    settled()
    tried = []
    real = pdfium._set_substitutes
    monkeypatch.setattr(pdfium, "_set_substitutes", lambda: tried.append(1) or real())
    with pdfacts.open(text(SANS, 600)) as opened:
        draw(text(SANS, 1000, 900))
        for _ in range(50):
            pdfacts.paths(opened, 0)
            pdfacts.glyphs(opened, 0)
        assert len(tried) == 1


CALLS = {
    "_draw_outlines": lambda: pdfium._draw_outlines(pdfium._BEFORE_SLANT, pdfium._AFTER_SLANT),
    "_measure": lambda: pdfium._measure(),
}


def lines_of_the_try(name: str) -> list[int]:
    """The lines of the function `name` before its finally that a call runs."""
    function = getattr(pdfium, name)
    source, first = inspect.getsourcelines(function)
    start = first
    end = first + next(n for n, line in enumerate(source) if line.strip() == "finally:")
    ran: list[int] = []

    def trace(frame, event, _):
        if frame.f_code is function.__code__ and event == "line" and start < frame.f_lineno < end:
            ran.append(frame.f_lineno)
        return trace

    with runtime.engine():
        sys.settrace(trace)
        try:
            CALLS[name]()
        finally:
            sys.settrace(None)
    return list(dict.fromkeys(ran))


@pytest.mark.parametrize("name", list(CALLS))
def test_an_interrupt_before_any_line_leaves_nothing_open(monkeypatch, name):
    """Each handle is named in the try that closes it. The interrupt comes before
    each line the call runs before its finally, in turn: between a load's return
    and the name that holds it, an interrupt leaks the handle, as it does where
    open() loads a document."""
    function = getattr(pdfium, name)
    lines = lines_of_the_try(name)
    assert len(lines) >= 4
    for line in lines:
        raised = []

        def trace(frame, event, _, line=line, raised=raised):
            if frame.f_code is function.__code__ and event == "line" and frame.f_lineno == line:
                raised.append(line)
                raise KeyboardInterrupt
            return trace

        with runtime.engine(), monkeypatch.context() as patched:
            held = count_handles(patched)
            sys.settrace(trace)
            try:
                CALLS[name]()
            except KeyboardInterrupt:
                pass
            finally:
                sys.settrace(None)
        assert raised == [line]
        assert set(held.values()) == {0}, line


@pytest.mark.parametrize(
    ("name", "close"),
    [
        ("_draw_outlines", "FPDF_ClosePage"),
        ("_measure", "FPDF_ClosePage"),
        ("_measure", "FPDFText_ClosePage"),
    ],
)
def test_an_interrupt_from_a_close_leaves_the_other_handles_closed(monkeypatch, name, close):
    """Review of #241: each close is in a finally of its own."""
    with runtime.engine(), monkeypatch.context() as patched:
        held = count_handles(patched)
        real = getattr(pdfium_c, close)

        def interrupted(handle):
            real(handle)
            raise KeyboardInterrupt

        patched.setattr(pdfium_c, close, interrupted)
        with pytest.raises(KeyboardInterrupt):
            CALLS[name]()
    assert set(held.values()) == {0}
