"""Constructed page groups and isolated ICC path artwork (#378)."""

import io
import struct
import zlib
from dataclasses import replace

import pikepdf as q
import pytest
from PIL import ImageCms

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_forms import FIRST, _flat, _objects, _pixel, _shown
from test_flatten_tagged import MARKED, tagged

GROUP = b"<< /Type /Group /S /Transparency /CS 42 0 R >>"
STATE = (
    b"<< /Type /ExtGState /ca 1 /CA 1.0 /OP false /op false /OPM 1"
    b" /BM /Normal /AIS false /SMask /None /SA true >>"
)
ART = b"/Type /XObject /Subtype /Form /BBox [0 0 20 20] /Resources 45 0 R"
DRAW = b"/Ink cs 0 0 1 scn /Paint gs 0 0 20 20 re f q /Ink CS 1 0 0 SCN 4 w 2 2 16 16 re S Q"
EMPTY = b"10 TL q /Span BMC EMC Q"


def rgb():
    # Build a real sRGB profile and fix its creation date.
    data = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    return data[:4] + b"TEST" + data[8:24] + struct.pack(">6H", 2020, 1, 1, 0, 0, 0) + data[36:]


def grouped(*, factory=tagged, drawing=DRAW, nested=None):
    o = factory()
    o[3] = o[3].replace(b"/Parent", b"/Group 41 0 R /Parent")
    o[11] = o[11].replace(b"/N 15", b"/N 40")
    o[40] = stream(drawing, ART)
    o[41] = GROUP
    o[42] = b"[/ICCBased 43 0 R]"
    o[43] = stream(rgb(), b"/N 3")
    o[44] = STATE
    o[45] = b"<< /ColorSpace << /Ink 42 0 R >> /ExtGState << /Paint 44 0 R >> >>"
    if nested is not None:
        o[5] = o[5].replace(b"/Inner", b"/Empty 46 0 R /Inner")
        o[46] = stream(nested, b"/Subtype /Form /BBox [0 0 5 5] /Resources << >> /Group 47 0 R")
        o[47] = GROUP.replace(b"/Type", b"/I false /K false /Type")
        o[3] = o[3].replace(b"6 0 R 7", b"6 0 R 48 0 R 7")
        o[48] = stream(b"q /Empty Do Q")
    return o


@pytest.mark.parametrize("factory", [tagged, _objects])
@pytest.mark.parametrize("nested", [None, EMPTY])
def test_icc_art_over_existing_content(factory, nested):
    data = build(grouped(factory=factory, nested=nested), 1)
    result = _flat(data)
    assert result == _flat(data)
    shown = _shown(data)
    with p.open(result) as doc, q.open(io.BytesIO(result)) as saved:
        assert not doc.warnings and not p.fields(doc) and not p.widgets(doc, 0)
        bitmap = doc.pages[0].render(pixel_format="rgb")
        for x, y, colour in [
            (35, 30, (0, 0, 255)),
            (22, 30, (255, 0, 0)),
            (80, 40, (204, 204, 204)),
        ]:
            assert _pixel(bitmap, x, y) == colour
            assert shown.getpixel((x, 89 - y)) == colour
        page = saved.pages[0].obj
        assert page.Group.S == q.Name.Transparency
        profile = page.Group.CS[1]
        assert profile.read_bytes() == rgb()
        art = page.Resources.XObject.PdfactsW1
        assert art.Resources.ColorSpace.Ink[1].objgen == profile.objgen
        assert art.read_bytes() == DRAW
        assert page.Contents[1].read_bytes() == (MARKED if factory is tagged else FIRST)
        assert b"/PdfactsW1 Do" in page.Contents[-1].read_bytes()
        if nested:
            other = page.Resources.XObject.Empty
            assert other.Group.CS[1].objgen == profile.objgen and other.read_bytes() == EMPTY
        if factory is tagged:
            assert saved.Root.StructTreeRoot.K.K[4].K.MCID == 2


