"""Existing text marked as both artifact and logical content, built from bytes."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_static_blank import snapshot
from test_flatten_tagged import MARKED, tagged
from test_gate_static_acceptance import end_to_end, gate, sha

TAG = b"/Artifact << /MCID 2 >> BDC"
SHOW = b"0 Tc 1 0 0 1 62 76 Tm (sample) Tj"
TEXT = b"BT /F1 8 Tf " + TAG + b" " + SHOW + b" EMC ET"
PAGE = MARKED + b" " + TEXT


def conflict():
    # Physical order 1, 2. Logical order 2, 1, with the other page first.
    o = tagged(branching=True)
    o[4] = o[4].replace(b"/Contents 6", b"/Contents 40")
    o[40] = stream(MARKED)
    o[5] = o[5].replace(b"/XObject", b"/Font << /F1 41 0 R >> /XObject")
    o[41] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    o[6] = stream(PAGE)
    o[22] = b"<< /S /Part /P 21 0 R /Pg 3 0 R /K [2 1] >>"
    o[31] = b"[null 22 0 R 22 0 R]"
    return o


def encode(o, packed):
    if not packed:
        return build(o, 1)
    o = o.copy()
    o[42], o[43] = o.pop(7), o.pop(8)
    o[3] = o[3].replace(b"7 0 R", b"42 0 R")
    o[5] = o[5].replace(b"8 0 R", b"43 0 R")
    members = [(n, o.pop(n)) for n in (20, 21, 22, 30, 31, 33, 34)]
    return build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


@pytest.mark.parametrize("packed", [False, True])
def test_logical_artifact_retains_slot_and_original_page_bytes(packed):
    data = encode(conflict(), packed)
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.static_loss.logical_artifacts == 1
    assert result.static_loss.unowned_artifacts == result.static_loss.isolated_text_slots == 0
    assert "sample" not in repr(result.static_loss)
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        tree = doc.Root.StructTreeRoot
        owner = tree.K.K[2]
        assert owner.P.objgen == tree.K.objgen and owner.Pg.objgen == page.objgen
        assert owner.S == q.Name.Part and list(owner.K) == [2, 1]
        assert tree.ParentTree.Nums[0] == page.StructParents == 2
        row = tree.ParentTree.Nums[1]
        assert len(row) == 4 and row[0] is None
        assert row[1].objgen == row[2].objgen == owner.objgen
        assert row[3].objgen == tree.K.K[4].objgen and row[3].K.MCID == 3
        assert page.Contents[1].read_raw_bytes() == PAGE


def test_separate_pages_and_multiple_conflicts():
    o = conflict()
    o[6] = stream(PAGE + b" " + TEXT.replace(b"MCID 2", b"MCID 0"))
    o[31] = o[31].replace(b"null", b"22 0 R")
    o[22] = o[22].replace(b"[2 1]", b"[2 0 1]")
    o[23] = b"<< /S /Part /P 21 0 R /Pg 4 0 R /K 1 >>"
    o[40] = stream(TEXT.replace(b"MCID 2", b"MCID 1"))
    data = build(o, 1)
    result = snapshot(data)
    assert result.static_loss.logical_artifacts == 3
    gate.verify_placements(data, result)


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_ordinary_modes_still_refuse(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError, match="unexpected or repeated"):
        p.EditSession(build(conflict(), 1)).add(op).apply()


@pytest.mark.parametrize(
    "n,old,new",
    [
        (22, b"/Part", b"/P"),
        (22, b"/Part", b"/Intro"),
        (22, b"/Part", b"/Artifact"),
        (22, b"/Part", b"/Part /NS << >>"),
        (20, b"/Intro /P", b"/Part /P"),
        (20, b"/Intro /P", b"/Artifact /P"),
        (22, b"/Pg 3", b"/Pg 4"),
        (22, b"/P 21", b"/P 20"),
        (22, b"[2 1]", b"[2 1 2]"),
        (22, b"[2 1]", b"[2.0 1]"),
        (22, b"[2 1]", b"[44 0 R 1]"),
        (22, b"[2 1]", b"[<< /Type /MCR /MCID 2 >> 1]"),
        (31, b"22 0 R]", b"23 0 R]"),
        (31, b"22 0 R]", b"null]"),
        (21, b"22 0 R", b"22 0 R 22 0 R"),
    ],
)
def test_unproved_owner(n, old, new):
    o = conflict()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    if b"44 0 R" in new:
        o[44] = b"2"
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, True))


@pytest.mark.parametrize("target", [20, 21, 22, 30, 31, 33])
def test_dormant_alias_on_either_path(target):
    o = conflict()
    o[45] = b"<< /Other [%d 0 R] >>" % target
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "bad",
    [
        TEXT + b" " + TEXT,
        TEXT + b" /P << /MCID 2 >> BDC EMC",
        TEXT.replace(b"MCID 2", b"MCID 3"),
        TEXT.replace(b"MCID 2", b"MCID 2.0"),
        TEXT.replace(b"MCID 2", b"MCID 44 0 R"),
        TEXT.replace(b"MCID 2", b"MCID 1"),
        TEXT.replace(b"MCID 2", b"MCID 2 /MCID 2"),
        TEXT.replace(b"MCID 2", b"MCID 2 /ActualText ()"),
        TEXT.replace(TAG, b"/Artifact /Item BDC"),
        TEXT.replace(SHOW, b""),
        TEXT.replace(SHOW, b"() Tj"),
        TEXT.replace(SHOW, b"42 Tj"),
        TEXT.replace(SHOW, b"[25 ()] TJ"),
        TEXT.replace(SHOW, b"/P BMC (other) Tj EMC"),
        TAG + b" 0 0 2 2 re f EMC",
    ],
)
def test_unproved_physical_use(bad):
    o = conflict()
    o[5] = o[5].replace(b"/Font <<", b"/Properties << /Item << /MCID 2 >> >> /Font <<")
    o[44] = b"2"
    o[6] = stream(MARKED + b" " + bad)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/K [ 2 1 ]", b"/K [ 1 2 ]"),
        (b"/Artifact", b"/BodyText"),
        (b"(sample)", b"(change)"),
        (b"/S /Part", b"/S /Sect"),
        (b"/MCID 2 >> BDC", b"/MCID 1 >> BDC"),
    ],
)
def test_saved_substitutions_fail_both_checks(monkeypatch, old, new):
    data = build(conflict(), 1)
    result = snapshot(data)
    assert result.data.count(old) == 1 and len(old) == len(new)
    altered = result.data.replace(old, new)
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, replace(result, data=altered))
    write = QpdfDocument.write_flattened

    def change(*args):
        return replace(write(*args), data=altered)

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


@pytest.mark.parametrize("wrong", [0, 2, True, -1])
def test_checked_count(monkeypatch, wrong):
    data = build(conflict(), 1)
    result = snapshot(data)
    if type(wrong) is bool or wrong < 0:
        with pytest.raises(TypeError if type(wrong) is bool else ValueError):
            replace(result.static_loss, logical_artifacts=wrong)
    else:
        with pytest.raises(gate.VerificationError, match="artifact"):
            gate.verify_placements(
                data,
                replace(result, static_loss=replace(result.static_loss, logical_artifacts=wrong)),
            )
    write = QpdfDocument.write_flattened

    def change(*args):
        written = write(*args)
        return replace(written, static=replace(written.static, logical_artifacts=wrong))

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


def test_disclose_in_acceptance_and_review(tmp_path, monkeypatch, capsys):
    import static_review

    data = build(conflict(), 1)
    status, report = end_to_end(tmp_path, monkeypatch, {"conflict": data})
    assert status == 0, (report["failures"], report["gaps"])
    mode = report["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success" and mode["loss"]["logical_artifacts"] == 1
    assert static_review.review(data, snapshot(data).data) == 0
    output = capsys.readouterr().out
    assert "logical_artifacts 1" in output and "may skip" in output and "sample" not in output


@pytest.mark.parametrize(
    "change", ["indirect integer", "dormant alias", "remapped", "namespace", "indirect array"]
)
def test_gate_rechecks_source_bindings_independently(change):
    o = conflict()
    result = snapshot(build(o, 1))
    if change == "indirect integer":
        o[22] = o[22].replace(b"[2 1]", b"[45 0 R 1]")
        o[45] = b"2"
    elif change == "dormant alias":
        o[45] = b"[22 0 R]"
    elif change == "remapped":
        o[20] = o[20].replace(b"/Intro /P", b"/Part /P")
    elif change == "namespace":
        o[20] = o[20].replace(b"/RoleMap", b"/Namespaces [] /RoleMap")
    else:
        o[22] = o[22].replace(b"[2 1]", b"45 0 R")
        o[45] = b"[2 1]"
    data = encode(o, True)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)
    with pytest.raises(gate.VerificationError, match="artifact"):
        gate.verify_placements(data, result)


def test_same_count_on_different_logical_path_is_not_the_plan(monkeypatch):
    first = conflict()
    second = first.copy()
    second[21] = second[21].replace(b"23 0 R 24 0 R 22 0 R", b"22 0 R 24 0 R 23 0 R")
    data = build(first, 1)
    other = snapshot(build(second, 1))
    assert other.static_loss.logical_artifacts == 1
    with pytest.raises(gate.VerificationError, match="logical artifact positions"):
        gate.verify_placements(data, other)
    write = QpdfDocument.write_flattened

    def change(*args):
        return replace(write(*args), data=other.data)

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


def test_unlinked_widget_and_artifact_array_text():
    o = conflict()
    for number, key in ((11, 8), (12, 7)):
        o[number] = o[number].replace(b"/StructParent %d " % key, b"")
    o[21] = o[21].replace(b"24 0 R ", b"").replace(b" 25 0 R", b"")
    del o[24], o[25]
    o[34] = b"<< /Limits [9 9] /Nums [9 26 0 R] >>"
    o[6] = stream(PAGE.replace(b"(sample) Tj", b"[(abc) 15 (xyz)] TJ"))
    data = build(o, 1)
    result = snapshot(data)
    assert result.static_loss.logical_artifacts == 1 and result.static_loss.unlinked_widgets == 2
    gate.verify_placements(data, result)


def test_unrelated_logical_part_does_not_count():
    o = conflict()
    o[6] = stream(PAGE.replace(b"/Artifact", b"/P"))
    data = build(o, 1)
    result = snapshot(data)
    assert result.static_loss.logical_artifacts == 0
    gate.verify_placements(data, result)
