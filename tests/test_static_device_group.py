"""Constructed DeviceRGB pages with independently saved, opaque grayscale artwork."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_forms import _pixel, _shown
from test_flatten_static import form
from test_flatten_static_blank import snapshot
from test_static_text_resources import FORM, MARKER

ART = b"q 1 g 0 0 20 20 re f 4 w 2 2 16 16 re s Q"


def rgb_page():
    o = form(False)
    o[3] = o[3].replace(b"/Annots", b"/Contents 4 0 R /Group 9 0 R /Annots")
    o[4] = stream(b"0 1 1 rg 0 0 100 50 re f 1 0 0 RG 0 1 0 rg 1 0 0 1 80 0 cm")
    o[5] = (
        o[5]
        .replace(b"/FT /Tx /T (one) /V (value-sentinel)", b"/FT /Btn /T (box) /AS /Off /V /Off")
        .replace(b"/N 7 0 R", b"/N << /Off 7 0 R /Yes 10 0 R >>")
    )
    o[7] = stream(ART, FORM)
    o[8] = stream(MARKER, FORM)
    o[9] = b"<< /S /Transparency /CS /DeviceRGB >>"
    o[10] = stream(b"0 g 0 0 20 20 re f", FORM)
    return o


@pytest.mark.parametrize("wrapped", [True, False])
def test_device_group_keeps_normal_art_and_restores_initial_black(wrapped):
    o = rgb_page()
    if not wrapped:
        o[7] = stream(ART[2:-2], FORM)
    data = build(o, 1)
    result = snapshot(data)
    assert result == snapshot(data) and result.generated_appearances == ()
    original = _shown(data)
    with p.open(result.data) as doc, q.open(io.BytesIO(result.data)) as saved:
        assert not doc.warnings and p.fields(doc) == () and p.widgets(doc, 0) == ()
        page = saved.pages[0].obj
        assert page.Group.CS == q.Name.DeviceRGB and "/Annots" not in page
        assert page.Resources.XObject.PdfactsW1.read_bytes() == MARKER
        bitmap = doc.pages[0].render(pixel_format="rgb")
        for x, rgb in [
            (20, (255, 255, 255)),
            (12, (0, 0, 0)),
            (60, (0, 255, 255)),
            (80, (0, 255, 255)),
        ]:
            assert _pixel(bitmap, x, 20) == original.getpixel((x, 29)) == rgb
    for mode in ("strict", "compatible"):
        with pytest.raises(p.FlattenFailedError):
            p.EditSession(data).add(p.FlattenForms(mode=mode)).apply()


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/DeviceRGB", b"/DeviceCMYK"),
        (b"/DeviceRGB", b"/DeviceGray"),
        (b"/DeviceRGB", b"[/DeviceRGB]"),
        (b"/CS", b"/I true /CS"),
        (b"/CS", b"/K true /CS"),
        (b"/CS", b"/I null /CS"),
        (b"/CS", b"/Other 7 0 R /CS"),
    ],
)
def test_unverified_page_group(old, new):
    o = rgb_page()
    o[9] = o[9].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "op",
    [
        b"1 0 0 rg",
        b"/DeviceGray cs",
        b"2 G",
        b"-1 g",
        b"0.3 g",
        b"0 0 0 1 K",
        b"/Opacity gs",
        b"BT ET",
        b"0.8 sc",
        b"/Other Do",
        b"/P BMC EMC",
    ],
)
def test_reject_other_paint(op):
    o = rgb_page()
    o[7] = stream(op + b" " + ART, FORM)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "resource",
    [
        b"/ProcSet [/PDF /Text]",
        b"/ProcSet null",
        b"/ColorSpace << /DefaultGray /DeviceRGB >>",
        b"/ExtGState << /Opacity << /ca 0.5 >> >>",
        b"/Font << >>",
        b"/XObject << >>",
    ],
)
def test_reject_unaccounted_resources(resource):
    o = rgb_page()
    o[7] = stream(ART, FORM.replace(b"/ProcSet [/PDF]", resource))
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "old,new",
    [(b"/DeviceRGB", b"/DeviceXYZ"), (b"1 g 0 0 20", b"0 g 0 0 20"), (b"/Tx BMC", b"/XX BMC")],
)
def test_saved_colour_and_artwork_are_checked(monkeypatch, old, new):
    write = QpdfDocument.write_flattened
    changed_copy = False

    def changed(*args):
        nonlocal changed_copy
        answer = write(*args)
        assert old in answer.data
        changed_copy = True
        return replace(answer, data=answer.data.replace(old, new, 1))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(rgb_page(), 1))
    assert changed_copy


@pytest.mark.parametrize(
    "extra", [b"/MK << /BG [1] >>", b"/BS << /W 1 >>", b"/V (x)", b"/DV (x)", b"/Border [0 0 1]"]
)
def test_a_marker_does_not_prove_a_blank_widget(extra):
    o = rgb_page()
    o[6] = o[6].replace(b"/Rect", extra + b" /Rect")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_an_override_on_the_page_cannot_supply_a_new_gray():
    o = rgb_page()
    o[3] = o[3].replace(
        b"/Resources << >>", b"/Resources << /ColorSpace << /DefaultGray /DeviceRGB >> >>"
    )
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_saved_and_restored_channels_remain_independent():
    o = rgb_page()
    o[7] = stream(b"1 g 0 G q 1 G 0 g Q 4 w 2 2 16 16 re B", FORM)
    data = build(o, 1)
    original = _shown(data)
    with p.open(snapshot(data).data) as doc:
        bitmap = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(bitmap, 12, 20) == original.getpixel((12, 29)) == (0, 0, 0)
        assert _pixel(bitmap, 20, 20) == original.getpixel((20, 29)) == (255, 255, 255)
