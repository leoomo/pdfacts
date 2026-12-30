"""Saved RGB text over contrasting page paint, with a synthetic embedded font."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_fill_fonts import _font
from test_flatten_forms import _pixel
from test_flatten_static import form
from test_flatten_static_blank import snapshot
from test_gate_populated import _lcd_copy
from test_gate_static_acceptance import gate

BACKGROUND = b"1 g 1 1 18 18 re f "
CLIP = b"/Tx BMC q 2 2 16 16 re W n "
LABEL = b"BT /Local 10 Tf 0 g 3 6 Td (A) Tj 7 0 Td (1) Tj ET Q EMC"
SPACE = b"0 g BT /Local 10 Tf 0 g 3 6 Td (     ) Tj ET Q EMC"
RES = (
    b"/Subtype /Form /BBox [0 0 20 20] /Resources << "
    b"/ProcSet [/PDF /Text] /Font << /Local 10 0 R >> >>"
)


def saved():
    o = form(False)
    o[1] = o[1].replace(b"/Fields", b"/DR << /Font << /Local 10 0 R >> >> /Fields")
    o[3] = o[3].replace(
        b"/Annots", b"/Group << /S /Transparency /CS /DeviceRGB >> /Contents 4 0 R /Annots"
    )
    o[4] = stream(b"0 0 1 rg 0 0 100 50 re f 1 0 0 1 90 0 cm")
    o[5] = o[5].replace(b"value-sentinel", b"A1")
    o[6] = o[6].replace(
        b"/FT /Tx", b"/FT /Ch /Ff 131072 /Opt [(     ) (A)] /I [0] /V (     ) /DV (A)"
    )
    o[7] = stream(CLIP + LABEL, RES)
    o[8] = stream(BACKGROUND + CLIP + SPACE, RES)
    o[10] = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /Synthetic /Name /Local "
        b"/Encoding /WinAnsiEncoding /FontDescriptor 11 0 R /FirstChar 32 /LastChar 65 "
        b"/Widths [" + b"500 " * 34 + b"] >>"
    )
    o[11] = (
        b"<< /Type /FontDescriptor /FontName /Synthetic /Flags 32 /FontBBox [0 0 800 800] "
        b"/Ascent 800 /Descent -200 /ItalicAngle 0 /CapHeight 500 /StemV 80 /FontFile2 12 0 R >>"
    )
    program = _font()
    o[12] = stream(program, b"/Length1 %d" % len(program))
    return o


def test_keep_background_for_spaces_and_local_font_for_ink():
    source = saved()
    data = build(source, 1)
    result = snapshot(data)
    assert result.static_loss.blank_widgets == 0
    assert not result.generated_appearances and not result.static_loss.normalized_markers
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        assert page.Group.CS == q.Name.DeviceRGB
        a, b = (page.Resources.XObject[key] for key in ("/PdfactsW0", "/PdfactsW1"))
        assert a.read_bytes() == CLIP + LABEL
        assert b.read_bytes() == BACKGROUND + CLIP + SPACE
        assert a.Resources.Font.Local.objgen == b.Resources.Font.Local.objgen
        program = a.Resources.Font.Local.FontDescriptor.FontFile2.read_bytes()
        assert program in source[12]
    with p.open(result.data) as doc:
        bitmap = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(bitmap, 15, 18) == (0, 0, 0)
        assert _pixel(bitmap, 60, 20) == (255, 255, 255)
        assert _pixel(bitmap, 11, 11) == (0, 0, 255)


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/Tx", b"/Other"),
        (b"re W", b"re W*"),
        (b"16 16", b"0 16"),
        (b"16 16", b"19 16"),
        (b"10 Tf", b"0 Tf"),
        (b"/Local", b"/Missing"),
        (b"0 g", b"0.3 g"),
        (b"0 g", b""),
        (b"0 g", b"0 g 3 Tr"),
        (b"(A)", b"()"),
        (b"(A)", b"123"),
        (b"Q EMC", b"Q EMC q Q"),
        (b"3 6 Td", b"1 0 Td"),
        (b"7 0 Td", b"17 0 Td"),
        (b"BT", b"/Alpha gs BT"),
    ],
)
def test_unverified_text_or_clip_refuses(old, new):
    o = saved()
    assert old in CLIP + LABEL
    o[7] = stream((CLIP + LABEL).replace(old, new), RES)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "n,old,new",
    [
        (10, b"/WinAnsiEncoding", b"/MacRomanEncoding"),
        (10, b"/TrueType", b"/Type3"),
        (10, b"/Local", b"/Other"),
        (10, b"/LastChar 65", b"/LastChar 63"),
        (11, b"/Synthetic", b"/Other"),
        (11, b"/Flags 32", b"/Flags 4"),
        (11, b"/Flags 32", b"/Flags -32"),
        (11, b"/StemV 80", b""),
        (11, b"800 800", b"0 800"),
        (3, b"/Resources << >>", b"/Resources << /Alias 12 0 R >>"),
        (3, b"/Resources << >>", b"/Resources << /Alias 7 0 R >>"),
        (11, b"/FontFile2", b"/FontFile3"),
        (11, b"/FontFile2", b"/FontFile 12 0 R /FontFile2"),
        (7, b"/Local 10 0 R", b"/Other 10 0 R"),
        (7, b"/Local 10 0 R", b"/Local 10 0 R /Unused 10 0 R"),
        (7, b"/Font", b"/ColorSpace << /DefaultGray /DeviceRGB >> /Font"),
        (7, b"/BBox", b"/Matrix [1 0 0 1 2 0] /BBox"),
        (7, b"/Subtype /Form", b""),
        (6, b"/Ff 131072", b"/Ff 0"),
        (5, b"/N 7", b"/D 7 0 R /N 7"),
    ],
)
def test_unverified_bindings_refuse(n, old, new):
    o = saved()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("ink", [False, True])
def test_display_and_print_keep_foreground_and_white_fill_on_blue(ink):
    o = saved()
    if not ink:
        o[5] = o[5].replace(b"(A1)", b"(     )")
        o[7] = stream(CLIP + SPACE, RES)
    data = build(o, 1)
    gate.inert_walk(data)
    assert gate.verify_overlay(data) == set()
    result = snapshot(data)
    gate.inert_walk(result.data)
    for printing in (False, True):
        for scale in gate.SCALES:
            before = gate.render(data, 0, True, scale, printing=printing)
            after = gate.render(result.data, 0, False, scale, printing=printing)
            assert before.shape == after.shape == (int(50 * scale), int(100 * scale), 3)
            for image in (before, after):
                for x in (15, 22):
                    assert tuple(image[int(32 * scale), int(x * scale)]) == (
                        0,
                        0,
                        0 if ink else 255,
                    )
                assert tuple(image[int(30 * scale), int(60 * scale)]) == (255, 255, 255)
                assert tuple(image[int(30 * scale), int(49 * scale)]) == (0, 0, 255)
            changed = (before != after).any(axis=2)
            if ink:
                # The constructed glyphs are 4 by 5 rectangles. Only their
                # edges can differ with the form overlay's LCD setting.
                ys, xs = changed.nonzero()
                for y, x in zip(ys, xs, strict=True):
                    assert 29 * scale - 1 <= y <= 34 * scale
                    assert any(abs(x + 0.5 - edge * scale) <= 1 for edge in (13, 17, 20, 24))
                assert (before == _lcd_copy(result.data, 0, scale, printing)).all()
            else:
                assert not changed.any()


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_other_modes_still_refuse(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(saved(), 1)).add(op).apply()


@pytest.mark.parametrize("kind", ["truncated", "rights", "variable", "duplicate", "length"])
def test_embedded_program_must_be_verified(kind):
    o = saved()
    program = _font(rights=2 if kind == "rights" else 0, variable=kind == "variable")
    if kind == "truncated":
        program = program[:32]
    if kind == "duplicate":
        program = program[:28] + program[12:16] + program[32:]
    o[12] = stream(program, b"/Length1 %d" % (len(program) + (kind == "length")))
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"1 g 1 1 18 18", b"1 g 1 1 17 18"),
        (b"2 2 16 16 re", b"2 2 15 16 re"),
        (b"(     ) Tj", b"(A    ) Tj"),
        (b"/Synthetic", b"/Different"),
    ],
)
def test_reopen_binds_actual_saved_artwork(monkeypatch, old, new):
    write = QpdfDocument.write_flattened
    changed = False

    def change(*args):
        nonlocal changed
        answer = write(*args)
        assert old in answer.data and len(old) == len(new)
        changed = True
        return replace(answer, data=answer.data.replace(old, new, 1))

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(saved(), 1))
    assert changed
