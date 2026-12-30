"""Unused declarations have a single edge into a synthetic live blank field."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_marked import linked

STYLE = b"/FT /Tx /Ff 8388608 /DA (/Helv 0 Tf 0 g)"
OLD = b"<< " + STYLE + b" /T (old-private) /TU (old-tip) /Kids [5 0 R] >>"


def declarations():
    o = linked()
    o[1] = o[1].replace(b"/Fields [13", b"/Fields [5 0 R 13")
    o[16] = b"[6 0 R]"
    o[5] = (
        b"<< /Type /Annot /Subtype /Widget /F 4 /P 3 0 R /StructParent 4 "
        b"/T (live) /TU (live-tip) /Rect [10 10 30 30] /MK << >> " + STYLE + b" >>"
    )
    o[26] = OLD
    return o


def encode(o, packed):
    if not packed:
        return build(o, 1)
    o = o.copy()
    members = [(n, o.pop(n)) for n in (26, 5, 6, 12, 16, 20, 25)]
    return build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


@pytest.mark.parametrize("packed", [False, True])
def test_old_labels_count_separately_and_leave_one_logical_slot(packed):
    data = encode(declarations(), packed)
    result = snapshot(data)
    loss = result.static_loss
    assert (loss.fields, loss.widgets, loss.blank_widgets, loss.alternate_names) == (3, 3, 2, 2)
    assert loss.discarded_field_declarations == loss.discarded_field_alternate_names == 1
    assert not loss.discarded_widget_lists and not result.removed_actions
    assert len(loss.field_actions) == 2
    assert b"old-private" not in result.data and b"old-tip" not in result.data
    assert "old-" not in repr(loss)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        assert tree.K[1].K.MCID == 1 and tree.K[1].K.Pg.objgen == doc.pages[0].obj.objgen
        assert tree.ParentTree.Nums[1][1].objgen == tree.K[1].objgen
        assert not any(isinstance(v, q.Dictionary) and "/FT" in v for v in doc.objects)
    gate.verify_placements(data, result)


@pytest.mark.parametrize(
    "number,old,new",
    [
        (26, b"/Tx", b"/Btn"),
        (26, b"/T (old-private)", b"/T ()"),
        (26, b"/TU (old-tip)", b"/TU 27 0 R"),
        (26, b"/TU (old-tip)", b"/TU (" + b"x" * 1025 + b")"),
        (26, b"/TU (old-tip)", b""),
        (26, b"/DA", b"/AA null /DA"),
        (26, b"/DA", b"/V (filled) /DA"),
        (26, b"/DA", b"/DV () /DA"),
        (26, b"/DA", b"/Parent 13 0 R /DA"),
        (26, b"/DA", b"/A 10 0 R /DA"),
        (26, b"/DA", b"/MK << >> /DA"),
        (26, b"8388608", b"0"),
        (26, b"0 Tf", b"9 Tf"),
        (26, b"[5 0 R]", b"[5 0 R 5 0 R]"),
        (26, b"[5 0 R]", b"[[5 0 R]]"),
        (26, b"[5 0 R]", b"28 0 R"),
        (26, b"[5 0 R]", b"[6 0 R]"),
        (26, b"[5 0 R]", b"[15 0 R]"),
        (26, b"[5 0 R]", b"[5 1 R]"),
        (5, b"/MK << >>", b"/MK << /BG [1] >>"),
        (5, b"/MK", b"/V () /MK"),
        (5, b"/MK", b"/AA << /F 10 0 R >> /MK"),
        (5, b"/MK", b"/AP << /N 17 0 R >> /MK"),
        (5, b"/F 4", b"/F 68"),
    ],
)
@pytest.mark.parametrize("packed", [False, True])
def test_bad_declaration_or_target_is_refused(number, old, new, packed):
    o = declarations()
    assert old in o[number]
    o[number] = o[number].replace(old, new)
    if new == b"/TU 27 0 R":
        o[27] = b"(tip)"
    if new == b"28 0 R":
        o[28] = b"[5 0 R]"
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, packed))


@pytest.mark.parametrize(
    "extra",
    [
        OLD,
        b"[26 0 R]",
        b"<< /Other 5 0 R >>",
        b"[5 0 R 6 0 R 15 0 R]",
        b"<< /Nested " + OLD + b" >>",
    ],
)
def test_no_alias_or_overlapping_list_claim(extra):
    o = declarations()
    o[27] = extra
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("n", [0, 2, True])
def test_receipt_must_match_the_frozen_plan(monkeypatch, n):
    write = QpdfDocument.write_flattened

    def changed(*args):
        result = write(*args)
        return replace(result, static=replace(result.static, discarded_field_declarations=n))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(declarations(), 1))


def test_unused_records_are_counted_on_input_only(tmp_path, monkeypatch):
    data = encode(declarations(), True)
    status, record = end_to_end(tmp_path, monkeypatch, {"unused": data})
    assert status == 0, (record["failures"], record["gaps"])
    mode = record["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success"
    assert mode["loss"]["discarded_field_declarations"] == 1
    assert mode["loss"]["discarded_field_alternate_names"] == 1
    assert mode["loss"]["alternate_names"] == 2
    assert "old-private" not in repr(record) and "old-tip" not in repr(record)


def test_independent_gate_rejects_missing_counts(monkeypatch):
    apply = p.EditSession.apply

    def changed(*args):
        result = apply(*args)
        return replace(
            result,
            static_loss=replace(
                result.static_loss,
                discarded_field_declarations=0,
                discarded_field_alternate_names=0,
            ),
        )

    monkeypatch.setattr(p.EditSession, "apply", changed)
    row = gate.run_mode(build(declarations(), 1), "static")
    assert any("discarded_field_declarations" in v for v in row["verifications"])


@pytest.mark.parametrize(
    "op", [p.FlattenForms(), p.FlattenForms(mode="strict"), p.FlattenForms(mode="compatible")]
)
def test_other_modes_keep_the_existing_result(op):
    o = declarations()

    def refuse():
        with pytest.raises(p.FlattenFailedError) as error:
            p.EditSession(build(o, 1)).add(op).apply()
        return error.value.detail

    before = refuse()
    del o[26]
    assert refuse() == before


@pytest.mark.parametrize("bad", [True, -1, 0, 3])
def test_record_and_label_counts_cannot_disagree(bad):
    loss = snapshot(build(declarations(), 1)).static_loss
    with pytest.raises(TypeError if type(bad) is bool else ValueError):
        replace(loss, discarded_field_alternate_names=bad)


def test_second_unused_declaration_and_labels_are_counted_once_each():
    o = declarations()
    o[1] = o[1].replace(b"13 0 R 14 0 R", b"6 0 R 14 0 R")
    for n in (10, 11, 12, 13, 16):
        del o[n]
    o[6] = (
        o[5]
        .replace(b"(live)", b"(other)")
        .replace(b"Parent 4", b"Parent 5")
        .replace(b"10 10 30 30", b"40 10 60 30")
    )
    o[27] = OLD.replace(b"[5", b"[6")
    data = build(o, 1)
    result = snapshot(data)
    assert result.static_loss.discarded_field_declarations == 2
    assert result.static_loss.discarded_field_alternate_names == 2
    assert result.static_loss.alternate_names == 2
    assert gate.annotation_losses(data)["discarded_field_declarations"] == 2


def test_public_empty_form_cannot_hide_a_remaining_record():
    o = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 50] >>",
        5: b"<< >>",
        26: OLD,
    }
    data = build(o, 1)
    with p.open(data) as doc:
        assert p.fields(doc) == p.widgets(doc, 0) == ()
    with pytest.raises(gate.VerificationError, match="retained a field"):
        gate.check_no_field_records(data)
