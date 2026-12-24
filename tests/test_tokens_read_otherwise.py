"""Rule A (object numbers and references on open) and Rule B (long content numbers) of #220.

Every file is built from the numbers and tokens the construction writes; expected
`Unknown` details are formatted from those same construction parameters, never
read back from pdfacts.
"""

from __future__ import annotations

import pytest

import pdfacts
from pdfacts import Unknown, UnknownReason
from synthetic.builder import build, build_with_object_stream, stream

DISAGREE = UnknownReason.ENGINES_DISAGREE
UNREADABLE = UnknownReason.UNREADABLE

_R_FORM = b"/Type /XObject /Subtype /Form"
_F_BBOX = b" /BBox [0 0 100 20]"
_G_BBOX = b" /BBox [0 0 200 20]"
_AP = b"/AP << /N << /On 7 0 R /Off 8 0 R >> >>"


def long_detail(obj_num: int, obj_gen: int, nbytes: int) -> str:
    return (
        f"object {obj_num} {obj_gen} writes a number of {nbytes} bytes, of which PDFium reads 256"
    )


def ref_detail(
    obj_num: int,
    obj_gen: int,
    ref_num: int,
    ref_gen: int,
    real_gen: int = 0,
) -> str:
    return (
        f"object {obj_num} {obj_gen} refers to {ref_num} {ref_gen} R, "
        f"and the cross-reference gives "
        f"object {ref_num} with generation {real_gen}: QPDF reads null, PDFium object {ref_num}"
    )


def _standard_objects() -> dict[int, bytes]:
    return {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
            b" /Contents 5 0 R /Resources << /Font << /F1 9 0 R >> >> >>"
        ),
        5: stream(b""),
        9: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        11: b"/On",
        12: b"/On",
        13: b"[0 1 -1 0 0 0]",
    }


def annot_pdf(
    annot_tail: bytes,
    extra: dict[int, bytes] | None = None,
    contents: bytes = b"",
    ap7_extra: bytes = b"",
) -> bytes:
    objs = _standard_objects()
    objs[4] = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents 5 0 R"
        b" /Resources << /Font << /F1 9 0 R >> >> /Annots [6 0 R] >>"
    )
    objs[5] = stream(contents)
    objs[6] = (
        b"<< /Type /Annot /Subtype /Square /Rect [10 10 210 50] " + _AP + b" " + annot_tail + b" >>"
    )
    objs[7] = stream(b"0 0 100 20 re f", _R_FORM + _F_BBOX + ap7_extra)
    objs[8] = stream(b"0 0 100 20 re f", _R_FORM + _G_BBOX)
    if extra:
        objs.update(extra)
    return build(objs, 1)


def content_pdf(contents: bytes, contents_ref: bytes | None = None) -> bytes:
    objs = _standard_objects()
    if contents_ref is not None:
        objs[4] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents "
            + contents_ref
            + b" /Resources << /Font << /F1 9 0 R >> >> >>"
        )
        objs[3] = stream(contents)
    else:
        objs[5] = stream(contents)
    return build(objs, 1)


# --- Rule A: files refused on open -----------------------------------------


def _case_v_gen():
    return annot_pdf(b"/V 11 1 R"), ref_detail(6, 0, 11, 1), "annot"


def _case_as_gen():
    return annot_pdf(b"/V /Off /AS 11 1 R"), ref_detail(6, 0, 11, 1), "annot"


def _case_parent_gen():
    extra = {
        6: b"<< /Type /Annot /Subtype /Square /Rect [10 10 210 50] "
        + _AP
        + b" /AS /Off /Parent 9 1 R >>",
        9: b"<< /V /On >>",
    }
    return annot_pdf(b"", extra), ref_detail(6, 0, 9, 1), "annot"


def _case_widget_field_v_gen():
    # A widget whose field entry holds /V 11 1 R (field and widget merged in object 6).
    return annot_pdf(b"/FT /Btn /V 11 1 R"), ref_detail(6, 0, 11, 1), "widgets"


def _case_matrix_gen():
    return annot_pdf(b"/V /Off", ap7_extra=b" /Matrix 13 1 R"), ref_detail(7, 0, 13, 1), "paths"


