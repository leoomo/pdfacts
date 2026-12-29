"""Constructed tagged AcroForms, including out-of-order widget and structure trees."""

import ctypes
import io
import re
from dataclasses import replace

import pikepdf as q
import pypdfium2 as renderer
import pypdfium2.raw as api
import pytest

import pdfacts as p
from pdfacts.core import runtime
from synthetic.builder import build, stream
from test_flatten_forms import FIRST, _flat, _objects, _pixel, _shown

MARKED = b"/P << /MCID 1 >> BDC " + FIRST + b" EMC /NoMask gs"
KEYS = b"2 31 0 R 4 32 0 R 7 24 0 R 8 25 0 R 9 26 0 R"


def tagged(*, branching=False):
    """MCID 1 on each page. The second page occurs first in logical order."""
    o = _objects()
    o[1] = o[1].replace(
        b"/Pages",
        b"/Lang (en) /MarkInfo << /Marked true >> /StructTreeRoot 20 0 R /Pages",
    )
    for n, key in [(3, 2), (4, 4)]:
        o[n] = o[n].replace(b"/Parent", b"/StructParents %d /Parent" % key)
    for n, key in [(11, 8), (12, 7), (13, 9)]:
        o[n] = o[n].replace(b"/Rect", b"/StructParent %d /Rect" % key)
    o[5] = o[5].replace(b"/XObject", b"/ExtGState << /NoMask << /SMask /None >> >> /XObject")
    o[6] = stream(MARKED)
    o.update(
        {
            20: b"<< /Type /StructTreeRoot /K 21 0 R /RoleMap << /Intro /P >>"
            b" /ParentTree 30 0 R /ParentTreeNextKey 12 >>",
            21: b"<< /Type /StructElem /S /Document /P 20 0 R"
            b" /K [23 0 R 24 0 R 22 0 R 26 0 R 25 0 R] >>",
            22: b"<< /S /Intro /P 21 0 R /Pg 3 0 R /K 1 /ActualText (Hello) >>",
            23: b"<< /S /P /P 21 0 R /K << /Type /MCR /Pg 4 0 R /MCID 1 >> >>",
            24: b"<< /S /Form /P 21 0 R /Alt (Second page)"
            b" /K [<< /Type /OBJR /Pg 4 0 R /Obj 12 0 R >>] >>",
            25: b"<< /Type /StructElem /S /Form /P 21 0 R /Pg 3 0 R /Alt (First page)"
            b" /K << /Type /OBJR /Obj 11 0 R >> >>",
            26: b"<< /S /Link /P 21 0 R /K << /Type /OBJR /Pg 3 0 R /Obj 13 0 R >> >>",
            30: b"<< /Nums [" + KEYS + b"] >>",
            31: b"[null 22 0 R]",
            32: b"[null 23 0 R null]",
        }
    )
    if branching:
        o[30] = b"<< /Kids [33 0 R 34 0 R] >>"
        o[33] = b"<< /Limits [2 4] /Nums [2 31 0 R 4 32 0 R] >>"
        o[34] = b"<< /Limits [7 9] /Nums [7 24 0 R 8 25 0 R 9 26 0 R] >>"
    return o


