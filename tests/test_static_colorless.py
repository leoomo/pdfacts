"""Byte-built empty text declarations and grouped screen markers (#502)."""

import io
import zlib
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_page_group import grouped
from test_flatten_static import BOX, SECOND, form
from test_flatten_static_blank import NORMAL, snapshot
from test_static_device_group import ART, rgb_page
from test_static_text_resources import FORM, MARKER

SOLID = b"<< /W 1 /S /S >>"
EMPTY = b"<< /BC [] /BG [] >>"
STYLE = b"/BS " + SOLID + b" /MK " + EMPTY


def blank():
    o = form(False)
    o[6] = o[6].replace(NORMAL, STYLE)
    del o[8]
    return o


def encode(o, packed):
    if not packed:
        return build(o, 1)
    o = o.copy()
    o[17] = o.pop(7)
    o[5] = o[5].replace(b"/N 7 ", b"/N 17 ")
    members = [(n, o.pop(n)) for n in (20, 6, 21, 5) if n in o]
    return build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("bs,mk", [(False, False), (False, True), (True, False), (True, True)])
def test_omit_only_explicitly_colorless_text(bs, mk, packed):
    o = blank()
    o[6] = o[6].replace(b"/Rect", b"/V () /DV <> /Rect")
    for indirect, n, value in [(bs, 20, SOLID), (mk, 21, EMPTY)]:
        if indirect:
            o[n] = value
            o[6] = o[6].replace(value, b"%d 0 R" % n)
    data = encode(o, packed)
    result = snapshot(data)
    assert result == snapshot(data) and encode(o, packed) == data
    assert result.static_loss.blank_widgets == 1
    assert result.static_loss.screen_only_widgets == result.generated_appearances == ()
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        assert "/Annots" not in page and "/AcroForm" not in doc.Root
        assert len(page.Resources.XObject) == 1
        assert page.Contents[-1].read_bytes() == b"\nn Q\nq 1 0 0 1 10 10 cm /PdfactsW0 Do Q\n"
    for op in (p.FlattenForms(), p.FlattenForms(mode="strict"), p.FlattenForms(mode="compatible")):
        with pytest.raises(p.FlattenFailedError):
            p.EditSession(data).add(op).apply()


@pytest.mark.parametrize(
    "bad",
    [
        b"/BS " + SOLID,
        b"/MK " + EMPTY,
        STYLE.replace(b"/BC []", b""),
        STYLE.replace(b"/BG []", b""),
        STYLE.replace(b"/BC []", b"/BC [0]"),
        STYLE.replace(b"/BG []", b"/BG [1 0 0]"),
        STYLE.replace(b"/BG []", b"/BG null"),
        STYLE.replace(b"/BC []", b"/BC 20 0 R"),
        STYLE.replace(b"/BG []", b"/BG [] /B#47 [1]"),
        STYLE.replace(b"/BG []", b"/BG [] /R 0"),
        STYLE.replace(b"/S /S", b"/S /D"),
        STYLE.replace(b"/S /S", b"/S /S /D []"),
        STYLE.replace(b"/W 1", b"/W -1"),
        STYLE.replace(b"/W 1", b"/W 0"),
        STYLE.replace(b"/W 1", b"/W 5"),
        STYLE.replace(b"/W 1", b"/W 1.5"),
        STYLE.replace(b"/W 1", b"/W 21 0 R"),
        STYLE.replace(b"/W 1", b"/W true"),
        STYLE.replace(b"/W 1", b"/W 999999999"),
        STYLE.replace(b"/W 1", b"/W 00000000001"),
        STYLE.replace(b"/W 1", b""),
        STYLE + b" /Border [0 0 1]",
        STYLE + b" /V ( )",
        STYLE + b" /DV <feff>",
        STYLE + b" /AP null",
        STYLE + b" /AS /Off",
        STYLE + b" /A << /S /ResetForm >>",
    ],
)
def test_declarations_must_prove_both_empty_colors(bad):
    o = blank()
    o[6] = o[6].replace(STYLE, bad)
    if b"20 0 R" in bad:
        o[20] = b"[]"
    if b"21 0 R" in bad:
        o[21] = b"1"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("value", [SOLID, EMPTY])
