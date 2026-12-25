"""Names that an operator looks up, written longer than PDFium keeps (#291).

PDFium keeps 255 bytes of a name's syntax, its slash among them, and looks up
what is left; QPDF looks up the whole name. Measured by rendering with PDFium
161.0.8216.0 for Do, gs, cs, CS, scn, SCN, Tf, sh and the properties of BDC:
a name written with 254 bytes after its slash finds the key of those 254
bytes; one written with 255 or 256 finds the key of its first 254 bytes, not
the key of all of them. The files are synthetic, built byte by byte; the
expected values come from how they are built.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import pdfacts
from pdfacts import Limits, LimitUncheckedError, TextRules, Unknown, UnknownReason
from pdfacts.backends.qpdf import _LONG_NAME

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build, stream  # noqa: E402

HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
SQUARE = stream(b"0 0 50 50 re f", FORM)
PATTERN = stream(
    b"0 0 10 10 re f",
    b"/PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 10 10] /XStep 10 /YStep 10"
    b" /Resources << >>",
)
GROUP = stream(b"0 0 50 50 re f", FORM + b" /Group << /S /Transparency >>")
TYPE3 = (
    b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 100 100] /FontMatrix [0.01 0 0 0.01 0 0]"
    b" /CharProcs << /a 31 0 R >> /Encoding << /Differences [97 /a] >> /FirstChar 97"
    b" /LastChar 97 /Widths [100] >>"
)
GLYPH = stream(b"100 0 0 0 100 100 d1 0 0 100 100 re f")
LENGTHS = [254, 255, 256]


def page(content: bytes, resources: bytes, objects: dict[int, bytes] | None = None) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources "
            + resources
            + b" /Contents 4 0 R >>",
            4: stream(content),
            **(objects or {}),
        },
        1,
    )


def name(length: int) -> bytes:
    """A name written with `length` bytes after its slash."""
    return b"/" + b"A" * length


def cut(length: int) -> bytes:
    """The key PDFium looks up for `name(length)`: its first 254 bytes."""
    return name(min(length, 254))


# Each operator the form count reads, with what one parse more it makes for a
# name that finds `key`: (content, resources, objects).
def counted_case(op: str, operand: bytes, key: bytes) -> tuple[bytes, bytes, dict[int, bytes]]:
    if op == "Do":
        return operand + b" Do", b"<< /XObject << " + key + b" 10 0 R >> >>", {10: SQUARE}
    if op == "gs":
        state = b"<< /SMask << /S /Luminosity /G 10 0 R >> >>"
        return operand + b" gs", b"<< /ExtGState << " + key + b" " + state + b" >> >>", {10: GROUP}
    if op == "scn":
        content = b"/Pattern cs " + operand + b" scn 0 0 50 50 re f"
        return content, b"<< /Pattern << " + key + b" 10 0 R >> >>", {10: PATTERN}
    if op == "SCN":
        content = b"/Pattern CS " + operand + b" SCN 0 25 m 50 25 l S"
        return content, b"<< /Pattern << " + key + b" 10 0 R >> >>", {10: PATTERN}
    if op == "Tf":
        content = b"BT " + operand + b" 50 Tf (a) Tj ET"
        return content, b"<< /Font << " + key + b" 30 0 R >> >>", {30: TYPE3, 31: GLYPH}
    raise ValueError(op)


@pytest.mark.parametrize("op", ["Do", "gs", "scn", "SCN", "Tf"])
@pytest.mark.parametrize("length", LENGTHS)
@pytest.mark.parametrize("key", ["cut", "whole"])
def test_the_form_count_refuses_a_name_pdfium_cuts(op, length, key):
    """Of 254 bytes, the name finds its key, and the stream it names counts 1;
    of 255 or 256, PDFium finds the cut key and QPDF the whole one, so the
    page is refused, whichever of them the resources hold."""
    looked_up = cut(length) if key == "cut" else name(length)
    data = page(*counted_case(op, name(length), looked_up))
    if op == "Tf" and length == 254:
        # After #266 a Type 3 font counts by reachability (257 times its
        # 1-parse glyph procedure = 257), whether Tf selects it or not.
        with pdfacts.open(data, limits=Limits(max_forms_per_page=257)) as document:
            document.pages[0]
            assert document._qpdf.parsed_streams(0) == 257
        return
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        if length == 254:
            document.pages[0]
            assert document._qpdf.parsed_streams(0) == 1
        else:
            with pytest.raises(LimitUncheckedError):
                document.pages[0]


def test_the_form_count_takes_a_long_name_no_operator_looks_up():
    """A long name as the tag of BDC is looked up nowhere: the form counts."""
    content = name(300) + b" BMC " + name(254) + b" Do EMC"
    data = page(content, b"<< /XObject << " + cut(254) + b" 10 0 R >> >>", {10: SQUARE})
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        document.pages[0]
        assert document._qpdf.parsed_streams(0) == 1


def text_case(op: str, operand: bytes, key: bytes) -> bytes:
    """A page whose one glyph, A in Helvetica, is shown after `op` takes
    `operand`, the resources holding `key`."""
    show = b"BT /F1 10 Tf 20 20 Td (A) Tj ET"
    if op == "Tf":
        return page(
            b"BT " + operand + b" 10 Tf 20 20 Td (A) Tj ET",
            b"<< /Font << " + key + b" 5 0 R >> >>",
            {5: HELVETICA},
        )
    if op == "gs":
        resources = b"<< /Font << /F1 5 0 R >> /ExtGState << " + key + b" << /LW 1 >> >> >>"
        return page(operand + b" gs " + show, resources, {5: HELVETICA})
    if op == "cs":
        resources = b"<< /Font << /F1 5 0 R >> /ColorSpace << " + key + b" /DeviceGray >> >>"
        return page(operand + b" cs 0 sc " + show, resources, {5: HELVETICA})
    if op == "Do":
        inner = stream(show, FORM + b" /Resources << /Font << /F1 5 0 R >> >>")
        return page(
            operand + b" Do", b"<< /XObject << " + key + b" 10 0 R >> >>", {5: HELVETICA, 10: inner}
        )
    raise ValueError(op)


@pytest.mark.parametrize("op", ["Tf", "gs", "Do"])
@pytest.mark.parametrize("length", LENGTHS)
def test_text_read_from_the_content_is_unknown_after_a_name_pdfium_cuts(op, length):
    """V2 reads the content with QPDF: of 254 bytes it gives the one glyph;
    of 255 or 256 the text is unknown, as PDFium looks up another key."""
    data = text_case(op, name(length), cut(length))
    with pdfacts.open(data) as document:
        found = pdfacts.glyphs(document, 0, rules=TextRules.V2)
    if length == 254:
        assert [glyph.text for glyph in found] == ["A"]
    else:
        assert found == Unknown(UnknownReason.UNREADABLE, _LONG_NAME)


@pytest.mark.parametrize("length", LENGTHS)
def test_text_after_a_colour_space_name_pdfium_cuts_keeps_its_glyph(length):
    """A colour space sets no glyph: the text is read, and only the colour
    is unknown where the name is longer than 84 bytes, as before #291."""
    data = text_case("cs", name(length), cut(length))
    with pdfacts.open(data) as document:
        found = pdfacts.glyphs(document, 0, rules=TextRules.V2)
    assert [glyph.text for glyph in found] == ["A"]
    assert isinstance(found[0].fill_colour, Unknown)


