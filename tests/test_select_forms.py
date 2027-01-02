"""Synthetic AcroForms built from the page and object slots specified below (#754)."""

import re

import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import stream
from test_select_pages import document, edit


def ref(page, slot, obj):
    return p.AnnotationRef(
        page_index=page, annotation_index=slot, kind="Widget", object_number=obj, generation=0
    )


def widget(page, entries, x=20):
    return b"<< /Type /Annot /Subtype /Widget /Rect [%d 20 %d 40] /P %d 0 R %s >>" % (
        x,
        x + 20,
        page + 3,
        entries,
    )


def form(fields, annotations, objects, *, acro=b"", catalog=b""):
    return document(
        catalog=b"/AcroForm << /Fields [" + fields + b"] " + acro + b" >> " + catalog,
        annotations={page: b"/Annots [" + items + b"]" for page, items in annotations.items()},
        extra=objects,
    )


def merged(*, acro=b"", catalog=b"", tail=b"", extra=None):
    return form(
        b"9 0 R",
        {1: b"9 0 R"},
        {9: widget(1, b"/FT /Tx /T (gone) /V (value) " + tail), **(extra or {})},
        acro=acro,
        catalog=catalog,
    )


def split(*, acro=b"", catalog=b"", tail=b"", kept=b"", extra=None):
    # The first kid is on the omitted page. The second moves to index zero.
    return form(
        b"9 0 R",
        {0: b"11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /T (shared) /FT /Tx /Ff 2 /V (value) /Kids [10 0 R 11 0 R] " + tail + b" >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R " + kept),
            **(extra or {}),
        },
        acro=acro,
        catalog=catalog,
    )


def test_reduction_keeps_value_flags_and_renumbers_the_retained_kid():
    result = edit(split(acro=b"/CO [9 0 R]"), 2, 0)
    assert result.carried == p.PageSelectionReport(
        page_map=(1, None, 0),
        removed_widgets=((ref(1, 0, 10), "shared"),),
        reduced_fields=(("shared", 1),),
    )
    with p.open(result.data) as doc:
        (field,) = p.fields(doc)
        (item,) = p.widgets(doc, 1)
        assert field == item.field
        assert (field.name, field.type, field.value, field.field_flags) == (
            "shared",
            p.FieldType.TEXT,
            "value",
            2,
        )
        assert (item.kid_index, field.kid_count, item.rect) == (0, 1, p.Rect(20, 20, 40, 40))
        assert p.widgets(doc, 0) == ()
    assert re.search(rb"/CO\s*\[\s*\d+ 0 R\s*\]", result.data)


def test_empty_hierarchy_is_pruned_and_reported_in_tree_order():
    data = form(
        b"9 0 R",
        {1: b"11 0 R"},
        {
            9: b"<< /T (a) /Kids [10 0 R] >>",
            10: b"<< /Parent 9 0 R /T (b) /Kids [11 0 R] >>",
            11: widget(1, b"/Parent 10 0 R /T (c) /FT /Tx"),
        },
        acro=b"/CO [11 0 R]",
    )
    result = edit(data, 0)
    assert result.carried == p.PageSelectionReport(
        page_map=(0, None, None),
        removed_widgets=((ref(1, 0, 11), "a.b.c"),),
        removed_fields=("a", "a.b", "a.b.c"),
        removed_calculation_entries=("a.b.c",),
    )
    with p.open(result.data) as doc:
        assert p.fields(doc) == ()
    assert not re.search(rb"/CO\s*\[\s*\d", result.data)


def test_pages_tree_and_calculation_order_are_independent():
    data = form(
        b"9 0 R 10 0 R 11 0 R 12 0 R",
        {0: b"12 0 R", 1: b"11 0 R 9 0 R", 2: b"10 0 R"},
        {
            9: widget(1, b"/FT /Tx /T (one)"),
            10: widget(2, b"/FT /Tx /T (two)"),
            11: widget(1, b"/FT /Tx /T (three)", 70),
            12: widget(0, b"/FT /Tx /T (kept)"),
        },
        acro=b"/CO [10 0 R 12 0 R 9 0 R 11 0 R]",
    )
    result = edit(data, 0)
    assert result.carried == p.PageSelectionReport(
        page_map=(0, None, None),
        removed_widgets=((ref(1, 0, 11), "three"), (ref(1, 1, 9), "one"), (ref(2, 0, 10), "two")),
        removed_fields=("one", "two", "three"),
        removed_calculation_entries=("two", "one", "three"),
    )
    with p.open(result.data) as doc:
        (field,) = p.fields(doc)
        assert field.name == "kept" and p.widgets(doc, 0)[0].field == field
    assert re.search(rb"/CO\s*\[\s*\d+ 0 R\s*\]", result.data)


def test_removing_one_branch_leaves_a_sibling_and_parent():
    data = form(
        b"9 0 R",
        {0: b"11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /T (a) /FT /Tx /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R /T (b)"),
            11: widget(0, b"/Parent 9 0 R /T (c) /V (yes)"),
        },
    )
    result = edit(data, 0)
    assert result.carried.removed_fields == ("a.b",)
    assert result.carried.reduced_fields == ()
    with p.open(result.data) as doc:
        (field,) = p.fields(doc)
        assert (field.name, field.value, field.type) == ("a.c", "yes", p.FieldType.TEXT)


def button(flags, value, state, *, opt=b""):
    ap = stream(b"0 0 20 20 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]")
    return form(
        b"9 0 R",
        {0: b"11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /T (button) /FT /Btn /Ff %d /V /%s /Kids [10 0 R 11 0 R] %s >>"
            % (flags, value, opt),
            10: widget(
                1,
                b"/Parent 9 0 R /AP << /N << /Off 15 0 R /A 16 0 R >> >> /AS /"
                + (b"A" if value == b"A" else b"Off"),
                60,
            ),
            11: widget(0, b"/Parent 9 0 R /AP << /N << /Off 15 0 R /B 17 0 R >> >> /AS /" + state),
            15: ap,
            16: ap,
            17: ap,
        },
    )


@pytest.mark.parametrize("flags", [0, 32768])
@pytest.mark.parametrize("value,state,path", [(b"A", b"Off", "/V"), (b"B", b"A", "/AS")])
def test_button_state_available_only_on_removed_widget_refuses(flags, value, state, path):
    with pytest.raises(p.PageEditFailedError, match=path):
        edit(button(flags, value, state), 0)


