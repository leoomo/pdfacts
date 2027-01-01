"""Synthetic page text from AFM metrics and constructed TrueType outlines (#704)."""

import io
import sys

import pikepdf
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_fill_fonts import _font


def _page(*, rotation=0, contents=b""):
    # Two pages share the inherited fonts. The first font name is already in use.
    split = isinstance(contents, tuple)
    refs = b"[5 0 R 8 0 R]" if split else b"5 0 R"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] /MediaBox [0 0 600 800]"
            b" /Resources << /Font 6 0 R >> >>",
            3: b"<< /Type /Page /Parent 2 0 R /Rotate %d /Contents %s >>" % (rotation, refs),
            4: b"<< /Type /Page /Parent 2 0 R >>",
            5: stream(contents[0] if split else contents),
            **({8: stream(contents[1])} if split else {}),
            6: b"<< /PdfactsF1 7 0 R >>",
            7: b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
        },
        1,
    )


def _text(value="AB", *, font="Helvetica", size=12, x=100, y=700, **kwargs):
    return p.PlaceText(0, p.Point(x, y), value, font=font, size=size, **kwargs)


def _apply(*operations, data=None):
    session = p.EditSession(_page() if data is None else data)
    for op in operations:
        session.add(op)
    return session.apply().data


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_helvetica(rotation):
    data = _apply(_text(), data=_page(rotation=rotation))
    with p.open(data) as doc:
        a, b = p.glyphs(doc, 0, rules=p.TextRules.V2)
        assert a.text + b.text == "AB"
        assert a.origin == p.Point(100, 700)
        # Adobe Helvetica AFM: WX of A is 667.
        assert b.origin.x == pytest.approx(100 + 667 * 12 / 1000, abs=0.01)
        assert b.origin.y == 700
        assert [g.text for g in p.glyphs(doc, 0, rules=p.TextRules.V1)] == ["A", "B"]


def test_inherited_collision_and_mixed_order():
    original = b"BT /PdfactsF1 10 Tf 20 500 Td (Old) Tj ET"
    mark = p.PlaceMark(0, p.Rect(10, 10, 30, 30), p.MarkKind.CROSS)
    data = _apply(_text(), mark, _text("pdfacts 1.1", y=660), data=_page(contents=original))
    with p.open(data) as doc:
        assert "".join(g.text for g in p.glyphs(doc, 0, rules=p.TextRules.V2)) == "OldABpdfacts 1.1"
        assert len(p.paths(doc, 0)) == 1
    with pikepdf.open(io.BytesIO(data), inherit_page_attributes=False) as pdf:
        a, b = pdf.pages
        assert set(b.Parent.Resources.Font.keys()) == {"/PdfactsF1"}
        assert a.Resources.Font.PdfactsF1.BaseFont == pikepdf.Name.Courier
        assert a.Resources.Font.PdfactsF2.BaseFont == pikepdf.Name.Helvetica
        suffix = a.Contents[-1].read_bytes()
        assert suffix.index(b" Tj") < suffix.index(b" S ") < suffix.rindex(b" Tj")


@pytest.mark.parametrize("subset", [False, True])
def test_chinese(subset):
    font = _font()
    data = _apply(_text("张三", font=font, subset=subset))
    with p.open(data) as doc:
        a, b = p.glyphs(doc, 0, rules=p.TextRules.V2)
        assert (a.text, b.text) == ("张", "三")
        # The constructed horizontal metrics give each ideograph 1000 units per em.
        assert (a.origin, b.origin) == (p.Point(100, 700), p.Point(112, 700))
        assert "".join(g.text for g in p.glyphs(doc, 0, rules=p.TextRules.V1)) == "张三"
    with pikepdf.open(io.BytesIO(data)) as pdf:
        body = pdf.pages[0].Resources.Font.PdfactsF2
        program = body.DescendantFonts[0].FontDescriptor.FontFile2.read_bytes()
        assert (program != font) == subset
        cmap = body.ToUnicode.read_bytes().upper()
        assert b"5F20" in cmap and b"4E09" in cmap


@pytest.mark.parametrize("text", ["", "a\n", "\r", "a" * 4097])
def test_line(text):
    with pytest.raises(ValueError):
        _text(text)


@pytest.mark.parametrize("size", [0, 0.99, 1001, float("nan"), float("inf")])
def test_size(size):
    with pytest.raises(ValueError):
        _text(size=size)


