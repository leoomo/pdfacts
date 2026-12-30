"""Opt-in font selection on byte-built PDFs and constructed TrueType outlines (#352)."""

import io
import sys
from dataclasses import FrozenInstanceError

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build
from test_fill_text import CHECK, FRAME, TEXT, _ink, _objects

OTHER = p.FieldRef(object_number=61, generation=0, path=None)


def _font_builder():
    """Give the synthetic head table a fixed date in seconds since 1904."""
    from fontTools.fontBuilder import FontBuilder

    builder = FontBuilder(1000, isTTF=True)
    builder.font["head"].created = builder.font["head"].modified = 3_029_529_600
    return builder


def _font(*, rights=0, missing=False, blank=False, width=1000, variable=False):
    """Synthetic font. Two distinguishable rectangles stand for two Han codes."""
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    builder = _font_builder()
    order = [".notdef", "second", "latin", "first", "digit", "space"]
    builder.setupGlyphOrder(order)
    cmap = {ord("三"): "second", 65: "latin", 49: "digit", 32: "space"}
    if not missing:
        cmap[ord("张")] = "first"
    builder.setupCharacterMap(cmap)
    outlines = {}
    for name in order:
        pen = TTGlyphPen(None)
        if name != "space" and not (blank and name == "first"):
            x, y = {"first": (200, 800), "second": (800, 200)}.get(name, (400, 500))
            pen.moveTo((0, 0))
            pen.lineTo((0, y))
            pen.lineTo((x, y))
            pen.lineTo((x, 0))
            pen.closePath()
        outlines[name] = pen.glyph()
    builder.setupGlyf(outlines)
    builder.setupHorizontalMetrics(
        {name: (width if name in ("first", "second") else 500, 0) for name in order}
    )
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable(
        {"familyName": "Synthetic", "styleName": "Regular", "psName": "Synthetic"}
    )
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        usWinAscent=800,
        usWinDescent=200,
        sCapHeight=500,
        fsType=rights,
    )
    builder.setupPost()
    if variable:
        builder.setupFvar([("wght", 200, 400, 700, "Weight")], [])
    target = io.BytesIO()
    builder.save(target)
    return target.getvalue()


def _input(**kwargs):
    objects = _objects(**kwargs)
    objects[60] = b"<< /Type /Font /Subtype /TrueType /BaseFont /Custom /Widths [1000] >>"
    return build(objects, 1)


def _apply(data, value, font, ref=TEXT, **kwargs):
    return p.EditSession(data).add(p.Fill(ref, value, font=font)).apply(**kwargs).data


def _ref(data):
    with p.open(data) as doc:
        return p.fields(doc)[0].ref


def test_strict_keyword_only_and_private():
    raw = b"private-font-not-to-be-printed"
    op = p.Fill(TEXT, "A", font=raw)
    assert op.font == raw and "private" not in repr(op)
    with pytest.raises(FrozenInstanceError):
        op.font = None
    with pytest.raises(TypeError):
        p.Fill(TEXT, "A", raw)
    for invalid in [True, 123, bytearray(raw), object()]:
        with pytest.raises(TypeError):
            p.Fill(TEXT, "A", font=invalid)
    with pytest.raises(TypeError):
        p.Fill(CHECK, True, font="Helvetica")
    with pytest.raises(p.FillFailedError) as error:
        p.EditSession(_input()).add(op).apply()
    assert "private" not in str(error.value) and "private" not in repr(error.value)


def test_valid_truetype_without_optional_dependency(monkeypatch):
    program = _font()
    monkeypatch.setitem(sys.modules, "fontTools.ttLib", None)
    with pytest.raises(p.FillFailedError) as error:
        _apply(_input(), "张三A1", program)
    assert error.value.detail == "install pdfacts[fonts] for TrueType filling"