@pytest.mark.parametrize("flags", [0, 32768])
@pytest.mark.parametrize("opt", [b"", b"/Opt [(first) (second)]"])
def test_button_keeps_selected_widget_and_its_export(flags, opt):
    result = edit(button(flags, b"B", b"B", opt=opt), 0)
    assert result.carried.reduced_fields == (("button", 1),)
    with p.open(result.data) as doc:
        (field,) = p.fields(doc)
        (item,) = p.widgets(doc, 0)
        assert field.value.raw == item.state.raw == b"B"
        assert item.export_value == ("second" if opt else None)
        assert field.kid_count == 1 and item.kid_index == 0


@pytest.mark.parametrize("order", [(0,), (2, 1, 0)])
def test_xfa_refuses_with_path(order):
    with pytest.raises(p.PageEditFailedError, match="/AcroForm/XFA"):
        edit(merged(acro=b"/XFA 15 0 R", extra={15: stream(b"<x/>")}), *order)


SCRIPT = b"<< /S /JavaScript /JS (1) >>"
NAMES = b"/Names << /JavaScript << /Names [(x) " + SCRIPT + b"] >> >>"


@pytest.mark.parametrize(
    "catalog,tail,path",
    [
        (NAMES, b"", "/Names/JavaScript"),
        (b"/OpenAction " + SCRIPT, b"", "/OpenAction"),
        (b"", b"/A " + SCRIPT, "/A"),
        (b"", b"/AA << /K " + SCRIPT + b" >>", "/AA/K"),
        (b"/OpenAction << /S /Named /N /Print /Next [" + SCRIPT + b"] >>", b"", "/Next"),
    ],
)
def test_script_and_removed_field_refuse_even_on_the_discarded_widget(catalog, tail, path):
    with pytest.raises(p.PageEditFailedError, match=path):
        edit(merged(catalog=catalog, tail=tail), 0)


def test_script_and_reduction_only_can_be_carried():
    result = edit(split(catalog=NAMES), 0)
    assert result.carried.reduced_fields == (("shared", 1),)
    assert result.carried.removed_fields == ()
    assert b"/JavaScript" in result.data


@pytest.mark.parametrize("target", [9, 10])
def test_retained_link_action_cannot_refer_to_removed_field_or_widget(target):
    data = form(
        b"9 0 R",
        {0: b"12 0 R", 1: b"10 0 R"},
        {
            9: b"<< /FT /Tx /T (gone) /Kids [10 0 R] >>",
            10: widget(1, b"/Parent 9 0 R"),
            12: b"<< /Subtype /Link /Rect [20 20 40 40] /A << /S /ResetForm /Fields [%d 0 R] >> >>"
            % target,
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/A/Fields\[0\]"):
        edit(data, 0)


@pytest.mark.parametrize(
    "catalog,path",
    [
        (b"/Other 9 0 R", "/Other"),
        (b"/StructTreeRoot << /K << /Pg 4 0 R >> >>", "/Pg"),
        (b"/Other [9 0 R]", "/Other"),
    ],
)
def test_unhandled_reference_refuses_even_when_the_original_field_link_is_supported(catalog, path):
    with pytest.raises(p.PageEditFailedError, match=path):
        edit(merged(catalog=catalog), 0)


def test_aliased_kids_array_cannot_be_edited_for_another_owner():
    data = form(
        b"9 0 R",
        {0: b"11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /T (f) /FT /Tx /Kids 12 0 R >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R"),
            12: b"[10 0 R 11 0 R]",
        },
        catalog=b"/Other 12 0 R",
    )
    with pytest.raises(p.PageEditFailedError, match="/Other"):
        edit(data, 0)


@pytest.mark.parametrize("order", [(2, 1, 0), (1, 0)])
def test_retaining_every_widget_preserves_the_field_in_kid_order(order):
    result = edit(split(), *order)
    assert result.carried.removed_widgets == result.carried.removed_fields == ()
    assert result.carried.reduced_fields == result.carried.removed_calculation_entries == ()
    with p.open(result.data) as doc:
        (field,) = p.fields(doc)
        assert (field.name, field.kid_count, field.value) == ("shared", 2, "value")
        assert p.widgets(doc, order.index(1))[0].kid_index == 0
        assert p.widgets(doc, order.index(0))[0].kid_index == 1


def test_reintroduced_field_under_info_is_found_by_content(monkeypatch):
    # An unlisted copy under the trailer, with a different spelling of the same name.
    data = form(
        b"9 0 R",
        {1: b"10 0 R"},
        {9: b"<< /FT /Tx /T (gone) /Kids [10 0 R] >>", 10: widget(1, b"/Parent 9 0 R")},
    )
    changed = document(
        1,
        inherited=(),
        catalog=b"/AcroForm << /Fields [] >>",
        extra={21: b"<< /FT /Tx /T <FEFF001B0065006E001B0067006F006E0065> >>"},
    )
    changed = changed.replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Info << /Extra 21 0 R >> >>")
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match="trailer/Info/Extra"):
        edit(data, 0)


def test_deleted_annots_holder_is_not_a_form_array_even_if_every_slot_is_deleted():
    data = document(
        catalog=b"/AcroForm << /Fields 12 0 R >>",
        annotations={1: b"/Annots 12 0 R"},
        extra={12: b"[9 0 R]", 9: widget(1, b"/FT /Tx /T (f)")},
    )
    with pytest.raises(p.PageEditFailedError, match="/AcroForm/Fields"):
        edit(data, 0)


@pytest.mark.parametrize("where", [b"/Other 4 0 R", b"/Other [<< /Pg 4 0 R >>]"])
def test_other_page_references_are_not_lost_with_removed_fields(where):
    with pytest.raises(p.PageEditFailedError, match="/Other"):
        edit(merged(tail=where), 0)


def test_an_unlisted_widget_cannot_be_assumed_to_be_another_kid_of_a_reduced_field():
    data = form(
        b"9 0 R",
        {0: b"11 0 R", 1: b"10 0 R 13 0 R"},
        {
            9: b"<< /T (f) /FT /Tx /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R"),
            13: widget(1, b"/Parent 9 0 R", 100),
        },
    )
    with pytest.raises(p.PageEditFailedError, match="/Parent"):
        edit(data, 0)


