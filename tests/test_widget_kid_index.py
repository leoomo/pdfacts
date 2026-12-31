"""The widget's place in its terminal field's /Kids (#653).

Every expected index comes from the constructed /Kids of the byte-built
files. Nothing is inferred from the page, /Annots, state names or exports.
"""

import pytest

import pdfacts as p
from pdfacts.core.values import Unknown, UnknownReason
from synthetic.builder import build
from test_forms import widget


def widgets_of(data):
    with p.open(data) as document:
        return p.widgets(document, 0)


def by_number(widgets):
    return {w.ref.object_number: w for w in widgets}


def two_kids_file(kids: bytes, opt: bytes, annots: bytes) -> bytes:
    """A radio group of two kids on one page, with the /Kids, /Opt and
    /Annots orders the case names."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [8 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots " + annots + b" >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            7: widget(b"/Parent 8 0 R /AS /B"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt " + opt + b" /Kids " + kids + b" >>",
        },
        1,
    )


def test_the_kid_index_pairs_the_export_value_as_constructed():
    """The /Annots order is the same in both files; the /Kids and /Opt are
    permuted together, and each kid_index pairs with its export value."""
    first = by_number(widgets_of(two_kids_file(b"[6 0 R 7 0 R]", b"[(A) (B)]", b"[6 0 R 7 0 R]")))
    assert first[6].export_value == "A"
    assert first[6].kid_index == 0
    assert first[7].export_value == "B"
    assert first[7].kid_index == 1
    second = by_number(widgets_of(two_kids_file(b"[7 0 R 6 0 R]", b"[(B) (A)]", b"[6 0 R 7 0 R]")))
    assert second[6].export_value == "A"
    assert second[6].kid_index == 1
    assert second[7].export_value == "B"
    assert second[7].kid_index == 0
    # The two files give identical widgets but for the new fact.
    for number in (6, 7):
        for attribute in ("ref", "rect", "states", "state", "field"):
            assert getattr(first[number], attribute) == getattr(second[number], attribute)


def test_repeated_export_values_do_not_order_the_kids():
    """Of several kids that share one export value, the kid_index still
    gives each one its own place."""
    widgets = by_number(widgets_of(two_kids_file(b"[6 0 R 7 0 R]", b"[(A) (A)]", b"[6 0 R 7 0 R]")))
    assert widgets[6].export_value == "A" and widgets[6].kid_index == 0
    assert widgets[7].export_value == "A" and widgets[7].kid_index == 1


def merged_file() -> bytes:
    """A widget that is its own terminal field: merged field and widget."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [6 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R] >>",
            6: widget(b"/T (a) /FT /Tx /V (x)"),
        },
        1,
    )


def missing_kids_file() -> bytes:
    """The field's /Kids lists another widget; this one names the field as
    its /Parent anyway."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [8 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R] >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            7: widget(b"/Parent 8 0 R /AS /B"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(A) (B)] /Kids [7 0 R] >>",
        },
        1,
    )


def twice_kids_file() -> bytes:
    """The field's /Kids lists the widget twice."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [8 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R] >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(A) (B)] /Kids [6 0 R 6 0 R] >>",
        },
        1,
    )


def two_parents_file(roots=b"8 0 R 9 0 R") -> bytes:
    """Two fields claim the widget through their /Kids."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [" + roots + b"] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R] >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(A)] /Kids [6 0 R] >>",
            9: b"<< /T (q) /FT /Btn /Ff 32768 /Opt [(B)] /Kids [6 0 R] >>",
        },
        1,
    )


def test_a_merged_field_and_widget_gives_none():
    """A widget that is its own terminal field has no place in a /Kids."""
    (widget_,) = widgets_of(merged_file())
    assert isinstance(widget_.field, p.Field)
    assert widget_.kid_index is None


@pytest.mark.parametrize(
    "file_builder",
    [missing_kids_file, twice_kids_file, two_parents_file],
)
def test_a_broken_kid_link_gives_unknown(file_builder):
    """A widget missing from its parent's /Kids, listed twice there, or
    claimed by two parents: the link does not hold, and the kid_index is
    unknown. Where the field is unknown too, the reasons are the same; in
    the two-parents file the field keeps its reference with unknown facts,
    as the conventions give for an invalid tree node."""
    widgets = widgets_of(file_builder())
    assert len(widgets) == 1
    widget_ = widgets[0]
    assert isinstance(widget_.kid_index, Unknown)
    assert widget_.kid_index.reason == UnknownReason.INVALID
    if isinstance(widget_.field, Unknown):
        assert widget_.kid_index.reason == widget_.field.reason
        assert widget_.kid_index.detail == widget_.field.detail
    else:
        assert widget_.field.name == Unknown(
            UnknownReason.INVALID, "the field tree is not valid here"
        )


def test_a_radio_group_across_two_pages_gives_indices_across_both():
    """The kids lie on two pages; each kid_index is its place in the one
    /Kids, whatever page the widget is on."""
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [8 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R 5 0 R] /Count 2 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R] >>",
            5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [7 0 R] >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            7: widget(b"/Parent 8 0 R /AS /B"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(A) (B)] /Kids [6 0 R 7 0 R] >>",
        },
        1,
    )
    with p.open(data) as document:
        page0 = by_number(p.widgets(document, 0))
        page1 = by_number(p.widgets(document, 1))
    assert page0[6].kid_index == 0 and page0[6].export_value == "A"
    assert page1[7].kid_index == 1 and page1[7].export_value == "B"


def _no_acroform_file():
    """The widget and its field, and /AcroForm absent."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R 7 0 R] >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            7: widget(b"/Parent 8 0 R /AS /B"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(A) (B)] /Kids [6 0 R 7 0 R] >>",
        },
        1,
    )


