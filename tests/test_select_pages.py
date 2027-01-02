"""Synthetic documents with explicit page identities for #746."""

import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import append_update, build, build_with_object_stream, stream
from synthetic.encryption import encrypt


def document(count=3, *, catalog=b"", annotations=None, extra=None, ink=b"0 g", inherited=None):
    refs = b" ".join(b"%d 0 R" % (3 + i) for i in range(count))
    entries = {
        "/MediaBox": b"[0 0 300 400]",
        "/CropBox": b"[5 5 295 395]",
        "/Rotate": b"90",
        "/Resources": b"<< /Font << /F 8 0 R >> >>",
    }
    if inherited is None:
        inherited = tuple(entries)

    def settings(on_parent):
        return b"".join(
            key.encode() + b" " + value + b" "
            for key, value in entries.items()
            if (key in inherited) == on_parent
        )

    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R " + catalog + b" >>",
        2: b"<< /Type /Pages /Count %d /Kids [%s] " % (count, refs) + settings(True) + b">>",
        8: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        **(extra or {}),
    }
    for i in range(count):
        objects[3 + i] = (
            b"<< /Type /Page /Parent 2 0 R /Contents %d 0 R " % (30 + i)
            + settings(False)
            + (annotations or {}).get(i, b"")
            + b" >>"
        )
        objects[30 + i] = stream(ink + b" BT /F 10 Tf 50 50 Td (%d) Tj ET" % i)
    return build(objects, 1)


def edit(data, *order):
    return p.EditSession(data).add(p.SelectPages(order)).apply()


def navigation(opening=b"<< /S /GoTo /D (middle) >>"):
    return document(
        catalog=b"/Outlines 9 0 R /Names << /Dests << /Kids [12 0 R] >> >> "
        b"/Dests << /old [4 0 R /Fit] >> /OpenAction " + opening,
        annotations={0: b"/Annots [13 0 R 14 0 R 15 0 R 16 0 R 17 0 R]"},
        extra={
            9: b"<< /First 10 0 R /Last 10 0 R >>",
            10: b"<< /Parent 9 0 R /Title (Parent) /First 11 0 R /Last 11 0 R "
            b"/Count 1 /Dest [4 0 R /Fit] >>",
            11: b"<< /Parent 10 0 R /Title (Child) /A << /S /GoTo /D (end) >> >>",
            12: b"<< /Limits [(end) (middle)] /Names [(end) [5 0 R /Fit] "
            b"(middle) << /D [4 0 R /Fit] >>] >>",
            13: link(b"/Dest [4 0 R /Fit]"),
            14: link(b"/A << /S /GoTo /D (middle) >>"),
            15: link(b"/Dest (end)"),
            16: link(b"/Dest [5 0 R /XYZ 2 null 1]"),
            17: link(b"/Dest /old"),
        },
    )


def link(target):
    return b"<< /Type /Annot /Subtype /Link /Rect [5 10 15 20] /P 3 0 R " + target + b" >>"


def test_reorder():
    out = edit(navigation(), 2, 1, 0)
    assert out.page_count == 3
    assert out.carried == p.PageSelectionReport(page_map=(2, 1, 0))
    with p.open(out.data) as doc:
        for index, old in enumerate((2, 1, 0)):
            assert doc.pages[index].geometry.rotation == 90
            assert doc.pages[index].geometry.visible_box == p.Rect(5, 5, 295, 395)
            assert p.glyphs(doc, index, rules=p.TextRules.V2)[0].text == str(old)
        a, b, c, d, e = p.links(doc, 2)
        assert a.target.page_index == b.target.destination.page_index == e.target.page_index == 1
        assert c.target.page_index == d.target.page_index == 0
        parent, child = p.outline(doc)
        assert parent.target.page_index == 1 and child.target.destination.page_index == 0
        assert p.page_labels(doc) is None


@pytest.mark.parametrize(
    "opening,removed",
    [
        (b"<< /S /GoTo /D (middle) >>", True),
        (b"[4 0 R /Fit]", True),
        (b"[3 0 R /Fit]", False),
        (b"<< /S /URI /URI (https://example.invalid/) >>", False),
    ],
)
def test_delete_and_report(opening, removed):
    out = edit(navigation(opening), 0, 2)
    assert out.carried == p.PageSelectionReport(
        page_map=(0, None, 1),
        removed_links=tuple(
            p.AnnotationRef(
                page_index=0, annotation_index=i, object_number=n, generation=0, kind="Link"
            )
            for i, n in [(0, 13), (1, 14), (4, 17)]
        ),
        cleared_bookmarks=(("Parent",),),
        removed_destinations=(b"middle", b"old"),
        removed_open_action=removed,
    )
    with p.open(out.data) as doc:
        first, last = p.links(doc, 0)
        assert first.target.written == b"end"
        assert first.target.page_index == last.target.page_index == 1
        assert last.target.view.parameters == (2, None, 1)
        parent, child = p.outline(doc)
        assert (parent.title, parent.target, child.title, child.parent) == (
            "Parent",
            None,
            "Child",
            0,
        )
        assert child.target.destination.page_index == 1


def test_nested_bookmark_loss():
    out = edit(navigation(), 0, 1)
    assert out.carried.cleared_bookmarks == (("Parent", "Child"),)
    assert out.carried.removed_destinations == (b"end",)
    with p.open(out.data) as doc:
        assert p.outline(doc)[1].target is None


@pytest.mark.parametrize(
    "order,labels",
    [
        ((4, 3, 2, 0), ("3", "2", "1", "i")),
        ((1, 2, 3, 4), ("ii", "1", "2", "3")),
        ((3, 4, 0, 1), ("2", "3", "i", "ii")),
    ],
)
def test_label_runs(order, labels):
    source = document(5, catalog=b"/PageLabels << /Nums [0 << /S /r >> 2 << /S /D >>] >>")
    with p.open(edit(source, *order).data) as doc:
        assert p.page_labels(doc) == labels


def test_prefix_only():
    data = document(catalog=b"/PageLabels << /Nums [0 << /P (cover) >>] >>")
    with p.open(edit(data, 2, 0).data) as doc:
        assert p.page_labels(doc) == ("cover", "cover")


