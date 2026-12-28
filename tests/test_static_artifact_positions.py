"""Synthetic painted artifacts at literal null parent positions (#535)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_static_blank import snapshot
from test_flatten_tagged import MARKED
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_artifact_ownership import ART, CONTENT, PROPS, marked
from test_static_detached_marks import source
from test_static_pipeline import nested


def holes():
    o = marked()
    o[31] = o[31].replace(b"58 0 R", b"null")
    o[58] = b"<< >>"
    return o


@pytest.mark.parametrize("packed", [False, True])
def test_linked_widget_appends_after_trailing_artifact(packed):
    data = source(holes(), packed)
    result = snapshot(data)
    assert result.static_loss.unowned_artifacts == 1
    assert result.static_loss.isolated_text_slots == 0
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        row = tree.ParentTree.Nums[1]
        assert len(row) == 8 and row[0] is row[6] is None
        assert tree.K.K[4].K.MCID == 7 and row[7].objgen == tree.K.K[4].objgen
        assert sum(part.read_bytes().count(ART) for part in doc.pages[0].Contents) == 1


def test_page_local_id_with_separate_owned_artifact():
    o = marked()
    extra = ART.replace(b"MCID 6", b"MCID 0")
    o[6] = stream(CONTENT + b" " + extra)
    o[53] = stream(MARKED + b" " + extra)
    data = source(o, True)
    answer = snapshot(data)
    assert answer.static_loss.unowned_artifacts == 2
    gate.verify_placements(data, answer)


def test_unlinked_direct_rows_in_display_and_print(tmp_path, monkeypatch):
    o = nested()
    o[22] = o[22].replace(b">>", b"/Artifact /P >>")
    o[20] = o[20].replace(b"[21 0 R]", b"[21 0 R null null]")
    o[4] = stream(b"/P << /MCID 0 >> BDC EMC " + ART.replace(b"MCID 6", b"MCID 1"))
    data = build(o, 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"mark": data})
    assert status == 0, (receipt["failures"], receipt["gaps"])
    mode = receipt["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success"
    assert mode["loss"]["unowned_artifacts"] == 1
    assert mode["loss"]["unlinked_widgets"] == 3
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            assert not receipt["visuals"][mode["visual"]][view][str(scale)]["outside"]


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_ordinary_modes_do_not_accept_holes(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(source(holes(), False)).add(op).apply()


@pytest.mark.parametrize(
    "bad",
    [
        ART + ART,
        ART.replace(b"/Artifact", b"/P"),
        ART.replace(b"6 >>", b"7 >>"),
        ART.replace(b"6 >>", b"5 >>"),
        ART.replace(b"6 >>", b"6.0 >>"),
        ART.replace(b"6 >>", b"false >>"),
        ART.replace(b"6 >>", b"6 /More null >>"),
        ART.replace(b"6 >>", b"6 /MCID 6 >>"),
        ART.replace(b"6 >>", b"6 /ActualText () >>"),
        ART.replace(PROPS, b"/Artifact /Item BDC"),
    ],
)
def test_require_unique_direct_artifact_at_original_null(bad):
    o = holes()
    o[6] = stream(CONTENT.replace(ART, bad))
    o[5] = o[5].replace(b"/ExtGState", b"/Properties << /Item << /MCID 6 >> >> /ExtGState")
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o, False))


@pytest.mark.parametrize(
    "target", [b"", b"/Artifact /Span", b"/Artifact /P /P /Intro", b"/Artifact 62 0 R"]
)
def test_require_original_literal_mapping(target):
    o = holes()
    o[59] = o[59].replace(b"/Artifact /P", target)
    o[62] = b"/P"
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o, True))


@pytest.mark.parametrize(
    "change",
    ["shared row", "shared parent", "logical", "indirect null", "dangling", "duplicate stream"],
)
def test_exclude_aliases_claims_and_unresolved_slots(change):
    o = holes()
    if change == "shared row":
        o[62] = b"[31 0 R]"
    elif change == "shared parent":
        o[62] = b"[30 0 R]"
    elif change == "logical":
        o[22] = o[22].replace(b"/K 1", b"/K [1 6]")
    elif change == "duplicate stream":
        o[3] = o[3].replace(b"6 0 R 7 0 R", b"6 0 R 62 0 R 7 0 R")
        assert b"62 0 R" in o[3]
        o[62] = stream(ART)
    else:
        o[31] = o[31].replace(b"null]", b"62 0 R]")
        if change == "indirect null":
            o[62] = b"null"
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o, False))


def test_count_and_positions_are_independently_verified(monkeypatch):
    data = source(holes(), False)
    result = snapshot(data)
    loss = result.static_loss
    with pytest.raises(TypeError):
        replace(loss, unowned_artifacts=True)
    with pytest.raises(ValueError):
        replace(loss, unowned_artifacts=-1)
    with pytest.raises(gate.VerificationError, match="artifact"):
        gate.verify_placements(
            data, replace(result, static_loss=replace(loss, unowned_artifacts=0))
        )

    def moved(raw):
        assert raw.count(PROPS) == 1
        return raw.replace(PROPS, PROPS.replace(b"6", b"0"))

    with pytest.raises(gate.VerificationError, match="artifact"):
        gate.verify_placements(data, replace(result, data=moved(result.data)))
    write = QpdfDocument.write_flattened

    def tamper(*args):
        written = write(*args)
        return replace(written, data=moved(written.data))

    monkeypatch.setattr(QpdfDocument, "write_flattened", tamper)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


@pytest.mark.parametrize("wrong", [0, 2, True, -1])
def test_writer_must_report_exact_count(monkeypatch, wrong):
    write = QpdfDocument.write_flattened

    def tamper(*args):
        written = write(*args)
        assert written.static.unowned_artifacts == 1
        return replace(written, static=replace(written.static, unowned_artifacts=wrong))

    monkeypatch.setattr(QpdfDocument, "write_flattened", tamper)
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(holes(), True))


def test_widget_free_page_can_use_a_logical_id_from_another_page():
    o = nested()
    o[2] = o[2].replace(b"[3 0 R] /Count 1", b"[3 0 R 25 0 R] /Count 2")
    o[20] = o[20].replace(b"[21 0 R]", b"[21 0 R] 5 [null null]")
    o[22] = o[22].replace(b">>", b"/Artifact /P >>")
    o[25] = b"<< /Type /Page /Parent 2 0 R /StructParents 5 /Resources << >> /Contents 26 0 R >>"
    o[26] = stream(ART.replace(b"MCID 6", b"MCID 0"))
    data = build(o, 1)
    result = snapshot(data)
    assert result.static_loss.unowned_artifacts == 1
    gate.verify_placements(data, result)


def test_plain_linked_page_with_direct_role_map_and_branched_index():
    from test_flatten_tagged import tagged

    o = tagged(branching=True)
    o[20] = o[20].replace(b"/Intro /P", b"/Intro /P /Artifact /P")
    o[6] = stream(MARKED + b" " + ART.replace(b"MCID 6", b"MCID 0"))
    data = build(o, 1)
    answer = snapshot(data)
    assert answer.static_loss.unowned_artifacts == 2
    gate.verify_placements(data, answer)
    for mode in (None, "strict", "compatible"):
        op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
        with pytest.raises(p.FlattenFailedError, match="unexpected or repeated"):
            p.EditSession(data).add(op).apply()