@pytest.mark.parametrize(
    "num,old,new",
    [
        (3, b"/Group 41 0 R", b"/Group null"),
        (41, b"/Transparency", b"/Other"),
        (41, b"/S /Transparency", b""),
        (41, b"/Type /Group", b"/I true"),
        (41, b"/Type /Group", b"/K true"),
        (41, b"/Type /Group", b"/K null"),
        (41, b"/Type /Group", b"/I 0"),
        (41, b"/Type /Group", b"/Extra 0"),
        (41, b"42 0 R", b"/DeviceRGB"),
        (42, b"/ICCBased", b"/CalRGB"),
        (42, b"43 0 R", b"99 0 R"),
        (43, b"/N 3", b"/N 4"),
        (43, b"/N 3", b"/N 3.0"),
        (43, b"/N 3", b"/N 3 /Alternate /DeviceRGB"),
        (43, b"acsp", b"abcd"),
        (43, b"RGB ", b"CMYK"),
        (43, b"mntr", b"link"),
        (44, b"/BM /Normal", b"/BM /Multiply"),
        (44, b"/BM /Normal", b"/BM [/Normal]"),
        (44, b"/ca 1", b"/ca 0.9"),
        (44, b"/CA 1.0", b"/CA 0"),
        (44, b"/CA 1.0", b"/CA true"),
        (44, b"/OP false", b"/OP true"),
        (44, b"/op false", b"/op true"),
        (44, b"/OP false /op false /OPM 1", b"/OP true /op true /OPM 0"),
        (44, b"/OPM 1", b"/OPM 2"),
        (44, b"/SA true", b"/TR /Identity"),
        (44, b"/SMask /None", b"/SMask << >>"),
        (44, b"/AIS false", b"/AIS true"),
        (44, b"/AIS false", b"/AIS null"),
        (44, b"/AIS false", b"/BMother /Normal"),
        (45, b"/Ink 42 0 R", b"/Ink 49 0 R"),
        (45, b"/Ink 42 0 R", b"/Ink /DeviceRGB"),
        (45, b"/Paint 44 0 R", b"/Paint null"),
        (45, b"/Ink", b"/DefaultRGB"),
        (40, b"/Type /XObject", b"/Group 41 0 R"),
        (40, b"/Type /XObject", b"/Group null"),
        (11, b"/F 4", b"/F 4 /AA << >>"),
    ],
)
def test_unverified_groups_profiles_bindings_and_effects(num, old, new):
    o = grouped()
    o[49] = b"[/ICCBased 50 0 R]"
    o[50] = o[43]
    assert old in o[num]
    o[num] = o[num].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize(
    "drawing",
    [
        b"0 0 1 rg 0 0 20 20 re f",
        b"0 0 20 20 re S",
        b"/Ink cs 0 0 20 20 re f",
        b"/Ink CS 0 0 1 SCN 0 0 20 20 re f",
        b"/Ink cs 1 scn 0 0 20 20 re f",
        b"/Ink cs 1 0 3 scn 0 0 20 20 re f",
        b"/Ink cs 1 0 0 scn 0 0 20 20 re B",
        b"q /Ink cs 0 0 1 scn Q 0 0 20 20 re f",
        b"/Ink cs 1 0 0 scn /Ink cs 0 0 20 20 re f",
        b"/DeviceRGB cs 0 0 1 scn 0 0 20 20 re f",
        b"/Ink cs 0 0 1 scn 0 g 0 0 20 20 re f",
        DRAW + b" /Missing gs",
        DRAW + b" /Missing Do",
        DRAW + b" /Ink sh",
        DRAW + b" BT ET",
    ],
)
def test_paint_requires_known_local_colour_in_the_current_scope(drawing):
    with pytest.raises(p.FlattenFailedError):
        _flat(build(grouped(drawing=drawing), 1))


