"""Rule A (object numbers and references on open) and Rule B (long content numbers) of #220.

Every file is built from the numbers and tokens the construction writes; expected
`Unknown` details are formatted from those same construction parameters, never
read back from pdfacts.
"""

from __future__ import annotations

import gc
import linecache
import re
import struct
import weakref

import pytest

import pdfacts
from pdfacts import Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from synthetic.builder import append_update, build, build_with_object_stream, stream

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
    return data, raw_long_detail(len(gen_tok)), "paths"


def _case_long_bbox():
    num = b"0" * 255 + b"200"
    ap7 = stream(b"0 0 100 20 re f", _R_FORM + b" /BBox [0 0 " + num + b" 20]")
    return annot_pdf(b"/V /Off", {7: ap7}), raw_long_detail(len(num)), "paths"


def _case_rect_zeros_210():
    num = b"0" * 254 + b"210"
    extra = {
        6: b"<< /Type /Annot /Subtype /Square /Rect [10 10 " + num + b" 50] " + _AP + b" /V /Off >>"
    }
    return annot_pdf(b"", extra), raw_long_detail(len(num)), "annot"


def _case_rect_float_210_5():
    num = b"0" * 252 + b"210.5"
    extra = {
        6: b"<< /Type /Annot /Subtype /Square /Rect [10 10 " + num + b" 50] " + _AP + b" /V /Off >>"
    }
    return annot_pdf(b"", extra), raw_long_detail(len(num)), "annot"


def _case_rect_plus_210():
    num = b"+" + b"0" * 253 + b"210"
    extra = {
        6: b"<< /Type /Annot /Subtype /Square /Rect [10 10 " + num + b" 50] " + _AP + b" /V /Off >>"
    }
    return annot_pdf(b"", extra), raw_long_detail(len(num)), "annot"


def _case_long_obj_num_ref():
    num = b"0" * 255 + b"11"
    return annot_pdf(b"/V " + num + b" 0 R"), raw_long_detail(len(num)), "annot"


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
    return data, raw_long_detail(len(num)), "paths"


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
            30: stream(b"11 1 R 123"),
        }
        objs = _standard_objects()
        objs[1] = b"<< /Type /Catalog /Pages 2 0 R /Metadata 30 0 R >>"
        objs.update(extra)
        data = build(objs, 1)
    else:
        annot_tail = {
            "ref-in-string": b"/Note (11 1 R) /V /Off",
            "ref-in-comment": b"/V /Off % 11 1 R and 12 0 R\n",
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
        # 300 digits inside a shown string in raw content bytes: the linear raw
        # number-run scan refuses the document on first rule A use (round 9
        # over-refusal, comments/strings/stream data included).
        content = b"BT /F1 20 Tf (" + b"3" * 300 + b") Tj ET"
        expected_a = Unknown(DISAGREE, raw_long_detail(300))
        with pdfacts.open(content_pdf(content)) as document:
            assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected_a
            assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected_a
        return
    with pdfacts.open(content_pdf(content)) as document:
        v2 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2)
        assert isinstance(v2, tuple) and len(v2) >= 1, v2
        assert v2[0].origin.x == pytest.approx(100.0)


def test_each_object_stream_is_decoded_at_most_once_per_open_check(monkeypatch):
    """Each ObjStm is decoded at most once per open check, never per object (round 2)."""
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
    # Header check and rule A scan each process one ObjStm at a time and release its
    # body before the next; an ObjStm is never decoded once per contained object.
    assert 1 <= len(reads) <= 2, f"object stream decoded {len(reads)} times, expected <= 2"


def test_rule_a_decrypt_refuses_and_recover_writes_qpdf_reading():
    # Object 6 is the annotation holding /A [11 1 R]; object 11 is held at generation 0.
    data = annot_pdf(b"/A [11 1 R]")
    detail = ref_detail(6, 0, 11, 1, 0)
    with pytest.raises(pdfacts.DecryptionFailedError) as raised:
        pdfacts.decrypt(data)
    assert raised.value.detail == f"every value from QPDF is unknown: {detail}"

    recovered = pdfacts.recover(data)
    assert recovered.warnings == ()
    # Construction has one page with MediaBox [0 0 600 600]; recovery may renumber
    # objects (conventions), so the page's object number is only required known.
    assert recovered.page_count == 1
    with pdfacts.open(recovered.data) as document:
        assert type(document.pages[0].ref.object_number) is int
        assert document.warnings == ()
        assert len(document.pages) == 1
        box = document.pages[0].geometry.visible_box
        assert (box.x0, box.y0, box.x1, box.y1) == (0.0, 0.0, 600.0, 600.0)
        assert type(document.trailer_size) is int


def multi_objstm_pdf(n_streams: int, per_stream: int, bad_last_token: bytes | None = None):
    """Build `n_streams` uncompressed ObjStm streams, each with `per_stream` compressed
    objects. First compressed object (object 20000) is `2` for page /UserUnit.
    Returns (pdf_bytes, first_number_of_last_stream).
    """
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /UserUnit 20000 0 R >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: page,
    }
    first_last = 20000 + (n_streams - 1) * per_stream
    for s in range(n_streams):
        nums = [20000 + s * per_stream + j for j in range(per_stream)]
        bodies = []
        for num in nums:
            if num == 20000:
                bodies.append(b"2")
            elif num == first_last and bad_last_token is not None:
                bodies.append(b"[ " + bad_last_token + b" ]")
            else:
                bodies.append(b"[ 1 2 ]")
        offsets = []
        body = b""
        for b in bodies:
            offsets.append(len(body))
            body += b + b" "
        head = b"".join(b"%d %d " % (num, off) for num, off in zip(nums, offsets, strict=True))
        stm_data = head + body
        stm_num = 100 + s
        objects[stm_num] = (
            b"<< /Type /ObjStm /N %d /First %d /Length %d >>\nstream\n"
            % (len(bodies), len(head), len(stm_data))
            + stm_data
            + b"\nendstream"
        )
    # Map (num) -> (stm_num, slot)
    obj_stm_pos = {}
    for s in range(n_streams):
        stm_num = 100 + s
        for j in range(per_stream):
            obj_stm_pos[20000 + s * per_stream + j] = (stm_num, j)
    xref_num = 9  # object number 9 is free in uncompressed objects above (not used!)
    assert 9 not in objects
    header = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
    out = bytearray(header)
    where: dict[int, int] = {}
    for num in sorted(objects):
        where[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, objects[num])
    where[xref_num] = len(out)
    size = max(max(objects), max(obj_stm_pos)) + 1
    rows = []
    for num in range(size):
        if num in where:
            rows.append(struct.pack(">BIH", 1, where[num], 0))
        elif num == xref_num:
            rows.append(struct.pack(">BIH", 1, where[xref_num], 0))
        elif num in obj_stm_pos:
            stm_n, slot = obj_stm_pos[num]
            rows.append(struct.pack(">BIH", 2, stm_n, slot))
        else:
            rows.append(struct.pack(">BIH", 0, 0, 65535 if num == 0 else 0))
    table = b"".join(rows)
    at = len(out)
    where[xref_num] = at
    # Rebuild rows with xref offset (only xref row differs)
    rows[xref_num] = struct.pack(">BIH", 1, at, 0)
    table = b"".join(rows)
    out += b"9 0 obj\n<< /Type /XRef /Size %d /W [1 4 2] /Root 1 0 R /Length %d >>\nstream\n" % (
        size,
        len(table),
    )
    out += table + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % at
    return bytes(out), first_last


# --- Review 149 round 2: all repros red-first from construction -----------------


@pytest.mark.parametrize("prefix", [0, 36, 500], ids=["prefix-0", "prefix-36", "prefix-500"])
def test_220r2_rule_a_not_defeated_by_leading_bytes_or_misattributed(prefix):
    # Construction: annotation is object 6; `/V 11 1 R` is written inside object 6.
    data = annot_pdf(b"/V 11 1 R")
    detail = ref_detail(6, 0, 11, 1, 0)
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(b" " * prefix + data) as document:
        assert document.warnings[0] == detail
        assert document.pages[0].ref.object_number == expected
        assert pdfacts.paths(document, 0) == expected
        assert pdfacts.inspect(document).objects == expected


@pytest.mark.parametrize("prefix", [0, 36, 500], ids=["p0", "p36", "p500"])
def test_220r2_rule_a_attributes_ref_to_object_whose_header_holds_it(prefix):
    # Object 20 writes the reference; objects 6, 7 are clean. Attribution must be 20.
    data = annot_pdf(b"", extra={20: b"<< /A 11 1 R >>"})
    detail = ref_detail(20, 0, 11, 1, 0)
    with pdfacts.open(b" " * prefix + data) as document:
        assert document.warnings[0] == detail
        assert document.pages[0].ref.object_number == Unknown(DISAGREE, detail)


