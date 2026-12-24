"""What the move to QPDF 12.4.4 changed besides the faults it fixes (#198).

Each file is built byte by byte, or built so and then encrypted.
"""

from __future__ import annotations

import re
import struct
import warnings
import zlib

import pytest

import pdfacts
from pdfacts import TextRules, Unknown, UnknownReason
from synthetic.builder import build, build_with_object_stream, stream
from synthetic.encryption import encrypt

FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
CONTENT = b"BT /F1 10 Tf (A) Tj ET "


def page(content: bytes, entries: bytes = b"") -> dict[int, bytes]:
    """Objects 1 to 5: a page that draws `content` with the font of object 5."""
    return {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> " + entries + b">>",
        4: content,
        5: FONT,
    }


def text(data: bytes, password: str | None = None) -> list | Unknown:
    with pdfacts.open(data, password=password) as document:
        found = pdfacts.glyphs(document, 0, rules=TextRules.V2)
    return found if isinstance(found, Unknown) else [glyph.text for glyph in found]


def a_font_in_a_stream_whose_count_is_in_another() -> bytes:
    """The font is in object stream 9, whose /N is object 6 in object stream 7."""
    objects = page(stream(CONTENT))
    font = objects.pop(5)
    objects[9] = stream(b"5 0 " + font, b"/Type /ObjStm /N 6 0 R /First 4")
    data = build_with_object_stream(objects, [(6, b"1")], {6: 0}, 1)
    row = data.index(b"stream\n", data.index(b"/XRef")) + len(b"stream\n") + 5 * 7
    assert data[row : row + 7] == bytes(7)
    return data[:row] + struct.pack(">BIH", 2, 9, 0) + data[row + 7 :]


def test_what_a_rewrite_loses_is_named_in_its_warnings():
    data = a_font_in_a_stream_whose_count_is_in_another()
    assert text(data) == ["A"]
    rewritten = pdfacts.EditSession(data).add(pdfacts.Rewrite()).apply()
    for result in (pdfacts.recover(data), rewritten):
        lost = text(result.data)
        assert isinstance(lost, Unknown) and lost.reason is UnknownReason.INVALID
        assert any("needed to read another object stream" in one for one in result.warnings)


def test_a_filter_written_as_an_array_is_kept():
    packed = zlib.compress(CONTENT + b" " * 500, 0)
    data = build(page(stream(packed, b"/Filter [/FlateDecode]")), 1)
    result = pdfacts.recover(data)
    assert packed in result.data
    assert text(result.data) == ["A"]


def test_a_key_repeated_very_often():
    """QPDF 12.4.4 warns on each repeated key and recover() keeps its warnings.
    Under #195 the duplicate-key warnings no longer make V2 text unknown (they
    stay in Document.warnings and in recover()'s warnings)."""
    data = build(page(stream(CONTENT), b"/A 1 " * 12), 1)
    assert text(data) == ["A"]
    with pdfacts.open(data) as document:
        _ = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert any("duplicated key /A" in w for w in document.warnings)
    result = pdfacts.recover(data)
    assert result.page_count == 1
    assert any("duplicated key /A" in one for one in result.warnings)


@pytest.mark.parametrize("key", [b"/O", b"/U"])
def test_an_encryption_string_that_is_a_reference(key):
    data = encrypt(build(page(stream(CONTENT)), 1), user="u", owner="o", compress=False)
    number = int(re.search(rb"/Encrypt (\d+) 0 R", data)[1])
    body = re.search(rb"\n%d 0 obj\n(.*?)\nendobj" % number, data, re.DOTALL)[1]
    value = re.search(key + rb" (<[0-9a-f]+>)", body)[1]
    size = int(re.search(rb"/Size (\d+)", data)[1])
    trailer = re.search(rb"trailer << (.*?) >>\nstartxref\n(\d+)", data, re.DOTALL)
    # An update that writes the dictionary again and the string on its own.
    out = data
    offsets = []
    for n, content in ((number, body.replace(value, b"%d 0 R" % size)), (size, value)):
        offsets.append((n, len(out)))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, content)
    at = len(out)
    out += b"xref\n" + b"".join(b"%d 1\n%010d 00000 n \n" % one for one in offsets)
    entries = re.sub(rb"/Size \d+", b"/Size %d" % (size + 1), trailer[1])
    out += b"trailer << %s /Prev %s >>\nstartxref\n%d\n%%%%EOF\n" % (entries, trailer[2], at)
    for password in ("u", "o"):
        assert text(out, password) == ["A"]
        assert pdfacts.recover(out, password=password).page_count == 1


@pytest.mark.parametrize("ending", [b"BI EI", b"BI /W 1 EI"])
@pytest.mark.parametrize("filtered", ["error", "always"])
def test_a_broken_inline_image_leaves_the_colour_unknown_and_warns_nobody(ending, filtered):
    """pikepdf's own reader of contents drops such an image with a warning."""
    data = build(page(stream(b"0 1 0 rg 10 5 5 5 re f /Pattern cs " + ending)), 1)
    with warnings.catch_warnings(record=True) as heard:
        warnings.simplefilter(filtered)
        with pdfacts.open(data) as document:
            (path,) = pdfacts.paths(document, 0)
    assert isinstance(path.fill_colour, Unknown)
    assert not [one for one in heard if "inline image" in str(one.message)]