def test_constructor():
    with pytest.raises(ValueError):
        _text(colour=p.DeviceColour(()))
    with pytest.raises(TypeError):
        _text(subset=True)
    with pytest.raises(TypeError):
        _text(size=True)
    assert "private" not in repr(_text(font=b"private"))


@pytest.mark.parametrize("kwargs", [dict(x=-1), dict(x=587), dict(y=2), dict(y=792)])
def test_visible_area(kwargs):
    # Helvetica AFM Ascender 718, Descender -207, WX of both A and B 667.
    with pytest.raises(p.OverlayFailedError, match="visible"):
        _apply(_text(**kwargs))


def test_exact_metrics():
    _apply(_text(x=600 - 2 * 667 * 0.012, y=800 - 718 * 0.012), _text(y=207 * 0.012))


def test_unsupported():
    for value, font in [
        ("张", "Helvetica"),
        ("A", "Symbol"),
        ("A", "Missing"),
        ("😀", _font()),
        ("张", _font(missing=True)),
    ]:
        with pytest.raises(p.OverlayFailedError):
            _apply(_text(value, font=font))


def test_no_fonttools(monkeypatch):
    op = _text("张", font=_font())
    monkeypatch.setitem(sys.modules, "fontTools.ttLib", None)
    _apply(_text())
    with pytest.raises(p.OverlayFailedError):
        _apply(op)


def test_mixed_session():
    with pytest.raises(p.OverlayFailedError):
        _apply(_text(), p.Rewrite())


def test_conflicting_subsets():
    font = _font()
    with pytest.raises(p.OverlayFailedError, match="conflicting"):
        _apply(_text("张", font=font), _text("三", font=font, subset=True))


@pytest.mark.parametrize("rules", [p.TextRules.V1, p.TextRules.V2])
def test_original_text_cannot_stand_in_for_missing_new_glyphs(monkeypatch, rules):
    from pdfacts.overlay import text

    original = b"BT /PdfactsF1 10 Tf 20 500 Td (AB) Tj ET"
    target = rules

    def missing(document, index, *, rules):
        result = p.glyphs(document, index, rules=rules)
        return result[:2] if rules == target else result

    monkeypatch.setattr(text, "glyphs", missing)
    with pytest.raises(p.OverlayFailedError, match=rules.name):
        _apply(_text(), data=_page(contents=original))


@pytest.mark.parametrize("subset", [False, True])
def test_one_batch_two_pages(subset):
    font = _font()
    a = _text("张", font=font, subset=subset)
    b = p.PlaceText(1, p.Point(100, 700), "三", font=font, size=12, subset=subset)
    data = _apply(a, b, _text("A", font=font, subset=subset, y=650))
    with pikepdf.open(io.BytesIO(data)) as pdf:
        first, second = pdf.pages
        body = first.Resources.Font.PdfactsF2
        assert body.objgen == second.Resources.Font.PdfactsF2.objgen
        mapping = body.ToUnicode.read_bytes().upper()
        assert b"<0001> <0041>" in mapping
        assert b"<0002> <4E09>" in mapping
        assert b"<0003> <5F20>" in mapping


def test_bad_unicode_map(monkeypatch):
    from pdfacts.backends import qpdf

    make = qpdf._unicode_map
    monkeypatch.setattr(qpdf, "_unicode_map", lambda font: make(font).replace(b"5F20", b"0042"))
    with pytest.raises(p.OverlayFailedError):
        _apply(_text("张三", font=_font()))


def test_wrong_origin(monkeypatch):
    from dataclasses import replace

    from pdfacts.overlay import text

    def shift(document, index, *, rules):
        result = p.glyphs(document, index, rules=rules)
        if rules == p.TextRules.V2 and result:
            return (replace(result[0], origin=p.Point(100.02, 700)), *result[1:])
        return result

    monkeypatch.setattr(text, "glyphs", shift)
    with pytest.raises(p.OverlayFailedError, match="origins"):
        _apply(_text())


def test_height_and_width_of_embedded_font():
    font = _font()
    _apply(_text("张三", font=font, x=576, y=2.4))
    for x, y in [(576.1, 700), (100, 2.3), (100, 790.5)]:
        with pytest.raises(p.OverlayFailedError, match="visible"):
            _apply(_text("张三", font=font, x=x, y=y))