@pytest.mark.parametrize("spelling", [b"3 +1 R", b"+3 1 R", b"+3 +1 R", b"03 01 R"])
@pytest.mark.parametrize("prefix", [0, 36], ids=["p0", "p36"])
def test_220r2_rule_a_integer_spelling_signs_zeros_leading_bytes(spelling, prefix):
    # Construction: page 4 writes /Contents <spelling>; object 3 is written as 3 0 obj.
    content = b"BT /F1 20 Tf (Hi) Tj ET"
    data = b" " * prefix + content_pdf(content, spelling)
    detail = ref_detail(4, 0, 3, 1, 0)
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as document:
        assert document.warnings[0] == detail
        assert document.pages[0].ref.object_number == expected
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected
        v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
        assert isinstance(v1, tuple) and len(v1) == len(b"Hi")


@pytest.mark.parametrize(
    "ref",
    [b"3 1 R", b"3 +1 R"],
    ids=["plain-gen", "plus-gen"],
)
def test_220r2_rule_a_lead_gap_v1_keeps_hi_v2_v3_unknown(ref):
    # Lead's (a) repro verbatim: content_pdf(b"BT /F1 20 Tf (Hi) Tj ET", ref) with 36 spaces.
    prefix = 36 if ref == b"3 1 R" else 0
    data = b" " * prefix + content_pdf(b"BT /F1 20 Tf (Hi) Tj ET", ref)
    detail = ref_detail(4, 0, 3, 1, 0)
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as document:
        assert document.warnings == (detail,)
        v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
        assert isinstance(v1, tuple) and len(v1) == len(b"Hi")
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected


def test_220r2_rule_b_long_number_inside_tj_array_unreadable_v2_v3():
    # Reviewer repro 3 verbatim construction: 253 zeros + '100' is 256 bytes > 255.
    n = b"0" * 253 + b"100"
    assert len(n) == 256
    content = b"BT /F1 20 Tf 100 100 Td [(A) " + n + b" (B)] TJ ET"
    expected_b = Unknown(
        UNREADABLE, "the content writes a number of more than 255 bytes, of which PDFium reads 255"
    )
    with pdfacts.open(content_pdf(content)) as document:
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected_b
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected_b
        v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
        assert isinstance(v1, tuple) and len(v1) == len(b"AB")


@pytest.mark.parametrize("kind", ["limit-255-in-tj", "long-string-in-tj"])
def test_220r2_rule_b_tj_controls_known(kind):
    if kind == "limit-255-in-tj":
        tok = b"0" * 252 + b"100"
        assert len(tok) == 255  # PDFium's content limit, at limit not past it
        content = b"BT /F1 20 Tf 100 100 Td [(A) " + tok + b" (B)] TJ ET"
    else:
        content = b"BT /F1 20 Tf 100 100 Td [(A) (" + b"3" * 300 + b") (B)] TJ ET"
        expected_a = Unknown(DISAGREE, raw_long_detail(300))
        with pdfacts.open(content_pdf(content)) as document:
            for rules in (pdfacts.TextRules.V2, pdfacts.TextRules.V3):
                assert pdfacts.glyphs(document, 0, rules=rules) == expected_a
        return
    with pdfacts.open(content_pdf(content)) as document:
        for rules in (pdfacts.TextRules.V2, pdfacts.TextRules.V3):
            g = pdfacts.glyphs(document, 0, rules=rules)
            assert isinstance(g, tuple) and len(g) >= 2, (kind, g)


def test_220r2_objstm_bodies_do_not_accumulate_across_streams_or_opens(monkeypatch):
    n_streams = 12
    data, _ = multi_objstm_pdf(n_streams, 6)
    orig_parts = qpdf_backend._object_stream_parts
    live = 0
    peak = 0

    def dec():
        nonlocal live
        live -= 1

    class PartsBox(list):
        pass

    def spy_parts(pdf, number, **kwargs):
        nonlocal live, peak
        parts = orig_parts(pdf, number, **kwargs)
        if parts is None:
            return None
        box = PartsBox(parts)
        live += 1
        if live > peak:
            peak = live
        weakref.finalize(box, dec)
        return box

    monkeypatch.setattr(qpdf_backend, "_object_stream_parts", spy_parts)
    for _ in range(3):
        with pdfacts.open(data) as document:
            assert len(document.pages) == 1
            assert document.pages[0].geometry.user_unit == 2.0  # construction: object 20000 is b"2"
        gc.collect()
        assert live == 0, f"{live} decoded ObjStm bodies still retained after close()"
    assert peak <= 2, f"{peak} decoded ObjStm bodies live simultaneously (expected <= 2)"


def test_220r2_objstm_scan_still_finds_ref_or_long_num_in_last_stream():
    # Long number (256 zeros + '7' = 257 bytes) in a compressed object in the LAST ObjStm.
    tok = b"0" * 256 + b"7"
    assert len(tok) == 257
    data, first_last = multi_objstm_pdf(4, 5, bad_last_token=tok)
    detail = raw_long_detail(len(tok))
    with pdfacts.open(data) as document:
        assert document.warnings[0] == detail
        assert document.pages[0].ref.object_number == Unknown(DISAGREE, detail)


def test_220r2_recover_refuses_when_long_number_survives_rewrite():
    num = b"0" * 252 + b"210.5"
    assert len(num) == 257
    data = _case_rect_float_210_5()[0]
    with pytest.raises(pdfacts.RecoveryFailedError) as raised:
        pdfacts.recover(data)
    detail = raised.value.detail
    assert "the recovered file gives warnings:" in detail
    # Byte length and limit from construction; rewritten object number may be renumbered by QPDF.
    pattern = (
        rf"the file holds a run of {len(num)} number characters, "
        "more than 256, which PDFium may read cut short"
    )
    assert re.search(pattern, detail), detail


def test_220r2_empty_edit_session_refuses_same_way():
    num = b"0" * 252 + b"210.5"
    assert len(num) == 257
    data = _case_rect_float_210_5()[0]
    session = pdfacts.EditSession(data)
    with pytest.raises(pdfacts.RecoveryFailedError) as raised:
        session.apply()
    pattern = (
        rf"the file holds a run of {len(num)} number characters, "
        "more than 256, which PDFium may read cut short"
    )
    assert re.search(pattern, raised.value.detail), raised.value.detail


# --- Review round 3: spans from the latest cross-reference, and rule B in BI headers


def uncertain_detail(obj_num: int, obj_gen: int, cause: str) -> str:
    return f"object {obj_num} {obj_gen} cannot be checked for numbers and generations: {cause}"


def test_220r3_leading_open_paren_does_not_hide_wrong_generation_ref():
    # An unmatched '(' before %PDF- is outside every object's span; page object 4
    # still writes /Contents 3 1 R while only 3 0 exists.
    data = b"(" + content_pdf(b"BT /F1 20 Tf (Hi) Tj ET", b"3 1 R")
    detail = ref_detail(4, 0, 3, 1, 0)
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as document:
        assert document.warnings == (detail,)
        assert document.pages[0].ref.object_number == expected
        v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
        assert "".join(g.text for g in v1) == "Hi"
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected


@pytest.mark.parametrize(
    "body",
    [
        b"<< /Length 0 >>\nstream\nendstream",
        stream(b"abc\nendstream\n("),
    ],
    ids=["empty-stream-no-eol", "payload-endstream-and-open-paren"],
)
def test_220r3_stream_data_cannot_blur_object_boundaries(body):
    # Object 3's stream ends or pretends to end inside payload bytes; object 4's
    # own xref span still holds `/Contents 5 1 R` and only `5 0 obj` exists.
    hi = b"BT /F1 20 Tf (Hi) Tj ET"
    objs = _standard_objects()
    objs[5] = stream(hi)
    objs[4] = objs[4].replace(b"5 0 R", b"5 1 R")
    data = build({**objs, 3: body}, 1)
    detail = ref_detail(4, 0, 5, 1, 0)
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as document:
        assert document.warnings[0] == detail
        v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
        assert "".join(g.text for g in v1) == "Hi"
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected


def test_220r3_literal_text_with_endstream_and_ref_stays_known():
    literal = b"hi endstream 3 1 R"
    assert len(literal) == 18
    # Also a newline + endstream inside an unreferenced stream's payload and
    # inside a drawn content's string: neither is object syntax for rule A.
    data = content_pdf(b"BT /F1 20 Tf (" + literal + b") Tj ET", b"3 0 R")
    with pdfacts.open(data) as document:
        assert document.warnings == ()
        for rules in (pdfacts.TextRules.V1, pdfacts.TextRules.V2, pdfacts.TextRules.V3):
            found = pdfacts.glyphs(document, 0, rules=rules)
            assert isinstance(found, tuple), (rules, found)
            assert len(found) == len(literal)

    objs = _standard_objects()
    objs[20] = stream(b"(hi\nendstream\n3 1 R)")
    with pdfacts.open(build(objs, 1)) as document:
        assert document.warnings == ()
        assert not isinstance(document.pages[0].ref.object_number, Unknown)