def test_latin_override_keeps_defaults_and_needs_no_fonttools(monkeypatch):
    monkeypatch.setitem(sys.modules, "fontTools.ttLib", None)
    data = _input(extra=b"/Q 2", da=b"/Body 10 Tf 0.5 g")
    for value in ("Müller", "Köln", ""):
        with pytest.raises(p.FillFailedError, match="font"):
            _apply(data, value, None, _ref(data))
        data = _apply(data, value, "Helvetica", _ref(data))
        with q.open(io.BytesIO(data)) as pdf:
            form = pdf.Root.AcroForm
            assert form.DR.Font.Body.BaseFont == q.Name.Custom
            assert bytes(form.DA) == b"/Body 10 Tf 0.5 g"
            normal = form.Fields[0].AP.N
            assert normal.Resources.Font.Body.BaseFont == q.Name.Helvetica
            assert normal.read_bytes().startswith(FRAME)
            assert str(form.Fields[0].V) == value
            if value:
                assert b"10 Tf 0.5 g" in normal.read_bytes()
                assert min(x for x, _ in _ink(data)) > 230
            else:
                assert not _ink(data)
    with pytest.raises(p.FillFailedError, match="fonts"):
        _apply(data, "A", b"font", _ref(data))


@pytest.mark.parametrize("name", ["", "Arial", "Symbol", "Helvetica /bad", "/Helvetica"])
def test_no_guessing_from_names(name):
    with pytest.raises(p.FillFailedError, match="font"):
        _apply(_input(), "OK", name)


def test_embedded_mapping_widths_alignment_and_program():
    font = _font()
    data = _apply(_input(da=b"/Body 10 Tf 0 g", extra=b"/Q 1"), "张三A1", font)
    with q.open(io.BytesIO(data)) as pdf:
        field = pdf.Root.AcroForm.Fields[0]
        assert bytes(field.V) == b"\xfe\xff\x5f\x20\x4e\x09\x00A\x001"
        n = field.AP.N
        # The advances are 10, 10, 5 and 5, centred in a 150-unit box.
        assert b"1 0 0 1 60 " in n.read_bytes()
        assert b"<0004000300020001> Tj" in n.read_bytes()
        body = n.Resources.Font.Body
        assert body.Subtype == q.Name.Type0 and str(body.Encoding) == "/Identity-H"
        (descendant,) = body.DescendantFonts
        assert descendant.Subtype == q.Name.CIDFontType2
        assert list(descendant.W[1]) == [500, 500, 1000, 1000] and descendant.W[0] == 1
        assert descendant.CIDToGIDMap.read_bytes() == bytes.fromhex("0000 0004 0002 0001 0003")
        assert descendant.FontDescriptor.FontFile2.read_bytes() == font
        mapping = body.ToUnicode.read_bytes().lower()
        assert b"<0004> <5f20>" in mapping and b"<0003> <4e09>" in mapping
        assert b"<0002> <0041>" in mapping and b"<0001> <0031>" in mapping


def test_render_replace_clear_and_no_accumulating_programs():
    data = _input(split=True)
    font = _font()
    for value in ("张", "三", "张", ""):
        data = _apply(data, value, font, _ref(data))
        assert data.count(font) == int(bool(value))
        with p.open(data) as doc:
            assert p.fields(doc)[0].value == value
            assert all(p.widgets(doc, i)[0].field.value == value for i in (0, 1))
        for page in (0, 1):
            ink = _ink(data, page)
            if value:
                xs, ys = zip(*ink, strict=True)
                if value == "张":
                    assert max(ys) - min(ys) > 2 * (max(xs) - min(xs))
                else:
                    assert max(xs) - min(xs) > 2 * (max(ys) - min(ys))
            else:
                assert not ink


def _pair():
    objects = _objects(existing=False)
    objects[1] = objects[1].replace(b"30 0 R]", b"30 0 R 61 0 R]")
    objects[4] = objects[4].replace(b"/Annots []", b"/Annots [61 0 R]")
    objects[61] = objects[20].replace(b"town", b"extra")
    return build(objects, 1)


