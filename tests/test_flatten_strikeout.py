"""One synthetic structure-only strikeout, its popup and the original marked span."""

import io
import zlib
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_forms import LAST, _pixel, _shown
from test_flatten_tagged import tagged

LINE = b"1 0 0 RG\n1 w\n70 66 m\n100 66 l\nS\n"
FORM = (
    b"/Type /XObject /Subtype /Form /FormType 1 /BBox [68 60 102 72]"
    b" /Matrix [1 0 0 1 -68 -60] /Resources << /ProcSet [/PDF] >>"
)
MARK = b"/Span << /MCID 2 >> BDC 0 0 1 rg 0 0 2 2 re f EMC "
STRICT = "unclaimed structure parent entry at parent key 10"


def strikeout(*, branches=True, compressed=False):
    """The first page's final span has MCID 2. Neither dictionary is on a page."""
    o = tagged(branching=branches)
    o[7] = stream(MARK + LAST)
    o[21] = o[21].replace(b"24 0 R", b"35 0 R 24 0 R")
    if branches:
        o[34] = o[34].replace(b"[7 9]", b"[7 10]")
    leaf = 34 if branches else 30
    o[leaf] = o[leaf].replace(b"9 26 0 R]", b"9 26 0 R 10 35 0 R]")
    o[31] = b"[null 22 0 R 35 0 R]"
    o[35] = b"<< /S /Annot /P 21 0 R /Pg 3 0 R /K [<< /Type /OBJR /Obj 36 0 R >> 2] >>"
    o[36] = (
        b"<< /Type /Annot /Subtype /StrikeOut /Rect [68 60 102 72] /F 4"
        b" /StructParent 10 /Popup 37 0 R /AP << /N 38 0 R >> /C [1 0 0]"
        b" /QuadPoints [70 70 100 70 70 62 100 62] /T (Author) /Subj (Review)"
        b" /NM (note-1) /M (D:20260101000000Z) /CreationDate (D:20260101000000Z) >>"
    )
    o[37] = (
        b"<< /Type /Annot /Subtype /Popup /Rect [110 60 210 120] /F 28"
        b" /Open false /Parent 36 0 R >>"
    )
    o[38] = (
        stream(zlib.compress(LINE), FORM + b" /Filter /FlateDecode")
        if compressed
        else stream(LINE, FORM)
    )
    return o


def flatten(data, mode="compatible", **kw):
    return p.EditSession(data).add(p.FlattenForms(mode=mode)).apply(**kw)