def _case_contents_gen():
    content = b"BT /F1 20 Tf (Hi) Tj ET"
    return content_pdf(content, contents_ref=b"3 1 R"), ref_detail(4, 0, 3, 1), "contents"


def _case_contents_array_gen():
    content = b"BT /F1 20 Tf (Hi) Tj ET"
    return content_pdf(content, contents_ref=b"[3 1 R]"), ref_detail(4, 0, 3, 1), "contents"


def _case_long_generation():
    gen_tok = b"0" * 255 + b"01"
    data = annot_pdf(b"/V 11 " + gen_tok + b" R")
    return data, long_detail(6, 0, len(gen_tok)), "paths"


def _case_long_bbox():
    num = b"0" * 255 + b"200"
    ap7 = stream(b"0 0 100 20 re f", _R_FORM + b" /BBox [0 0 " + num + b" 20]")
    return annot_pdf(b"/V /Off", {7: ap7}), long_detail(7, 0, len(num)), "paths"


def _case_rect_zeros_210():
    num = b"0" * 254 + b"210"
    extra = {
        6: b"<< /Type /Annot /Subtype /Square /Rect [10 10 " + num + b" 50] " + _AP + b" /V /Off >>"
    }
    return annot_pdf(b"", extra), long_detail(6, 0, len(num)), "annot"


def _case_rect_float_210_5():
    num = b"0" * 252 + b"210.5"
    extra = {
        6: b"<< /Type /Annot /Subtype /Square /Rect [10 10 " + num + b" 50] " + _AP + b" /V /Off >>"
    }
    return annot_pdf(b"", extra), long_detail(6, 0, len(num)), "annot"


def _case_rect_plus_210():
    num = b"+" + b"0" * 253 + b"210"
    extra = {
        6: b"<< /Type /Annot /Subtype /Square /Rect [10 10 " + num + b" 50] " + _AP + b" /V /Off >>"
    }
    return annot_pdf(b"", extra), long_detail(6, 0, len(num)), "annot"


def _case_long_obj_num_ref():
    num = b"0" * 255 + b"11"
    return annot_pdf(b"/V " + num + b" 0 R"), long_detail(6, 0, len(num)), "annot"


def _case_compressed_wrong_gen():
    annot = (
        b"<< /Type /Annot /Subtype /Square /Rect [10 10 210 50] "
        + _AP.replace(b"7 0 R", b"14 0 R").replace(b"8 0 R", b"15 0 R")
        + b" /V 12 1 R >>"
    )
    compressed = [(6, annot)]
    indices = {num: i for i, (num, _) in enumerate(compressed)}
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
            b" /Resources << >> /Contents 5 0 R >>",
            5: stream(b""),
            12: b"/On",
            14: stream(b"0 0 100 20 re f", _R_FORM + _F_BBOX),
            15: stream(b"0 0 100 20 re f", _R_FORM + _G_BBOX),
        },
        compressed,
        indices,
        1,
    )
    return data, ref_detail(6, 0, 12, 1), "paths"


def _case_compressed_long_number():
    num = b"0" * 254 + b"210"
    assert len(num) == 257 and len(num) > 256
    annot = (
        b"<< /Type /Annot /Subtype /Square /Rect [10 10 "
        + num
        + b" 50] "
        + _AP.replace(b"7 0 R", b"14 0 R").replace(b"8 0 R", b"15 0 R")
        + b" /V /Off >>"
    )
    compressed = [(6, annot)]
    indices = {num: i for i, (num, _) in enumerate(compressed)}
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
            b" /Resources << >> /Contents 5 0 R >>",
            5: stream(b""),
            14: stream(b"0 0 100 20 re f", _R_FORM + _F_BBOX),
            15: stream(b"0 0 100 20 re f", _R_FORM + _G_BBOX),
        },
        compressed,
        indices,
        1,
    )
    return data, long_detail(6, 0, len(num)), "paths"


