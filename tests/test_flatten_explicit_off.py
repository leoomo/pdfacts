"""Synthetic button groups and tightly scoped page shading (#374)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_forms import _flat, _pixel, _shown
from test_flatten_tagged import MARKED, tagged

SHADE = b"BX /Glow sh EX"
ART = b"/Subtype /Form /BBox [0 0 20 20] /Resources << >>"
BLUE = b"0 0 1 rg 0 0 20 20 re f"
RED = b"1 0 0 rg 0 0 20 20 re f"


def buttons(*, different=True, repeats=True, section=SHADE):
    o = tagged(branching=True)
    o[10] = b"<< /FT /Btn /Ff 0 /V /Off /T (colour) /Kids [12 0 R 11 0 R] >>"
    for i, on in ((11, b"/Light#20blue"), (12, b"/Light#20red" if different else b"/Light#20blue")):
        extra = (b"/Ff 0" if i == 11 else b"/FT /Btn /Ff 0 /V /Off") if repeats else b""
        o[i] = o[i].replace(
            b"/AP << /N 15 0 R >>",
            b"/AS /Off /AP << /N << /Off %d 0 R %s 42 0 R >> >> %s" % (i + 29, on, extra),
        )
    o[40] = stream(BLUE, ART)
    o[41] = stream(RED, ART)
    o[42] = stream(b"0 g 0 0 20 20 re f", ART)
    o[5] = o[5].replace(b"/XObject", b"/Shading << /Glow 44 0 R >> /XObject")
    o[44] = (
        b"<< /ShadingType 2 /ColorSpace /DeviceRGB /Coords [0 0 120 0] /Extend [true true]"
        b" /Function << /FunctionType 2 /Domain [0 1] /C0 [0 1 0] /C1 [1 1 0] /N 1 >> >>"
    )
    o[6] = stream(MARKED + b" q " + section + b" Q")
    return o


@pytest.mark.parametrize(
    "different,repeats,section",
    [(True, False, b""), (False, True, b""), (False, False, SHADE), (True, True, SHADE)],
)
def test_exact_off_artwork_and_tagged_placement(different, repeats, section):
    data = build(buttons(different=different, repeats=repeats, section=section), 1)
    result = _flat(data)
    assert result == _flat(data)
    with p.open(result) as doc, q.open(io.BytesIO(result)) as saved:
        assert p.fields(doc) == ()
        for i, x, y, colour, commands in [
            (0, 35, 30, (0, 0, 255), BLUE),
            (1, 35, 50, (255, 0, 0), RED),
        ]:
            assert p.widgets(doc, i) == ()
            bitmap = doc.pages[i].render(pixel_format="rgb")
            assert _pixel(bitmap, x, y) == colour
            assert _shown(data, i).getpixel((x, bitmap.height - y - 1)) == colour
            page = saved.pages[i].obj
            assert page.Contents[1].read_bytes() == MARKED + b" q " + section + b" Q"
            assert page.Resources.XObject.PdfactsW1.read_bytes() == commands
            assert b"/PdfactsW1 Do" in page.Contents[-1].read_bytes()
            assert page.Resources.Shading.Glow.ShadingType == 2
            elem = saved.Root.StructTreeRoot.K.K[4 if i == 0 else 1]
            link = elem.K if i == 0 else elem.K[0]
            assert link.Type == q.Name.MCR and link.Pg.objgen == page.objgen
            assert link.MCID == 2 + i


@pytest.mark.parametrize(
    "n,old,new",
    [
        (10, b"/V /Off", b""),
        (10, b"/V /Off", b"/V /Other"),
        (10, b"/V /Off", b"/V (Off)"),
        (10, b"/Ff 0", b""),
        (11, b"/AS /Off", b""),
        (11, b"/AS /Off", b"/AS /Light#20blue"),
        (11, b"/Off 40 0 R", b""),
        (12, b"/Off 41 0 R", b"/Off 42 0 R"),
        (11, b"42 0 R", b"null"),
        (11, b"42 0 R", b"42 0 R /Third null"),
        (11, b"/Ff 0", b"/Ff false"),
        (11, b"/Ff 0", b"/Ff 0.0"),
        (11, b"/Ff 0", b"/Ff 1"),
        (11, b"/Ff 0", b"/Ff null"),
        (11, b"/Ff 0", b"/Ff 0 /Other << /Light#20blue 1 >>"),
        (11, b"Light#20blue", b"Light#09blue"),
        (12, b"/FT /Btn", b"/FT /Tx"),
        (12, b"/V /Off", b"/V (Off)"),
        (12, b"/V /Off", b"/V /Other"),
        (12, b"/V /Off", b"/DV /Off"),
        (12, b"/V /Off", b"/T (another)"),
        (11, b"/Parent 10 0 R", b""),
        (10, b"12 0 R 11 0 R", b"12 0 R"),
        (10, b"12 0 R 11 0 R", b"11 0 R 11 0 R"),
        (11, b"/Ff 0", b"/AA << >>"),
        (42, b"/Subtype /Form", b"/Subtype /Else"),
        (42, b"/Subtype /Form", b"/Subtype /Form /Filter /Bogus"),
        (41, b"/Subtype /Form", b"/Subtype /Form /Filter /Bogus"),
        (44, b"/ShadingType 2", b"/ShadingType 2.0"),
        (44, b"/Coords [0 0 120 0]", b"/Coords [0 0 120]"),
        (44, b"/ColorSpace /DeviceRGB", b"/ColorSpace /Missing"),
        (44, b"/FunctionType 2", b"/FunctionType 4"),
        (44, b"/N 1", b""),
        (44, b"/FunctionType 2", b"/FunctionType 3"),
        (44, b"[true true]", b"[1 1]"),
    ],
)
def test_unproven_declarations_or_artwork(n, old, new):
    o = buttons()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_non_button_repetition_still_fails_ownership_first():
    o = tagged()
    o[11] = o[11].replace(b"/Parent", b"/FT /Tx /Parent")
    o[31] = b"[null 22 0 R 22 0 R]"
    with pytest.raises(p.FlattenFailedError, match="inconsistent field widget ownership"):
        _flat(build(o, 1))


def test_mixed_group_cannot_select_an_on_state():
    o = buttons(repeats=False)
    o[10] = o[10].replace(b"/V /Off", b"/V /Light#20blue")
    o[11] = o[11].replace(b"/AS /Off", b"/AS /Light#20blue")
    with pytest.raises(p.FlattenFailedError, match="incompatible checkbox states"):
        _flat(build(o, 1))


def test_inherited_off_does_not_establish_explicit_group_state():
    o = buttons(repeats=False)
    o[1] = o[1].replace(b"[10 0 R]", b"[45 0 R]")
    o[45] = b"<< /T (root) /Kids [10 0 R] /V /Off >>"
    o[10] = o[10].replace(b"/V /Off", b"/Parent 45 0 R")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize(
    "section",
    [
        b"BX EX",
        b"EX",
        b"BX /Glow sh",
        b"BX BX /Glow sh EX EX",
        b"BX /Glow sh /Glow sh EX",
        b"1 BX /Glow sh EX",
        b"BX /Glow sh 1 EX",
        b"BX /Glow /Glow sh EX",
        b"BX (Glow) sh EX",
        b"BX /Missing sh EX",
        b"BX /Glow sh other EX",
        b"BX q /Glow sh Q EX",
        b"BT BX /Glow sh EX ET",
        b"BX /Glow sh EX EX",
    ],
)
def test_only_one_known_shading(section):
    with pytest.raises(p.FlattenFailedError):
        _flat(build(buttons(section=section), 1))


@pytest.mark.parametrize("bad", [b"null", b"1", b"<< >>", b"<< /ShadingType 2 >>"])
def test_missing_or_malformed_shading(bad):
    o = buttons()
    o[44] = bad
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_compatibility_section_in_appearance_is_not_page_content():
    o = buttons()
    o[40] = stream(SHADE, ART.replace(b"<< >>", b"<< /Shading << /Glow 44 0 R >> >>"))
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_altered_saved_shading_rejected(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def changed(*args):
        out = original(*args)
        assert b"120 0 ]" in out.data
        return replace(out, data=out.data.replace(b"120 0 ]", b"110 0 ]"))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        _flat(build(buttons(), 1))
