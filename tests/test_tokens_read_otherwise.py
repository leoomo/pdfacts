"""Rule A (object numbers and references on open) and Rule B (long content numbers) of #220.

Every file is built from the numbers and tokens the construction writes; expected
`Unknown` details are formatted from those same construction parameters, never
read back from pdfacts.
"""

from __future__ import annotations

import gc
import re
import struct
import weakref

import pytest

import pdfacts
from pdfacts import Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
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
        assert type(document.object_count) is int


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

    def spy_parts(pdf, number):
        nonlocal live, peak
        parts = orig_parts(pdf, number)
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
    detail = long_detail(first_last, 0, len(tok))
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
    pattern = rf"object \d+ \d+ writes a number of {len(num)} bytes, of which PDFium reads 256"
    assert re.search(pattern, detail), detail


def test_220r2_empty_edit_session_refuses_same_way():
    num = b"0" * 252 + b"210.5"
    assert len(num) == 257
    data = _case_rect_float_210_5()[0]
    session = pdfacts.EditSession(data)
    with pytest.raises(pdfacts.RecoveryFailedError) as raised:
        session.apply()
    pattern = rf"writes a number of {len(num)} bytes, of which PDFium reads 256"
    assert re.search(pattern, raised.value.detail), raised.value.detail
