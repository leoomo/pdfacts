"""Synthetic content with operators hidden from the path operand check (#317)."""

from __future__ import annotations

import pytest

import pdfacts
from pdfacts import Point, Quad, Rect, Unknown, UnknownReason
from synthetic.builder import build, stream

pytestmark = pytest.mark.filterwarnings("ignore:Unexpected end of stream")
UNREADABLE = Unknown(
    UnknownReason.UNREADABLE, "QPDF cannot read the content to check path operands"
)
ISSUE = b"<< 1 n 5 w (3) w 10 10 30 30 re B"
STROKE = b"2 w 10 10 30 30 re S "
FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 100 100] /Resources << >>"


def page(content: bytes, where: str = "page") -> bytes:
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        5: stream(b"(3) w 10 10 30 30 re S", FORM),
    }
    entries = b"/Contents 4 0 R"
    if where == "parts":
        first, rest = content.split(b" n ", 1)
        content = first
        objects[6] = stream(b"n " + rest)
        entries = b"/Contents [4 0 R 6 0 R]"
    elif where == "form":
        objects[5] = stream(content, FORM)
        content = b"/Fx Do"
    elif where in ("appearance", "unselected", "flat"):
        form = FORM.replace(b"[0 0 100 100]", b"[0 0 0 100]") if where == "flat" else FORM
        objects[6] = stream(content, form)
        objects[7] = stream(b"", FORM)
        state = b"/Off" if where == "unselected" else b"/On"
        objects[8] = (
            b"<< /Type /Annot /Subtype /Square /Rect [0 0 100 100] /AS "
            + state
            + b" /AP << /N << /On 6 0 R /Off 7 0 R >> >> >>"
        )
        entries += b" /Annots [8 0 R]"
        content = STROKE
    elif where == "image":
        objects[5] = stream(
            b"\x00\xff",
            b"/Type /XObject /Subtype /Image /Width 2 /Height 1"
            b" /ColorSpace /DeviceGray /BitsPerComponent 8",
        )
    else:
        assert where == "page"
    objects[3] = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100]"
        b" /Resources << /XObject << /Fx 5 0 R >> >> " + entries + b" >>"
    )
    objects[4] = stream(content)
    return build(objects, 1)


@pytest.mark.parametrize("where", ["page", "parts", "form", "appearance"])
def test_swallowed_width_does_not_reach_paths(where):
    with pdfacts.open(page(ISSUE, where)) as doc:
        assert pdfacts.paths(doc, 0) == UNREADABLE
        assert pdfacts.images(doc, 0) == ()
        assert pdfacts.paths(doc, 0) == UNREADABLE
        if where == "page":
            assert len(doc.warnings) == 1
            assert "parse error while reading object" in doc.warnings[0]


@pytest.mark.parametrize(
    "content",
    [
        b"[ [1] n 5 w (3) w 10 10 30 30 re B ]",
        b"<< /A Do /Fx Do >>",
    ],
    ids=["inner-array", "hidden-draw"],
)
def test_a_hidden_operator_needs_no_warning(content):
    with pdfacts.open(page(content)) as doc:
        assert pdfacts.paths(doc, 0) == UNREADABLE
        assert doc.warnings == ()
        assert pdfacts.images(doc, 0) == ()


@pytest.mark.parametrize(
    "content",
    [b"<< 1 n 5 w 10 10 30 30 re S", STROKE + b"<< 1 BT ET"],
    ids=["valid-width", "text-only"],
)
def test_even_a_valid_or_unlisted_hidden_operator_stops_the_scan(content):
    with pdfacts.open(page(content)) as doc:
        assert pdfacts.paths(doc, 0) == UNREADABLE


def test_operands_alone_after_an_inner_array_do_not_stop_the_scan():
    with pdfacts.open(page(STROKE + b"[ [1] (a) ] TJ")) as doc:
        (path,) = pdfacts.paths(doc, 0)
        assert path.line_width == path.written_line_width == 2.0
        assert doc.warnings == ()


def test_an_image_inside_the_hidden_content_keeps_its_placement():
    data = page(ISSUE + b" q 20 0 0 20 10 10 cm /Fx Do Q", "image")
    with pdfacts.open(data) as doc:
        (image,) = pdfacts.images(doc, 0)
        assert (image.pixel_width, image.pixel_height) == (2, 1)
        assert image.corners == Quad(Point(10, 10), Point(30, 10), Point(30, 30), Point(10, 30))
        assert pdfacts.paths(doc, 0) == UNREADABLE
        assert pdfacts.images(doc, 0) == (image,)


@pytest.mark.parametrize(
    "tail",
    [b"<< 1", b"<< 1 % (3) w", b"[ 3 (3) w", b"<< 1 ((3) w) >>", b">>"],
)
def test_warning_without_a_hidden_operator_keeps_the_stroke(tail):
    with pdfacts.open(page(STROKE + tail)) as doc:
        (path,) = pdfacts.paths(doc, 0)
        assert doc.warnings
        assert path.line_width == path.written_line_width == 2.0
        assert path.subpaths[0].rect == Rect(10, 10, 40, 40)


def test_an_unselected_appearance_is_not_scanned():
    with pdfacts.open(page(ISSUE, "unselected")) as doc:
        (path,) = pdfacts.paths(doc, 0)
        assert path.line_width == 2.0
        assert path.ref.annotation is None


def test_a_hidden_operator_in_an_already_unknown_appearance_keeps_the_placeholder():
    why = Unknown(UnknownReason.INVALID, "the box of the appearance has no area")
    with pdfacts.open(page(ISSUE, "flat")) as doc:
        path, placeholder = pdfacts.paths(doc, 0)
        assert path.line_width == 2.0
        assert placeholder.ref.annotation.annotation_index == 0
        assert placeholder.subpaths == why
        (image,) = pdfacts.images(doc, 0)
        assert image.corners == why


def test_an_unreadable_scope_takes_precedence_over_a_recorded_colour_fault():
    with pdfacts.open(page(b"1 0 rg " + ISSUE)) as doc:
        assert pdfacts.paths(doc, 0) == UNREADABLE


def test_a_visible_non_colour_fault_still_stops_the_scan():
    with pdfacts.open(page(b"(3) w " + ISSUE)) as doc:
        assert pdfacts.paths(doc, 0) == Unknown(
            UnknownReason.INVALID, "w with operands ISO 32000-1 does not allow"
        )