def test_the_same_widget_cannot_be_counted_as_one_across_two_omitted_pages():
    data = form(
        b"9 0 R",
        {1: b"9 0 R", 2: b"9 0 R"},
        {
            9: b"<< /Subtype /Widget /Rect [20 20 40 40] /T (t) /FT /Tx >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match="/Annots"):
        edit(data, 0)


def test_a_changed_calculation_order_cannot_verify_against_the_same_faulty_writer(monkeypatch):
    from pdfacts.backends import qpdf

    data = form(
        b"9 0 R 10 0 R",
        {0: b"10 0 R", 1: b"9 0 R"},
        {9: widget(1, b"/FT /Tx /T (gone)"), 10: widget(0, b"/FT /Tx /T (left)")},
        acro=b"/CO [9 0 R 10 0 R]",
    )
    writer = qpdf._select_forms

    def corrupt(pdf, forms):
        writer(pdf, forms)
        if forms.cuts:
            del pdf.Root.AcroForm.CO

    monkeypatch.setattr(qpdf, "_select_forms", corrupt)
    with pytest.raises(p.PageEditFailedError, match="changed"):
        edit(data, 0)


def test_removing_link_and_widget_reindexes_slots_and_covering_annotations():
    data = form(
        b"9 0 R",
        {0: b"12 0 R 11 0 R 13 0 R 14 0 R", 1: b"10 0 R"},
        {
            9: b"<< /T (f) /FT /Tx /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R"),
            12: b"<< /Subtype /Link /Rect [20 20 40 40] /Dest [4 0 R /Fit] >>",
            13: b"<< /Subtype /Link /Rect [20 20 40 40] /Dest [4 0 R /Fit] >>",
            14: b"<< /Subtype /Text /Rect [20 20 40 40] >>",
        },
    )
    result = edit(data, 0)
    assert [r.annotation_index for r in result.carried.removed_links] == [0, 2]
    with p.open(result.data) as doc:
        (item,) = p.widgets(doc, 0)
        assert item.ref.annotation_index == 0 and item.covered_by == (1,)


@pytest.mark.parametrize(
    "bad",
    [
        {"removed_fields": (None,)},
        {"removed_calculation_entries": ["x"]},
        {"removed_widgets": ((ref(0, 0, 9), "x"),)},
        {"removed_widgets": ((None, "x"),)},
        {"reduced_fields": (("x", 0),)},
        {"reduced_fields": (("x", True),)},
        {"reduced_fields": ("x",)},
    ],
)
def test_report_rejects_bad_form_values(bad):
    with pytest.raises((TypeError, ValueError)):
        p.PageSelectionReport(page_map=(0, None), **bad)


def test_a_resource_named_js_is_not_a_script():
    data = merged(catalog=b"/Other << /Resources << /Font << /JS 8 0 R >> >> >>")
    assert edit(data, 0).carried.removed_fields == ("gone",)


@pytest.mark.parametrize("kind", [b"/Type /Action /S /JavaScript /JS (1)", b"/JS (1)"])
def test_a_script_action_cannot_hide_behind_an_earlier_alias(kind):
    data = merged(
        catalog=b"/Alias 15 0 R", tail=b"/AA << /K 15 0 R >>", extra={15: b"<< " + kind + b" >>"}
    )
    with pytest.raises(p.PageEditFailedError, match="/JS"):
        edit(data, 0)


def test_an_appearance_key_alone_cannot_display_the_selected_state():
    # Keep offsets intact by substituting the same number of bytes.
    data = button(32768, b"B", b"B").replace(b"/B 17 0 R", b"/B (none)")
    with pytest.raises(p.PageEditFailedError, match="/AP|/AS|/V"):
        edit(data, 0)


def test_repeated_remaining_widget_cannot_stand_in_for_an_unplaced_kid():
    data = form(
        b"9 0 R",
        {0: b"11 0 R 11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /T (f) /FT /Tx /Kids [10 0 R 11 0 R 12 0 R] >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R"),
            12: widget(0, b"/Parent 9 0 R", 100),
        },
    )
    with pytest.raises(p.PageEditFailedError, match="/Kids"):
        edit(data, 0)


def test_unlisted_copy_with_redundant_subtype_is_still_a_field(monkeypatch):
    changed = document(
        1,
        inherited=(),
        catalog=b"/AcroForm << /Fields [] >>",
        extra={21: b"<< /Subtype /Other /FT /Tx /T (gone) >>"},
    )
    changed = changed.replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Info << /Extra 21 0 R >> >>")
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match="trailer/Info/Extra"):
        edit(merged(), 0)


def test_indirect_form_arrays_and_calculation_order_preserve_surviving_slots():
    data = document(
        catalog=b"/AcroForm 15 0 R",
        annotations={0: b"/Annots [11 0 R]", 1: b"/Annots [10 0 R 12 0 R]"},
        extra={
            9: b"<< /FT /Tx /T (shared) /Kids 16 0 R >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R"),
            12: widget(1, b"/FT /Tx /T (gone)"),
            15: b"<< /Fields 17 0 R /CO 18 0 R >>",
            16: b"[10 0 R 11 0 R]",
            17: b"[12 0 R 9 0 R]",
            18: b"[12 0 R 9 0 R 12 0 R]",
        },
    )
    result = edit(data, 0)
    assert result.carried.removed_fields == ("gone",)
    assert result.carried.reduced_fields == (("shared", 1),)
    assert result.carried.removed_calculation_entries == ("gone", "gone")
    with p.open(result.data) as doc:
        (field,) = p.fields(doc)
        assert field.name == "shared" and field.kid_count == 1


def test_reducing_a_nested_terminal_keeps_every_unchanged_ancestor():
    data = form(
        b"9 0 R",
        {0: b"11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /T (a) /FT /Tx /Kids [12 0 R] >>",
            12: b"<< /Parent 9 0 R /T (b) /Kids [13 0 R] >>",
            13: b"<< /Parent 12 0 R /T (c) /V (k) /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 13 0 R", 60),
            11: widget(0, b"/Parent 13 0 R"),
        },
    )
    result = edit(data, 0)
    assert result.carried.removed_fields == ()
    assert result.carried.reduced_fields == (("a.b.c", 1),)
    with p.open(result.data) as doc:
        (field,) = p.fields(doc)
        assert field.name == "a.b.c" and field.value == "k"