def test_220r3_incremental_update_fixing_page_ref_is_not_refused():
    hi = b"BT /F1 20 Tf (Hi) Tj ET"
    objs = _standard_objects()
    objs[5] = stream(hi)
    objs[4] = objs[4].replace(b"5 0 R", b"5 1 R")
    data = append_update(build(objs, 1), {4: _standard_objects()[4]}, 1)
    with pdfacts.open(data) as document:
        assert document.warnings == ()
        for rules in (pdfacts.TextRules.V1, pdfacts.TextRules.V2, pdfacts.TextRules.V3):
            found = pdfacts.glyphs(document, 0, rules=rules)
            assert isinstance(found, tuple), (rules, found)
            assert "".join(g.text for g in found) == "Hi"


@pytest.mark.parametrize("pre", [b"", b"("], ids=["plain", "leading-open-paren"])
def test_220r3_form_resources_wrong_generation_refused(pre):
    from test_form_limit import form, page_file

    font = b" /Font << /F1 9 0 R >>"
    res = b"<< /XObject << /F 6 0 R /G 13 0 R >>" + font + b" >>"
    objects = {
        6: form(b"/G Do", b"10 1 R"),
        9: _standard_objects()[9],
        10: b"<< /XObject << /G 12 0 R >>" + font + b" >>",
    }
    for num, char in ((12, b"A"), (13, b"B")):
        objects[num] = form(b"BT /F1 12 Tf 10 10 Td (" + char + b") Tj ET", b"<<" + font + b" >>")
    data = pre + page_file(b"/F Do", res, objects)
    detail = ref_detail(6, 0, 10, 1, 0)
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as document:
        assert detail in document.warnings
        v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
        assert isinstance(v1, tuple) and [g.text for g in v1] == ["A"]
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected
        assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected


def test_220r3_rule_b_long_number_in_inline_image_header_containers():
    num = b"0" * 255 + b"1"  # 256 bytes > PDFium's 255-byte content limit
    assert len(num) == 256
    hi = b"BT /F1 20 Tf (Hi) Tj ET"
    expected = Unknown(UNREADABLE, _LONG_CONTENT_DETAIL)
    for header in (
        b"/W 1 /H 1 /CS /G /BPC 8 /D [0 " + num + b"]",
        b"/W 1 /H 1 /CS /G /BPC 8 /DP << /K " + num + b" >>",
    ):
        data = content_pdf(b"BI " + header + b" ID \x01 EI " + hi)
        with pdfacts.open(data) as document:
            assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2) == expected
            assert pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3) == expected
            v1 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)
            assert "".join(g.text for g in v1) == "Hi"


def test_220r3_rule_b_inline_image_binary_data_not_scanned_as_operands():
    # 256 ASCII zeros inside the image's binary data is data, not a number operand.
    hi = b"BT /F1 20 Tf (Hi) Tj ET"
    content = b"BI /W 1 /H 1 /CS /G /BPC 8 ID " + b"0" * 256 + b" EI " + hi
    with pdfacts.open(content_pdf(content)) as document:
        v2 = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2)
        assert isinstance(v2, tuple), v2


@pytest.mark.parametrize(
    "body",
    [b"<< /A (never closed", b"<< /A [1 2 >>"],
    ids=["unclosed-string", "unclosed-array"],
)
def test_220r12_string_or_array_damage_in_unreferenced_object_not_refused(body):
    # Round 12: unclosed string and unclosed array in an unreferenced object
    # outside the trailer, catalog and page tree do not trigger rule A.
    o = _standard_objects()
    expected_size = max([*o, 20]) + 1
    data = build({**o, 20: body}, 1)
    with pdfacts.open(data) as document:
        assert document.trailer_size == expected_size
        assert document.pages[0].ref.object_number == 4


def test_220r3_header_mismatch_span_is_refused():
    data = build({**_standard_objects(), 20: b"<< /A 1 >>"}, 1)
    # Point object 20's cross-reference entry at object 1's `1 0 obj` header:
    # `20 0 obj` is required there, `1 0 obj` is written.
    start20 = data.index(b"\n20 0 obj\n") + 1
    start1 = data.index(b"\n1 0 obj\n") + 1
    needle = b"%010d 00000 n " % start20
    assert needle in data
    data = data.replace(needle, b"%010d 00000 n " % start1)
    detail = uncertain_detail(20, 0, "no matching n g obj header at its cross-reference offset")
    with pdfacts.open(data) as document:
        assert document.warnings[0] == detail
        assert document.pages[0].ref.object_number == Unknown(DISAGREE, detail)


def test_220r12_span_ending_before_endobj_in_unreferenced_object_not_refused():
    # Blank out unreferenced object 20's `endobj` keyword without moving any byte
    # or xref offset: outside the tree, rule A does not refuse on this alone.
    o = _standard_objects()
    expected_size = max([*o, 20]) + 1
    data = build({**o, 20: b"<< /A 1 >>"}, 1)
    marker = b"<< /A 1 >>\nendobj"
    assert marker in data
    data = data.replace(marker, b"<< /A 1 >>\n      ")
    with pdfacts.open(data) as document:
        assert document.trailer_size == expected_size
        assert document.pages[0].ref.object_number == 4


def test_220r3_empty_hex_strings_do_not_unbalance_dict_depth():
    data = build({**_standard_objects(), 20: b"<< /A <> /B <3a> /C << /D <> >> >>"}, 1)
    with pdfacts.open(data) as document:
        assert document.warnings == ()
        assert type(document.pages[0].ref.object_number) is int


@pytest.mark.parametrize(
    "stream_body",
    [
        b"<< /Length 3 >>\nstream\nxyzendstream",
        b"<< /Length 3 /Ref 1 +0 R >>\nstream\nxyzendstream",
    ],
)
def test_220r3_rule_a_work_grows_linearly_for_short_streams(monkeypatch, stream_body):
    # Streams of the form `<< /Length 3 >>\nstream\nxyzendstream`: `endstream` is
    # not preceded by an EOL, so a scanner that searches past `stream` for EOL +
    # `endstream` scans to EOF per object. Rule A must stay inside each span and
    # stop at `stream`.
    # Count the fast check too, even if a span needs no tokenization.
    real_check = qpdf_backend._check_syntax_span
    real_syntax_tokens = getattr(qpdf_backend, "_syntax_tokens", None)
    real_span_tokens = getattr(qpdf_backend, "_span_tokens", None)
    real_eol_endstream = getattr(qpdf_backend, "_SY_ENDSTREAM_EOL_RE", None)

    def examined(n_streams: int) -> int:
        windows: list[int] = []

        def counted_check(data, start, end, *args, **kwargs):
            windows.append(end - start)
            return real_check(data, start, end, *args, **kwargs)

        def counted_syntax_tokens(data, start, end):
            windows.append(end - start)
            yield from real_syntax_tokens(data, start, end)

        def counted_span_tokens(data, start, end):
            windows.append(end - start)
            yield from real_span_tokens(data, start, end)

        class EolEndstreamSpy:
            def search(self, string, pos=0, endpos=None):
                stop = len(string) if endpos is None else endpos
                windows.append(stop - pos)
                if endpos is None:
                    return real_eol_endstream.search(string, pos)
                return real_eol_endstream.search(string, pos, endpos)

        monkeypatch.setattr(qpdf_backend, "_check_syntax_span", counted_check)
        monkeypatch.setattr(qpdf_backend, "_syntax_tokens", counted_syntax_tokens, raising=False)
        monkeypatch.setattr(qpdf_backend, "_span_tokens", counted_span_tokens, raising=False)
        if real_eol_endstream is not None:
            monkeypatch.setattr(
                qpdf_backend, "_SY_ENDSTREAM_EOL_RE", EolEndstreamSpy(), raising=False
            )
        objs = _standard_objects()
        for i in range(n_streams):
            objs[30 + i] = stream_body
        with pdfacts.open(build(objs, 1)) as document:
            after_open = sum(windows)
            assert after_open == 0, f"rule A scanned {after_open} bytes during open()"
            _ = document.warnings  # first need of rule A's verdict
            after_first = sum(windows)
            _ = document.warnings  # cached: must examine nothing more
            assert sum(windows) == after_first
        monkeypatch.undo()
        assert after_first > 0
        return after_first

    w10 = examined(10)
    w20 = examined(20)
    w40 = examined(40)
    assert w10 > 0
    # Disjoint per-object spans give sum ~ N * object_size, so w40 / w10 <= 4
    # (and slightly less when fixed file parts are added). Quadratic gives ~16.
    assert w40 <= 4.5 * w10, (w10, w20, w40)
    assert w20 <= 2.3 * w10, (w10, w20, w40)


# --- Review round 4: lazy cached rule A and offset-0 in-use entries ----------


