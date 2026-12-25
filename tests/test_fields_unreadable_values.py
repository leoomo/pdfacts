"""#251: fields() must not report values QPDF failed to read as absent.

Round 2 rule (Lead's decision): the field tree is built once in a fresh QPDF
view; if QPDF gives any warning while building it (resolving /AcroForm,
/Fields, any node, /V, /DV, /Ff, conversion, or anything else read for the
tree), fields() gives one Unknown with reason unreadable for the whole call.
No partial known values beside an unread one. A clean null or absent /V and a
clean tree stay exactly as on main.

Files are built with the byte-level builder (synthetic.builder / the page
builder of test_annotations and the audit-199 sample builder). Expected values
come from construction and the three-answers rule (AGENTS.md, rule 2).
Synthetic test inputs only.
"""

from __future__ import annotations

import zlib

import pytest

import pdfacts
from pdfacts import Unknown, UnknownReason
from pdfacts.forms.model import FieldType
from synthetic.builder import build, build_with_object_stream, stream
from test_annotations import page

_TREE_UNREAD = Unknown(
    UnknownReason.UNREADABLE, "QPDF warns while reading the field tree of /AcroForm"
)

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


def _assert_whole_unknown_in_all_orders(data: bytes):
    for prior, r1, r2 in _call_orders(data):
        assert r1 == r2 == _TREE_UNREAD, (prior, r1)
        assert r1.reason is UnknownReason.UNREADABLE


# --- Issue #251 cases under the round-2 whole-call rule -------------------------


@pytest.mark.parametrize(
    "acroform, objects",
    [
        pytest.param(b"6 0 R", {}, id="issue-acroform-6-broken"),
        pytest.param(b"<< /Fields [5 0 R] >>", {}, id="issue-fields-array-v-broken"),
        pytest.param(b"<< /Fields 6 0 R >>", {}, id="fields-array-ref-broken"),
    ],
)
def test_251_unreadable_acroform_fields_and_v_whole_call_in_all_orders(acroform, objects):
    data = _form_pdf(acroform, objects)
    _assert_whole_unknown_in_all_orders(data)