@pytest.mark.parametrize("op", [b"Tf", b"gs"])
def test_the_colour_of_a_path_after_a_long_font_or_state_name_is_read(op):
    """The colours of paths rest on no font and no state the content names:
    a long name there leaves a path's colour known."""
    key = name(256)
    kind = (
        b"/Font << " + key + b" 5 0 R >>"
        if op == b"Tf"
        else b"/ExtGState << " + key + b" << /LW 1 >> >>"
    )
    content = (
        b"BT " + key + b" 10 Tf ET" if op == b"Tf" else key + b" gs"
    ) + b" 1 0 0 rg 0 0 50 50 re f"
    data = page(content, b"<< " + kind + b" >>", {5: HELVETICA})
    with pdfacts.open(data) as document:
        found = pdfacts.paths(document, 0)
    assert [path.fill_colour for path in found] == [pdfacts.DisplayColour(255, 0, 0, 255)]


@pytest.mark.parametrize("length", [255, 256])
def test_the_colour_after_a_colour_space_name_pdfium_cuts_is_unknown(length):
    """The cut key names the Pattern colour space, the whole key DeviceRGB.
    PDFium selects the Pattern space and reports a colour of its own; QPDF
    would find DeviceRGB, set no pattern, and the colour PDFium reports
    would be given as known (white, before #291). The colour is unknown."""
    resources = (
        b"<< /ColorSpace << " + cut(length) + b" /Pattern " + name(length) + b" /DeviceRGB >>"
        b" /Pattern << /P 10 0 R >> >>"
    )
    data = page(name(length) + b" cs 1 0 0 sc 0 0 50 50 re f", resources, {10: PATTERN})
    with pdfacts.open(data) as document:
        found = pdfacts.paths(document, 0)
    assert len(found) == 1
    assert isinstance(found[0].fill_colour, Unknown)