def test_220r4_rule_a_is_lazy_and_cached_whatever_order_facts_are_read(monkeypatch):
    hi = b"BT /F1 20 Tf (Hi) Tj ET"
    data = content_pdf(hi, b"3 1 R")
    detail = ref_detail(4, 0, 3, 1, 0)
    expected = Unknown(DISAGREE, detail)

    real_scan = qpdf_backend._tokens_read_otherwise
    scans: list[int] = []
    monkeypatch.setattr(
        qpdf_backend,
        "_tokens_read_otherwise",
        lambda *a, **kw: (scans.append(1), real_scan(*a, **kw))[1],
    )

    orders = [
        ("v1", "v2", "warnings", "page", "v2"),
        ("v2", "v1", "warnings", "page", "v2"),
        ("warnings", "page", "v1", "v2"),
        ("page", "v2", "warnings", "v1"),
    ]

    def run_step(d, step):
        if step == "v1":
            return pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V1)
        if step == "v2":
            return pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V2)
        if step == "warnings":
            return d.warnings
        if step == "page":
            return d.pages[0].ref.object_number
        raise AssertionError(step)

    baselines = None
    for order in orders:
        scans.clear()
        with pdfacts.open(data) as d:
            assert scans == [], "rule A ran during open()"
            got = {}
            for step in order:
                got.setdefault(step, run_step(d, step))
            assert scans == [1], f"span scan ran {len(scans)} times for order {order}"
        assert (
            got["v1"][0].text + got["v1"][1].text == "Hi"
            or "".join(g.text for g in got["v1"]) == "Hi"
        )
        assert got["v2"] == expected
        assert got["page"] == expected
        assert got["warnings"] == (detail,)
        summary = (got["v1"], got["v2"], got["warnings"], got["page"])
        if baselines is None:
            baselines = summary
        else:
            assert summary == baselines

    # Clean file: lazy check runs at most once and never changes known values.
    scans.clear()
    with pdfacts.open(content_pdf(hi, b"3 0 R")) as d:
        assert scans == []
        v2a = pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V2)
        assert isinstance(v2a, tuple)
        w = d.warnings
        v2b = pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V2)
    assert w == () and v2a == v2b
    assert len(scans) == 1, f"clean file scanned {len(scans)} times, expected 1"


def _classic_xref_pdf(uncompressed: dict[int, bytes], xref_override: dict[int, bytes]) -> bytes:
    """A classic-xref PDF (byte-level, from construction) where `xref_override`
    replaces the `nnnnnnnnnn 00000 n \\n` row of listed object numbers."""
    size = max([*uncompressed, *xref_override, 0]) + 1
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for num in sorted(uncompressed):
        offsets[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, uncompressed[num])
    table = len(out)
    out += b"xref\n0 %d\n" % size
    out += b"0000000000 65535 f \n"
    for num in range(1, size):
        if num in xref_override:
            row = xref_override[num]
            assert len(row) == 20 and row.endswith(b"\n")
            out += row
        elif num in offsets:
            out += b"%010d 00000 n \n" % offsets[num]
        else:
            out += b"0000000000 00000 f \n"
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, table)
    return bytes(out)


def test_220r4_offset_0_entry_with_no_header_anywhere_is_exempt():
    # Object 20 is named in use by the latest xref at offset 0; the file writes
    # `120 0 obj` (number 120, not 20: `2` has no token boundary before it) and
    # no `20 0 obj` header anywhere. Page content is a plain `re`.
    content = b"0 0 5 5 re f"
    base = _standard_objects()
    base[5] = stream(content)
    base[120] = b"<< /A 1 >>"
    without_20 = dict(base)
    # Also put "20 0 obj" inside a literal string? Token boundary before 2 is '('
    # (a delimiter), which would match bytes on a token boundary — so use `120 0 obj`
    # and `x20 0 obj` (non-token-boundary bytes) as the decoys instead.
    without_20[121] = b"<< /Note (x20 0 obj) >>"
    data = _classic_xref_pdf(without_20, {20: b"0000000000 00000 n \n"})
    import re as _re

    # Confirm no token-boundary `20 0 obj` header is in the file bytes by construction:
    # we only wrote `120 0 obj` and `(x20 0 obj)`, both glued to a preceding letter/digit.
    for m in _re.finditer(rb"20 0 obj", data):
        prev = data[m.start() - 1]
        assert prev in b"1x", prev
    with pdfacts.open(data) as d:
        assert d.warnings == ()
        assert type(d.pages[0].ref.object_number) is int
        found = pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V2)
        assert isinstance(found, tuple)
        p = pdfacts.paths(d, 0)
        assert isinstance(p, tuple) and len(p) == 1


def test_220r12_offset_0_entry_with_header_elsewhere_exempt():
    # Object 20 listed at xref offset 0 while its header stands elsewhere:
    # round 12 skips type-1 entries at offset 0 entirely (both engines read null).
    content = b"BT /F1 20 Tf (Hi) Tj ET"
    objs = _standard_objects()
    objs[5] = stream(content)
    objs[120] = stream(b"% comment\n20 0 obj\n")
    expected_size = max([*objs, 20]) + 1
    data = _classic_xref_pdf(objs, {20: b"0000000000 00000 n \n"})
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected_size
        assert d.pages[0].ref.object_number == 4


# --- Review round 5: five blocking points from review task 191 ----------------


def test_220r5_header_origin_1024_refused_as_uncertain():
    import re as _re

    x = _case_contents_gen()[0]
    u = _re.sub(rb"(?m)^([0-9]{10}) 00000 n ", lambda m: b"%010d 00000 n " % (int(m[1]) + 1024), x)
    u = _re.sub(rb"startxref\n([0-9]+)", lambda m: b"startxref\n%d" % (int(m[1]) + 1024), u)
    data = (
        b" " * 1024
        + u.split(b"startxref")[0].ljust(1024)
        + u.replace(b"/Contents 3 1 R", b"/Contents 3 0 R")
    )
    detail = uncertain_detail(
        1, 0, "PDF header origin is past byte 1023 or QPDF cannot find the PDF header"
    )
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected
        v1 = pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V1)
        assert "".join(g.text for g in v1) == "Hi"
        assert pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V2) == expected
        assert pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V3) == expected
        assert detail in d.warnings


def test_220r5_lazy_publication_survives_settrace_interrupt_on_every_line():
    import sys as _sys
    from types import CodeType

    code: CodeType = pdfacts.core.document.Document._qpdf_unknown_lazy.__code__
    line_numbers = sorted({e[2] for e in code.co_lines() if e[2] is not None})
    # Must include the checked=True publication line the reviewer targeted.
    source_lines = {n: linecache.getline(code.co_filename, n) for n in line_numbers}
    checked_lines = [n for n, txt in source_lines.items() if "_rule_a_checked = True" in txt]
    assert checked_lines, source_lines

    data = _case_contents_gen()[0]
    detail = ref_detail(4, 0, 3, 1, 0)
    expected = Unknown(DISAGREE, detail)

    # First pin the reviewer's exact publication line verbatim behaviour.
    targets = sorted(set(checked_lines) | set(line_numbers))
    fired_count = 0
    for target in targets:
        d = pdfacts.open(data)

        def trace(f, event, arg, _t=target, _c=code):
            if event == "line" and f.f_code is _c and f.f_lineno == _t:
                raise KeyboardInterrupt
            return trace

        fired = False
        try:
            _sys.settrace(trace)
            try:
                _ = d.warnings
            except KeyboardInterrupt:
                fired = True
            finally:
                _sys.settrace(None)
            if fired:
                fired_count += 1
            assert d.trailer_size == expected, (target, d.trailer_size)
            assert d.warnings == (detail,), (target, fired, d.warnings)
            assert d.warnings == (detail,), (target, d.warnings)
        finally:
            d.close()
    assert fired_count > 0


def test_220r5_objstm_invalid_offsets_refused():
    from pdfacts.core.document import OBJECT_STREAMS

    o = _standard_objects()
    cases = [
        (
            build_with_object_stream(o, [(20, b"12")], {20: 0}, 1),
            b"20 0 12 ",
            b"20 9 12 ",
        ),
        (
            build_with_object_stream(o, [(20, b"12"), (21, b"34")], {20: 0, 21: 1}, 1),
            b"20 0 21 3 ",
            b"20 0 21 0 ",
        ),
        (
            build_with_object_stream(o, [(20, b"12"), (21, b"34")], {20: 0, 21: 1}, 1),
            b"20 0 21 3 ",
            b"20 3 21 0 ",
        ),
    ]
    expected = Unknown(UnknownReason.INVALID, OBJECT_STREAMS)
    for raw, old_h, new_h in cases:
        assert len(old_h) == len(new_h)
        assert raw.count(old_h) == 1
        data = raw.replace(old_h, new_h)
        with pdfacts.open(data) as d:
            assert d.trailer_size == expected, d.trailer_size
            assert OBJECT_STREAMS in d.warnings
            assert pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V2) == expected


