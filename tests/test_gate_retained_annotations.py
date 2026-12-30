"""Constructed links and structure-only annotations after widget removal."""

from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_strikeout import flatten, strikeout
from test_flatten_tagged import tagged
from test_gate_retained_resources import changed
from test_gate_static_acceptance import gate


@pytest.mark.parametrize("mode", ["strict", "compatible", "static"])
@pytest.mark.parametrize(
    "fault", ["target", "clone", "page", "parent", "extra", "order", "deleted"]
)
def test_retained_link_keeps_its_logical_slot_and_parent(mode, fault):
    data = build(tagged(branching=True), 1)
    result = flatten(data, mode)
    # The number tree is flattened, widgets disappear and the first link
    # moves within /Annots. It still occupies the fourth logical position.
    gate.verify_placements(data, changed(result, lambda doc: None))

    def change(doc):
        tree = doc.Root.StructTreeRoot
        link = tree.K.K[3]
        ref = link.K
        page = doc.pages[0].obj
        assert ref.Obj.objgen == page.Annots[0].objgen
        assert tree.ParentTree.Nums[4] == 9
        if fault == "target":
            ref.Obj = page.Annots[1]
        elif fault == "clone":
            ref.Obj = doc.make_indirect(q.Dictionary(dict(ref.Obj.items())))
        elif fault == "page":
            ref.Pg = doc.pages[1].obj
        elif fault == "parent":
            tree.ParentTree.Nums[5] = tree.K.K[0]
        elif fault == "extra":
            tree.ParentTree.Nums.extend([10, link])
        elif fault == "order":
            page.Annots = q.Array([page.Annots[1], page.Annots[0]])
        else:
            link.K = q.Dictionary()

    with pytest.raises(gate.VerificationError, match="annotation|reading metadata"):
        gate.verify_placements(data, changed(result, change))


@pytest.mark.parametrize("mode", ["compatible", "static"])
@pytest.mark.parametrize("fault", ["popup", "artwork", "parent", "page", "listed_popup", "author"])
def test_structure_only_annotation_keeps_its_popup_and_artwork(mode, fault):
    data = build(strikeout(compressed=True), 1)
    result = flatten(data, mode)
    gate.verify_placements(data, changed(result, lambda doc: None))

    def change(doc):
        note = doc.Root.StructTreeRoot.K.K[1].K[0].Obj
        assert note.Popup.Parent.objgen == note.objgen
        if fault == "listed_popup":
            doc.pages[1].obj.Annots = q.Array([note.Popup])
        elif fault == "author":
            note.T = q.String("Changed")
        elif fault == "popup":
            note.Popup.Open = True
        elif fault == "artwork":
            note.AP.N.write(b"q Q")
        elif fault == "parent":
            note.Popup.Parent = doc.pages[0].obj.Annots[0]
        else:
            doc.pages[0].obj.Annots.append(note)

    with pytest.raises(gate.VerificationError, match="annotation|reading metadata"):
        gate.verify_placements(data, changed(result, change))


@pytest.mark.parametrize("mode", ["default", "strict", "compatible", "static"])
def test_repeatable_wrong_parent_fails_after_navigation_matches(monkeypatch, mode):
    data = build(tagged(), 1)

    def wrong_parent(doc):
        tree = doc.Root.StructTreeRoot
        tree.ParentTree.Nums[5] = tree.K.K[0]

    result = changed(flatten(data, "strict" if mode == "default" else mode), wrong_parent)
    monkeypatch.setattr(p.EditSession, "apply", lambda self: result)
    record = gate.run_mode(data, mode)
    assert record["outcome"] == "success"
    assert record["verifications"] == ["placement check failed: wrong annotation parent"]


@pytest.mark.parametrize("make,expected", [(strikeout, 1), (tagged, 0)])
def test_hidden_annotation_receipt_matches_the_original_and_copy(make, expected):
    data = build(make(), 1)
    result = flatten(data, "static")
    record = gate.run_mode(data, "static")
    assert record["verifications"] == []
    assert record["loss"]["retained_strikeouts"] == expected
    # The in-memory copy retains author metadata. Public evidence excludes it.
    assert record.pop("_data") == result.data
    assert "Author" not in repr(record)
    assert "Author" not in repr(result.static_loss)
    wrong = replace(result.static_loss, retained_strikeouts=1 - expected)
    with pytest.raises(gate.VerificationError, match="hidden annotation count"):
        gate.verify_placements(data, replace(result, static_loss=wrong))


@pytest.mark.parametrize("count,error", [(False, TypeError), (-1, ValueError), (2, ValueError)])
def test_static_strikeout_count_is_zero_or_one(count, error):
    with pytest.raises(error):
        replace(flatten(build(tagged(), 1), "static").static_loss, retained_strikeouts=count)
