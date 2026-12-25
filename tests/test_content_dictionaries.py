"""A dictionary, or an array holding an array, written as an operand of
content that PDFium ends before QPDF does (#297).

PDFium gives a dictionary of content up at the first word that is not a name
where a key belongs, or that begins no value it reads, and reads on after
that word as content; QPDF takes the words up to the dictionary's >> into it,
or, where none follows, the rest of the stream, as one null. Where those
words hold an operator, QPDF reads less of the content than PDFium: the form
count refuses the page, the pattern check leaves colours unknown and
the operand scan cannot check the paths (#317). The files are synthetic,
built byte by byte. What PDFium draws is counted from its page objects or
rendered.
"""

from __future__ import annotations

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytest

import pdfacts
from pdfacts import Limits, LimitUncheckedError, Unknown
from synthetic.builder import build, stream

FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
pytestmark = pytest.mark.filterwarnings("ignore:Unexpected end of stream")

PATHS_UNREAD = Unknown(
    pdfacts.UnknownReason.UNREADABLE, "QPDF cannot read the content to check path operands"
)

GREEN_PATTERN = stream(
    b"0 1 0 rg 0 0 10 10 re f",
    b"/PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 10 10] /XStep 10 /YStep 10"
    b" /Resources << >>",
)


def page(content: bytes) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources"
            b" << /XObject << /Fx 10 0 R >> /Pattern << /P 11 0 R >> >> /Contents 4 0 R >>",
            4: stream(content),
            10: stream(b"0 0 50 50 re f", FORM),
            11: GREEN_PATTERN,
        },
        1,
    )


def drawn(data: bytes) -> int:
    """The forms PDFium makes of the page's content."""
    document = pdfium.PdfDocument(data)
    try:
        objects = document[0].get_objects(max_depth=0)
        return sum(obj.type == pdfium_c.FPDF_PAGEOBJ_FORM for obj in objects)
    finally:
        document.close()


def counted(data: bytes) -> int:
    with pdfacts.open(data, limits=Limits(max_forms_per_page=100)) as document:
        document.pages[0]
        return document._qpdf.parsed_streams(0)


HIDING = [
    (b"<< 1 /Fx Do /Fx Do", 2),
    (b"<< /Fx Do /Fx Do", 1),
    (b"<< /A (x) /Fx Do /Fx Do", 1),
    (b"<< /A null 1 /Fx Do", 1),
    (b"<< /A 1 ] /Fx Do /Fx Do", 2),
    (b"<< /A 1 2 /Fx Do >>", 1),
    (b"<< 1 /Fx Do /Fx Do >>", 2),
    (b"<< 1 << /A Do >> /Fx Do", 1),
    # QPDF gives no warning here.
    (b"<< /A Do /Fx Do >>", 1),
]


@pytest.mark.parametrize(("content", "forms"), HIDING)
def test_a_form_drawn_after_a_dictionary_pdfium_gives_up_leaves_the_page_unchecked(content, forms):
    """PDFium draws the form after the word it gives the dictionary up at;
    QPDF holds that form in the dictionary, or in the null it reads."""
    data = page(content)
    assert drawn(data) == forms
    with pdfacts.open(data, limits=Limits(max_forms_per_page=100)) as document:
        with pytest.raises(LimitUncheckedError):
            document.pages[0]


def test_fifty_forms_after_an_unclosed_dictionary_leave_the_page_unchecked():
    """The issue's case: PDFium draws the form 50 times; the limit of 1 is
    not passed."""
    data = page(b"<< 1 " + b"/Fx Do " * 50)
    assert drawn(data) == 50
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        with pytest.raises(LimitUncheckedError):
            document.pages[0]


