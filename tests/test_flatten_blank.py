"""Absent artwork on synthetic forms. The page itself supplies the cyan background."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_forms import FIRST, _flat, _objects, _pixel, _shown
from test_flatten_tagged import tagged

PAPER = b"0 1 1 rg 0 0 140 60 re f"
BOX = b"/Subtype /Form /BBox [0 0 20 20] /Resources << >>"
NORMAL = b"/AP << /N 15 0 R >>"


def paper(extra=b""):
    """An empty text field beside a selected button and a link."""
    return {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R 6 0 R]"
        b" /DA (/Helv 12 Tf 0 g) /DR << /Font << /Helv 10 0 R >> >> >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 140 60] /Resources << >>"
        b" /Contents 4 0 R /Annots [5 0 R 9 0 R 6 0 R] >>",
        4: stream(PAPER),
        5: b"<< /Type /Annot /Subtype /Widget /F 4 /FT /Tx /Rect [10 10 70 40]"
        b" /T (optional) " + extra + b" >>",
        6: b"<< /Type /Annot /Subtype /Widget /F 4 /FT /Btn /Rect [80 10 100 30]"
        b" /T (mark) /V /Done /AS /Done /AP << /N << /Done 7 0 R /Off 8 0 R >> >> >>",
        7: stream(b"1 0 0 rg 0 0 20 20 re f", BOX),
        8: stream(b"0 0 1 rg 0 0 20 20 re f", BOX),
        9: b"<< /Subtype /Link /Rect [110 10 130 40] /Border [0 0 0] /Contents (end) >>",
        10: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }


@pytest.mark.parametrize(
    "extra",
    [
        b"",
        b"/V () /DV <>",
        b"/Ff 4096 /MK << >> /DA (/Helv 9 Tf 0 g) /Q 2 /MaxLen 40",
        b"/MK 20 0 R /P 3 0 R",
    ],
)
def test_empty_text_leaves_page_marks_and_selected_art_alone(extra):
    o = paper(extra)
    o[20] = b"<< >>"
    data = build(o, 1)
    result = _flat(data)
    assert result == _flat(data)
    before = _shown(data)
    assert before.getpixel((40, 35)) == (0, 255, 255)
    assert before.getpixel((90, 40)) == (255, 0, 0)
    with p.open(result) as doc:
        assert p.fields(doc) == p.widgets(doc, 0) == ()
        assert [a.contents for a in p.annotations(doc, 0)] == ["end"]
        page = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(page, 40, 25) == (0, 255, 255)
        assert _pixel(page, 90, 20) == (255, 0, 0)
        assert page.data == before.tobytes()
        assert not doc.warnings
    with q.open(io.BytesIO(result)) as pdf:
        page = pdf.pages[0]
        assert list(page.Resources.XObject.keys()) == ["/PdfactsW0"]
        assert page.Contents[1].read_bytes() == PAPER
        assert page.Contents[-1].read_bytes() == b"\nn Q\nq 1 0 0 1 80 10 cm /PdfactsW0 Do Q\n"


def group(ancestor=b"/V () /DV ()", factory=_objects):
    o = factory()
    o[1] = o[1].replace(b"/Fields [10", b"/Fields [17")
    o[17] = b"<< /T (top) /Kids [10 0 R] /FT /Tx " + ancestor + b" >>"
    o[10] = b"<< /Parent 17 0 R /T (part) /Kids [12 0 R 11 0 R] >>"
    for n in (11, 12):
        o[n] = o[n].replace(NORMAL, b"")
    return o


def test_all_widgets_of_inherited_empty_text_across_pages():
    data = build(group(), 1)
    result = _flat(data)
    with p.open(result) as doc, q.open(io.BytesIO(result)) as pdf:
        for i in range(2):
            assert p.widgets(doc, i) == ()
            pg = pdf.pages[i]
            assert set(pg.Resources.XObject.keys()) == {"/PdfactsW0", "/Inner"}
            assert sum(s.read_bytes().count(b" Do") for s in pg.Contents) == 1
            assert FIRST in [s.read_bytes() for s in pg.Contents]
        assert _pixel(doc.pages[0].render(pixel_format="rgb"), 35, 30) == (204, 204, 204)


@pytest.mark.parametrize(
    "extra",
    [
        b"/V (a)",
        b"/V ( )",
        b"/V <FEFF>",
        b"/V <FEFF001B0065>",
        b"/V null",
        b"/V 44 0 R",
        b"/DV (x)",
        b"/DV /Off",
        b"/DV null",
        b"/V (one) /V ()",
        b"/RV (text)",
        b"/DS (style)",
        b"/Ff 33554432",
        b"/Ff 8192",
        b"/Ff 1048576",
        b"/Ff 16777216 /MaxLen 8",
        b"/AS /Off",
        b"/AP null",
        b"/AP 44 0 R",
        b"/#41P null",
        b"/AP [7 0 R]",
        b"/AP << >>",
        b"/AP << /N null >>",
        b"/AP << /D 7 0 R >>",
        b"/AP << /N 44 0 R >>",
        b"/AP << /N << /On 7 0 R >> >>",
        b"/AP << /N (damaged) >>",
        b"/MK null",
        b"/MK 44 0 R",
        b"/MK << /BG [1 0 0] >>",
        b"/MK << /BC [0] >>",
        b"/MK << /CA (X) >>",
        b"/MK << /R 90 >>",
        b"/MK << /BC null >>",
        b"/BS << /W 1 >>",
        b"/Border [0 0 0]",
        b"/C [1 0 0]",
        b"/DA (0 g 0 0 2 2 re f)",
        b"/DA null",
        b"/TU (help)",
        b"/Contents (message)",
        b"/AA << >>",
        b"/A << /S /Hide >>",
        b"/OC 9 0 R",
        b"/StructParent 2",
    ],
)
def test_ambiguous_value_art_decoration_or_accessibility_fails(extra):
    with pytest.raises(p.FlattenFailedError):
        _flat(build(paper(extra), 1))


@pytest.mark.parametrize(
    "spec", [b"/V (paint)", b"/MK << /BG [1 0 0] >>", b"/MK << /BC [1 0 0] >>"]
)
def test_missing_ap_can_still_produce_ink(spec):
    data = build(paper(spec), 1)
    box = _shown(data).crop((10, 20, 70, 50))
    assert any(pixel != (0, 255, 255) for pixel in box.get_flattened_data())
    with pytest.raises(p.FlattenFailedError):
        _flat(data)


@pytest.mark.parametrize(
    "ancestor",
    [
        b"/V (x)",
        b"/DV (x)",
        b"/AA << >>",
        b"/A << >>",
        b"/Ff 33554432",
        b"/FT /Btn",
        b"/V null",
        b"/AP << /N 15 0 R >>",
    ],
)
def test_nearer_empty_declarations_do_not_hide_unsafe_ancestors(ancestor):
    o = group(ancestor)
    if ancestor.startswith(b"/FT "):
        o[17] = o[17].replace(b"/FT /Tx ", b"")
    o[10] = o[10].replace(b"/T ", b"/FT /Tx /V () /DV () /Ff 0 /T ")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize(
    "extra", [NORMAL, b"/MK << /BG [1] >>", b"/V (x)", b"/AA << >>", b"/AP null"]
)
def test_one_unproven_widget_blocks_the_entire_group(extra):
    o = group()
    o[12] = o[12][:-2] + extra + b" >>"
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_no_empty_substitute_for_tagged_widget_content():
    with pytest.raises(p.FlattenFailedError, match="no painting for a tagged text widget"):
        _flat(build(group(factory=tagged), 1))


@pytest.mark.parametrize("name", [b"(optional)", b"<EFBBBF6F7074696F6E616CFF>"])
def test_another_field_can_supply_text_by_name(name):
    # The second spelling ends in an invalid UTF-8 byte. PDFium drops it,
    # so both spellings alias the empty field when it generates an appearance.
    o = paper()
    o[1] = o[1].replace(b"5 0 R 6 0 R", b"6 0 R 5 0 R")
    o[6] = (
        b"<< /Subtype /Widget /F 4 /FT /Tx /Rect [80 10 100 30] /T "
        + name
        + b" /V (A) /AP << /N 7 0 R >> >>"
    )
    data = build(o, 1)
    assert len(_shown(data).crop((10, 20, 70, 50)).getcolors(1800)) > 1
    with pytest.raises(p.FlattenFailedError):
        _flat(data)


@pytest.mark.parametrize(
    "value", [b"", b"/V /Off", b"/V /Done", b"/DV /Done", b"/MK << /CA (8) >>", b"/BS << /W 0 >>"]
)
def test_off_without_off_stream_draws_an_outline(value):
    o = paper()
    o[6] = o[6].replace(b"/V /Done /AS /Done", value + b" /AS /Off").replace(b"/Off 8 0 R", b"")
    data = build(o, 1)
    with p.open(data) as doc:
        button = p.widgets(doc, 0)[1]
        assert button.appearance is None and button.state.raw == b"Off"
        assert [name.raw for name in button.states] == [b"Done"]
    image = _shown(data)
    assert image.getpixel((90, 40)) == (0, 255, 255)
    assert image.getpixel((80, 40)) != (0, 255, 255)
    with pytest.raises(p.FlattenFailedError):
        _flat(data)


def test_an_actual_off_stream_is_painted_even_when_text_is_empty():
    o = paper()
    o[6] = o[6].replace(b"/V /Done /AS /Done", b"/V /Off /AS /Off")
    data = build(o, 1)
    assert _shown(data).getpixel((90, 40)) == (0, 0, 255)
    with p.open(_flat(data)) as doc:
        assert _pixel(doc.pages[0].render(pixel_format="rgb"), 90, 20) == (0, 0, 255)


@pytest.mark.parametrize(
    "n,old,new",
    [
        (1, b"/Fields", b"/SigFlags 1 /Fields"),
        (1, b"/Fields", b"/XFA [] /Fields"),
        (1, b"/Fields", b"/NeedAppearances true /Fields"),
        (1, b"/Fields", b"/V (hidden) /Fields"),
        (1, b"/DR << /Font << /Helv 10 0 R >> >>", b"/DR null"),
        (1, b"/DR << /Font << /Helv 10 0 R >> >>", b"/DR 1"),
        (1, b"/Fields", b"/CO [] /Fields"),
        (1, b"/AcroForm", b"/AA << >> /AcroForm"),
        (3, b"/Contents", b"/AA << >> /Contents"),
        (5, b"/F 4", b"/F 6"),
        (5, b"/F 4", b"/F 0"),
        (5, b"/Type /Annot", b"/Type /Unknown"),
        (5, b"/FT /Tx", b"/FT /Ch /Opt [(option)]"),
        (5, b"/FT /Tx", b"/FT /Btn /AS /Off /V /Off"),
        (5, b"70 40", b"10 40"),
        (5, b"70 40", b"85 40"),
        (5, b"(optional)", b"(mark)"),
        (6, b"/AP << /N << /Done 7 0 R /Off 8 0 R >> >>", b""),
        (6, b"/Off 8 0 R", b"/Off null"),
        (6, b"/Done 7 0 R", b"/Done 44 0 R"),
    ],
)
def test_document_group_and_visibility_rules_still_apply(n, old, new):
    o = paper()
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_unreadable_normal_stream_is_not_empty():
    o = paper(b"/AP << /N 11 0 R >>")
    o[11] = stream(b"broken", BOX + b" /Filter /FlateDecode")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_indirect_null_appearance_is_distinct_from_an_omitted_key():
    o = paper(b"/AP 11 0 R")
    o[11] = b"null"
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_disabled_mask_with_blank_text_and_painted_button():
    o = paper()
    o[3] = o[3].replace(
        b"/Resources << >>", b"/Resources << /ExtGState << /G << /SMask /None >> >> >>"
    )
    o[4] = stream(b"/G gs " + PAPER)
    data = build(o, 1)
    with p.open(_flat(data)) as doc:
        page = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(page, 40, 25) == (0, 255, 255)
        assert _pixel(page, 90, 20) == (255, 0, 0)
        assert page.data == _shown(data).tobytes()


def test_verification_still_checks_the_blank_area(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def corrupt(*args):
        out = original(*args)
        assert PAPER in out.data
        return replace(out, data=out.data.replace(PAPER, PAPER.replace(b"0 1 1", b"1 1 1")))

    monkeypatch.setattr(QpdfDocument, "write_flattened", corrupt)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        _flat(build(paper(), 1))
