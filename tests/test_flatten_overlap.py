"""Overlaps of synthetic empty text widgets on preprinted page artwork (#370)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_blank import paper
from test_flatten_forms import _flat, _pixel, _shown
from test_flatten_tagged import tagged

ART = b"0 1 1 rg 0 0 200 120 re f 1 1 0 rg 60 40 25 40 re f 0 g 70 60 10 5 re f"
SECOND = b"65 50 135 100"


def pair(reverse=False):
    """Two blank rectangles cross a black stripe. Painted controls bracket them."""
    o = paper()
    o[1] = o[1].replace(b"/Fields [5 0 R 6 0 R]", b"/Fields [5 0 R 6 0 R 11 0 R 12 0 R]")
    order = [6, 5, 9, 11, 12]
    if reverse:
        order.reverse()
    refs = b" ".join(b"%d 0 R" % n for n in order)
    o[3] = o[3].replace(b"140 60", b"200 120").replace(b"5 0 R 9 0 R 6 0 R", refs)
    o[4] = stream(ART)
    o[5] = o[5].replace(b"10 10 70 40", b"20 35 90 85")
    o[6] = o[6].replace(b"80 10 100 30", b"155 60 175 80")
    o[9] = o[9].replace(b"110 10 130 40", b"0 0 15 15")
    o[11] = (
        b"<< /Type /Annot /Subtype /Widget /F 68 /FT /Tx /T (notes) /MK << >> "
        b"/V () /DV <> /Rect [" + SECOND + b"] >>"
    )
    o[12] = (
        b"<< /Subtype /Widget /F 4 /FT /Tx /T (stamp) /Rect [155 30 175 50] /AP << /N 8 0 R >> >>"
    )
    return o


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("same_box", [False, True])
def test_original_ink_and_painted_order_survive_blank_overlap(reverse, same_box):
    o = pair(reverse)
    if same_box:
        o[11] = o[11].replace(SECOND, b"20 35 90 85")
    data = build(o, 1)
    result = _flat(data)
    assert result == _flat(data)
    before = _shown(data)
    with p.open(result) as doc:
        assert not p.fields(doc) and not p.widgets(doc, 0)
        assert [a.contents for a in p.annotations(doc, 0)] == ["end"]
        page = doc.pages[0].render(pixel_format="rgb")
        assert page.data == before.tobytes()
        for x, y, colour in [
            (75, 62, (0, 0, 0)),
            (68, 55, (255, 255, 0)),
            (87, 58, (0, 255, 255)),
            (165, 70, (255, 0, 0)),
            (165, 40, (0, 0, 255)),
        ]:
            assert _pixel(page, x, y) == colour
        assert not doc.warnings
    with q.open(io.BytesIO(result)) as saved:
        pg = saved.pages[0]
        assert pg.Contents[1].read_bytes() == ART
        x = pg.Resources.XObject
        assert set(x.keys()) == {"/PdfactsW0", "/PdfactsW1"}
        red = b"1 0 0 rg 0 0 20 20 re f"
        blue = b"0 0 1 rg 0 0 20 20 re f"
        assert [x.PdfactsW0.read_bytes(), x.PdfactsW1.read_bytes()] == (
            [blue, red] if reverse else [red, blue]
        )
        ys = (30, 60) if reverse else (60, 30)
        commands = b"".join(
            b"q 1 0 0 1 155 %d cm /PdfactsW%d Do Q\n" % (y, i) for i, y in enumerate(ys)
        )
        assert pg.Contents[-1].read_bytes() == b"\nn Q\n" + commands


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "n,old,new",
    [
        (6, b"155 60 175 80", b"100 60 120 80"),
        (12, b"155 30 175 50", b"20 40 40 60"),
        (12, b"155 30 175 50", b"155 50 175 70"),
        (9, b"0 0 15 15", b"22 36 37 51"),
        (9, b"0 0 15 15", b"120 70 130 80"),
        (5, b"90 85", b"156 85"),
        (11, SECOND, b"65 45 156 100"),
    ],
)
def test_neither_a_retained_annotation_nor_a_painted_widget_can_overlap(reverse, n, old, new):
    o = pair(reverse)
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError, match="overlapping annotations"):
        _flat(build(o, 1))


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "n,old,new",
    [
        (5, b"/FT", b"/V (paint) /FT"),
        (11, b"/DV <>", b"/DV (fallback)"),
        (5, b"/FT", b"/AP null /FT"),
        (11, b"/MK << >>", b"/MK << /BG [1 0 0] >>"),
        (5, b"/FT", b"/Border [0 0 1] /FT"),
        (5, b"/FT", b"/TU (help) /FT"),
        (11, b"/FT", b"/AA << >> /FT"),
        (11, b"/F 68", b"/F 2"),
        (11, b"(notes)", b"(optional)"),
        (5, b"/FT /Tx", b"/FT /Btn /AS /Off /AP << /N << /Only 7 0 R >> >>"),
        (11, b"/FT", b"/AP << /N 8 0 R >> /FT"),
        (1, b"/Fields", b"/NeedAppearances true /Fields"),
        (1, b"/Fields", b"/SigFlags 1 /Fields"),
        (1, b"/AcroForm", b"/OpenAction << /S /Launch >> /AcroForm"),
    ],
)
def test_absence_alone_cannot_qualify_either_partner(reverse, n, old, new):
    o = pair(reverse)
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def siblings(ancestor=b""):
    o = pair()
    o[1] = o[1].replace(b"5 0 R 6 0 R 11 0 R", b"20 0 R 6 0 R")
    o[20] = b"<< /T (group) /FT /Tx /Kids [11 0 R 5 0 R] " + ancestor + b" >>"
    o[5] = o[5].replace(b"/FT /Tx", b"/Parent 20 0 R").replace(b"/T (optional)", b"")
    o[11] = o[11].replace(b"/FT /Tx /T (notes)", b"/Parent 20 0 R").replace(b"/V () /DV <>", b"")
    return o


def test_overlapping_siblings_still_require_the_entire_field_proof():
    with p.open(_flat(build(siblings(b"/DV ()"), 1))) as doc:
        assert _pixel(doc.pages[0].render(pixel_format="rgb"), 75, 62) == (0, 0, 0)
    for extra in (b"/V (x)", b"/DV (old)", b"/Ff 33554432", b"/MK << >>"):
        with pytest.raises(p.FlattenFailedError):
            _flat(build(siblings(extra), 1))
    o = siblings()
    o[20] = o[20].replace(b"/Kids [", b"/Kids [21 0 R ")
    o[21] = b"<< /Subtype /Widget /F 4 /Parent 20 0 R /Rect [20 10 30 20] /AP << /N 8 0 R >> >>"
    o[3] = o[3].replace(b"/Annots [", b"/Annots [21 0 R ")
    with pytest.raises(p.FlattenFailedError, match="mixed present and absent"):
        _flat(build(o, 1))


def test_tagged_pair_cannot_lose_structure():
    o = tagged()
    o[3] = o[3].replace(b"11 0 R", b"11 0 R 12 0 R")
    o[4] = o[4].replace(b"/Annots [12 0 R]", b"")
    o[12] = o[12].replace(b"/P 4 0 R", b"/P 3 0 R")
    o[24] = o[24].replace(b"/Pg 4 0 R", b"/Pg 3 0 R")
    for n in [11, 12]:
        o[n] = o[n].replace(b"/AP << /N 15 0 R >>", b"")
    with pytest.raises(p.FlattenFailedError, match="no painting for a tagged text widget"):
        _flat(build(o, 1))


def test_both_intersecting_widgets_consume_the_syntax_budget():
    o = pair()
    o[1] = o[1].replace(b"5 0 R 6 0 R 11 0 R 12 0 R", b"5 0 R 11 0 R")
    o[3] = o[3].replace(b"6 0 R 5 0 R 9 0 R 11 0 R 12 0 R", b"5 0 R 11 0 R")
    # One visit remains after the page operators. Both declarations are
    # still required, even though neither widget contributes a drawing.
    o[4] = stream(b"n " * 249_999)
    with pytest.raises(p.FlattenFailedError, match="excessive blank text declarations"):
        _flat(build(o, 1))


def test_overlapping_fields_do_not_bypass_verification_or_limits(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened
    data = build(pair(), 1)
    with pytest.raises(p.LimitExceededError):
        _flat(data, limits=p.Limits(max_bytes=len(data) - 1))

    def corrupt(*args):
        out = original(*args)
        assert ART in out.data
        return replace(out, data=out.data.replace(ART, ART.replace(b"0 g 70", b"1 g 70")))

    monkeypatch.setattr(QpdfDocument, "write_flattened", corrupt)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        _flat(data)
