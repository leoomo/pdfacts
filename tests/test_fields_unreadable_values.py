"""#251: fields() must not report values QPDF failed to read as absent.

Files are built with the byte-level builder (synthetic.builder / the page
builder of test_annotations). Expected values come from construction and the
three-answers rule: clean null/missing keys stay absent; values QPDF fails to
read are Unknown with reason unreadable.
"""

from __future__ import annotations

import pytest

import pdfacts
from pdfacts import Unknown, UnknownReason
from pdfacts.forms.model import FieldType
from synthetic.builder import build, build_with_object_stream
from test_annotations import page

_TREE_UNREAD = Unknown(UnknownReason.UNREADABLE, "QPDF cannot read /AcroForm or /Fields")
_V_UNREAD = Unknown(UnknownReason.UNREADABLE, "QPDF cannot read the /V of the field")

PAGES = b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"


def _form_pdf(
    acroform: bytes | None, fields_objects: dict[int, bytes], annots: bytes = b"5 0 R"
) -> bytes:
    catalog = b"<< /Type /Catalog /Pages 2 0 R"
    if acroform is not None:
        catalog += b" /AcroForm " + acroform
    catalog += b" >>"
    return build(
        {
            1: catalog,
            2: PAGES,
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
                + (b" /Annots [" + annots + b"]" if annots else b"")
                + b" >>"
            ),
            5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx /V 6 0 R >>",
            6: b"]",
            **fields_objects,
        },
        1,
    )


def _call_orders(data: bytes):
    """Yield (label, result, repeated) for fresh docs in each prior-reader order."""
    for prior in ("none", "widgets", "annotations", "fields-first"):
        with pdfacts.open(data) as doc:
            if prior == "widgets":
                pdfacts.widgets(doc, 0)
            elif prior == "annotations":
                pdfacts.annotations(doc, 0)
            elif prior == "fields-first":
                pdfacts.fields(doc)
            r1 = pdfacts.fields(doc)
            r2 = pdfacts.fields(doc)
        yield prior, r1, r2


@pytest.mark.parametrize(
    "acroform, objects, whole_tree",
    [
        pytest.param(b"6 0 R", {}, True, id="issue-acroform-6-broken"),
        pytest.param(b"<< /Fields [5 0 R] >>", {}, False, id="issue-fields-array-v-broken"),
        pytest.param(b"<< /Fields 6 0 R >>", {}, True, id="fields-array-ref-broken"),
    ],
)
def test_251_unreadable_acroform_fields_and_v_in_all_orders_and_cached(
    acroform, objects, whole_tree
):
    data = _form_pdf(acroform, objects)
    for prior, r1, r2 in _call_orders(data):
        assert r1 == r2, (prior, r1, r2)
        if whole_tree:
            assert r1 == _TREE_UNREAD, (prior, r1)
        else:
            assert isinstance(r1, tuple) and len(r1) == 1, (prior, r1)
            f = r1[0]
            assert f.value == _V_UNREAD, (prior, f.value)
            assert f.value.reason is UnknownReason.UNREADABLE
            assert f.name == "x" and f.type is FieldType.TEXT and f.ref.object_number == 5, f


def test_251_issue_verbatim_loop():
    # Verbatim construction of issue #251 (page from tests/test_annotations).
    results = []
    for f in (b"6 0 R", b"<< /Fields [5 0 R] >>"):
        data = page(
            b"5 0 R",
            {
                1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm " + f + b" >>",
                5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx /V 6 0 R >>",
                6: b"]",
            },
        )
        with pdfacts.open(data) as d:
            results.append(pdfacts.fields(d))
            assert isinstance(pdfacts.widgets(d, 0), (tuple, Unknown))
            # Again after widgets() on the same document (cached tree reused).
            assert pdfacts.fields(d) == results[-1]
    assert results[0] == _TREE_UNREAD, results[0]
    assert isinstance(results[1], tuple) and len(results[1]) == 1
    assert results[1][0].value == _V_UNREAD, results[1][0].value