@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "fault", ["unused owner", "widget", "hidden key", "duplicate", "generation"]
)
def test_decoration_belongs_to_one_widget_only(value, packed, fault):
    o = blank()
    o[20] = value
    o[6] = o[6].replace(value, b"20 0 R")
    if fault == "unused owner":
        o[22] = b"[20 0 R]"
    elif fault == "widget":
        o[5] = o[5].replace(b"/Rect", (b"/BS" if value == SOLID else b"/MK") + b" 20 0 R /Rect")
    elif fault == "hidden key":
        o[20] = value[:-2] + b"/Extra null >>"
    elif fault == "duplicate":
        o[20] = value[:-2] + (b"/W 1 >>" if value == SOLID else b"/BC [] >>")
    else:
        o[6] = o[6].replace(b"20 0 R", b"20 1 R")
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, packed))


def scene():
    # A printable saved box, a screen marker, then an omitted text field.
    o = rgb_page()
    o[6] = o[6].replace(b"/F 4", b"/F 0 /BS " + SOLID + b" /MK 20 0 R")
    o[20] = EMPTY
    o[1] = o[1].replace(b"/Fields [", b"/Fields [12 0 R ")
    o[3] = o[3].replace(b"6 0 R]", b"6 0 R 12 0 R]")
    o[12] = (
        b"<< /FT /Tx /T (third) /Subtype /Widget /F 4 /Rect [76 10 96 30] /BS 21 0 R /MK 22 0 R >>"
    )
    o[21] = SOLID
    o[22] = EMPTY
    return o


def test_keep_marker_and_scope_instead_of_counting_it_as_blank():
    result = snapshot(build(scene(), 1))
    assert result.static_loss.screen_only_widgets == (SECOND,)
    assert result.static_loss.blank_widgets == 1
    assert result.static_loss.normalized_markers == result.generated_appearances == ()
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        assert page.Group.CS == q.Name.DeviceRGB
        assert page.Resources.XObject.PdfactsW0.read_bytes() == ART
        assert page.Resources.XObject.PdfactsW1.read_bytes() == MARKER
        layer = page.Resources.Properties.PdfactsScreen
        assert (
            layer.Usage.Print.PrintState == q.Name.OFF and layer.Usage.View.ViewState == q.Name.ON
        )
        assert page.Contents[-1].read_bytes() == (
            b"\nn Q\nq 1 0 0 1 10 10 cm /PdfactsW0 Do Q\n"
            b"/OC /PdfactsScreen BDC\nq 1 0 0 1 50 10 cm /PdfactsW1 Do Q\nEMC\n"
        )


def test_tagged_icc_marker_keeps_reading_position_within_shared_field():
    o = grouped()
    o[11] = o[11].replace(b"/F 4", b"/BS 48 0 R /MK 49 0 R")
    o[48] = SOLID
    o[49] = EMPTY
    o[40] = stream(MARKER, BOX)
    result = snapshot(build(o, 1))
    (screen,) = result.static_loss.screen_only_widgets
    assert (screen.page_index, screen.annotation_index, screen.object_number) == (0, 1, 11)
    assert result.static_loss.blank_widgets == 0
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        assert (
            b"/Form << /MCID 2 >> BDC\n/OC /PdfactsScreen BDC\n" in page.Contents[-1].read_bytes()
        )
        assert page.Resources.XObject.PdfactsW1.read_bytes() == MARKER
        assert doc.Root.StructTreeRoot.K.K[-1].K.MCID == 2


