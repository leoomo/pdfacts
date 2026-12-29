"""Synthetic, independently owned records in a tagged form's parent index."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream
from test_flatten_static_blank import snapshot
from test_flatten_tagged import tagged
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_logical_artifacts import encode


def isolated(*, titles=True, link=True):
    o = tagged(branching=True)
    records = b""
    if titles:
        records += b" 10 50 0 R"
        o[50] = b"[null 51 0 R null 52 0 R]"
        o[51] = b"<< /S /P /T () >>"
        o[52] = b"<< /S /Intro /T () >>"
    if link:
        records += b" 11 53 0 R"
        o[53] = b"<< /S /Link /K << /Type /OBJR /Obj 54 0 R >> /Lang (en) >>"
        o[54] = (
            b"<< /Type /Annot /Subtype /Link /StructParent 11 /A 55 0 R /H /N "
            b"/BS << /Type /Border /W 0 /S /S >> /Border [0 0 0] /Rect [1 1 4 3] "
            b"/QuadPoints [1 3 4 3 1 1 4 1] /Contents (private-note) >>"
        )
        o[55] = b"<< /S /URI /IsMap false /URI (https://example.invalid/private-url) >>"
    o[34] = (
        o[34]
        .replace(b"7 9]", b"7 11]" if link else b"7 10]")
        .replace(b"26 0 R]", b"26 0 R" + records + b"]")
    )
    return o


@pytest.mark.parametrize("titles,link", [(True, True), (False, True), (True, False)])
@pytest.mark.parametrize("packed", [True, False])
def test_closed_entries_removed_and_receipted(titles, link, packed):
    data = encode(isolated(titles=titles, link=link), packed)
    result = snapshot(data)
    loss = result.static_loss
    assert loss.discarded_parent_entries == int(link) + int(titles)
    assert loss.discarded_structure_titles == 2 * int(titles)
    assert loss.discarded_unlisted_links == int(link)
    assert not result.removed_actions and "private-" not in repr(loss)
    assert b"private-" not in result.data
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        assert list(tree.ParentTree.Nums)[::2] == [2, 4, 9]
        assert tree.ParentTreeNextKey == 12 and not doc.get_warnings()
    gate.verify_placements(data, result)


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_other_modes_refuse(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(isolated(), 1)).add(op).apply()


@pytest.mark.parametrize(
    "ref,old,new",
    [
        (50, b"null", b"72 0 R"),
        (50, b"52 0 R", b"51 0 R"),
        (50, b"52 0 R", b"22 0 R"),
        (51, b"/P ", b"/JavaScript "),
        (51, b"/P ", b"/#2341 "),
        (51, b"/P ", b"/P#2FT "),
        (51, b"/P ", b"/P#00 "),
        (51, b"/P ", b"/#FF "),
        (51, b"/T ()", b"/T (actual title)"),
        (51, b"/T ()", b"/T () /Pg 3 0 R"),
        (51, b"/T ()", b"/T () /K null"),
        (53, b"/Lang", b"/Pg 3 0 R /Lang"),
        (53, b"/OBJR", b"/MCR"),
        (54, b"Parent 11", b"Parent 10"),
        (54, b"/H /N", b"/H /N /P 3 0 R"),
        (54, b"/H /N", b"/H /N /AA << >>"),
        (54, b"/H /N", b"/H /N /AP << >>"),
        (54, b"/H /N", b"/H /N /Dest [3 0 R /Fit]"),
        (54, b"/W 0", b"/W 1"),
        (55, b"false", b"true"),
        (55, b"/IsMap", b"/Next 55 0 R /IsMap"),
        (55, b"https://", b"other:"),
        (34, b"10 50", b"+10 50"),
        (34, b"7 11]", b"7 +11]"),
        (3, b"Parents 2", b"Parents +2"),
        (20, b"NextKey 12", b"NextKey +12"),
        (11, b"Parent 8", b"Parent +8"),
    ],
)
def test_reject_unproved_records(ref, old, new):
    o = isolated()
    assert old in o[ref]
    o[ref] = o[ref].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("ref", [30, 33, 34, 50, 51, 52, 53, 54, 55])
def test_dormant_edge_prevents_removal(ref):
    o = isolated()
    o[70] = b"<< /Dormant [<< /Alias %d 0 R >>] >>" % ref
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_wrong_counts_fail_verification():
    data = build(isolated(), 1)
    result = snapshot(data)
    for changes in (
        dict(discarded_structure_titles=1),
        dict(discarded_parent_entries=3),
        dict(discarded_unlisted_links=0),
    ):
        loss = replace(result.static_loss, **changes)
        with pytest.raises(gate.VerificationError):
            gate.verify_placements(data, replace(result, static_loss=loss))


def test_closed_records_do_not_reach_rendering_controls(tmp_path, monkeypatch):
    data = build(isolated(), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"isolated": data})
    mode = receipt["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success" and status == 0 and receipt["full acceptance"]
    assert mode["loss"]["discarded_structure_titles"] == 2
    assert mode["loss"]["discarded_unlisted_links"] == 1
    assert "private-" not in repr(receipt)
    for view in ("scales", "print scales"):
        rows = receipt["visuals"][mode["visual"]][view]
        assert all(rows[str(s)]["changed"] == 0 for s in gate.SCALES)


def test_packed_private_titles():
    o = isolated()
    o[52] = b"<< /S /R#C3#A9sum#C3#A9 /T () >>"
    o[42], o[43] = o.pop(7), o.pop(8)
    o[3] = o[3].replace(b"7 0 R", b"42 0 R")
    o[5] = o[5].replace(b"8 0 R", b"43 0 R")
    members = [(n, o.pop(n)) for n in (30, 34, 50, 51, 52, 53, 54, 55)]
    data = build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )
    result = snapshot(data)
    assert result.static_loss.discarded_structure_titles == 2
    gate.verify_placements(data, result)


@pytest.mark.parametrize("change", ["index", "dormant", "counts"])
def test_reopen_protects_removal(monkeypatch, change):
    data = build(isolated(), 1)
    result = snapshot(data)
    if change == "index":
        assert result.data.count(b"/ParentTreeNextKey 12") == 1
        altered = result.data.replace(b"/ParentTreeNextKey 12", b"/ParentTreeNextKey 13")
    elif change == "dormant":
        # Insert a valid, unreferenced title object in the saved xref.
        prefix, table = result.data.split(b"\nxref\n")
        first, rest = table.split(b"\n", 1)
        n = int(first.split()[1])
        entry = b"%010d 00000 n \n" % (len(prefix) + 1)
        prefix += b"\n%d 0 obj\n<< /S /P /T () >>\nendobj" % n
        rest = rest.replace(b"trailer", entry + b"trailer", 1)
        rest = rest.replace(b"/Size %d" % n, b"/Size %d" % (n + 1))
        altered = (
            prefix
            + b"\nxref\n0 %d\n" % (n + 1)
            + rest.split(b"startxref")[0]
            + b"startxref\n%d\n%%%%EOF\n" % (len(prefix) + 1)
        )
        with q.open(io.BytesIO(altered), attempt_recovery=False) as doc:
            assert doc.get_object(n, 0).S == q.Name.P and not doc.get_warnings()
    if change != "counts":
        with pytest.raises(gate.VerificationError):
            gate.verify_placements(data, replace(result, data=altered))
    write = QpdfDocument.write_flattened

    def corrupt(*args):
        written = write(*args)
        if change == "counts":
            return replace(written, static=replace(written.static, discarded_structure_titles=1))
        return replace(written, data=altered)

    monkeypatch.setattr(QpdfDocument, "write_flattened", corrupt)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


def test_cli_discloses_only_counts(tmp_path, capsys):
    from test_gate_static_json import invoke

    source, copy = tmp_path / "private-original", tmp_path / "private-copy"
    source.write_bytes(build(isolated(), 1))
    result = invoke(capsys, (source, copy), 0, create=True)
    assert result["loss"]["discarded_parent_entries"] == 2
    assert result["loss"]["discarded_structure_titles"] == 2
    assert result["loss"]["discarded_unlisted_links"] == 1
    assert any("Unlisted links" in item for item in result["warnings"])
    assert any("reading index" in item for item in result["warnings"])