def test_batch_and_separate_edits_share_the_program_and_keep_unrelated_appearances():
    data = _pair()
    font = _font()
    a, b = p.Fill(TEXT, "张", font=font), p.Fill(OTHER, "三", font=font)
    check = p.Fill(CHECK, True)
    first = p.EditSession(data).add(a).add(b).add(check).add(a).apply()
    assert first == p.EditSession(data).add(check).add(b).add(a).apply()
    assert first.data.count(font) == 1
    for initial in (first.data, _apply(data, "三", font, OTHER)):
        updated = _apply(initial, "张A", font, _ref(initial))
        assert updated.count(font) == 1
        with p.open(updated) as doc:
            left, box, right = p.fields(doc)
            assert left.value == "张A" and right.value == "三"
            assert box.value.raw == (b"X" if initial == first.data else b"Off")
        assert _ink(updated, 1) == _ink(initial, 1)


def test_conflicting_fonts_and_bad_last_glyph_fail_the_whole_batch():
    data = _pair()
    font = _font()
    a = p.Fill(TEXT, "A", font=font)
    for other in (
        p.Fill(TEXT, "A"),
        p.Fill(TEXT, "A", font="Helvetica"),
        p.Fill(OTHER, "B", font=font),
    ):
        for one, two in ((a, other), (other, a)):
            with pytest.raises(p.FillFailedError):
                p.EditSession(data).add(one).add(p.Fill(CHECK, True)).add(two).apply()


@pytest.mark.parametrize("rights", [2, 4, 512, 10, 1])
def test_restricted_embedding(rights):
    with pytest.raises(p.FillFailedError, match="embedding"):
        _apply(_input(), "张", _font(rights=rights))


@pytest.mark.parametrize(
    "options", [{"variable": True}, {"missing": True}, {"blank": True}, {"width": 0}]
)
def test_unsupported_program_or_unusable_glyph(options):
    with pytest.raises(p.FillFailedError):
        _apply(_input(), "张", _font(**options))


@pytest.mark.parametrize("value", ["张\n三", "ب", "张\ufe00", "A\u0301", "\ud800", "张" * 14])
def test_unsupported_layout_or_text(value):
    with pytest.raises(p.FillFailedError):
        _apply(_input(), value, _font())


def test_overrides_cannot_bypass_field_limits():
    for font, value in [(_font(), "张三"), ("Helvetica", "AB")]:
        for extra in (b"/MaxLen 1", b"/Ff 1", b"/Ff 4096 /MaxLen 1"):
            with pytest.raises(p.FillFailedError):
                _apply(_input(extra=extra), value, font)
        data = _apply(_input(extra=b"/Ff 4096"), value, font)
        with p.open(data) as doc:
            assert p.fields(doc)[0].value == value