@pytest.mark.parametrize("body", [b"[ >>", b"<< /K [ >> ]"])
def test_220r12_mismatched_delimiter_kinds_in_unreferenced_object_not_refused(body):
    o = _standard_objects()
    expected_size = max([*o, 20]) + 1
    data = build({**o, 20: body}, 1)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected_size


@pytest.mark.parametrize("case", ["leading-zeros-11", "leading-zeros-unit-long"])
def test_220r12_offset_0_with_leading_zero_header_not_refused(case):
    o = _standard_objects()
    expected_size = max([*o, 20]) + 1
    if case == "leading-zeros-11":
        raw = _classic_xref_pdf({**o, 20: b" " * 9 + b"5 1 R"}, {20: b"0000000000 00000 n \n"})
        data = raw.replace(b"20 0 obj\n" + b" " * 9, b"00000000020 0 obj\n")
        assert len(data) == len(raw)
    else:
        data = _classic_xref_pdf({**o, 20: b"1"}, {20: b"0000000000 00000 n \n"})
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected_size


# --- Review round 6: version length at origin 1023 and interrupt-safe drain ---


@pytest.mark.parametrize(
    "h",
    [b"%PDF-1.7\n", b"%PDF-01.7\n", b"%PDF-001.7\n", b"%PDF-0001.7\n"],
    ids=["v-1.7", "v-01.7", "v-001.7", "v-0001.7"],
)
def test_220r6_long_version_spellings_at_origin_1023_stay_known(h):
    o = _standard_objects()
    expected_size = max(o, default=0) + 1  # /Size written by builder is 14
    x = build(o, 1)
    data = b" " * 1023 + h + x[len(h) :]
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected_size
        assert d.warnings == ()
        assert type(d.pages[0].ref.object_number) is int


def test_220r6_interrupted_tokens_scan_never_loses_walked_warnings():
    import sys as _sys

    o = _standard_objects()
    o[4] = o[4].replace(b"/MediaBox [0 0 600 600]", b"")
    data = build(o, 1)
    expected_size = max(o, default=0) + 1
    # Expected from construction: object 4 is missing only /MediaBox, so QPDF
    # gives exactly one warning about MediaBox being undefined for object 4 0
    # (exactly one -> catches both a lost warning and doubled warnings).
    page_obj = 4

    def check_expected(w: tuple) -> None:
        assert isinstance(w, tuple) and len(w) == 1, w
        assert "MediaBox is undefined" in w[0], w
        assert f"object {page_obj} 0" in w[0], w

    with pdfacts.open(data) as d:
        check_expected(d.warnings)
        assert d.trailer_size == expected_size
        check_expected(d.warnings)

    fn = pdfacts.backends.qpdf.QpdfDocument.tokens_read_otherwise
    code = fn.__code__
    lines = sorted({e[2] for e in code.co_lines() if e[2] is not None})
    fired = 0
    for target in lines:
        with pdfacts.open(data) as d:

            def trace(f, event, arg, _t=target, _c=code):
                if event == "line" and f.f_code is _c and f.f_lineno == _t:
                    raise KeyboardInterrupt
                return trace

            did_fire = False
            try:
                _sys.settrace(trace)
                _ = d.trailer_size
            except KeyboardInterrupt:
                did_fire = True
            finally:
                _sys.settrace(None)
            if did_fire:
                fired += 1
            assert d.trailer_size == expected_size, (target, did_fire)
            check_expected(d.warnings)
    assert fired > 0, "settrace sweep never interrupted tokens_read_otherwise"


@pytest.mark.parametrize(
    ("key", "decoded_name"),
    [
        (b"/Side", "/Side"),
        (b"/can\x27t#20find#20PDF#20header", "/can't find PDF header"),
    ],
    ids=["side", "name-contains-header-phrase"],
)
def test_220r7_duplicate_key_names_do_not_fake_header_failure(key, decoded_name):
    o = _standard_objects()
    expected_size = max(o, default=0) + 1
    o[4] = o[4].replace(b"<<", b"<< " + key + b" 1 " + key + b" 2 ", 1)
    data = build(o, 1)
    assert data.startswith(b"%PDF-")
    page_obj = 4
    with pdfacts.open(data) as d:
        for _ in range(3):
            assert d.trailer_size == expected_size
            w = d.warnings
            assert isinstance(w, tuple) and len(w) == 1, w
            assert "dictionary has duplicated key" in w[0], w
            assert decoded_name in w[0] and f"object {page_obj} 0" in w[0], w


# --- Review round 8: /Root in newest trailer and unlisted cross-reference streams


def _r8_root_base_pdf() -> bytes:
    def pg(c, par):
        return (
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 600 600]"
            b" /Contents %d 0 R /Resources << >> >>" % (par, c)
        )

    def cat(n):
        return b"<< /Type /Catalog /Pages %d 0 R >>" % n

    def kids(n):
        return b"<< /Type /Pages /Kids [%d 0 R] /Count 1 >>" % n

    return build(
        {
            1: cat(2),
            10: cat(20),
            2: kids(4),
            20: kids(40),
            4: pg(7, 2),
            40: pg(8, 20),
            7: stream(b"0 0 5 5 re f"),
            8: stream(b"0 0 m 7 0 l 7 9 l 0 9 l h f"),
        },
        1,
    )


@pytest.mark.parametrize(
    ("tok", "drawn_x1", "ref_obj"),
    [
        (b"1", 5.0, 4),
        (b"10", 7.0, 40),
        (b"10".rjust(256, b"0"), 7.0, 40),
    ],
    ids=["root-1", "root-10", "root-10-padded-256"],
)
def test_220r8_root_known_rows_stay_known(tok, drawn_x1, ref_obj):
    base = _r8_root_base_pdf()
    data = base.replace(b"/Root 1 0 R", b"/Root " + tok + b" 0 R")
    with pdfacts.open(data) as d:
        assert d.trailer_size == 41  # construction: /Size is max object number 40 + 1
        assert d.pages[0].ref.object_number == ref_obj
        p = pdfacts.paths(d, 0)
        assert isinstance(p, tuple)
        assert p[0].subpaths[0].segments[1].end.x == pytest.approx(drawn_x1)
        assert d.warnings == ()


def test_220r8_root_257_byte_number_is_unknown():
    base = _r8_root_base_pdf()
    tok = b"10".rjust(257, b"0")
    assert len(tok) == 257
    data = base.replace(b"/Root 1 0 R", b"/Root " + tok + b" 0 R")
    detail = raw_long_detail(len(tok))
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected
        assert d.pages[0].ref.object_number == expected
        assert pdfacts.paths(d, 0) == expected
        assert detail in d.warnings


def test_220r8_unlisted_cross_reference_stream_root_257_byte_number_is_unknown():
    # startxref names object 30's /Type /XRef stream, while its own xref table
    # row is free so the latest cross-reference does not list 30 as in use.
    tok = b"10".rjust(257, b"0")
    data = _r9_xref_stream_pdf(tok, list_self_in_table=False)
    detail = raw_long_detail(len(tok))
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected
        assert d.pages[0].ref.object_number == expected
        assert pdfacts.paths(d, 0) == expected
        assert detail in d.warnings


# --- Review round 9: linear raw number-run scan everywhere ------------------


def raw_long_detail(nbytes: int) -> str:
    return (
        f"the file holds a run of {nbytes} number characters, "
        "more than 256, which PDFium may read cut short"
    )


def _r9_root_objects() -> dict[int, bytes]:
    def pg(c, par):
        return (
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 600 600]"
            b" /Contents %d 0 R /Resources << >> >>" % (par, c)
        )

    def cat(n):
        return b"<< /Type /Catalog /Pages %d 0 R >>" % n

    def kids(n):
        return b"<< /Type /Pages /Kids [%d 0 R] /Count 1 >>" % n

    return {
        1: cat(2),
        10: cat(20),
        2: kids(4),
        20: kids(40),
        4: pg(7, 2),
        40: pg(8, 20),
        7: stream(b"0 0 5 5 re f"),
        8: stream(b"0 0 m 7 0 l 7 9 l 0 9 l h f"),
    }


def _r9_classic_xref_pdf(
    objects: dict[int, bytes],
    root_tok: bytes,
    *,
    trailer_extra: bytes = b"",
    after_trailer: bytes = b"",
) -> bytes:
    size = max([*objects, 0]) + 1
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for num in sorted(objects):
        offsets[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, objects[num])
    table = len(out)
    out += b"xref\n0 %d\n" % size
    out += b"0000000000 65535 f \n"
    for num in range(1, size):
        if num in offsets:
            out += b"%010d 00000 n \n" % offsets[num]
        else:
            out += b"0000000000 00000 f \n"
    out += b"trailer\n<< /Size %d /Root %s 0 R" % (size, root_tok)
    out += trailer_extra + b" >>\n" + after_trailer
    out += b"startxref\n%d\n%%%%EOF\n" % table
    return bytes(out)