@pytest.mark.parametrize("branching", [False, True])
def test_links_become_page_content_in_place(branching):
    original = build(tagged(branching=branching), 1)
    result = _flat(original)
    assert result == _flat(original)
    assert _shown(original).getpixel((35, 60)) == (0, 0, 255)
    with p.open(result) as doc:
        assert not doc.warnings and p.fields(doc) == ()
        assert p.widgets(doc, 0) == p.widgets(doc, 1) == ()
        assert _pixel(doc.pages[0].render(pixel_format="rgb"), 35, 30) == (0, 0, 255)
        assert _pixel(doc.pages[1].render(pixel_format="rgb"), 35, 50) == (0, 0, 255)
    with q.open(io.BytesIO(result), inherit_page_attributes=False) as doc:
        root = doc.Root
        assert root.MarkInfo.Marked is True and str(root.Lang) == "en"
        t = root.StructTreeRoot
        assert t.ParentTreeNextKey == 12 and t.RoleMap.Intro == q.Name.P
        items = list(t.ParentTree.Nums)
        assert items[::2] == [2, 4, 9]
        pg1, pg2 = [page.obj for page in doc.pages]
        assert pg1.StructParents == 2 and pg2.StructParents == 4
        intro2, form2, intro1, link, form1 = t.K.K
        assert str(intro1.ActualText) == "Hello" and intro1.K == 1
        assert str(form1.Alt) == "First page" and str(form2.Alt) == "Second page"
        assert intro2.K.MCID == 1 and intro2.K.Pg.objgen == pg2.objgen
        assert link.K.Obj.objgen == pg1.Annots[0].objgen and link.K.Obj.StructParent == 9
        assert link.objgen == items[5].objgen
        assert items[1][0] is None and items[3][0] is None and items[3][2] is None
        assert items[1][1].objgen == intro1.objgen and items[3][1].objgen == intro2.objgen
        for pg, elem, row, mcid, cm in [
            (pg1, form1, items[1], 2, b"4 0 0 3 20 10"),
            (pg2, form2, items[3], 3, b"2 0 0 2 50 20"),
        ]:
            assert len(row) == mcid + 1 and row[mcid].objgen == elem.objgen
            assert elem.P.objgen == t.K.objgen and elem.S == q.Name.Form
            ref = elem.K[0] if mcid == 3 else elem.K
            assert set(ref.keys()) == {"/Type", "/Pg", "/MCID"}
            assert ref.Type == q.Name.MCR and ref.MCID == mcid and ref.Pg.objgen == pg.objgen
            assert pg.Contents[1].read_bytes() == MARKED
            commands = pg.Contents[-1].read_bytes()
            assert (
                b"/Form << /MCID %d >> BDC\nq %s cm /PdfactsW1 Do Q\nEMC" % (mcid, cm) in commands
            )
            assert pg.Resources.XObject.PdfactsW1.read_bytes() == b"/Inner Do"
        assert pg1.Resources.XObject.PdfactsW1.objgen == pg2.Resources.XObject.PdfactsW1.objgen


@pytest.mark.parametrize(
    "number,old,new",
    [
        (1, b"/Marked true", b"/Marked false"),
        (1, b"/Marked true", b"/Marked true /Suspects true"),
        (1, b"/Pages", b"/OpenAction << /S /GoTo >> /Pages"),
        (3, b"/StructParents 2", b"/StructParents 4"),
        (3, b"/StructParents 2", b""),
        (3, b"/StructParents 2", b"/StructParents 2 /StructParent 2"),
        (3, b"/StructParents", b"/Group << >> /StructParents"),
        (5, b"/SMask /None", b"/SMask << /S /Alpha >>"),
        (5, b"/SMask /None", b"/SMask /None /SMaskAlias << /S /Alpha >>"),
        (11, b"/StructParent 8", b"/StructParent 7"),
        (11, b"/StructParent 8", b""),
        (11, b"/F 4", b"/F 6"),
        (12, b"/AP", b"/Absent"),
        (13, b"/P 3", b"/P 4"),
        (20, b"/Intro /P", b"/Form /Span"),
        (20, b"/ParentTreeNextKey 12", b"/ParentTreeNextKey 9"),
        (21, b"24 0 R", b"24 0 R 24 0 R"),
        (21, b"25 0 R", b"21 0 R"),
        (21, b"25 0 R", b""),
        (22, b"/K 1", b"/K 0"),
        (22, b"/K 1", b"/K [1 1]"),
        (23, b"/MCID 1", b"/MCID 2"),
        (23, b"/MCID", b"/Stm 6 0 R /MCID"),
        (24, b"/S /Form", b"/S /Figure"),
        (24, b"/P 21", b"/P 20"),
        (24, b"/Pg 4", b"/Pg 3"),
        (24, b"/Obj 12", b"/Obj 11"),
        (24, b"/Obj 12", b"/Extra 3 /Obj 12"),
        (25, b"/Pg 3", b"/Pg 4"),
        (26, b"/Obj 13", b"/Obj 11"),
        (26, b"/Obj 13", b"/MCID 1 /Obj 13"),
        (31, b"null 22", b"23 0 R 22"),
        (32, b"23 0 R", b"22 0 R"),
        (30, b"34 0 R", b"30 0 R"),
        (30, b"33 0 R 34 0 R", b"34 0 R 33 0 R"),
        (33, b"/Limits [2 4]", b"/Limits [2 5]"),
        (33, b"/Nums", b"/Kids [] /Nums"),
        (34, b"8 25 0 R", b"7 25 0 R"),
        (34, b"8 25 0 R", b"8 24 0 R"),
        (34, b"8 25 0 R", b""),
    ],
)
def test_ambiguous_or_unsupported_associations(number, old, new):
    o = tagged(branching=True)
    assert old in o[number]
    o[number] = o[number].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize("extra", [b"1", b"2", b"-1", b"0.5", b"true", b"999999999"])
