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
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] /MediaBox [0 0 600 800]"
            b" /Resources << /Font 6 0 R >> >>",
            3: b"<< /Type /Page /Parent 2 0 R /Rotate %d /Contents 5 0 R >>" % rotation,
            4: b"<< /Type /Page /Parent 2 0 R >>",
            5: stream(contents),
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