GREEN_PATTERN = stream(
    b"0 1 0 rg 0 0 10 10 re f",
    b"/PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 10 10] /XStep 10 /YStep 10"
    b" /Resources << >>",
)


def rendered_at(data: bytes, x: int, y: int) -> tuple[int, int, int]:
    """PDFium's colour at (x, y) of the page, in points from the bottom left."""
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(data)
    try:
        image = document[0].render().to_pil().convert("RGB")
        return image.getpixel((x, image.height - 1 - y))
    finally:
        document.close()


@pytest.mark.parametrize("length", [255, 256])
def test_the_colour_after_a_form_name_pdfium_cuts_is_unknown(length):
    """The cut key names a form that fills with a green tiling pattern, the
    whole key a form that fills with grey. PDFium paints green; QPDF finds
    the grey form, which sets no pattern, and the grey PDFium does not paint
    would be given as known (before #291). The colour is unknown."""
    grey = stream(b"0.5 g 0 0 50 50 re f", FORM)
    green = stream(
        b"/Pattern cs /P scn 0 0 50 50 re f",
        FORM + b" /Resources << /Pattern << /P 12 0 R >> >>",
    )
    resources = b"<< /XObject << " + cut(length) + b" 11 0 R " + name(length) + b" 10 0 R >> >>"
    data = page(name(length) + b" Do", resources, {10: grey, 11: green, 12: GREEN_PATTERN})
    assert rendered_at(data, 25, 25) == (0, 255, 0)
    with pdfacts.open(data) as document:
        found = pdfacts.paths(document, 0)
    assert len(found) == 1
    assert isinstance(found[0].fill_colour, Unknown)


@pytest.mark.parametrize("length", [255, 256])
def test_the_stroke_after_a_stroke_colour_space_name_pdfium_cuts_is_unknown(length):
    """As for cs, with CS, SC and a stroke: the cut key names the Pattern
    colour space, the whole key DeviceRGB. The stroke colour is unknown."""
    resources = (
        b"<< /ColorSpace << " + cut(length) + b" /Pattern " + name(length) + b" /DeviceRGB >>"
        b" /Pattern << /P 10 0 R >> >>"
    )
    content = name(length) + b" CS 1 0 0 SC 10 w 0 25 m 50 25 l S"
    data = page(content, resources, {10: PATTERN})
    with pdfacts.open(data) as document:
        found = pdfacts.paths(document, 0)
    assert len(found) == 1
    assert isinstance(found[0].stroke_colour, Unknown)


def test_the_colour_after_a_colour_space_name_of_254_bytes_is_read():
    """Of 254 bytes both engines find the key: DeviceRGB, red."""
    data = page(
        name(254) + b" cs 1 0 0 sc 0 0 50 50 re f",
        b"<< /ColorSpace << " + name(254) + b" /DeviceRGB >> >>",
    )
    with pdfacts.open(data) as document:
        found = pdfacts.paths(document, 0)
    assert [path.fill_colour for path in found] == [pdfacts.DisplayColour(255, 0, 0, 255)]