def test_content_ids_must_be_accounted_for(extra):
    o = tagged()
    o[6] = stream(MARKED + b" /Span << /MCID " + extra + b" >> BDC EMC")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def both_on_first_page(*, marked):
    """Leave page two untouched, with its resources on the pages node."""
    o = tagged(branching=True) if marked else _objects()
    o[3] = o[3].replace(b"11 0 R", b"11 0 R 12 0 R")
    o[4] = o[4].replace(b"12 0 R", b"")
    o[12] = o[12].replace(b"/P 4", b"/P 3").replace(b"50 20 70 60", b"62 25 78 55")
    if marked:
        o[24] = o[24].replace(b"/Pg 4", b"/Pg 3")
    return o


def test_page_order_for_ids_and_logical_order_for_reading():
    o = both_on_first_page(marked=True)
    result = _flat(build(o, 1))
    with q.open(io.BytesIO(result)) as doc:
        tree = doc.Root.StructTreeRoot
        tags = tree.K.K
        row = tree.ParentTree.Nums[1]
        assert [elem.objgen for elem in list(row)[2:]] == [tags[4].objgen, tags[1].objgen]
        assert tags[4].K.MCID == 2 and tags[1].K[0].MCID == 3
        assert tags[1].K[0].Pg.objgen == doc.pages[0].objgen
        calls = doc.pages[0].Contents[-1].read_bytes()
        assert calls.index(b"/MCID 2") < calls.index(b"/PdfactsW1 Do") < calls.index(b"/MCID 3")
        assert b"/MCID 3 >> BDC\nq 1.6 0 0 1.5 62 25 cm /PdfactsW2 Do Q\nEMC" in calls
        assert doc.pages[1].Contents.read_bytes() == MARKED
        assert len(tree.ParentTree.Nums[3]) == 3


def test_named_properties_and_shared_stream_are_read_per_page():
    o = tagged()
    o[5] = o[5].replace(b"/XObject", b"/Properties << /Existing << /MCID 1 >> >> /XObject")
    data = MARKED.replace(b"<< /MCID 1 >>", b"/Existing")
    o[6] = stream(data)
    with q.open(io.BytesIO(_flat(build(o, 1)))) as doc:
        for page in doc.pages:
            assert page.Contents[1].read_bytes() == data
            assert page.Resources.Properties.Existing.MCID == 1
    o[5] = o[5].replace(b"/MCID 1", b"/MCID 3")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_unclaimed_marks_in_appearance_are_not_page_marks():
    o = tagged()
    o[16] = stream(b"/Span << /MCID 2 >> BDC EMC", b"/Subtype /Form /BBox [10 20 30 30]")
    with pytest.raises(p.FlattenFailedError, match="marked content"):
        _flat(build(o, 1))


def test_untagged_inherited_disabled_mask():
    o = _objects()
    o[5] = tagged()[5]
    o[6] = stream(FIRST + b" /NoMask gs")
    with q.open(io.BytesIO(_flat(build(o, 1)))) as doc:
        for page in doc.pages:
            assert page.Resources.ExtGState.NoMask.SMask == q.Name("/None")
            assert page.Contents[1].read_bytes() == FIRST + b" /NoMask gs"


def test_missing_structure_root_cannot_turn_a_marked_document_into_an_untagged_one():
    o = _objects()
    o[1] = o[1].replace(b"/Pages", b"/MarkInfo << /Marked true >> /Pages")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