def test_reordered_form_keys_still_protect_an_indirect_calculation_array():
    data = merged(acro=b"/CO 15 0 R", catalog=b"/Other 15 0 R", extra={15: b"[9 0 R]"})
    with pytest.raises(p.PageEditFailedError, match="/Other"):
        edit(data, 0)


def test_an_alias_to_an_indirect_form_is_not_rewritten():
    data = document(
        catalog=b"/Other 15 0 R /AcroForm 15 0 R",
        annotations={1: b"/Annots [9 0 R]"},
        extra={9: widget(1, b"/FT /Tx /T (gone)"), 15: b"<< /Fields [9 0 R] >>"},
    )
    with pytest.raises(p.PageEditFailedError, match="/Other"):
        edit(data, 0)


@pytest.mark.parametrize(
    "change,path",
    [
        (b"/V (wrong)", "/AcroForm/Fields"),
        (b"/Ff 1 /V (value)", "/AcroForm/Fields"),
        (b"/V (value)", "/Annots"),
    ],
)
def test_saved_form_facts_must_match_the_projection(monkeypatch, change, path):
    changed = document(
        1,
        inherited=(),
        catalog=b"/AcroForm << /Fields [15 0 R] >>",
        annotations={0: b"/Annots [16 0 R]"},
        extra={
            15: b"<< /FT /Tx /T (shared) /Kids [16 0 R] "
            + (b"" if change.startswith(b"/Ff") else b"/Ff 2 ")
            + change
            + b" >>",
            16: widget(0, b"/Parent 15 0 R", 90 if change == b"/V (value)" else 20),
        },
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match=path):
        edit(split(), 0)


@pytest.mark.parametrize("target", [9, 10])
@pytest.mark.parametrize("annots", [b"[10 0 R 12 0 R]", b"15 0 R"])
def test_discarded_link_is_not_an_authorised_form_slot(target, annots):
    data = document(
        catalog=b"/AcroForm << /Fields [9 0 R] >>",
        annotations={1: b"/Annots " + annots},
        extra={
            9: b"<< /FT /Tx /T (gone) /Kids [10 0 R] >>",
            10: widget(1, b"/Parent 9 0 R"),
            12: b"<< /Subtype /Link /Rect [20 20 40 40] /A << /S /ResetForm /Fields [%d 0 R] >> >>"
            % target,
            15: b"[10 0 R 12 0 R]",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/A/Fields\[0\]"):
        edit(data, 0)


def test_indirect_annotation_array_can_lose_its_own_widget():
    data = document(
        catalog=b"/AcroForm << /Fields [9 0 R] >>",
        annotations={1: b"/Annots 15 0 R"},
        extra={9: widget(1, b"/FT /Tx /T (gone)"), 15: b"[9 0 R]"},
    )
    assert edit(data, 0).carried.removed_widgets == ((ref(1, 0, 9), "gone"),)


def test_malformed_additional_action_cannot_hide_a_script():
    with pytest.raises(p.PageEditFailedError, match="/AA/JS"):
        edit(merged(tail=b"/AA " + SCRIPT), 0)


def action_form(action, *, catalog=b"", extra=None):
    return form(
        b"9 0 R 11 0 R",
        {0: b"11 0 R", 1: b"9 0 R"},
        {
            9: widget(1, b"/FT /Tx /T (gone)"),
            11: widget(0, b"/FT /Tx /T (stay) /AA << /U " + action + b" >>"),
            **(extra or {}),
        },
        catalog=catalog,
    )


@pytest.mark.parametrize("kind", [b"/ResetForm", b"/SubmitForm /F (x)"])
@pytest.mark.parametrize("target", [b"(gone)", b"<FEFF0067006F006E0065>", b"9 0 R", b"<FEFFD800>"])
def test_action_targets_are_checked_at_the_original_slot(monkeypatch, kind, target):
    data = action_form(b"<< /S " + kind + b" /Fields [(stay) " + target + b"] >>")
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: pytest.fail("wrote"))
    with pytest.raises(p.PageEditFailedError, match=r"/AA/U/Fields\[1\]"):
        edit(data, 0)


@pytest.mark.parametrize("target", [b"(gone)", b"[(stay) (gone)]", b"9 0 R", b"[9 0 R]"])
def test_hide_cannot_target_a_removed_field(monkeypatch, target):
    data = action_form(b"<< /S /Hide /T " + target + b" >>")
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: pytest.fail("wrote"))
    with pytest.raises(p.PageEditFailedError, match=r"/AA/U/T"):
        edit(data, 0)


@pytest.mark.parametrize("target", [b"(stay)", b"[(stay)]", b"11 0 R", b"[11 0 R (stay)]"])
def test_hide_of_retained_widget_is_not_a_field_title(target):
    result = edit(action_form(b"<< /S /Hide /T " + target + b" >>"), 0)
    assert result.carried.removed_fields == ("gone",)
    assert b"/Hide" in result.data