def _r9_xref_stream_pdf(
    root_tok: bytes,
    *,
    type_key: bytes = b"/Type /XRef",
    dict_extra: bytes = b"",
    header_num: bytes = b"30",
    list_self_in_table: bool = False,
) -> bytes:
    # Byte-level xref-stream file with `startxref` naming object 30's xref stream.
    # The xref table row for object 30 is free when `list_self_in_table` is False,
    # so the latest cross-reference does not list 30 as in use, while startxref
    # names it directly.
    import struct as _st

    objs = _r9_root_objects()
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, objs[num])
    where30 = len(out)
    size = max(max(objs), 30) + 1
    rows = []
    for n in range(size):
        if n == 30 and list_self_in_table:
            rows.append(_st.pack(">BIH", 1, where30, 0))
        elif n in offsets:
            rows.append(_st.pack(">BIH", 1, offsets[n], 0))
        else:
            rows.append(_st.pack(">BIH", 0, 0, 65535 if n == 0 else 0))
    table = b"".join(rows)
    out += (
        header_num
        + b" 0 obj\n<<"
        + type_key
        + b" /W [1 4 2] /Size %d /Length %d" % (size, len(table))
    )
    out += (
        b" /Root "
        + root_tok
        + b" 0 R"
        + dict_extra
        + b" >>\nstream\n"
        + table
        + b"\nendstream\nendobj\n"
    )
    out += b"startxref\n%d\n%%%%EOF\n" % where30
    return bytes(out)


def _r9_linearized_order_pdf(root_tok: bytes) -> bytes:
    # Newest xref table and trailer physically FIRST (right after header),
    # object bodies after them, and an OLDER xref table and trailer LAST,
    # with newest trailer's /Prev naming the older section at the end.
    objs = _r9_root_objects()
    header = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
    size = max(objs) + 1

    def section(rows_offsets: dict[int, int], prev: int | None, root_bytes: bytes) -> bytes:
        out = bytearray(b"xref\n0 %d\n" % size)
        out += b"0000000000 65535 f \n"
        for n in range(1, size):
            if n in rows_offsets:
                out += b"%010d 00000 n \n" % rows_offsets[n]
            else:
                out += b"0000000000 00000 f \n"
        prev_b = b" /Prev %010d" % prev if prev is not None else b""
        out += b"trailer\n<< /Size %d /Root %s" % (size, root_bytes) + prev_b + b" >>\n"
        return bytes(out)

    # Placeholder section of exact fixed width (all offsets are 10-digit fields).
    dummy_offsets = {n: 0 for n in objs}
    sec_a_len = len(section(dummy_offsets, 0, b"1" * len(root_tok) + b" 0 R"))
    obj_block_start = len(header) + sec_a_len
    body = bytearray()
    obj_offsets = {}
    for num in sorted(objs):
        obj_offsets[num] = obj_block_start + len(body)
        body += b"%d 0 obj\n%s\nendobj\n" % (num, objs[num])
    sec_b_start = obj_block_start + len(body)
    older_b = section(obj_offsets, None, b"1 0 R")  # older trailer at end: /Root 1 0 R
    newest_a = section(obj_offsets, sec_b_start, root_tok + b" 0 R")
    assert len(newest_a) == sec_a_len
    startxref_at_end = b"startxref\n%d\n%%%%EOF\n" % (
        len(header) + len(newest_a) + len(body) + len(older_b)
    )
    # Put final startxref AFTER newest section too? Classic layout puts startxref at EOF;
    # PDFium/QPDF locate newest via startxref at EOF — for linearized order set startxref
    # at EOF to newest section A at start of file:
    startxref_eof = b"startxref\n%d\n%%%%EOF\n" % len(header)
    _ = startxref_at_end
    return header + newest_a + bytes(body) + older_b + startxref_eof


@pytest.mark.parametrize(
    "variant",
    [
        "trailer-257-plain",
        "trailer-257-linearized-order",
        "trailer-257-comment-after",
        "trailer-257-string-in-unused-object",
        "trailer-257-startxref-comment-in-dict",
        "trailer-257-startxref-string-in-dict",
        "xrefs-XR#65f",
        "xrefs-T#79pe",
        "xrefs-comment-9-9-obj",
        "xrefs-25-digit-header-number",
        "unlisted-xrefs-named-by-startxref",
    ],
)
def test_220r9_review210_variants_and_linearized_are_unknown(variant):
    tok = b"10".rjust(257, b"0")
    detail = raw_long_detail(len(tok))
    expected = Unknown(DISAGREE, detail)
    if variant == "trailer-257-plain":
        data = _r9_classic_xref_pdf(_r9_root_objects(), tok)
    elif variant == "trailer-257-linearized-order":
        data = _r9_linearized_order_pdf(tok)
    elif variant == "trailer-257-comment-after":
        data = _r9_classic_xref_pdf(_r9_root_objects(), tok, after_trailer=b"% trailer << >>\n")
    elif variant == "trailer-257-string-in-unused-object":
        objs = _r9_root_objects()
        objs[31] = b"(trailer << >>)"
        data = _r9_classic_xref_pdf(objs, tok)
    elif variant == "trailer-257-startxref-comment-in-dict":
        data = _r9_classic_xref_pdf(_r9_root_objects(), tok, trailer_extra=b" % startxref\n")
    elif variant == "trailer-257-startxref-string-in-dict":
        data = _r9_classic_xref_pdf(_r9_root_objects(), tok, trailer_extra=b" /Note (startxref)")
    elif variant == "xrefs-XR#65f":
        data = _r9_xref_stream_pdf(tok, type_key=b"/Type /XR#65f")
    elif variant == "xrefs-T#79pe":
        data = _r9_xref_stream_pdf(tok, type_key=b"/T#79pe /XRef")
    elif variant == "xrefs-comment-9-9-obj":
        data = _r9_xref_stream_pdf(tok, dict_extra=b" % 9 9 obj\n")
    elif variant == "xrefs-25-digit-header-number":
        data = _r9_xref_stream_pdf(tok, header_num=b"0" * 23 + b"30")
    else:
        data = _r9_xref_stream_pdf(tok, list_self_in_table=False)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected, (variant, d.trailer_size)
        assert d.pages[0].ref.object_number == expected, variant
        assert pdfacts.paths(d, 0) == expected, variant
        assert detail in d.warnings, variant


def test_220r9_compressed_objstm_long_number_still_refused():
    # Flate-compressed object stream: long number is NOT in raw file bytes, so
    # object-stream slot scan (kept) must find it and name the object.
    import struct as _st
    import zlib as _zlib

    tok = b"0" * 254 + b"210"
    assert len(tok) == 257
    # Compressed body: one object 20 = `[0 0 tok]` -> long number inside array.
    comp_val = b"[0 0 " + tok + b"]"
    header = b"20 0 "
    body = header + comp_val
    zdata = _zlib.compress(body)
    # Byte-level layout with ObjStm 30 and xref stream 31 so numbers exact:
    plain = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
            b" /Contents 5 0 R /Resources << >> >>"
        ),
        5: stream(b""),
        30: stream(zdata, b"/Type /ObjStm /N 1 /First %d /Filter /FlateDecode" % len(header)),
    }
    # Write classic-xref-like xref STREAM 31 so object 20 is type 2 (compressed in ObjStm 30):
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for num in sorted(plain):
        offsets[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, plain[num])
    where31 = len(out)
    size = 32
    rows = []
    for n in range(size):
        if n == 20:
            rows.append(_st.pack(">BIH", 2, 30, 0))
        elif n in offsets or n == 31:
            rows.append(_st.pack(">BIH", 1, offsets.get(n, where31), 0))
        else:
            rows.append(_st.pack(">BIH", 0, 0, 65535 if n == 0 else 0))
    table = b"".join(rows)
    out += b"31 0 obj\n<< /Type /XRef /W [1 4 2] /Size %d /Root 1 0 R /Length %d >>\nstream\n" % (
        size,
        len(table),
    )
    out += table + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % where31
    data = bytes(out)
    detail = long_detail(20, 0, len(tok))
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected, d.trailer_size
        assert d.warnings[0] == detail


@pytest.mark.parametrize("placement", ["string", "comment", "stream"])
def test_220r9_short_and_256_byte_runs_stay_known(placement):
    num256 = b"7".rjust(256, b"0")  # exactly 256 bytes -> at limit, not over
    assert len(num256) == 256
    objs = _standard_objects()
    if placement == "string":
        objs[30] = b"(" + num256 + b")"
    elif placement == "comment":
        objs[30] = b"<< /A 1 % " + num256 + b"\n >>"
    else:
        objs[30] = stream(b"abc " + num256 + b" def")
    data = build(objs, 1)
    with pdfacts.open(data) as d:
        assert type(d.trailer_size) is int
        assert d.warnings == ()
        assert type(d.pages[0].ref.object_number) is int