def test_unlinked_widget_even_without_number_tree_or_objr_entry():
    o = tagged()
    o[11] = o[11].replace(b"/StructParent 8", b"")
    o[21] = o[21].replace(b"25 0 R", b"")
    del o[25]
    o[30] = o[30].replace(b"8 25 0 R", b"")
    with pytest.raises(p.FlattenFailedError, match="unlinked"):
        _flat(build(o, 1))


@pytest.mark.parametrize("kind", ["structure", "numbers", "slots"])
def test_bounded_walk(kind):
    o = tagged()
    if kind == "slots":
        o[31] = b"[null 22 0 R " + b"null " * 131072 + b"]"
    elif kind == "numbers":
        o[30] = b"<< /Kids [100 0 R] >>"
        for k in range(100, 117):
            o[k] = b"<< /Limits [2 9] /Kids [%d 0 R] >>" % (k + 1)
        o[117] = b"<< /Limits [2 9] /Nums [" + KEYS + b"] >>"
    else:
        o[20] = o[20].replace(b"/K 21 0 R", b"/K 100 0 R")
        o[21] = o[21].replace(b"/P 20 0 R", b"/P 124 0 R")
        for k in range(100, 125):
            o[k] = b"<< /S /Div /P %d 0 R /K %d 0 R >>" % (
                k - 1 if k != 100 else 20,
                k + 1 if k != 124 else 21,
            )
    with pytest.raises(p.FlattenFailedError, match="excessive|number tree"):
        _flat(build(o, 1))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/MCID 2 >> BDC", b"/MCID 3 >> BDC"),
        (b"/MCID 2 /Pg", b"/MCID 1 /Pg"),
        (b"/StructParents 2", b"/StructParents 4"),
        (b"/StructParent 9", b"/StructParent 8"),
        (b"/ParentTreeNextKey 12", b"/ParentTreeNextKey 13"),
        (b"/Alt (First page)", b"/Alt (Wrong page)"),
        (b"/ActualText (Hello)", b"/ActualText (World)"),
        (b"/Intro /P", b"/Intro /H"),
        (b"/Lang (en)", b"/Lang (de)"),
        (b"/Form << /MCID 3", b"/Span << /MCID 3"),
        (b"/Type /MCR", b"/Type /XYZ"),
        (b"/S /Link", b"/S /Span"),
    ],
)
def test_reopen_checks_structure_and_artwork(old, new, monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def changed(*args):
        written = original(*args)
        assert old in written.data and len(old) == len(new)
        return replace(written, data=written.data.replace(old, new, 1))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(tagged(), 1))


def test_logical_reordering_after_save_is_detected(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def reorder(*args):
        written = original(*args)
        # Both subtrees and both reverse mappings are still consistent.
        data = re.sub(rb"/K \[ (\d+ 0 R) (\d+ 0 R)", rb"/K [ \2 \1", written.data)
        assert data != written.data and len(data) == len(written.data)
        return replace(written, data=data)

    monkeypatch.setattr(QpdfDocument, "write_flattened", reorder)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        _flat(build(tagged(), 1))


def test_form_elements_are_reachable_in_pdfium_at_their_original_positions():
    data = _flat(build(tagged(branching=True), 1))
    with runtime.engine(), renderer.PdfDocument(data) as doc:
        for i, index, label, mcid in [(0, 4, "First page", 2), (1, 1, "Second page", 3)]:
            page = doc[i]
            try:
                tree = api.FPDF_StructTree_GetForPage(page)
                assert tree
                try:
                    root = api.FPDF_StructTree_GetChildAtIndex(tree, 0)
                    assert root and api.FPDF_StructElement_CountChildren(root) == 5
                    elem = api.FPDF_StructElement_GetChildAtIndex(root, index)
                    assert elem and api.FPDF_StructElement_GetChildMarkedContentID(elem, 0) == mcid
                    text = ctypes.create_string_buffer(64)
                    size = api.FPDF_StructElement_GetAltText(elem, text, len(text))
                    assert text.raw[:size] == (label + "\0").encode("utf-16-le")
                finally:
                    api.FPDF_StructTree_Close(tree)
            finally:
                page.close()
