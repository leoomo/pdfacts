"""Page-space checks on synthetic forms. No rendering or actions."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_compatible import missing
from test_flatten_forms import _objects
from test_flatten_static import form
from test_flatten_static_blank import objects
from test_static_marker_integration import slots

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench" / "gates"))
import static_acceptance as gate  # noqa: E402


def offset():
    source = form(actions=False)
    source[7] = source[7].replace(b"/BBox", b"/Matrix [1 0 0 1 20 0] /BBox")
    return source


@pytest.mark.parametrize(
    "make,mode,old,new",
    [
        (slots, "static", b"40 10 cm /PdfactsW0", b"41 10 cm /PdfactsW0"),
        # The original marker is still a page resource, now unused.
        (slots, "static", b"40 10 cm /PdfactsW0", b"40 10 cm /PdfactsW1"),
        (slots, "static", b"/Courier", b"/Symbol "),
        (objects, "static", b"10 10 cm /PdfactsW0", b"50 10 cm /PdfactsW0"),
        (missing, "compatible", b"80 10 cm /PdfactsW0", b"81 10 cm /PdfactsW0"),
        (_objects, "strict", b"4 0 0 3 20 10 cm", b"4 0 0 3 10 20 cm"),
        (_objects, "default", b"2 0 0 2 50 20 cm", b"2 0 0 2 50 21 cm"),
        (_objects, "strict", b"20 10 cm /PdfactsW1", b"20 10 cm /PdfactsW0"),
        (_objects, "strict", b"0.8 g", b"0.9 g"),
        (_objects, "strict", b"1 rg 10 20", b"0 rg 10 20"),
        # A reflection has the same enclosing rectangle.
        (offset, "strict", b"1 0 0 1 -10 10 cm", b"-1 0 0 1 50 10 cm"),
        (slots, "static", b"q 1 0 0 1 40 10 cm /PdfactsW0 Do Q", b" " * 34),
    ],
)
def test_wrong_copy_fails_even_when_replay_is_identical(monkeypatch, make, mode, old, new):
    data = build(make(), 1)
    apply = p.EditSession.apply

    def change(self):
        result = apply(self)
        assert result.data.count(old) == 1 and len(old) == len(new)
        return replace(result, data=result.data.replace(old, new))

    monkeypatch.setattr(p.EditSession, "apply", change)
    record = gate.run_mode(data, mode)
    assert record["outcome"] == "success"
    assert record["verifications"] and "placement" in record["verifications"][0]


@pytest.mark.parametrize(
    "make,mode",
    [(slots, "static"), (objects, "static"), (missing, "compatible"), (_objects, "strict")],
)
def test_every_placement_checked_including_shared_and_normalized_forms(make, mode):
    result = gate.run_mode(build(make(), 1), mode)
    assert result["outcome"] == "success" and not result["verifications"]


@pytest.mark.parametrize("matrix", [b"-1 0 0 1 0 0", b"1 0 -1 1 0 0", b"3 0 0 2 0 0"])
def test_check_the_form_transform_before_the_placement(matrix):
    source = form(actions=False)
    source[5] = source[5].replace(b"10 10 30 30", b"30 30 10 10")
    source[7] = source[7].replace(b"/BBox", b"/Matrix [" + matrix + b"] /BBox")
    result = gate.run_mode(build(source, 1), "static")
    assert result["outcome"] == "success" and not result["verifications"]


def test_a_blank_slot_cannot_acquire_a_drawing():
    data = build(objects(all_blank=True), 1)
    operation = p.FlattenForms(mode="static")
    blank = p.EditSession(data).add(operation).apply()
    painted = p.EditSession(build(objects(), 1)).add(operation).apply()
    gate.verify_placements(data, blank)
    with pytest.raises(gate.VerificationError, match="extra placement"):
        gate.verify_placements(data, replace(blank, data=painted.data))


@pytest.mark.parametrize("kind", ["generated", "marker"])
def test_a_receipt_names_the_source_object_at_that_position(kind):
    mode, make = ("compatible", missing) if kind == "generated" else ("static", slots)
    data = build(make(), 1)
    result = p.EditSession(data).add(p.FlattenForms(mode=mode)).apply()
    if kind == "generated":
        (ref,) = result.generated_appearances
        result = replace(result, generated_appearances=(replace(ref, object_number=99),))
    else:
        (ref,) = result.static_loss.normalized_markers
        loss = replace(result.static_loss, normalized_markers=(replace(ref, object_number=99),))
        result = replace(result, static_loss=loss)
    with pytest.raises(gate.VerificationError, match="placement check failed: wrong"):
        gate.verify_placements(data, result)


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/MCID 2 >> BDC", b"/MCID 3 >> BDC"),
        (b"/MCID 1 >> BDC", b"/MCID 0 >> BDC"),
        (b"/MCID 3 >> BDC", b"/MCID 9 >> BDC"),
    ],
)
def test_marks_must_follow_paint_order_even_for_blank_widgets(old, new):
    data = build(slots(), 1)
    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    assert result.data.count(old) == 1
    with pytest.raises(gate.VerificationError, match="placement"):
        gate.verify_placements(data, replace(result, data=result.data.replace(old, new)))


@pytest.mark.parametrize(
    "kind",
    [
        "swap",
        "page",
        "parent",
        "extra",
        "type",
        "wrapper",
        "reorder",
        "page-key",
        "parent-key",
        "empty",
        "child-key",
        "extra-child",
    ],
)
def test_marks_need_the_original_logical_slot_and_parent_row(kind):
    import io

    import pikepdf as q

    data = build(slots(), 1)
    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        left, right = tree.K
        row = tree.ParentTree.Nums[1]
        assert list(left.K[i].MCID for i in [0, 2]) == [3, 2]
        if kind == "swap":
            left.K[0].MCID, left.K[2].MCID = 2, 3
        elif kind == "page":
            left.K[0].Pg = left
        elif kind == "parent":
            row[1] = left
        elif kind == "extra":
            row.append(right)
        elif kind == "type":
            left.K[0].MCID = True
        elif kind == "wrapper":
            left.K[0].Type = q.Name.OBJR
        elif kind == "reorder":
            tree.K = q.Array([right, left])
        elif kind == "page-key":
            doc.pages[0].obj.StructParents = 7
        elif kind == "parent-key":
            tree.ParentTree.Nums[0] = 7
        elif kind == "empty":
            tree.ParentTree.Nums = q.Array()
        elif kind == "child-key":
            left.K[0].Stm = doc.pages[0].obj.Contents[-1]
        else:
            left.K[0].Obj = right
        out = io.BytesIO()
        doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
    with pytest.raises(gate.VerificationError, match="placement"):
        gate.verify_placements(data, replace(result, data=out.getvalue()))


@pytest.mark.parametrize("branching", [False, True])
@pytest.mark.parametrize("mode", ["default", "strict", "compatible"])
def test_reversed_logical_pages_keep_distinct_page_local_ids(branching, mode):
    from test_flatten_tagged import tagged

    data = build(tagged(branching=branching), 1)
    record = gate.run_mode(data, mode)
    assert record["outcome"] == "success" and not record["verifications"]


@pytest.mark.parametrize(
    "change",
    ["id", "page", "parent", "order", "representation", "bare", "role", "extra", "renumber"],
)
def test_retained_content_still_belongs_to_the_original_slot(change):
    import io

    import pikepdf as q

    from test_flatten_static_blank import snapshot
    from test_flatten_tagged import tagged

    data = build(tagged(branching=True), 1)
    result = snapshot(data)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        if change == "renumber":
            assert tree.K.objgen != (21, 0)
            gate.verify_placements(data, result)
            return
        kids = tree.K.K
        first, second = kids[2], kids[0]
        if change == "id":
            second.K.MCID = 66
        elif change == "page":
            second.K.Pg = doc.pages[0].obj
        elif change == "parent":
            tree.ParentTree.Nums[1][1] = second
        elif change == "order":
            kids[0], kids[2] = first, second
        elif change == "representation":
            second.Pg = second.K.Pg
            second.K = 1
        elif change == "bare":
            first.K = 0
        elif change == "role":
            second.S = q.Name.Span
        elif change == "extra":
            second.K = q.Array([second.K, second.K])
        out = io.BytesIO()
        doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, replace(result, data=out.getvalue()))


def test_existing_mark_on_page_without_widgets():
    import io

    import pikepdf as q

    from test_flatten_static_blank import snapshot
    from test_flatten_tagged import tagged

    o = tagged()
    o[4] = o[4].replace(b"/Annots [12 0 R]", b"")
    o[10] = o[10].replace(b"12 0 R ", b"")
    o[21] = o[21].replace(b"24 0 R ", b"")
    o[30] = o[30].replace(b"7 24 0 R ", b"")
    del o[12], o[24]
    data = build(o, 1)
    result = snapshot(data)
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        assert "/Annots" not in doc.pages[1].obj
        doc.Root.StructTreeRoot.K.K[0].K.MCID = 0
        out = io.BytesIO()
        doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
    with pytest.raises(gate.VerificationError, match="existing mark owner"):
        gate.verify_placements(data, replace(result, data=out.getvalue()))


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "change",
    [
        "renumber",
        "figure",
        "alternative",
        "layout",
        "role",
        "class",
        "content",
        "mark order",
        "ancestor",
        "slot",
        "owner",
        "split",
        "page",
    ],
)
def test_detached_page_content_retains_its_own_graph(packed, change):
    import io

    import pikepdf as q

    from test_static_detached_marks import detached, snapshot, source

    data = source(detached(), packed)
    result = snapshot(data)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        row = tree.ParentTree.Nums[1]
        assert row[3].objgen == row[4].objgen
        if change == "renumber":
            assert row[3].objgen != (54, 0)
            gate.verify_placements(data, result)
            return
        if change == "figure":
            row[2].ActualText = q.String("New text")
        elif change == "alternative":
            del row[2].Alt
        elif change == "layout":
            row[2].A.BBox[3] = 16
        elif change == "role":
            tree.RoleMap.BodyText = q.Name.Span
        elif change == "class":
            tree.ClassMap.Body.LineHeight = 14
        elif change == "content":
            row[3].K[0] = 42
        elif change == "mark order":
            row[3].K = q.Array([3, 4])
        elif change == "ancestor":
            row[3].P.K = q.Array([row[3], row[5].P])
        elif change == "slot":
            row[4], row[5] = row[5], row[4]
        elif change == "owner":
            row[4] = row[5]
        elif change == "split":
            row[4] = doc.make_indirect(q.Dictionary(row[3]))
            assert row[4].objgen != row[3].objgen
        else:
            row[5].Pg = doc.pages[1].obj
        out = io.BytesIO()
        doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
    with pytest.raises(gate.VerificationError, match="detached page marks"):
        gate.verify_placements(data, replace(result, data=out.getvalue()))


@pytest.mark.parametrize(
    "change",
    [
        "renumber",
        "alt",
        "actual",
        "marked",
        "language",
        "mapping",
        "next",
        "ancestor",
        "parent",
        "page",
        "array",
        "layout",
        "split",
        "merge",
    ],
)
def test_reading_metadata_stays_at_its_original_position(change):
    import io

    import pikepdf as q

    from test_flatten_static_blank import snapshot
    from test_flatten_tagged import tagged

    o = tagged(branching=True)
    o[40] = o[41] = b"<< /O /Layout /LineHeight 12 >>"
    for number, ref in [(22, 40), (23, 40), (21, 41)]:
        o[number] = o[number].replace(b"/S ", b"/A %d 0 R /S " % ref)
    data = build(o, 1)
    result = snapshot(data)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        first, form, second, _, other = tree.K.K
        assert first.A.objgen == second.A.objgen != tree.K.A.objgen
        if change == "alt":
            form.Alt, other.Alt = other.Alt, form.Alt
        elif change == "actual":
            del second.ActualText
        elif change == "marked":
            doc.Root.MarkInfo.Marked = False
        elif change == "language":
            doc.Root.Lang = q.String("fr")
        elif change == "mapping":
            tree.RoleMap.Intro = q.Name.H
        elif change == "next":
            tree.ParentTreeNextKey = 99
        elif change == "ancestor":
            tree.K.S = q.Name.Div
        elif change == "parent":
            form.P = first
        elif change == "page":
            other.Pg = doc.pages[1].obj
        elif change == "array":
            form.K = form.K[0]
        elif change == "layout":
            first.A.LineHeight = 17
        elif change == "split":
            first.A = doc.make_indirect(q.Dictionary(first.A))
        elif change == "merge":
            tree.K.A = first.A
        out = io.BytesIO()
        doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
    changed = replace(result, data=out.getvalue())
    if change == "renumber":
        gate.verify_placements(data, changed)
    else:
        with pytest.raises(gate.VerificationError, match="reading metadata"):
            gate.verify_placements(data, changed)


@pytest.mark.parametrize("size", [0, 1, 3])
def test_unlinked_widgets_preserve_unused_parent_slots(size):
    import pikepdf as q

    from test_flatten_static_blank import snapshot
    from test_gate_retained_resources import changed
    from test_static_pipeline import nested

    o = nested()
    o[20] = o[20].replace(b"[21 0 R]", b"[21 0 R null null]")
    data = build(o, 1)
    result = snapshot(data)
    gate.verify_placements(data, result)

    def resize(doc):
        nums = doc.Root.StructTreeRoot.ParentTree.Nums
        assert list(nums[1])[1:] == [None, None]
        nums[1] = q.Array([nums[1][0], *([None] * size)])

    with pytest.raises(gate.VerificationError, match="parent slots"):
        gate.verify_placements(data, changed(result, resize))