def test_action_and_targets_seen_first_outside_the_action_chain():
    data = action_form(
        b"<< /S /Named /N /Print /Next [15 0 R] >>",
        catalog=b"/Alias [15 0 R 16 0 R]",
        extra={
            15: b"<< /S /ResetForm /Fields 16 0 R >>",
            16: b"[<FEFF001B0065006E001B0067006F006E0065>]",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/Next\[0\]/Fields\[0\]"):
        edit(data, 0)


def test_recheck_action_names_in_written_bytes(monkeypatch):
    changed = document(
        1,
        inherited=(),
        catalog=b"/AcroForm << /Fields [] >> /OpenAction << /S /ResetForm /Fields [(gone)] >>",
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match=r"/OpenAction/Fields\[0\]"):
        edit(merged(), 0)


@pytest.mark.parametrize("holder", [b"[9 0 R 11 0 R]", b"12 0 R"])
def test_discarded_link_cannot_alias_an_unlisted_widget(holder):
    data = document(
        catalog=b"/AcroForm << /Fields [] >>",
        annotations={1: b"/Annots " + holder},
        extra={
            9: widget(1, b"/T (gone)"),
            11: b"<< /Subtype /Link /Rect [20 20 40 40] /A << /S /ResetForm /Fields [9 0 R] >> >>",
            12: b"[9 0 R 11 0 R]",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/A/Fields\[0\]"):
        edit(data, 0)


def paired_buttons(*, flags=32768, value=b"/V /On", first=b"On", second=b"Off", other=b"On"):
    bbox = b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]"
    return form(
        b"9 0 R",
        {0: b"11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /T (r) /FT /Btn /Ff %d %s /Kids [10 0 R 11 0 R] /Opt [(first) (second)] >>"
            % (flags, value),
            10: widget(
                1, b"/Parent 9 0 R /AP << /N << /Off 15 0 R /On 16 0 R >> >> /AS /" + first, 60
            ),
            11: widget(
                0,
                b"/Parent 9 0 R /AP << /N << /Off 15 0 R /%s 16 0 R >> >> /AS /%s"
                % (other, second),
            ),
            15: stream(b"", bbox),
            16: stream(b"0 0 20 20 re f", bbox),
        },
    )


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"value": b"", "other": b"Other"},
        {"first": b"Off"},
        {"second": b"On"},
        {"value": b"/V /Off", "first": b"Off", "second": b"On"},
    ],
)
def test_selected_or_ambiguous_radio_slot_cannot_be_discarded(args):
    with pytest.raises(p.PageEditFailedError, match=r"/AS|/V"):
        edit(paired_buttons(**args), 0)


@pytest.mark.parametrize("flags,first,second", [(0, b"On", b"On"), (32768, b"Off", b"On")])
def test_shared_on_state_keeps_the_surviving_export(flags, first, second):
    data = paired_buttons(flags=flags, first=first, second=second, other=b"O#6e")
    with p.open(edit(data, 0).data) as doc:
        (item,) = p.widgets(doc, 0)
        assert item.state.raw == item.field.value.raw == b"On"
        assert item.kid_index == 0 and item.export_value == "second"


def test_reopened_radio_must_still_show_the_selected_export(monkeypatch):
    from pdfacts.backends import qpdf

    write = qpdf._select_forms

    def turn_off(pdf, forms):
        kids = pdf.Root.AcroForm.Fields[0].Kids
        off = kids[0].AS
        write(pdf, forms)
        pdf.Root.AcroForm.Fields[0].Kids[0].AS = off

    monkeypatch.setattr(qpdf, "_select_forms", turn_off)
    with pytest.raises(p.PageEditFailedError, match="/Annots|/AS"):
        edit(paired_buttons(first=b"Off", second=b"On"), 0)


@pytest.mark.parametrize("substitute", [True, False])
@pytest.mark.parametrize("name", [b"(gone)", b"<FEFF0067006F006E0065>"])
def test_inherited_field_copy_with_an_extra_subtype_cannot_survive(monkeypatch, substitute, name):
    extra = {
        21: b"<< /T " + name + b" /Parent 22 0 R /Subtype /Other >>",
        22: b"<< /FT /Tx /Kids [21 0 R] >>",
    }
    if substitute:
        data = merged()
        changed = document(1, inherited=(), catalog=b"/AcroForm << /Fields [] >>", extra=extra)
        changed = changed.replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Info << /Extra 22 0 R >> >>")
        monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
        path = "trailer/Info/Extra"
    else:
        data = merged(catalog=b"/Other 22 0 R", extra=extra)
        path = "trailer/Root/Other"
    with pytest.raises(p.PageEditFailedError, match=path + r"/Kids\[0\].*removed field"):
        edit(data, 0)


def test_an_annotation_author_is_not_a_removed_field():
    data = merged(
        catalog=b"/Other 22 0 R",
        extra={22: b"<< /Subtype /Text /T (gone) /Rect [10 10 20 20] >>"},
    )
    assert edit(data, 0).carried.removed_fields == ("gone",)


