"""Synthetic CMYK groups with generated checkbox hairlines and retained spot ink."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_compatible import REF, group, missing
from test_flatten_static_blank import snapshot
from test_gate_static_review import gate, review
from test_static_hairline import EDGE, mixed

GROUP = b"<< /Type /Group /S /Transparency /CS /DeviceCMYK /I false /K false >>"
SPOT = (
    b"[/Separation /Ink#20one /DeviceCMYK << /FunctionType 2 /N 1 /Domain [0 1] "
    b"/Range [0 1 0 1 0 1 0 1] /C0 [0 0 0 0] /C1 [0 .5 1 .2] >>]"
)
STATE = (
    b"<< /Type /ExtGState /OP false /op false /OPM 1 /SA true "
    b"/AIS false /CA 1 /ca 1 /BM /Normal /SMask /None >>"
)
PAINT = b"0 TL q /Spot cs .5 scn /Normal gs 3 4 25 36 re f Q"
FORM = (
    b"/Subtype /Form /BBox [0 0 140 60] /Group 22 0 R /Resources << "
    b"/ColorSpace << /Spot 23 0 R >> /ExtGState << /Normal 24 0 R >> >>"
)


def process(*, nested=True):
    o = missing()
    o[3] = o[3].replace(
        b"/Resources << >>", b"/Group 20 0 R /Resources << /ColorSpace << /Ink 21 0 R >> >>"
    )
    o[20] = GROUP
    o[21] = SPOT
    content = b"q /Ink cs 1 scn 10 5 24 15 re f Q"
    if nested:
        o[3] = o[3].replace(
            b"/Resources <<",
            b"/Resources << /XObject << /Frame 25 0 R >> /ExtGState << /Base 24 0 R >>",
        )
        o[22] = GROUP
        o[23] = SPOT.replace(b"one", b"two")
        o[24] = STATE
        o[25] = stream(PAINT, FORM)
        content += b" q /Base gs /Frame Do Q"
    o[4] = stream(content)
    return o


def source(o, packed=False):
    if not packed:
        return build(o, 1)
    o = dict(o)
    o[17] = o.pop(7)
    o[6] = o[6].replace(b"7 0 R", b"17 0 R")
    del o[8]
    pairs = [(n, o.pop(n)) for n in (20, 21, 22, 23, 24) if n in o]
    return build_with_object_stream(o, pairs, {n: i for i, (n, _) in enumerate(pairs)}, 1)


@pytest.mark.parametrize("nested", [True, False])
@pytest.mark.parametrize("packed", [True, False])
def test_existing_process_art_and_new_hairline(nested, packed, capsys):
    data = source(process(nested=nested), packed)
    result = snapshot(data)
    assert result.generated_appearances == result.static_loss.cmyk_hairlines == (REF,)
    assert result.static_loss.blank_widgets == 1
    assert result == snapshot(data)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0]
        assert (
            page.Group.CS == q.Name.DeviceCMYK
            and page.Contents[-1].read_bytes() == b"\nn Q\n" + EDGE
        )
        assert bytes(page.Resources.ColorSpace.Ink[1]) == b"/Ink one"
        if nested:
            frame = page.Resources.XObject.Frame
            assert frame.read_bytes() == PAINT
            assert bytes(frame.Resources.ColorSpace.Spot[1]) == b"/Ink two"
            assert frame.Resources.ExtGState.Normal.objgen == page.Resources.ExtGState.Base.objgen
    for mode in ("default", "strict", "compatible"):
        assert gate.run_mode(data, mode)["outcome"] == "refused"
    assert review.review(data, result.data) == 0
    out = capsys.readouterr().out
    assert "cmyk_hairlines 1" in out and "separations" in out and "Ink" not in out


def test_unspaced_ink_and_absent_group_flags():
    o = process()
    o[20] = GROUP.replace(b" /I false /K false", b"")
    o[21] = SPOT.replace(b"#20", b"").replace(b"/N 1 ", b"/N 1.0 ")
    result = snapshot(source(o))
    assert result.static_loss.cmyk_hairlines == (REF,)
    assert b"/Inkone " in result.data


@pytest.mark.parametrize("packed", [True, False])
@pytest.mark.parametrize(
    ("target", "before", "after"),
    [
        (20, b"/I false", b"/I true"),
        (22, b"/K false", b"/K true"),
        (20, b"/I false", b"/I null"),
        (22, b"/DeviceCMYK", b"/DeviceRGB"),
        (20, b"/Type /Group", b"/Other /Group"),
        (3, b"/Ink 21", b"/DefaultGray /DeviceGray /Ink 21"),
        (3, b"/Ink 21", b"/Alias 21 0 R /Ink 21"),
        (3, b"/Ink 21", b"/DeviceCMYK 21"),
        (3, b"/Ink 21", b"/Other#20key 21"),
        (3, b"/Frame 25", b"/Alias 25 0 R /Frame 25"),
        (21, b"/Ink#20one", b"/All"),
        (21, b"/Ink#20one", b"/None"),
        (21, b"/Ink#20one", b"/#20"),
        (21, b"/Ink#20one", b"/Ink#20#FF"),
        (21, b"/Ink#20one", b"/Ink#20#zz"),
        (21, b"/Ink#20one", b"/Ink#20" + b"x" * 124),
        (21, b"/Ink#20one", b"[/Ink#20one]"),
        (21, b"/DeviceCMYK", b"/Device#20CMYK"),
        (21, b"/DeviceCMYK", b"/DeviceRGB"),
        (23, b"/C1", b"/Other /Ink#20two /C1"),
        (23, b"/FunctionType 2", b"/FunctionType 3"),
        (23, b"/N 1 ", b"/N true "),
        (21, b"/N 1 ", b"/N 2 "),
        (21, b"/N 1 ", b"/N 26 0 R "),
        (21, b"/N 1 ", b"/N 1 /N 1 "),
        (23, b"0 .5 1 .2", b"0 .5 1"),
        (23, b"0 .5 1 .2", b"0 -.5 1 .2"),
        (21, b"/C0 [0", b"/C0 [false"),
        (21, b"/Domain [0", b"/Domain [.1"),
        (21, b"/Range [0", b"/Range [.1"),
        (24, b"/OP false", b"/OP true"),
        (24, b"/ca 1", b"/ca .5"),
    ],
)
def test_refuse_unverified_groups_inks_or_states(target, before, after, packed):
    o = process()
    assert before in o[target]
    o[target] = o[target].replace(before, after)
    if b"26 0 R" in after:
        o[26] = b"1"
    with pytest.raises(p.FlattenFailedError) as error:
        snapshot(source(o, packed))
    assert "Ink" not in str(error.value)


@pytest.mark.parametrize(
    "body",
    [
        b"q Q",
        b"0 TL q 2 3 4 5 re f Q",
        PAINT.replace(b"0 TL", b"1 TL"),
        PAINT.replace(b".5 scn", b".5 .5 .5 scn"),
        PAINT.replace(b".5 scn", b"2 scn"),
        PAINT.replace(b".5 scn", b".5 sc"),
        PAINT.replace(b"/Spot", b"/Ink"),
        PAINT.replace(b"/Normal", b"/Base"),
        PAINT.replace(b" re f", b" re S"),
        PAINT.replace(b" f Q", b" f"),
        PAINT.replace(b" cs .5 scn", b" cs"),
    ],
)
def test_private_group_must_paint_with_its_own_tint(body):
    o = process()
    o[25] = stream(body, FORM)
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o))


def test_unclaimed_spaced_colourant_has_no_permission():
    o = process()
    o[26] = SPOT
    with pytest.raises(p.FlattenFailedError, match="unowned spot colour"):
        snapshot(source(o))


def test_no_saved_placement_on_a_process_page():
    o = mixed()
    o[3] = o[3].replace(b"/Resources", b"/Group 20 0 R /Resources")
    o[20] = GROUP
    with pytest.raises(p.FlattenFailedError, match="saved artwork on a process colour page"):
        snapshot(source(o))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"/Ink#20one", b"/Ink#20six"),
        (b"/Ink#20two", b"/Ink#20ten"),
        (b"/C1 [ 0 .5", b"/C1 [ 0 .6"),
        (b"/SA true", b"/SA null"),
        (b"3 4 25 36 re", b"3 4 26 36 re"),
        (b"/DeviceCMYK", b"/DeviceGray"),
        (b"/I false", b"/I true "),
        (b"0.666667 G", b"0.666668 G"),
    ],
)
def test_changed_retained_graph_or_stroke_fails_both_checks(monkeypatch, before, after):
    data = source(process())
    result = snapshot(data)
    assert before in result.data and len(before) == len(after)
    changed = result.data.replace(before, after, 1)
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, replace(result, data=changed))
    original = QpdfDocument.write_flattened

    def change(*args):
        return replace(original(*args), data=changed)

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


def test_process_receipt_is_bound_to_a_generated_position(monkeypatch):
    data = source(process())
    result = snapshot(data)
    loss = result.static_loss
    with pytest.raises(TypeError):
        replace(loss, cmyk_hairlines=[REF])
    with pytest.raises(ValueError):
        replace(result, generated_appearances=())
    with pytest.raises(ValueError):
        replace(result, static_loss=replace(loss, cmyk_hairlines=(replace(REF, object_number=99),)))
    with pytest.raises(gate.VerificationError, match="wrong CMYK hairlines"):
        gate.verify_placements(data, replace(result, static_loss=replace(loss, cmyk_hairlines=())))
    original = QpdfDocument.write_flattened

    def change(*args):
        value = original(*args)
        return replace(value, static=replace(value.static, cmyk_pages=()))

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


@pytest.mark.parametrize("pages", [(3,), (4,), (3, 4)])
def test_receipt_only_lists_generated_widgets_on_group_pages(pages):
    o = group(both=True, different=True)
    o[4] = o[4].replace(b"/Rotate 90", b"")
    o[12] = o[12].replace(b"/F 68", b"/F 4")
    for number in pages:
        o[number] = o[number].replace(
            b"/Type", b"/Group " + GROUP + b" /Resources " + o[5] + b" /Type"
        )
    data = source(o)
    result = snapshot(data)
    assert len(result.generated_appearances) == 2
    expected = {
        3: replace(REF, annotation_index=1, object_number=11),
        4: replace(REF, page_index=1, annotation_index=0, object_number=12),
    }
    assert result.static_loss.cmyk_hairlines == tuple(expected[i] for i in pages)
    gate.verify_placements(data, result)
