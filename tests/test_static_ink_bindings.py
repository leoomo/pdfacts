"""Synthetic checkbox drawings with page and local names bound in reverse (#558, #566)."""

import io
from dataclasses import replace
from decimal import ROUND_DOWN, ROUND_UP, Inexact, localcontext

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_explicit_off import buttons
from test_flatten_page_group import STATE, rgb
from test_flatten_static_blank import snapshot
from test_gate_retained_resources import changed
from test_gate_static_acceptance import gate

DRAW = (
    b"/Ink cs 1 1 1 scn /Base gs 2 2 16 16 re f "
    b"/Ink CS 0 0 0 SCN 1 w 10 M 0 j 0 J [] 0 d /Edge gs 2 2 16 16 re S"
)


def drawings(group, enabled, drawing=DRAW):
    objects = buttons(different=False, repeats=False, section=b"")
    if group:
        objects[3] = objects[3].replace(
            b"/Parent", b"/Group << /Type /Group /S /Transparency /CS 60 0 R >> /Parent"
        )
    objects[5] = objects[5].replace(b"/NoMask", b"/Edge 62 0 R /Base 63 0 R /NoMask")
    objects[60] = b"[/ICCBased 61 0 R]"
    objects[61] = stream(rgb(), b"/N 3")
    objects[62] = STATE
    objects[63] = STATE.replace(b"/OPM 1", b"/OPM 0")
    if enabled:
        objects[63] = objects[63].replace(b"/OP false /op false", b"/OP true /op true")
    for number in (40, 41):
        objects[number] = stream(
            drawing,
            b"/Subtype /Form /BBox [0 0 20 20] /Resources << "
            b"/ExtGState << /Base 62 0 R /Edge 63 0 R >> /ColorSpace << /Ink 60 0 R >> >>",
        )
    return objects


def checkboxes(group, enabled):
    return build(drawings(group, enabled), 1)


FIRST = p.AnnotationRef(
    page_index=0, annotation_index=1, kind="Widget", object_number=11, generation=0
)
SECOND = replace(FIRST, page_index=1, annotation_index=0, object_number=12)


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_other_modes_still_refuse_grouped_overprint(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError, match="unsupported grouped artwork overprint"):
        p.EditSession(checkboxes(True, True)).add(op).apply()


@pytest.mark.parametrize("group", [False, True])
@pytest.mark.parametrize("shared", [False, True])
def test_local_overprint_per_original_checkbox_across_pages(group, shared):
    objects = drawings(group, True, DRAW.replace(b"[] 0", b"[]0").replace(b"1 w", b".5 w"))
    for number in (40, 41):
        objects[number] = objects[number].replace(
            b"[0 0 20 20]", b"[0 20 20 0] /Matrix [1 0 0 1 0 0]"
        )
    if shared:
        objects[12] = objects[12].replace(b"41 0 R", b"40 0 R")
        del objects[41]
    data = build(objects, 1)
    result = snapshot(data)
    assert result.static_loss.overprint_widgets == (FIRST, SECOND)
    assert result.generated_appearances == ()
    gate.verify_placements(data, result)


def test_shared_enabled_state_does_not_identify_a_different_drawing():
    objects = drawings(True, True)
    # The ungrouped call resolves both states but strokes a different rectangle.
    objects[41] = drawings(False, True, DRAW.replace(b"16 16 re S", b"16 15 re S"))[41]
    result = gate.run_mode(build(objects, 1), "static")
    assert result["outcome"] == "success" and not result["verifications"]
    assert result["loss"]["overprint_widgets"] == [[0, 1, 11, 0]]


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/Base gs", b"/Edge gs"),
        (b"/Edge gs", b"/Base gs"),
        (b"1 1 1", b"1 0 1"),
        (b"0 0 0", b"1 0 0"),
        (b"1 w", b"0 w"),
        (b"16 16 re S", b"15 16 re S"),
        (b"re S", b"re B"),
        (b"re f", b"re f q Q"),
        (b"[] 0 d", b""),
        (b"/Edge gs", b"/Edge gs /Base gs"),
        (b"re S", b"re S 0 0 1 1 re f"),
        (b"2 2 16 16", b"2 2 21 21"),
    ],
)
def test_closed_two_paint_program_only(old, new):
    altered = DRAW.replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(drawings(True, True, altered), 1))
    # No new rejection of already-supported ungrouped paths.
    data = build(drawings(False, True, altered), 1)
    result = snapshot(data)
    assert result.static_loss.overprint_widgets == ()
    gate.verify_placements(data, result)