_CASES = {
    "v-gen": _case_v_gen,
    "as-gen": _case_as_gen,
    "parent-gen": _case_parent_gen,
    "field-v-gen": _case_widget_field_v_gen,
    "matrix-gen": _case_matrix_gen,
    "contents-gen": _case_contents_gen,
    "contents-array-gen": _case_contents_array_gen,
    "long-generation": _case_long_generation,
    "long-bbox": _case_long_bbox,
    "rect-254-210": _case_rect_zeros_210,
    "rect-252-210.5": _case_rect_float_210_5,
    "rect-plus-253": _case_rect_plus_210,
    "long-objnum-ref": _case_long_obj_num_ref,
    "objstm-wrong-gen": _case_compressed_wrong_gen,
    "objstm-long-num": _case_compressed_long_number,
}


@pytest.mark.parametrize("case", sorted(_CASES), ids=sorted(_CASES))
def test_rule_a_document_qpdf_values_unknown(case):
    data, detail, extra_kind = _CASES[case]()
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as document:
        assert document.warnings[0] == detail
        assert document.pages[0].ref.object_number == expected
        assert pdfacts.paths(document, 0) == expected
        # PDFium's own visible box is still given as usual.
        assert not isinstance(document.pages[0].geometry.visible_box, Unknown)
        assert pdfacts.inspect(document).objects == expected
        if extra_kind == "annot":
            assert pdfacts.annotations(document, 0) == expected
        elif extra_kind == "widgets":
            assert pdfacts.widgets(document, 0) == expected
        elif extra_kind == "contents":
            assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected
            assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected
            v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
            assert "".join(g.text for g in v1) == "Hi"


# --- Rule A: files NOT refused ---------------------------------------------


@pytest.mark.parametrize(
    "case",
    [
        "rect-253-210",
        "string-300-digits",
        "hex-600-zeros",
        "ref-in-string",
        "ref-in-comment",
        "stream-data",
        "free-ref-gen1",
        "free-ref-gen0",
        "normal-ref",
    ],
)
def test_rule_a_not_triggered_on_bounded_or_skipped_tokens(case):
    num210 = b"0" * 253 + b"210"
    assert len(num210) == 256  # at PDFium's object limit, not past it

    if case == "rect-253-210":
        extra = {
            6: b"<< /Type /Annot /Subtype /Square /Rect [10 10 "
            + num210
            + b" 50] "
            + _AP
            + b" /V /Off >>"
        }
        data = annot_pdf(b"", extra)
        with pdfacts.open(data) as document:
            assert not isinstance(document.pages[0].ref.object_number, Unknown)
            ann = pdfacts.annotations(document, 0)
            assert isinstance(ann, tuple) and len(ann) == 1
            assert ann[0].rect.x1 == pytest.approx(210.0)
        return

    if case == "stream-data":
        # Stream data holds a fake reference and a 300-byte digit run; never object syntax.
        extra = {
            30: stream(b"11 1 R " + b"0" * 300),
        }
        objs = _standard_objects()
        objs[1] = b"<< /Type /Catalog /Pages 2 0 R /Metadata 30 0 R >>"
        objs.update(extra)
        data = build(objs, 1)
    else:
        annot_tail = {
            "string-300-digits": b"/Note (" + b"3" * 300 + b") /V /Off",
            "hex-600-zeros": b"/Note <" + b"0" * 600 + b"> /V /Off",
            "ref-in-string": b"/Note (11 1 R) /V /Off",
            "ref-in-comment": b"/V /Off % 11 1 R and " + b"0" * 300 + bytes([10]),
            "free-ref-gen1": b"/A 10 1 R /V /Off",
            "free-ref-gen0": b"/NM 10 0 R /V /Off",
            "normal-ref": b"/V 11 0 R",
        }[case]
        data = annot_pdf(annot_tail)

    with pdfacts.open(data) as document:
        assert not isinstance(document.pages[0].ref.object_number, Unknown)
        assert pdfacts.paths(document, 0) != Unknown(DISAGREE, "")
        found = pdfacts.paths(document, 0)
        assert isinstance(found, tuple), found
        if case in ("free-ref-gen1", "free-ref-gen0"):
            # Object 10 is free in this builder's xref; both engines read it as
            # null and select /Off:
            # x from 10 to 10 + 100 * (200/200) = 110 from construction.
            xs = [pt.x for p in found for s in p.subpaths for sg in s.segments for pt in sg.points]
            assert max(xs) == pytest.approx(110.0)
        if case == "normal-ref":
            xs = [pt.x for p in found for s in p.subpaths for sg in s.segments for pt in sg.points]
            assert max(xs) == pytest.approx(210.0)


