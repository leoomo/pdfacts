"""Synthetic hidden review information and print-sensitive checkbox artwork (#571)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_strikeout import LINE, strikeout
from test_gate_static_acceptance import gate
from test_static_ink_bindings import DRAW, FIRST, SECOND, drawings


def reviewed(group=True, enabled=True):
    # Both fixtures extend the same two-page tagged form. Add the marked span,
    # its tree entries and the closed annotation pair to the checkbox version.
    objects = drawings(group, enabled)
    note = strikeout()
    for number in (7, 21, 31, 34, 35, 36, 37, 38):
        objects[number] = note[number]
    # The entire graph must meet the stricter retained annotation spelling rules.
    for number in (11, 12):
        objects[number] = objects[number].replace(b"/Light#20blue", b"/Yes")
    return objects


@pytest.mark.parametrize("group", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_review_and_print_disclosures_are_independent(group, enabled):
    data = build(reviewed(group, enabled), 1)
    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    loss = result.static_loss
    assert loss.retained_strikeouts == 1
    assert loss.overprint_widgets == ((FIRST, SECOND) if enabled else ())
    assert "Author" not in repr(loss)
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data)) as doc:
        assert "/AcroForm" not in doc.Root
        page, other = doc.pages
        assert [a.Subtype for a in page.Annots] == [q.Name.Link, q.Name.Link]
        assert "/Annots" not in other
        tree = doc.Root.StructTreeRoot
        owner = tree.K.K[1]
        assert owner.objgen == tree.ParentTree.Nums[7].objgen
        mark = owner.K[0].Obj
        assert mark.Popup.Parent.objgen == mark.objgen and mark.Popup.Open is False
        assert bytes(mark.T) == b"Author" and mark.AP.N.read_bytes() == LINE
        for pg in (page, other):
            drawing = pg.Resources.XObject.PdfactsW1
            assert drawing.read_bytes() == DRAW
            assert drawing.Resources.ExtGState.Edge.OP is enabled
    for wrong, reason in [
        (replace(loss, retained_strikeouts=0), "hidden annotation count"),
        (replace(loss, overprint_widgets=(FIRST,)), "wrong overprint widgets"),
    ]:
        with pytest.raises(gate.VerificationError, match=reason):
            gate.verify_placements(data, replace(result, static_loss=wrong))


@pytest.mark.parametrize(
    "number,old,new",
    [
        (37, b"/Parent 36 0 R", b"/Parent 11 0 R"),
        (40, b"/Edge gs", b"/Base gs"),
        (12, b"/Yes", b"/Light#20blue"),
    ],
)
def test_one_valid_feature_cannot_excuse_the_other(number, old, new):
    objects = reviewed()
    assert old in objects[number]
    objects[number] = objects[number].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(objects, 1)).add(p.FlattenForms(mode="static")).apply()


@pytest.mark.parametrize("mode", ["default", "strict", "compatible"])
def test_other_modes_still_refuse_the_combination(mode):
    op = p.FlattenForms() if mode == "default" else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(reviewed(), 1)).add(op).apply()