def test_251_issue_verbatim_loop():
    # Verbatim construction of issue #251 (page from tests/test_annotations):
    # under round 2 both entries give the whole-call Unknown unreadable.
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
    assert results == [_TREE_UNREAD, _TREE_UNREAD], results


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
        pytest.param(
            b"6 0 R",
            {
                6: b"<< /Fields [5 0 R] >>",
                5: (
                    b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx"
                    b" /V (clean) /Ff 2 /DV (d) >>"
                ),
            },
            ("clean",),
            1,
            id="indirect-clean-acroform-dict-clean-ff-and-dv",
        ),
        pytest.param(
            b"<< /Fields [5 0 R] >>",
            {5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx /Ff null /DV null >>"},
            (None,),
            1,
            id="clean-null-ff-and-dv",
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


def test_251_clean_ff_and_dv_keep_constructed_values():
    data = _form_pdf(
        b"<< /Fields [5 0 R] >>",
        {5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx /V (val) /DV (def) /Ff 3 >>"},
    )
    for _prior, r1, r2 in _call_orders(data):
        assert r1 == r2
        assert isinstance(r1, tuple) and len(r1) == 1
        f = r1[0]
        assert (f.value, f.default_value, f.field_flags, f.type) == (
            "val",
            "def",
            3,
            FieldType.TEXT,
        ), f


def test_251_clean_fields_array_null_or_missing_keeps_main_invalid():
    # /Fields written as literal null or missing (no QPDF warning): main's
    # invalid-in-file answer is kept, never unreadable.
    for acroform in (b"<< /Fields null >>", b"<< >>"):
        data = _form_pdf(acroform, {})
        for prior, r1, r2 in _call_orders(data):
            assert r1 == r2, prior
            assert isinstance(r1, Unknown) and r1.reason is UnknownReason.INVALID, (prior, r1)


@pytest.mark.parametrize(
    "value_body, whole_unknown, expected_values",
    [
        pytest.param(b"]", True, None, id="both-share-broken-6"),
        pytest.param(b"(shared)", False, ("shared", "shared"), id="both-share-clean-string-6"),
    ],
)
def test_251_two_fields_sharing_one_value_target(value_body, whole_unknown, expected_values):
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
        if whole_unknown:
            assert r1 == _TREE_UNREAD, r1
        else:
            assert isinstance(r1, tuple) and len(r1) == 2, r1
            assert [f.name for f in r1] == ["a", "b"]
            assert [f.value for f in r1] == list(expected_values)


@pytest.mark.parametrize("prior", ["none", "widgets", "fields-first"])
def test_251_broken_and_clean_values_side_by_side_gives_no_partial_known(prior):
    # Round 2: a broken /V on field 5 must NOT leave field 8's clean "fine" known
    # beside it; the whole call is Unknown unreadable.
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
    assert got == got_again == _TREE_UNREAD, got


@pytest.mark.parametrize("prior", ["none", "widgets", "fields-first"])
@pytest.mark.parametrize("broken", [True, False])
def test_251_objstm_field_dicts_shared_value(broken, prior):
    val_body = b"]" if broken else b"(shared)"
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
    if broken:
        assert got == _TREE_UNREAD, got
    else:
        assert isinstance(got, tuple) and [f.value for f in got] == ["shared", "shared"], got


@pytest.mark.parametrize("broken", [True, False])
def test_251_only_keys_read_for_tree_cause_warning(broken):
    # Inner /Other dict holds a reference to broken 6 but /Other is not an entry
    # _field_entry reads: with clean top-level /V it warns nothing and stays known.
    v_ref = b"6 0 R" if broken else b"9 0 R"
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
    if broken:
        assert got == _TREE_UNREAD, got
    else:
        assert isinstance(got, tuple) and len(got) == 1
        assert got[0].value == "top", got[0].value


# --- Review 192 snippets (all with round-2 whole-call expectations) ------------


def _r2_a_b():
    a = b"<< /FT /Tx /T (a) /V 6 0 R >>"
    b = a.replace(b"(a)", b"(b)")
    return a, b


def _r2_make(a: bytes, b: bytes) -> bytes:
    return _form_pdf(b"<< /Fields [5 0 R 9 0 R] >>", {5: a, 9: b}, b"")


_R2_BASE = {
    1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R 9 0 R] >> >>",
    2: PAGES,
    3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
}


def _r2_stm(obs: dict[int, bytes], slots: list[tuple[int, bytes]]) -> bytes:
    return build_with_object_stream(obs, slots, {n: i for i, (n, _) in enumerate(slots)}, 1)


def test_r2_review192_p1_fields_and_broken_value_share_objstm():
    a, b = _r2_a_b()
    _assert_whole_unknown_in_all_orders(_r2_stm(_R2_BASE, [(5, a), (6, b"]"), (9, b)]))


@pytest.mark.parametrize("arr", [b"5 0 R 9 0 R", b"9 0 R 5 0 R"], ids=["ab-order", "ba-order"])
def test_r2_review192_p1_shared_objstm_one_null_one_broken_target(arr: bytes):
    a, b = _r2_a_b()
    base = _R2_BASE
    data = _r2_stm(
        {
            **base,
            1: base[1].replace(b"5 0 R 9 0 R", arr),
            5: a,
            9: b.replace(b"6 0 R", b"10 0 R"),
        },
        [(6, b"null"), (10, b"]")],
    )
    _assert_whole_unknown_in_all_orders(data)


def test_r2_review192_p1_dv_warning_spent_before_other_field():
    a, b = _r2_a_b()
    _assert_whole_unknown_in_all_orders(_r2_make(a.replace(b"/V", b"/DV"), b))


@pytest.mark.parametrize(
    "v",
    [b"/#56 6 0 R", b"/V 6 %hi\n0 R", b"/V 6 0 %hi\nR", b"/V +6 0 R"],
    ids=["escaped-key", "comment-before-gen", "comment-before-R", "signed-ref"],
)
def test_r2_review192_p2_failed_raw_binding_refs(v: bytes):
    a, b = _r2_a_b()
    _assert_whole_unknown_in_all_orders(_r2_make(a, b.replace(b"/V 6 0 R", v)))


def test_r2_review192_p2_header_with_comment_separator():
    a, b = _r2_a_b()
    data = _r2_make(a, b"    " + b).replace(b"9 0 obj\n    ", b"9 %\n0 obj\n  ")
    _assert_whole_unknown_in_all_orders(data)


def test_r2_review192_p2_leading_space_at_xref_offset():
    a, b = _r2_a_b()
    data = _r2_make(a, b).replace(b"9 0 obj\n", b" 9 0 obj")
    _assert_whole_unknown_in_all_orders(data)


@pytest.mark.parametrize("pad", [0, 150], ids=["first-9", "first-159"])
def test_r2_review192_p3_flate_objstm_first_is_decoded_offset(pad: int):
    a, b = _r2_a_b()
    x = _r2_stm({**_R2_BASE, 6: b"]"}, [(5, a + b" " * 300), (9, b)])
    i = x.index(b"7 0 obj")
    j = x.index(b"8 0 obj")
    raw = b"5 0 9 %d " % (len(a) + 1)
    head = raw + b" " * pad
    z = zlib.compress(head + a + b" " + b + b" ")
    obj = (
        b"7 0 obj\n"
        + stream(z, b"/Type /ObjStm /N 2 /First %d /Filter /FlateDecode" % len(head))
        + b"\nendobj\n"
    )
    data = x[:i] + obj.ljust(j - i) + x[j:]
    _assert_whole_unknown_in_all_orders(data)


@pytest.mark.parametrize(
    "field_obj",
    [
        pytest.param(b"<< /FT /Tx /T (a) /DV 6 0 R >>", id="dv-conversion-warning"),
        pytest.param(b"<< /FT /Ch /T (a) /V [6 0 R] >>", id="v-array-conversion-warning"),
    ],
)
def test_r2_review192_p4_warnings_during_value_conversion_and_close(field_obj: bytes):
    data = _form_pdf(b"<< /Fields [5 0 R] >>", {5: field_obj}, b"")
    _assert_whole_unknown_in_all_orders(data)


def test_r2_review192_p5_clean_child_v_overrides_broken_parent_but_whole_unknown():
    # Reviewer point 5 case, kept as a test of the whole-call answer (round 2
    # drops per-field /V overrides entirely): parent 5 has broken /V 6 0 R and
    # child 9 has clean /V (mine) — QPDF warns resolving parent 5's /V during
    # the build, so fields() is whole-call Unknown unreadable.
    a, _b = _r2_a_b()
    data = _form_pdf(
        b"<< /Fields [5 0 R] >>",
        {5: a.replace(b">>", b"/Kids [9 0 R] >>"), 9: b"<< /T (kid) /Parent 5 0 R /V (mine) >>"},
        b"",
    )
    _assert_whole_unknown_in_all_orders(data)


def test_251_inherited_unreadable_v_from_parent_node_whole_unknown():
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
    for _prior, r1, r2 in _call_orders(data):
        assert r1 == r2 == _TREE_UNREAD, r1


# --- Interface audit 199, item 3 (verbatim sample builder from report) ---------


def _audit_199_sample(pg: bytes = b"", cat: bytes = b"", v: bytes = b"]") -> bytes:
    # Verbatim builder of interface audit 199 (report gbccr3zvoaepr9161shfs2qj).
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R " + cat + b" >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> "
            + pg
            + b" >>",
            6: v,
        },
        1,
    )