# --- Rule B: numbers of more than 255 bytes in content streams ----------------

_LONG_CONTENT_DETAIL = (
    "the content writes a number of more than 255 bytes, of which PDFium reads 255"
)


def test_rule_b_long_number_in_page_content_makes_v2_v3_unknown():
    num = b"0" * 253 + b"100"  # 256 bytes; PDFium keeps 255 in a content stream
    assert len(num) == 256
    content = b"BT /F1 20 Tf " + num + b" 100 Td (Hi) Tj ET"
    expected = Unknown(UNREADABLE, _LONG_CONTENT_DETAIL)
    with pdfacts.open(content_pdf(content)) as document:
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected
        v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
        assert "".join(g.text for g in v1) == "Hi"


def test_rule_b_long_number_in_drawn_form_makes_v2_v3_unknown():
    num = b"0" * 253 + b"100"
    form = stream(
        num + b" 100 Td (Hi) Tj",
        _R_FORM + _F_BBOX,
    )
    objs = _standard_objects()
    objs[5] = stream(b"q BT /F1 20 Tf /Fm Do ET Q")
    objs[20] = form
    objs[4] = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents 5 0 R"
        b" /Resources << /Font << /F1 9 0 R >> /XObject << /Fm 20 0 R >> >> >>"
    )
    expected = Unknown(UNREADABLE, _LONG_CONTENT_DETAIL)
    with pdfacts.open(build(objs, 1)) as document:
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected
        v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
        assert "Hi" in "".join(g.text for g in v1)


@pytest.mark.parametrize("case", ["at-limit-255", "long-shown-string"])
def test_rule_b_controls_known(case):
    if case == "at-limit-255":
        num = b"0" * 252 + b"100"
        assert len(num) == 255  # PDFium's content limit, not past it
        content = b"BT /F1 20 Tf " + num + b" 100 Td (Hi) Tj ET"
    else:
        content = b"BT /F1 20 Tf (" + b"3" * 300 + b") Tj ET"
    with pdfacts.open(content_pdf(content)) as document:
        v2 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2)
        assert isinstance(v2, tuple) and len(v2) >= 1, v2
        if case == "at-limit-255":
            assert v2[0].origin.x == pytest.approx(100.0)


def test_an_object_stream_is_decoded_once_for_both_open_checks(monkeypatch):
    """The object-stream check and rule A share one decoding of each object stream."""
    import pikepdf

    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >> /UserUnit 9 0 R >>"
    )
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: page,
        },
        [(9, b"2"), (10, b"/On")],
        {9: 0, 10: 1},
        1,
    )
    reads: list[tuple[int, int]] = []
    original = pikepdf.Object.read_bytes

    def counted(self):
        # The builder puts the one object stream at object number 7, generation 0.
        if self.objgen == (7, 0):
            reads.append(self.objgen)
        return original(self)

    monkeypatch.setattr(pikepdf.Object, "read_bytes", counted)
    with pdfacts.open(data) as document:
        assert document.pages[0].ref.object_number == 4
        assert document.pages[0].geometry.user_unit == 2.0
    assert len(reads) == 1, f"object stream decoded {len(reads)} times, expected 1"


def test_rule_a_decrypt_refuses_and_recover_writes_qpdf_reading():
    # Object 6 is the annotation holding /A [11 1 R]; object 11 is held at generation 0.
    data = annot_pdf(b"/A [11 1 R]")
    detail = ref_detail(6, 0, 11, 1, 0)
    with pytest.raises(pdfacts.DecryptionFailedError) as raised:
        pdfacts.decrypt(data)
    assert raised.value.detail == f"every value from QPDF is unknown: {detail}"

    recovered = pdfacts.recover(data)
    assert recovered.warnings == ()
    assert recovered.page_count == 1
    with pdfacts.open(recovered.data) as document:
        assert document.pages[0].ref.object_number == 3
        assert document.warnings == ()