@pytest.mark.parametrize(
    "n,old,new",
    [
        (63, b"/SA true", b"/SA false"),
        (63, b"/op true", b"/op false"),
        (63, b"/OP true", b"/OP true /OP false"),
        (63, b"/SMask /None", b"/SMask null"),
        (63, b"/OPM 0", b"/OPM false"),
        (63, b"/OPM 0", b"/OPM 1"),
        (63, b"/CA 1.0", b"/CA 0.9"),
        (63, b"/BM /Normal", b"/BM /Multiply"),
        (62, b"/OP false", b"/OP true"),
        (62, b"/op false", b""),
        (40, b"/Base 62 0 R", b"/Unused 62 0 R /Base 62 0 R"),
        (40, b"/Edge 63 0 R", b""),
        (40, b"/Subtype /Form", b"/Subtype /Form /Matrix [2 0 0 2 0 0]"),
        (40, b"/Edge 63 0 R", b"/Edge 63 0 R /Extra null"),
        (3, b"/CS 60 0 R", b"/CS /DeviceRGB"),
        (40, b"/Ink 60 0 R", b"/Ink [/ICCBased 64 0 R]"),
        (40, b"/Subtype /Form", b"/Subtype /Form /Group << /S /Transparency >>"),
        (11, b"/AS /Off", b""),
        (11, b"42 0 R", b"40 0 R"),
    ],
)
def test_unproved_owner_or_binding(n, old, new):
    objects = drawings(True, True)
    assert old in objects[n]
    objects[n] = objects[n].replace(old, new)
    if n == 40 and b"64 0 R" in new:
        objects[64] = objects[61]
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))


def test_same_outline_is_not_permission_for_radio_or_selected_on():
    for radio in (True, False):
        objects = drawings(True, True)
        if radio:
            objects[10] = objects[10].replace(b"/Ff 0", b"/Ff 32768")
            objects[12] = objects[12].replace(b"Light#20blue", b"Red")
        else:
            objects[10] = objects[10].replace(b"/V /Off", b"/V /Yes")
            for n in (11, 12):
                objects[n] = (
                    objects[n]
                    .replace(b"/AS /Off", b"/AS /Yes")
                    .replace(b"/Off ", b"/Yes ")
                    .replace(b"/Light#20blue", b"/Off")
                )
        with pytest.raises(p.FlattenFailedError, match="overprint|incompatible checkbox states"):
            snapshot(build(objects, 1))
        objects[3] = drawings(False, True)[3]
        data = build(objects, 1)
        result = snapshot(data)
        assert not result.static_loss.overprint_widgets
        gate.verify_placements(data, result)


def test_same_bad_state_on_both_sides_is_not_a_valid_group_proof():
    objects = drawings(True, True)
    result = snapshot(build(objects, 1))
    objects[63] = objects[63].replace(b"/OPM 0", b"/OPM 1")

    def alter(doc):
        doc.pages[0].Resources.XObject.PdfactsW1.Resources.ExtGState.Edge.OPM = 1

    with pytest.raises(gate.VerificationError, match="unverified grouped overprint"):
        gate.verify_placements(build(objects, 1), changed(result, alter))


@pytest.mark.parametrize("enabled", [False, True])
def test_gate_derives_exact_overprint_slots_and_writer_binds_receipts(enabled, monkeypatch):
    data = checkboxes(True, enabled)
    answer = snapshot(data)
    loss = answer.static_loss
    assert loss.overprint_widgets == ((FIRST, SECOND) if enabled else ())
    for slots in (
        (FIRST,),
        (SECOND,),
        (replace(FIRST, annotation_index=0),),
        (FIRST, replace(SECOND, object_number=99)),
    ):
        wrong = replace(answer, static_loss=replace(loss, overprint_widgets=slots))
        with pytest.raises(gate.VerificationError, match="overprint"):
            gate.verify_placements(data, wrong)
    if enabled:
        with pytest.raises(ValueError):
            replace(loss, overprint_widgets=(SECOND, FIRST))
        with pytest.raises(ValueError):
            replace(
                answer, static_loss=replace(loss, overprint_widgets=(replace(FIRST, page_index=2),))
            )
        original = QpdfDocument.write_flattened

        def write(*args):
            result = original(*args)
            return replace(result, static=replace(result.static, overprint=()))

        monkeypatch.setattr(QpdfDocument, "write_flattened", write)
        with pytest.raises(p.FlattenFailedError):
            snapshot(data)