@pytest.mark.parametrize(
    "catalog,reason",
    [
        (b"/PageLabels << /Nums [0 << /S /Wrong >>] >>", "PageLabels"),
        (b"/Outlines << /First 3 0 R >>", "Outlines"),
        (b"/Dests << /broken [2 0 R /Fit] >>", "Dests"),
        (b"/OpenAction << /S /GoTo /D (missing) >>", "OpenAction"),
    ],
)
def test_unknown_refuses(catalog, reason):
    with pytest.raises(p.PageEditFailedError, match=reason):
        edit(document(catalog=catalog), 0, 2)


def test_unknown_link_names_ref():
    source = document(annotations={0: b"/Annots [13 0 R]"}, extra={13: link(b"/Dest (missing)")})
    with pytest.raises(p.PageEditFailedError, match="13"):
        edit(source, 0, 2)


@pytest.mark.parametrize(
    "catalog,reason",
    [
        (b"/StructTreeRoot << /K << /Pg 4 0 R >> >>", "/StructTreeRoot/K/Pg"),
        (b"/Threads [<< /F << /P 4 0 R >> >>]", "/Threads"),
        (b"/Other [[4 0 R]]", "/Other"),
    ],
)
def test_only_deletion_leaves_a_dangling_reference(catalog, reason):
    source = document(catalog=catalog)
    assert edit(source, 2, 1, 0).page_count == 3
    with pytest.raises(p.PageEditFailedError, match=reason):
        edit(source, 0, 2)


@pytest.mark.parametrize("where", [b"", b"/P 4 0 R"])
def test_removed_widget_even_without_back_pointer(where):
    source = document(
        catalog=b"/AcroForm << /Fields [9 0 R] >>",
        annotations={1: b"/Annots [9 0 R]"},
        extra={9: b"<< /FT /Tx /T (f) /Subtype /Widget /Rect [10 10 30 30] " + where + b" >>"},
    )
    with p.open(edit(source, 2, 1, 0).data) as doc:
        assert len(p.widgets(doc, 1)) == 1
    result = edit(source, 0, 2)
    removed = p.AnnotationRef(
        page_index=1, annotation_index=0, kind="Widget", object_number=9, generation=0
    )
    assert result.carried.removed_widgets == ((removed, "f"),)
    assert result.carried.removed_fields == ("f",)
    with p.open(result.data) as doc:
        assert p.fields(doc) == ()
        assert p.widgets(doc, 0) == p.widgets(doc, 1) == ()


@pytest.mark.parametrize(
    "tail", [b"/P 4 0 R", b"/A << /S /GoTo /D [4 0 R /Fit] >>", b"/A << /S /GoTo /D /lost >>"]
)
def test_other_annotation(tail):
    data = document(
        catalog=b"/Dests << /lost [4 0 R /Fit] >>",
        annotations={0: b"/Annots [9 0 R]"},
        extra={9: b"<< /Subtype /Text /Rect [10 10 20 20] " + tail + b" >>"},
    )
    with pytest.raises(p.PageEditFailedError, match="/Annots"):
        edit(data, 0, 2)


def test_inputs():
    for order in [(), (1, 1)]:
        with pytest.raises(ValueError):
            p.SelectPages(order)
    for wrong in [(True,), (2.0,), [0]]:
        with pytest.raises(TypeError):
            p.SelectPages(wrong)
    for i in (-1, 3):
        with pytest.raises(p.PageEditFailedError):
            edit(document(), i)
    for op in [p.SelectPages((0,)), p.RotatePage(0, 1), p.Rewrite()]:
        with pytest.raises(p.PageEditFailedError):
            p.EditSession(document()).add(op).add(p.SelectPages((0,))).apply()


def test_encrypted_and_signed():
    with pytest.raises(p.PageEditFailedError, match="encrypted"):
        edit(encrypt(document(), user="secret", owner="owner"), 0)
    with pytest.raises(p.PageEditFailedError, match="signature"):
        edit(document(catalog=b"/Perms << >>"), 0)


@pytest.mark.parametrize(
    "options",
    [
        dict(ink=b"1 g"),
        dict(catalog=b"/PageLabels << /Nums [0 << /S /D >>] >>"),
        dict(
            catalog=b"/Other << /Pg 9 0 R >>", extra={9: b"<< /Type /Page /MediaBox [0 0 30 40] >>"}
        ),
        dict(catalog=b"/OpenAction [3 0 R /Fit]"),
    ],
)
def test_reopened_copy_is_checked(monkeypatch, options):
    changed = document(inherited=(), **options)
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError):
        edit(document(), 0, 1, 2)


def test_deleting_the_last_destination_and_link():
    data = document(
        catalog=b"/Names << /Dests << /Names [(only) [4 0 R /Fit]] >> >>",
        annotations={0: b"/Annots [13 0 R]"},
        extra={13: link(b"/Dest (only)")},
    )
    out = edit(data, 0)
    assert out.carried.removed_destinations == (b"only",)
    with p.open(out.data) as doc:
        assert p.links(doc, 0) == ()


def test_reference_walk_handles_cycles_and_stream_dictionaries():
    data = document(
        catalog=b"/Other 9 0 R",
        extra={
            9: b"<< /Self 9 0 R /Body 10 0 R >>",
            10: stream(b"q Q", b"/Pg 4 0 R"),
        },
    )
    assert edit(data, 2, 1, 0).page_count == 3
    with pytest.raises(p.PageEditFailedError, match="/Other/Body/Pg"):
        edit(data, 0, 2)


def test_dangling_named_action_in_another_chain():
    data = document(
        catalog=b"/Dests << /gone [4 0 R /Fit] >> /OpenAction << /S /Named "
        b"/N /Print /Next << /S /GoTo /D /gone >> >>"
    )
    with pytest.raises(p.PageEditFailedError, match="/OpenAction/Next/D"):
        edit(data, 0, 2)


def test_removing_the_only_widget_also_removes_its_separate_field():
    data = document(
        annotations={1: b"/Annots [10 0 R]"},
        catalog=b"/AcroForm << /Fields [9 0 R] >>",
        extra={
            9: b"<< /FT /Tx /T (f) /Kids [10 0 R] >>",
            10: b"<< /Subtype /Widget /Parent 9 0 R /Rect [20 20 30 30] >>",
        },
    )
    result = edit(data, 0, 2)
    removed = p.AnnotationRef(
        page_index=1, annotation_index=0, kind="Widget", object_number=10, generation=0
    )
    assert result.carried.removed_widgets == ((removed, "f"),)
    assert result.carried.removed_fields == ("f",)
    with p.open(result.data) as doc:
        assert p.fields(doc) == ()


