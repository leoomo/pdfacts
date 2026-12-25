"""#307: a resource name written with a raw 0x0B must not escape #276's operand scan.

The synthetic files and expected results come from the construction
parameters. Rendering checks separately that the form paints its rectangle.
"""

from __future__ import annotations

import pytest

import pdfacts
from pdfacts import Rect, Unknown, UnknownReason
from synthetic.builder import build, stream

_W_FAULT = Unknown(UnknownReason.INVALID, "w with operands ISO 32000-1 does not allow")
_SCAN_UNREAD = Unknown(
    UnknownReason.UNREADABLE, "QPDF cannot read the content to check path operands"
)


def _pdf(
    content: bytes,
    xobject_dict: bytes,
    form_bodies: dict[int, bytes],
) -> bytes:
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
            b" /Resources << /XObject " + xobject_dict + b" >> /Contents 4 0 R >>"
        ),
        4: stream(content),
    }
    for num, body in form_bodies.items():
        objects[num] = stream(body, b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]")
    return build(objects, 1)


def _render_dark_pixels(doc: pdfacts.Document, page_index: int = 0) -> int:
    """Pixels PDFium renders darker than paper white (255), counted on the bitmap."""
    bm = doc.pages[page_index].render(scale=1.0)
    dark = 0
    for y in range(bm.height):
        row = bm.data[y * bm.row_length : y * bm.row_length + bm.width * bm.channels]
        for x in range(bm.width):
            if row[x * bm.channels] < 255:
                dark += 1
    return dark


@pytest.mark.parametrize(
    "do_name",
    [
        pytest.param(b"/X\x0b", id="raw-0x0B-in-content"),
        pytest.param(b"/X#0B", id="escaped-0B-in-content"),
    ],
)
def test_xobject_key_0b_with_both_content_spellings_refuses_w_fault(do_name: bytes):
    # Resource key /X#0B is the name X followed by byte 0x0B; form draws
    # `(3) w 10 10 30 30 re B`. PDFium draws the form from both spellings of the
    # Do name (`0 0 1 rg` omitted: default black fill and stroke of 30x30 rect).
    data = _pdf(
        do_name + b" Do",
        b"<< /X#0B 10 0 R >>",
        {10: b"(3) w 10 10 30 30 re B"},
    )
    with pdfacts.open(data) as doc:
        # PDFium's drawing taken from rendering: the 30x30 form rectangle at
        # (10, 10) is drawn on both spellings (hundreds of non-white pixels).
        assert _render_dark_pixels(doc) > 300
        found = pdfacts.paths(doc, 0)
        pictures = pdfacts.images(doc, 0)
    assert found == _W_FAULT, found
    assert isinstance(pictures, tuple), pictures


@pytest.mark.parametrize("high", [b"#80", b"#E4", b"#FF"])
@pytest.mark.parametrize("fault", [False, True], ids=["rectangle", "bad-width"])
def test_raw_vtab_in_a_non_utf8_form_name(high: bytes, fault: bool):
    # The form name contains a single high byte followed by a vertical tab.
    # Both spellings refer to the same bytes, even though no UTF-8 text does.
    data = _pdf(
        b"/F" + high + b"\x0b Do",
        b"<< /F" + high + b"#0B 10 0 R >>",
        {10: (b"(3) w " if fault else b"") + b"0 0 10 10 re f"},
    )
    with pdfacts.open(data) as doc:
        assert _render_dark_pixels(doc) > 50
        found = pdfacts.paths(doc, 0)
    if fault:
        assert found == _W_FAULT
    else:
        assert isinstance(found, tuple) and len(found) == 1, found
        assert found[0].subpaths[0].rect == Rect(0.0, 0.0, 10.0, 10.0)


def test_ambiguous_0x01_in_do_name_with_raw_0x0b_elsewhere_refuses_unreadable():
    # Content has a `#01` escape in the name (byte 0x01 in the decoded name) and
    # a raw 0x0B in a comment. On the scan's copy the name holds 0x01, and raw
    # 0x01 in a name cannot be told apart from raw 0x0B turned into 0x01. Form
    # itself is clean; PDFium draws it; the scan refuses where it cannot tell.
    data = _pdf(
        b"% raw vtab here: \x0b\n/X#01 Do",
        b"<< /X#01 10 0 R >>",
        {10: b"0 0 10 10 re f"},
    )
    with pdfacts.open(data) as doc:
        assert _render_dark_pixels(doc) > 50
        found = pdfacts.paths(doc, 0)
    assert found == _SCAN_UNREAD, found


def test_0x01_name_without_raw_0x0b_in_stream_looks_up_normally():
    # No raw 0x0B anywhere in the stream: `/X#01 Do` names byte 0x01 cleanly.
    data = _pdf(
        b"/X#01 Do",
        b"<< /X#01 10 0 R >>",
        {10: b"0 0 10 10 re f"},
    )
    with pdfacts.open(data) as doc:
        found = pdfacts.paths(doc, 0)
    assert isinstance(found, tuple) and len(found) == 1, found
    assert found[0].subpaths[0].rect == Rect(0.0, 0.0, 10.0, 10.0), found


def test_nested_form_drawn_by_raw_0x0b_name_is_checked():
    # Form /A draws form /B#0B via a name written with raw 0x0B inside form A.
    # Both page resources hold /A; form A's /Resources holds /B#0B.
    inner = stream(
        b"(3) w 10 10 30 30 re B",
        b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]",
    )
    outer = stream(
        b"/B\x0b Do",
        b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
        b" /Resources << /XObject << /B#0B 11 0 R >> >>",
    )
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /XObject << /A 10 0 R >> >> /Contents 4 0 R >>"
            ),
            4: stream(b"/A Do"),
            10: outer,
            11: inner,
        },
        1,
    )
    with pdfacts.open(data) as doc:
        assert _render_dark_pixels(doc) > 300
        found = pdfacts.paths(doc, 0)
    assert found == _W_FAULT, found
