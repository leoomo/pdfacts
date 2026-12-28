"""One synthetic paragraph spans two pages which reuse the same local MCID."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_static_blank import snapshot
from test_flatten_tagged import MARKED, tagged
from test_gate_static_acceptance import end_to_end, gate, sha

SECOND = b"<< /Type /MCR /Pg 4 0 R /MCID 1 >>"


def paragraph(*, branching=False, first=b"1"):
    o = tagged(branching=branching)
    o[21] = o[21].replace(b"23 0 R ", b"")
    o[22] = o[22].replace(b"/K 1", b"/K [" + first + b" " + SECOND + b"]")
    del o[23]
    o[32] = b"[null 22 0 R null]"
    return o


@pytest.mark.parametrize("branching", [False, True])
@pytest.mark.parametrize("first", [b"1", b"<< /Type /MCR /MCID 1 >>"])
def test_page_override_is_local_to_one_mark(branching, first):
    data = build(paragraph(branching=branching, first=first), 1)
    result = snapshot(data)
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        pages = [pg.obj for pg in doc.pages]
        tree = doc.Root.StructTreeRoot
        second_form, owner, link, first_form = tree.K.K
        assert owner.Pg.objgen == pages[0].objgen and str(owner.ActualText) == "Hello"
        inherited, explicit = owner.K
        if first == b"1":
            assert inherited == 1
        else:
            assert inherited.MCID == 1 and "/Pg" not in inherited
        assert explicit.MCID == 1 and explicit.Pg.objgen == pages[1].objgen
        nums = tree.ParentTree.Nums
        assert list(nums)[::2] == [2, 4, 9] and nums[5].objgen == link.objgen
        for row, form, mcid in [(nums[1], first_form.K, 2), (nums[3], second_form.K[0], 3)]:
            assert row[1].objgen == owner.objgen
            assert form.MCID == mcid and row[mcid].S == q.Name.Form
        assert all(pg.Contents[1].read_bytes() == MARKED for pg in pages)


@pytest.mark.parametrize(
    "op", [p.FlattenForms(), p.FlattenForms(mode="strict"), p.FlattenForms(mode="compatible")]
)
def test_ordinary_modes_keep_their_page_rule(op):
    with pytest.raises(p.FlattenFailedError, match="conflicting structure pages"):
        p.EditSession(build(paragraph(), 1)).add(op).apply()


@pytest.mark.parametrize(
    "n,old,new",
    [
        (22, b"/Pg 4", b"/Pg 3"),
        (22, b"/Pg 4", b"/Pg 5"),
        (22, b"/Pg 3", b"/Pg 5"),
        (22, b"/MCID 1", b"/MCID 0"),
        (22, b"/MCID 1", b"/MCID true"),
        (22, b"/MCID", b"/Stm 6 0 R /MCID"),
        (22, b"/MCID", b"/StmOwn 3 0 R /MCID"),
        (22, b"/MCID", b"/Obj 11 0 R /MCID"),
        (22, b"/MCID", b"/Stm null /MCID"),
        (24, b"/S /Form", b"/S /Form /Pg 3 0 R"),
        (26, b"/S /Link", b"/S /Link /Pg 4 0 R"),
        (31, b"22 0 R", b"24 0 R"),
        (32, b"22 0 R", b"24 0 R"),
        (4, b"/StructParents 4", b"/StructParents 2"),
    ],
)
def test_page_override_requires_verified_content(n, old, new):
    o = paragraph()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("page", [3, 4])
def test_both_physical_marks_are_required(page):
    o = paragraph()
    o[page] = o[page].replace(b"6 0 R", b"40 0 R")
    o[40] = stream(b"q Q")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_reorder_even_with_consistent_owners_fails_both_checks(monkeypatch):
    data = build(paragraph(), 1)
    result = snapshot(data)
    with q.open(io.BytesIO(result.data)) as doc:
        owner = doc.Root.StructTreeRoot.K.K[1]
        owner.K = q.Array(reversed(list(owner.K)))
        changed = gate._save_control(doc)
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, replace(result, data=changed))
    original = QpdfDocument.write_flattened

    def reorder(*args):
        return replace(original(*args), data=changed)

    monkeypatch.setattr(QpdfDocument, "write_flattened", reorder)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        snapshot(data)


def test_explicit_page_does_not_change_the_next_integer(tmp_path, monkeypatch):
    o = paragraph(branching=True)
    o[22] = o[22].replace(b"[1 " + SECOND + b"]", b"[" + SECOND + b" 1]")
    data = build(o, 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"spanning": data})
    assert status == 0, (receipt["failures"], receipt["gaps"])
    mode = receipt["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success"
    visual = receipt["visuals"][mode["visual"]]
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = visual[view][str(scale)]
            assert row["pages"] == 2 and row["changed"] == 0