def nested_pages(extra=b""):
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 3 /Kids [6 0 R 5 0 R] /MediaBox [0 0 300 400] >>",
            3: b"<< /Type /Page /Parent 6 0 R /Contents 7 0 R >>",
            4: b"<< /Type /Page /Parent 6 0 R >>",
            5: b"<< /Type /Page /Parent 2 0 R /Rotate 180 >>",
            6: b"<< /Type /Pages /Count 2 /Parent 2 0 R /Kids [3 0 R 4 0 R] /Rotate 90 "
            b"/MediaBox [0 0 150 250] /CropBox [5 10 135 230] "
            b"/Resources << /Font << /F 8 0 R >> >> " + extra + b" >>",
            7: stream(b"BT /F 10 Tf 50 50 Td (X) Tj ET"),
            8: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
        1,
    )


def test_different_ancestors():
    with p.open(edit(nested_pages(), 2, 0).data) as doc:
        assert doc.pages[0].geometry.rotation == 180
        assert doc.pages[0].geometry.visible_box == p.Rect(0, 0, 300, 400)
        assert doc.pages[1].geometry.rotation == 90
        assert doc.pages[1].geometry.visible_box == p.Rect(5, 10, 135, 230)
        assert p.glyphs(doc, 1, rules=p.TextRules.V2)[0].text == "X"


def test_rebuilding_a_tree_must_not_hide_an_unsupported_reference():
    with pytest.raises(p.PageEditFailedError, match="/Pages.*Other"):
        edit(nested_pages(b"/Other << /Pg 4 0 R >>"), 2, 0)


@pytest.mark.parametrize(
    "catalog,reason",
    [
        (b"/PageLabels << /Nums [0 << /S /D >>] /Extra 4 0 R >>", "/PageLabels/Extra"),
        (
            b"/Names << /Dests << /Names [(gone) [4 0 R /Fit]] /Extra 4 0 R >> >>",
            "/Names/Dests/Extra",
        ),
        (
            b"/OpenAction << /S /GoTo /D [4 0 R /Fit] /Next << /S /Named /N /Print >> >>",
            "/OpenAction/Next",
        ),
    ],
)
def test_unhandled_entries_on_rebuilt_trees_and_actions(catalog, reason):
    with pytest.raises(p.PageEditFailedError, match=reason):
        edit(document(catalog=catalog), 0, 2)


def test_opening_action_bytes_are_bound_even_without_a_local_target(monkeypatch):
    before = document(catalog=b"/OpenAction << /S /Named /N /Print >>")
    after = document(inherited=(), catalog=b"/OpenAction << /S /Named /N /NextPage >>")
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: after)
    with pytest.raises(p.PageEditFailedError):
        edit(before, 0, 1, 2)


def test_competing_unused_names_must_not_be_retargeted():
    data = document(
        catalog=b"/Dests << /key [4 0 R /Fit] >> "
        b"/Names << /Dests << /Names [(key) [5 0 R /Fit]] >> >>"
    )
    with pytest.raises(p.PageEditFailedError, match="/Dests"):
        edit(data, 0, 2)


def test_the_label_tree_preserves_run_boundaries_and_adjusted_starts():
    data = document(5, catalog=b"/PageLabels << /Nums [0 << /S /r >> 2 << /S /D /St 9 >>] >>")
    with p.open(edit(data, 3, 4, 1, 2).data) as doc:
        with doc._access() as access:
            ranges = access.label_ranges(4)
        assert [(r.index, r.style, r.start) for r in ranges] == [
            (0, b"D", 10),
            (2, b"r", 2),
            (3, b"D", 9),
        ]


def test_equal_printed_labels_do_not_prove_the_requested_runs(monkeypatch):
    data = document(catalog=b"/PageLabels << /Nums [0 << /S /D >>] >>")
    changed = document(
        inherited=(), catalog=b"/PageLabels << /Nums [0 << /S /D >> 1 << /S /D /St 2 >>] >>"
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match="label"):
        edit(data, 0, 1, 2)


def test_an_orphan_widget_cannot_leave_its_field_behind():
    data = document(
        annotations={1: b"/Annots [10 0 R]"},
        catalog=b"/AcroForm << /Fields [9 0 R] >>",
        extra={
            9: b"<< /FT /Tx /T (f) >>",
            10: b"<< /Subtype /Widget /Parent 9 0 R /Rect [20 20 30 30] >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match="/AcroForm/Fields"):
        edit(data, 0, 2)


def test_the_reference_walk_refuses_excessive_depth():
    extra = {i: b"<< /Child %d 0 R >>" % (i + 1) for i in range(50, 310)}
    extra[310] = b"<< >>"
    with pytest.raises(p.PageEditFailedError, match="reference walk.*Other"):
        edit(document(catalog=b"/Other 50 0 R", extra=extra), 0)


def test_selection_receipt_validation():
    with pytest.raises(ValueError):
        p.PageSelectionReport(page_map=(0, 0))
    with pytest.raises(TypeError):
        p.PageSelectionReport(page_map=(0, True))
    with pytest.raises(ValueError):
        p.PageSelectionReport(page_map=(0,), removed_destinations=(b"one", b"one"))
    with pytest.raises(TypeError):
        p.PageSelectionReport(page_map=(0,), cleared_bookmarks=((),))
    with pytest.raises(ValueError):
        p.Edited(
            data=document(), page_count=3, warnings=(), carried=p.PageSelectionReport(page_map=(0,))
        )
    assert p.EditSession(document()).add(p.RotatePage(0, 1)).apply().carried is None


def test_reference_walk_starts_at_the_trailer_before_and_after_writing(monkeypatch):
    def trailer_ref(data, number):
        return data.replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Extra [%d 0 R] >>" % number)

    with pytest.raises(p.PageEditFailedError, match=r"trailer/Extra\[0\]"):
        edit(trailer_ref(document(), 4), 0, 2)
    extra = {9: b"<< /Type /Page /MediaBox [0 0 30 40] >>"}
    wrong = trailer_ref(document(extra=extra), 9)
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: wrong)
    with pytest.raises(p.PageEditFailedError, match=r"trailer/Extra\[0\]"):
        edit(document(), 0, 1, 2)


def test_replacing_parent_must_not_hide_a_pointer_to_another_page():
    data = document().replace(b"/Parent 2 0 R", b"/Parent 4 0 R", 1)
    with pytest.raises(p.PageEditFailedError, match="/Parent"):
        edit(data, 0, 2)


def test_reopened_parent_must_point_to_the_actual_parent(monkeypatch):
    data = document().replace(b"/Parent 2 0 R", b"/Parent 4 0 R", 1)
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: data)
    with pytest.raises(p.PageEditFailedError, match="/Parent"):
        edit(document(), 0, 1, 2)