@pytest.mark.parametrize(
    "content",
    [
        b"[ /Fx Do /Fx Do",
        b"[ << 1 /Fx Do /Fx Do",
        b"<< /A [ 1 >> /Fx Do",
        b"<< /A /B /Fx Do >>",
        b"<< /A 1 /B 2 /Fx Do",
        b"<< 1 >> /Fx Do",
        b"<< /A 1 >> /Fx Do",
        b"/Fx Do << 1",
        b"/Fx Do /Fx Do <<",
    ],
)
def test_a_dictionary_that_hides_no_operator_from_pdfium_is_counted(content):
    """PDFium reads no operator QPDF does not: an unclosed array, which PDFium
    reads to the end as well; a dictionary PDFium gives up at its last word,
    or at its end; operands alone, before the >> PDFium reads as a null."""
    data = page(content)
    assert counted(data) == drawn(data)


@pytest.mark.parametrize("operand", [b"<< 1 /Fx >>", b"[ [ 1 ] /Fx /Fx ]"])
def test_do_after_an_aggregate_needs_its_own_name(operand):
    """Neither aggregate hides an operator (#297). Do needs a name of its own (#271)."""
    unnamed = page(operand + b" Do")
    assert drawn(unnamed) == 0
    with pytest.raises(LimitUncheckedError) as raised:
        counted(unnamed)
    assert raised.value.limit == "max_forms_per_page"
    assert raised.value.reason == Unknown(
        pdfacts.UnknownReason.UNREADABLE,
        "cannot count page 0 because Do has no name operand and /XObject contains a form",
    )

    named = page(operand + b" /Fx Do")
    assert drawn(named) == 1
    assert counted(named) == 1


def rendered_at(data: bytes, x: int, y: int) -> tuple[int, int, int]:
    document = pdfium.PdfDocument(data)
    try:
        image = document[0].render().to_pil().convert("RGB")
        return image.getpixel((x, image.height - 1 - y))
    finally:
        document.close()


def test_a_pattern_set_after_an_unclosed_dictionary_leaves_the_colour_unknown():
    """PDFium fills with the green pattern; QPDF reads the rest as a null and
    sees no pattern, so the colour PDFium reports was given as known."""
    data = page(b"<< 1 /Pattern cs /P scn 10 10 30 30 re f")
    assert rendered_at(data, 25, 25) == (0, 255, 0)
    with pdfacts.open(data) as document:
        assert document._qpdf.page_uses_pattern(0) is None
        assert pdfacts.paths(document, 0) == PATHS_UNREAD
        assert pdfacts.images(document, 0) == ()


def test_the_substituted_width_after_an_unclosed_dictionary_is_unreadable():
    """PDFium renders the stroke like one drawn with `0 w`.
    QPDF never gives the operand scan the hidden `(3) w` to check."""
    content = b" 0 0 1 RG 1 0 0 rg 10 10 30 30 re B"
    data = page(b"<< 1 n 5 w (3) w" + content)
    document = pdfium.PdfDocument(data)
    alike = pdfium.PdfDocument(page(b"0 w" + content))
    try:
        image = document[0].render(scale=4).to_pil().tobytes()
        assert image == alike[0].render(scale=4).to_pil().tobytes()
    finally:
        document.close()
        alike.close()
    with pdfacts.open(data) as document:
        assert document._qpdf.page_uses_pattern(0) is None
        assert pdfacts.paths(document, 0) == PATHS_UNREAD
        assert pdfacts.images(document, 0) == ()


def test_a_dictionary_after_the_last_path_leaves_the_colour_known():
    """Nothing follows the word PDFium gives the dictionary up at."""
    with pdfacts.open(page(b"1 0 0 rg 10 10 30 30 re f << 1")) as document:
        found = pdfacts.paths(document, 0)
    assert [path.fill_colour for path in found] == [pdfacts.DisplayColour(255, 0, 0, 255)]


# An array inside an array written as an operand: PDFium reads the inner [ as
# nothing, ends the outer array at the inner ], and reads the rest as content;
# QPDF reads the whole array, or, left open, the rest of the stream as a null.


