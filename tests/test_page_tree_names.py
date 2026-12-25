"""Synthetic page trees whose names QPDF ends at a raw vertical tab (#316)."""

from __future__ import annotations

import pytest

import pdfacts
from pdfacts import Limits, LimitUncheckedError, TextRules, Unknown, UnknownReason
from synthetic.builder import FONT, append_update, build, build_with_object_stream, stream


def _objects() -> dict[int, bytes]:
    # The two trees have the same count and boxes. Page 3 paints the left
    # half black, page 11 the right half and the letter R on the left.
    return {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100]"
            b" /Resources << >> /Contents 4 0 R >>"
        ),
        4: stream(b"0 0 50 100 re f"),
        5: FONT,
        9: b"<< /Type /Catalog /Pages 10 0 R >>",
        10: b"<< /Type /Pages /Kids [11 0 R] /Count 1 >>",
        11: (
            b"<< /Type /Page /Parent 10 0 R /MediaBox [0 0 100 100]"
            b" /Resources << /Font << /F1 5 0 R >> >> /Contents 12 0 R >>"
        ),
        12: stream(b"50 0 50 100 re f BT /F1 12 Tf 10 40 Td (R) Tj ET"),
    }


def _compressed(objects: dict[int, bytes]) -> bytes:
    numbers = (1, 2, 3, 11)
    return build_with_object_stream(
        {n: body for n, body in objects.items() if n not in numbers},
        [(n, objects[n]) for n in numbers],
        {n: i for i, n in enumerate(numbers)},
        1,
        deflate=True,
    )


def _split_tree() -> dict[int, bytes]:
    # For QPDF object 11 is a node with a child. PDFium keeps the vertical
    # tabs in the names, misses /Count at the root and takes 11 as the page.
    objects = _objects()
    objects[2] = b"<< /Type /Pages /Kids [11 0 R] /Count\x0b1 >>"
    objects[11] = (
        b"<< /Type /Pages\x0b /Parent 2 0 R /Kids\x0b[3 0 R] /Count 1"
        b" /MediaBox [0 0 100 100] /Resources << /Font << /F1 5 0 R >> >> /Contents 12 0 R >>"
    )
    objects[3] = objects[3].replace(b"/Parent 2", b"/Parent 11")
    return objects


def _expected(number: int | None) -> Unknown:
    location = "the trailer" if number is None else f"object {number} 0 of the catalog or page tree"
    return Unknown(
        UnknownReason.ENGINES_DISAGREE,
        f"in {location}, QPDF treats a raw 0x0B in or next to a name as white space "
        "and PDFium does not, so they may select different pages",
    )


def _disagreement(data: bytes, reason: Unknown, *, warnings_first: bool = False) -> None:
    with pdfacts.open(data) as doc:
        assert doc.page_count == 1
        if warnings_first:
            first = doc.warnings
        page = doc.pages[0]
        assert page.geometry.visible_box == pdfacts.Rect(0, 0, 100, 100)
        bitmap = page.render()
        assert (bitmap.data[25], bitmap.data[75]) == (255, 0)
        assert "".join(g.text for g in pdfacts.glyphs(doc, 0, rules=TextRules.V1)) == "R"

        assert page.ref.object_number == reason
        assert page.ref.generation == page.geometry.user_unit == doc.trailer_size == reason
        assert pdfacts.paths(doc, 0) == pdfacts.images(doc, 0) == reason
        assert pdfacts.annotations(doc, 0) == pdfacts.widgets(doc, 0) == reason
        assert pdfacts.inspect(doc).pages == reason
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == reason
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V3) == reason
        assert doc.warnings.count(reason.detail) == 1
        if warnings_first:
            assert first == doc.warnings == (reason.detail,)


@pytest.mark.parametrize("compressed", [False, True])
def test_equal_boxes_can_hide_a_different_page_without_a_qpdf_warning(compressed):
    objects = _split_tree()
    data = _compressed(objects) if compressed else build(objects, 1)
    _disagreement(data, _expected(2), warnings_first=True)


@pytest.mark.parametrize("where", ["catalog", "trailer", "xref-stream", "update"])
def test_name_split_selects_a_different_tree(where):
    objects = _objects()
    if where == "catalog":
        objects[1] = b"<< /Type /Catalog /Pages 10 0 R /Pages\x0b2 0 R >>"
        data = build(objects, 1)
    else:
        data = _compressed(objects) if where == "xref-stream" else build(objects, 1)
        if where == "update":
            data = append_update(data, {12: objects[12]}, 1)
        before, _, after = data.rpartition(b"/Root 1 0 R")
        data = before + b"/Root 9 0 R /Root\x0b1 0 R" + after
    # Only QPDF sees duplicate keys, whose warnings alone do not refuse.
    _disagreement(data, _expected(1 if where == "catalog" else None))


@pytest.mark.parametrize("limit", ["max_forms_per_page", "max_content_bytes_per_page"])
def test_limits_cannot_be_checked_on_a_different_page(limit):
    with pytest.raises(LimitUncheckedError) as raised:
        with pdfacts.open(build(_split_tree(), 1), limits=Limits(**{limit: 100})):
            pass
    assert raised.value.limit == limit
    assert raised.value.reason == _expected(2)


@pytest.mark.parametrize(
    "number, original, replacement",
    [
        (2, b"/Count 1", b"/Count\x0b1"),
        (2, b"/Count 1", b"\x0b/Count 1"),
        (2, b"/Count 1", b"/Co#75nt\x0b 1"),
        (3, b"/Type /Page", b"/Type\x0b /Page"),
        (1, b"/Type /Catalog", b"/Type\x0b/Catalog"),
    ],
)
def test_name_in_a_single_tree_object(number, original, replacement):
    objects = _objects()
    objects[number] = objects[number].replace(original, replacement)
    for data in (build(objects, 1), _compressed(objects)):
        with pdfacts.open(b"prefix" + data) as doc:
            assert doc.pages[0].ref.object_number == _expected(number)


def test_only_names_in_the_current_tree_and_trailer_matter():
    objects = _objects()
    # The escaped name, comments, literal and hex strings, ordinary data
    # and names of objects outside the tree do not split a page-tree name.
    extra = (
        b"/Other /Count#0B1 % /Kids\x0b[11 0 R]\n"
        b"/Note (nested (/Count\x0b1) \\) /Root\x0b9) /Hex <41\x0b42> "
    )
    for n in (1, 2, 3):
        objects[n] = objects[n].replace(b"<<", b"<< " + extra, 1)
    objects[9] = b"<< /Type /Catalog /Pages\x0b10 0 R >>"
    objects[10] = b"<< /Type /Pages /Kids [11 0 R] /Count\x0b1 >>"
    objects[4] = stream(b"% trailer << /Root\x0b9 0 R >>\n0 0 50 100 re f")
    objects[6] = stream(b"/Count\x0b1 /Kids\x0b[11 0 R]")
    clean = build(objects, 1).replace(b"/Root 1 0 R", extra + b"/Root 1 0 R")
    old = build(_split_tree(), 1).replace(b"/Root 1", b"/Unused\x0b1 /Root 1")
    fixed = append_update(old, objects, 1)
    for data in (clean, _compressed(objects), fixed):
        with pdfacts.open(data) as doc:
            assert doc.trailer_size == 13
            assert doc.pages[0].ref.object_number == 3
            assert doc.pages[0].ref.generation == 0
            assert doc.warnings == ()
            bitmap = doc.pages[0].render()
            assert (bitmap.data[25], bitmap.data[75]) == (0, 255)