def test_winansi_colour_and_face():
    data = _apply(_text("Müller", font="Times-Roman", colour=p.DeviceColour((1.0, 0.0, 0.0))))
    with p.open(data) as doc:
        chars = p.glyphs(doc, 0, rules=p.TextRules.V2)
        assert "".join(g.text for g in chars) == "Müller"
        assert all(g.fill_colour == p.DisplayColour(255, 0, 0, 255) for g in chars)
        assert all(g.font_name.raw == b"Times-Roman" for g in chars)


@pytest.mark.parametrize("fault", ["paint", "face", "order"])
def test_verify_the_original_text_plan(monkeypatch, fault):
    from dataclasses import replace

    from pdfacts.backends.qpdf import QpdfDocument

    write = QpdfDocument.write_pages

    def changed(self, additions):
        text, mark = additions[0]
        if fault == "paint":
            wrong = replace(text, operators=text.operators.replace(b"0 g", b"1 g"))
        elif fault == "face":
            wrong = replace(text, font="Helvetica-Bold")
        else:
            return write(self, {0: (mark, text)})
        assert wrong != text
        return write(self, {0: (wrong, mark)})

    monkeypatch.setattr(QpdfDocument, "write_pages", changed)
    with pytest.raises(p.OverlayFailedError):
        _apply(_text(), p.PlaceMark(0, p.Rect(10, 10, 30, 30), p.MarkKind.CHECK))


@pytest.mark.parametrize(
    "contents",
    [
        b"0 0 5 5 re W",
        b"0 0 5 5 re W*",
        b"q 0 0 5 5 re W Q",
        b"BX 0 0 5 5 re W EX",
        (b"q 0 0 5 5 re W", b"Q"),
    ],
)
def test_unfinished_clip(contents):
    with pytest.raises(p.OverlayFailedError, match="clip"):
        _apply(_text(), data=_page(contents=contents))


@pytest.mark.parametrize("clip", [b"W", b"W*"])
def test_completed_clip(clip):
    data = _apply(_text(), data=_page(contents=(b"0 0 5 5 re " + clip, b"n")))
    with p.open(data) as doc:
        bitmap = doc.pages[0].render(region=p.Rect(100, 695, 120, 715))
        assert any(value < 255 for value in bitmap.data)


@pytest.mark.parametrize(
    "old,new",
    [
        (b"0 g", b"0 g 3 Tr"),
        (b"0 g", b"0 g 7 Tr"),
        (b"0 g", b"1 g"),
        (b"12 Tf", b"20 Tf"),
        (b"0 Tc", b"1 Tc"),
        (b"ET Q\n", b"ET Q\nq Q\n"),
        (b"/PdfactsF2", b"/PdfactsF1"),
    ],
)
def test_shared_serializer(monkeypatch, old, new):
    from pdfacts.backends import qpdf

    serialize = qpdf._page_commands

    def changed(*args):
        data = serialize(*args)
        assert old in data
        return data.replace(old, new)

    monkeypatch.setattr(qpdf, "_page_commands", changed)
    with pytest.raises(p.OverlayFailedError, match="ordered overlay plan"):
        _apply(_text("A"))


def test_each_run_resets_state_and_keeps_requested_white():
    data = _apply(_text("A", colour=p.DeviceColour((1.0,))), _text("B", y=660))
    with pikepdf.open(io.BytesIO(data)) as pdf:
        suffix = pdf.pages[0].Contents[-1].read_bytes()
        assert suffix.count(b"0 Tc 0 Tw 100 Tz 0 TL 0 Ts 0 Tr") == 2
        assert b"1 g" in suffix


def test_standard_ink_at_top():
    # Adobe Helvetica AFM. Ascender 718, Eacute top 929, A and B top 718.
    with pytest.raises(p.OverlayFailedError, match="visible"):
        _apply(_text("É", size=100, y=728))
    _apply(_text("AB", size=100, y=728))


@pytest.mark.parametrize("subset", [False, True])
def test_outline_above_false_ascent(subset):
    from fontTools.ttLib import TTFont

    out = io.BytesIO()
    with TTFont(io.BytesIO(_font())) as font:
        font["hhea"].ascent = 1
        font.save(out)
    # The constructed rectangle rises 800 units even with a false ascent.
    with pytest.raises(p.OverlayFailedError, match="visible"):
        _apply(_text("张", font=out.getvalue(), subset=subset, size=100, y=799))


