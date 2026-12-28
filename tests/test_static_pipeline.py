"""Static plans from synthetic input declarations. Never execute actions."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_static import ACTION, BLUE, BOX, FIRST, form, static
from test_flatten_static_blank import snapshot


def nested():
    """An inherited comb field, reversed widget order and one unlinked painted field."""
    o = form(False)
    del o[7], o[8]
    o.update(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [13 0 R 14 0 R] >> "
            b"/Outlines 24 0 R /OpenAction 23 0 R /MarkInfo << /Marked true >> "
            b"/StructTreeRoot 20 0 R >>",
            3: b"<< /Type /Page /Parent 2 0 R /Resources << >> /StructParents 3 /Contents 4 0 R "
            b"/Annots [5 0 R 6 0 R 15 0 R] >>",
            4: stream(b"/P << /MCID 0 >> BDC 0 1 1 rg 0 0 100 50 re f EMC"),
            5: b"<< /Subtype /Widget /F 4 /Parent 12 0 R /Rect [10 10 30 30] "
            b"/AA << /K 10 0 R >> >>",
            6: b"<< /Subtype /Widget /F 4 /Parent 12 0 R /Rect [40 10 60 30] /DA (/Helv 0 Tf) >>",
            10: ACTION,
            11: ACTION,
            12: b"<< /T (child) /TU (label-sentinel) /Parent 13 0 R /Kids 16 0 R "
            b"/AA << /K 10 0 R /F 11 0 R >> >>",
            13: b"<< /FT /Tx /T (ancestor) /V () /Ff 29360128 /MaxLen 5 /Kids [12 0 R] >>",
            14: b"<< /FT /Ch /T (choice) /Opt [[(B)(Blue)] (Red)] /V (B) /I [0] /Kids [15 0 R] >>",
            15: b"<< /Subtype /Widget /F 4 /Rect [70 10 90 30] "
            b"/Parent 14 0 R /AP << /N 17 0 R >> >>",
            16: b"[6 0 R 5 0 R]",
            17: stream(BLUE, BOX),
            20: b"<< /Type /StructTreeRoot /K 21 0 R /RoleMap 22 0 R "
            b"/ParentTree << /Nums [3 [21 0 R]] >> >>",
            21: b"<< /S /R#C3#B4le /P 20 0 R /Pg 3 0 R /K 0 /A << /O /Layout /LineHeight 12 >> >>",
            22: b"<< /R#C3#B4le /P >>",
            23: b"<< /S /GoTo /D [3 0 R /Fit] >>",
            24: b"<< /Type /Outlines /Count 0 >>",
        }
    )
    return o


def packed_form(o):
    o = o.copy()
    members = [(n, o.pop(n)) for n in (1, 5, 6, 10, 11, 12, 13, 16, 20, 21, 22, 23)]
    return build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


@pytest.mark.parametrize("packed", [False, True])
def test_one_snapshot_across_field_page_and_structure_orders(packed):
    o = nested()
    data = packed_form(o) if packed else build(o, 1)
    result = snapshot(data)
    assert result == snapshot(data)
    assert data == (packed_form(nested()) if packed else build(nested(), 1))
    assert "sentinel" not in repr(result)
    assert result.removed_actions == (p.RemovedAction(widget=FIRST, event="K", kind="JavaScript"),)
    ref = p.FieldRef(object_number=12, generation=0, path=None)
    assert result.static_loss == p.StaticLoss(
        fields=2,
        widgets=3,
        blank_widgets=2,
        alternate_names=1,
        unlinked_widgets=3,
        field_actions=tuple(
            p.RemovedFieldAction(field=ref, event=k, kind="JavaScript") for k in ("K", "F")
        ),
    )
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        pg = copy.pages[0].obj
        assert "/Annots" not in pg and "/AcroForm" not in copy.Root
        assert (
            copy.Root.OpenAction.D[0].objgen == pg.objgen
            and copy.Root.OpenAction.D[1] == q.Name.Fit
        )
        assert copy.Root.Outlines.Count == 0
        tree = copy.Root.StructTreeRoot
        assert tree.K.K == 0 and tree.K.Pg.objgen == pg.objgen and tree.K.A.LineHeight == 12
        assert tree.ParentTree.Nums[1][0].objgen == tree.K.objgen
        assert tree.RoleMap["/Rôle"] == q.Name.P and tree.K.S == q.Name("/Rôle")
        assert pg.Resources.XObject.PdfactsW0.read_bytes() == BLUE
        tail = pg.Contents[-1].read_bytes()
        assert b"1 0 0 1 70 10 cm /PdfactsW0 Do" in tail and b"MCID" not in tail
    for op in (p.FlattenForms(), p.FlattenForms(mode="strict"), p.FlattenForms(mode="compatible")):
        with pytest.raises(p.FlattenFailedError, match="additional action or script"):
            p.EditSession(data).add(op).apply()


@pytest.mark.parametrize(
    "n,old,new",
    [
        (13, b"/V ()", b"/V (x)"),
        (13, b"/V ()", b"/DV (x)"),
        (13, b"/MaxLen 5", b""),
        (13, b"/MaxLen 5", b"/MaxLen 0"),
        (13, b"29360128", b"29364224"),
        (5, b"/Parent 12", b"/Parent 13"),
        (16, b"6 0 R", b"5 0 R"),
        (1, b"/Pages", b"/Other 12 0 R /Pages"),
        (1, b"/Pages", b"/Other 16 0 R /Pages"),
        (1, b"/Pages", b"/Other 10 0 R /Pages"),
        (1, b"/Pages", b"/Other 23 0 R /Pages"),
        (5, b"/K 10", b"/F 10"),
        (6, b"/DA", b"/AA << /V 10 0 R >> /DA"),
        (5, b"/K 10 0 R", b"/K 10 0 R /#4B null"),
        (12, b"/TU", b"/A null /TU"),
        (13, b"/FT", b"/AA << /K 10 0 R >> /FT"),
        (10, b"/JS", b"/Next 11 0 R /JS"),
        (23, b"/Fit", b"/FitH"),
        (23, b"/GoTo", b"/URI"),
        (24, b"/Count 0", b"/Count 1"),
        (5, b"/Parent", b"/StructParent null /Parent"),
        (20, b"/Nums [", b"/Nums [1 21 0 R "),
        (21, b"/K 0", b"/K << /Type /OBJR /Obj 5 0 R >>"),
        (21, b"/LineHeight", b"/S /JavaScript /LineHeight"),
        (21, b"/Layout", b"/Unknown"),
        (21, b"/K 0", b"/K 1"),
        (22, b"/P >>", b"/Form >>"),
        (22, b"/P >>", b"/P /R#C3#B4le /Span >>"),
        (6, b"/DA", b"/TU null /DA"),
        (12, b"/T ", b"/DV (x) /T "),
    ],
)
def test_no_implicit_repair_or_loss(n, old, new):
    o = nested()
    assert old in o[n]
    o[n] = o[n].replace(old, new, 1)
    for data in (build(o, 1), packed_form(o)):
        with pytest.raises(p.FlattenFailedError) as failed:
            snapshot(data)
        assert "sentinel" not in str(failed.value)


def test_typed_loss_without_actions_and_nonempty_inherited_display():
    o = form(False)
    o[1] = o[1].replace(b"5 0 R", b"13 0 R")
    o[13] = b"<< /T (root) /FT /Tx /V (shown) /Kids [5 0 R] >>"
    o[5] = (
        o[5]
        .replace(b"/FT /Tx", b"/Parent 13 0 R /TU (label-sentinel)")
        .replace(b"/V (value-sentinel)", b"")
    )
    out = static(o)
    assert out.removed_actions == ()
    assert out.static_loss == p.StaticLoss(
        fields=2,
        widgets=2,
        alternate_names=1,
        blank_widgets=0,
        unlinked_widgets=0,
        field_actions=(),
    )
    with pytest.raises(AttributeError):
        out.static_loss.widgets = 4
    with pytest.raises(TypeError):
        replace(out.static_loss, alternate_names=True)
    with pytest.raises(ValueError):
        replace(out.static_loss, blank_widgets=3)
    with pytest.raises(TypeError):
        replace(out, static_loss=1)
    assert p.EditSession(build(o, 1)).add(p.FlattenForms()).apply().static_loss is None


def test_radio_button_uses_the_selected_member_only():
    o = form(False)
    o[1] = o[1].replace(b"6 0 R 5 0 R", b"13 0 R")
    o[13] = (
        b"<< /T (radio) /FT /Btn /Ff 49152 /V /Alpha /Opt [(left)(right)] /Kids [6 0 R 5 0 R] >>"
    )
    for n, key, state in [(5, b"B", b"Off"), (6, b"Alpha", b"Alpha")]:
        o[n] = (
            b"<< /Parent 13 0 R /Subtype /Widget /F 4 /Rect "
            + (b"[10 10 30 30]" if n == 5 else b"[50 10 70 30]")
            + b" /AS /"
            + state
            + b" /AP << /N << /Off 8 0 R /"
            + key
            + b" 7 0 R >> >> >>"
        )
    result = static(o)
    assert result.static_loss.fields == 1
    with q.open(io.BytesIO(result.data)) as doc:
        x = doc.pages[0].Resources.XObject
        assert x.PdfactsW0.read_bytes() == b"q Q" and x.PdfactsW1.read_bytes() == BLUE


@pytest.mark.parametrize(
    "old,new",
    [(b"/Fit", b"/XYZ"), (b"/LineHeight 12", b"/LineHeight 13"), (b"/Count 0", b"/Count 1")],
)
def test_reopen_checks_the_retained_plan(monkeypatch, old, new):
    writer = QpdfDocument.write_flattened

    def changed(*args):
        answer = writer(*args)
        assert old in answer.data
        return replace(answer, data=answer.data.replace(old, new, 1))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        static(nested())


def extended(target=25, *, alias=False, forward=False):
    """Two active object streams in one save, in either extension order."""
    import struct

    o = nested()
    if alias:
        o[1] = o[1].replace(b"/Pages", b"/Other 25 0 R /Pages")
    extends = b" /Extends 7 0 R" if forward else b""
    o[25] = stream(b"10 0 " + o.pop(10), b"/Type /ObjStm /N 1 /First 5" + extends)
    data = build_with_object_stream(o, [(11, o.pop(11))], {11: 0}, 1)
    # Update the previously free slot and the xref stream's own offset.
    entry = b"" if forward else b"/Extends %d 0 R " % target
    data = data.replace(b"7 0 obj\n<< /Type /ObjStm", b"7 0 obj\n<< " + entry + b"/Type /ObjStm")
    at = data.index(b"8 0 obj\n<< /Type /XRef")
    start = data.index(b"stream\n", at) + 7
    rows = bytearray(data[: data.rindex(b"startxref")])
    for n, kind, offset in [(8, 1, at), (10, 2, 25)]:
        struct.pack_into(">BIH", rows, start + 7 * n, kind, offset, 0)
    return bytes(rows) + b"startxref\n%d\n%%%%EOF\n" % at


@pytest.mark.parametrize("forward", [False, True])
def test_packed_extension_requires_exclusive_verified_target(forward):
    result = snapshot(extended(forward=forward))
    assert len(result.static_loss.field_actions) == 2
    with pytest.raises(p.FlattenFailedError):
        snapshot(extended(alias=True, forward=forward))


@pytest.mark.parametrize("target", [7, 17])
def test_packed_extension_refuses_self_and_other_objects(target):
    with pytest.raises(p.FlattenFailedError):
        snapshot(extended(target))


def test_same_unused_state_key_in_normal_and_down_never_selects_pressed_paint():
    o = form(False)
    o[6] = b"<< /T (off) /FT /Btn /F 4 /Subtype /Widget /Rect [50 10 70 30] /AS /Off /AP " + (
        b"<< /N << /Off 8 0 R /Use#20Me 7 0 R >> /D << /Off 7 0 R /Use#20Me 8 0 R >> >> >>"
    )
    out = static(o)
    with q.open(io.BytesIO(out.data)) as doc:
        assert doc.pages[0].Resources.XObject.PdfactsW1.read_bytes() == b"q Q"
    o[6] = o[6].replace(b"/Use#20Me 8", b"/Other#20State 8")
    with pytest.raises(p.FlattenFailedError):
        static(o)


@pytest.mark.parametrize("saved", [False, True])
def test_local_view_must_agree_with_the_action_walk(monkeypatch, saved):
    read = QpdfDocument.active_content

    def changed(self):
        facts = read(self)
        if bool(len(facts.triggers) == 1) == saved:
            return replace(
                facts,
                triggers=tuple(
                    replace(t, owner=(999, 0)) if t.event == b"OpenAction" else t
                    for t in facts.triggers
                ),
            )
        return facts

    monkeypatch.setattr(QpdfDocument, "active_content", changed)
    with pytest.raises(p.FlattenFailedError):
        static(nested())


def test_independent_widgets_do_not_change_ordinary_refusal_order():
    o = nested()
    o[1] = o[1].replace(b"/OpenAction 23 0 R", b"")
    del o[23]
    for mode in ("strict", "compatible"):
        with pytest.raises(p.FlattenFailedError, match="field /AA entry"):
            p.EditSession(build(o, 1)).add(p.FlattenForms(mode=mode)).apply()


def test_field_receipt_is_checked_and_cannot_reassign_a_widget():
    output = static(nested())
    loss = output.static_loss
    k, f = loss.field_actions
    with pytest.raises(AttributeError):
        k.event = "F"
    with pytest.raises(TypeError):
        replace(k, field=FIRST)
    v = replace(k, event="V")
    assert replace(loss, field_actions=(k, f, v)).field_actions == (k, f, v)
    with pytest.raises(ValueError):
        replace(k, event="C")
    with pytest.raises(ValueError):
        replace(k, field=p.FieldRef(object_number=None, generation=None, path=(0,)))
    for actions in ((k, k), (f, k)):
        with pytest.raises(ValueError):
            replace(loss, field_actions=actions)
    with pytest.raises(ValueError):
        replace(
            output,
            static_loss=replace(
                loss, field_actions=(replace(k, field=replace(k.field, object_number=5)),)
            ),
        )


@pytest.mark.parametrize("ff", [0, 131072, 2097152])
def test_choice_copies_saved_label_artwork_with_an_independent_export(ff):
    o = form(False)
    choice = b"/FT /Ch /Opt [[(B)(Blue)] (Red)] /Ff %d /V " % ff
    choice += b"[(B)]" if ff == 2097152 else b"(B)"
    o[5] = o[5].replace(b"/FT /Tx", choice).replace(b"/V (value-sentinel)", b"/I [0]")
    with q.open(io.BytesIO(static(o).data)) as copy:
        assert copy.pages[0].Resources.XObject.PdfactsW0.read_bytes() == BLUE
    o[5] = o[5].replace(b"/AP << /N 7 0 R >>", b"")
    with pytest.raises(p.FlattenFailedError):
        static(o)


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/Count 0", b"/Count 0 /First null"),
        (b"/T (choice)", b"/T (choice) /Parent null"),
        (b"/S /R#C3#B4le", b"/S /R#C3#B4les"),
    ],
)
def test_invalid_retained_or_discarded_relationship(old, new):
    o = {k: v.replace(old, new) for k, v in nested().items()}
    assert o != nested()
    with pytest.raises(p.FlattenFailedError):
        static(o)


@pytest.mark.parametrize("owner", [5, 12, 13, 14, 15])
@pytest.mark.parametrize(
    "target",
    [b"31 0 R", b"<< /S /Hide /T (private) >>", b"<< /O /Layout /LineHeight 12 >>"],
)
def test_primary_form_action_is_not_a_structure_attribute(owner, target):
    o = nested()
    if target == b"31 0 R":
        o[31] = b"<< /S /Hide /T (private) /Next 32 0 R >>"
        o[32] = b"<< /S /Hide /T (other) >>"
    o[owner] = o[owner].replace(b"<<", b"<< /A " + target, 1)
    if owner in (5, 15) and target == b"31 0 R":
        ref = FIRST if owner == 5 else replace(FIRST, annotation_index=2, object_number=15)
        clicks = [a for a in snapshot(build(o, 1)).removed_actions if a.event == "A"]
        assert clicks == [p.RemovedAction(widget=ref, event="A", kind="Hide", hide=(True, True))]
        o[31] = b"<< /S /ResetForm >>"
    with pytest.raises(p.FlattenFailedError) as err:
        snapshot(build(o, 1))
    if owner in (5, 15):
        slot = 0 if owner == 5 else 2
        assert (
            err.value.detail
            == f"unsupported static widget action (/A entry at input page 0, annotation {slot})"
        )
    else:
        assert err.value.detail == "unsupported form field or action (field /A entry)"


def test_attribute_failure_still_identifies_the_actual_structure_element():
    o = nested()
    o[21] = o[21].replace(b"/O /Layout", b"/O /List")
    with pytest.raises(p.FlattenFailedError) as err:
        snapshot(build(o, 1))
    assert err.value.detail == "unverified static structure attribute"