@pytest.mark.parametrize(
    "extra",
    [
        b"0 0 2 2 re f",
        b"1 g",
        b"/Paint gs",
        b"/Empty Do",
        b"/Span << /MCID 1 >> BDC EMC",
        b"q",
        b"Q",
        b"0 0 m",
        b"BT ET",
    ],
)
def test_grouped_page_form_must_have_no_other_operations(extra):
    with pytest.raises(p.FlattenFailedError):
        _flat(build(grouped(nested=EMPTY + b" " + extra), 1))


@pytest.mark.parametrize(
    "n,old,new",
    [
        (46, b"/Resources << >>", b"/Resources 45 0 R"),
        (46, b"/Group 47 0 R", b"/Group null"),
        (47, b"/I false", b"/I true"),
        (47, b"/K false", b"/K null"),
        (47, b"42 0 R", b"49 0 R"),
        (11, b"/N 40", b"/N 46"),
        (4, b"/Contents 6 0 R", b"/Contents [6 0 R 48 0 R]"),
        (13, b"/P 3 0 R", b"/P 3 0 R /AP << /N 46 0 R >>"),
    ],
)
def test_empty_group_permission_is_local(n, old, new):
    o = grouped(nested=EMPTY)
    o[49] = b"[/ICCBased 50 0 R]"
    o[50] = o[43]
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize("first", [True, False])
def test_shared_appearance_is_rechecked_against_each_group(first):
    o = grouped()
    o[4] = o[4].replace(b"/Parent", b"/Group 48 0 R /Parent")
    o[12] = o[12].replace(b"/N 15", b"/N 40")
    o[48] = GROUP
    assert _flat(build(o, 1))
    o[49] = b"[/ICCBased 50 0 R]"
    o[50] = o[43]
    o[41 if first else 48] = GROUP.replace(b"42 0 R", b"49 0 R")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/Transparency", b"/TransparencZ"),
        (b"acsp", b"acsz"),
        (b"TEST", b"NEXT"),
        (b"/Ink cs", b"/Bad cs"),
        (b"/BM /Normal", b"/BM /Screen"),
        (b"/Span BMC", b"/Test BMC"),
    ],
)
def test_saved_group_profile_and_resources_are_verified(monkeypatch, old, new):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def changed(*args):
        out = original(*args)
        assert old in out.data
        return replace(out, data=out.data.replace(old, new, 1))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError) as err:
        _flat(build(grouped(nested=EMPTY), 1))
    assert "unverifiable page resources or layering" not in err.value.detail


def test_ordinary_appearance_cache_cannot_authorise_a_grouped_page():
    o = grouped()
    o[3] = o[3].replace(b"/Group 41 0 R", b"")
    o[4] = o[4].replace(b"/Parent", b"/Group 41 0 R /Parent")
    o[11] = o[11].replace(b"/N 40", b"/N 15")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_untrusted_grouped_form_cannot_be_called_through_another_form():
    o = grouped(nested=EMPTY)
    o[8] = stream(
        b"/Child Do",
        b"/Subtype /Form /BBox [0 0 8 8] /Resources << /XObject << /Child 46 0 R >> >>",
    )
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_profile_limit_is_on_decoded_bytes():
    o = grouped()
    data = rgb().ljust(1024 * 1024 + 4, b"\x00")
    data = len(data).to_bytes(4) + data[4:]
    o[43] = stream(zlib.compress(data), b"/N 3 /Filter /FlateDecode")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_page_graphics_do_not_leak_into_placed_art():
    o = grouped()
    o[7] = stream(b"/Fade gs")
    o[5] = o[5].replace(b"/NoMask", b"/Fade << /BM /Multiply /ca 0.25 /CA 0.25 >> /NoMask")
    data = build(o, 1)
    result = _flat(data)
    assert _shown(data).getpixel((35, 59)) == (0, 0, 255)
    with p.open(result) as doc:
        assert _pixel(doc.pages[0].render(pixel_format="rgb"), 35, 30) == (0, 0, 255)


def test_group_can_be_inline_with_an_independent_space_array():
    o = grouped()
    o[3] = o[3].replace(b"41 0 R", GROUP.replace(b"42 0 R", o[42]))
    assert _flat(build(o, 1))
