"""Synthetic parent indexes with the same associations in different storage orders."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

from synthetic.builder import build
from test_flatten_static_blank import snapshot
from test_flatten_tagged import tagged
from test_gate_static_acceptance import gate


def nested():
    objects = tagged(branching=True)
    objects[30] = b"<< /Limits [2 9] /Kids [35 0 R] >>"
    objects[35] = b"<< /Limits [2 9] /Kids [33 0 R 34 0 R] >>"
    return objects


@pytest.mark.parametrize(
    "obj,old,new",
    [
        (30, b"[2 9]", b"[2 8]"),
        (33, b"/Limits [2 4]", b""),
        (33, b"[2 4]", b"[2 4.0]"),
        (33, b"[2 4]", b"[2 4 5]"),
        (33, b"2 31 0 R 4 32 0 R", b"4 32 0 R 2 31 0 R"),
        (34, b"[7 9]", b"[4 9]"),
        (35, b"[2 9]", b"[2 10]"),
        (35, b"33 0 R 34 0 R", b"34 0 R 33 0 R"),
        (35, b"34 0 R", b"35 0 R"),
        (35, b"34 0 R", b"33 0 R"),
        (35, b"/Kids", b"/Other true /Kids"),
        (35, b"33 0 R", b"<< /Limits [2 4] /Nums [2 31 0 R 4 32 0 R] >>"),
        (20, b"NextKey 12", b"NextKey 9"),
        (20, b"NextKey 12", b"NextKey 2147483648"),
    ],
)
def test_independent_source_index(obj, old, new):
    objects = nested()
    answer = snapshot(build(objects, 1))
    assert old in objects[obj]
    objects[obj] = objects[obj].replace(old, new)
    with pytest.raises(gate.VerificationError, match="parent"):
        gate.verify_placements(build(objects, 1), answer)


@pytest.mark.parametrize("change", ["control", "order", "bounds", "empty", "member"])
def test_repacked_flat_copy(change):
    data = build(nested(), 1)
    answer = snapshot(data)
    with q.open(io.BytesIO(answer.data), inherit_page_attributes=False) as doc:
        tree = doc.Root.StructTreeRoot
        index = tree.ParentTree
        nums = list(index.Nums)
        assert nums[::2] == [2, 4, 9]
        if change == "order":
            index.Nums = q.Array(nums[2:4] + nums[:2] + nums[4:])
        elif change == "bounds":
            index.Limits = q.Array([2, 8])
        elif change in ("empty", "member"):
            row = doc.make_indirect(q.Array([None, tree.K if change == "member" else None]))
            index.Nums = q.Array([*nums, 10, row])
        repacked = replace(answer, data=gate._save_control(doc))
    if change == "control":
        gate.verify_placements(data, repacked)
    else:
        reason = "unmatched annotation entry" if change in ("empty", "member") else "parent"
        with pytest.raises(gate.VerificationError, match=reason):
            gate.verify_placements(data, repacked)


@pytest.mark.parametrize("depth", [16, 17])
def test_parent_depth_below_root(depth):
    objects = tagged(branching=True)
    for level in range(1, depth):
        n = 40 + level
        objects[n] = objects[30].replace(b"/Kids", b"/Limits [2 9] /Kids")
        objects[30] = b"<< /Kids [%d 0 R] >>" % n
    data = build(objects, 1)
    if depth == 16:
        gate.verify_placements(data, snapshot(data))
    else:
        with pytest.raises(gate.VerificationError, match="ambiguous parent tree"):
            gate.verify_placements(data, snapshot(build(tagged(), 1)))


@pytest.mark.parametrize("last", [2047, 2048])
def test_saved_parent_key_budget_before_matching_rows(last):
    data = build(tagged(), 1)
    answer = snapshot(data)
    with q.open(io.BytesIO(answer.data), inherit_page_attributes=False) as doc:
        tree = doc.Root.StructTreeRoot
        tree.ParentTreeNextKey = last + 1
        tree.ParentTree.Nums = q.Array(part for i in range(last + 1) for part in (i, q.Array()))
        altered = replace(answer, data=gate._save_control(doc))
    reason = "wrong number of page marks" if last == 2047 else "excessive saved parent tree"
    with pytest.raises(gate.VerificationError, match=reason):
        gate.verify_placements(data, altered)