@pytest.mark.parametrize("x", [14, 558])
def test_italic_overhang(x):
    # Times-Italic AFM f advances 278, but ink runs from -147 to 424.
    with pytest.raises(p.OverlayFailedError, match="visible"):
        _apply(_text("f", font="Times-Italic", size=100, x=x))


def test_space_has_advance_without_ink():
    for font in ("Helvetica", _font()):
        _apply(_text("A A", font=font))


def test_device_cmyk_kept():
    data = _apply(_text("A", colour=p.DeviceColour((0.0, 1.0, 0.0, 0.0))))
    with pikepdf.open(io.BytesIO(data)) as pdf:
        assert b"0 1 0 0 k " in pdf.pages[0].Contents[-1].read_bytes()


@pytest.mark.parametrize(
    "change",
    [
        dict(size=20),
        dict(render_mode=4),
        dict(fill_alpha=0.5),
        dict(fill_colour=p.DisplayColour(255, 255, 255, 255)),
        dict(fill_colour=p.DisplayColour(0, 0, 0, 0)),
    ],
)
def test_mismatched_glyph_paint(monkeypatch, change):
    from dataclasses import replace

    from pdfacts.overlay import text

    def changed(document, index, *, rules):
        result = p.glyphs(document, index, rules=rules)
        if rules == p.TextRules.V2 and result:
            return (replace(result[0], **change),)
        return result

    monkeypatch.setattr(text, "glyphs", changed)
    with pytest.raises(p.OverlayFailedError):
        _apply(_text("A"))


def test_missing_box_is_not_an_empty_space(monkeypatch):
    from pdfacts.overlay.text import WIN_ANSI_BOXES

    boxes = list(WIN_ANSI_BOXES["Helvetica"])
    boxes[32] = None
    monkeypatch.setitem(WIN_ANSI_BOXES, "Helvetica", tuple(boxes))
    with pytest.raises(p.OverlayFailedError, match="glyph bounds"):
        _apply(_text("A B"))


def test_faulty_line_plan(monkeypatch):
    from dataclasses import replace

    from pdfacts.overlay import text

    plan = text._plan

    def altered(*args):
        line = plan(*args)
        run = replace(line.run, operators=line.run.operators.replace(b"0 g", b"0 g 1 g 0 g"))
        return replace(line, run=run)

    monkeypatch.setattr(text, "_plan", altered)
    with pytest.raises(p.OverlayFailedError):
        _apply(_text("A"))


def _bearing_font(bearing):
    from fontTools.ttLib import TTFont

    out = io.BytesIO()
    with TTFont(io.BytesIO(_font())) as font:
        font["head"].flags &= ~2
        font["hmtx"]["first"] = (1000, bearing)
        font["hhea"].recalc(font)
        font.save(out)
    with TTFont(io.BytesIO(out.getvalue())) as saved:
        assert not saved["head"].flags & 2
        assert saved["hmtx"]["first"] == (1000, bearing)
    return out.getvalue()


@pytest.mark.parametrize("subset", [False, True])
@pytest.mark.parametrize("bearing,edge", [(-100, 0), (900, 500)])
def test_glyph_origin_at_edge(subset, bearing, edge):
    # The 200-unit rectangle spans [-10,10] or [590,610] after placement.
    font = _bearing_font(bearing)
    with pytest.raises(p.OverlayFailedError, match="visible"):
        _apply(_text("张", font=font, subset=subset, x=edge, y=200, size=100))


@pytest.mark.parametrize("subset", [False, True])
@pytest.mark.parametrize("bearing", [-100, 900])
def test_glyph_origin_inside(subset, bearing):
    data = _apply(_text("张", font=_bearing_font(bearing), subset=subset, x=100, y=200, size=100))
    x = 100 + bearing // 10
    with p.open(data) as doc:
        bitmap = doc.pages[0].render(region=p.Rect(x + 1, 201, x + 19, 279))
        assert all(
            bitmap.data[row * bitmap.row_length : row * bitmap.row_length + bitmap.width]
            == bytes(bitmap.width)
            for row in range(bitmap.height)
        )


