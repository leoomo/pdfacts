"""Synthetic terminal fields. The constructed /Kids determines each count (#661)."""

from dataclasses import replace

import pytest

import pdfacts as p
from synthetic.builder import build
from test_forms import forms_file, widget
from test_widget_kid_index import merged_file, two_parents_file


def refs(numbers):
    return b"[" + b" ".join(b"%d 0 R" % n for n in numbers) + b"]"


def group(kids, pages, *, listed=True):
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R"
        + (b" /AcroForm << /Fields [8 0 R] >>" if listed else b"")
        + b" >>",
        2: b"<< /Type /Pages /Kids [4 0 R 5 0 R] /Count 2 >>",
        8: b"<< /T (colour) /FT /Btn /Ff 32768 /Kids " + refs(kids) + b" >>",
    }
    for page, numbers in enumerate(pages, 4):
        objects[page] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Annots "
            + refs(numbers)
            + b" >>"
        )
    for n in kids:
        page = 5 if n in pages[1] else 4
        objects[n] = b"<< /Subtype /Widget /Parent 8 0 R /Rect [10 10 20 20] /P %d 0 R >>" % page
    return build(objects, 1)


@pytest.mark.parametrize(
    ("kids", "pages"),
    [
        ((), ((), ())),
        ((6,), ((6,), ())),
        ((6, 7), ((7, 6), ())),
        ((6, 7, 9), ((7, 6), (9,))),
        ((6, 7, 9), ((6,), (7,))),
    ],
)
def test_count_and_places(kids, pages):
    with p.open(group(kids, pages)) as doc:
        (field,) = p.fields(doc)
        assert field.kid_count == len(kids)
        seen = set()
        for index, numbers in enumerate(pages):
            widgets = p.widgets(doc, index)
            assert len(widgets) == len(numbers)
            for w in widgets:
                assert w.field == field
                seen.add(w.kid_index)
        assert seen == {kids.index(n) for page in pages for n in page}


def test_merged():
    with p.open(merged_file()) as doc:
        (field,) = p.fields(doc)
        assert field.kid_count is None
        assert p.widgets(doc, 0)[0].field == field


@pytest.mark.parametrize("kids", [(6, 7, 9), (6, 7, 7)])
def test_unlisted_parent(kids):
    with p.open(group(kids, ((6,), ()), listed=False)) as doc:
        count = p.widgets(doc, 0)[0].field.kid_count
        if len(set(kids)) != len(kids):
            assert isinstance(count, p.Unknown) and "more than once" in count.detail
        else:
            assert count == len(kids)


@pytest.mark.parametrize(
    ("kids", "detail"),
    [
        (b"42", "not an array"),
        (b"[7 0 R]", "not a widget"),
        (b"[42]", "not a widget"),
        (b"[6 0 R 6 0 R]", "more than once"),
    ],
)
def test_invalid_kids(kids, detail):
    data = forms_file(
        {6: widget(b"/Parent 8 0 R")},
        b"[8 0 R]",
        {7: b"<< /Subtype /Text /Parent 8 0 R >>", 8: b"<< /T (a) /Kids " + kids + b" >>"},
    )
    with p.open(data) as doc:
        (field,) = p.fields(doc)
        assert field.kid_count.reason is p.UnknownReason.INVALID
        assert detail in field.kid_count.detail
        assert isinstance(p.widgets(doc, 0)[0].field, p.Unknown)


def test_invalid_tree_node():
    with p.open(two_parents_file()) as doc:
        first, second = p.fields(doc)
        assert first == p.widgets(doc, 0)[0].field
        for field in (first, second):
            assert field.kid_count.reason is p.UnknownReason.INVALID
            assert "tree" in field.kid_count.detail


def test_cut_tree_preserves_whole_answer_unknown():
    objects = {20: b"<< /T (root) /Kids [21 0 R] >>"}
    for n in range(21, 52):
        objects[n] = b"<< /T (n) /Parent %d 0 R /Kids [%d 0 R] >>" % (n - 1, n + 1)
    data = forms_file({52: widget(b"/T (leaf) /Parent 51 0 R /Kids []")}, b"[20 0 R]", objects)
    with p.open(data) as doc:
        for answer in (p.fields(doc), p.widgets(doc, 0)[0].field):
            assert answer.reason is p.UnknownReason.UNREADABLE
            assert "32" in answer.detail


@pytest.mark.parametrize(
    ("value", "error"), [(True, TypeError), (1.0, TypeError), (-1, ValueError)]
)
def test_count_validation(value, error):
    with p.open(merged_file()) as doc:
        with pytest.raises(error, match="^kid_count"):
            replace(p.fields(doc)[0], kid_count=value)


def test_unlisted_widget_with_its_own_kids():
    kids = (7, 9)
    data = forms_file(
        {6: widget(b"/T (merged) /Kids " + refs(kids))},
        b"[]",
        {kid: widget(b"/Parent 6 0 R") for kid in kids},
    )
    with p.open(data) as doc:
        assert p.widgets(doc, 0)[0].field.kid_count == len(kids)