def aliased_bookmark(catalog=b"", annotation=False):
    return document(
        catalog=b"/Outlines 9 0 R " + catalog,
        annotations={0: b"/Annots [10 0 R]"} if annotation else None,
        extra={
            9: b"<< /First 10 0 R /Last 10 0 R >>",
            10: b"<< /Parent 9 0 R /Title (A) /Type /Annot /Subtype /Screen /P 3 0 R "
            b"/Rect [20 20 40 40] /A << /S /GoTo /D [4 0 R /Fit] >> >>",
        },
    )


def test_a_bookmark_must_not_strip_an_aliased_annotation_action():
    with pytest.raises(p.PageEditFailedError, match=r"/Pages/Kids\[0\]/Annots\[0\]"):
        edit(aliased_bookmark(annotation=True), 0, 2)


@pytest.mark.parametrize(
    "alias", [b"/Alias 10 0 R", b"/Z [10 0 R]", b"/OutlinesAlias << /First 10 0 R >>"]
)
def test_a_cleared_item_must_only_have_outline_edges(alias):
    with pytest.raises(p.PageEditFailedError, match=alias.split()[0].decode()):
        edit(aliased_bookmark(alias), 0, 2)


@pytest.mark.parametrize(
    "catalog,reason",
    [
        (
            b"/PageLabels << /Nums [0 << /S /D >> 1 << /S /D /Private "
            b"<< /Pg 4 0 R >> >> 2 << /S /D >>] >>",
            "/PageLabels.*Private",
        ),
        (b"/Dests << /x << /D [4 0 R /Fit] /Private << /Pg 4 0 R >> >> >>", "/Dests.*Private"),
        (
            b"/Names << /Dests << /Names [(x) << /D [4 0 R /Fit] "
            b"/Private << /Pg 4 0 R >> >>] >> >>",
            "/Names/Dests.*Private",
        ),
        (b"/OpenAction << /S /GoTo /D [4 0 R /Fit] /Extra 4 0 R >>", "/OpenAction/Extra"),
    ],
)
def test_unhandled_edges_are_checked_before_discard(catalog, reason):
    with pytest.raises(p.PageEditFailedError, match=reason):
        edit(document(catalog=catalog), 0, 2)


def test_cleared_bookmark_action_has_an_unsupported_edge():
    data = document(
        catalog=b"/Outlines 9 0 R",
        extra={
            9: b"<< /First 10 0 R /Last 10 0 R >>",
            10: b"<< /Parent 9 0 R /Title (A) /A << /S /GoTo /D [4 0 R /Fit] /Private 4 0 R >> >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match="/Outlines.*A/Private"):
        edit(data, 0, 2)


@pytest.mark.parametrize("value", [b"42", b"10 0 R", b"4 0 R"])
def test_path_limit_precedes_leaf_identity_and_dangling_checks(value):
    data = document(
        extra={9: b"<< /A 10 0 R /" + b"z" * 8200 + b" " + value + b" >>", 10: b"<< >>"}
    )
    data = data.replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Info 9 0 R >>")
    with pytest.raises(p.PageEditFailedError, match="bound.*trailer/Info") as exc:
        edit(data, 0, 2)
    assert len(exc.value.detail) < 256


@pytest.mark.parametrize(
    "inherited", [None, ("/MediaBox",), ("/CropBox",), ("/Rotate",), ("/Resources",)]
)
def test_reopen_proves_local_page_entries(monkeypatch, inherited):
    changed = document(inherited=inherited)
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match="local"):
        edit(document(), 0, 1, 2)


def test_unsupported_label_metadata_must_not_disappear():
    data = document(catalog=b"/PageLabels << /Nums [0 << /S /D /Private (entry) >>] >>")
    with pytest.raises(p.PageEditFailedError, match="/PageLabels.*Private"):
        edit(data, 0, 2)


def test_deleting_a_link_cannot_hide_a_second_page_pointer():
    data = document(
        annotations={0: b"/Annots [13 0 R]"},
        extra={13: link(b"/Dest [4 0 R /Fit] /Private << /Pg 4 0 R >>")},
    )
    with pytest.raises(p.PageEditFailedError, match=r"Annots\[0\]/Private/Pg"):
        edit(data, 0, 2)


def test_proven_outline_sibling_and_parent_edges_still_allow_clearing():
    data = document(
        catalog=b"/Outlines 9 0 R",
        extra={
            9: b"<< /First 10 0 R /Last 12 0 R >>",
            10: b"<< /Parent 9 0 R /Title (A) /Next 11 0 R >>",
            11: b"<< /Parent 9 0 R /Title (B) /Prev 10 0 R /Next 12 0 R /Dest [4 0 R /Fit] >>",
            12: b"<< /Parent 9 0 R /Title (C) /Prev 11 0 R >>",
        },
    )
    out = edit(data, 0, 2)
    assert out.carried.cleared_bookmarks == (("B",),)
    with p.open(out.data) as doc:
        assert [x.title for x in p.outline(doc)] == ["A", "B", "C"]


def test_typed_goto_and_plain_destination_wrapper_may_be_removed():
    data = document(
        catalog=b"/Dests << /x << /D [4 0 R /Fit] >> >> "
        b"/OpenAction << /Type /Action /S /GoTo /D /x >>"
    )
    out = edit(data, 0, 2)
    assert out.carried.removed_destinations == (b"x",)
    assert out.carried.removed_open_action


def test_an_alias_to_an_unchanged_bookmark_keeps_the_action():
    out = edit(aliased_bookmark(annotation=True), 2, 1, 0)
    assert out.carried.cleared_bookmarks == ()
    with p.open(out.data) as doc:
        assert p.outline(doc)[0].target.destination.page_index == 1


def test_correct_local_substitution_is_a_positive_control(monkeypatch):
    data = document(inherited=())
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: data)
    assert edit(document(), 0, 1, 2).page_count == 3


def test_reopened_label_entry_with_extra_key_is_not_verified(monkeypatch):
    data = document(catalog=b"/PageLabels << /Nums [0 << /S /D >>] >>")
    changed = document(
        inherited=(), catalog=b"/PageLabels << /Nums [0 << /S /D /Private (bad) >>] >>"
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match="/PageLabels.*Private"):
        edit(data, 0, 1, 2)