@pytest.mark.parametrize(
    ("content", "forms"),
    [(b"[ [ 1 ] /Fx Do ]", 1), (b"[ [ 1 ] /Fx Do", 1)],
)
def test_a_form_drawn_after_an_inner_array_leaves_the_page_unchecked(content, forms):
    data = page(content)
    assert drawn(data) == forms
    with pdfacts.open(data, limits=Limits(max_forms_per_page=100)) as document:
        with pytest.raises(LimitUncheckedError):
            document.pages[0]


@pytest.mark.parametrize(
    "content",
    [
        b"[ [ 1 ] (a) ] TJ /Fx Do",
        b"[ [ 1 ] ] /Fx Do",
        b"[ << /A [ 1 ] >> /Fx Do ]",
    ],
)
def test_an_inner_array_that_hides_no_operator_from_pdfium_is_counted(content):
    """After the inner ], PDFium reads operands only, or the array is inside a
    dictionary, where PDFium reads it whole."""
    data = page(content)
    assert counted(data) == drawn(data)


def test_a_pattern_set_after_an_inner_array_leaves_the_colour_unknown():
    """PDFium fills with the green pattern it reads after the inner ]; QPDF
    sees no pattern, and the white PDFium reports was given as known."""
    # BT takes the array so re has just its four operands in the path scan.
    data = page(b"[ [ 1 ] /Pattern cs /P scn ] BT ET 10 10 30 30 re f")
    assert rendered_at(data, 25, 25) == (0, 255, 0)
    with pdfacts.open(data) as document:
        assert document._qpdf.page_uses_pattern(0) is None
        assert pdfacts.paths(document, 0) == PATHS_UNREAD
        assert pdfacts.images(document, 0) == ()


# Shapes the review of #297 (task 236) found: a later duplicate key replaces
# the operator QPDF holds; an array holding a dictionary, with no inner [; an
# array inside a dictionary holding a dictionary PDFium gives up.
REVIEW_SHAPES = [
    b"<< /A Do %s /A 1 %s >>",
    b"[ << /A ] %s >> ]",
    b"<< /A [ << /B ] 1 %s >> ] >>",
]


def shape(written: bytes, ops: bytes, keys: bytes) -> bytes:
    return written % (ops, keys) if written.count(b"%s") == 2 else written % ops


@pytest.mark.parametrize("written", REVIEW_SHAPES, ids=["duplicates", "array", "nested"])
def test_a_form_hidden_in_the_review_shapes_leaves_the_page_unchecked(written):
    data = page(shape(written, b"/Fx Do", b"/Fx 1"))
    assert drawn(data) == 1
    with pdfacts.open(data, limits=Limits(max_forms_per_page=100)) as document:
        with pytest.raises(LimitUncheckedError):
            document.pages[0]


def test_fifty_forms_behind_duplicate_keys_leave_the_page_unchecked():
    data = page(b"<< /A Do " + b"/Fx Do " * 50 + b"/A 1 /Fx 1 >>")
    assert drawn(data) == 50
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        with pytest.raises(LimitUncheckedError):
            document.pages[0]


@pytest.mark.parametrize("written", REVIEW_SHAPES, ids=["duplicates", "array", "nested"])
def test_a_pattern_hidden_in_the_review_shapes_leaves_the_colour_unknown(written):
    """PDFium fills with the green pattern; QPDF sees none, and the grey
    PDFium reports for a coloured tiling pattern was given as known."""
    content = shape(written, b"/Pattern cs /P scn", b"/Pattern 1 /P 1")
    # Separate the operand from re, as in the inner array case above.
    data = page(content + b" BT ET 10 10 30 30 re f")
    assert rendered_at(data, 25, 25) == (0, 255, 0)
    with pdfacts.open(data) as document:
        assert document._qpdf.page_uses_pattern(0) is None
        assert pdfacts.paths(document, 0) == PATHS_UNREAD
        assert pdfacts.images(document, 0) == ()