@pytest.mark.parametrize("subset", [False, True])
def test_inherited_component_metrics_only_block_placement(subset):
    from fontTools.ttLib import TTFont

    from test_fill_font_subsets import _composite_font, _fill, _input

    out = io.BytesIO()
    with TTFont(io.BytesIO(_composite_font())) as font:
        # USE_MY_METRICS on the translated accent.
        font["glyf"]["word"].components[1].flags |= 0x0200
        font.save(out)
    program = out.getvalue()
    _fill(_input(), program, subset=subset)
    _apply(_text("张", font=_composite_font(), subset=subset))
    with pytest.raises(p.OverlayFailedError, match="origin"):
        _apply(_text("张", font=program, subset=subset))


def test_faulty_mirrored_line_plan(monkeypatch):
    from dataclasses import replace

    from pdfacts.overlay import text

    plan = text._plan

    def mirrored(*args):
        line = plan(*args)
        operators = line.run.operators.replace(b"1 0 0 1", b"-1 0 0 1")
        assert operators != line.run.operators
        return replace(line, run=replace(line.run, operators=operators))

    monkeypatch.setattr(text, "_plan", mirrored)
    with pytest.raises(p.OverlayFailedError, match="ordered overlay plan"):
        _apply(_text("A", x=0, y=700, size=100))


@pytest.mark.parametrize("subset", [False, True])
def test_empty_composite_space_with_borrowed_metrics(subset):
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont

    from test_fill_font_subsets import _fill, _input

    out = io.BytesIO()
    with TTFont(io.BytesIO(_font())) as font:
        glyf = font["glyf"]
        glyf["digit"] = TTGlyphPen(None).glyph()
        pen = TTGlyphPen(glyf)
        pen.addComponent("digit", (1, 0, 0, 1, 0, 0))
        glyf["space"] = pen.glyph()
        # Both advances are 500. The empty composite still borrows its metrics.
        glyf["space"].components[0].flags |= 0x0200
        font.save(out)
    program = out.getvalue()
    _fill(_input(), program, value="A A", subset=subset)
    _apply(_text("A A", font=_font(), size=100, subset=subset))
    with pytest.raises(p.OverlayFailedError, match="unproved TrueType glyph origin"):
        _apply(_text("A A", font=program, size=100, subset=subset))


@pytest.mark.parametrize("fault", ["input", "output", "short", "copy"])
def test_text_batch_association(monkeypatch, fault):
    from dataclasses import replace

    from pdfacts import overlay

    plan = overlay.plan_lines

    def changed(doc, items, deadline):
        if fault == "input":
            return plan(doc, items[::-1], deadline)
        if fault == "copy":
            return plan(doc, tuple(replace(item) for item in items), deadline)
        result = plan(doc, items, deadline)
        return result[::-1] if fault == "output" else result[:-1]

    monkeypatch.setattr(overlay, "plan_lines", changed)
    with pytest.raises(p.OverlayFailedError, match="binding order"):
        _apply(_text("A"), replace(_text("B"), page_index=1))


def test_font_binding_uses_face_keys(monkeypatch):
    from pdfacts.backends import qpdf

    allocate = qpdf._page_fonts

    def reversed_entries(*args):
        resources, names = allocate(*args)
        return resources, dict(reversed(names.items()))

    monkeypatch.setattr(qpdf, "_page_fonts", reversed_entries)
    _apply(_text("A"), _text("B", font="Courier", y=600))


@pytest.mark.parametrize(
    "helper",
    ["programs_for_text", "_page_faces", "_font_bodies", "_verify_page_fonts", "checked_bindings"],
)
def test_mapping_order_is_not_text_order(monkeypatch, helper):
    from pdfacts import overlay
    from pdfacts.backends import qpdf
    from pdfacts.overlay import text

    module = {"programs_for_text": text, "checked_bindings": overlay}.get(helper, qpdf)
    original = getattr(module, helper)
    reversed_batch = False

    def backwards(*args, **kwargs):
        nonlocal reversed_batch
        result = original(*args, **kwargs)
        reversed_batch |= len(result) > 1
        return dict(reversed(result.items()))

    monkeypatch.setattr(module, helper, backwards)
    data = _apply(_text("张", font=_font()), _text("三", font=_font(width=900), y=600))
    assert reversed_batch
    with p.open(data) as doc:
        assert [g.text for g in p.glyphs(doc, 0, rules=p.TextRules.V2)] == ["张", "三"]