def shadowed(
    *,
    intermediate=False,
    packed=False,
    extra=b"/Pg 4 0 R",
    active=False,
    action=False,
    tree_entry=b"",
    replacement=None,
):
    """Object 4 is omitted. A local /Resources hides the ancestor's Form."""
    catalog = b"/Dests << /gone [4 0 R /Fit] >>" if action else b""
    ancestor = b"/Resources 10 0 R " + tree_entry
    parent = 6 if intermediate else 2
    kids = b"6 0 R 5 0 R" if intermediate else b"3 0 R 4 0 R 5 0 R"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R " + catalog + b" >>",
        2: b"<< /Type /Pages /MediaBox [0 0 300 400] /Count 3 /Kids ["
        + kids
        + b"] "
        + (b"" if intermediate else ancestor)
        + b" >>",
        3: b"<< /Type /Page /Parent %d 0 R " % parent
        + (b"" if active else b"/Resources << >>")
        + b" >>",
        4: b"<< /Type /Page /Parent %d 0 R /Resources << >> >>" % parent,
        5: b"<< /Type /Page /Parent 2 0 R /Resources << >> >>",
        9: form_with(extra),
        10: b"<< /XObject << /F 9 0 R >> >>",
    }
    if intermediate:
        objects[6] = (
            b"<< /Type /Pages /Parent 2 0 R /Kids [3 0 R 4 0 R] /Count 2 " + ancestor + b" >>"
        )
    if packed:
        return build_with_object_stream(objects, [(10, objects.pop(10))], {10: 0}, 1, deflate=True)
    data = build(objects, 1)
    if replacement is not None:
        data = append_update(data, {9: form_with(replacement)}, 1)
    return data


def form_with(extra):
    return stream(
        b"q Q", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10] /Extra << " + extra + b" >>"
    )


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"intermediate": True},
        {"packed": True},
        {"active": True},
        {"extra": b"/Pg 3 0 R", "replacement": b"/Pg 4 0 R"},
    ],
)
def test_every_ancestor_resource_is_checked(options):
    path = r"/Pages/Kids\[0\]" if options.get("intermediate") else "/Pages"
    with pytest.raises(p.PageEditFailedError, match=path + "/Resources/XObject/F/Extra/Pg"):
        edit(shadowed(**options), 0, 2)


def test_an_inherited_resource_can_reference_a_removed_name():
    with pytest.raises(p.PageEditFailedError, match="/Resources/XObject/F/Extra/D"):
        edit(shadowed(action=True, extra=b"/S /GoTo /D /gone"), 0, 2)


@pytest.mark.parametrize(
    "options",
    [
        {"extra": b""},
        {"intermediate": True, "extra": b"/Pg 3 0 R"},
        {"replacement": b"/Pg 5 0 R"},
        {"packed": True, "extra": b"/Key 42"},
    ],
)
def test_unused_resources_and_obsolete_references_are_harmless(options):
    assert edit(shadowed(**options), 0, 2).carried == p.PageSelectionReport(page_map=(0, None, 1))


@pytest.mark.parametrize(
    "key,value",
    [
        (b"/Rotate", b"4 0 R"),
        (b"/CropBox", b"[0 0 4 0 R 100]"),
    ],
)
def test_a_replaced_slot_must_have_the_expected_shape(key, value):
    data = shadowed(extra=b"", tree_entry=key + b" " + value)
    # Override the broken entry even on the page we remove.
    local = b"/Rotate 90" if key == b"/Rotate" else b"/CropBox [0 0 100 200]"
    data = append_update(
        data,
        {i: b"<< /Type /Page /Parent 2 0 R /Resources << >> " + local + b" >>" for i in (3, 4, 5)},
        1,
    )
    with pytest.raises(p.PageEditFailedError, match="/Pages" + key.decode()):
        edit(data, 0, 2)


@pytest.mark.parametrize(
    "opening",
    [
        b"10 0 R",
        b"<< /S /Named /N /FirstPage /Next [10 0 R] >>",
        b"<< /S /Named /N /FirstPage /Next << /S /Named /N /FirstPage /Next 10 0 R >> >>",
    ],
)
def test_an_outline_sibling_edge_cannot_double_as_an_action_chain(opening):
    data = document(
        catalog=b"/Outlines 9 0 R /OpenAction " + opening,
        extra={
            9: b"<< /First 10 0 R /Last 11 0 R >>",
            10: b"<< /Parent 9 0 R /Title (A) /Next 11 0 R /S /Named /N /FirstPage >>",
            11: b"<< /Parent 9 0 R /Prev 10 0 R /Title (B) /A << /S /GoTo /D [4 0 R /Fit] >> "
            b"/S /Named /N /LastPage >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match="/OpenAction"):
        edit(data, 0, 2)
    assert edit(data, 2, 1, 0).carried.cleared_bookmarks == ()


def test_writer_substitution_cannot_bypass_outline_admission(monkeypatch):
    changed = document(
        1,
        inherited=(),
        catalog=b"/Outlines 9 0 R",
        annotations={0: b"/Annots [10 0 R]"},
        extra={
            9: b"<< /First 10 0 R /Last 10 0 R >>",
            10: b"<< /Parent 9 0 R /Title (A) /Type /Annot /Subtype /Screen /P 3 0 R "
            b"/Rect [20 20 40 40] >>",
        },
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match=r"/Annots\[0\]"):
        edit(aliased_bookmark(annotation=True), 0)


def test_writer_substitution_cannot_bypass_label_admission(monkeypatch):
    source = document(catalog=b"/PageLabels << /Nums [0 << /S /D /Private (entry) >>] >>")
    changed = document(inherited=(), catalog=b"/PageLabels << /Nums [0 << /S /D >>] >>")
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match="/PageLabels.*Private"):
        edit(source, 0, 1, 2)


def test_writer_substitution_cannot_discard_a_trailer_reference(monkeypatch):
    source = document().replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Extra [4 0 R] >>")
    changed = document(1, inherited=())
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match=r"trailer/Extra\[0\]"):
        edit(source, 0)


def test_discarded_resource_cannot_refer_to_an_omitted_annotation():
    data = shadowed(extra=b"/Other 11 0 R")
    data = append_update(
        data,
        {
            4: b"<< /Type /Page /Parent 2 0 R /Annots [11 0 R] /Resources << >> >>",
            11: b"<< /Subtype /Text /Rect [10 10 30 30] >>",
        },
        1,
    )
    with pytest.raises(p.PageEditFailedError, match="/Pages/Resources/XObject/F/Extra/Other"):
        edit(data, 0, 2)