@pytest.mark.parametrize(
    "cat",
    [
        pytest.param(b"/AcroForm << /Fields [<< /FT /Btn /Ff 6 0 R >>] >>", id="btn-ff-broken-6"),
        pytest.param(b"/AcroForm << /Fields [<< /FT /Tx /DV 6 0 R >>] >>", id="tx-dv-broken-6"),
        pytest.param(b"/AcroForm 6 0 R", id="acroform-ref-broken-6"),
    ],
)
def test_r2_audit199_item3_ff_dv_acroform_unreadable_give_whole_call_unknown(cat: bytes):
    # From construction: object 6 is written `]` (default v=b"]"), which QPDF
    # reads as null after warning "treating unexpected array close token as null".
    # All three give whole-call Unknown unreadable, never main's flags 0 / CHECKBOX,
    # default_value None or ().
    data = _audit_199_sample(cat=cat)
    _assert_whole_unknown_in_all_orders(data)
    with pdfacts.open(data) as doc:
        # Also after another reader first.
        assert isinstance(pdfacts.inspect(doc), object)
        assert pdfacts.fields(doc) == _TREE_UNREAD


# --- Stray-# names follow main's own "Text strings and names" convention --------

_STRAY_DETAIL = "a name with a # not followed by two hexadecimal digits"


def test_251_stray_hash_v_keeps_main_value_invalid_not_whole_unknown():
    data = _form_pdf(
        b"<< /Fields [5 0 R] >>",
        {5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Btn /V /Y#zzs >>"},
    )
    want = Unknown(UnknownReason.INVALID, f"the value of the field is {_STRAY_DETAIL}")
    with pdfacts.open(data) as doc:
        r1 = pdfacts.fields(doc)
        r2 = pdfacts.fields(doc)
        dw = list(doc.warnings)
    assert r1 == r2
    assert isinstance(r1, tuple) and len(r1) == 1, r1
    assert r1[0].type is FieldType.CHECKBOX and r1[0].value == want, r1[0]
    assert any("name with stray #" in w for w in dw), dw


def test_251_stray_hash_ft_keeps_main_type_invalid_not_whole_unknown():
    data = _form_pdf(
        b"<< /Fields [5 0 R] >>",
        {5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /T#zzx >>"},
    )
    want = Unknown(UnknownReason.INVALID, f"the /FT of the field is {_STRAY_DETAIL}")
    with pdfacts.open(data) as doc:
        r1 = pdfacts.fields(doc)
        r2 = pdfacts.fields(doc)
        dw = list(doc.warnings)
    assert r1 == r2
    assert isinstance(r1, tuple) and len(r1) == 1, r1
    assert r1[0].type == want, r1[0].type
    assert any("name with stray #" in w for w in dw), dw


def test_251_stray_hash_does_not_mask_other_build_warning():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R 8 0 R] >> >>",
            2: PAGES,
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            5: b"<< /FT /Tx /T (a) /V 6 0 R >>",
            8: b"<< /FT /Tx /T /Bad#zz >>",
            6: b"]",
        },
        1,
    )
    with pdfacts.open(data) as doc:
        r1 = pdfacts.fields(doc)
        dw = list(doc.warnings)
    assert r1 == _TREE_UNREAD, r1
    assert any("name with stray #" in w for w in dw), dw
    assert any("treating unexpected array close token as null" in w for w in dw), dw