def _empty_fields_file():
    """A field for each widget, and /Fields empty."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R 7 0 R] >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            7: widget(b"/Parent 8 0 R /AS /B"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(A) (B)] /Kids [6 0 R 7 0 R] >>",
        },
        1,
    )


def _no_fields_file():
    """A field for each widget, and /AcroForm without /Fields."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R 7 0 R] >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            7: widget(b"/Parent 8 0 R /AS /B"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(A) (B)] /Kids [6 0 R 7 0 R] >>",
        },
        1,
    )


def _fields_not_an_array_file():
    """A field for each widget, and /Fields written as a reference to a
    dictionary."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields 5 0 R >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R 7 0 R] >>",
            5: b"<< /T (x) >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            7: widget(b"/Parent 8 0 R /AS /B"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(A) (B)] /Kids [6 0 R 7 0 R] >>",
        },
        1,
    )


def _field_not_listed_file():
    """The field 8 is not in /Fields; another field's /Kids names widget 7."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [9 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
            b" /Annots [6 0 R 7 0 R] >>",
            6: widget(b"/Parent 8 0 R /AS /Off"),
            7: widget(b"/Parent 8 0 R /AS /B"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(A) (B)] /Kids [6 0 R 7 0 R] >>",
            9: b"<< /T (r) /FT /Tx /Kids [7 0 R] >>",
        },
        1,
    )


@pytest.mark.parametrize(
    "file_builder",
    [
        _no_acroform_file,
        _empty_fields_file,
        _no_fields_file,
        _fields_not_an_array_file,
    ],
)
def test_a_field_outside_the_field_tree_keeps_its_kid_index(file_builder):
    """Where /AcroForm does not reach the widget's field, the field is
    still the widget's field, and the kid_index is the place in the /Kids
    the link check verified: one entry, every entry a widget."""
    widgets = widgets_of(file_builder())
    assert len(widgets) == 2
    ordered = sorted(widgets, key=lambda w: w.kid_index)
    assert [w.kid_index for w in ordered] == [0, 1]
    assert [w.export_value for w in ordered] == ["A", "B"]
    for widget_ in widgets:
        assert isinstance(widget_.field, p.Field)


@pytest.mark.parametrize("roots", [(9,), (8, 9), (9, 8), (8,), ()])
@pytest.mark.parametrize("fields_first", [True, False])
def test_observed_owners(roots, fields_first):
    data = two_parents_file(b" ".join(b"%d 0 R" % n for n in roots))
    with p.open(data) as doc:
        for _ in range(2):
            if fields_first:
                fields = p.fields(doc)
            (w,) = p.widgets(doc, 0)
            if not fields_first:
                fields = p.fields(doc)
            assert tuple(f.ref.object_number for f in fields) == roots
            assert w.ref.object_number == 6
            if 9 in roots:
                assert all(isinstance(f.kid_count, Unknown) for f in fields)
                if 8 in roots:
                    assert w.field == fields[roots.index(8)]
                    assert isinstance(w.kid_index, Unknown)
                    assert isinstance(w.export_value, Unknown)
                else:
                    assert isinstance(w.field, Unknown)
                    assert w.field.reason == UnknownReason.INVALID
                    assert w.field == w.kid_index == w.export_value
            else:
                assert w.field.ref.object_number == 8
                assert w.field.in_form == bool(roots)
                assert (w.kid_index, w.export_value, w.field.kid_count) == (0, "A", 1)
                if roots:
                    assert w.field == fields[0]


def test_distinct_owners_can_share_positions_across_pages():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [9 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R 5 0 R] /Count 2 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Annots [6 0 R 10 0 R] >>",
            5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Annots [7 0 R] >>",
            6: widget(b"/Parent 8 0 R"),
            7: widget(b"/Parent 8 0 R").replace(b"/P 4", b"/P 5"),
            10: widget(b"/Parent 9 0 R"),
            8: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(B) (A)] /Kids [7 0 R 6 0 R] >>",
            9: b"<< /T (p) /FT /Btn /Ff 32768 /Opt [(B)] /Kids [10 0 R] >>",
        },
        1,
    )
    with p.open(data) as doc:
        (seven,) = p.widgets(doc, 1)
        six, ten = p.widgets(doc, 0)
        assert [
            (w.field.ref.object_number, w.kid_index, w.export_value) for w in (six, seven, ten)
        ] == [(8, 1, "A"), (8, 0, "B"), (9, 0, "B")]


def test_only_the_competing_child_loses_its_link():
    six, seven = widgets_of(_field_not_listed_file())
    assert (six.field.ref.object_number, six.kid_index, six.export_value) == (8, 0, "A")
    assert isinstance(seven.field, Unknown)
    assert seven.field == seven.kid_index == seven.export_value


def test_direct_field_competes_with_unlisted_indirect_parent():
    """The direct root and object 8 both list widget 6."""
    data = two_parents_file(b"<< /T (d) /FT /Btn /Ff 32768 /Kids [6 0 R] >>")
    with p.open(data) as doc:
        (root,) = p.fields(doc)
        assert root.ref.object_number is None
        (child,) = p.widgets(doc, 0)
        assert child.ref.object_number == 6
        for fact in (child.field, child.kid_index, child.export_value):
            assert isinstance(fact, Unknown)
            assert fact.reason == UnknownReason.INVALID