def names_alias(*, owner, target=4, shared=True, sibling=None):
    """Object 9 is /Names. Only an explicit alias connects it to page 1."""
    names = b"/Dests << /Names [(x) [%d 0 R /Fit]] >> " % target
    if sibling is not None:
        names += sibling + b" << /Names [(a) 12 0 R] >> "
    widget = b"/Type /Annot /Subtype /Widget /Rect [20 20 40 40]"
    if owner:
        attrs = b"/FT /Tx /T (t)"
        widget += b" /Parent 9 0 R" if shared else b" /Parent 11 0 R"
    else:
        attrs = widget
    return document(
        catalog=b"/Names 9 0 R",
        annotations={1: b"/Annots [9 0 R]" if shared and not owner else b"/Annots [10 0 R]"},
        extra={
            9: b"<< " + names + attrs + b" >>",
            10: b"<< " + widget + b" >>",
            11: b"<< /FT /Tx /T (t) >>",
            12: b"<< >>",
        },
    )


@pytest.mark.parametrize("owner", [False, True])
@pytest.mark.parametrize("sibling", [None, b"/AP", b"/EmbeddedFiles", b"/JavaScript"])
def test_rebuilding_names_cannot_copy_an_omitted_widget_or_owner(owner, sibling):
    data = names_alias(owner=owner, sibling=sibling)
    with pytest.raises(p.PageEditFailedError, match="trailer/Root/Names "):
        edit(data, 0, 2)
    assert edit(data, 2, 1, 0).carried == p.PageSelectionReport(page_map=(2, 1, 0))


@pytest.mark.parametrize("owner", [False, True])
@pytest.mark.parametrize("target", [4, 5])
def test_names_identity_is_checked_before_writing(monkeypatch, owner, target):
    def unexpected_write(*args):
        pytest.fail("the original /Names alias reached the writer")

    monkeypatch.setattr(QpdfDocument, "write_selection", unexpected_write)
    with pytest.raises(p.PageEditFailedError, match="trailer/Root/Names "):
        edit(names_alias(owner=owner, target=target), 0, 2)


@pytest.mark.parametrize("owner", [False, True])
@pytest.mark.parametrize("target", [4, 5])
def test_distinct_containers_are_checked_by_annotation_content_on_reopen(owner, target):
    data = names_alias(owner=owner, target=target, shared=False)
    if not owner:
        # Distinct objects pass source admission. A matching annotation
        # in the saved file cannot be distinguished from a copied one.
        with pytest.raises(p.PageEditFailedError, match="trailer/Root/Names.*matches"):
            edit(data, 0, 2)
        return
    out = edit(data, 0, 2)
    assert out.carried == p.PageSelectionReport(
        page_map=(0, None, 1),
        removed_destinations=(b"x",) if target == 4 else (),
        removed_widgets=(
            (
                p.AnnotationRef(
                    page_index=1, annotation_index=0, kind="Widget", object_number=10, generation=0
                ),
                "t",
            ),
        ),
    )