@pytest.mark.parametrize("fault", ["font", "width", "unicode", "cid"])
def test_bad_resource_alone_fails_reopen(fault, monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_fields

    def wrong(self, changes):
        result = original(self, changes)
        with q.open(io.BytesIO(result)) as pdf:
            body = pdf.Root.AcroForm.Fields[0].AP.N.Resources.Font.Body
            desc = body.DescendantFonts[0]
            if fault == "font":
                desc.FontDescriptor.FontFile2.write(b"different")
            elif fault == "width":
                desc.W[1][0] = 499
            elif fault == "unicode":
                body.ToUnicode.write(b"bad")
            else:
                desc.CIDToGIDMap.write(b"\x00\x00\x00\x01")
            out = io.BytesIO()
            pdf.save(out, compress_streams=False)
            return out.getvalue()

    monkeypatch.setattr(QpdfDocument, "write_fields", wrong)
    with pytest.raises(p.FillFailedError):
        _apply(_input(), "张", _font())


def _colour_frame(extra=b""):
    from synthetic.builder import stream

    objects = _objects()
    # Synthetic resources for the preservation check. No profile interpretation.
    objects[55] = stream(b"synthetic ICC bytes", b"/N 3")
    objects[50] = stream(
        b"/C CS 0.1 0.2 0.3 SCN 1 w /Edge gs q 1 0 0 1 .5 23.5 cm "
        b"0 0 m 149 0 l 149 -23 l 0 -23 l h S Q\n/Tx BMC EMC",
        b"/Subtype /Form /BBox [0 0 150 24] /Resources << "
        b"/ColorSpace << /C [/ICCBased 55 0 R] >> "
        b"/ExtGState << /Edge << /BM /Normal /CA 1 /SA true " + extra + b" >> >> >>",
    )
    return build(objects, 1)


def test_opt_in_preserves_named_stroke_resources_and_commands():
    data = _colour_frame()
    with pytest.raises(p.FillFailedError):
        _apply(data, "A", None)
    for value, font in [("A", "Helvetica"), ("张", _font()), ("", _font())]:
        data = _apply(data, value, font, _ref(data))
        with q.open(io.BytesIO(data)) as pdf:
            normal = pdf.Root.AcroForm.Fields[0].AP.N
            assert normal.Resources.ColorSpace.C[1].read_bytes() == b"synthetic ICC bytes"
            assert normal.Resources.ExtGState.Edge.SA is True
            assert normal.read_bytes().startswith(b"/C CS 0.1 0.2 0.3 SCN 1 w /Edge gs q")
    for extra in (b"/ca 0", b"/SMask << >>", b"/Font [/X 5]"):
        with pytest.raises(p.FillFailedError):
            _apply(_colour_frame(extra), "A", "Helvetica")


@pytest.mark.parametrize("rights", [8, 0x100, 0x108])
def test_editable_and_whole_font_permissions(rights):
    program = _font(rights=rights)
    data = _apply(_input(), "张", program)
    assert data.count(program) == 1


def test_reject_oversized_font_and_invalid_checksum():
    font = _font()
    for data in [b"x" * (16 * 1024 * 1024 + 1), font[:-1] + bytes([font[-1] ^ 1])]:
        with pytest.raises(p.FillFailedError):
            _apply(_input(), "张", data)


def test_an_equal_length_program_swap_fails_verification(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_fields
    program = _font()

    def wrong(self, changes):
        result = original(self, changes)
        assert result.count(program) == 1
        return result.replace(program, program[:-1] + bytes([program[-1] ^ 1]))

    monkeypatch.setattr(QpdfDocument, "write_fields", wrong)
    with pytest.raises(p.FillFailedError, match="resources"):
        _apply(_input(), "张", program)


def test_named_border_profile_is_verified(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_fields

    def wrong(self, changes):
        result = original(self, changes)
        return result.replace(b"synthetic ICC bytes", b"different ICC bytes")

    monkeypatch.setattr(QpdfDocument, "write_fields", wrong)
    with pytest.raises(p.FillFailedError, match="appearance"):
        _apply(_colour_frame(), "A", "Helvetica")


def test_font_preparation_counts_towards_the_deadline(clock, monkeypatch):
    from pdfacts.core import document

    original = document.read_font
    now = [0.0]
    clock(lambda: now[0])

    def slow(*args):
        font = original(*args)
        now[0] = 4.0
        return font

    monkeypatch.setattr(document, "read_font", slow)
    with pytest.raises(p.LimitExceededError) as error:
        _apply(_input(), "张", _font(), limits=p.Limits(deadline_seconds=3))
    assert error.value.limit == "deadline_seconds"


def test_named_and_embedded_faces_set_replace_and_clear_in_one_save():
    data = _pair()
    program = _font()
    for left, right in [("Müller", "张三"), ("Köln", "A1"), ("", "")]:
        with p.open(data) as doc:
            first, check, last = p.fields(doc)
        a = p.Fill(first.ref, left, font="Helvetica")
        b = p.Fill(last.ref, right, font=program)
        c = p.Fill(check.ref, bool(left))
        result = p.EditSession(data).add(a).add(b).add(c).apply()
        assert result == p.EditSession(data).add(c).add(b).add(a).apply()
        data = result.data
        with p.open(data) as doc:
            first, check, last = p.fields(doc)
            assert first.value == left and last.value == right
            assert check.value.raw == (b"X" if left else b"Off")
        assert data.count(program) == int(bool(right))
