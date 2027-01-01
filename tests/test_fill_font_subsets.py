"""Opt-in TrueType subsets on byte-built PDFs and synthetic outlines (#354)."""

import io
import re
from dataclasses import FrozenInstanceError

import pikepdf as q
import pytest
from fontTools.ttLib import TTFont

import pdfacts as p
from synthetic.builder import build
from test_fill_fonts import OTHER, _font, _font_builder, _input, _pair, _ref
from test_fill_text import CHECK, FRAME, TEXT, _ink, _objects


def _fill(data, font, value="张", *, subset=True, **kwargs):
    op = p.Fill(_ref(data), value, font=font, subset=subset)
    return p.EditSession(data).add(op).apply(**kwargs).data


def _body(field):
    return field.AP.N.Resources.Font.Body


def _embedded(body):
    return body.DescendantFonts[0].FontDescriptor.FontFile2.read_bytes()


def _programs(data):
    with q.open(io.BytesIO(data)) as pdf:
        return [
            obj.FontFile2.read_bytes()
            for obj in pdf.objects
            if isinstance(obj, q.Dictionary) and "/FontFile2" in obj
        ]


def test_opt_in_only_for_bytes_and_strict_bool():
    font = _font()
    op = p.Fill(TEXT, "三", font=font, subset=True)
    assert op.subset is True and "Synthetic" not in repr(op)
    with pytest.raises(FrozenInstanceError):
        op.subset = False
    for value in (0, 1, None, "yes", b""):
        with pytest.raises(TypeError):
            p.Fill(TEXT, "A", font=font, subset=value)
    for choice in (None, "Helvetica"):
        with pytest.raises(TypeError):
            p.Fill(TEXT, "A", font=choice, subset=True)
    with pytest.raises(TypeError):
        p.Fill(CHECK, True, subset=True)
    with pytest.raises(TypeError):
        p.Fill(TEXT, "A", True, font=font)
    assert p.Fill(CHECK, True).subset is False
    assert p.Fill(TEXT, "A", font="Helvetica").subset is False
    default = p.EditSession(_input()).add(p.Fill(TEXT, "张", font=font)).apply().data
    assert default == _fill(_input(), font, subset=False)
    assert _programs(default) == [font]


@pytest.mark.parametrize("rights", [2, 4, 10, 0x100, 0x108, 0x200])
@pytest.mark.parametrize("value", ["", "张"])
def test_subset_permissions_even_on_clear(rights, value):
    font = _font(rights=rights)
    with pytest.raises(p.FillFailedError, match="embedding|subset"):
        _fill(_input(), font, value)
    if rights in (0x100, 0x108):
        assert _programs(_fill(_input(), font, subset=False)) == [font]


def test_shared_subset_maps_metrics_and_layout(monkeypatch):
    from fontTools.misc import timeTools

    font = _font(rights=8)
    data = _pair()
    first = p.Fill(TEXT, "张1", font=font, subset=True)
    other = p.Fill(OTHER, "三", font=font, subset=True)
    check = p.Fill(CHECK, True)
    a = p.EditSession(data).add(first).add(check).add(other).add(first).apply()
    monkeypatch.setattr(timeTools.time, "time", lambda: 1700000000)
    assert a == p.EditSession(data).add(other).add(check).add(first).apply()
    assert font not in a.data
    (program,) = _programs(a.data)
    with q.open(io.BytesIO(a.data)) as pdf, TTFont(io.BytesIO(program)) as ttf:
        left, box, right = pdf.Root.AcroForm.Fields
        assert (str(left.V), str(right.V), bytes(box.AS)) == ("张1", "三", b"/X")
        body = _body(left)
        assert _body(right).objgen == body.objgen
        child = body.DescendantFonts[0]
        descriptor = child.FontDescriptor
        name = str(body.BaseFont)
        assert re.fullmatch(r"/[A-Z]{6}\+Synthetic", name)
        assert name == str(child.BaseFont) == str(descriptor.FontName)
        assert {n.toUnicode() for n in ttf["name"].names if n.nameID == 6} == {name[1:]}
        assert descriptor.FontFile2.Length1 == len(program)
        # Input order .notdef, 三, A, 张, 1, space. Discard A and space.
        assert ttf["maxp"].numGlyphs == 4
        assert {chr(c): ttf.getGlyphID(g) for c, g in ttf.getBestCmap().items()} == {
            "三": 1,
            "张": 2,
            "1": 3,
        }
        assert child.CIDToGIDMap.read_bytes() == bytes.fromhex("0000 0003 0001 0002")
        assert child.W[0] == 1 and list(child.W[1]) == [500, 1000, 1000]
        assert b"<00030001> Tj" in left.AP.N.read_bytes()
        assert b"<0002> Tj" in right.AP.N.read_bytes()
        cmap = body.ToUnicode.read_bytes().lower()
        assert b"<0001> <0031>" in cmap and b"<0002> <4e09>" in cmap
        assert b"<0003> <5f20>" in cmap and b"<0041>" not in cmap