@pytest.mark.parametrize("branches,compressed", [(False, False), (True, True)])
@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_exact_pair_survives_with_original_order_and_links(mode, branches, compressed):
    o = strikeout(branches=branches, compressed=compressed)
    data = build(o, 1)
    for op in (p.FlattenForms(), p.FlattenForms(mode="strict")):
        with pytest.raises(p.FlattenFailedError) as err:
            p.EditSession(data).add(op).apply()
        assert err.value.detail == STRICT
    result = flatten(data, mode)
    assert result == flatten(data, mode)
    if mode == "static":
        assert result.static_loss.retained_strikeouts == 1
    else:
        assert result.static_loss is None
    assert data == build(o, 1)
    assert result.generated_appearances == result.warnings == ()
    with p.open(result.data) as public, q.open(io.BytesIO(result.data)) as doc:
        assert not p.fields(public)
        assert [len(p.annotations(public, i)) for i in range(2)] == [2, 0]
        assert [a.contents for a in p.annotations(public, 0)] == ["First", "Second"]
        page, other = [pg.obj for pg in doc.pages]
        assert all(w.Subtype == q.Name.Link for w in page.Annots) and "/Annots" not in other
        tree = doc.Root.StructTreeRoot
        assert tree.ParentTreeNextKey == 12
        nums = list(tree.ParentTree.Nums)
        assert nums[::2] == [2, 4, 9, 10]
        second, note, form2, first, link, form1 = tree.K.K
        assert (
            note.S == q.Name.Annot
            and note.P.objgen == tree.K.objgen
            and note.Pg.objgen == page.objgen
        )
        assert nums[7].objgen == nums[1][2].objgen == note.objgen
        assert [x.objgen for x in list(nums[1])[1:]] == [first.objgen, note.objgen, form1.objgen]
        assert form1.K.MCID == 3 and form2.K[0].MCID == 3
        assert first.K == second.K.MCID == 1 and link.K.Obj.objgen == page.Annots[0].objgen
        objr, mcid = note.K
        assert mcid == 2 and objr.Type == q.Name.OBJR
        mark = objr.Obj
        assert mark.Subtype == q.Name.StrikeOut and mark.StructParent == 10
        assert list(mark.QuadPoints) == [70, 70, 100, 70, 70, 62, 100, 62]
        assert list(mark.Rect) == [68, 60, 102, 72] and list(mark.C) == [1, 0, 0]
        assert bytes(mark.T) == b"Author" and bytes(mark.Subj) == b"Review"
        assert bytes(mark.CreationDate) == bytes(mark.M) == b"D:20260101000000Z"
        assert bytes(mark.NM) == b"note-1"
        assert mark.Popup.Parent.objgen == mark.objgen and mark.Popup.Open is False
        assert list(mark.Popup.Rect) == [110, 60, 210, 120]
        assert mark.AP.N.read_raw_bytes() == (zlib.compress(LINE) if compressed else LINE)
        assert mark.AP.N.read_bytes() == LINE
        assert page.Contents[2].read_bytes() == MARK + LAST
        assert mark.AP.N.objgen not in {x.objgen for x in page.Resources.XObject.values()}
        assert _shown(data).getpixel((85, 23)) == (204, 204, 204)
        assert _pixel(public.pages[0].render(pixel_format="rgb"), 85, 66) == (204, 204, 204)