@pytest.mark.parametrize("place", ["in-string", "in-comment", "in-stream-data", "in-wrapped-hex"])
def test_220r9_long_runs_in_non_hex_places_refused(place):
    tok = b"3" * 300
    assert len(tok) == 300
    objs = _standard_objects()
    if place == "in-string":
        objs[30] = b"(" + tok + b")"
    elif place == "in-comment":
        objs[30] = b"<< /A 1 % " + tok + b"\n >>"
    elif place == "in-wrapped-hex":
        # Genuine hex string wrapped onto a second line (CR/LF inside span): refused.
        objs[30] = b"<" + b"ab" * 150 + b"\n" + tok + b">"
    else:
        objs[30] = stream(b"q " + tok + b" Q")
    data = build(objs, 1)
    detail = raw_long_detail(len(tok))
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected
        assert d.pages[0].ref.object_number == expected
        assert detail in d.warnings


def test_220r9_one_percent_scan_time_is_linear_by_ratio():
    # Ratio bound in CPU time (as #303), not an absolute wall-time bound that a
    # host pause or an emulated Linux runner could break. Every run in `1 %` is
    # one byte, so `trailer_size` is the construction /Size (known int).
    import time as _time

    def scan(repeats: int) -> float:
        payload = b"1 %" * repeats
        o = _standard_objects()
        o[30] = stream(payload)
        data = build(o, 1)
        with pdfacts.open(data) as d:
            t0 = _time.process_time()
            ts = d.trailer_size
            dt = _time.process_time() - t0
        assert type(ts) is int, ts
        return dt

    # 8x the input: linear work scales ~8x, quadratic work ~64x. Best of three
    # keeps host pauses out of both measurements.
    small = min(scan(10_000) for _ in range(3))
    large = min(scan(80_000) for _ in range(3))
    assert large < 24 * max(small, 1e-4), (small, large)


# --- Review round 10: excuse single-line hex strings (signature /Contents) ---


def _r10_sig_pdf(contents_hex_inner: bytes) -> bytes:
    objs = _standard_objects()
    # Signature-like dictionary: /Contents hex string followed by /ByteRange.
    objs[30] = (
        b"<< /Type /Sig /ByteRange [0 10 20 30] /Contents <"
        + contents_hex_inner
        + b"> /ByteRange [0 10 20 30] >>"
    )
    return build(objs, 1)


def test_220r10_signature_hex_contents_1500_zeros_excused_known():
    inner = b"0123456789abcdef" * 4 + b"0" * 1500
    assert b"0" * 1500 in inner
    data = _r10_sig_pdf(inner)
    expected_size = max([*_standard_objects(), 30]) + 1  # construction: 31
    with pdfacts.open(data) as d:
        assert type(d.trailer_size) is int
        assert d.trailer_size == expected_size
        assert d.warnings == ()
        assert type(d.pages[0].ref.object_number) is int


def test_220r10_one_mb_hex_string_many_long_runs_excused_and_fast():
    import time as _time

    # 3,500 separated 300-byte digit runs inside one >1 MB single-line hex string.
    inner = (b"0" * 300 + b"abcdef") * 3_500
    hex_span = b"<" + inner + b">"
    assert len(hex_span) >= 1_000_000
    data = _r10_sig_pdf(inner)
    with pdfacts.open(data) as d:
        t0 = _time.perf_counter()
        ts = d.trailer_size
        dt = _time.perf_counter() - t0
    assert type(ts) is int, ts
    assert dt < 0.2, f"lazy rule A on 1 MB hex with 3500 runs took {dt:.3f}s"


@pytest.mark.parametrize(
    "body",
    [
        b"(" + b"0" * 300 + b")",
        b"<< /A 1 % " + b"0" * 300 + b"\n >>",
        stream(b"abc " + b"0" * 300 + b" def"),
        b"<0123\n" + b"0" * 300 + b">",
        b"<<" + b"0" * 300 + b">",  # `<<` dict open then run then `>`
        b"<" + b"0" * 300 + b"g>",
        b"<" + b"g" + b"0" * 300 + b">",
        b"% <\n" + b"0" * 300 + b"\n",
    ],
    ids=[
        "literal-string",
        "comment",
        "stream-data",
        "hex-broken-by-newline",
        "dict-open-double-lt",
        "hex-trailing-non-hex-letter",
        "hex-leading-non-hex-letter",
        "percent-lt-on-line-above",
    ],
)
def test_220r10_non_excused_shapes_stay_refused(body):
    objs = _standard_objects()
    objs[30] = body
    data = build(objs, 1)
    # Every body above holds one 300-byte digit run and no other run >256.
    detail = raw_long_detail(300)
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected, (body[:20], d.trailer_size)
        assert detail in d.warnings


def objstm_header_long_detail(stm_num: int, nbytes: int) -> str:
    return (
        f"object stream {stm_num} 0 header token of {nbytes} bytes is longer "
        "than 256 bytes, of which PDFium reads 256"
    )


def _r11_objstm_header_pdf(off_token: bytes, body11: bytes, body10: bytes) -> bytes:
    import zlib

    header = b"11 0 10 " + off_token + b" "
    off_val = int(off_token)
    body = body11 + b" " + body10
    assert off_val == len(body11) + 1
    # Slot offset is relative to the body start (/First).
    assert (body)[off_val : off_val + 2] == body10[:2]
    first = len(header)
    comp = zlib.compress(header + body)
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [10 0 R] /Count 1 >>",
        7: stream(
            comp,
            b"/Type /ObjStm /N 2 /First %d /Filter /FlateDecode" % first,
        ),
    }
    raw = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for n in sorted(objs):
        offsets[n] = len(raw)
        raw += b"%d 0 obj\n%s\nendobj\n" % (n, objs[n])
    xref_pos = len(raw)
    rows = bytearray(struct.pack(">BIH", 0, 0, 65535))
    rows += struct.pack(">BIH", 1, offsets[1], 0)
    rows += struct.pack(">BIH", 1, offsets[2], 0)
    rows += struct.pack(">BIH", 0, 0, 0) * 4
    rows += struct.pack(">BIH", 1, offsets[7], 0)
    rows += struct.pack(">BIH", 0, 0, 0) * 2
    rows += struct.pack(">BIH", 2, 7, 1)  # object 10 is slot index 1 (header 11 then 10)
    rows += struct.pack(">BIH", 2, 7, 0)  # object 11 is slot index 0
    assert len(rows) == 12 * 7
    raw += (
        b"8 0 obj\n<< /Type /XRef /Size 12 /Root 1 0 R /W [1 4 2] /Length %d >>\nstream\n"
        % len(rows)
        + bytes(rows)
        + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % xref_pos
    )
    return bytes(raw)


def test_220r11_objstm_header_300_digit_offset_refused_engines_disagree():
    # Review 216: ObjStm header `11 0 10 <offset of 10 in 300 digits>`; page tree
    # lists 10. The 300-digit token is `0` * 298 + decimal offset of body10, so
    # PDFium reading 256 bytes gets offset 0 (object 11's page body) while QPDF
    # reads the full integer and takes object 10.
    body11 = b"<< /Type /Page /MediaBox [0 0 11 11] >>"
    body10 = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents 5 0 R /Resources << >> >>"
    )
    off_val = len(body11) + 1
    off_token = str(off_val).encode().rjust(300, b"0")
    assert len(off_token) == 300 and off_token[:256] == b"0" * 256
    data = _r11_objstm_header_pdf(off_token, body11, body10)
    expected_detail = objstm_header_long_detail(7, 300)
    expected = Unknown(DISAGREE, expected_detail)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected
        assert d.pages[0].ref.object_number == expected
        assert d.pages[0].geometry.visible_box == pdfacts.Rect(0, 0, 11, 11)
        assert expected_detail in d.warnings

    # Control: identical construction with the short offset token is clean.
    short_data = _r11_objstm_header_pdf(str(off_val).encode(), body11, body10)
    with pdfacts.open(short_data) as d:
        assert isinstance(d.trailer_size, int)
        assert d.pages[0].ref.object_number == 10


def test_220r11_8000_entries_share_one_offset_linear_and_fast():
    import time

    # 8000 in-use classic xref entries all pointing to one offset preceded by a
    # ~200 KB comment: header regex must be matched once per distinct offset.
    prefix_objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>",
        6: b"<< >>",
    }
    raw2 = bytearray(b"%PDF-1.7\n")
    off2 = {}
    for n in sorted(prefix_objs):
        off2[n] = len(raw2)
        raw2 += b"%d 0 obj\n%s\nendobj\n" % (n, prefix_objs[n])
    shared_off = len(raw2)
    body_at_shared = b"%" + b"y" * 200_000 + b"\n6 0 obj\n<< >>\nendobj\n"
    raw2 += body_at_shared
    table = len(raw2)
    size = 8100
    raw2 += b"xref\n0 %d\n" % size
    raw2 += b"0000000000 65535 f \n"
    shared_row = b"%010d 00000 n \n" % shared_off
    for num in range(1, size):
        if num in off2:
            raw2 += b"%010d 00000 n \n" % off2[num]
        elif num == 6 or 100 <= num < 8098:
            raw2 += shared_row
        else:
            raw2 += b"0000000000 00000 f \n"
    raw2 += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, table)
    data = bytes(raw2)

    with pdfacts.open(data) as d:
        t0 = time.perf_counter()
        _ = d.trailer_size
        dt = time.perf_counter() - t0
    assert dt < 1.0, f"8000 shared-offset entries took {dt:.3f}s"


