"""Synthetic streams QPDF stops reading at its parser error limit (#311)."""

import pikepdf
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytest

import pdfacts
from pdfacts import DisplayColour, Limits, LimitUncheckedError, TextRules, Unknown, UnknownReason
from pdfacts.backends import qpdf
from synthetic.builder import FONT, build, stream

pytestmark = pytest.mark.filterwarnings("ignore:Unexpected end of stream")
ERRORS = b">> " * 15
FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
RESOURCES = b"<< /XObject << /Fx 5 0 R >> /Pattern << /P 6 0 R >> /Font << /F1 7 0 R >> >>"
GREEN = stream(
    b"0 1 0 rg 0 0 10 10 re f",
    b"/PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 10 10] /XStep 10 /YStep 10"
    b" /Resources << >>",
)


def page(content: bytes, where: str = "page") -> bytes:
    """Put the content on the page, in two streams, in a form or in an appearance."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        5: stream(b"0 0 50 50 re f", FORM),
        6: GREEN,
        7: FONT,
    }
    resources = RESOURCES
    contents = b"4 0 R"
    if where == "parts":
        # Eight errors in the first part, seven in the second.
        cut = content.index(ERRORS) + len(b">> ") * 8
        objects[8] = stream(content[cut:])
        content = content[:cut]
        contents = b"[4 0 R 8 0 R]"
    elif where == "form":
        objects[8] = stream(content, FORM + b" /Resources " + RESOURCES)
        resources = b"<< /XObject << /Outer 8 0 R >> >>"
        content = b"/Outer Do"
    elif where == "appearance":
        objects[8] = stream(content, FORM + b" /Resources " + RESOURCES)
        objects[9] = b"<< /Subtype /Square /Rect [0 0 100 100] /AP << /N 8 0 R >> >>"
        contents += b" /Annots [9 0 R]"
        content = b""
    else:
        assert where == "page"
    objects[3] = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources %s /Contents %s >>"
        % (resources, contents)
    )
    objects[4] = stream(content)
    return build(objects, 1)


def forms_drawn(data: bytes) -> int:
    doc = pdfium.PdfDocument(data)
    try:
        return sum(obj.type == pdfium_c.FPDF_PAGEOBJ_FORM for obj in doc[0].get_objects())
    finally:
        doc.close()


@pytest.mark.parametrize(
    "errors",
    [
        ERRORS,
        b"] " * 15,
        b"} " * 15,
        b") " * 15,
        b"<4g> " * 8,
        b">> q Q " * 20,
        b"[ " + b">> " * 20 + b"] TJ ",
    ],
    ids=["dictionary", "array", "brace", "string", "hex", "spread", "in array"],
)
def test_the_limit_cannot_pass_when_qpdf_misses_fifty_forms(errors):
    data = page(errors + b"/Fx Do " * 50)
    assert forms_drawn(data) == 50
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(LimitUncheckedError):
            doc.pages[0]
        assert any("parser-max-errors" in message for message in doc.warnings)


@pytest.mark.parametrize("where", ["parts", "form", "appearance"])
def test_a_stop_in_another_stream_also_leaves_the_count_unchecked(where):
    data = page(ERRORS + b"/Fx Do", where)
    with pdfacts.open(data, limits=Limits(max_forms_per_page=10)) as doc:
        with pytest.raises(LimitUncheckedError):
            doc.pages[0]
        if where == "parts":
            # Warnings of the joined stream stay in the scratch document.
            assert doc.warnings == ()


@pytest.mark.parametrize("where", ["page", "parts", "form"])
def test_the_pattern_check_cannot_rule_out_a_green_pattern_after_a_stop(where):
    data = page(ERRORS + b"/Pattern cs /P scn 10 10 30 30 re f", where)
    doc = pdfium.PdfDocument(data)
    try:
        image = doc[0].render().to_pil().convert("RGB")
        assert image.getpixel((25, image.height - 1 - 25)) == (0, 255, 0)
    finally:
        doc.close()
    with pdfacts.open(data) as document:
        assert document._qpdf.page_uses_pattern(0) is None
        # The operand scan also stops, so no known path can escape.
        paths = pdfacts.paths(document, 0)
        assert isinstance(paths, Unknown)
        assert paths.reason is UnknownReason.UNREADABLE


def test_a_stop_after_the_first_pattern_invalidates_the_pattern_check():
    # The reader returns early on /Pattern. QPDF keeps parsing until its limit.
    with pdfacts.open(page(b"/Pattern cs /P scn " + ERRORS + b"1 0 0 rg")) as doc:
        assert doc._qpdf.page_uses_pattern(0) is None


@pytest.mark.parametrize("where", ["page", "parts", "form", "appearance"])
def test_a_stop_in_the_operand_scan_hides_the_substituted_width(where):
    with pdfacts.open(page(ERRORS + b"(3) w 10 10 30 30 re B", where)) as doc:
        paths = pdfacts.paths(doc, 0)
        assert isinstance(paths, Unknown)
        assert paths.reason is UnknownReason.UNREADABLE
        assert pdfacts.images(doc, 0) == ()


@pytest.mark.parametrize("where", ["page", "parts", "form"])
def test_the_text_readers_refuse_a_partial_reading(where):
    text = b"BT /F1 9 Tf 5 5 Td (a) Tj ET " + ERRORS + b"BT /F1 9 Tf 5 50 Td (b) Tj ET"
    with pdfacts.open(page(text, where)) as doc:
        assert [g.text for g in pdfacts.glyphs(doc, 0)] == ["a", "b"]
        for rules in (TextRules.V2, TextRules.V3):
            glyphs = pdfacts.glyphs(doc, 0, rules=rules)
            assert isinstance(glyphs, Unknown)
            assert glyphs.reason is UnknownReason.UNREADABLE


@pytest.mark.parametrize("prefix", [b">> " * 14, b">> q Q " * 14, b"<4g> " * 7])
def test_errors_below_the_limit_leave_the_count_known(prefix):
    data = page(prefix + b"/Fx Do " * 3)
    assert forms_drawn(data) == 3
    with pdfacts.open(data, limits=Limits(max_forms_per_page=3)) as doc:
        assert doc.pages[0].index == 0
        assert doc._qpdf.parsed_streams(0) == 3


def test_errors_below_the_limit_leave_the_fill_known():
    # BT takes any leftover operands, so the colour operator takes only three.
    with pdfacts.open(page(b">> " * 14 + b"BT ET 1 0 0 rg 10 10 30 30 re f")) as doc:
        (path,) = pdfacts.paths(doc, 0)
        assert path.fill_colour == DisplayColour(255, 0, 0, 255)


def test_the_last_error_itself_can_be_the_unread_item():
    content = b"/Fx Do " + b">> " * 14 + b"%" * 10000 + b"\n>>"
    with pdfacts.open(page(content), limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(LimitUncheckedError):
            doc.pages[0]


def test_another_stream_hitting_the_limit_does_not_cost_a_complete_read():
    # Move the process counter during the outer read. It must track the end
    # even after the callback stops, skipping comments and white space.
    with pikepdf.new() as pdf:
        owner = pdf.make_stream(b"q Q % /Fx Do\r\n\x00\t\f " + b"%" * 10000)
        other = pdf.make_stream(ERRORS + b"/Fx Do")

        def read(*args):
            qpdf._parse_content(other, lambda *args: False)
            return True

        before = pikepdf.settings.qpdf_limit_errors()
        assert qpdf._parse_content(owner, read) is None
        assert pikepdf.settings.qpdf_limit_errors() > before


def test_an_unfinished_inline_image_alone_does_not_mean_a_limit_was_hit():
    with pikepdf.new() as pdf:
        owner = pdf.make_stream(b"BI /W 1 /H 1 ID abcdef")
        assert qpdf._parse_content(owner, lambda *args: False) is None