# --- Review 206: damage QPDF meets while the fresh view opens -------------------
# Opening resolves the catalog, and with it the object stream it is in. QPDF
# warns of an object once, so the later read of the tree meets a silent null.

_CATALOG = b"<< /Type /Catalog /Pages 2 0 R /AcroForm %s >>"
_PAGE = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Annots [5 0 R] >>"
_FIELD = b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx /V %s >>"


def _opened_damage_direct(acroform: bytes, value: bytes = b"(v)") -> bytes:
    return build({1: _CATALOG % acroform, 2: PAGES, 3: _PAGE, 5: _FIELD % value}, 1)


def _opened_damage_in_stream(acroform: bytes, field_in_stream: bool) -> bytes:
    objects = {2: PAGES, 3: _PAGE}
    slots = [(1, _CATALOG % acroform), (6, b"]")]
    field = _FIELD % b"6 0 R"
    if field_in_stream:
        slots.append((5, field))
    else:
        objects[5] = field
    return build_with_object_stream(objects, slots, {n: i for i, (n, _) in enumerate(slots)}, 1)


@pytest.mark.parametrize(
    ("data", "catalog_rule_a"),
    [
        pytest.param(_opened_damage_direct(b"]"), True, id="acroform in the catalog"),
        pytest.param(
            _opened_damage_direct(b"<< /Fields [5 0 R << /T (y) /FT /Tx /V ] >>] >>"),
            True,
            id="value of a direct field",
        ),
        pytest.param(
            _opened_damage_in_stream(b"<< /Fields [5 0 R] >>", field_in_stream=True),
            False,
            id="catalog field and value in one object stream",
        ),
        pytest.param(
            _opened_damage_in_stream(b"<< /Fields [5 0 R] >>", field_in_stream=False),
            False,
            id="catalog and value in one object stream",
        ),
        pytest.param(
            _opened_damage_in_stream(b"6 0 R", field_in_stream=False),
            False,
            id="acroform in the catalog's object stream",
        ),
        pytest.param(
            _opened_damage_direct(b"<< /Fields ] >>"), True, id="fields in a direct acroform"
        ),
    ],
)
def test_review206_damage_heard_while_the_view_opens_gives_whole_unknown(data, catalog_rule_a):
    if catalog_rule_a:
        # The stray `]` sits directly in catalog object 1: QPDF warns at open that
        # it mis-read object 1, so rule A (#220 round 12) makes every QPDF value
        # Unknown(engines-disagree) in every prior-reader order.
        rule_a_u = Unknown(UnknownReason.ENGINES_DISAGREE, "QPDF mis-read the catalog")
        for prior, r1, r2 in _call_orders(data):
            assert r1 == r2 == rule_a_u, (prior, r1)
        with pdfacts.open(data) as doc:
            pdfacts.fields(doc)
            assert rule_a_u.detail in doc.warnings
        return
    _assert_whole_unknown_in_all_orders(data)
    with pdfacts.open(data) as doc:
        pdfacts.fields(doc)
        assert any("unexpected array close" in text for text in doc.warnings)


# --- Review 215: a duplicated key #195 relaxes, inside a field of the tree ------


def _field_with(entries: bytes) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R] >> >>",
            2: PAGES,
            3: _PAGE,
            5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Btn " + entries + b" >>",
            6: b"]",
        },
        1,
    )


def test_review215_a_relaxed_duplicate_in_a_field_keeps_the_last_value():
    data = _field_with(b"/Ff 1 /Ff 65536")
    for prior, r1, r2 in _call_orders(data):
        assert isinstance(r1, tuple) and r1 == r2, (prior, r1)
        assert [field.field_flags for field in r1] == [65536], (prior, r1)
    with pdfacts.open(data) as doc:
        pdfacts.fields(doc)
        assert any("duplicated key /Ff" in text for text in doc.warnings)


def test_review215_a_relaxed_duplicate_beside_a_damaged_value_is_unknown():
    _assert_whole_unknown_in_all_orders(_field_with(b"/Ff 1 /Ff 65536 /V 6 0 R"))