def test_field_type_can_be_inherited_through_several_ancestors():
    data = merged(
        catalog=b"/Other 22 0 R",
        extra={
            21: b"<< /T (gone) /Parent 23 0 R /Subtype /Other >>",
            22: b"<< /FT /Tx /Kids [23 0 R] >>",
            23: b"<< /Parent 22 0 R /Kids [21 0 R] >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/Other/Kids\[0\]/Kids\[0\].*removed field"):
        edit(data, 0)


def test_field_kid_cannot_hide_behind_missing_parent_or_an_alias():
    data = merged(
        catalog=b"/Alias 21 0 R /Other 22 0 R",
        extra={
            21: b"<< /T (gone) /Subtype /Other >>",
            22: b"<< /FT /Tx /Kids [21 0 R] >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/Other/Kids\[0\].*removed field"):
        edit(data, 0)


def test_field_parent_alone_exposes_inherited_type():
    data = merged(
        catalog=b"/Other 21 0 R",
        extra={21: b"<< /T (gone) /Parent 22 0 R /Subtype /Other >>", 22: b"<< /FT /Tx >>"},
    )
    with pytest.raises(p.PageEditFailedError, match="/Other.*removed field"):
        edit(data, 0)


def test_hide_action_with_field_role_still_checks_its_title():
    data = action_form(b"<< /S /Hide /FT /Tx /T [(stay)] >>")
    with pytest.raises(p.PageEditFailedError, match="/AA/U/T"):
        edit(data, 0)


def test_unmarked_radio_kid_with_the_same_value_is_ambiguous():
    data = paired_buttons(first=b"Off", second=b"On").replace(b"/AS /Off", b" " * 8)
    with pytest.raises(p.PageEditFailedError, match="/AS"):
        edit(data, 0)


@pytest.mark.parametrize("flags", [0, 32768])
def test_state_bytes_must_match_even_if_the_display_text_is_identical(flags):
    # PDFDocEncoding and UTF-8 both give é. The name bytes differ.
    data = paired_buttons(
        flags=flags, value=b"/V /#E9", first=b"Off", other=b"#C3#A9", second=b"#C3#A9"
    )
    with pytest.raises(p.PageEditFailedError, match="/V"):
        edit(data, 0)


@pytest.mark.parametrize("flags", [0, 32768])
def test_matching_non_utf8_state_bytes_have_a_real_stream(flags):
    data = paired_buttons(flags=flags, value=b"/V /#E9", first=b"Off", other=b"#E9", second=b"#E9")
    with p.open(edit(data, 0).data) as doc:
        (item,) = p.widgets(doc, 0)
        assert item.state.raw == item.field.value.raw == b"\xe9"


def test_explicit_action_dictionary_keeps_its_role_outside_a_standard_slot():
    data = merged(
        catalog=b"/Extra << /Type /Action /S /Named /N /Print /Next "
        b"<< /S /SubmitForm /F (x) /Fields [(gone)] >> >>"
    )
    with pytest.raises(p.PageEditFailedError, match=r"/Extra/Next/Fields\[0\]"):
        edit(data, 0)


def test_same_named_checkbox_can_keep_its_off_state():
    result = edit(paired_buttons(flags=0), 0)
    with p.open(result.data) as doc:
        (item,) = p.widgets(doc, 0)
        assert item.state.raw == b"Off" and item.field.value.raw == b"On"
        assert item.export_value == "second"


def test_reduced_branch_keeps_inherited_flags_type_and_value():
    data = form(
        b"9 0 R",
        {0: b"11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /T (a) /FT /Tx /Ff 2 /V (k) /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R /T (b)"),
            11: widget(0, b"/Parent 9 0 R /T (c)"),
        },
    )
    result = edit(data, 0)
    assert result.carried.removed_fields == ("a.b",)
    with p.open(result.data) as doc:
        (field,) = p.fields(doc)
        assert (field.name, field.type, field.value, field.field_flags) == (
            "a.c",
            p.FieldType.TEXT,
            "k",
            2,
        )
        assert p.widgets(doc, 0)[0].field == field


@pytest.mark.parametrize("kind", [b"/ResetForm", b"/SubmitForm /F (x)"])
@pytest.mark.parametrize("name", [b"(gone)", b"<FEFFD800>", b"123", b"(stay)"])
def test_field_target_must_be_the_actual_retained_dictionary(monkeypatch, kind, name):
    data = action_form(
        b"<< /S " + kind + b" /Fields [21 0 R] >>",
        extra={21: b"<< /Subtype /Other /T " + name + b" >>"},
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: pytest.fail("wrote"))
    with pytest.raises(p.PageEditFailedError, match=r"/AA/U/Fields\[0\]"):
        edit(data, 0)


@pytest.mark.parametrize("kind", [b"/ResetForm", b"/SubmitForm /F (x)"])
def test_field_target_reference_to_a_real_survivor(kind):
    data = action_form(b"<< /S " + kind + b" /Fields [11 0 R] >>")
    assert edit(data, 0).carried.removed_fields == ("gone",)


def test_field_target_alias_is_stricter_than_an_earlier_hide_target():
    data = action_form(
        b"<< /S /Hide /T 20 0 R /Next << /S /ResetForm /Fields 20 0 R >> >>",
        catalog=b"/Alias 20 0 R",
        extra={20: b"[21 0 R]", 21: b"<< /Subtype /Text /T (stay) /Rect [20 20 40 40] >>"},
    )
    with pytest.raises(p.PageEditFailedError, match=r"/Next/Fields\[0\]"):
        edit(data, 0)


def test_hide_can_still_target_an_ordinary_annotation():
    data = form(
        b"9 0 R 11 0 R",
        {0: b"11 0 R 21 0 R", 1: b"9 0 R"},
        {
            9: widget(1, b"/FT /Tx /T (gone)"),
            11: widget(0, b"/FT /Tx /T (stay) /AA << /U << /S /Hide /T [21 0 R] >> >>"),
            21: b"<< /Subtype /Text /T (gone) /Rect [60 20 80 40] >>",
        },
    )
    assert edit(data, 0).carried.removed_fields == ("gone",)


def test_field_target_needs_strict_ancestry_at_the_operand():
    data = action_form(
        b"<< /S /ResetForm /Fields [21 0 R] >>",
        extra={
            21: b"<< /Subtype /Other /T (b) /Parent 22 0 R >>",
            22: b"<< /T <FEFFD800> /Kids [21 0 R] >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/AA/U/Fields\[0\]/Parent/T"):
        edit(data, 0)


@pytest.mark.parametrize("name", [b"(gone)", b"(other)", b"<FEFFD800>"])
def test_reopened_field_target_needs_a_proved_identity(monkeypatch, name):
    changed = document(
        1,
        inherited=(),
        catalog=b"/AcroForm << /Fields [] >> /OpenAction << /S /ResetForm /Fields 20 0 R >>",
        extra={20: b"[21 0 R]", 21: b"<< /Subtype /Other /T " + name + b" >>"},
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match=r"/OpenAction/Fields\[0\]"):
        edit(merged(), 0)


def named_branch(*, catalog=b"", extra=None, action=b""):
    return form(
        b"9 0 R",
        {0: b"11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /FT /Tx /T (a) /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R /T (b)"),
            11: widget(0, b"/Parent 9 0 R /T (c) " + action),
            **(extra or {}),
        },
        catalog=catalog,
    )


@pytest.mark.parametrize("parent", [b"", b"/Parent 23 0 R", b"/Parent 22 0 R"])
@pytest.mark.parametrize("substitute", [False, True])
@pytest.mark.parametrize("kids", [b"[21 0 R]", b"24 0 R"])
def test_named_field_kids_require_the_exact_owner(monkeypatch, parent, substitute, kids):
    extra = {
        21: b"<< /Subtype /Other /T (b) " + parent + b" >>",
        22: b"<< /T (a) /FT /Tx /Kids " + kids + b" >>",
        23: b"<< /T (x) /FT /Tx >>",
        24: b"[21 0 R]",
    }
    if substitute:
        data = named_branch()
        changed = document(
            1,
            inherited=(),
            catalog=b"/AcroForm << /Fields [9 0 R] >>",
            annotations={0: b"/Annots [11 0 R]"},
            extra={
                9: b"<< /FT /Tx /T (a) /Kids [11 0 R] >>",
                11: widget(0, b"/Parent 9 0 R /T (c)"),
                **extra,
            },
        )
        changed = changed.replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Info << /Extra 22 0 R >> >>")
        monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
        path = "trailer/Info/Extra"
    else:
        data = named_branch(catalog=b"/Other 22 0 R", extra=extra)
        path = "trailer/Root/Other"
    with pytest.raises(p.PageEditFailedError, match=path + r"/Kids\[0\]"):
        edit(data, 0)


@pytest.mark.parametrize("kids", [b"[21 0 R]", b"24 0 R"])
def test_an_earlier_owner_cannot_prove_another_owners_kid(kids):
    # The first owner and child are reciprocal. Only the second edge lies.
    data = named_branch(
        catalog=b"/Others [23 0 R 22 0 R]",
        extra={
            21: b"<< /Subtype /Other /T (b) /Parent 23 0 R >>",
            22: b"<< /T (a) /FT /Tx /Kids " + kids + b" >>",
            23: b"<< /T (x) /FT /Tx /Kids " + kids + b" >>",
            24: b"[21 0 R]",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/Others\[1\]/Kids\[0\]/Parent"):
        edit(data, 0)


@pytest.mark.parametrize("targets", [b"[(b)]", b"[(a) (a.c)]", b"[9 0 R 11 0 R]"])
def test_only_full_action_names_match_a_removed_field(targets):
    data = named_branch(action=b"/AA << /U << /S /ResetForm /Fields " + targets + b" >> >>")
    assert edit(data, 0).carried.removed_fields == ("a.b",)


@pytest.mark.parametrize("kind", [b"/ResetForm", b"/SubmitForm"])
def test_field_shaped_f_operand_cannot_hide_behind_its_subtype(kind):
    data = action_form(
        b"<< /S " + kind + b" /F 21 0 R >>",
        extra={21: b"<< /Subtype /Other /T (gone) >>"},
    )
    with pytest.raises(p.PageEditFailedError, match=r"/AA/U/F"):
        edit(data, 0)


def test_submitform_file_specification_does_not_name_a_field():
    data = action_form(
        b"<< /S /SubmitForm /F 21 0 R /Fields [11 0 R] >>",
        extra={21: b"<< /Type /Filespec /F (gone) >>"},
    )
    assert edit(data, 0).carried.removed_fields == ("gone",)


@pytest.mark.parametrize("substitute", [False, True])
def test_well_typed_copy_cannot_prove_membership_in_the_field_tree(monkeypatch, substitute):
    copy = b"<< /Subtype /Other /FT /Tx /T (stay) >>"
    action = b"<< /S /ResetForm /Fields [21 0 R] >>"
    if substitute:
        data = action_form(b"<< /S /ResetForm /Fields [11 0 R] >>")
        changed = document(
            1,
            inherited=(),
            catalog=b"/AcroForm << /Fields [11 0 R] >>",
            annotations={0: b"/Annots [11 0 R]"},
            extra={
                11: widget(0, b"/FT /Tx /T (stay) /AA << /U " + action + b" >>"),
                21: copy,
            },
        )
        monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    else:
        data = action_form(action, extra={21: copy})
    with pytest.raises(p.PageEditFailedError, match=r"/AA/U/Fields\[0\].*not a retained field"):
        edit(data, 0)


def dual_field(action, *, nested=False, alias=False):
    entries = b"/FT /Tx /T (stay) " + action
    objects = {9: widget(1, b"/FT /Tx /T (gone)")}
    if nested:
        objects[13] = b"<< /T (parent) /Kids [12 0 R] >>"
        entries += b" /Parent 13 0 R"
    objects[12] = b"<< " + entries + b" >>"
    return form(
        b"9 0 R 13 0 R" if nested else b"9 0 R 12 0 R",
        {1: b"9 0 R"},
        objects,
        catalog=b"/Other 12 0 R" if alias else b"",
    )


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("alias", [False, True])
@pytest.mark.parametrize(
    "action",
    [
        b"/S /ResetForm /Fields [(gone)]",
        b"/S /JavaScript /JS ()",
        b"/S /Named /N /Print /Next << /S /ResetForm /Fields [(gone)] >>",
    ],
)
def test_explicit_action_cannot_double_as_a_field(monkeypatch, nested, alias, action):
    data = dual_field(b"/Type /Action " + action, nested=nested, alias=alias)
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: pytest.fail("wrote"))
    with pytest.raises(p.PageEditFailedError, match=r"/AcroForm/Fields|/Other"):
        edit(data, 0)


@pytest.mark.parametrize(
    "target,extra",
    [
        (b"21 0 R", {21: b"<< /Subtype /Other /T <FEFFD800> >>"}),
        (b"21 0 R", {21: b"<< /FT /Tx /T (shared) >>"}),
        (b"11 0 R", {}),
        (b"<FEFFD800>", {}),
    ],
)
def test_reduction_alone_still_requires_proved_field_targets(monkeypatch, target, extra):
    data = split(kept=b"/AA << /U << /S /ResetForm /Fields [" + target + b"] >> >>", extra=extra)
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: pytest.fail("wrote"))
    with pytest.raises(p.PageEditFailedError, match=r"/AA/U/Fields\[0\]"):
        edit(data, 0)


def test_reduction_rechecks_field_targets_in_the_saved_copy(monkeypatch):
    changed = document(
        1,
        inherited=(),
        catalog=b"/AcroForm << /Fields [9 0 R] >>",
        annotations={0: b"/Annots [11 0 R]"},
        extra={
            9: b"<< /T (shared) /FT /Tx /Ff 2 /V (value) /Kids [11 0 R] >>",
            11: widget(0, b"/Parent 9 0 R /AA << /U << /S /ResetForm /Fields [11 0 R] >> >>"),
        },
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match=r"/AA/U/Fields\[0\]"):
        edit(split(), 0)


def test_reduction_carries_retained_field_targets_and_javascript_together():
    data = split(
        kept=b"/AA << /U << /S /JavaScript /JS () /Next << /S /ResetForm /Fields [9 0 R] >> >> >>"
    )
    result = edit(data, 0)
    assert result.carried.reduced_fields == (("shared", 1),)
    assert b"/JavaScript" in result.data and b"/ResetForm" in result.data


def test_reorder_does_not_prune_or_validate_form_targets():
    data = split(kept=b"/AA << /U << /S /ResetForm /Fields [11 0 R] >> >>")
    assert edit(data, 1, 0, 2).carried.reduced_fields == ()


@pytest.mark.parametrize("claim", [b"/Type /Action", b"/Type /Annot", b"/Subtype /Odd"])
@pytest.mark.parametrize("role", ["root", "kid", "widget", "annotation", "action", "next"])
def test_a_declaration_cannot_cancel_checks_required_by_the_slot(monkeypatch, role, claim):
    # Every form below has a field-only operand with a bare widget kid
    # as its target. The path to it must be checked despite the claim.
    reset = b"/S /ResetForm /Fields [11 0 R]"
    bad = b"/AA << /U << " + reset + b" >> >>"
    objects = {
        9: b"<< /T (shared) /FT /Tx /Kids [10 0 R 11 0 R] >>",
        10: widget(1, b"/Parent 9 0 R", 60),
        11: widget(0, b"/Parent 9 0 R"),
    }
    fields = b"9 0 R"
    kept = b"11 0 R"
    if role in ("root", "kid"):
        fields += b" 12 0 R" if role == "root" else b" 13 0 R"
        parent = b"/Parent 13 0 R" if role == "kid" else b""
        objects[13] = b"<< /T (parent) /Kids [12 0 R] >>"
        objects[12] = b"<< /T (other) /FT /Tx " + parent + b" " + claim + b" " + bad + b" >>"
    elif role in ("widget", "annotation"):
        # Write the unusual subtype only once, without duplicate keys.
        subtype = (
            b""
            if claim.startswith(b"/Subtype")
            else (b"/Subtype /Widget" if role == "widget" else b"/Subtype /Text")
        )
        attrs = b"/Parent 9 0 R" if role == "widget" else b""
        if role == "annotation":
            kept += b" 12 0 R"
        objects[11 if role == "widget" else 12] = (
            b"<< /Rect [20 20 40 40] " + attrs + b" " + subtype + b" " + claim + b" " + bad + b" >>"
        )
    else:
        action = b"<< " + claim + b" " + reset + b" >>"
        if role == "next":
            action = b"<< /S /Named /N /Print /Next [" + action + b"] >>"
        objects[11] = widget(0, b"/Parent 9 0 R /A " + action)
    data = form(fields, {0: kept, 1: b"10 0 R"}, objects)
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: pytest.fail("wrote"))
    with pytest.raises(p.PageEditFailedError) as caught:
        edit(data, 0)
    if role == "widget" and claim == b"/Subtype /Odd":
        # The field tree already has one widget and one non-widget child.
        assert caught.value.detail == "qpdf failed: mixed /AcroForm/Fields[0]/Kids"
        return
    page = "trailer/Root/Pages/Kids[0]/Annots"
    target = {
        "root": "trailer/Root/AcroForm/Fields[1]/AA/U",
        "kid": "trailer/Root/AcroForm/Fields[1]/Kids[0]/AA/U",
        "widget": page + "[0]/AA/U",
        "annotation": page + "[1]/AA/U",
        "action": page + "[0]/A",
        "next": page + "[0]/A/Next[0]",
    }[role]
    assert caught.value.detail == (
        f"qpdf failed: conflicting uses at {page}[0] and {target}/Fields[0]"
    )


