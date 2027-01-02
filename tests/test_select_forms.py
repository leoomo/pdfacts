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
