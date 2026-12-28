"""Synthetic checkbox drawings with page and local names bound in reverse (#558)."""

from dataclasses import replace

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


def checkboxes(group, enabled):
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
            DRAW,
            b"/Subtype /Form /BBox [0 0 20 20] /Resources << "
            b"/ExtGState << /Base 62 0 R /Edge 63 0 R >> /ColorSpace << /Ink 60 0 R >> >>",
        )
    return build(objects, 1)


def test_grouped_stroke_uses_the_local_state_even_when_the_page_disables_it():
    with pytest.raises(p.FlattenFailedError, match="unsupported grouped artwork overprint"):
        snapshot(checkboxes(group=True, enabled=True))


@pytest.mark.parametrize("group,enabled", [(False, False), (False, True), (True, False)])
@pytest.mark.parametrize("fault", [None, "page", "clone", "mode", "alpha", "stroke", "fill", "icc"])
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
        if group and fault in ("stroke", "fill"):
            failure = "unsupported grouped artwork overprint"
        elif group and fault == "alpha":
            failure = "unverified page transparency group"
        with pytest.raises(p.FlattenFailedError) as refused:
            snapshot(data)
        assert refused.value.detail == failure