def test_keep_original_global_box_colour_and_center_after_dropping_tall_glyph():
    data = _input(da=b"/Body 10 Tf 0.25 g", extra=b"/Q 1", split=True)
    result = _fill(data, _font(), "三")
    with q.open(io.BytesIO(result)) as pdf:
        first, second = pdf.Root.AcroForm.Fields[0].Kids
        assert _body(first).objgen == _body(second).objgen
        for widget in (first, second):
            # The requested rectangle is 200 high, the original face reaches 800.
            # A 10-unit line in 150 by 24 has origin (70,8).
            content = widget.AP.N.read_bytes()
            assert content.startswith(FRAME)
            assert b"10 Tf 0.25 g 1 0 0 1 70 8 Tm <0001> Tj" in content
    for page in (0, 1):
        xs, ys = zip(*_ink(result, page), strict=True)
        assert max(xs) - min(xs) > 2 * (max(ys) - min(ys))


def _composite_font():
    """Two levels of unencoded components. A detached dot sits above a bar."""
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    builder = _font_builder()
    order = [".notdef", "unused", "bar", "dot", "accent", "word"]
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({65: "unused", ord("张"): "word"})
    glyf = {}
    for name in order:
        pen = TTGlyphPen(glyf)
        if name == "word":
            pen.addComponent("bar", (1, 0, 0, 1, 0, 0))
            pen.addComponent("accent", (1, 0, 0, 1, 300, 0))
        elif name == "accent":
            pen.addComponent("dot", (1, 0, 0, 1, 0, 600))
        else:
            width = 800 if name == "bar" else 200
            pen.moveTo((0, 0))
            pen.lineTo((0, 200))
            pen.lineTo((width, 200))
            pen.lineTo((width, 0))
            pen.closePath()
        glyf[name] = pen.glyph()
    builder.setupGlyf(glyf)
    builder.setupHorizontalMetrics({name: (1000, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable(
        {
            "familyName": "Composite",
            "styleName": "Regular",
            "psName": "Composite",
            "licenseDescription": "Synthetic test licence",
        }
    )
    builder.setupOS2(sCapHeight=800, fsType=0)
    builder.setupPost()
    result = io.BytesIO()
    builder.save(result)
    return result.getvalue()


def test_nested_components_reachable_without_extra_character_codes():
    data = _fill(_input(), _composite_font())
    (program,) = _programs(data)
    with TTFont(io.BytesIO(program)) as font:
        assert font["maxp"].numGlyphs == 5
        assert font["name"].getDebugName(13) == "Synthetic test licence"
        assert set(font.getBestCmap()) == {ord("张")}
        name = font.getBestCmap()[ord("张")]
        assert font.getGlyphID(name) == 4
        glyf = font["glyf"]
        assert glyf[name].isComposite()
        assert [font.getGlyphID(c.glyphName) for c in glyf[name].components] == [1, 3]
        assert font.getGlyphID(glyf[font.getGlyphName(3)].components[0].glyphName) == 2
        points, ends, _ = glyf[name].getCoordinates(glyf)
        assert list(ends) == [3, 7]
        assert (300, 600) in points and (500, 800) in points
    ink = _ink(data)
    # At twice the page scale, the two 200-unit contours each span
    # 4.8 pixels, starting near y=30.4 and y=44.8 from the top.
    rows = {y for _, y in ink}
    assert {32, 33, 46, 47} <= rows
    assert rows.isdisjoint(range(37, 43))


def test_replacement_and_clear_leave_other_fields_and_shared_resources_alone():
    font = _font()
    a = p.Fill(TEXT, "张", font=font, subset=True)
    b = p.Fill(OTHER, "三", font=font, subset=True)
    initial = p.EditSession(_pair()).add(a).add(b).apply().data
    (shared,) = _programs(initial)
    changed = _fill(initial, font, "A")
    assert len(_programs(changed)) == 2
    with q.open(io.BytesIO(changed)) as doc:
        left, _, right = doc.Root.AcroForm.Fields
        assert str(left.V) == "A" and str(right.V) == "三"
        assert _embedded(_body(right)) == shared
        assert _body(left).BaseFont != _body(right).BaseFont
        assert b"<0001> <0041>" in _body(left).ToUnicode.read_bytes()
    empty = _fill(changed, font, "")
    assert _programs(empty) == [shared] and not _ink(empty)
    with p.open(empty) as doc:
        left, _, right = p.fields(doc)
        assert left.value == "" and right.value == "三"
    final = p.EditSession(empty).add(p.Fill(right.ref, "", font=font, subset=True)).apply().data
    assert not _programs(final) and not _ink(final, 1)


def test_one_source_cannot_request_both_modes_in_either_order():
    font = _font()
    a = p.Fill(TEXT, "张", font=font, subset=True)
    for ref in (TEXT, OTHER):
        b = p.Fill(ref, "张", font=font)
        for first, last in ((a, b), (b, a)):
            with pytest.raises(p.FillFailedError, match="conflict"):
                p.EditSession(_pair()).add(first).add(p.Fill(CHECK, True)).add(last).apply()


@pytest.mark.parametrize("value", ["B", "张" * 14, "A" * 4097, "A\n"])
def test_refuse_missing_overflow_and_layout(value):
    with pytest.raises(p.FillFailedError):
        _fill(_input(), _font(), value)


def test_subset_limits_and_invalid_inputs():
    for source in (b"secret-test-bytes", b"x" * (16 * 1024 * 1024 + 1), _font(variable=True)):
        with pytest.raises(p.FillFailedError) as error:
            _fill(_input(), source)
        assert "secret-test" not in str(error.value)
    for extra in (b"/Ff 1", b"/MaxLen 1"):
        with pytest.raises(p.FillFailedError):
            _fill(_input(extra=extra), _font(), "张1")
    with pytest.raises(p.LimitExceededError):
        _fill(_input(), _font(), limits=p.Limits(max_bytes=100))


@pytest.mark.parametrize("fault", ["program", "cid", "unicode", "name"])
def test_reopen_checks_the_actual_subset_and_its_mappings(monkeypatch, fault):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_fields

    def wrong(self, changes):
        result = original(self, changes)
        with q.open(io.BytesIO(result)) as doc:
            body = _body(doc.Root.AcroForm.Fields[0])
            desc = body.DescendantFonts[0]
            raw = {
                "program": _embedded(body),
                "cid": desc.CIDToGIDMap.read_bytes(),
                "unicode": body.ToUnicode.read_bytes(),
                "name": bytes(desc.FontDescriptor.FontName),
            }[fault]
            assert raw in result
            return result.replace(raw, raw[:-1] + bytes([raw[-1] ^ 1]), 1)

    monkeypatch.setattr(QpdfDocument, "write_fields", wrong)
    with pytest.raises(p.FillFailedError, match="resources"):
        _fill(_input(), _font())


def test_subsetter_failure_never_falls_back_to_full_program(monkeypatch):
    from fontTools import subset

    def fail(*args, **kwargs):
        raise ValueError("private bytes")

    monkeypatch.setattr(subset.Subsetter, "subset", fail)
    with pytest.raises(p.FillFailedError) as error:
        _fill(_input(), _font())
    assert "private" not in str(error.value)


def test_distinct_inputs_with_the_same_selected_outline_keep_separate_tags():
    # The different widths concern glyphs that will be discarded, not "A".
    first = p.Fill(TEXT, "A", font=_font(width=750), subset=True)
    second = p.Fill(OTHER, "A", font=_font(width=900), subset=True)
    result = p.EditSession(_pair()).add(first).add(second).apply()
    assert result == p.EditSession(_pair()).add(second).add(first).apply()
    with q.open(io.BytesIO(result.data)) as pdf:
        left, _, right = pdf.Root.AcroForm.Fields
        one, two = _body(left), _body(right)
        assert one.objgen != two.objgen
        assert bytes(one.BaseFont)[1:7] != bytes(two.BaseFont)[1:7]
        for body in (one, two):
            assert b"<0001> <0041>" in body.ToUnicode.read_bytes()
            assert list(body.DescendantFonts[0].W[1]) == [500]


def test_two_maps_for_identical_program_bytes_do_not_share_a_body_or_verification():
    # Exercise the writer directly with two valid CID spaces over the same
    # program. Byte equality alone cannot identify a PDF font.
    from dataclasses import replace

    from pdfacts.backends.protocols import EmbeddedFont, TextChange, TextStream, TextStyle

    font = _font()

    def change(n, char, gid, width):
        face = EmbeddedFont(
            font,
            "Synthetic",
            char,
            (gid,),
            (width,),
            (0, 0, 800, 800),
            800,
            -200,
            500,
            0,
            400,
            0,
            ((0, 0, 200, 800) if char == "张" else (0, 0, 400, 500),),
        )
        style = TextStyle(b"/Body 12 Tf 0 g", "Synthetic", 12, (0,), 0, None, face)
        stream = TextStream(150, 24, b"/Tx BMC BT /Body 12 Tf 3 6 Td <0001> Tj ET EMC")
        return TextChange((n, 0), ((n, 0),), char, style, (stream,))

    changes = (change(20, "张", 3, 1000), change(61, "A", 2, 500))
    with p.open(_pair()) as doc, doc._access() as access:
        data = access.write_fields(changes)
    assert data.count(font) == 1
    with q.open(io.BytesIO(data)) as pdf:
        left, _, right = pdf.Root.AcroForm.Fields
        a, b = _body(left), _body(right)
        assert a.objgen != b.objgen
        assert a.DescendantFonts[0].CIDToGIDMap.read_bytes() == bytes.fromhex("0000 0003")
        assert b.DescendantFonts[0].CIDToGIDMap.read_bytes() == bytes.fromhex("0000 0002")
        assert b"<0001> <5F20>" in a.ToUnicode.read_bytes()
        assert b"<0001> <0041>" in b.ToUnicode.read_bytes()
        written = tuple(
            replace(c, field=f.objgen, widgets=(f.objgen,))
            for c, f in zip(changes, (left, right), strict=True)
        )
    with p.open(data) as doc, doc._access() as access:
        access.verify_fields(written)


def test_existing_subset_names_in_direct_resources_are_reserved():
    objects = _objects()
    objects[3] = objects[3].replace(
        b"/Resources << >>",
        b"/Resources << /Font << /Other << /Type /Font /Subtype /Type1"
        b" /BaseFont /ABCD#45F+Unused >> >> >>",
    )
    objects[60] = objects[60].replace(b">>", b"/FontDescriptor << /FontName /XYZXYZ+Other >> >>")
    with p.open(build(objects, 1)) as doc, doc._access() as access:
        assert access.subset_tags() == {"ABCDEF", "XYZXYZ"}


def test_same_characters_in_a_later_session_cannot_reuse_an_occupied_tag():
    # Reordering the same two characters repeats the tag candidate. The
    # other widget still uses the first font and must keep its own name.
    font = _font()
    initial = p.EditSession(_pair())
    for ref in (TEXT, OTHER):
        initial.add(p.Fill(ref, "张三", font=font, subset=True))
    changed = _fill(initial.apply().data, font, "三张")
    with q.open(io.BytesIO(changed)) as doc:
        left, _, right = doc.Root.AcroForm.Fields
        assert str(left.V) == "三张" and str(right.V) == "张三"
        assert bytes(_body(left).BaseFont)[1:7] != bytes(_body(right).BaseFont)[1:7]
        assert b"<00010002> Tj" in left.AP.N.read_bytes()
        assert b"<00020001> Tj" in right.AP.N.read_bytes()


@pytest.mark.parametrize("length", [56, 57])
def test_allow_room_for_the_tag_in_the_postscript_name(length):
    with TTFont(io.BytesIO(_font())) as font:
        for record in font["name"].names:
            if record.nameID == 6:
                record.string = ("A" * length).encode(record.getEncoding())
        output = io.BytesIO()
        font.save(output)
    if length == 57:
        with pytest.raises(p.FillFailedError, match="too long"):
            _fill(_input(), output.getvalue())
    else:
        data = _fill(_input(), output.getvalue())
        with q.open(io.BytesIO(data)) as doc:
            name = bytes(_body(doc.Root.AcroForm.Fields[0]).BaseFont)
            assert re.fullmatch(rb"/[A-Z]{6}\+A{56}", name)


def test_subset_can_share_a_batch_with_a_different_full_program():
    a, b = _font(), _composite_font()
    session = p.EditSession(_pair()).add(p.Fill(TEXT, "三", font=a, subset=True))
    result = session.add(p.Fill(OTHER, "张", font=b)).apply()
    assert b in _programs(result.data) and a not in _programs(result.data)
    with q.open(io.BytesIO(result.data)) as doc:
        left, _, right = doc.Root.AcroForm.Fields
        assert str(_body(left).BaseFont).endswith("+Synthetic")
        assert str(_body(right).BaseFont) == "/Composite"


@pytest.mark.parametrize("fault", ["outline", "rights", "timestamp", "no-op"])
def test_reject_silent_changes_or_missing_reduction_before_writing(monkeypatch, fault):
    from fontTools import subset

    original = subset.Subsetter.subset

    def changed(self, font):
        if fault == "no-op":
            return
        original(self, font)
        if fault == "rights":
            font["OS/2"].fsType = 8
        elif fault == "timestamp":
            font["head"].modified += 1
        else:
            glyph = font["glyf"][font.getBestCmap()[ord("张")]]
            glyph.coordinates[0] = (10, 10)

    monkeypatch.setattr(subset.Subsetter, "subset", changed)
    with pytest.raises(p.FillFailedError, match="verify"):
        _fill(_input(), _font())


def test_subsetting_and_its_verification_use_the_session_deadline(clock, monkeypatch):
    from fontTools import subset

    now = [0.0]
    clock(lambda: now[0])
    original = subset.Subsetter.subset

    def slow(self, font):
        original(self, font)
        now[0] = 4.0

    monkeypatch.setattr(subset.Subsetter, "subset", slow)
    with pytest.raises(p.LimitExceededError) as error:
        _fill(_input(), _font(), limits=p.Limits(deadline_seconds=3))
    assert error.value.limit == "deadline_seconds"


@pytest.mark.parametrize("build_font", [_font, _composite_font])
def test_synthetic_font_bytes_do_not_depend_on_the_build_clock(monkeypatch, build_font):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1609459200")
    first = build_font()
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1704067200")
    assert build_font() == first
