"""A synthetic TrueType program under contradictory declarations (#344).

The file, the two glyphs in the font and the text that uses it are all
constructed here. The other page shares the resources but uses Helvetica.
"""

from __future__ import annotations

import struct
import zlib

import pytest

import pdfacts as p
from pdfacts.backends import pdfium, qpdf
from synthetic.builder import FONT, build, stream


def _program(advance=500) -> bytes:
    """A two-glyph sfnt. A is a rectangle 400 units wide."""
    pack = struct.pack
    version = b"\0\1\0\0"
    head = version * 2 + bytes(4) + pack(">IHH", 0x5F0F3CF5, 0, 1000)
    head += bytes(16) + pack(">4hHHhhh", 0, 0, 400, 700, 0, 8, 2, 0, 0)
    hhea = version + pack(">hhHhhh", 800, -200, 0, advance, 0, 100)
    hhea += pack(">hh", 400, 1) + bytes(14) + pack(">H", 2)
    # One contour, four on-curve points. The .notdef glyph has no outline.
    glyph = pack(">hhhhhHH", 1, 0, 0, 400, 700, 3, 0)
    glyph += b"\x01" * 4 + pack(">8h", 0, 400, 0, -400, 0, 0, 700, 0)
    # Windows Unicode BMP, format 4. Code 65 maps to glyph 1.
    cmap = pack(">HHHHI", 0, 1, 3, 1, 12)
    cmap += pack(">16H", 4, 32, 0, 4, 4, 1, 0, 65, 65535, 0, 65, 65535, 65536 - 64, 1, 0, 0)
    tables = {
        b"cmap": cmap,
        b"glyf": glyph,
        b"head": head,
        b"hhea": hhea,
        b"hmtx": pack(">HhHh", 500, 0, advance, 0),
        b"loca": pack(">3H", 0, 0, len(glyph) // 2),
        b"maxp": version + pack(">14H", 2, 4, 1, 0, 0, 1, *([0] * 8)),
        b"name": pack(">3H", 0, 0, 6),
        b"post": pack(">I", 0x30000) + bytes(28),
    }
    directory = version + pack(">4H", len(tables), 128, 3, 16)
    data = b""
    for name, table in tables.items():
        offset = 12 + 16 * len(tables) + len(data)
        padded = table + bytes(-len(table) % 4)
        checksum = sum(word for (word,) in struct.iter_unpack(">I", padded)) % 2**32
        directory += name + pack(">III", checksum, offset, len(table))
        data += padded
    result = bytearray(directory + data)
    total = sum(word for (word,) in struct.iter_unpack(">I", result))
    head_offset = result.index(head)
    struct.pack_into(">I", result, head_offset + 8, (0xB1B0AFBA - total) % 2**32)
    return bytes(result)


SHOW = b"BT /F 12 Tf 10 20 Td (A) Tj ET"
OTHER = b"BT /H 12 Tf 10 20 Td (B) Tj ET"


def _objects(subtype=b"[0]", *, content=SHOW, also=False, rule_a=False, form=False, program=None):
    font = (
        b"<< /Type /Font /Subtype %s /BaseFont /Block /FirstChar 65 /LastChar 65"
        b" /Widths [500] /Encoding /WinAnsiEncoding /FontDescriptor %d 0 R >>"
    )
    descriptor = (
        b"<< /Type /FontDescriptor /FontName /Block /Flags 32 /FontBBox [0 -200 500 800]"
        b" /ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 /FontFile2 %d 0 R >>"
    )
    resources = b"/Font << /H 10 0 R " + (b"/F 7 0 R " if not form else b"")
    resources += (b"/G 11 0 R" if also else b"") + b" >>"
    if form:
        resources += b" /XObject << /X 14 0 R >>"
    page = b"<< /Type /Page /Parent 2 0 R /Contents %d 0 R >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox [0 0 100 80]"
        b" /Resources << " + resources + b" >> >>",
        3: page % 5,
        4: page % 6,
        5: stream((b"%" + b"." * 300 + b"\n" if rule_a else b"") + (b"/X Do" if form else content)),
        6: stream(OTHER),
        7: font % (subtype, 8),
        8: descriptor % 9,
        9: stream(_program() if program is None else program),
        10: FONT,
    }
    if also:
        objects[11] = font % (b"/TrueType", 12)
        objects[12] = descriptor % 13
        objects[13] = stream(zlib.compress(_program()), b"/Filter /FlateDecode")
    if form:
        objects[14] = stream(
            content,
            b"/Type /XObject /Subtype /Form /BBox [0 0 100 80]"
            b" /Resources << /Font << /F 7 0 R >> >>",
        )
    return objects