@pytest.mark.parametrize("shared", ["field", "annotation"])
def test_conflicting_paths_refuse_without_any_action_declaration(shared):
    # The action itself has no deleted target. It is the independent
    # action and structural slots that make this use ambiguous.
    fields = b"9 0 R 12 0 R" if shared == "field" else b"9 0 R"
    attrs = b"/FT /Tx /T (stay)" if shared == "field" else b"/Subtype /Text /Rect [20 20 40 40]"
    data = form(
        fields,
        {0: b"11 0 R" if shared == "field" else b"11 0 R 12 0 R", 1: b"10 0 R"},
        {
            9: b"<< /FT /Tx /T (shared) /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R /A 12 0 R"),
            12: b"<< " + attrs + b" /S /Named /N /Print >>",
        },
    )
    with pytest.raises(p.PageEditFailedError, match=r"/A|/Fields|/Annots"):
        edit(data, 0)


def test_an_action_key_in_an_appearance_state_dictionary_is_a_state():
    # /A and /AA here are state names, not actions or event dictionaries.
    data = paired_buttons(first=b"Off", second=b"AA", other=b"AA", value=b"/V /AA")
    assert edit(data, 0).carried.reduced_fields == (("r", 1),)


def test_field_alias_seen_before_action_must_also_refuse():
    data = form(
        b"9 0 R 12 0 R",
        {0: b"11 0 R", 1: b"10 0 R"},
        {
            9: b"<< /FT /Tx /T (shared) /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R"),
            12: b"<< /FT /Tx /T (stay) /S /Named /N /Print >>",
        },
        catalog=b"/OpenAction 12 0 R",
    )
    with pytest.raises(p.PageEditFailedError, match=r"/OpenAction|/Fields"):
        edit(data, 0)


