"""Page artifacts with no logical placement, constructed at byte level."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import stream
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_detached_marks import PARAGRAPHS, detached, source

PROPS = b"/Artifact << /MCID 6 >> BDC"
ART = PROPS + b" q 0 g 2 2 4 4 re f Q EMC"
CONTENT = PARAGRAPHS.replace(b"/Span << /MCID 6 >> BDC EMC", ART)


def marked():
    o = detached()
    o[20] = o[20].replace(
        b"/RoleMap << /Section /Sect /BodyText /P /Intro /P >>", b"/RoleMap 59 0 R"
    )
    o[59] = b"<< /Section /Sect /BodyText /P /Intro /P /Artifact /P >>"
    o[58] = b"<< /S /Artifact /Pg 3 0 R /K 6 >>"
    o[6] = stream(CONTENT)
    return o


@pytest.mark.parametrize("packed", [False, True])
def test_preserve_mark_and_binding_without_a_logical_child(packed):
    data = source(marked(), packed)
    result = snapshot(data)
    assert not result.static_loss.isolated_text_slots
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        tree = doc.Root.StructTreeRoot
        row = tree.ParentTree.Nums[1]
        assert tree.RoleMap.Artifact == q.Name.P
        assert row[6].S == q.Name.Artifact and row[6].K == 6
        assert row[6].Pg.objgen == page.objgen
        assert sorted(row[6].keys()) == ["/K", "/Pg", "/S"]
        assert row[2].S == q.Name.Figure and row[5].S == q.Name.Span
        assert [x.S for x in tree.K.K] == [
            q.Name.P,
            q.Name.Form,
            q.Name.Intro,
            q.Name.Link,
            q.Name.Form,
        ]
        assert tree.K.K[4].K.MCID == 7
        assert sum(part.read_bytes().count(ART) for part in page.Contents) == 1


def test_artifact_paint_survives_in_display_and_print(tmp_path, monkeypatch):
    data = source(marked(), False)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"mark": data})
    assert status == 0, (receipt["failures"], receipt["gaps"])
    mode = receipt["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success"
    visual = receipt["visuals"][mode["visual"]]
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            assert not visual[view][str(scale)]["outside"]


@pytest.mark.parametrize(
    "n,old,new",
    [
        (59, b"/Artifact /P", b""),
        (59, b"/Artifact /P", b"/Artifact /Form"),
        (59, b"/Artifact /P", b"/Artifact /Intro"),
        (59, b"/Artifact /P", b"/Artifact /P /P /Sect"),
        (59, b"/Artifact /P", b"/Artifact 63 0 R"),
        (58, b"/Pg 3", b"/Pg 4"),
        (58, b"/K 6", b"/K 5"),
        (58, b"/K 6", b"/K [6]"),
        (58, b"/K 6", b"/K 62 0 R"),
        (58, b"/K 6", b"/K 6 /P 21 0 R"),
        (58, b"/K 6", b"/K 6 /Alt (text)"),
        (58, b"/K 6", b"/K 6 /ActualText ()"),
        (58, b"/K 6", b"/K 6 /C /Body"),
        (58, b"/K 6", b"/K 6 /A null"),
        (58, b"/K 6", b"/K 6 /K 6"),
        (58, b"/Artifact", b"/P"),
        (58, b"/Artifact", b"/Link"),
        (58, b"/Artifact", b"/Annot"),
        (58, b"/Artifact", b"/Form"),
        (58, b"/Artifact", b"/Figure"),
        (31, b"58 0 R", b"58 0 R 58 0 R"),
    ],
)
def test_invalid_detached_owners(n, old, new):
    o = marked()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    if n == 58 and b"62 0 R" in new:
        o[62] = b"6"
    if n == 59 and b"63 0 R" in new:
        o[63] = b"/P"
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o, False))


@pytest.mark.parametrize(
    "replacement",
    [
        b"",
        ART + ART,
        ART.replace(b"/Artifact", b"/P"),
        ART.replace(b"/Artifact", b"/Span"),
        ART.replace(b"6 >>", b"6 /Other 1 >>"),
        ART.replace(b"6 >>", b"6 /MCID 6 >>"),
        ART.replace(b"6 >>", b"6 /ActualText (a) >>"),
        ART.replace(b"6 >>", b"5 >>"),
        ART.replace(b"6 >>", b"6.0 >>"),
    ],
)
def test_require_exclusive_matching_physical_mark(replacement):
    o = marked()
    o[6] = stream(CONTENT.replace(ART, replacement))
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o, False))


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_ordinary_modes_still_refuse(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(source(marked(), False)).add(op).apply()


def test_extra_reference_even_outside_the_live_graph():
    o = marked()
    o[62] = b"[58 0 R]"
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o, True))


def test_reopen_checks_the_actual_tag(monkeypatch):
    write = QpdfDocument.write_flattened
    changed = False

    def tamper(*args):
        nonlocal changed
        answer = write(*args)
        assert answer.data.count(PROPS) == 1
        changed = True
        return replace(
            answer, data=answer.data.replace(PROPS, PROPS.replace(b"/Artifact", b"/BodyText"))
        )

    monkeypatch.setattr(QpdfDocument, "write_flattened", tamper)
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(marked(), False))
    assert changed


def test_direct_map_and_unindexed_artifacts_do_not_consume_slots():
    o = marked()
    o[20] = o[20].replace(b"59 0 R", o.pop(59))
    o[6] = stream(CONTENT + b" /Artifact BMC EMC /Artifact << /Type /Pagination >> BDC EMC")
    data = source(o, False)
    result = snapshot(data)
    gate.verify_placements(data, result)
    assert not result.static_loss.isolated_text_slots


def test_reject_named_property_even_with_the_same_id():
    o = marked()
    o[6] = stream(CONTENT.replace(PROPS, b"/Artifact /Item BDC"))
    o[5] = o[5].replace(b"/ExtGState", b"/Properties << /Item << /MCID 6 >> >> /ExtGState")
    with q.open(io.BytesIO(source(o, False)), attempt_recovery=False) as doc:
        assert doc.pages[0].Resources.Properties.Item.MCID == 6
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o, False))


@pytest.mark.parametrize("bad", [b"/Artifact << /MCID 1 >>", b"/Artifact << /MCID 5 >>"])
def test_do_not_extend_logical_or_detached_paragraph_marks(bad):
    o = marked()
    old = bad.replace(b"/Artifact", b"/P")
    assert old in CONTENT
    o[6] = stream(CONTENT.replace(old, bad))
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o, False))


@pytest.mark.parametrize(
    "old,new",
    [(PROPS, PROPS.replace(b"/Artifact", b"/BodyText")), (b"/Artifact /P", b"/Artifact /X")],
)
def test_gate_rejects_artifact_mark_or_map_substitution(old, new):
    data = source(marked(), False)
    result = snapshot(data)
    assert len(old) == len(new) and result.data.count(old) == 1
    bad = replace(result, data=result.data.replace(old, new))
    with pytest.raises(gate.VerificationError, match="artifact"):
        gate.verify_placements(data, bad)