def _file(*args, **kwargs):
    return build(_objects(*args, **kwargs), 1)


def _given(d, index, text):
    for reader in (p.glyphs, p.words, p.lines):
        assert "".join(item.text for item in reader(d, index)) == text
    assert len(d.pages[index].render().data) == 100 * 80


def _refused(d):
    for reader in (p.glyphs, p.words, p.lines):
        answer = reader(d, 0)
        assert isinstance(answer, p.Unknown)
        assert answer.reason is p.UnknownReason.UNREADABLE
        assert "TrueType" in answer.detail
    with pytest.raises(p.EngineError, match="TrueType") as caught:
        d.pages[0].render()
    assert caught.value.engine == "pdfium"


@pytest.mark.parametrize("subtype", [b"[0]", b"/Type1", b"/MMType1"])
def test_only_the_page_that_shows_the_font_is_refused(subtype):
    with p.open(_file(subtype)) as d:
        _given(d, 1, "B")
        _refused(d)
        _given(d, 1, "B")
        assert d.warnings == ()


def test_render_first_and_text_in_a_form():
    with p.open(_file(form=True)) as d:
        with pytest.raises(p.EngineError, match="TrueType"):
            d.pages[0].render(pixel_format="rgb", region=p.Rect(80, 60, 90, 70))
        _refused(d)
        _given(d, 1, "B")


def test_no_trust_in_the_original_page_mapping_or_change_to_rule_a():
    with p.open(_file(rule_a=True)) as d:
        for rules in ("v2", "v3"):
            assert p.glyphs(d, 0, rules=rules).reason is p.UnknownReason.ENGINES_DISAGREE
        before = d.warnings
        _refused(d)
        _given(d, 1, "B")
        assert d.warnings == before


def test_the_content_readers_keep_the_codes_shown():
    with p.open(_file(b"/Type1")) as d:
        for rules in ("v2", "v3"):
            _refused(d)
            for reader in (p.glyphs, p.words, p.lines):
                assert [item.text for item in reader(d, 0, rules=rules)] == ["A"]


@pytest.mark.parametrize("chosen", [b"F", b"G"])
def test_same_name_and_program_length_are_insufficient(chosen):
    objects = _objects(also=True, content=SHOW.replace(b"/F", b"/" + chosen))
    objects[13] = stream(_program(501))
    with p.open(build(objects, 1)) as d:
        if chosen == b"F":
            _refused(d)
        else:
            _given(d, 0, "A")


def test_a_matching_composite_fonts_descendant_also_leaves_use_ambiguous():
    objects = _objects(also=True)
    objects[15] = objects[11].replace(b"/TrueType", b"/CIDFontType2")
    objects[11] = (
        b"<< /Type /Font /Subtype /Type0 /BaseFont /Block /Encoding /Identity-H"
        b" /DescendantFonts [15 0 R] >>"
    )
    with p.open(build(objects, 1)) as d:
        _given(d, 0, "A")


def test_unrelated_resource_warnings_stay_private():
    objects = _objects()
    objects[2] = objects[2].replace(b"/H 10 0 R", b"/H 10 0 R /Unused 15 0 R")
    # A missing dictionary value. Resolving the resource in the original
    # reader's view would put the warning on the document.
    objects[15] = b"<< /Type /Font /Subtype /Type1 /Missing >>"
    with p.open(build(objects, 1)) as d:
        assert d.warnings == ()
        _given(d, 1, "B")
        _refused(d)
        assert d.warnings == ()


@pytest.mark.parametrize(
    ("kwargs", "text"),
    [
        ({"subtype": b"/TrueType"}, "A"),
        ({"content": OTHER}, "B"),
        ({"content": b"BT /F 12 Tf ET"}, ""),
        ({"also": True}, "A"),
        ({"program": b"not a font"}, "A"),
    ],
)
def test_a_declaration_alone_is_no_reason_to_refuse(kwargs, text):
    with p.open(_file(**kwargs)) as d:
        _given(d, 0, text)
        assert d.warnings == ()