@pytest.mark.parametrize(
    "catalog,container,path",
    [
        (b"/Names << /Dests 9 0 R >>", b"/Names [(x) [4 0 R /Fit]]", "/Names/Dests"),
        (
            b"/Names << /Dests << /Kids [9 0 R] >> >>",
            b"/Limits [(x) (x)] /Names [(x) [4 0 R /Fit]]",
            r"/Names/Dests/Kids\[0\]",
        ),
        (b"/Dests 9 0 R", b"/x [4 0 R /Fit]", "/Dests"),
        (b"/PageLabels 9 0 R", b"/Nums [0 << /S /D >>]", "/PageLabels"),
        (
            b"/PageLabels << /Kids [9 0 R] >>",
            b"/Limits [0 0] /Nums [0 << /S /D >>]",
            r"/PageLabels/Kids\[0\]",
        ),
        (b"/PageLabels << /Nums [0 9 0 R] >>", b"/S /D", r"/PageLabels/Nums\[1\]"),
    ],
)
def test_a_rebuilt_tree_cannot_hide_a_widget_owner(catalog, container, path):
    data = document(
        catalog=catalog,
        annotations={1: b"/Annots [10 0 R]"},
        extra={
            9: b"<< " + container + b" >>",
            10: b"<< /Type /Annot /Subtype /Widget /Rect [20 20 40 40] /Parent 9 0 R >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match="trailer/Root" + path):
        edit(data, 0, 2)


@pytest.mark.parametrize("key", [b"/AP", b"/EmbeddedFiles", b"/JavaScript"])
@pytest.mark.parametrize("owner", [False, True])
def test_other_name_trees_keep_their_original_incoming_edges(key, owner):
    role = b"/FT /Tx /T (t)" if owner else b"/Type /Annot /Subtype /Widget /Rect [20 20 40 40]"
    data = document(
        catalog=b"/Names << /Dests << /Names [(x) [4 0 R /Fit]] >> " + key + b" 9 0 R >>",
        annotations={1: b"/Annots [10 0 R]" if owner else b"/Annots [9 0 R]"},
        extra={
            9: b"<< /Names [(a) 12 0 R] " + role + b" >>",
            10: b"<< /Subtype /Widget /Rect [20 20 40 40] /Parent 9 0 R >>",
            12: b"<< >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match="trailer/Root/Names" + key.decode()):
        edit(data, 0, 2)


def test_localized_writer_substitution_cannot_conceal_an_indirect_names_alias(monkeypatch):
    changed = document(
        1,
        inherited=(),
        catalog=b"/Names << /Dests << /Names [(x) [3 0 R /Fit]] >> "
        b"/Type /Annot /Subtype /Widget /Rect [20 20 40 40] >>",
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match="trailer/Root/Names "):
        edit(names_alias(owner=False, target=3), 0)


def test_discarding_a_link_cannot_hide_its_identity_as_a_widget_owner():
    data = document(
        annotations={0: b"/Annots [9 0 R]", 1: b"/Annots [10 0 R]"},
        extra={
            9: link(b"/Dest [4 0 R /Fit]"),
            10: b"<< /Subtype /Widget /Rect [20 20 40 40] /Parent 9 0 R >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/Annots\[0\]"):
        edit(data, 0, 2)


TEXT_NOTE = b"<< /Type /Annot /Subtype /Text /Rect [20 20 40 40] >>"
MERGED_WIDGET = b"<< /Type /Annot /Subtype /Widget /Rect [20 20 40 40] /FT /Tx /T (t) >>"


def shared_slot(kind, sharing, deleted):
    """Build the same sharing routes for each omitted page position."""
    survivor = (deleted + 1) % 3
    catalog = b""
    extra = {}
    annotations = {}
    repeated = sharing == "repeated"
    direct = sharing == "direct-in-indirect"
    if kind == "array":
        if direct:
            # A direct array can be shared only through its page dictionary.
            annotations[deleted] = b"/Annots [" + TEXT_NOTE + b"]"
            catalog = b"/Other %d 0 R" % (3 + deleted)
            path = "/Other"
        else:
            extra[9] = b"[]"
            annotations[deleted] = b"/Annots 9 0 R"
            if repeated:
                catalog = b"/Other [9 0 R 9 0 R]"
                path = r"/Other\[0\]"
            else:
                annotations[survivor] = b"/Annots 9 0 R"
                path = "/Annots"
    elif kind == "parent":
        if direct:
            extra[9] = b"<< /Subtype /Widget /Rect [20 20 40 40] /Parent << /T (t) /FT /Tx >> >>"
            annotations[deleted] = b"/Annots [9 0 R]"
        else:
            # Only the grandparent is shared. The immediate field can be direct.
            parent = b"<< /T (child) /Parent 9 0 R >>"
            if not repeated:
                extra[10] = parent
                parent = b"10 0 R"
            extra[9] = b"<< /T (root) >>"
            annotations[deleted] = (
                b"/Annots [<< /Subtype /Widget /Rect [20 20 40 40] /Parent " + parent + b" >>]"
            )
        refs = b"9 0 R 9 0 R" if repeated else b"9 0 R"
        catalog = b"/AcroForm << /Fields [" + refs + b"] >>"
        path = r"/AcroForm/Fields\[0\]"
    else:
        item = TEXT_NOTE if kind == "annotation" else MERGED_WIDGET
        if direct:
            extra[9] = b"[" + item + b"]"
            annotations[deleted] = annotations[survivor] = b"/Annots 9 0 R"
        else:
            extra[9] = item
            annotations[deleted] = b"/Annots [9 0 R]"
            annotations[survivor] = b"/Annots [9 0 R 9 0 R]" if repeated else b"/Annots [9 0 R]"
        path = "/Annots"
    return document(catalog=catalog, annotations=annotations, extra=extra), path


@pytest.mark.parametrize("deleted", [0, 1, 2])
@pytest.mark.parametrize("sharing", ["indirect", "direct-in-indirect", "repeated"])
@pytest.mark.parametrize("kind", ["array", "annotation", "widget", "parent"])
def test_removed_slots_are_exclusive_before_writing(kind, sharing, deleted, monkeypatch):
    data, path = shared_slot(kind, sharing, deleted)

    def unexpected_write(*args):
        pytest.fail("the writer received a shared slot")

    monkeypatch.setattr(QpdfDocument, "write_selection", unexpected_write)
    with pytest.raises(p.PageEditFailedError, match=path):
        edit(data, *(i for i in range(3) if i != deleted))


@pytest.mark.parametrize(
    "catalog,path",
    [
        (b"/AcroForm << /Fields 9 0 R >>", "/AcroForm/Fields"),
        (b"/AcroForm << /Fields [<< /Kids 9 0 R >>] >>", r"/Fields\[0\]/Kids"),
        (b"/Names << /AP << /Names [(x) 9 0 R] >> >>", r"/Names/AP/Names\[1\]"),
        (b"/Outlines 11 0 R", "/Outlines/First/Other"),
        (b"/StructTreeRoot << /K 9 0 R >>", "/StructTreeRoot/K"),
        (b"", "trailer/Extra"),
    ],
)
def test_direct_widget_in_a_retained_array(catalog, path, monkeypatch):
    data = document(
        catalog=catalog,
        annotations={1: b"/Annots 9 0 R"},
        extra={
            9: b"[" + MERGED_WIDGET + b"]",
            11: b"<< /First 12 0 R /Last 12 0 R >>",
            12: b"<< /Parent 11 0 R /Title (A) /Other 9 0 R >>",
        },
    )
    if not catalog:
        data = data.replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Extra 9 0 R >>")
    assert edit(data, 2, 1, 0).page_count == 3

    def unexpected_write(*args):
        pytest.fail("the original /Annots array reached the writer")

    monkeypatch.setattr(QpdfDocument, "write_selection", unexpected_write)
    with pytest.raises(p.PageEditFailedError, match=path):
        edit(data, 0, 2)


@pytest.mark.parametrize("deflate", [False, True])
def test_shared_annotation_array_in_an_object_stream(deflate):
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields 9 0 R >> >>",
            2: b"<< /Type /Pages /Count 2 /MediaBox [0 0 300 400] /Kids [3 0 R 4 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R >>",
            4: b"<< /Type /Page /Parent 2 0 R /Annots 9 0 R >>",
        },
        [(9, b"[" + MERGED_WIDGET + b"]")],
        {9: 0},
        1,
        deflate=deflate,
    )
    with pytest.raises(p.PageEditFailedError, match="/AcroForm/Fields"):
        edit(data, 0)


@pytest.mark.parametrize(
    "catalog,path",
    [
        (b"/AcroForm << /Fields [19 0 R] >>", "/AcroForm/Fields"),
        (b"", "/Annots"),
        (b"/Outlines 11 0 R", "/Outlines/First/Other"),
        (b"/Names << /AP << /Names [(x) 19 0 R] >> >>", "/Names/AP/Names"),
        (b"/StructTreeRoot << /K 19 0 R >>", "/StructTreeRoot/K"),
    ],
)
@pytest.mark.parametrize("item", [MERGED_WIDGET, TEXT_NOTE])
def test_reopen_refuses_a_renumbered_removed_annotation(monkeypatch, catalog, path, item):
    data = document(annotations={1: b"/Annots [9 0 R]"}, extra={9: item})
    changed = document(
        1,
        inherited=(),
        catalog=catalog,
        annotations=None if catalog else {0: b"/Annots [19 0 R]"},
        extra={
            19: item.replace(b"[20 20 40 40]", b"[20.0 20 40 40]"),
            11: b"<< /First 12 0 R /Last 12 0 R >>",
            12: b"<< /Parent 11 0 R /Title (A) /Other 19 0 R >>",
        },
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match=path):
        edit(data, 0)


@pytest.mark.parametrize("same", [False, True])
def test_full_field_name_is_part_of_the_reopened_identity(same):
    widget = b"<< /Subtype /Widget /Rect [20 20 40 40] /T (leaf) /Parent "
    data = document(
        annotations={
            0: b"/Annots [" + widget + b"11 0 R >>]",
            1: b"/Annots [" + widget + b"12 0 R >>]",
        },
        extra={11: b"<< /T (one) >>", 12: b"<< /T (one) >>" if same else b"<< /T (two) >>"},
    )
    if same:
        with pytest.raises(p.PageEditFailedError, match="/Annots"):
            edit(data, 0)
    else:
        assert edit(data, 0).page_count == 1


def test_a_cycle_in_a_removed_widgets_ancestry_is_unprovable():
    data = document(
        annotations={1: b"/Annots [<< /Subtype /Widget /Rect [1 2 3 4] /Parent 9 0 R >>]"},
        extra={9: b"<< /Parent 10 0 R >>", 10: b"<< /Parent 9 0 R >>"},
    )
    with pytest.raises(p.PageEditFailedError, match="/Parent"):
        edit(data, 0, 2)


def test_reopen_uses_the_full_name_even_when_the_ancestry_is_flattened():
    data = document(
        annotations={
            0: b"/Annots [<< /Subtype /Widget /Rect [40 40 20 20] /T (one.leaf) >>]",
            1: b"/Annots [<< /Subtype /Widget /Rect [20 20 40 40] /T (leaf) /Parent 9 0 R >>]",
        },
        extra={9: b"<< /T (one) >>"},
    )
    with pytest.raises(p.PageEditFailedError, match="/Annots.*matches"):
        edit(data, 0)


def named_widget(raw):
    return b"<< /Subtype /Widget /Rect [20 20 40 40] /FT /Tx /T <" + raw.hex().encode() + b"> >>"


def name_pair(removed, kept):
    return document(
        annotations={0: b"/Annots [11 0 R]", 1: b"/Annots [12 0 R]"},
        extra={11: named_widget(kept), 12: named_widget(removed)},
    )


@pytest.mark.parametrize(
    "first,second",
    [
        (b"t", b"\xfe\xff" + "\x1ben\x1bt".encode("utf-16-be")),
        (b"t", b"\xff\xfe" + "\x1ben\x1bt".encode("utf-16-le")),
        (b"t", b"\xef\xbb\xbf\x1ben\x1bt"),
        (b"\x80", b"\xef\xbb\xbf" + "•".encode()),
        (b"t", b"t"),
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_matching_field_names_across_pdf_encodings(first, second, reverse):
    data = name_pair(second, first) if reverse else name_pair(first, second)
    with pytest.raises(p.PageEditFailedError, match=r"/Annots\[0\].*matches"):
        edit(data, 0, 2)


@pytest.mark.parametrize(
    "raw",
    [
        bytes.fromhex(h)
        for h in (
            "FEFFD800",
            "FEFF007400",
            "FEFF0074D800",
            "FFFE740000D8",
            "EFBBBF74FF",
            "FEFF001BD800001B0074",
            "FFFE1B0000D81B007400",
            "EFBBBF1BFF1B74",
            "FEFF001BFFFD001B0074",
            "EFBBBF1BEFBFBD1B74",
            "7F",
        )
    ],
)
@pytest.mark.parametrize("removed", [True, False])
def test_malformed_field_name_in_either_graph_names_its_slot(raw, removed):
    data = name_pair(raw, b"other") if removed else name_pair(b"other", raw)
    where = r"page 1/Annots\[0\]" if removed else r"trailer/Root/Pages/Kids\[0\]/Annots\[0\]"
    with pytest.raises(p.PageEditFailedError, match=where + "/T"):
        edit(data, 0, 2)


def test_invalid_ancestor_name_is_rejected_before_writing(monkeypatch):
    data = document(
        annotations={
            1: b"/Annots [<< /Subtype /Widget /Rect [20 20 40 40] /T (t) /Parent 9 0 R >>]"
        },
        extra={9: b"<< /T <FEFF0074D800> >>"},
    )

    def unexpected_write(*args):
        pytest.fail("the writer received an invalid ancestor name")

    monkeypatch.setattr(QpdfDocument, "write_selection", unexpected_write)
    with pytest.raises(p.PageEditFailedError, match=r"page 1/Annots\[0\]/Parent/T"):
        edit(data, 0)


def test_language_escape_cannot_hide_a_reintroduced_widget_in_info(monkeypatch):
    source = document(
        annotations={1: b"/Annots [9 0 R]"},
        extra={9: named_widget(bytes.fromhex("FEFF001B0065006E001B0074"))},
    )
    changed = document(1, inherited=(), extra={21: named_widget(b"t")})
    changed = changed.replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Info << /Extra 21 0 R >> >>")
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match="trailer/Info/Extra.*matches"):
        edit(source, 0)


@pytest.mark.parametrize(
    "a,b", [(b"t", b"T"), (b"\xef\xbb\xbf" + "é".encode(), b"\xef\xbb\xbf" + "e\u0301".encode())]
)
def test_field_names_are_not_case_folded_or_normalized(a, b):
    assert edit(name_pair(a, b), 0, 2).page_count == 2


def test_matching_raw_full_name_also_refuses():
    # The child has its own BOM. In a single string after a period the
    # same bytes have no initial BOM and read as PDFDocEncoding.
    raw = bytes.fromhex("FEFF0074")
    data = document(
        annotations={0: b"/Annots [11 0 R]", 1: b"/Annots [12 0 R]"},
        extra={
            11: named_widget(b"one." + raw),
            12: b"<< /Subtype /Widget /Rect [20 20 40 40] /T <FEFF0074> /Parent 13 0 R >>",
            13: b"<< /T (one) >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/Annots\[0\].*matches"):
        edit(data, 0)


def test_unreadable_output_name_even_when_the_omitted_page_had_no_annotation():
    data = document(
        annotations={0: b"/Annots [11 0 R]"},
        extra={11: named_widget(bytes.fromhex("FEFF007400"))},
    )
    with pytest.raises(p.PageEditFailedError, match=r"trailer/Root/Pages/Kids\[0\]/Annots\[0\]/T"):
        edit(data, 0, 2)