@pytest.mark.parametrize(
    "group,enabled", [(False, False), (False, True), (True, False), (True, True)]
)
@pytest.mark.parametrize(
    "fault", [None, "page", "clone", "mode", "alpha", "stroke", "fill", "icc", "art"]
)
def test_verify_shadowed_states_and_shared_profile_on_reopen(monkeypatch, group, enabled, fault):
    data = checkboxes(group, enabled)

    def alter(doc):
        page, other = doc.pages
        # The input already binds PdfactsW0 on both pages.
        left, right = (pg.Resources.XObject.PdfactsW1 for pg in (page, other))
        assert left.objgen != right.objgen and left.read_bytes() == right.read_bytes() == DRAW
        local = left.Resources.ExtGState
        outer = page.Resources.ExtGState
        assert local.Edge.objgen == outer.Base.objgen == right.Resources.ExtGState.Edge.objgen
        assert local.Base.objgen == outer.Edge.objgen == right.Resources.ExtGState.Base.objgen
        assert local.Edge.OP is local.Edge.op is enabled and local.Base.OP is False
        space = left.Resources.ColorSpace
        assert space.Ink.objgen == right.Resources.ColorSpace.Ink.objgen
        if group:
            assert space.Ink.objgen == page.obj.Group.CS.objgen
        if fault == "page":
            local.Edge = outer.Edge
        elif fault == "clone":
            local.Edge = doc.make_indirect(q.Dictionary(local.Edge))
        elif fault == "mode":
            local.Edge.OPM = 1
        elif fault == "alpha":
            local.Edge.CA = 0.5
        elif fault == "stroke":
            local.Edge.OP = not enabled
        elif fault == "fill":
            local.Edge.op = not enabled
        elif fault == "art":
            left.write(DRAW.replace(b"1 w", b"2 w"))
        elif fault == "icc":
            space.Ink = doc.make_indirect(q.Array(space.Ink))
        else:
            assert fault is None

    # Feed the exact same repacked bytes to the gate and the writer's reopen check.
    repacked = changed(snapshot(data), alter)
    original = QpdfDocument.write_flattened

    def write(*args):
        return replace(original(*args), data=repacked.data)

    monkeypatch.setattr(QpdfDocument, "write_flattened", write)
    if fault is None:
        gate.verify_placements(data, repacked)
        assert snapshot(data).data == repacked.data
    else:
        with pytest.raises(gate.VerificationError, match="resources"):
            gate.verify_placements(data, repacked)
        failure = "flattened page or resources differ from plan"
        if group and (fault in ("stroke", "fill") or enabled and fault == "mode"):
            failure = "unsupported grouped artwork overprint"
        elif group and fault == "alpha":
            failure = "unverified page transparency group"
        with pytest.raises(p.FlattenFailedError) as refused:
            snapshot(data)
        assert refused.value.detail == failure


def decimal_checkbox(size, vertical):
    rect = b"16 " + size if vertical else size + b" 16"
    box = b"[0 0 20 20.25]" if vertical else b"[0 0 20.25 20]"
    objects = drawings(True, True, DRAW.replace(b"16 16 re", rect + b" re"))
    for number in (40, 41):
        objects[number] = objects[number].replace(b"[0 0 20 20]", box)
    return build(objects, 1)


@pytest.mark.parametrize("vertical", [False, True])
@pytest.mark.parametrize("rounding,trap", [(ROUND_DOWN, False), (ROUND_UP, True)])
def test_exact_overprint_extents_under_caller_decimal_context(vertical, rounding, trap):
    good = decimal_checkbox(b"18.1", vertical)
    outside = decimal_checkbox(b"18.4", vertical)
    with localcontext(prec=2, rounding=rounding, Emin=-1, Emax=1) as ctx:
        ctx.traps[Inexact] = trap
        with pytest.raises(p.FlattenFailedError, match="unsupported grouped artwork overprint"):
            snapshot(outside)
        result = snapshot(good)
        assert result.static_loss.overprint_widgets == (FIRST, SECOND)
        gate.verify_placements(good, result)


@pytest.mark.parametrize("size,expected", [(b"18.1", True), (b"18.25", False), (b"18.4", False)])
@pytest.mark.parametrize("trap", [False, True])
def test_gate_alone_checks_exact_extent(size, expected, trap):
    from static_copy import _outline_program

    with q.open(io.BytesIO(decimal_checkbox(size, False))) as doc:
        source = doc.get_object((40, 0))
        with localcontext(prec=2, rounding=ROUND_DOWN, Emin=0, Emax=0) as ctx:
            ctx.traps[Inexact] = trap
            assert _outline_program(source, b"/Ink", b"/Base", b"/Edge") is expected