def test_item_and_pixel_limits_still_apply():
    data = _file(content=SHOW.replace(b"(A)", b"(AA)"))
    with p.open(data, limits=p.Limits(max_items_per_page=1, max_render_pixels=1)) as d:
        with pytest.raises(p.LimitExceededError, match="max_items_per_page"):
            p.glyphs(d, 0)
        with pytest.raises(p.LimitExceededError, match="max_render_pixels"):
            d.pages[0].render()


def test_the_other_engines_page_can_even_use_the_same_bytes():
    # As in #316, only QPDF takes /Pages followed by a vertical tab as
    # /Pages. PDFium selects the other tree. Both show exactly the same A
    # from the same stream, but only QPDF's page declares it as Type 1.
    objects = _objects(b"/Type1")
    objects[1] = b"<< /Type /Catalog /Pages 15 0 R /Pages\x0b2 0 R >>"
    objects[15] = objects[2].replace(b"3 0 R 4 0 R", b"16 0 R 17 0 R").replace(b"/F 7", b"/F 18")
    objects[16] = objects[3].replace(b"/Parent 2", b"/Parent 15")
    objects[17] = objects[4].replace(b"/Parent 2", b"/Parent 15")
    objects[18] = objects[7].replace(b"/Type1", b"/TrueType")
    with p.open(build(objects, 1)) as d:
        assert d.pages[0].ref.object_number.reason is p.UnknownReason.ENGINES_DISAGREE
        before = d.warnings
        _given(d, 0, "A")
        assert d.warnings == before


def test_a_state_naming_the_program_that_pdfium_does_not_take():
    # As in test_text_gs_font, PDFium keeps the preceding font. The state's
    # declaration is no evidence that the program is actually in use.
    objects = _objects(content=b"BT /H 12 Tf /G gs 10 20 Td (B) Tj ET")
    objects[2] = objects[2].replace(
        b"/F 7 0 R  >>", b">> /ExtGState << /G << /Font [7 0 R 12] >> >>"
    )
    assert b"/F 7 0 R" not in objects[2]
    with p.open(build(objects, 1)) as d:
        _given(d, 0, "B")


def test_an_unreadable_alternative_cannot_be_ruled_out():
    objects = _objects(also=True)
    objects[13] = stream(b"unreadable", b"/Filter /FlateDecode")
    with p.open(build(objects, 1)) as d:
        _given(d, 0, "A")
        assert d.warnings == ()


def test_too_many_declarations_do_not_establish_a_conflict():
    objects = _objects()
    many = b" ".join(b"/G%d 10 0 R" % n for n in range(512))
    objects[2] = objects[2].replace(b"/H 10 0 R", many)
    with p.open(build(objects, 1)) as d:
        _given(d, 0, "A")


def test_no_font_reads_on_ordinary_pages_and_one_check_per_suspect_page(monkeypatch):
    original = pdfium.PdfiumDocument.font_evidence
    seen = []

    def counted(self, index):
        seen.append(index)
        return original(self, index)

    monkeypatch.setattr(pdfium.PdfiumDocument, "font_evidence", counted)
    with p.open(_file(b"/TrueType")) as d:
        _given(d, 0, "A")
        _given(d, 1, "B")
    assert seen == []
    with p.open(_file()) as d:
        p.glyphs(d, 0, rules="v2")
        p.glyphs(d, 0, rules="v3")
        assert seen == []
        _refused(d)
        _refused(d)
        assert seen == [0]


@pytest.mark.parametrize("backend", [pdfium, qpdf])
def test_the_font_byte_budget_on_each_side(monkeypatch, backend):
    monkeypatch.setattr(backend, "FONT_BYTES", len(_program()) - 1)
    with p.open(_file()) as d:
        _given(d, 0, "A")


def test_the_content_limit_precedes_the_font_check(monkeypatch):
    calls = []
    original = qpdf.QpdfDocument.suspect_font

    def counted(self, index):
        calls.append(index)
        return original(self, index)

    monkeypatch.setattr(qpdf.QpdfDocument, "suspect_font", counted)
    with p.open(_file(), limits=p.Limits(max_content_bytes_per_page=len(SHOW) - 1)) as d:
        with pytest.raises(p.LimitExceededError, match="max_content_bytes_per_page"):
            p.glyphs(d, 0)
        with pytest.raises(p.LimitExceededError, match="max_content_bytes_per_page"):
            d.pages[0].render()
    assert calls == []