def test_220r11_merged_run_and_span_stream_handles_adjacent_and_partial_cases():
    from pdfacts.backends.qpdf import _first_unexcused_long_run

    # Long run inside one hex span, then a long run outside: iterator stepping
    # across spans must keep moving forward without rescanning or missing runs.
    inside = b"<" + b"0" * 300 + b">"
    outside = b" " + b"7" * 301 + b" "
    data = b"q " + inside + b" <" + b"1" * 300 + b"> " + outside + b" <" + b"2" * 400 + b">"
    assert _first_unexcused_long_run(data) == 301
    all_inside = b"<" + b"0" * 300 + b"ff  " + b"9" * 350 + b"> <" + b"a" * 500 + b">"
    assert _first_unexcused_long_run(all_inside) is None
    adjacent = b"<" + b"0" * 300 + b">" + b"1" * 257 + b"<" + b"2" * 300 + b">"
    assert _first_unexcused_long_run(adjacent) == 257


@pytest.mark.parametrize(
    ("stream_bytes", "run_len"),
    [
        (bytes.fromhex("333333") * 90, 270),  # unfiltered RGB #333333 area: 270 ASCII '3' bytes
        (b"." * 300, 300),  # dot leader of 300 dots
        (b"-" * 300, 300),  # 300 dashes in a comment/XMP run
        (b"0" * 512, 512),  # 512 zeros of a Type 1 font line
    ],
    ids=["rgb-333333", "dot-leader", "dashes", "type1-512-zeros"],
)
def test_220r11_stated_over_refusals_have_honest_run_detail(stream_bytes, run_len):
    # Stated boundary: ordinary long number-character runs outside single-line
    # hex strings are over-refused with Unknown and the run's byte length.
    objs = _standard_objects()
    if stream_bytes.startswith(b"-"):
        objs[30] = b"<< /A 1 % " + stream_bytes + b"\n >>"
    else:
        objs[30] = stream(stream_bytes)
    with pdfacts.open(build(objs, 1)) as d:
        assert d.trailer_size == Unknown(DISAGREE, raw_long_detail(run_len))


def _r12_trailer_pdf(extra_entries: bytes) -> bytes:
    """Classic-xref PDF from construction whose trailer dictionary writes
    `/Root 1 0 R` and `extra_entries`."""
    objs = _standard_objects()
    objs[5] = b"<< /Type /Catalog /Pages 2 0 R >>"  # alternative Root target 5
    size = max(objs) + 1
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, objs[num])
    table = len(out)
    out += b"xref\n0 %d\n" % size + b"0000000000 65535 f \n"
    for num in range(1, size):
        if num in offsets:
            out += b"%010d 00000 n \n" % offsets[num]
        else:
            out += b"0000000000 00000 f \n"
    out += (
        b"trailer\n<< /Size %d /Root 1 0 R " % size
        + extra_entries
        + b" >>\nstartxref\n%d\n%%%%EOF\n" % table
    )
    return bytes(out)


@pytest.mark.parametrize(
    ("place", "damage"),
    [
        ("catalog", b"] << /Pages 9 0 R >>"),
        ("catalog", b"{"),
        ("catalog", b"foo"),
        ("catalog", b"nul"),
        ("trailer", b"/X ] << /Root 5 0 R >>"),
        ("trailer", b"/Y {"),
        ("trailer", b"/Y foo"),
    ],
    ids=[
        "catalog-bracket",
        "catalog-curly-open",
        "catalog-word-foo",
        "catalog-word-nul",
        "trailer-bracket",
        "trailer-curly-open",
        "trailer-word-foo",
    ],
)
def test_220r12_misread_trailer_or_catalog_refused_engines_disagree(place, damage):
    if place == "catalog":
        objs = _standard_objects()
        objs[1] = b"<< /Type /Catalog /Pages 2 0 R /Y " + damage + b" >>"
        data = build(objs, 1)
        detail = "QPDF mis-read the catalog"
    else:
        data = _r12_trailer_pdf(damage)
        detail = "QPDF mis-read the trailer"
    expected = Unknown(DISAGREE, detail)
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected
        assert d.pages[0].ref.object_number == expected
        assert detail in d.warnings


@pytest.mark.parametrize(
    "body30",
    [
        b"]",  # lone close bracket in an unused object
        b"<< /A (unclosed >>",  # unclosed literal string in an unused object
        b"<< /A [1 2 3 >>",  # unclosed array in an unused object
    ],
    ids=["lone-close-bracket", "unclosed-string", "unclosed-array"],
)
def test_220r12_harmless_damage_outside_tree_not_refused(body30):
    objs = _standard_objects()
    objs[30] = body30
    expected_size = max(objs) + 1
    with pdfacts.open(build(objs, 1)) as d:
        assert d.trailer_size == expected_size
        assert d.pages[0].ref.object_number == 4


def test_220r12_offset_0_entry_not_refused_by_rule_a():
    from test_inspection import at_offset_0

    objs = _standard_objects()
    expected_size = max(objs) + 1
    data = at_offset_0(build(objs, 1), 12)  # 12 0 obj header also stands elsewhere
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected_size


@pytest.mark.parametrize(
    "node_body",
    [
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 /Y ] << /Pages 9 0 R >> >>",
        b"<< /Type /Pages /Y ] /Kids [4 0 R] /Count 1 /MediaBox [0 0 100 100] >>",
        b"<< /Type /Pages /K#69ds [4 0 R] /Count 1 /Y { /MediaBox [0 0 100 100] >>",
    ],
    ids=["stray-close-bracket", "stray-before-kids", "hex-escaped-kids"],
)
def test_220r12_page_tree_node_misread_refused_with_hex_escape(node_body):
    # `/K#69ds` decodes `0x69 == b'i'` -> `/Kids`; each node is the page tree's
    # root `/Pages` object 2 and QPDF warns on mis-reading it at open.
    assert bytes([0x69]) == b"i"
    if b"#69" in node_body:
        assert b"/Kids" in node_body.replace(b"#69", b"i")
    o = {**_standard_objects(), 2: node_body}
    data = build(o, 1)
    with pdfacts.open(data) as d:
        got_first = d.trailer_size
        assert isinstance(got_first, pdfacts.Unknown) and got_first.reason is DISAGREE
        assert d.pages[0].ref.object_number == got_first
    with pdfacts.open(data) as d2:
        _ = pdfacts.glyphs(d2, 0, rules=pdfacts.TextRules.V2)
        _ = pdfacts.paths(d2, 0)
        assert d2.trailer_size == got_first


def test_220r12_open_warning_rule_answer_same_whatever_read_first():
    for place in ("catalog", "trailer"):
        data = (
            build({**_standard_objects(), 1: b"<< /Type /Catalog /Pages 2 0 R /Y { >>"}, 1)
            if place == "catalog"
            else _r12_trailer_pdf(b"/Y foo")
        )
        with pdfacts.open(data) as a:
            first = (a.trailer_size, a.pages[0].ref.object_number)
        with pdfacts.open(data) as b:
            _ = pdfacts.glyphs(b, 0, rules=pdfacts.TextRules.V1)
            _ = pdfacts.paths(b, 0)
            _ = b.pages
            second = (b.trailer_size, b.pages[0].ref.object_number)
        assert first == second
        assert isinstance(first[0], pdfacts.Unknown) and first[0].reason is DISAGREE


@pytest.mark.parametrize("target", ["catalog", "tree"], ids=["catalog-endobj", "tree-endobj"])
def test_220r13_expected_endobj_after_catalog_or_tree_not_refused(target):
    o = _standard_objects()
    expected_size = max(o) + 1
    expected_page = 4
    num = 1 if target == "catalog" else 2
    data = build(o, 1)
    marker = b"<< /Type /Pages" if target == "tree" else b"<< /Type /Catalog"
    i = data.index(f"{num} 0 obj\n".encode())
    end = data.index(b"\nendobj", i)
    # Replace object `num`'s endobj keyword with spaces of equal byte length,
    # moving no cross-reference offset.
    data = data[: end + 1] + b"      " + data[end + 7 :]
    assert marker in data
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected_size
        assert d.pages[0].ref.object_number == expected_page


def test_220r13_stray_hash_in_trailer_name_not_refused():
    data = _r12_trailer_pdf(b"/X#zz 1")
    expected_size = max([*_standard_objects(), 5]) + 1
    with pdfacts.open(data) as d:
        assert d.trailer_size == expected_size
        assert d.pages[0].ref.object_number == 4