@pytest.mark.parametrize(
    "obj,old,new",
    [
        (1, b"/Pages", b"/Extra 36 0 R /Pages"),
        (1, b"/Pages", b"/Extra [<< /Alias 37 0 R >>] /Pages"),
        (1, b"/Pages", b"/Extra 35 0 R /Pages"),
        (1, b"/Pages", b"/AA null /Pages"),
        (1, b"/Pages", b"/OpenAction << /S /Launch >> /Pages"),
        (3, b"14 0 R]", b"14 0 R 37 0 R]"),
        (4, b"12 0 R]", b"12 0 R 37 0 R]"),
        (5, b"/Inner", b"/Unused 38 0 R /Inner"),
        (11, b"/StructParent 8", b""),
        (13, b"/P 3 0 R", b"/Popup 37 0 R /P 3 0 R"),
        (20, b"/Intro /P", b"/Intro /P /Annot /P"),
        (20, b"/Intro /P", b"/Intro /P /Annot null"),
        (21, b"35 0 R", b""),
        (21, b"35 0 R", b"35 0 R 35 0 R"),
        (21, b"/S /Document", b"/S /Document /Pg 4 0 R"),
        (31, b"35 0 R", b"22 0 R"),
        (34, b"10 35 0 R", b"10 26 0 R"),
        (35, b"/S /Annot", b"/S /Form"),
        (35, b"/S /Annot", b"/S /Annot /NS null"),
        (35, b"/P 21", b"/P 22"),
        (35, b"/Pg 3", b"/Pg 4"),
        (35, b"/Pg 3 0 R", b""),
        (35, b"/Type /OBJR", b"/Type /OBJR /Pg 4 0 R"),
        (35, b"/Type /OBJR", b"/Type /OBJR /A null"),
        (35, b"/Obj 36", b"/Obj 37"),
        (35, b">> 2]", b">> 1]"),
        (35, b">> 2]", b">>]"),
        (35, b">> 2]", b">> 2 3]"),
        (35, b">> 2]", b">> 2.0]"),
        (36, b"/StrikeOut", b"/Highlight"),
        (36, b"/StrikeOut", b"/Widget"),
        (36, b"/F 4", b"/F 6"),
        (36, b"/F 4", b"/F 4 /AA null"),
        (36, b"/F 4", b"/F 4 /A 90 0 R"),
        (36, b"/F 4", b"/F 4 /A << /S /URI >>"),
        (36, b"/F 4", b"/F 4 /P 4 0 R"),
        (36, b"/F 4", b"/F 4 /OC null"),
        (36, b"/F 4", b"/F 4 /Extra 1"),
        (36, b"/StructParent 10", b"/StructParent 9"),
        (36, b"/StructParent 10", b"/StructParent 010000000000"),
        (36, b"/StructParent 10", b"/StructParent 10 /StructParents null"),
        (36, b"/StructParent 10", b"/StructParent 10 /Struct#50arent 10"),
        (36, b"/Popup 37 0 R", b""),
        (36, b"/Popup 37 0 R", b"/Popup 0000000000037 0 R"),
        (36, b"/Popup 37 0 R", b"/Popup null"),
        (36, b"/AP << /N 38 0 R >>", b"/AP << /N 38 0 R /R null >>"),
        (36, b"/N 38 0 R", b"/N null"),
        (36, b"/T (Author)", b"/T 97 0 R"),
        (36, b"/T (Author)", b"/T /Author"),
        (36, b"/C [1 0 0]", b"/C [1 2 0]"),
        (36, b"70 70", b"70 200"),
        (36, b"70 70", b"70"),
        (36, b"68 60 102 72", b"68 60 68 72"),
        (37, b"/Open false", b"/Open true"),
        (37, b"/Open false", b""),
        (37, b"/Open false", b"/Open null"),
        (37, b"/Open false", b"/Open false /A null"),
        (37, b"/Open false", b"/Open false /StructParent 10"),
        (37, b"/Parent 36", b"/Parent 35"),
        (37, b"/Popup", b"/Text"),
        (37, b"/F 28", b"/F 4"),
        (37, b"/F 28", b"/F 28 /AA << >>"),
        (37, b"/F 28", b"/F 28 /P 4 0 R"),
        (38, b"/Subtype /Form", b"/Subtype /Image"),
        (38, b"/Subtype /Form", b"/Subtype /Form /Ref null"),
        (38, b"/ProcSet [/PDF]", b"/ExtGState << >>"),
        (38, b"1 0 0 1 -68", b"1 0 0 0 -68"),
        (38, b"68 60 102 72", b"68 60 101 72"),
    ],
)
@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_unverified_or_shared_pairs_stay_refused(mode, obj, old, new):
    o = strikeout()
    assert old in o[obj]
    o[obj] = o[obj].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        flatten(build(o, 1), mode)


@pytest.mark.parametrize(
    "extra",
    [
        b"<< /Type /Annot /Subtype /Widget /StructParent 10 >>",
        b"<< /Extra [36 0 R] >>",
        b"<< /Type /Action /S /JavaScript >>",
        b"<< /Extra 38 0 R >>",
        b"<< /Extra 37 0 R >>",
    ],
)
@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_even_an_unlisted_object_cannot_reuse_the_link(mode, extra):
    o = strikeout()
    o[52] = extra
    with pytest.raises(p.FlattenFailedError):
        flatten(build(o, 1), mode)


@pytest.mark.parametrize(
    "payload", [b"q", b"/X Do", b"0 0 50 50 re f", b"/Span << /MCID 2 >> BDC EMC", b"bad"]
)
@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_damage_or_unsupported_graphics_in_the_unplaced_appearance(mode, payload):
    o = strikeout()
    o[38] = stream(payload, FORM + (b" /Filter /FlateDecode" if payload == b"bad" else b""))
    with pytest.raises(p.FlattenFailedError):
        flatten(build(o, 1), mode)