@pytest.mark.parametrize(
    "bad",
    [
        stream(ART, FORM),
        stream(MARKER + b" 0 g 0 0 1 1 re f", FORM),
        stream(b"/Span BMC EMC", FORM),
        stream(b" " * 256 + MARKER, FORM),
        stream(MARKER, FORM.replace(b"/Subtype /Form", b"")),
        stream(zlib.compress(MARKER) + b"extra", FORM + b" /Filter /FlateDecode"),
    ],
)
def test_no_other_grouped_screen_drawing(bad):
    o = rgb_page()
    o[6] = o[6].replace(b"/F 4", b"/F 0")
    o[8] = bad
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "fault", ["color", "shared", "value", "alternate", "other screen", "no AP", "printable marker"]
)
def test_each_grouped_slot_needs_its_own_proof(fault):
    o = scene()
    if fault == "color":
        o[20] = b"<< /BC [] /BG [1] >>"
    elif fault == "shared":
        o[12] = o[12].replace(b"22 0 R", b"20 0 R")
    elif fault == "value":
        o[6] = o[6].replace(b"/Rect", b"/DV (x) /Rect")
    elif fault == "alternate":
        o[6] = o[6].replace(b"/N 8", b"/D 7 0 R /N 8")
    elif fault == "other screen":
        o[12] = o[12].replace(b"/F 4", b"/F 0 /AP << /N 7 0 R >>")
    elif fault == "no AP":
        o[12] = o[12].replace(b"/F 4", b"/F 0")
    else:
        o[6] = o[6].replace(b"/F 0", b"/F 4")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_changed_saved_marker_fails_even_for_another_empty_sequence(monkeypatch):
    write = QpdfDocument.write_flattened
    changed = []

    def change(*args):
        result = write(*args)
        with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
            marker = doc.pages[0].Resources.XObject.PdfactsW1
            marker.write(b"/Tx BMC EMC")
            output = io.BytesIO()
            doc.save(output, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
            changed.append(True)
            return replace(result, data=output.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(scene(), 1))
    assert changed == [True]


def test_display_and_print_keep_underlay_and_printable_ink(tmp_path, monkeypatch):
    from test_gate_static_acceptance import end_to_end, gate, sha

    data = build(scene(), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"mixed": data})
    assert status == 0, (receipt["failures"], receipt["gaps"])
    record = receipt["inputs"][sha(data)]["modes"]["static"]
    assert record["loss"]["screen_only_widgets"] == [[0, 1, 6, 0]]
    assert record["loss"]["blank_widgets"] == 1
    visual = receipt["visuals"][record["visual"]]
    omission = receipt["omissions"][sha(data)]
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = omission[view][str(scale)]
            assert row["inside"] == row["outside"] == 0
            assert visual[view][str(scale)]["changed"] == 0


@pytest.mark.parametrize("color", [b"/BG [1 0 0]", b"/BC [0]"])
def test_meaningful_color_paints_in_both_views(color):
    from test_gate_static_acceptance import gate

    o = scene()
    o[22] = EMPTY.replace(color[:3] + b" []", color)
    data = build(o, 1)
    blanks = {(0, 2)}
    assert gate.verify_overlay(data) == blanks
    screen = {(0, 1)}
    control = gate._print_control(data, screen, blanks)
    report = gate.compare_omissions(data, blanks, gate.SCALES, screen=screen, print_control=control)
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = report[view][str(scale)]
            assert row["inside"] > 0 and row["outside"] == 0
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


@pytest.mark.parametrize("width", [1, 2, 3, 4])
def test_solid_width_cannot_supply_a_color(width):
    from test_gate_static_acceptance import gate

    o = scene()
    o[21] = b"<< /S /S /W %d >>" % width
    data = build(o, 1)
    assert snapshot(data).static_loss.blank_widgets == 1
    slots = {(0, 2)}
    screen = {(0, 1)}
    control = gate._print_control(data, screen, slots)
    proof = gate.compare_omissions(data, slots, gate.SCALES, screen=screen, print_control=control)
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = proof[view][str(scale)]
            assert row["inside"] == row["outside"] == 0


@pytest.mark.parametrize("extra", [b"/V (x)", b"/DV (x)", STYLE])
def test_local_blank_cannot_hide_ancestor_declarations(extra):
    o = blank()
    o[1] = o[1].replace(b"[6 0 R", b"[11 0 R")
    o[11] = b"<< /FT /Tx /T (two) /Kids [6 0 R] " + extra + b" >>"
    o[6] = o[6].replace(b"/FT /Tx /T (two)", b"/Parent 11 0 R")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
    o[11] = o[11].replace(extra, b"")
    assert snapshot(build(o, 1)).static_loss.blank_widgets == 1


def test_printable_uses_cannot_supply_a_screen_marker_proof():
    o = rgb_page()
    o[5] = b"<< /FT /Tx /T (one) /Subtype /Widget /F 4 /Rect [10 10 30 30] /AP << /N 8 0 R >> >>"
    o[6] = o[6].replace(b"/F 4", b"/F 0")
    result = snapshot(build(o, 1))
    assert result.static_loss.screen_only_widgets == (SECOND,)
    with q.open(io.BytesIO(result.data)) as doc:
        page = doc.pages[0].obj
        resources = page.Resources.XObject
        assert resources.PdfactsW0.objgen == resources.PdfactsW1.objgen
        assert page.Contents[-1].read_bytes().count(b"/OC /PdfactsScreen") == 1
    # The printable placement was already checked under its own decode rules.
    o[8] = stream(zlib.compress(MARKER) + b"extra", FORM + b" /Filter /FlateDecode")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
