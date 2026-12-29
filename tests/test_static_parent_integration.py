"""Synthetic coexisting retained, unlisted and page-bound structures (#618)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build
from test_flatten_static_blank import snapshot
from test_flatten_static_link_clicks import mixed_links
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_closed_parents import isolated
from test_static_detached_layout import packed
from test_static_mapped_layout import mapped


def joint(*, click=True):
    o = mapped()
    # Reserve 70..75 for the unlisted branches. The live paragraph
    # already uses 50..53 and the independent role map is at 60.
    closed = isolated()
    for ref in (34, 50, 51, 52, 53, 54, 55):
        value = closed[ref]
        for n in range(50, 56):
            value = value.replace(b"%d 0 R" % n, b"%d 0 R" % (n + 20))
        o[ref if ref == 34 else ref + 20] = value
    o[14] = o[14].replace(b"/Rect", b"/A 62 0 R /Rect")
    o[62] = b"<< /S /URI /URI (https://example.invalid/kept) >>"
    if click:
        o[13] = o[13].replace(b"/Rect", b"/A 61 0 R /Rect")
        o[61] = b"<< /S /URI /URI (private-click\\200) >>"
    return o


@pytest.mark.parametrize("pack", [False, True])
@pytest.mark.parametrize("click", [False, True])
def test_separate_proofs_in_one_document(pack, click):
    o = joint(click=click)
    extra = (60, 70, 71, 72, 73, 74, 75) + ((61,) if click else ())
    data = packed(o, extra=extra) if pack else build(o, 1)
    result = snapshot(data)
    loss = result.static_loss
    assert loss.discarded_parent_entries == loss.discarded_structure_titles == 2
    assert loss.detached_layout_paragraphs == loss.discarded_unlisted_links == 1
    assert loss.retained_links == 2
    assert b"private-" not in result.data
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        tree = copy.Root.StructTreeRoot
        assert bytes(copy.pages[0].obj.Annots[1].A.URI) == b"https://example.invalid/kept"
        link = copy.pages[0].obj.Annots[0]
        assert link.StructParent == 9 and "/A" not in link and bytes(link.Contents) == b"First"
        assert tree.K.K[3].K.Obj.objgen == link.objgen
        nums = tree.ParentTree.Nums
        assert list(nums)[::2] == [2, 4, 9] and tree.ParentTreeNextKey == 12
        para = nums[1][2].P
        assert para.S == q.Name.CopyText and tree.RoleMap.CopyText == q.Name.P
        assert para.A.TextAlign == q.Name.Center and para.P.S == q.Name.BookSection
        assert not copy.get_warnings()
    gate.verify_placements(data, result)
    assert loss.discarded_link_actions == int(click)


@pytest.mark.parametrize(
    "ref,old,new",
    [
        (70, b"71 0 R", b"51 0 R"),
        (70, b"72 0 R", b"53 0 R"),
        (31, b"50 0 R", b"71 0 R"),
        (73, b"74 0 R", b"13 0 R"),
        (74, b"75 0 R", b"61 0 R"),
        (13, b"61 0 R", b"75 0 R"),
        (51, b"53 0 R", b"61 0 R"),
        (60, b"/CopyText /P", b"/CopyText /Link"),
    ],
)
def test_no_cross_ownership(ref, old, new):
    o = joint()
    assert old in o[ref]
    o[ref] = o[ref].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("click", [False, True])
def test_joint_inert_replay(tmp_path, monkeypatch, click):
    data = build(joint(click=click), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"joint": data})
    mode = receipt["inputs"][sha(data)]["modes"]["static"]
    assert status == 0 and receipt["full acceptance"] and mode["outcome"] == "success"
    assert mode["loss"]["discarded_link_actions"] == int(click)
    assert mode["loss"]["discarded_unlisted_links"] == 1
    assert "private-" not in repr(receipt)
    for view in ("scales", "print scales"):
        rows = receipt["visuals"][mode["visual"]][view]
        assert all(rows[str(s)]["changed"] == 0 for s in gate.SCALES)


@pytest.mark.parametrize("click", [False, True])
def test_joint_disclosure_matches_reopened_copy(tmp_path, capsys, click):
    from test_gate_static_json import invoke

    data = build(joint(click=click), 1)
    source, copy = tmp_path / "private-original", tmp_path / "private-result"
    source.write_bytes(data)
    report = invoke(capsys, (source, copy), 0, create=True)
    assert source.read_bytes() == data
    assert invoke(capsys, (source, copy), 0) == dict(report, outcome="verified")
    assert report["loss"]["retained_links"] == 2
    assert report["loss"]["discarded_parent_entries"] == 2
    assert report["loss"]["discarded_structure_titles"] == 2
    assert report["loss"]["discarded_unlisted_links"] == 1
    assert report["loss"]["detached_layout_paragraphs"] == 1
    assert len(report["warnings"]) == 3 + int(click)
    assert all(term not in repr(report) for term in ("example.invalid", "First", "CopyText"))
    assert report["loss"]["discarded_link_actions"] == int(click)


@pytest.mark.parametrize("make_form", [mixed_links, joint])
def test_swapped_click_receipts_cannot_pass_on_counts(monkeypatch, make_form):
    write = QpdfDocument.write_flattened

    def change(*args):
        written = write(*args)
        nav = written.static.navigation
        assert len(nav.bindings) == len(nav.discarded_link_actions) == 1
        swap = nav._replace(
            bindings=nav.discarded_link_actions, discarded_link_actions=nav.bindings
        )
        return replace(written, static=replace(written.static, navigation=swap))

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(make_form(), 1))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/Contents (First)", b"/Contents (Other)"),
        (b"/TextAlign /Center", b"/TextAlign /Start "),
        (b"/CopyText /P", b"/CopyText /H"),
    ],
)
def test_link_projection_preserves_every_other_attribute(old, new):

    data = build(joint(), 1)
    result = snapshot(data)
    assert result.data.count(old) == 1
    assert len(old) == len(new)
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, replace(result, data=result.data.replace(old, new)))
