"""Constructed reading orders for static snapshots. No action is executed."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build
from test_flatten_forms import _pixel
from test_flatten_static_blank import snapshot
from test_static_pipeline import nested, packed_form


def linked():
    """Page order 5, 6, 15. Field order 6, 5, 15. Logical order 15, page, 6, 5."""
    o = nested()
    for widget, key in [(5, 4), (6, 5), (15, 6)]:
        o[widget] = o[widget].replace(b"/Rect", b"/StructParent %d /Rect" % key)
    o[20] = o[20].replace(b"3 [21 0 R]", b"3 [21 0 R] 4 25 0 R 5 21 0 R 6 21 0 R")
    o[20] = o[20].replace(b"/K 21 0 R", b"/K [21 0 R 25 0 R]")
    o[21] = (
        b"<< /S /Form /P 20 0 R /Pg 3 0 R /Alt (Original)"
        b" /K [<< /Type /OBJR /Obj 15 0 R >> 0 << /Type /OBJR /Obj 6 0 R >>] >>"
    )
    o[25] = b"<< /S /Form /P 20 0 R /K << /Type /OBJR /Obj 5 0 R /Pg 3 0 R >> >>"
    return o


@pytest.mark.parametrize("packed", [False, True])
def test_each_logical_slot_keeps_its_widget_and_its_page(packed):
    o = linked()
    data = packed_form(o) if packed else build(o, 1)
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.static_loss.blank_widgets == 2 and result.static_loss.unlinked_widgets == 0
    assert len(result.removed_actions) == 1 and len(result.static_loss.field_actions) == 2
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        pg = copy.pages[0].obj
        assert "/Annots" not in pg and "/AcroForm" not in copy.Root
        tree = copy.Root.StructTreeRoot
        first, second = tree.K
        assert str(first.Alt) == "Original"
        assert first.K[1] == 0
        assert len(tree.ParentTree.Nums) == 2 and tree.ParentTree.Nums[0] == 3
        assert [node.objgen for node in tree.ParentTree.Nums[1]] == [
            first.objgen,
            second.objgen,
            first.objgen,
            first.objgen,
        ]
        for mcid, slot in enumerate([second.K, first.K[2], first.K[0]], 1):
            assert slot.Type == q.Name.MCR and slot.Pg.objgen == pg.objgen and slot.MCID == mcid
        content = pg.Contents[-1].read_bytes()
        assert content.count(b" Do") == 1
        assert (
            b"/Form << /MCID 1 >> BDC\nEMC\n"
            b"/Form << /MCID 2 >> BDC\nEMC\n"
            b"/Form << /MCID 3 >> BDC\nq 1 0 0 1 70 10 cm /PdfactsW0 Do Q\nEMC\n" in content
        )
        assert not copy.get_warnings()
    with p.open(result.data) as doc:
        bitmap = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(bitmap, 20, 20) == _pixel(bitmap, 50, 20) == (0, 255, 255)
        assert _pixel(bitmap, 80, 20) == (0, 0, 255)


@pytest.mark.parametrize(
    "obj,old,new",
    [
        (21, b"/Form", b"/Artifact"),
        (21, b"/Form", b"/Form /NS << >>"),
        (21, b"/Obj 6", b"/Obj 15"),
        (21, b"/Obj 6", b"/Obj 5"),
        (21, b">> 0 <<", b">> 0 0 <<"),
        (21, b">> 0 <<", b">> 1 <<"),
        (21, b"/Obj 6", b"/Extra null /Obj 6"),
        (21, b"/Obj 6", b"/Pg 2 0 R /Obj 6"),
        (20, b"4 25 0 R", b"4 21 0 R"),
        (5, b"/Rect", b"/MK << /BG [1] >> /Rect"),
        (13, b"/V ()", b"/V (hidden)"),
        (13, b"/V ()", b"/DV (hidden)"),
    ],
)
def test_ambiguous_children_and_unproven_blanks_fail(obj, old, new):
    o = linked()
    assert old in o[obj]
    o[obj] = o[obj].replace(old, new)
    for data in (build(o, 1), packed_form(o)):
        with pytest.raises(p.FlattenFailedError):
            snapshot(data)


def test_partial_linkage_still_fails():
    o = linked()
    o[20] = o[20].replace(b" 4 25 0 R", b"").replace(b" 25 0 R]", b"]")
    del o[25]
    o[5] = o[5].replace(b"/StructParent 4 ", b"")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("packed", [False, True])
def test_passive_layout_is_retained(packed):
    o = nested()
    o[21] = o[21].replace(
        b"/LineHeight 12",
        b"/LineHeight 12 /WritingMode /RlTb /TextIndent -4 /EndIndent 2 "
        b"/BaselineShift 1 /Height 10 /Width 5 /TextDecorationColor [1 0.5 0]",
    )
    result = snapshot(packed_form(o) if packed else build(o, 1))
    with q.open(io.BytesIO(result.data)) as doc:
        a = doc.Root.StructTreeRoot.K.A
        assert a.WritingMode == q.Name.RlTb and list(a.TextDecorationColor) == [1, 0.5, 0]
        assert (a.TextIndent, a.EndIndent, a.BaselineShift, a.Height, a.Width) == (-4, 2, 1, 10, 5)


@pytest.mark.parametrize(
    "invalid",
    [
        b"/WritingMode /Bogus",
        b"/WritingMode (RlTb)",
        b"/TextIndent true",
        b"/EndIndent null",
        b"/Height -1",
        b"/Width /Unknown",
        b"/BaselineShift [1]",
        b"/TextDecorationColor [1 0]",
        b"/TextDecorationColor [1 0 2]",
        b"/TextDecorationColor [1 false 0]",
        b"/TextIndent << /S /GoTo /D [3 0 R /Fit] >>",
    ],
)
def test_layout_values_are_typed_and_passive(invalid):
    o = nested()
    o[21] = o[21].replace(b"/LineHeight 12", invalid)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/MCID 2 >> BDC", b"/MCID 3 >> BDC"),
        (b"/MCID 1 >> BDC", b"/MCID 0 >> BDC"),
        (b"(Original)", b"(Replaced)"),
    ],
)
def test_changed_saved_order_or_label_fails(monkeypatch, old, new):
    writer = QpdfDocument.write_flattened

    def changed(*args):
        answer = writer(*args)
        assert old in answer.data
        return replace(answer, data=answer.data.replace(old, new, 1))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(linked(), 1))


def test_one_form_can_keep_two_pages_in_reverse_order():
    from test_static_navigation import linked_form

    o = linked_form()
    o[21] = o[21].replace(b" 25 0 R", b"")
    o[24] = o[24].replace(b">>]", b">> << /Type /OBJR /Pg 3 0 R /Obj 11 0 R >>]")
    del o[25]
    o[30] = o[30].replace(b"8 25 0 R", b"8 24 0 R")
    result = snapshot(build(o, 1))
    with q.open(io.BytesIO(result.data)) as doc:
        tree = doc.Root.StructTreeRoot
        second, first = tree.K.K[1].K
        assert second.Pg.objgen == doc.pages[1].obj.objgen and second.MCID == 3
        assert first.Pg.objgen == doc.pages[0].obj.objgen and first.MCID == 3
        for row in (tree.ParentTree.Nums[1], tree.ParentTree.Nums[3]):
            assert row[3].objgen == tree.K.K[1].objgen


def test_reopen_rejects_reordered_marks_even_if_the_parent_stays_the_same(monkeypatch):
    writer = QpdfDocument.write_flattened
    swapped = False

    def changed(*args):
        nonlocal swapped
        answer = writer(*args)
        data = answer.data
        # Both belong to the same parent. The two edges still resolve,
        # but their roles as blank and painted placements have changed.
        assert data.count(b"/MCID 2 /Pg") == data.count(b"/MCID 3 /Pg") == 1
        data = data.replace(b"/MCID 2 /Pg", b"/MCID x /Pg")
        data = data.replace(b"/MCID 3 /Pg", b"/MCID 2 /Pg")
        swapped = True
        return replace(answer, data=data.replace(b"/MCID x /Pg", b"/MCID 3 /Pg"))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(linked(), 1))
    assert swapped


def test_multi_item_child_array_cannot_be_an_indirect_alias():
    o = linked()
    start = o[21].index(b"[")
    o[26] = o[21][start : o[21].index(b"]") + 1]
    o[21] = o[21].replace(o[26], b"26 0 R")
    with pytest.raises(p.FlattenFailedError, match="unsupported widget structure association"):
        snapshot(build(o, 1))


def test_ordinary_modes_keep_rejecting_multiple_content_items():
    from test_static_navigation import linked_form

    o = linked_form()
    o[25] = o[25].replace(b"/K <<", b"/K [0 <<").replace(b">> >>", b">>] >>")
    o[31] = o[31].replace(b"null", b"25 0 R")
    for mode in ("strict", "compatible"):
        with pytest.raises(p.FlattenFailedError, match="unsupported widget structure association"):
            p.EditSession(build(o, 1)).add(p.FlattenForms(mode=mode)).apply()