def test_reopened_field_and_action_roles_cannot_conflict(monkeypatch):
    changed = document(
        1,
        inherited=(),
        catalog=b"/AcroForm << /Fields [12 0 R] >>",
        extra={12: b"<< /FT /Tx /T (stay) /Type /Action /S /ResetForm /Fields [(gone)] >>"},
    )
    monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    with pytest.raises(p.PageEditFailedError, match=r"/AcroForm/Fields\[0\]"):
        edit(dual_field(b""), 0)


def test_aa_as_a_font_resource_name_is_not_an_additional_action():
    data = split(
        acro=b"/DR << /Font << /AA 20 0 R >> >>",
        extra={
            20: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 21 0 R >>",
            21: stream(b""),
        },
    )
    assert edit(data, 0).carried.reduced_fields == (("shared", 1),)


def test_additional_action_slots_keep_their_role_even_with_an_unusual_key():
    data = split(kept=b"/AA << /AP << /S /ResetForm /Fields [11 0 R] >> >>")
    with pytest.raises(p.PageEditFailedError, match=r"/AA/AP/Fields\[0\]"):
        edit(data, 0)


@pytest.mark.parametrize("slot", [b"/AA", b"/AP"])
def test_action_cannot_double_as_an_event_or_appearance_dictionary(slot):
    data = split(kept=b"/A 12 0 R " + slot + b" 12 0 R", extra={12: b"<< /S /Named /N /Print >>"})
    with pytest.raises(p.PageEditFailedError, match=r"/Annots"):
        edit(data, 0)