@pytest.mark.parametrize(
    "acroform, objects, expected_values, expected_len",
    [
        pytest.param(b"null", {}, (), 0, id="acroform-literal-null"),
        pytest.param(None, {}, (), 0, id="acroform-missing-key"),
        pytest.param(
            b"<< /Fields [5 0 R] >>",
            {5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx /V null >>"},
            (None,),
            1,
            id="v-literal-null",
        ),
        pytest.param(
            b"<< /Fields [5 0 R] >>",
            {5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx /V 6 0 R >>", 6: b"null"},
            (None,),
            1,
            id="v-indirect-clean-null",
        ),
        pytest.param(
            b"<< /Fields [5 0 R] >>",
            {5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx >>"},
            (None,),
            1,
            id="v-missing-key",
        ),
        pytest.param(
            b"<< /Fields [5 0 R] >>",
            {5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx /V 6 0 R >>", 6: b"(hello)"},
            ("hello",),
            1,
            id="v-indirect-clean-string",
        ),
        pytest.param(
            b"<< /Fields [5 0 R] >>",
            {5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx /V (direct) >>"},
            ("direct",),
            1,
            id="v-direct-clean-string",
        ),
    ],
)
def test_251_clean_null_missing_and_clean_values_stay_absent_or_known(
    acroform, objects, expected_values, expected_len
):
    data = _form_pdf(acroform, objects)
    for prior, r1, r2 in _call_orders(data):
        assert r1 == r2, prior
        assert isinstance(r1, tuple) and len(r1) == expected_len, (prior, r1)
        assert tuple(f.value for f in r1) == expected_values, (prior, [f.value for f in r1])


@pytest.mark.parametrize(
    "value_body, expected",
    [
        pytest.param(b"]", [_V_UNREAD, _V_UNREAD], id="both-share-broken-6"),
        pytest.param(b"(shared)", ["shared", "shared"], id="both-share-clean-string-6"),
    ],
)
def test_251_two_fields_sharing_one_value_target(value_body, expected):
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R 7 0 R] >> >>",
            2: PAGES,
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            5: b"<< /FT /Tx /T (a) /V 6 0 R >>",
            7: b"<< /FT /Tx /T (b) /V 6 0 R >>",
            6: value_body,
        },
        1,
    )
    for _prior, r1, r2 in _call_orders(data):
        assert r1 == r2
        assert isinstance(r1, tuple) and len(r1) == 2, r1
        assert [f.name for f in r1] == ["a", "b"], [f.name for f in r1]
        assert [f.value for f in r1] == expected, [f.value for f in r1]


@pytest.mark.parametrize("prior", ["none", "widgets", "fields-first"])
def test_251_broken_and_clean_values_side_by_side(prior):
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R 8 0 R] >> >>",
            2: PAGES,
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            5: b"<< /FT /Tx /T (a) /V 6 0 R >>",
            8: b"<< /FT /Tx /T (b) /V 9 0 R >>",
            6: b"]",
            9: b"(fine)",
        },
        1,
    )
    with pdfacts.open(data) as doc:
        if prior == "widgets":
            pdfacts.widgets(doc, 0)
        elif prior == "fields-first":
            pdfacts.fields(doc)
        got = pdfacts.fields(doc)
        got_again = pdfacts.fields(doc)
    assert got == got_again
    assert isinstance(got, tuple) and len(got) == 2
    assert [f.name for f in got] == ["a", "b"]
    assert [f.value for f in got] == [_V_UNREAD, "fine"]


@pytest.mark.parametrize("prior", ["none", "widgets", "fields-first"])
@pytest.mark.parametrize("broken", [True, False])
def test_251_objstm_field_dicts_shared_value(broken, prior):
    val_body = b"]" if broken else b"(shared)"
    expected_val = _V_UNREAD if broken else "shared"
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R 9 0 R] >> >>",
            2: PAGES,
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            6: val_body,
        },
        [(5, b"<< /FT /Tx /T (a) /V 6 0 R >>"), (9, b"<< /FT /Tx /T (b) /V 6 0 R >>")],
        {5: 0, 9: 1},
        1,
    )
    with pdfacts.open(data) as doc:
        if prior == "widgets":
            pdfacts.widgets(doc, 0)
        elif prior == "fields-first":
            pdfacts.fields(doc)
        got = pdfacts.fields(doc)
        got_again = pdfacts.fields(doc)
    assert got == got_again
    assert isinstance(got, tuple) and len(got) == 2, got
    assert [f.name for f in got] == ["a", "b"]
    assert [f.value for f in got] == [expected_val, expected_val]


@pytest.mark.parametrize("broken", [True, False])
def test_251_v_target_only_looks_at_top_level_v(broken):
    v_ref = b"6 0 R" if broken else b"9 0 R"
    expected = _V_UNREAD if broken else "top"
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R] >> >>",
            2: PAGES,
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            5: (
                b"<< /FT /Tx /T (a) /Note (/V 6 0 R \\( nested \\)) "
                b"/Other << /V 6 0 R >> /Arr [ /V 6 0 R ] /V " + v_ref + b" >>"
            ),
            6: b"]",
            9: b"(top)",
        },
        1,
    )
    with pdfacts.open(data) as doc:
        got = pdfacts.fields(doc)
        got_again = pdfacts.fields(doc)
    assert got == got_again
    assert isinstance(got, tuple) and len(got) == 1
    assert got[0].value == expected, got[0].value


def test_251_inherited_unreadable_v_from_parent_node():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R] >> >>",
            2: PAGES,
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            5: b"<< /FT /Tx /T (par) /V 6 0 R /Kids [8 0 R] >>",
            8: b"<< /T (kid) /Parent 5 0 R >>",
            6: b"]",
        },
        1,
    )
    with pdfacts.open(data) as doc:
        got = pdfacts.fields(doc)
        got_again = pdfacts.fields(doc)
    assert got == got_again
    assert isinstance(got, tuple) and len(got) == 1, got
    assert got[0].name == "par.kid" and got[0].value == _V_UNREAD, got[0]