@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_structural_visits_and_decoding_are_bounded(mode):
    o = strikeout()
    o[38] = stream(zlib.compress(b" " * (8 * 1024 * 1024) + LINE), FORM + b" /Filter /FlateDecode")
    with pytest.raises(p.FlattenFailedError, match="excessive"):
        flatten(build(o, 1), mode)
    o = strikeout()
    o[52] = b"[" + (b"[" + b"0 " * 2048 + b"]") * 65 + b"]"
    with pytest.raises(p.FlattenFailedError, match="excessive"):
        flatten(build(o, 1), mode)
    with pytest.raises(p.LimitExceededError):
        flatten(build(strikeout(), 1), mode, limits=p.Limits(max_bytes=32))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/Open false", b"/Open true "),
        (b"/Subtype /StrikeOut", b"/Subtype /Highlight"),
        (b"/StructParent 10", b"/StructParent 11"),
        (b"/T (Author)", b"/T (Writer)"),
        (b"/Subj (Review)", b"/Subj (Secret)"),
        (b"/NM (note-1)", b"/NM (note-2)"),
        (b"/Rect [ 110 60", b"/Rect [ 111 60"),
        (b"1 0 0 RG", b"0 1 0 RG"),
        (b"/MCID 2 >> BDC", b"/MCID 8 >> BDC"),
    ],
)
@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_reopen_checks_pair_art_and_original_structure(mode, old, new, monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def changed(*args):
        written = original(*args)
        assert written.data.count(old) == 1 and len(old) == len(new)
        return replace(written, data=written.data.replace(old, new))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        flatten(build(strikeout(), 1), mode)


def _pack(o, ids):
    from synthetic.builder import build_with_object_stream

    o[40], o[41] = o.pop(7), o.pop(8)
    o[3] = o[3].replace(b"7 0 R", b"40 0 R")
    o[5] = o[5].replace(b"8 0 R", b"41 0 R")
    return build_with_object_stream(
        o, [(n, o.pop(n)) for n in ids], {n: i for i, n in enumerate(ids)}, 1, deflate=True
    )


def packed(*, duplicate=False):
    o = strikeout(compressed=True)
    if duplicate:
        o[36] = o[36].replace(b"/F 4", b"/F 4 /AA null")
    return _pack(o, [35, 36, 37, 34, 31, 21])


@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize("mode", ["compatible", "static"])
@pytest.mark.parametrize(
    "token,refused",
    [
        (b"/Name true false (t) 0.125 null", ()),
        (b"0" * 31 + b"1", ()),
        (b"0" * 32 + b"1", ("static", "compatible")),
        (b"53 0 R", ("compatible",)),
    ],
)
def test_direct_value_and_reference_rules(mode, compressed, token, refused):
    # Both walks reach this nested value outside the catalog. Only static
    # verifies an indirect number against its defining slot.
    objects = strikeout() if mode == "compatible" else tagged(branching=True)
    objects[52] = b"<< /Extra [<< /Key [" + token + b"] >>] >>"
    objects[53] = b"23"
    data = _pack(objects, [52, 53]) if compressed else build(objects, 1)
    if mode in refused:
        detail = (
            "unverified structure-only strikeout"
            if mode == "compatible"
            else "unverified static copy declarations"
        )
        with pytest.raises(p.FlattenFailedError) as err:
            flatten(data, mode)
        assert err.value.detail == detail
    else:
        with q.open(io.BytesIO(flatten(data, mode).data)) as doc:
            assert len(doc.pages) == 2 and "/AcroForm" not in doc.Root
            assert not doc.get_warnings()


@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_packed_annotations_and_number_tree_keep_their_bindings(mode):
    result = flatten(packed(), mode)
    with q.open(io.BytesIO(result.data)) as doc:
        note = doc.Root.StructTreeRoot.K.K[1]
        assert note.K[0].Obj.Popup.Parent.objgen == note.K[0].Obj.objgen
        assert note.K[0].Obj.AP.N.read_raw_bytes() == zlib.compress(LINE)
    with pytest.raises(p.FlattenFailedError):
        flatten(packed(duplicate=True), mode)


@pytest.mark.parametrize(
    "extra",
    [
        b"<< /Type /Annot /Subtype /Widget >>",
        b"<< /StructParent 9 /Subtype /Link >>",
        b"<< /Alias 34 0 R >>",
        b"<< /S (JavaScript) >>",
    ],
)
@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_unclaimed_widgets_shared_structure_nodes_and_action_strings(mode, extra):
    o = strikeout()
    o[52] = extra
    with pytest.raises(p.FlattenFailedError):
        flatten(build(o, 1), mode)


@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_a_trailer_reference_cannot_share_the_popup(mode):
    data = build(strikeout(), 1).replace(b"/Root 1 0 R", b"/Root 1 0 R /Info << /Other 37 0 R >>")
    with pytest.raises(p.FlattenFailedError):
        flatten(data, mode)


@pytest.mark.parametrize(
    "mode,detail", [("compatible", "excessive"), ("static", "4096 xref entries")]
)
def test_bound_on_number_of_active_objects(mode, detail):
    o = strikeout()
    o.update({n: b"<< >>" for n in range(100, 4200)})
    with pytest.raises(p.FlattenFailedError, match=detail):
        flatten(build(o, 1), mode)


@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_saved_page_annotations_cannot_gain_the_popup(mode, monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened
    called = []

    def changed(*args):
        written = original(*args)
        with q.open(io.BytesIO(written.data), inherit_page_attributes=False) as doc:
            popup = doc.Root.StructTreeRoot.K.K[1].K[0].Obj.Popup
            doc.pages[1].obj.Annots = q.Array([popup])
            out = io.BytesIO()
            doc.save(out, compress_streams=False)
        called.append(True)
        return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        flatten(build(strikeout(), 1), mode)
    assert called == [True]


@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_coherent_but_reordered_saved_annotation_is_refused(mode, monkeypatch):
    import re

    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def changed(*args):
        written = original(*args)
        data, swaps = re.subn(
            rb"/K \[ (\d+ 0 R) (\d+ 0 R) (\d+ 0 R)", rb"/K [ \2 \1 \3", written.data
        )
        assert swaps == 1 and len(data) == len(written.data)
        return replace(written, data=data)

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        flatten(build(strikeout(), 1), mode)


@pytest.mark.parametrize(
    "obj,old,new",
    [
        (1, b"/Fields", b"/SigFlags 1 /Fields"),
        (1, b"/Fields", b"/NeedAppearances true /Fields"),
        (1, b"/Fields", b"/XFA [] /Fields"),
        (4, b"/Annots", b"/AA << >> /Annots"),
        (12, b"/F 68", b"/F 0"),
        (12, b"/F 68", b"/F 68 /AA << >>"),
        (12, b"/F 68", b"/F 68 /A << /S /Launch >>"),
        (20, b"/RoleMap << /Intro /P >>", b"/RoleMap null"),
        (35, b">> 2]", b">> 000000000002]"),
        (36, b"/F 4", b"/F 000000000004"),
    ],
)
def test_control_declarations_and_restrictions(obj, old, new):
    o = strikeout()
    assert old in o[obj]
    o[obj] = o[obj].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        flatten(build(o, 1))


def test_encrypted_input_remains_ineligible():
    from synthetic.encryption import encrypt

    data = encrypt(build(strikeout(), 1), user="reader", owner="owner")
    with pytest.raises(p.FlattenFailedError, match="encrypted"):
        p.EditSession(data, password="owner").add(p.FlattenForms(mode="compatible")).apply()


@pytest.mark.parametrize("compressed", [False, True])
def test_static_strikeout_still_requires_exact_indirect_object_identity(compressed):
    o = strikeout()
    o.update({52: b"<< /Extra [53 0 R] >>", 53: b"23"})
    data = _pack(o, [52, 53]) if compressed else build(o, 1)
    with pytest.raises(p.FlattenFailedError, match="unverified structure-only strikeout"):
        flatten(data, "static")
