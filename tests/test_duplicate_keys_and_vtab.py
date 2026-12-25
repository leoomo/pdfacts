"""Duplicated dictionary keys and the byte 0x0B (#195).

Two conventions relaxed only as the maintainer consented on 2026-12-23 (recorded
in #195): QPDF's whole-sentence duplicate-key warning in the object form for
uncompressed objects of a file whose header starts at byte 0 no longer counts
as a mis-read of an object (never ObjStm objects or content-stream BDC keys),
and a raw
0x0B inside the span of a string token no longer makes _paint refuse a content
stream. Everything else stays: other warnings of a wrong or null /Length,
QPDFFakeN, inline image headers and image data, 0x0B outside string tokens, and
warnings on /Encrypt's object for keys where the two engines differ.

Files are built with the byte-level builder (and encrypt() for encrypted ones,
as in test_open_encryption.py). Expected values come from the construction
parameters and the passwords chosen here, never from one engine for another
(AGENTS.md, rule 2). Test inputs are synthetic.
"""

from __future__ import annotations

import hashlib
import re
import struct
import time
import zlib
from functools import lru_cache

import pytest

import pdfacts
from pdfacts import DisplayColour, FieldType, Limits, TextRules, Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.protocols import EngineFailure
from synthetic.builder import build, build_with_object_stream, stream
from synthetic.encryption import encrypt
from test_tokens_read_otherwise import raw_long_detail, ref_detail

RED = DisplayColour(255, 0, 0, 255)
BLUE = DisplayColour(0, 0, 255, 255)
LOST = Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file")
PATTERN_FILL_UNKNOWN = Unknown(
    UnknownReason.UNREADABLE,
    "a pattern colour is set here, and QPDF does not confirm the colour PDFium"
    " reports for the fill",
)
UNPAIRED_FILL_UNKNOWN = Unknown(
    UnknownReason.UNREADABLE,
    "a pattern colour or colour space is set here, PDFium reports a colour of its own,"
    " and QPDF cannot read the content's colours path by path",
)
# Independent test regexes for the whole QPDF warning sentence in each form.
OBJ_DUP_SENTENCE = (
    r"(?:stream <input> )?(?:object stream \d+ )?\(object \d+ \d+, offset \d+\): "
    r"dictionary has duplicated key {key}; last occurrence overrides earlier ones"
)
CONTENT_DUP_SENTENCE = (
    r"content stream objects stream \d+ \d+ \(content, offset \d+\): "
    r"dictionary has duplicated key {key}; last occurrence overrides earlier ones"
)


def _rect4(rect) -> tuple[float, float, float, float]:
    return (rect.x0, rect.y0, rect.x1, rect.y1)


def _page_pdf(
    content: bytes = b"1 0 0 rg 10 10 20 20 re f",
    *,
    page_extra: bytes = b"",
    resources: bytes = b"<< >>",
    objects: dict[int, bytes] | None = None,
    catalog_extra: bytes = b"",
    pages_extra: bytes = b"",
    page_body: bytes | None = None,
) -> bytes:
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R" + catalog_extra + b" >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1" + pages_extra + b" >>",
        3: stream(content),
        4: page_body
        or (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources "
            + resources
            + b" /Contents 3 0 R"
            + page_extra
            + b" >>"
        ),
        **(objects or {}),
    }
    return build(objs, 1)


def _has_dup_warning(warnings, key: bytes, pattern: str) -> bool:
    rx = re.compile(pattern.format(key=re.escape(key.decode("latin1"))))
    return any(rx.fullmatch(w) for w in warnings)


# --- Relaxed object-form places (item 1) ------------------------------------------------

_CELL = stream(
    b"1 0 0 rg 0 0 5 5 re f",
    b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1"
    b" /BBox [0 0 10 10] /XStep 10 /YStep 10 /Resources << >>",
)


def _font_obj(enc: bytes) -> bytes:
    return b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding " + enc + b" >>"


def _place_case(name: str, swap: bool):
    """Build one duplicated-key PDF and the facts expected from its last value.

    Returns (data, kind, expected, key, (ann_len, wid_len, fld_len), parsed_streams).
    swap False writes A then B, swap True writes B then A; last value is the second.
    """

    def pair(a: bytes, b: bytes) -> tuple[bytes, bytes]:
        return (b, a) if swap else (a, b)

    widget = (
        b"<< /Type /Annot /Subtype /Widget /Rect [10 10 60 30] /FT /Tx /T (fld) /V (val) /F 4 >>"
    )
    if name == "page_MediaBox":
        v1, v2 = pair(b"[0 0 100 120]", b"[0 0 200 140]")
        body = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox "
            + v1
            + b" /MediaBox "
            + v2
            + b" /Resources << >> /Contents 3 0 R >>"
        )
        exp = (0.0, 0.0, 100.0, 120.0) if v2 == b"[0 0 100 120]" else (0.0, 0.0, 200.0, 140.0)
        return _page_pdf(page_body=body), "box", exp, b"/MediaBox", (0, 0, 0), 0
    if name == "page_Rotate":
        v1, v2 = pair(b"0", b"90")
        body = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Rotate "
            + v1
            + b" /Rotate "
            + v2
            + b" /Resources << >> /Contents 3 0 R >>"
        )
        return (
            _page_pdf(b"0 0 m 10 0 l S", page_body=body),
            "rotate",
            int(v2),
            b"/Rotate",
            (0, 0, 0),
            0,
        )
    if name == "page_Contents":
        v1, v2 = pair(b"3 0 R", b"8 0 R")
        body = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents "
            + v1
            + b" /Contents "
            + v2
            + b" /Resources << >> >>"
        )
        objs = {8: stream(b"0 0 1 rg 10 10 20 20 re f")}  # object 3 is red from _page_pdf
        exp = RED if v2 == b"3 0 R" else BLUE
        return (
            _page_pdf(page_body=body, objects=objs),
            "fill_colours",
            [exp],
            b"/Contents",
            (0, 0, 0),
            0,
        )
    if name == "page_Resources":
        v1, v2 = pair(b"<< /Font << /F1 6 0 R >> >>", b"<< /Font << /F1 7 0 R >> >>")
        body = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 3 0 R /Resources "
            + v1
            + b" /Resources "
            + v2
            + b" >>"
        )
        objs = {
            6: _font_obj(b"<< /Differences [65 /A] >>"),
            7: _font_obj(b"<< /Differences [65 /B] >>"),
        }
        exp = "A" if b"6 0 R" in v2 else "B"
        return (
            _page_pdf(b"BT /F1 12 Tf (A) Tj ET", page_body=body, objects=objs),
            "glyphs",
            exp,
            b"/Resources",
            (0, 0, 0),
            0,
        )
    if name == "pages_inherited_MediaBox":
        v1, v2 = pair(b"[0 0 150 120]", b"[0 0 250 180]")
        body = b"<< /Type /Page /Parent 2 0 R /Resources << >> /Contents 3 0 R >>"
        exp = (0.0, 0.0, 150.0, 120.0) if v2 == b"[0 0 150 120]" else (0.0, 0.0, 250.0, 180.0)
        return (
            _page_pdf(
                b"0 0 m 10 0 l S",
                pages_extra=b" /MediaBox " + v1 + b" /MediaBox " + v2,
                page_body=body,
            ),
            "box",
            exp,
            b"/MediaBox",
            (0, 0, 0),
            0,
        )
    if name == "pages_inherited_Rotate":
        v1, v2 = pair(b"0", b"270")
        body = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
            b" /Resources << >> /Contents 3 0 R >>"
        )
        return (
            _page_pdf(
                b"0 0 m 10 0 l S",
                pages_extra=b" /Rotate " + v1 + b" /Rotate " + v2,
                page_body=body,
            ),
            "rotate",
            int(v2),
            b"/Rotate",
            (0, 0, 0),
            0,
        )
    if name == "stream_Filter_twice":
        plain = b"1 0 0 rg 10 10 20 20 re f"
        packed = zlib.compress(plain)
        s3 = (
            b"<< /Length "
            + str(len(packed)).encode()
            + b" /Filter /FlateDecode /Filter /FlateDecode >>\nstream\n"
            + packed
            + b"\nendstream"
        )
        return _page_pdf(objects={3: s3}), "fill_colours", [RED], b"/Filter", (0, 0, 0), 0
    if name == "font_Encoding":
        v1, v2 = pair(b"<< /Differences [65 /A] >>", b"<< /Differences [65 /B] >>")
        f6 = (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding "
            + v1
            + b" /Encoding "
            + v2
            + b" >>"
        )
        exp = "A" if b"/A]" in v2 else "B"
        return (
            _page_pdf(
                b"BT /F1 12 Tf (A) Tj ET", resources=b"<< /Font << /F1 6 0 R >> >>", objects={6: f6}
            ),
            "glyphs",
            exp,
            b"/Encoding",
            (0, 0, 0),
            0,
        )
    if name in ("resource_F1_twice", "resource_Font_twice"):
        v1, v2 = pair(b"6 0 R", b"7 0 R")
        objs = {
            6: _font_obj(b"<< /Differences [65 /A] >>"),
            7: _font_obj(b"<< /Differences [65 /B] >>"),
        }
        exp = "A" if v2 == b"6 0 R" else "B"
        res = (
            b"<< /Font << /F1 " + v1 + b" /F1 " + v2 + b" >> >>"
            if name == "resource_F1_twice"
            else (
                b"<< /Font "
                + (b"<< /F1 6 0 R >>" if v1 == b"6 0 R" else b"<< /F1 7 0 R >>")
                + b" /Font "
                + (b"<< /F1 6 0 R >>" if v2 == b"6 0 R" else b"<< /F1 7 0 R >>")
                + b" >>"
            )
        )
        key = b"/F1" if name == "resource_F1_twice" else b"/Font"
        return (
            _page_pdf(b"BT /F1 12 Tf (A) Tj ET", resources=res, objects=objs),
            "glyphs",
            exp,
            key,
            (0, 0, 0),
            0,
        )
    if name == "resource_Fx_twice":
        v1, v2 = pair(b"7 0 R", b"8 0 R")
        f7 = stream(
            b"1 0 0 rg 10 10 20 20 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"
        )
        f8 = stream(
            b"0 0 1 rg 10 10 20 20 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"
        )
        exp = RED if v2 == b"7 0 R" else BLUE
        return (
            _page_pdf(
                b"/Fx Do",
                resources=b"<< /XObject << /Fx " + v1 + b" /Fx " + v2 + b" >> >>",
                objects={7: f7, 8: f8},
            ),
            "fill_colours",
            [exp],
            b"/Fx",
            (0, 0, 0),
            1,
        )
    if name == "ExtGState_LW":
        gs = b"<< /Type /ExtGState /LW 1 /LW 4 >>"
        return (
            _page_pdf(
                b"/GS1 gs 1 0 0 rg 10 10 20 20 re f",
                resources=b"<< /ExtGState << /GS1 6 0 R >> >>",
                objects={6: gs},
            ),
            "fill_colours",
            [RED],
            b"/LW",
            (0, 0, 0),
            0,
        )
    if name == "form_BBox":
        form = stream(
            b"1 0 0 rg 1 1 5 5 re f",
            b"/Type /XObject /Subtype /Form /BBox [0 0 10 10] /BBox [0 0 20 20]",
        )
        return (
            _page_pdf(b"/Fx Do", resources=b"<< /XObject << /Fx 7 0 R >> >>", objects={7: form}),
            "fill_colours",
            [RED],
            b"/BBox",
            (0, 0, 0),
            1,
        )
    if name == "form_Matrix":
        form = stream(
            b"1 0 0 rg 1 1 5 5 re f",
            b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]"
            b" /Matrix [1 0 0 1 0 0] /Matrix [1 0 0 1 5 0]",
        )
        return (
            _page_pdf(b"/Fx Do", resources=b"<< /XObject << /Fx 7 0 R >> >>", objects={7: form}),
            "fill_colours",
            [RED],
            b"/Matrix",
            (0, 0, 0),
            1,
        )
    if name == "annot_Rect":
        v1, v2 = pair(b"[0 0 10 10]", b"[20 20 60 40]")
        a5 = b"<< /Type /Annot /Subtype /Square /Rect " + v1 + b" /Rect " + v2 + b" /F 4 >>"
        exp = (0.0, 0.0, 10.0, 10.0) if v2 == b"[0 0 10 10]" else (20.0, 20.0, 60.0, 40.0)
        return (
            _page_pdf(b"0 0 m 1 0 l S", page_extra=b" /Annots [5 0 R]", objects={5: a5}),
            "annot_rect",
            exp,
            b"/Rect",
            (1, 0, 0),
            0,
        )
    if name == "annot_F":
        v1, v2 = pair(b"4", b"0")
        a5 = b"<< /Type /Annot /Subtype /Square /Rect [0 0 10 10] /F " + v1 + b" /F " + v2 + b" >>"
        return (
            _page_pdf(b"0 0 m 1 0 l S", page_extra=b" /Annots [5 0 R]", objects={5: a5}),
            "annot_flags",
            int(v2),
            b"/F",
            (1, 0, 0),
            0,
        )
    if name == "annot_AP":
        v1, v2 = pair(b"<< /N 10 0 R >>", b"<< /N 11 0 R >>")
        ap10 = stream(b"1 0 0 rg 0 0 5 5 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]")
        ap11 = stream(b"0 0 1 rg 0 0 5 5 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]")
        a5 = (
            b"<< /Type /Annot /Subtype /Square /Rect [0 0 10 10] /F 4 /AP "
            + v1
            + b" /AP "
            + v2
            + b" >>"
        )
        return (
            _page_pdf(
                b"0 0 m 1 0 l S",
                page_extra=b" /Annots [5 0 R]",
                objects={5: a5, 10: ap10, 11: ap11},
            ),
            "predicates",
            None,
            b"/AP",
            (1, 0, 0),
            1,
        )
    if name == "field_T":
        v1, v2 = pair(b"(alpha)", b"(beta)")
        f5 = (
            b"<< /Type /Annot /Subtype /Widget /Rect [10 10 60 30] /FT /Tx /T "
            + v1
            + b" /T "
            + v2
            + b" /V (val) /F 4 >>"
        )
        return (
            _page_pdf(
                b"",
                page_extra=b" /Annots [5 0 R]",
                catalog_extra=b" /AcroForm << /Fields [5 0 R] >>",
                objects={5: f5},
            ),
            "field_name",
            "beta" if v2 == b"(beta)" else "alpha",
            b"/T",
            (0, 1, 1),
            0,
        )
    if name == "field_V":
        v1, v2 = pair(b"(vOne)", b"(vTwo)")
        f5 = (
            b"<< /Type /Annot /Subtype /Widget /Rect [10 10 60 30] /FT /Tx /T (fld) /V "
            + v1
            + b" /V "
            + v2
            + b" /F 4 >>"
        )
        return (
            _page_pdf(
                b"",
                page_extra=b" /Annots [5 0 R]",
                catalog_extra=b" /AcroForm << /Fields [5 0 R] >>",
                objects={5: f5},
            ),
            "field_value",
            "vTwo" if v2 == b"(vTwo)" else "vOne",
            b"/V",
            (0, 1, 1),
            0,
        )
    if name == "field_FT":
        v1, v2 = pair(b"/Tx", b"/Btn")
        f5 = (
            b"<< /Type /Annot /Subtype /Widget /Rect [10 10 60 30] /FT "
            + v1
            + b" /FT "
            + v2
            + b" /T (fld) /F 4 >>"
        )
        exp = FieldType.CHECKBOX if v2 == b"/Btn" else FieldType.TEXT
        return (
            _page_pdf(
                b"",
                page_extra=b" /Annots [5 0 R]",
                catalog_extra=b" /AcroForm << /Fields [5 0 R] >>",
                objects={5: f5},
            ),
            "field_type",
            exp,
            b"/FT",
            (0, 1, 1),
            0,
        )
    if name == "AcroForm_Fields_twice":
        af = b"<< /Fields 20 0 R /Fields 21 0 R >>"
        objs = {5: widget, 20: b"[5 0 R]", 21: b"[5 0 R]"}
        return (
            _page_pdf(
                b"",
                page_extra=b" /Annots [5 0 R]",
                catalog_extra=b" /AcroForm " + af,
                objects=objs,
            ),
            "field_name",
            "fld",
            b"/Fields",
            (0, 1, 1),
            0,
        )
    if name == "catalog_AcroForm_twice":
        objs = {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm 22 0 R /AcroForm 23 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: stream(b""),
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
                b" /Contents 3 0 R /Annots [5 0 R] >>"
            ),
            5: widget,
            22: b"<< /Fields [5 0 R] >>",
            23: b"<< /Fields [5 0 R] >>",
        }
        return build(objs, 1), "field_name", "fld", b"/AcroForm", (0, 1, 1), 0
    if name == "catalog_Lang":
        return (
            _page_pdf(b"0 0 m 5 0 l S", catalog_extra=b" /Lang (en) /Lang (fr)"),
            "predicates",
            None,
            b"/Lang",
            (0, 0, 0),
            0,
        )
    if name == "field_Kids_twice":
        parent = b"<< /FT /Tx /Kids 30 0 R /Kids 31 0 R /T (parent) >>"
        kid = b"<< /Type /Annot /Subtype /Widget /Rect [10 10 60 30] /Parent 6 0 R >>"
        objs = {6: parent, 25: kid, 30: b"[25 0 R]", 31: b"[25 0 R]"}
        return (
            build(
                {
                    1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [6 0 R] >> >>",
                    2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
                    3: stream(b""),
                    4: (
                        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
                        b" /Contents 3 0 R /Annots [25 0 R] >>"
                    ),
                    **objs,
                },
                1,
            ),
            "predicates",
            None,
            b"/Kids",
            (0, 1, 1),
            0,
        )
    raise ValueError(name)


# Places whose duplicated values are plain integers within the task-176 rule
# (other places whose values are arrays or names keep main's refusal below).
_PLACE_NAMES = [
    "page_Rotate",
    "pages_inherited_Rotate",
    "ExtGState_LW",
    "annot_F",
]

# Places whose duplicated values (strings, arrays or names) give main's unreadable
# annotations + misread profile when unrelaxed (measured on main e488974).
_STR_PLACE_NAMES = [
    "field_T",
    "field_V",
    "catalog_Lang",
    "page_MediaBox",
    "pages_inherited_MediaBox",
    "annot_Rect",
    "field_FT",
]

# Places outside integer allowlist where main gives inspect().objects Unknown,
# annotations a tuple, and LimitUncheckedError under max_forms_per_page=1 (measured e488974).
_GROUPB_PLACE_NAMES = [
    "stream_Filter_twice",
    "font_Encoding",
    "form_BBox",
    "form_Matrix",
]

_REF_PLACE_NAMES = [
    "page_Contents",
    "page_Resources",
    "resource_F1_twice",
    "resource_Font_twice",
    "resource_Fx_twice",
    "annot_AP",
    "AcroForm_Fields_twice",
    "catalog_AcroForm_twice",
    "field_Kids_twice",
]


@pytest.mark.parametrize("name", _PLACE_NAMES)
@pytest.mark.parametrize("swap", [False, True], ids=["A-then-B", "B-then-A"])
def test_object_dup_key_relaxed_in_each_place(name: str, swap: bool):
    data, kind, exp, key, (n_ann, n_wid, n_fld), expected_ps = _place_case(name, swap)

    # max_forms_per_page set so paths() also counts streams in QPDF's main view,
    # which resolves /Font and /ExtGState entries there for Document.warnings.
    with pdfacts.open(data, limits=Limits(max_forms_per_page=100)) as doc:
        _ = pdfacts.paths(doc, 0)
        ann = pdfacts.annotations(doc, 0)
        wid = pdfacts.widgets(doc, 0)
        flds = pdfacts.fields(doc)
        # Absence of a mis-read loss is shown by known lists, never _LOST Unknown.
        assert isinstance(ann, tuple) and len(ann) == n_ann, ann
        assert isinstance(wid, tuple) and len(wid) == n_wid, wid
        assert isinstance(flds, tuple) and len(flds) == n_fld, flds

        ins = pdfacts.inspect(doc)
        assert not isinstance(ins.objects, Unknown), ins.objects
        assert not isinstance(ins.active_content, Unknown), ins.active_content

        if kind == "box":
            assert _rect4(doc.pages[0].geometry.visible_box) == exp
        elif kind == "rotate":
            assert doc.pages[0].geometry.rotation == exp
        elif kind == "glyphs":
            v1 = pdfacts.glyphs(doc, 0, rules=TextRules.V1)
            assert isinstance(v1, tuple) and [g.text for g in v1] == [exp], v1
        elif kind == "fill_colours":
            p = pdfacts.paths(doc, 0)
            assert isinstance(p, tuple) and [x.fill_colour for x in p] == exp, p
        elif kind == "annot_rect":
            assert _rect4(ann[0].rect) == exp, ann
            assert ann[0].ref.object_number == 5
        elif kind == "annot_flags":
            assert ann[0].annotation_flags == exp, ann
        elif kind == "field_name":
            assert [f.name for f in flds] == [exp], flds
        elif kind == "field_value":
            assert [f.value for f in flds] == [exp], flds
        elif kind == "field_type":
            assert [f.type for f in flds] == [exp], flds

        # Item 5: the relaxed warning itself stays in Document.warnings.
        dw = list(doc.warnings)
        assert _has_dup_warning(dw, key, OBJ_DUP_SENTENCE), dw

    # Direct QpdfDocument predicates named in scope (a) item 1.
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        for read_call in (
            lambda: q.page_content_text(0, 100),
            lambda: q.page_uses_pattern(0),
            lambda: q.annotation_count(0),
            lambda: q.annotations_other(0),
            lambda: q.annotations(0),
            lambda: q.field_tree(),
        ):
            try:
                read_call()
            except Exception:
                pass
        assert q.misread() is False, q.warnings()
        assert q.lost_a_value() is False, q.warnings()
        assert q.parsed_streams(0) == expected_ps
        assert q.page_uses_pattern(0) is False
        assert q.structure().misread is False
        assert q.active_content().misread is False
    finally:
        q.close()


# Where a mis-read duplicate sits in an object the field tree's own QPDF view
# resolves, when it opens (the catalog, the root of the page tree) or while it
# builds the tree (/AcroForm, its /Fields, the fields), fields() is one Unknown
# for the whole call (#251).
_FIELD_TREE_UNREAD = Unknown(
    UnknownReason.UNREADABLE, "QPDF warns while reading the field tree of /AcroForm"
)
_IN_THE_FIELD_TREE_VIEW = {
    "field_T",
    "field_V",
    "field_FT",
    "catalog_Lang",
    "pages_inherited_MediaBox",
    "AcroForm_Fields_twice",
    "catalog_AcroForm_twice",
    "field_Kids_twice",
}


@pytest.mark.parametrize("name", _STR_PLACE_NAMES)
@pytest.mark.parametrize("swap", [False, True], ids=["A-then-B", "B-then-A"])
def test_object_dup_key_string_values_keep_main_refusal(name: str, swap: bool):
    # Expected from construction (literal string values -> outside allowlist) and
    # verified on main e488974 for all six cases: annotations and inspect objects
    # Unknown, misread/lost_a_value True, parsed_streams None, form limit unchecked.
    data, _kind, _exp, key, _counts, _expected_ps = _place_case(name, swap)
    with pdfacts.open(data) as doc:
        ann = pdfacts.annotations(doc, 0)
        assert isinstance(ann, Unknown) and ann.reason is UnknownReason.UNREADABLE, ann
        ins = pdfacts.inspect(doc)
        assert isinstance(ins.objects, Unknown), ins.objects
        if name in _IN_THE_FIELD_TREE_VIEW:
            assert pdfacts.fields(doc) == _FIELD_TREE_UNREAD
        else:
            assert isinstance(pdfacts.fields(doc), tuple)
        dw = list(doc.warnings)
        assert _has_dup_warning(dw, key, OBJ_DUP_SENTENCE), dw
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        for fn in (lambda: q.field_tree(), lambda: q.annotations(0)):
            try:
                fn()
            except Exception:
                pass
        assert q.misread() is True and q.lost_a_value() is True
        assert q.parsed_streams(0) is None and q.structure().misread is True
    finally:
        q.close()


@pytest.mark.parametrize("name", _GROUPB_PLACE_NAMES)
@pytest.mark.parametrize("swap", [False, True], ids=["A-then-B", "B-then-A"])
def test_object_dup_key_array_name_values_keep_main_refusal(name: str, swap: bool):
    # Expected from construction (values are arrays or names -> outside integer
    # allowlist) and measured on main e488974 for all 8 cases: inspect().objects
    # Unknown, annotations a tuple, LimitUncheckedError on limit-1 paths(), and
    # the duplicate warning kept in Document.warnings.
    data, _kind, _exp, _key, _counts, _expected_ps = _place_case(name, swap)
    # Call order `annotations()` then `inspect()` (verified identical to main e488974).
    with pdfacts.open(data) as doc:
        ann = pdfacts.annotations(doc, 0)
        assert isinstance(ann, tuple) and ann == (), ann
        ins = pdfacts.inspect(doc)
        assert isinstance(ins.objects, Unknown), ins.objects
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


_INS_UNREAD = (
    "QPDF warned that it mis-read an object of the file, so what it reads of the "
    "objects is not known; its warnings are in the inspection's warnings"
)
# Expected main answers by construction: duplicated values that are or hold refs keep
# QPDF's object mis-read warning counted, so value-losing readers give _LOST; page
# geometry and fields entries that come from PDFium/other rules keep their lengths.
# Cross-checked against main bfcf512 on all 9 cases in both orders (all identical).
_REF_PLACE_EXPECTED = {
    "AcroForm_Fields_twice": (1, 1, True, 1, True, "LimitUncheckedError"),
    "annot_AP": (2, 1, True, 0, True, "LimitUncheckedError"),
    "catalog_AcroForm_twice": (1, 1, True, 1, True, "LimitUncheckedError"),
    "field_Kids_twice": (0, 0, False, 1, True, "ok"),
    "page_Contents": (1, 0, True, 0, True, "LimitUncheckedError"),
    "page_Resources": (0, 0, True, 0, True, "LimitUncheckedError"),
    "resource_F1_twice": (0, 0, True, 0, True, "LimitUncheckedError"),
    "resource_Font_twice": (0, 0, True, 0, True, "LimitUncheckedError"),
    "resource_Fx_twice": (1, 0, True, 0, True, "LimitUncheckedError"),
}
# Tuples: (paths_len, images_len, ann_is_lost, fld_len, wid_is_lost, limit1_outcome)
# ann_len for non-lost field_Kids_twice is 0 (main gives ()).


@pytest.mark.parametrize("name", _REF_PLACE_NAMES)
@pytest.mark.parametrize("swap", [False, True], ids=["A-then-B", "B-then-A"])
def test_object_dup_key_with_ref_values_keeps_main_answers(name: str, swap: bool):
    data, _kind, _exp, key, _lens, _ps = _place_case(name, swap)
    p_len, i_len, ann_lost, f_len, wid_lost, lim1 = _REF_PLACE_EXPECTED[name]
    lost = LOST  # Unknown(UNREADABLE, "QPDF warns that it mis-read an object of the file")
    ins_u = Unknown(UnknownReason.UNREADABLE, _INS_UNREAD)
    with pdfacts.open(data) as doc:
        paths = pdfacts.paths(doc, 0)
        images = pdfacts.images(doc, 0)
        ann = pdfacts.annotations(doc, 0)
        wid = pdfacts.widgets(doc, 0)
        flds = pdfacts.fields(doc)
        g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert isinstance(paths, tuple) and len(paths) == p_len
        assert isinstance(images, tuple) and len(images) == i_len
        if ann_lost:
            assert ann == lost
        else:
            assert isinstance(ann, tuple) and len(ann) == 0
        assert wid_lost and wid == lost
        if name in _IN_THE_FIELD_TREE_VIEW:
            assert flds == _FIELD_TREE_UNREAD
        else:
            assert isinstance(flds, tuple) and len(flds) == f_len
        assert g2 == lost
        ins = pdfacts.inspect(doc)
        assert ins.objects == ins_u and ins.active_content == ins_u

    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        if lim1 == "LimitUncheckedError":
            with pytest.raises(pdfacts.LimitUncheckedError) as exc:
                pdfacts.paths(doc, 0)
            assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1
        else:
            assert isinstance(pdfacts.paths(doc, 0), tuple)

    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.structure().misread is True
        assert q.active_content().misread is True
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        _ = pdfacts.fields(doc)
        _ = pdfacts.annotations(doc, 0)
        assert _has_dup_warning(list(doc.warnings), key, OBJ_DUP_SENTENCE), doc.warnings


def test_relaxed_warnings_stay_in_document_warnings_including_non_default_last_key():
    # Plain name key in the allowlist with non-default value 2 last: relaxed, and
    # its duplicate warning stays in Document.warnings. (#xx keys are refused now.)
    data = _page_pdf(b"0 0 m 1 0 l S", page_extra=b" /FooBar 1 /FooBar 2")
    with pdfacts.open(data) as doc:
        ins = pdfacts.inspect(doc)
        assert not isinstance(ins.objects, Unknown), ins.objects
        dw = list(doc.warnings)
    rx = re.compile(OBJ_DUP_SENTENCE.format(key="/FooBar"))
    assert any(rx.fullmatch(w) for w in dw), dw


def test_max_forms_per_page_counts_streams_and_still_enforces_limit():
    # Relaxed integer /Rotate duplicate on page: page draws form 7 three times
    # (one path in form): 3 streams counted from construction.
    form = stream(b"1 0 0 rg 0 0 5 5 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]")
    data = _page_pdf(
        b"/Fx Do /Fx Do /Fx Do",
        resources=b"<< /XObject << /Fx 7 0 R >> >>",
        objects={7: form},
        page_body=(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Rotate 0 /Rotate 0"
            b" /Resources << /XObject << /Fx 7 0 R >> >> /Contents 3 0 R >>"
        ),
    )
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.parsed_streams(0) == 3
    finally:
        q.close()

    with pdfacts.open(data, limits=Limits(max_forms_per_page=3)) as doc:
        found = pdfacts.paths(doc, 0)
        assert isinstance(found, tuple) and len(found) == 3, found
        assert all(p.fill_colour == RED for p in found)

    with (
        pdfacts.open(data, limits=Limits(max_forms_per_page=2)) as doc,
        pytest.raises(pdfacts.LimitExceededError) as exc,
    ):
        pdfacts.paths(doc, 0)
    assert exc.value.found == 3


# --- Object-stream forms of the duplicate-key warning ---------------------------------


def _objstm_place(swap: bool, which: str) -> bytes:
    def pair(a: bytes, b: bytes) -> tuple[bytes, bytes]:
        return (b, a) if swap else (a, b)

    if which == "annot_in_objstm":
        v1, v2 = pair(b"[0 0 10 10]", b"[20 20 60 40]")
        objs = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: stream(b""),
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
                b" /Contents 3 0 R /Annots [30 0 R] >>"
            ),
        }
        comp_body = b"<< /Type /Annot /Subtype /Square /Rect " + v1 + b" /Rect " + v2 + b" /F 4 >>"
        compressed = [(30, comp_body)]
        return build_with_object_stream(objs, compressed, {30: 0}, 1)
    if which == "font_in_objstm":
        v1, v2 = pair(b"<< /Differences [65 /A] >>", b"<< /Differences [65 /B] >>")
        objs = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: stream(b"BT /F1 12 Tf (A) Tj ET"),
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /Font << /F1 32 0 R >> >> /Contents 3 0 R >>"
            ),
        }
        comp_body = (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding "
            + v1
            + b" /Encoding "
            + v2
            + b" >>"
        )
        return build_with_object_stream(objs, [(32, comp_body)], {32: 0}, 1)
    if which == "ExtGState_in_objstm":
        objs = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: stream(b"/GS1 gs 1 0 0 rg 10 10 20 20 re f"),
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /ExtGState << /GS1 31 0 R >> >> /Contents 3 0 R >>"
            ),
        }
        comp_body = b"<< /Type /ExtGState /LW 1 /LW 4 >>"
        return build_with_object_stream(objs, [(31, comp_body)], {31: 0}, 1)
    raise ValueError(which)


@pytest.mark.parametrize("which", ["ExtGState_in_objstm"])
@pytest.mark.parametrize("swap", [False, True], ids=["A-then-B", "B-then-A"])
def test_object_stream_dup_key_keeps_main_refusal(which: str, swap: bool):
    # Round 8: object streams never relax (xref type 2, not type 1). Even the
    # integer pair /LW 1 /LW 4 in an ObjStm keeps main's answers (measured on main).
    data = _objstm_place(swap, which)
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        found = q.structure()
        assert found.misread is True, found
        assert q.parsed_streams(0) is None
        # With #243 fresh-view page_uses_pattern on main (3d2f860), the content
        # read does not open ExtGState 31, so main answers False here.
        assert q.page_uses_pattern(0) is False
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        assert pdfacts.annotations(doc, 0) == ()
        ins = pdfacts.inspect(doc)
        assert isinstance(ins.objects, Unknown) and ins.objects.reason is UnknownReason.UNREADABLE
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


@pytest.mark.parametrize("which", ["annot_in_objstm", "font_in_objstm"])
@pytest.mark.parametrize("swap", [False, True], ids=["A-then-B", "B-then-A"])
def test_object_stream_non_int_values_keep_main_refusal(which: str, swap: bool):
    # Expected from construction (array /Rect or dict /Encoding values are outside
    # the integer allowlist) and measured on main e488974 for all 4 cases:
    # glyphs V2 unreadable, inspect().objects Unknown, LimitUncheckedError on
    # limit-1 paths(); annotations Unknown for annot /Rect, () for font /Encoding.
    data = _objstm_place(swap, which)
    # Call order annotations() -> inspect() -> glyphs() verified identical to main e488974.
    with pdfacts.open(data) as doc:
        ann = pdfacts.annotations(doc, 0)
        if which == "annot_in_objstm":
            assert ann == _LOST_V2, ann
        else:
            assert isinstance(ann, tuple) and ann == (), ann
        ins = pdfacts.inspect(doc)
        assert isinstance(ins.objects, Unknown), ins.objects
        g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert g2 == _LOST_V2, g2
        dw = list(doc.warnings)
        assert any("duplicated key" in w for w in dw), dw
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


# --- Kept cases: /Length companions, whole-sentence regex, inline images, ObjStm stream ---


def _length_dup_pdf(first: bytes, second: bytes) -> bytes:
    raw = b"BT /F1 12 Tf (Hi) Tj ET\n"  # 24 bytes
    tail = b" >>\nstream\n" + raw + b"\nendstream"
    s3 = b"<< /Length " + first + b" /Length " + second + tail
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: s3,
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
                b" /Resources << /Font << /F1 6 0 R >> >> /Contents 3 0 R /Annots [5 0 R] >>"
            ),
            5: b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /F 4 >>",
            6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
        1,
    )


def test_wrong_last_Length_expected_endstream_still_misread():
    raw = b"BT /F1 12 Tf (Hi) Tj ET\n"
    assert len(raw) == 24
    data = _length_dup_pdf(str(len(raw)).encode(), b"3")
    with pdfacts.open(data) as doc:
        v2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)  # decodes the content stream first
        ann = pdfacts.annotations(doc, 0)
        dw = list(doc.warnings)
        assert isinstance(v2, Unknown) and v2.reason is UnknownReason.UNREADABLE
        assert ann == LOST, ann
        assert _has_dup_warning(dw, b"/Length", OBJ_DUP_SENTENCE)
        assert any(w.endswith("): expected endstream") for w in dw), dw
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        q.page_content_text(0, 100)
        assert q.misread() is True
        assert q.lost_a_value() is True
        assert q.structure().misread is True
        assert q.parsed_streams(0) is None
    finally:
        q.close()


def test_null_last_Length_lacks_Length_key_still_misread():
    raw = b"BT /F1 12 Tf (Hi) Tj ET\n"
    data = _length_dup_pdf(str(len(raw)).encode(), b"null")
    with pdfacts.open(data) as doc:
        v2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)  # decodes the content stream first
        ann = pdfacts.annotations(doc, 0)
        dw = list(doc.warnings)
        assert isinstance(v2, Unknown) and v2.reason is UnknownReason.UNREADABLE
        assert ann == LOST, ann
        assert _has_dup_warning(dw, b"/Length", OBJ_DUP_SENTENCE)
        assert any(w.endswith("): stream dictionary lacks /Length key") for w in dw), dw
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        q.page_content_text(0, 100)
        assert q.misread() is True
        assert q.lost_a_value() is True
        assert q.structure().misread is True
    finally:
        q.close()


def test_dup_key_warning_regex_matches_whole_sentence_only():
    ok_plain = (
        "stream <input> (object 6 0, offset 236): dictionary has duplicated key /K; "
        "last occurrence overrides earlier ones"
    )
    ok_objstm = (
        "stream <input> object stream 7 (object 6 0, offset 6): dictionary has duplicated key /K; "
        "last occurrence overrides earlier ones"
    )
    ok_key_space = (
        "stream <input> (object 6 0, offset 10): dictionary has duplicated key /Foo Bar; "
        "last occurrence overrides earlier ones"
    )
    # Sentence shape (fullmatch) is separate from the raw-bytes key/value check
    # _DupKeyRules applies per object in a real file.
    ok_no_prefix = ok_plain.removeprefix("stream <input> ")
    for good in (ok_plain, ok_key_space):
        assert qpdf_backend._DUP_KEY_OBJECT.fullmatch(good) is not None

    not_dup_sentence = [
        ok_objstm,
        ok_no_prefix,
        "note: " + ok_plain,
        ok_plain + " and another warning",
        ok_plain + ", expected endstream",
        ok_plain.replace("dictionary has duplicated", "dictionary may have duplicated"),
        "stream <input> (object 6 0, offset 286): expected endstream",
        "stream <input> (object 6 0, offset 233): stream dictionary lacks /Length key",
        "stream <input> (object 5 0, offset 20): name with stray # will not work with PDF >= 1.2",
    ]
    for msg in not_dup_sentence:
        assert qpdf_backend._DUP_KEY_OBJECT.fullmatch(msg) is None, msg

    # DOTALL: a key containing decoded LF (#0A) still matches whole, greedy key
    # group splitting at the last fixed suffix.
    lf_msg = (
        "stream <input> (object 6 0, offset 10): dictionary has duplicated key /X\n; "
        "last occurrence overrides earlier ones"
    )
    m = qpdf_backend._DUP_KEY_OBJECT.fullmatch(lf_msg)
    assert m is not None and m.group(4) == "X\n"

    # Content-form and trailer-form warnings never matched _MISREAD (unchanged).
    content_msg = (
        "content stream objects stream 4 0 (content, offset 6): dictionary has duplicated key /K;"
        " last occurrence overrides earlier ones"
    )
    trailer_msg = (
        "stream <input> (trailer, offset 408): dictionary has duplicated key /Size;"
        " last occurrence overrides earlier ones"
    )
    assert qpdf_backend._MISREAD.search(content_msg) is None
    assert qpdf_backend._MISREAD.search(trailer_msg) is None
    # Content-form warnings never match the object form either.
    assert qpdf_backend._DUP_KEY_OBJECT.fullmatch(content_msg) is None
    assert (
        qpdf_backend._DUP_KEY_OBJECT.fullmatch(
            "content stream unrelated text(content, offset 9): dictionary has duplicated key"
            " /K; last occurrence overrides earlier ones"
        )
        is None
    )


def test_trailer_size_dup_key_unchanged_not_counted_misread():
    base = _page_pdf(b"0 0 m 10 0 l S")
    for pair in (b"/Size 5 /Size 5", b"/Size 5 /Size 99", b"/Size 99 /Size 5"):
        data = re.sub(
            rb"<< /Size (\d+) /Root 1 0 R >>",
            rb"<< " + pair + rb" /Root 1 0 R >>",
            base,
            count=1,
        )
        with pdfacts.open(data) as doc:
            dw = list(doc.warnings)
            assert any("(trailer, offset " in w and "duplicated key /Size" in w for w in dw), dw
        q = qpdf_backend.QpdfDocument.open(data, None)
        try:
            assert q.misread() is False
            assert q.lost_a_value() is False
            assert q.structure().misread is False
            assert q.parsed_streams(0) == 0
        finally:
            q.close()


def _pattern_page_with_content(content: bytes, extra=None, resources: bytes | None = None) -> bytes:
    objects = {5: _CELL, **(extra or {})}
    return _page_pdf(
        content,
        resources=resources or b"<< /Pattern << /P0 5 0 R >> /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", **objects},
    )


_PC = b"q /Pattern cs /P0 scn 10 10 30 30 re f Q 1 0 0 rg 100 10 30 30 re f "


@pytest.mark.parametrize(
    "hdr",
    [
        pytest.param(b"/W 4 /W 2", id="W-twice"),
        pytest.param(b"/Width 4 /Width 2", id="Width-twice"),
        pytest.param(b"/W 2 /Width 4", id="W-and-Width"),
        pytest.param(b"/#57 4 /#57 2", id="escaped-W-twice"),
    ],
)
def test_inline_image_header_written_twice_colours_stay_as_today(hdr: bytes):
    ii = b"BI " + hdr + b" /H 1 /CS /G /BPC 8 ID \x00\x00\x00\x00 EI "
    # Without a pattern colour, the page's red fill is known as today.
    data_plain = _page_pdf(b"1 0 0 rg 100 10 30 30 re f " + ii)
    with pdfacts.open(data_plain) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and [x.fill_colour for x in p] == [RED], p
    # Where a pattern colour is set, inline image makes colours unknown as today.
    data_pat = _pattern_page_with_content(_PC + ii)
    with pdfacts.open(data_pat) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and len(p) == 2, p
        assert [x.fill_colour for x in p] == [UNPAIRED_FILL_UNKNOWN, UNPAIRED_FILL_UNKNOWN], p


def test_stream_object_body_inside_object_stream_still_cannot_count():
    # Object 21 is an entry of object stream 7 whose body is a stream object.
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
                b" /Contents [20 0 R 21 0 R 22 0 R]"
                b" /Resources << /Pattern << /P0 5 0 R >> >> >>"
            ),
            5: _CELL,
            20: stream(b"q /Pattern cs /P0 scn Q 0.749 g"),
            22: stream(b"10 10 50 50 re f"),
        },
        [(21, stream(b"/Pattern cs /P0 scn"))],
        {21: 0},
        1,
    )
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.parsed_streams(0) is None
        assert q.page_uses_pattern(0) is None
        assert q.page_painted(0, 10) is None
    finally:
        q.close()


# --- Content-stream duplicate keys (item 2) --------------------------------------------


def _bdc_text_pdf(bdc_dict: bytes, *, parts: int = 1) -> bytes:
    content = b"BT /F1 12 Tf /OC " + bdc_dict + b" BDC (Hi) Tj EMC ET"
    resources = b"<< /Font << /F1 6 0 R >> >>"
    f6 = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    if parts == 1:
        return _page_pdf(content, resources=resources, objects={6: f6})
    half = len(content) // 2
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            20: stream(content[:half]),
            21: stream(content[half:]),
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources "
                + resources
                + b" /Contents [20 0 R 21 0 R] >>"
            ),
            6: f6,
        },
        1,
    )


@pytest.mark.parametrize("parts", [1, 2], ids=["one-stream", "two-streams"])
@pytest.mark.parametrize("order", [b"/K 1 /K 2", b"/K 2 /K 1"], ids=["1-then-2", "2-then-1"])
def test_bdc_content_dup_key_keeps_main_text_refusal(order: bytes, parts: int):
    # Round 8: content-stream BDC dictionaries never relax. Main gives V2/V3
    # unreadable "QPDF warns while it reads the content" (measured on main).
    data = _bdc_text_pdf(b"<< " + order + b" >>", parts=parts)
    warn_c = Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content")
    with pdfacts.open(data) as doc:
        for rules in (TextRules.V2, TextRules.V3):
            g = pdfacts.glyphs(doc, 0, rules=rules)
            assert g == warn_c, (rules, g)
        words = pdfacts.words(doc, 0, rules=TextRules.V2)
        assert words == warn_c, words
        dw = list(doc.warnings)
        # Main: content of one stream warns into the main view; a joined scratch
        # stream of two parts is not collected into Document.warnings on main.
        if parts == 1:
            assert _has_dup_warning(dw, b"/K", CONTENT_DUP_SENTENCE), dw
        else:
            assert not _has_bdc_dup_warning(dw), dw


@pytest.mark.parametrize("parts", [1, 2], ids=["one-stream", "two-streams"])
@pytest.mark.parametrize("order", [b"/K 1 /K 2", b"/K 2 /K 1"], ids=["1-then-2", "2-then-1"])
def test_bdc_content_dup_key_colours_keep_main_answer(order: bytes, parts: int):
    if parts == 1:
        data = _pattern_page_with_content(_PC + b"/OC << " + order + b" >> BDC q Q EMC")
    else:
        data = build(
            {
                1: b"<< /Type /Catalog /Pages 2 0 R >>",
                2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
                5: _CELL,
                20: stream(_PC),
                21: stream(b"/OC << " + order + b" >> BDC q Q EMC"),
                4: (
                    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
                    b" /Resources << /Pattern << /P0 5 0 R >> >> /Contents [20 0 R 21 0 R] >>"
                ),
            },
            1,
        )
    # Round 8: BDC duplicate-key warning in content keeps colours unread as main.
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.page_painted(0, 10) is None
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and [x.fill_colour for x in p] == [
            UNPAIRED_FILL_UNKNOWN,
            UNPAIRED_FILL_UNKNOWN,
        ], p


@pytest.mark.parametrize("pair", [b"1 2", b"2 1"], ids=["1-2", "2-1"])
def test_qpdffake_non_name_warning_still_counts(pair: bytes):
    data = _bdc_text_pdf(b"<< " + pair + b" >>")
    with pdfacts.open(data) as doc:
        for rules in (TextRules.V2, TextRules.V3):
            g = pdfacts.glyphs(doc, 0, rules=rules)
            assert g == Unknown(
                UnknownReason.UNREADABLE, "QPDF warns while it reads the content"
            ), g
        dw = list(doc.warnings)
        assert any("expected dictionary key but found non-name object" in w for w in dw), dw

    # Colours: QPDFFake warning while reading content also still makes colours unknown.
    pat_data = _pattern_page_with_content(_PC + b"/OC << " + pair + b" >> BDC q Q EMC")
    q = qpdf_backend.QpdfDocument.open(pat_data, None)
    try:
        assert q.page_painted(0, 10) is None
    finally:
        q.close()
    with pdfacts.open(pat_data) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and len(p) == 2
        assert all(isinstance(x.fill_colour, Unknown) for x in p), p


# --- PDFium-blind places (item 4): same mis-read rule, existing handling unchanged ------


def test_pdfium_blind_inline_page_in_Kids_handling_unchanged():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: (
                b"<< /Type /Pages /Kids [<< /Type /Page /Parent 2 0 R"
                b" /MediaBox [0 0 100 100] /MediaBox [0 0 200 200] /Resources << >>"
                b" /Contents 3 0 R >>] /Count 1 >>"
            ),
            3: stream(b"0 0 m 10 0 l S"),
        },
        1,
    )
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        q.page_count()
        # /MediaBox values are arrays -> outside integer allowlist: main's flags
        # stay True (measured on main e488974: lost_a_value True, misread True).
        assert q.lost_a_value() is True
        assert q.misread() is True, q.warnings()
        # Existing check: QPDF converted the direct kid, so page objects are not as written.
        with pytest.raises(EngineFailure):
            q.parsed_streams(0)
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        ann = pdfacts.annotations(doc, 0)
        assert isinstance(ann, Unknown)
        dw = list(doc.warnings)
        assert any("duplicated key /MediaBox" in w for w in dw)


@pytest.mark.parametrize("swap", [False, True], ids=["Square-then-Text", "Text-then-Square"])
def test_pdfium_blind_indirect_annot_subtype_name_values_keep_main_refusal(swap: bool):
    # /Subtype values are names -> outside integer allowlist: main's refusal
    # (measured on main e488974: annotations Unknown unreadable in both orders,
    # /Subtype duplicate warning still in Document.warnings).
    first, last = (b"/Text", b"/Square") if swap else (b"/Square", b"/Text")
    a5 = b"<< /Type /Annot /Subtype " + first + b" /Subtype " + last + b" /Rect [0 0 10 10] /F 4 >>"
    data = _page_pdf(b"", page_extra=b" /Annots [5 0 R]", objects={5: a5})
    with pdfacts.open(data) as doc:
        ann = pdfacts.annotations(doc, 0)
        assert ann == _LOST_V2, ann
        assert _has_dup_warning(list(doc.warnings), b"/Subtype", OBJ_DUP_SENTENCE)


@pytest.mark.parametrize("swap", [False, True], ids=["Tx-then-Btn", "Btn-then-Tx"])
def test_pdfium_blind_inline_field_dict_existing_fields_unchanged(swap: bool):
    v1, v2 = (b"/Tx", b"/Btn") if not swap else (b"/Btn", b"/Tx")
    t1, t2 = (b"inlineF", b"inlineF2") if not swap else (b"inlineF2", b"inlineF")
    inner = b"<< /FT " + v1 + b" /FT " + v2 + b" /T (" + t1 + b") /T (" + t2 + b") >>"
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [" + inner + b"] >> >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: stream(b"0 0 m 10 0 l S"),
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100]"
                b" /Resources << >> /Contents 3 0 R >>"
            ),
        },
        1,
    )
    with pdfacts.open(data) as doc:
        # The duplicated /FT and /T are mis-read while the tree is built (#251).
        assert pdfacts.fields(doc) == _FIELD_TREE_UNREAD
        q_dw = list(doc.warnings)
        assert _has_dup_warning(q_dw, b"/FT", OBJ_DUP_SENTENCE)
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        _ = q.field_tree()
        # /T values are literal strings (outside allowlist): main keeps the loss
        # flag while PDFium's blind field entries above are unchanged (main e488974).
        assert q.lost_a_value() is True and q.misread() is True, q.warnings()
    finally:
        q.close()


# --- Encryption dictionary (Step 1b) ---------------------------------------------------

_RC4_PAD = bytes(
    [
        0x28,
        0xBF,
        0x4E,
        0x5E,
        0x4E,
        0x75,
        0x8A,
        0x41,
        0x64,
        0x00,
        0x4E,
        0x56,
        0xFF,
        0xFA,
        0x01,
        0x08,
        0x2E,
        0x2E,
        0x00,
        0xB6,
        0xD0,
        0x68,
        0x3E,
        0x80,
        0x2F,
        0x0C,
        0xA9,
        0xFE,
        0x64,
        0x53,
        0x69,
        0x7A,
    ]
)
_ENC_USER_PW = "u"
_ENC_TEXTS = ("AlphaText", "BetaText")


def _rc4(key: bytes, data: bytes) -> bytes:
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 0xFF
        s[i], s[j] = s[j], s[i]
    i = j = 0
    out = bytearray()
    for b in data:
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
        out.append(b ^ s[(s[i] + s[j]) & 0xFF])
    return bytes(out)


def _pdf_tokens(b: bytes) -> list[bytes]:
    toks: list[bytes] = []
    i, n = 0, len(b)
    ws = b" \t\r\n\f\x00"
    while i < n:
        while i < n and b[i] in ws:
            i += 1
        if i >= n:
            break
        start = i
        if b[i : i + 2] == b"<<":
            depth = 0
            while i < n:
                if b[i : i + 2] == b"<<":
                    depth += 1
                    i += 2
                    continue
                if b[i : i + 2] == b">>":
                    depth -= 1
                    i += 2
                    if depth == 0:
                        break
                    continue
                i += 1
            toks.append(b[start:i])
        elif b[i : i + 1] == b"<":
            i = b.index(b">", i) + 1
            toks.append(b[start:i])
        elif b[i : i + 1] == b"(":
            depth = 1
            i += 1
            while i < n and depth:
                c = b[i]
                if c == 0x5C:
                    i += 2
                    continue
                if c == 0x28:
                    depth += 1
                elif c == 0x29:
                    depth -= 1
                i += 1
            toks.append(b[start:i])
        elif b[i : i + 1] == b"[":
            i = b.index(b"]", i) + 1
            toks.append(b[start:i])
        elif b[i : i + 1] == b"/":
            i += 1
            while i < n and b[i] not in ws + b"/<>[]()":
                i += 1
            toks.append(b[start:i])
        else:
            while i < n and b[i] not in ws + b"/<>[]()":
                i += 1
            toks.append(b[start:i])
    return toks


def _pairs(d: bytes) -> list[tuple[bytes, bytes]]:
    toks = _pdf_tokens(d.strip()[2:-2])
    return [(toks[i], toks[i + 1]) for i in range(0, len(toks), 2)]


def _unpairs(pairs) -> bytes:
    return b"<< " + b" ".join(k + b" " + v for k, v in pairs) + b" >>"


@lru_cache(maxsize=1)
def _encrypt_template():
    contents = [b"BT /F1 24 Tf 10 100 Td (" + t.encode("ascii") + b") Tj ET\n" for t in _ENC_TEXTS]
    plain = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /Font << /F1 7 0 R >> >> /Contents 4 0 R >>"
            ),
            4: stream(contents[0]),
            5: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /Font << /F1 7 0 R >> >> /Contents 6 0 R >>"
            ),
            6: stream(contents[1]),
            7: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
        1,
    )
    enc = encrypt(
        plain,
        user=_ENC_USER_PW,
        owner="owner",
        R=4,
        aes=False,
        metadata=False,
        object_streams=False,
        compress=False,
    )
    xs = int(enc[enc.rindex(b"startxref") :].split()[1])
    lines = enc[xs:].split(b"\n")
    count = int(lines[1].split()[1])
    offsets = {}
    for i in range(count):
        off_s, _g, kind = lines[2 + i].split()
        if kind == b"n":
            offsets[i] = int(off_s)
    ordered = sorted(offsets.items(), key=lambda kv: kv[1])
    bodies = {}
    for idx, (num, off) in enumerate(ordered):
        end_off = ordered[idx + 1][1] if idx + 1 < len(ordered) else xs
        chunk = enc[off:end_off]
        hdr = b"%d 0 obj\n" % num
        assert chunk.startswith(hdr)
        bodies[num] = chunk[len(hdr) : chunk.rindex(b"endobj")].rstrip(b"\r\n")
    tbytes = enc[enc.rindex(b"trailer") :]
    id_tok = re.search(rb"/ID\s*(\[[^\]]*\])", tbytes).group(1)
    en_num = int(re.search(rb"/Encrypt\s+(\d+)\s+0\s+R", tbytes).group(1))
    root_num = int(re.search(rb"/Root\s+(\d+)\s+0\s+R", tbytes).group(1))
    pairs = _pairs(bodies[en_num])
    orig_map = dict(pairs)
    id0 = bytes.fromhex(id_tok.split(b"<")[1].split(b">")[0].decode("ascii"))
    key_len = int(orig_map[b"/Length"]) // 8
    md5_in = (
        (_ENC_USER_PW.encode("latin1") + _RC4_PAD)[:32]
        + bytes.fromhex(orig_map[b"/O"][1:-1].decode("ascii"))
        + struct.pack("<i", int(orig_map[b"/P"]))
        + id0
        + b"\xff\xff\xff\xff"
    )
    h = hashlib.md5(md5_in).digest()
    for _ in range(50):
        h = hashlib.md5(h[:key_len]).digest()
    file_key = h[:key_len]

    def wrong_for(k: bytes) -> bytes:
        if k in (b"/O", b"/U"):
            raw = bytes.fromhex(orig_map[k][1:-1].decode("ascii"))
            return b"<" + bytes(b ^ 0xFF for b in raw).hex().encode("ascii") + b">"
        return {
            b"/V": b"2",
            b"/R": b"2",
            b"/P": str(int(orig_map[b"/P"]) + 4).encode("ascii"),
            b"/Length": b"40",
            b"/Filter": b"/Other",
            b"/StmF": b"/Identity",
            b"/StrF": b"/Identity",
            b"/CFM": b"/None",
        }[k]

    return {
        "bodies": bodies,
        "pairs": pairs,
        "en_num": en_num,
        "root_num": root_num,
        "id_tok": id_tok,
        "file_key": file_key,
        "orig_map": orig_map,
        "wrong_for": wrong_for,
    }


def _encrypt_body_for(key: bytes, order: str) -> bytes:
    t = _encrypt_template()
    if key == b"/CFM":
        out_p = []
        for k, v in t["pairs"]:
            if k != b"/CF":
                out_p.append((k, v))
                continue
            cf_out = []
            for ck, cv in _pairs(v):
                if ck != b"/StdCF":
                    cf_out.append((ck, cv))
                    continue
                inner = []
                for ik, iv in _pairs(cv):
                    if ik != b"/CFM":
                        inner.append((ik, iv))
                        continue
                    right = dict(_pairs(dict(_pairs(v))[b"/StdCF"]))[b"/CFM"]
                    wrong = t["wrong_for"](b"/CFM")
                    seq = (right, wrong) if order == "right_then_wrong" else (wrong, right)
                    inner.append((b"/CFM", seq[0]))
                    inner.append((b"/CFM", seq[1]))
                cf_out.append((ck, _unpairs(inner)))
            out_p.append((k, _unpairs(cf_out)))
        return _unpairs(out_p)
    rv = t["orig_map"][key]
    wv = t["wrong_for"](key)
    seq = (rv, wv) if order == "right_then_wrong" else (wv, rv)
    out = []
    for k, v in t["pairs"]:
        if k == key:
            out.append((k, seq[0]))
            out.append((k, seq[1]))
        else:
            out.append((k, v))
    return _unpairs(out)


def _pack_encrypt(data_body: bytes, placement: str) -> bytes:
    t = _encrypt_template()
    bodies = dict(t["bodies"])
    bodies[t["en_num"]] = data_body
    en_num, root, id_tok = t["en_num"], t["root_num"], t["id_tok"]
    if placement == "indirect":
        out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
        offsets = {}
        for num in sorted(bodies):
            offsets[num] = len(out)
            out += b"%d 0 obj\n%s\nendobj\n" % (num, bodies[num])
        size = max(bodies) + 1
        xref_at = len(out)
        out += b"xref\n0 %d\n" % size + b"0000000000 65535 f \n"
        for num in range(1, size):
            out += (
                b"%010d 00000 n \n" % offsets[num] if num in offsets else b"0000000000 65535 f \n"
            )
        out += b"trailer\n<< /Size %d /Root %d 0 R /ID %s /Encrypt %d 0 R >>\n" % (
            size,
            root,
            id_tok,
            en_num,
        )
        out += b"startxref\n%d\n%%%%EOF\n" % xref_at
        return bytes(out)
    # ObjStm placement: plaintext ObjStm so QPDF can bootstrap /Encrypt from it (measured Step 1b).
    objstm_num, xref_num = max(bodies) + 10, max(bodies) + 11
    head = b"%d 0 " % en_num
    payload = head + data_body + b" "
    out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for num in sorted(bodies):
        if num == en_num:
            continue
        offsets[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, bodies[num])
    offsets[objstm_num] = len(out)
    out += (
        b"%d 0 obj\n<< /Type /ObjStm /N 1 /First %d /Length %d >>\nstream\n%s\nendstream\nendobj\n"
        % (objstm_num, len(head), len(payload), payload)
    )
    offsets[xref_num] = len(out)
    size = xref_num + 1
    rows = []
    for num in range(size):
        if num == 0 or (num not in offsets and num != en_num):
            rows.append(bytes([0]) + struct.pack(">I", 0) + struct.pack(">H", 65535))
        elif num in offsets:
            rows.append(bytes([1]) + struct.pack(">I", offsets[num]) + struct.pack(">H", 0))
        else:
            rows.append(bytes([2]) + struct.pack(">I", objstm_num) + struct.pack(">H", 0))
    raw_table = b"".join(rows)
    xd = b"<< /Type /XRef /Size %d /W [1 4 2] /Length %d /Root %d 0 R /ID %s /Encrypt %d 0 R >>" % (
        size,
        len(raw_table),
        root,
        id_tok,
        en_num,
    )
    out += b"%d 0 obj\n%s\nstream\n%s\nendstream\nendobj\n" % (xref_num, xd, raw_table)
    out += b"startxref\n%d\n%%%%EOF\n" % offsets[xref_num]
    return bytes(out)


# Keys where both engines take the last value and agree on (opens, page count, text).
# Only /R, /P, /Length have plain integer values in the narrow integer allowlist;
# /O and /U are hex strings and /Filter names /Standard (all outside; tested below).
_RELAXED_ENC_KEYS = ["/R", "/P", "/Length"]


def _assert_encrypted_pages_known(data: bytes):
    with pdfacts.open(data, password=_ENC_USER_PW) as doc:
        assert doc.page_count == 2
        for idx, text in enumerate(_ENC_TEXTS):
            v1 = pdfacts.glyphs(doc, idx, rules=TextRules.V1)
            assert isinstance(v1, tuple), v1
            assert "".join(g.text for g in v1) == text, [g.text for g in v1]
        v2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert isinstance(v2, tuple), v2
        assert isinstance(pdfacts.annotations(doc, 0), tuple)
        assert isinstance(pdfacts.widgets(doc, 0), tuple)
        ins = pdfacts.inspect(doc)
        assert not isinstance(ins.objects, Unknown), ins.objects


@pytest.mark.parametrize("key", _RELAXED_ENC_KEYS)
@pytest.mark.parametrize("placement", ["indirect", "objstm"])
def test_encrypt_dup_key_only_uncompressed_relaxed(key: str, placement: str):
    order = "right_then_wrong" if key == "/Length" else "wrong_then_right"
    body = _encrypt_body_for(key.encode(), order)
    data = _pack_encrypt(body, placement)
    if placement == "indirect":
        _assert_encrypted_pages_known(data)
        q = qpdf_backend.QpdfDocument.open(data, _ENC_USER_PW)
        try:
            assert q.misread() is False, q.warnings()
            assert q.lost_a_value() is False, q.warnings()
            assert q.structure().misread is False
        finally:
            q.close()
    else:
        # Round 8: /Encrypt in an ObjStm is never relaxed. Main's answers on
        # QpdfDocument (measured on main): misread and lost_a_value True,
        # structure misread True, parsed_streams None, LimitUncheckedError on limit 2.
        q = qpdf_backend.QpdfDocument.open(data, _ENC_USER_PW)
        try:
            q.page_count()
            assert q.structure().misread is True
            assert q.misread() is True, q.warnings()
            assert q.lost_a_value() is True, q.warnings()
            assert q.parsed_streams(0) is None
            ws = q.warnings()
            assert _has_dup_warning(ws, key.encode(), OBJ_DUP_SENTENCE), ws
        finally:
            q.close()
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            with pdfacts.open(
                data, password=_ENC_USER_PW, limits=Limits(max_forms_per_page=2)
            ) as doc:
                pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 2

    # Item 5 for indirect placement: warning stays in Document.warnings even after relaxation.
    if placement == "indirect":
        with pdfacts.open(data, password=_ENC_USER_PW) as doc:
            assert _has_dup_warning(list(doc.warnings), key.encode(), OBJ_DUP_SENTENCE)


@pytest.mark.parametrize("key", _RELAXED_ENC_KEYS)
def test_encrypt_dup_key_wrong_last_both_take_wrong(key: str):
    # Wrong value last: both engines take wrong value (measured Step 1b).
    data = _pack_encrypt(_encrypt_body_for(key.encode(), "right_then_wrong"), "indirect")
    if key == "/Length":
        # Outer /Length 40 last is masked by /CF /StdCF /Length 16: still decrypts exactly.
        _assert_encrypted_pages_known(data)
    else:
        with pytest.raises(pdfacts.PasswordRequiredError):
            pdfacts.open(data, password=_ENC_USER_PW)


# Keys where the engines differ on at least one measured value pair: warnings on /Encrypt kept.
_KEPT_ENC_KEYS = ["/V", "/StmF", "/StrF", "/CFM"]


@pytest.mark.parametrize("key", _KEPT_ENC_KEYS)
@pytest.mark.parametrize("placement", ["indirect", "objstm"])
@pytest.mark.parametrize(
    "order", ["wrong_then_right", "right_then_wrong"], ids=["right-last", "wrong-last"]
)
def test_encrypt_dup_key_kept_on_encrypt_object(key: str, placement: str, order: str):
    data = _pack_encrypt(_encrypt_body_for(key.encode(), order), placement)

    try:
        q = qpdf_backend.QpdfDocument.open(data, _ENC_USER_PW)
    except EngineFailure:
        # On /V wrong-last QPDF itself refuses the password (Step 1b).
        assert key == "/V" and order == "right_then_wrong"
        return
    try:
        _ = q.structure()
        assert q.misread() is True, q.warnings()
        assert q.lost_a_value() is True, q.warnings()
        assert q.structure().misread is True
    finally:
        q.close()


# --- Scope (b): byte 0x0B token-level rule ---------------------------------------------


_VTAB = b"\x0b"

_VTAB_STRING_PIECES = [
    pytest.param(b"BT /F1 12 Tf (A\x0bB) Tj ET", id="Tj-literal"),
    pytest.param(b"BT /F1 12 Tf [(L) -20 (A\x0bB) (R)] TJ ET", id="TJ-literal"),
    pytest.param(b"BT /F1 12 Tf (A\x0bB) ' ET", id="quote-single"),
    pytest.param(b'BT /F1 12 Tf 0 0 (A\x0bB) " ET', id="quote-double"),
    pytest.param(b"BT /F1 12 Tf (A\\\x0bB) Tj ET", id="after-backslash"),
    pytest.param(b"BT /F1 12 Tf (X (A\x0bB) Y) Tj ET", id="nested-outer"),
    pytest.param(b"BT /F1 12 Tf ((P (Q (A\x0bB)))) Tj ET", id="nested-deep"),
    pytest.param(b"BT /F1 12 Tf <41\x0b42> Tj ET", id="hex-raw-vtab"),
    pytest.param(b"BT /F1 12 Tf <41 \x0b 42> Tj ET", id="hex-spaces-vtab"),
    pytest.param(b"BT /F1 12 Tf [<41\x0b42> -10 <43\x0b44>] TJ ET", id="TJ-hex"),
    pytest.param(b"BT /F1 12 Tf ((A\x0bB)) ' ET", id="single-quote-nested"),
    pytest.param(b"BT /F1 12 Tf (A\x0bB) Tj (C\x0bD) Tj ET", id="two-literals"),
    pytest.param(b"BT /F1 12 Tf (\\(A\x0bB\\)) Tj ET", id="escaped-parens-inside"),
]


@pytest.mark.parametrize("piece", _VTAB_STRING_PIECES)
def test_vtab_inside_string_token_colours_known(piece: bytes):
    assert _VTAB in piece  # construction really puts a raw 0x0B byte in the file
    data = _pattern_page_with_content(_PC + piece)
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        painted = q.page_painted(0, 10)
        assert painted is not None and len(painted) == 2
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and len(p) == 2, p
        assert [x.fill_colour for x in p] == [PATTERN_FILL_UNKNOWN, RED], p


def test_vtab_in_form_string_colours_known():
    form = stream(
        b"BT /F1 12 Tf (A\x0bB) Tj ET 0 0 1 rg 50 10 20 20 re f",
        b"/Type /XObject /Subtype /Form /BBox [0 0 200 200] /Resources << /Font << /F1 6 0 R >> >>",
    )
    data = _pattern_page_with_content(
        b"q /Pattern cs /P0 scn 10 10 30 30 re f Q /Fx Do 1 0 0 rg 150 10 20 20 re f",
        extra={7: form},
        resources=(
            b"<< /Pattern << /P0 5 0 R >> /XObject << /Fx 7 0 R >> /Font << /F1 6 0 R >> >>"
        ),
    )
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.page_painted(0, 10) is not None
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and len(p) == 3, p
        assert [x.fill_colour for x in p] == [PATTERN_FILL_UNKNOWN, BLUE, RED], p


def test_vtab_per_stream_in_forms_outside_string_still_refuses():
    # Page stream has 0x0B inside a string (relaxed); form stream has 0x0B OUTSIDE a string.
    form = stream(
        b"BT\x0b/F1 12 Tf (AB) Tj ET 0 0 1 rg 50 10 20 20 re f",
        b"/Type /XObject /Subtype /Form /BBox [0 0 200 200] /Resources << /Font << /F1 6 0 R >> >>",
    )
    data = _pattern_page_with_content(
        b"BT /F1 12 Tf (A\x0bB) Tj ET " + _PC + b"/Fx Do",
        extra={7: form},
        resources=(
            b"<< /Pattern << /P0 5 0 R >> /XObject << /Fx 7 0 R >> /Font << /F1 6 0 R >> >>"
        ),
    )
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.page_painted(0, 10) is None
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and p
        assert all(x.fill_colour == UNPAIRED_FILL_UNKNOWN for x in p), p


@pytest.mark.parametrize("order", [0, 1], ids=["string-part-first", "string-part-last"])
def test_vtab_in_joined_content_streams_string_colours_known(order: int):
    s1 = stream(b"BT /F1 12 Tf (A\x0bB) Tj ET")
    s2 = stream(_PC)
    parts = [20, 21] if order == 0 else [21, 20]
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
                b" /Resources << /Pattern << /P0 5 0 R >> /Font << /F1 6 0 R >> >> /Contents ["
                + b" ".join(b"%d 0 R" % n for n in parts)
                + b"] >>"
            ),
            5: _CELL,
            6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            20: s1,
            21: s2,
        },
        1,
    )
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.page_painted(0, 10) is not None
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and len(p) == 2, p
        assert [x.fill_colour for x in p] == [PATTERN_FILL_UNKNOWN, RED], p


@pytest.mark.parametrize(
    "snippet",
    [
        pytest.param(b"BT /F1 12 Tf [(L)\x0b(R)] TJ ET", id="between-TJ-elems-next-to-paren"),
        pytest.param(b"BT\x0b/F1 12 Tf (AB) Tj ET", id="between-BT-and-slash"),
        pytest.param(b"BT /F1 12 Tf (A) Tj\x0b(B) Tj ET", id="between-two-shows"),
    ],
)
def test_vtab_outside_string_keeps_rule_even_next_to_delimiters(snippet: bytes):
    data = _pattern_page_with_content(_PC + snippet)
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.page_painted(0, 10) is None
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and p
        assert all(x.fill_colour == UNPAIRED_FILL_UNKNOWN for x in p), p


def test_vtab_between_digits_gives_unknown_paths_on_m():
    # 0\x0b0 before m: QPDF takes 0x0B for white space and reads `0 0 m`, PDFium
    # does not. Rendered with PDFium 161.0.8216.0 this draws only the page's two
    # _PC rectangles, pixel-identical to _PC alone (clean `0 0 m 40 0 l S` draws
    # a third path instead). In the operand scan's copy 0x0B is replaced by
    # non-white-space 0x01, so m reaches the scan without its two numbers.
    data = _pattern_page_with_content(_PC + b"0\x0b0 m 40 0 l S")
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.page_painted(0, 10) is None
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        found = pdfacts.paths(doc, 0)
        images = pdfacts.images(doc, 0)
    assert found == Unknown(UnknownReason.INVALID, "m with operands ISO 32000-1 does not allow"), (
        found
    )
    assert isinstance(images, tuple), images


@pytest.mark.parametrize(
    "img_byte", [b"\x0b", b"\x00"], ids=["vtab-in-image-data", "clean-image-data"]
)
def test_vtab_with_inline_image_colours_stay_unknown(img_byte: bytes):
    # Both with 0x0B in image data and with clean image data: string 0x0B being relaxed
    # must not relax inline images (nor 0x0B outside strings in image data).
    ii = b"BI /W 1 /H 1 /CS /G /BPC 8 ID " + img_byte + b" EI "
    data = _pattern_page_with_content(b"BT /F1 12 Tf (A\x0bB) Tj ET " + _PC + ii)
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.page_painted(0, 10) is None
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and len(p) == 2, p
        assert [x.fill_colour for x in p] == [UNPAIRED_FILL_UNKNOWN, UNPAIRED_FILL_UNKNOWN], p


def test_text_readers_do_not_change_on_vtab_string():
    # Expected per the text rules for code 11 in a Helvetica font whose metrics have no width 11:
    # V1 keeps PDFium's per-character answers; V2/V3 do not read the width of code 11.
    data = _page_pdf(
        b"BT /F1 12 Tf (A\x0bB) Tj ET",
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    with pdfacts.open(data) as doc:
        v1 = pdfacts.glyphs(doc, 0, rules=TextRules.V1)
        assert isinstance(v1, tuple)
        assert [g.text for g in v1] == [
            "A",
            Unknown(UnknownReason.UNREADABLE, "PDFium finds no character for a code"),
            "B",
        ]
        for rules in (TextRules.V2, TextRules.V3):
            g = pdfacts.glyphs(doc, 0, rules=rules)
            assert g == Unknown(
                UnknownReason.NOT_READ, "pdfacts does not read the width of a code its metrics lack"
            ), g


def test_vtab_inside_string_in_flate_stream_colours_known():
    raw = _PC + b"BT /F1 12 Tf (A\x0bB) Tj ET"
    packed = zlib.compress(raw)
    s3 = stream(packed, b"/Filter /FlateDecode")
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: s3,
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
                b" /Resources << /Pattern << /P0 5 0 R >> /Font << /F1 6 0 R >> >>"
                b" /Contents 3 0 R >>"
            ),
            5: _CELL,
            6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
        1,
    )
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.page_painted(0, 10) is not None
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        p = pdfacts.paths(doc, 0)
        assert isinstance(p, tuple) and len(p) == 2, p
        assert [x.fill_colour for x in p] == [PATTERN_FILL_UNKNOWN, RED], p


_CMAP_TO_X = b"1 beginbfchar <41> <0058> endbfchar"  # maps byte 0x41 (A) to U+0058 (X)


def _tounicode_dup_pdf(right_last: bool) -> bytes:
    n = str(len(_CMAP_TO_X)).encode("ascii")
    pair = b"/Length 3 /Length " + n if right_last else b"/Length " + n + b" /Length 3"
    c7 = b"<< " + pair + b" >>\nstream\n" + _CMAP_TO_X + b"\nendstream"
    f6 = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 7 0 R >>"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: stream(b"BT /F1 12 Tf (A) Tj ET"),
            4: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /Font << /F1 6 0 R >> >> /Contents 3 0 R >>"
            ),
            6: f6,
            7: c7,
        },
        1,
    )


@pytest.mark.parametrize("order", ["text-first", "paths-first"], ids=["text-first", "paths-first"])
def test_object_form_dup_during_content_read_V2_known_first_call_and_order_independent(order: str):
    # Wrong /Length 3 first, exact right /Length last: QPDF warns ONLY the duplicate key
    # (no expected endstream), an object-form warning given once during content read.
    data = _tounicode_dup_pdf(right_last=True)
    with pdfacts.open(data) as doc:
        if order == "text-first":
            g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
            g3 = pdfacts.glyphs(doc, 0, rules=TextRules.V3)
            _ = pdfacts.paths(doc, 0)
        else:
            _ = pdfacts.paths(doc, 0)
            _ = pdfacts.annotations(doc, 0)
            g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
            g3 = pdfacts.glyphs(doc, 0, rules=TextRules.V3)
        g1 = pdfacts.glyphs(doc, 0, rules=TextRules.V1)
        assert isinstance(g1, tuple) and [g.text for g in g1] == ["X"], g1
        assert isinstance(g2, tuple), (order, g2)
        assert [g.text for g in g2] == ["X"], (order, g2)
        assert isinstance(g3, tuple) and [g.text for g in g3] == ["X"], (order, g3)
        dw = list(doc.warnings)
        assert _has_dup_warning(dw, b"/Length", OBJ_DUP_SENTENCE), dw
        assert not any(w.endswith("): expected endstream") for w in dw), dw


@pytest.mark.parametrize("order", ["text-first", "paths-first"], ids=["text-first", "paths-first"])
def test_wrong_last_Length_on_font_stream_keeps_V2_unknown_via_expected_endstream(order: str):
    # Exact right /Length first, wrong 3 last: expected endstream still warns and
    # still makes V2/V3 unreadable, whatever was read first.
    data = _tounicode_dup_pdf(right_last=False)
    with pdfacts.open(data) as doc:
        if order == "paths-first":
            _ = pdfacts.paths(doc, 0)
        g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        g3 = pdfacts.glyphs(doc, 0, rules=TextRules.V3)
        assert isinstance(g2, Unknown) and g2.reason is UnknownReason.UNREADABLE, g2
        assert isinstance(g3, Unknown) and g3.reason is UnknownReason.UNREADABLE, g3
        dw = list(doc.warnings)
        assert any(w.endswith("): expected endstream") for w in dw), dw


# --- Review of #195 (at c85e5db): six findings and the Also items ---------------

_REVIEW_FORM = (
    b"/Type /XObject /Subtype /Form /BBox [0 0 300 300] /Resources << /Font << /F1 8 0 R >> >>"
)


def _review_two_form_pdf(xobject_entries: bytes) -> bytes:
    return _page_pdf(
        b"/X Do /X Do",
        resources=b"<< /XObject << " + xobject_entries + b" >> >>",
        objects={
            6: stream(b"", _REVIEW_FORM),
            7: stream(b"0 0 2 2 re f BT /F1 12 Tf (B) Tj ET", _REVIEW_FORM),
            8: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
    )


# Cases outside the consent (review items 1-2): all of these keep main's answers.
_NOT_RELAXABLE_XOBJECTS = [
    b"/X 6 0 R /X 7 1 R",  # last value is a ref to generation 1 that does not exist
    b"/X#80 6 0 R /X\x80 7 0 R",  # #80 against literal 0x80: PDFium splits on raw 0x80
    b"/X#41 6 0 R /XA 7 0 R",  # same decoded name, different byte spellings
    b"/K 99 0 R /K 99 0 R",  # value references an absent object 99
]


@pytest.mark.parametrize(
    "entries",
    _NOT_RELAXABLE_XOBJECTS,
    ids=["bad-gen-ref", "hash80-vs-raw80", "hash41-vs-A", "absent-ref"],
)
def test_review_1_2_unprovable_duplicates_keep_main_answers(entries: bytes):
    data = _review_two_form_pdf(entries)
    if entries == b"/X 6 0 R /X 7 1 R":
        # Rule A (#220): `7 1 R` with xref generation 0 refuses at open for
        # form limits and makes V2 Unknown(engines-disagree).
        rule_a_u = Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(4, 0, 7, 1, 0))
        with pytest.raises(pdfacts.LimitUncheckedError) as exc_ra:
            pdfacts.open(data, limits=Limits(max_forms_per_page=1))
        assert exc_ra.value.limit == "max_forms_per_page" and exc_ra.value.allowed == 1
        assert exc_ra.value.reason == rule_a_u
        with pdfacts.open(data) as doc:
            assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == rule_a_u
    else:
        with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
            with pytest.raises(pdfacts.LimitUncheckedError) as exc_p:
                pdfacts.paths(doc, 0)
            assert exc_p.value.limit == "max_forms_per_page" and exc_p.value.allowed == 1
        with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
            with pytest.raises(pdfacts.LimitUncheckedError) as exc_g:
                pdfacts.glyphs(doc, 0, rules=TextRules.V2)
            assert exc_g.value.limit == "max_forms_per_page" and exc_g.value.allowed == 1
        with pdfacts.open(data) as doc:
            g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
            assert isinstance(g2, Unknown) and g2.reason is UnknownReason.UNREADABLE, g2
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.parsed_streams(0) is None
        assert q.misread() is True
        assert q.lost_a_value() is True
    finally:
        q.close()


@pytest.mark.parametrize(
    "entries",
    [b"/K 1 /K 2", b"/K -12 /K 345"],
    ids=["direct-ints", "direct-negative-ints"],
)
def test_review_1_2_plain_identical_keys_with_valid_values_still_relax(entries: bytes):
    # Narrowed allowlist: identical plain key, values integers/names within the allowlist.
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=b" " + entries,
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={
            6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            7: stream(b"", b"/Type /XObject /Subtype /Form /BBox [0 0 1 1]"),
        },
    )
    # 6 and 7 exist above; for direct values 6/7 exist too so xref is unaffected.
    with pdfacts.open(data) as doc:
        g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert not isinstance(g2, Unknown), g2
        assert [x.text for x in g2] == ["H", "i"]


def test_review_1_2_objstm_plain_duplicate_keeps_main_refusal():
    # Round 8: ObjStm plain integer duplicate leaves the allowlist entirely;
    # main gives V2/V3 LOST and LimitUncheckedError on limit 1 (measured on main).
    inner = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /K 1 /K 2 >>"
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100]"
            b" /Resources << /Font << /F1 12 0 R >> >> /Contents 4 0 R >>",
            4: stream(b"BT /F1 12 Tf (Hi) Tj ET"),
        },
        [(12, inner)],
        {12: 0},
        1,
    )
    for rules in (TextRules.V2, TextRules.V3):
        with pdfacts.open(data) as doc:
            g = pdfacts.glyphs(doc, 0, rules=rules)
            assert g == _LOST_V2, (g, doc.warnings)
            assert any("duplicated key /K" in w for w in doc.warnings), doc.warnings
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


# --- Item 3: unfinished inline image and header strings -------------------------


def test_review_3_unfinished_bi_keeps_colours_unknown():
    # Main's answer: pattern colour set by _PC and inline image refuses pairing.
    data = _pattern_page_with_content(_PC + b"BI /W 1 /H 1 /Foo (x\x0b) /CS /G")
    with pdfacts.open(data) as doc:
        found = pdfacts.paths(doc, 0)
        assert isinstance(found, tuple) and len(found) == 2
        assert found[1].fill_colour == UNPAIRED_FILL_UNKNOWN, found[1].fill_colour
        assert found[1].stroke_colour is None  # filled only, not stroked (from f)


def test_review_3_unfinished_bi_without_0x0b_matches_main():
    # Main gives the second rectangle's own red fill where no 0x0B is involved.
    data = _pattern_page_with_content(_PC + b"BI /W 1 /H 1 /CS /G")
    with pdfacts.open(data) as doc:
        found = pdfacts.paths(doc, 0)
        assert isinstance(found, tuple) and len(found) == 2
        assert found[1].fill_colour == RED, found[1].fill_colour


def test_review_3_inline_image_header_string_vtab_not_relaxed():
    # A 0x0B in a complete inline image's header string never relaxes; image refuses anyway.
    data = _pattern_page_with_content(_PC + b"BI /W 1 /H 1 /Foo (x\x0b) ID \x00 EI")
    with pdfacts.open(data) as doc:
        found = pdfacts.paths(doc, 0)
        assert isinstance(found, tuple)
        for path in found:
            if path.ref.annotation is None:
                assert isinstance(path.fill_colour, Unknown)


# --- Item 4: joined-content duplicate warnings on every path --------------------


def _has_bdc_dup_warning(warnings) -> bool:
    return any(
        "dictionary has duplicated key /K; last occurrence overrides earlier ones" in w
        and "(content, offset " in w
        for w in warnings
    )


@pytest.mark.parametrize("parts", [1, 2], ids=["one-stream", "two-streams"])
@pytest.mark.parametrize(
    "key",
    [b"/K", b"/#28object#201#200,#20offset#201#29"],
    ids=["plain-K", "marker-in-key"],
)
def test_review_4_joined_content_dup_keeps_main_refusal(parts: int, key: bytes):
    # Round 8 and 9: content warnings in scratch are collected into `said`
    # unconditionally. Even a key that decodes to "/(object 1 0, offset 1)" (so
    # QPDF prints (object 1 0, offset 1) inside the key text) is NOT an object
    # warning of a file object: both parts=1 and parts=2 give main's V2/V3
    # Unknown(unreadable, "QPDF warns while it reads the content").
    data = _bdc_text_pdf(b"<< " + key + b" 1 " + key + b" 2 >>", parts=parts)
    warn_c = Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content")
    with pdfacts.open(data) as doc:
        for rules in (TextRules.V2, TextRules.V3):
            assert pdfacts.glyphs(doc, 0, rules=rules) == warn_c, (rules, parts)
        dw = list(doc.warnings)
        if key == b"/K":
            if parts == 1:
                assert _has_bdc_dup_warning(dw), dw
            else:
                assert not _has_bdc_dup_warning(dw), dw


def test_review_4_content_dup_with_invalid_operand_keeps_main_answer():
    # `5 q` has an operand q does not take: V2 returns invalid-in-file as on main,
    # and main does not collect the joined scratch warning into Document.warnings.
    content = b"5 q /OC << /K 1 /K 2 >> BDC (Hi) Tj EMC ET"
    half = len(content) // 2
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
            b" /Resources << /Font << /F1 6 0 R >> >> /Contents [20 0 R 21 0 R] >>",
            20: stream(content[:half]),
            21: stream(content[half:]),
            6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
        1,
    )
    with pdfacts.open(data) as doc:
        g = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert g == Unknown(UnknownReason.INVALID, "q with operands ISO 32000-1 does not allow"), g
        assert not _has_bdc_dup_warning(doc.warnings), doc.warnings


# --- Item 5: #0A in key, tight content prefix, doubled suffix -------------------


@pytest.mark.parametrize("escape", [b"#0A", b"#0a", b"#0D"], ids=["LF", "lf-lower", "CR"])
def test_review_5_decoded_lf_or_cr_in_key_regex_whole_but_value_keeps_main_refusal(escape: bytes):
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=b" /X" + escape + b" 1 /X" + escape + b" 2",
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    # Whole-sentence DOTALL matching is tested directly on strings above; with the
    # narrowed task-165 name rule `#` escapes in a duplicated key refuse relaxation,
    # giving main's refusal (verified on main e488974: V2 unreadable, misread True).
    for rules in (TextRules.V2, TextRules.V3):
        with pdfacts.open(data) as doc:
            g = pdfacts.glyphs(doc, 0, rules=rules)
            assert g == _LOST_V2, (rules, g, doc.warnings)
            assert doc._qpdf.misread() is True
            assert any("dictionary has duplicated key /X" in w for w in doc.warnings)


def test_review_5_content_form_warning_never_relaxed_in_live_file():
    # Round 8: content-form warnings are never relaxed, whatever their prefix.
    data = _bdc_text_pdf(b"<< /K 1 /K 2 >>", parts=1)
    with pdfacts.open(data) as doc:
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == _WARN_IN_CONTENT
        content_ws = [w for w in doc.warnings if "(content, offset " in w and "duplicated key" in w]
        assert content_ws, doc.warnings
        for w in content_ws:
            assert qpdf_backend._MISREAD.search(w) is None, w


@pytest.mark.parametrize("at_end", [False, True], ids=["suffix-mid-key", "suffix-end-of-key"])
def test_review_5_key_containing_suffix_text_still_matches_whole_sentence(at_end: bool):
    suffix = b"; last occurrence overrides earlier ones"
    key_text = (b"K" + suffix) if at_end else (b"K" + suffix + b"Z")
    raw_key = b"/" + key_text.replace(b" ", b"#20")
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=b" " + raw_key + b" 1 " + raw_key + b" 2",
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    with pdfacts.open(data) as doc:
        g = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        # Raw key holds #20 escapes -> outside task-165 allowlist (main e488974 V2 _LOST_V2),
        # while the whole-sentence regex still matches the warning sentence itself.
        assert g == _LOST_V2, (g, doc.warnings)
        assert any(qpdf_backend._DUP_KEY_OBJECT.fullmatch(w) for w in doc.warnings)


# --- Item 6: behaviour behind the corrected docs ---------------------------------


def test_review_6_recover_succeeds_with_page_count_1_on_clean_and_dup():
    # Construction: one page, objects intact; recover() rebuilds a one-page file
    # and its check of result warnings passes (reviewer measured page_count 1).
    clean = _page_pdf()
    dup = _page_pdf(page_extra=b" /K 1 /K 2")
    for data in (clean, dup):
        rec = pdfacts.recover(data)
        assert rec.page_count == 1
        assert isinstance(rec.data, bytes) and len(rec.data) > 0


def test_review_6_encrypt_outer_Length_masked_pages_known_on_each_order():
    # Construction gives the same 2 pages with _ENC_TEXTS in both orders (outer
    # /Length masked by /CF /StdCF /Length 16); asserted by the literal check
    # helper, never by comparing pdfacts with itself.
    right = _pack_encrypt(_encrypt_body_for(b"/Length", "right_then_wrong"), "indirect")
    left = _pack_encrypt(_encrypt_body_for(b"/Length", "wrong_then_right"), "indirect")
    _assert_encrypted_pages_known(right)
    _assert_encrypted_pages_known(left)


# --- Also items: O(1) string-span memory, and #244 at_offset_0 repro --------------


def test_vtab_string_scan_memory_stays_small_for_many_strings():
    import tracemalloc

    # 100k strings each holding a raw 0x0B inside the string token (~0.6 MB of stream).
    # The string sits in a text-showing operator so it is consumed by Tj: written
    # bare before `0 0 m`, it would be a third operand of `m` and #276 gives the
    # page Unknown before the stream is read.
    chunk = b"BT (a\x0b) Tj ET "
    content = _PC + chunk * 100_000
    data = _pattern_page_with_content(content)
    with pdfacts.open(data) as doc:
        # Warm nothing that allocates spans in the measured window beyond the call itself.
        tracemalloc.start()
        found = pdfacts.paths(doc, 0)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    assert isinstance(found, tuple)
    assert peak < 4_000_000, f"peak traced memory {peak} bytes for {len(content)} input bytes"


def test_244_reviewer_at_offset_0_repro_one_answer_in_every_order():
    from test_inspection import at_offset_0

    data = at_offset_0(
        _page_pdf(
            b"/X Do",
            resources=b"<< /XObject << /X 6 0 R >> >>",
            objects={6: b"null", 3: stream(b"/X Do", b"/Length 5")},
        ),
        6,
    )
    # Only warning is the once-only offset-0 warning of object 6 (no object misread):
    # V2 and V3 text say QPDF warns while it reads the content, every time.
    expected = Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content")
    sequences = [
        (TextRules.V2, TextRules.V3, TextRules.V2),
        (TextRules.V3, TextRules.V2, TextRules.V3),
        (TextRules.V2, TextRules.V2, TextRules.V3),
        (TextRules.V3, TextRules.V3, TextRules.V2),
    ]
    for seq in sequences:
        with pdfacts.open(data) as doc:
            found = [pdfacts.glyphs(doc, 0, rules=r) for r in seq]
        assert found == [expected] * 3, (seq, found)


def test_stream_dict_Length_dup_with_stream_bytes_containing_close_dict_still_relaxes():
    # A stream object's /Length written twice, and its binary stream bytes holding
    # `>>` after the stream dictionary: the dictionary's raw pairs must be read
    # from its own `<<` to its own `>>`, never scanning into stream bytes.
    payload = b"\x00>>\xff>>\x00"
    entries = b"/Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceGray"
    # Object 7 has two exact /Length entries in raw bytes and `>>` in stream bytes.
    two_len = (
        b"<< /Length "
        + str(len(payload)).encode()
        + b" "
        + entries
        + b" /Length "
        + str(len(payload)).encode()
        + b" >>\nstream\n"
        + payload
        + b"\nendstream"
    )
    data = _page_pdf(
        b"q /Im Do Q",
        resources=b"<< /XObject << /Im 7 0 R >> >>",
        objects={7: two_len},
    )
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        # page_uses_pattern looks up /XObject /Im and hears object 7's dict warning.
        _ = q.page_uses_pattern(0)
        assert q.misread() is False, q.warnings()
        assert any("duplicated key /Length" in w for w in q.warnings()), q.warnings()
    finally:
        q.close()
    with pdfacts.open(data) as doc:
        g = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert not isinstance(g, Unknown), (g, doc.warnings)


def test_objstm_second_entry_inner_dict_dup_keeps_main_refusal():
    # Duplicate key on the second inner object of an object stream: warning offset
    # is relative to the object stream's decompressed bytes (not the inner object).
    b10 = b"<< /A 1 >>"
    b12 = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /K 1 /K 2 >>"
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100]"
            b" /Resources << /Font << /F1 12 0 R >> >> /Contents 4 0 R >>",
            4: stream(b"BT /F1 12 Tf (Hi) Tj ET"),
        },
        [(10, b10), (12, b12)],
        {10: 0, 12: 1},
        1,
    )
    with pdfacts.open(data) as doc:
        g = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert g == _LOST_V2, (g, doc.warnings)
        assert any("duplicated key /K" in w for w in doc.warnings), doc.warnings


# --- Second review of #195 (task 146 at 411ac05): stricter direct-value rule ----

_MISREAD_DETAIL = "QPDF warns that it mis-read an object of the file"


@pytest.mark.parametrize("gen", [b"1", b"0"], ids=["wrong-gen-7-1", "existing-gen-7-0"])
def test_r2_1_outer_XObject_values_with_inner_refs_keep_main_answers(gen: bytes):
    # Reviewer's exact shape: outer /XObject duplicated on the page, values are
    # direct dictionaries that hold indirect refs (/X 6 0 R and /X 7 G R).
    # Whether or not 7 G exists, values holding a reference are not direct
    # reference-free values: main's answers stay (measured main bfcf512:
    # len(paths)=2, V2 Unknown UNREADABLE, parsed_streams None).
    form = (
        b"/Type /XObject /Subtype /Form /BBox [0 0 300 300] /Resources << /Font << /F1 8 0 R >> >>"
    )
    data = _page_pdf(
        b"/X Do /X Do",
        resources=b"<< /XObject << /X 6 0 R >> /XObject << /X 7 " + gen + b" R >> >>",
        objects={
            6: stream(b"", form),
            7: stream(b"0 0 2 2 re f BT /F1 12 Tf (B) Tj ET", form),
            8: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
    )
    if gen == b"1":
        # Rule A (#220): `7 1 R` with xref generation 0 refuses all QPDF values.
        expected_v2 = Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(4, 0, 7, 1, 0))
    else:
        expected_v2 = Unknown(UnknownReason.UNREADABLE, _MISREAD_DETAIL)
    with pdfacts.open(data) as doc:
        paths = pdfacts.paths(doc, 0)
        if gen == b"1":
            assert paths == expected_v2
        else:
            assert isinstance(paths, tuple) and len(paths) == 2
        g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert g2 == expected_v2, g2
        g3 = pdfacts.glyphs(doc, 0, rules=TextRules.V3)
        assert g3 == expected_v2, g3
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.parsed_streams(0) is None
        assert q.misread() is True
    finally:
        q.close()
    if gen == b"1":
        with pytest.raises(pdfacts.LimitUncheckedError) as exc_ra:
            pdfacts.open(data, limits=Limits(max_forms_per_page=1))
        assert exc_ra.value.limit == "max_forms_per_page" and exc_ra.value.allowed == 1
    else:
        with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
            with pytest.raises(pdfacts.LimitUncheckedError) as exc:
                pdfacts.paths(doc, 0)
            assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


@pytest.mark.parametrize(
    "entries",
    [
        b" /K 6 0 R /K 6 0 R",  # top-level values themselves indirect refs to existing object 6
        b" /K [1 6 0 R] /K [2 7 0 R]",  # refs inside direct arrays
        b" /K << /A 6 0 R >> /K << /B 1 >>",  # ref nested one dict deep in first value
        b" /K (ok) /K [<< /R 7 0 R >>]",  # ref nested inside array -> dict in second value
    ],
    ids=["direct-ref-value", "array-of-refs", "ref-in-dict", "ref-in-array-of-dict"],
)
def test_r2_1_values_containing_any_ref_any_depth_not_relaxed(entries: bytes):
    # Note in last case first value is a direct string "(ok)" with no ref while second
    # has a ref: "both values direct and ref-free" fails on either one.
    # In all cases font object 6 is referenced or exists; refs never relaxed now.
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=entries,
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    with pdfacts.open(data) as doc:
        g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert g2 == Unknown(UnknownReason.UNREADABLE, _MISREAD_DETAIL), (g2, doc.warnings)
        assert any("duplicated key /K" in w for w in doc.warnings)


def test_r2_1_container_and_name_values_leave_allowlist_keep_main_refusal():
    # Narrowed task-176 rule: only plain integers relax as duplicated values;
    # dictionaries/arrays/names as values keep main's refusal (main never relaxes).
    entries = b" /K << /A 1 /B [2 3] >> /K << /A 9 /B [8] >>"
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=entries,
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    for rules in (TextRules.V2, TextRules.V3):
        with pdfacts.open(data) as doc:
            g = pdfacts.glyphs(doc, 0, rules=rules)
            assert g == _LOST_V2, (rules, g, doc.warnings)
            assert any("duplicated key /K" in w for w in doc.warnings)


def test_r2_2_unfinished_bi_convention_qualified_and_behaviour_matches_main():
    from pathlib import Path

    # Behaviour: with 0x0B in header string -> Unknown colours; without 0x0B -> main's red.
    with_vt = _pattern_page_with_content(_PC + b"BI /W 1 /H 1 /Foo (x\x0b) /CS /G")
    with pdfacts.open(with_vt) as doc:
        r = pdfacts.paths(doc, 0)
        assert isinstance(r, tuple) and len(r) == 2
        assert r[1].fill_colour == UNPAIRED_FILL_UNKNOWN

    no_vt = _pattern_page_with_content(_PC + b"BI /W 1 /H 1 /CS /G")
    with pdfacts.open(no_vt) as doc:
        r = pdfacts.paths(doc, 0)
        assert isinstance(r, tuple) and len(r) == 2
        assert r[1].fill_colour == RED

    # Conventions sentence on unfinished inline image must carry the 0x0B condition
    # (an addition/narrowing of #195's own text, never unconditional unknown).
    conv = (Path(__file__).resolve().parents[1] / "docs" / "conventions.md").read_text(
        encoding="utf-8"
    )
    start = conv.index("a raw `0x0B` byte inside the byte span of a string token does not by")
    end = conv.index("The text readers do not change:", start)
    para = " ".join(conv[start:end].split())
    assert "unfinished inline image" in para
    for sentence in para.split("."):
        if "unfinished inline image" in sentence:
            assert "0x0B" in sentence, sentence


# --- Third review of #195 (task 159 at e80ecc1): token-level refuse-first rules ----


_LOST_V2 = Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file")
# A font name written with more than the 254 bytes after its slash that PDFium
# keeps: PDFium looks up the name cut short, so V2 and V3 are unknown (#291).
_LONG_V2 = Unknown(UnknownReason.UNREADABLE, qpdf_backend._LONG_NAME)


@pytest.mark.parametrize(
    "body",
    [
        b" /K [0] /K [+6 0 R]",
        b" /K [0] /K [6 +0 R]",
        b" /K [0] /K [6 -0 R]",
        b" /K [0] /K [6 0 R]",  # unsigned ref control: still refused
    ],
    ids=["+6-gen", "gen+0", "gen-0", "unsigned-ref"],
)
def test_r3_1_signed_or_unsigned_ref_tokens_not_relaxed(body: bytes):
    data = _page_pdf(b"q Q", page_extra=body, objects={6: b"<< /Test true >>"})
    with pdfacts.open(data) as doc:
        g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert g2 == _LOST_V2, (body, g2)
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        assert q.parsed_streams(0) is None
    finally:
        q.close()
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


def test_r3_1_signed_ref_annot_array_keeps_annotations_and_v2_unknown():
    sq = b"<< /Type /Annot /Subtype /Square /Rect [10 10 20 20] /AP << /N 7 0 R >> >>"
    ap = stream(b"0 0 2 2 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 2 2]")
    data = _page_pdf(b"q Q", page_extra=b" /Annots [] /Annots [+6 0 R]", objects={6: sq, 7: ap})
    with pdfacts.open(data) as doc:
        assert pdfacts.annotations(doc, 0) == _LOST_V2
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == _LOST_V2


def test_r3_1_signed_ref_in_objstm_page_keeps_main_answers():
    # Page 4 compressed in object stream 7 with /Annots duplicated and [+5 0 R] last.
    sq = b"<< /Type /Annot /Subtype /Square /Rect [10 10 20 20] /AP << /N 8 0 R >> >>"
    ap = stream(b"0 0 2 2 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 2 2]")
    page_body = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >>"
        b" /Contents 3 0 R /Annots [] /Annots [+5 0 R] >>"
    )
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: stream(b"q Q"),
            5: sq,
            8: ap,
        },
        [(4, page_body)],
        {4: 0},
        1,
    )
    with pdfacts.open(data) as doc:
        assert pdfacts.annotations(doc, 0) == _LOST_V2
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == _LOST_V2
        assert any("duplicated key /Annots" in w for w in doc.warnings)
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page"


def _r3_check_font_pdf(k: bytes, use: bytes, n: bytes) -> bytes:
    f = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica"
        b" /Encoding << /Differences [65 /B] >> >>"
    )
    g = f.replace(b"65 /B", n + b" /C")
    return _page_pdf(
        b"BT " + use + b" 14 Tf (A) Tj ET",
        resources=b"<< /Font << " + k + b" " + f + b" " + k + b" " + g + b" >> >>",
    )


@pytest.mark.parametrize(
    ("k", "use", "n", "provably_same", "expected_v1"),
    [
        # Reviewer's four checks: task-165 narrowed rule refuses all four (overlong
        # `#` name 256 raw > 127 and `#` present; 85-byte plain key selected by an
        # escaped Tf operand where all names in the allowlist are at most 84 raw bytes; 257- and
        # 256-digit numbers exceed 7 digits). Expected values measured on main
        # e488974 from construction (V2/V3 unreadable, misread True, limit unchecked).
        (b"/" + b"#46" * 85 + b"F", b"/" + b"F" * 86, b"65", False, "A"),
        (b"/" + b"#46" * 85, b"/" + b"F" * 85, b"65", False, "C"),
        (b"/F", b"/F", b"0" * 255 + b"65", False, "A"),
        (b"/F", b"/F", b"0" * 254 + b"65", False, "C"),
    ],
    ids=["name-256-raw", "name-255-raw", "num-257", "num-256"],
)
def test_r3_2_3_reviewer_overlong_name_and_number_checks(
    k: bytes, use: bytes, n: bytes, provably_same: bool, expected_v1: str
):
    data = _r3_check_font_pdf(k, use, n)
    with pdfacts.open(data) as doc:
        v1 = pdfacts.glyphs(doc, 0, rules=TextRules.V1)
        v2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        v3 = pdfacts.glyphs(doc, 0, rules=TextRules.V3)
        assert not isinstance(v1, Unknown) and v1[0].text == expected_v1, v1
        if provably_same:
            assert not isinstance(v2, Unknown) and v2[0].text == "C", v2
            assert not isinstance(v3, Unknown) and v3[0].text == "C", v3
        elif len(n) > 256:
            # Rule A raw scan (>256-byte number run) refuses before text.
            rule_a_u = Unknown(UnknownReason.ENGINES_DISAGREE, raw_long_detail(len(n)))
            assert v2 == rule_a_u and v3 == rule_a_u, (v2, v3)
        else:
            assert v2 == _LOST_V2, v2
            assert v3 == _LOST_V2, v3
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        ps = q.parsed_streams(0)
        if provably_same:
            assert q.misread() is False and isinstance(ps, int), (q.warnings(), ps)
        else:
            assert ps is None and q.misread() is True
    finally:
        q.close()
    if not provably_same:
        if len(n) > 256:
            with pytest.raises(pdfacts.LimitUncheckedError) as exc_ra:
                pdfacts.open(data, limits=Limits(max_forms_per_page=1))
            assert exc_ra.value.limit == "max_forms_per_page" and exc_ra.value.allowed == 1
            assert exc_ra.value.reason == Unknown(
                UnknownReason.ENGINES_DISAGREE, raw_long_detail(len(n))
            )
        else:
            with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
                with pytest.raises(pdfacts.LimitUncheckedError) as exc:
                    pdfacts.paths(doc, 0)
                assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


@pytest.mark.parametrize(
    "extra",
    [
        b" /K << /A /" + b"Q" * 256 + b" >> /K 1",  # overlong raw name nested as value name
        b" /K << /" + b"N" * 260 + b" 1 >> /K 2",  # overlong raw name nested as inner key
        b" /K [1 << /N "
        + b"0" * 260
        + b" >>] /K [3]",  # overlong numeric token nested in dict in array
        b" /K " + b"0" * 300 + b" /K 2",  # overlong direct numeric value
        b" /K (ok) /K R",  # standalone R scalar token in second value
    ],
    ids=[
        "nested-long-name-val",
        "nested-long-name-key",
        "nested-long-num",
        "direct-long-num",
        "standalone-R",
    ],
)
def test_r3_overlong_tokens_and_standalone_R_nested_not_relaxed(extra: bytes):
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=extra,
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    with pdfacts.open(data) as doc:
        got = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        if b"0" * 300 in extra:
            assert got == Unknown(UnknownReason.ENGINES_DISAGREE, raw_long_detail(300)), got
        elif b"0" * 260 in extra:
            assert got == Unknown(UnknownReason.ENGINES_DISAGREE, raw_long_detail(260)), got
        else:
            assert got == _LOST_V2


def test_r3_normal_short_scalars_and_keywords_still_relax():
    # Direct plain integer values (optional minus, at most 7 digits) still relax.
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=b" /K -4 /K 300",
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    with pdfacts.open(data) as doc:
        g = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert not isinstance(g, Unknown) and [x.text for x in g] == ["H", "i"], g


def test_r3_vtab_lf_only_comments_linear_time():
    import time

    def scan(count: int) -> float:
        data = _page_pdf(b"%abc\n" * count + b"(x\x0b) Tj")
        q = qpdf_backend.QpdfDocument.open(data, None)
        try:
            # Content stream is object 3 in _page_pdf.
            s = q._unwalked.get_object((3, 0))
            t0 = time.process_time()
            res = qpdf_backend._vtab_outside_string(s)
            dt = time.process_time() - t0
        finally:
            q.close()
        assert res is False  # the only 0x0B is inside the string `(x\x0b)`
        return dt

    # Eight times the comments: a linear scan takes about eight times as long,
    # a quadratic one sixty-four. A ratio, not a bound in seconds, so that a
    # slow or emulated host does not fail it (#303). The best of three runs
    # each keeps a pause of the host out of the ratio.
    small = min(scan(10_000) for _ in range(3))
    large = min(scan(80_000) for _ in range(3))
    assert large < 24 * max(small, 1e-4), (small, large)


# --- Fourth review of #195 (task 165 at 759e4b2): narrow allowlist -------------


def _assert_v2_and_limit_refused(data: bytes):
    # Main's refusal from construction: an unrelaxed dictionary duplicate warning
    # makes QPDF's object misread so V2/V3 give the documented misread Unknown and
    # form counting raises LimitUncheckedError on any form limit.
    with pdfacts.open(data) as doc:
        g2 = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        g3 = pdfacts.glyphs(doc, 0, rules=TextRules.V3)
        assert g2 == _LOST_V2, g2
        assert g3 == _LOST_V2, g3
        assert doc._qpdf.misread() is True
        assert doc._qpdf.parsed_streams(0) is None
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


def test_r4_1_literal_cr_and_lf_string_contents_keep_main_refusal():
    # Reviewer repro 1: PDFium keeps raw CR in `(a\rb)` while QPDF turns it into LF;
    # strings of any kind are outside the narrowed allowlist.
    data = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={
            6: (
                b"<< /Type /Annot /Subtype /Square /Rect [1 1 4 4]"
                b" /Contents (X) /Contents (a\rb) >>"
            )
        },
    )
    with pdfacts.open(data) as doc:
        a = pdfacts.annotations(doc, 0)
        assert a == _LOST_V2, a
        assert doc._qpdf.misread() is True
        assert doc._qpdf.parsed_streams(0) is None
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == _LOST_V2
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


@pytest.mark.parametrize(
    "extra",
    [
        b" /K (a\nb) /K (a\nb)",
        b" /K (plain) /K (other)",
        b" /K <4142> /K <4143>",
        b" /K <4142GG> /K <4143>",
        b" /K [1 (x)] /K [2 (y)]",
        b" /K << /A (x) >> /K << /A (y) >>",
        b" /K << /A [<4142>] >> /K << /A [5] >>",
    ],
    ids=[
        "lf-literal",
        "plain-literal",
        "hex-clean",
        "hex-nonhex-body",
        "string-in-array",
        "string-in-dict",
        "hex-in-dict-array",
    ],
)
def test_r4_1_strings_literal_or_hex_never_relaxed(extra: bytes):
    # Expected from construction: values hold strings -> outside allowlist -> main's refusal
    # (verified on origin/main e488974 for /K (a)/K (b) and /K <4142>/K <4143>).
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=extra,
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    _assert_v2_and_limit_refused(data)


def test_r4_2_rotate_4294967400_keep_main_refusal():
    # Reviewer repro 2: 4294967400 is a multiple of 360 yet engines rotate by different
    # amounts (and 10 digits exceeds the 7-digit integer bound). Content `q Q` draws
    # nothing, so V1 from construction is `()`.
    data = _page_pdf(b"q Q", page_extra=b" /Rotate 0 /Rotate 4294967400")
    with pdfacts.open(data) as doc:
        v1 = pdfacts.glyphs(doc, 0, rules=TextRules.V1)
        assert v1 == (), v1
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == _LOST_V2
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V3) == _LOST_V2
        assert doc._qpdf.misread() is True
        assert doc._qpdf.parsed_streams(0) is None
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


def test_r4_2_rect_edge_16777217_keeps_main_refusal():
    # Reviewer repro 2 Rect edge: duplicated /Rect ending [1 1 16777217 4] (8 digits,
    # and PDFium represents 16777217 as 16777216) -> main's refusal (verified on e488974).
    data = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={6: b"<< /Type /Annot /Subtype /Square /Rect [1 1 2 4] /Rect [1 1 16777217 4] >>"},
    )
    with pdfacts.open(data) as doc:
        assert pdfacts.annotations(doc, 0) == _LOST_V2
        assert doc._qpdf.misread() is True
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == _LOST_V2
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


@pytest.mark.parametrize(
    ("n", "expected_v1", "expected_v23", "expected_misread"),
    [
        # Global name bound and integer-only values (task 176): /Font values are
        # font dictionaries, not plain integers -> main's refusal even at n=84
        # (main e488974 measured ['C', 'unreadable', 'unreadable'] for n=84 dup).
        (84, "C", _LOST_V2, True),
        # Reviewer repro 3 cases where the duplicate can select a different font:
        # expected = main e488974's answers measured on these exact inputs; the
        # names written with 256 bytes after the slash (85 escaped, 255 plain)
        # are unknown from the content first (#291).
        (85, "A", _LONG_V2, True),
        (254, "C", _LOST_V2, True),
        (255, "D", _LONG_V2, True),
    ],
    ids=["n84-control", "n85-escaped-use", "n254-plain", "n255-plain"],
)
def test_r4_3_reviewer_font_key_lengths(n, expected_v1, expected_v23, expected_misread):
    k = b"/" + b"F" * n
    f = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding << /Differences [65 /B] >> >>"
    )
    g = f.replace(b"65 /B", b"65 /C")
    h = f.replace(b"65 /B", b"65 /D")
    resources = (
        b"<< /Font << " + k[:-1] + b" " + h + b" " + k + b" " + f + b" " + k + b" " + g + b" >> >>"
    )
    use = b"/" + b"#46" * n if n <= 85 else k
    data = _page_pdf(b"BT " + use + b" 14 Tf (A) Tj ET", resources=resources)
    with pdfacts.open(data) as doc:
        for r in ("v1", "v2", "v3"):
            a = pdfacts.glyphs(doc, 0, rules=r)
            want = expected_v1 if r == "v1" else expected_v23
            if isinstance(want, Unknown):
                assert a == want, (n, r, a)
            else:
                assert not isinstance(a, Unknown) and a[0].text == want, (n, r, a)
        assert doc._qpdf.misread() is expected_misread
    if expected_misread:
        with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
            with pytest.raises(pdfacts.LimitUncheckedError):
                pdfacts.paths(doc, 0)


@pytest.mark.parametrize(
    ("n", "expected_texts"),
    [
        (84, ("C", "C", "C")),
        # 85 escaped and 255 plain are written with 256 bytes after the slash:
        # PDFium finds no font, or the cut key's, where QPDF found the whole
        # key's ("C" before #291).
        (85, ("A", _LONG_V2, _LONG_V2)),
        (254, ("C", "C", "C")),
        (255, ("D", _LONG_V2, _LONG_V2)),
    ],
)
def test_r4_3_font_controls_without_duplicate_unchanged(n, expected_texts):
    # Construction control (no duplicate, main e488974 measured): relaxing must never
    # touch non-duplicate dictionaries.
    k = b"/" + b"F" * n
    f = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding << /Differences [65 /B] >> >>"
    )
    g = f.replace(b"65 /B", b"65 /C")
    h = f.replace(b"65 /B", b"65 /D")
    resources = b"<< /Font << " + k[:-1] + b" " + h + b" " + k + b" " + g + b" >> >>"
    use = b"/" + b"#46" * n if n <= 85 else k
    with pdfacts.open(_page_pdf(b"BT " + use + b" 14 Tf (A) Tj ET", resources=resources)) as doc:
        for r, want in zip(("v1", "v2", "v3"), expected_texts, strict=True):
            a = pdfacts.glyphs(doc, 0, rules=r)
            if isinstance(want, Unknown):
                assert a == want, (n, r, a)
            else:
                assert not isinstance(a, Unknown) and a[0].text == want, (n, r, a)
        assert doc._qpdf.misread() is False


@pytest.mark.parametrize(
    "extra",
    [
        b" /K /" + b"Q" * 85 + b" /K /" + b"Q" * 85,  # value name 85 raw bytes (>84)
        b" /K /A#42 /K /AB",  # value name contains # escape
        b" /K << /" + b"N" * 85 + b" 1 >> /K << /A 2 >>",  # inner key 85 raw bytes (>84)
        b" /K << /A#20 1 >> /K << /B 2 >>",  # inner key contains #
        b" /K#41 1 /K#41 2",  # duplicated key itself contains # escape
        b" /" + b"K" * 85 + b" 1 /" + b"K" * 85 + b" 2",  # duplicated key 85 bytes (>84)
    ],
    ids=[
        "value-name-85",
        "value-name-escaped",
        "inner-key-85",
        "inner-key-escaped",
        "dup-key-escaped",
        "dup-key-85",
    ],
)
def test_r4_3_name_rule_applies_to_values_inner_keys_and_dup_key(extra: bytes):
    # Expected from construction: each breaks the name rule -> main's refusal
    # (verified on main e488974 for /K /F#41 and #0A keys).
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=extra,
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    _assert_v2_and_limit_refused(data)


@pytest.mark.parametrize(
    "extra",
    [
        b" /K 1234567 /K -1234567",
        b" /" + b"K" * 84 + b" 1 /" + b"K" * 84 + b" 2",
        b" /K -4 /K 0",
    ],
    ids=["ints-7-digit-minus", "key-name-84-raw-int-vals", "small-minus-and-zero"],
)
def test_r4_allowlist_positive_controls_still_relax(extra: bytes):
    # Construction: values and keys all inside the narrowed allowlist and unrelated
    # to fonts -> both engines read page text the same, V2 gives ["H", "i"].
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=extra,
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    with pdfacts.open(data) as doc:
        g = pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        assert not isinstance(g, Unknown) and [x.text for x in g] == ["H", "i"], g
        assert doc._qpdf.misread() is False


@pytest.mark.parametrize(
    "extra", [b" /K 12345678 /K 1", b" /K 16777216 /K 1", b" /K -12345678 /K 2"]
)
def test_r4_integers_over_7_digits_refused(extra: bytes):
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=extra,
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    _assert_v2_and_limit_refused(data)


@pytest.mark.parametrize("key", [b"/O", b"/U"])
@pytest.mark.parametrize("placement", ["indirect", "objstm"])
def test_r4_encrypt_O_and_U_hex_strings_not_relaxed(key: bytes, placement: str):
    # Construction: /O and /U in /Encrypt are 32-byte hex strings -> outside allowlist.
    # Verified on main e488974 (both placements): right last keeps misread and lost_a_value True.
    right_last = _pack_encrypt(_encrypt_body_for(key, "wrong_then_right"), placement)
    q = qpdf_backend.QpdfDocument.open(right_last, _ENC_USER_PW)
    try:
        q.page_count()
        _ = q.structure()
        assert q.misread() is True, q.warnings()
        assert q.lost_a_value() is True, q.warnings()
        assert _has_dup_warning(q.warnings(), key, OBJ_DUP_SENTENCE)
    finally:
        q.close()


# --- Fifth review round: Lead's global 84-byte name bound ----------------------


def test_r5_font_dict_without_type_85_key_refused():
    # Construction: font dictionaries WITHOUT a /Type key (only /Subtype /Type1,
    # /BaseFont, /Encoding), duplicated 85-byte key in the /Font resource dict.
    # Expected from construction and main e488974: V1 'C', V2/V3 _LOST_V2,
    # misread True, LimitUncheckedError.
    k = b"/" + b"F" * 85
    f1 = b"<< /Subtype /Type1 /BaseFont /Helvetica /Encoding << /Differences [65 /B] >> >>"
    f2 = f1.replace(b"65 /B", b"65 /C")
    data = _page_pdf(
        b"BT " + k + b" 14 Tf (A) Tj ET",
        resources=b"<< /Font << " + k + b" " + f1 + b" " + k + b" " + f2 + b" >> >>",
    )
    with pdfacts.open(data) as doc:
        v1 = pdfacts.glyphs(doc, 0, rules=TextRules.V1)
        assert not isinstance(v1, Unknown) and v1[0].text == "C", v1
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == _LOST_V2
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V3) == _LOST_V2
        assert doc._qpdf.misread() is True
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


@pytest.mark.parametrize(
    "mode", ["inner_Font_in_resources", "page_Font_outer"], ids=["resources-/Font", "page-/Font"]
)
def test_r5_inner_key_85_of_duplicated_Font_refused(mode: str):
    # Expected from construction: an 85-byte inner key inside a duplicated /Font
    # dictionary -> outside the 84 name rule -> main's refusal (both verified on
    # main e488974: V2 unreadable, misread True).
    ik = b"/" + b"F" * 85
    font6 = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    if mode == "inner_Font_in_resources":
        # Direct inline font dicts inside the two /Font values: no indirect ref
        # anywhere inside the duplicated values, so pre-84 rules would relax
        # solely on the inner names (85 raw bytes).
        inner_f = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
        val1 = b"<< /F1 " + inner_f + b" " + ik + b" 1 >>"
        val2 = b"<< /F1 " + inner_f + b" " + ik + b" 2 >>"
        data = _page_pdf(
            b"BT /F1 12 Tf (Hi) Tj ET",
            resources=b"<< /Font " + val1 + b" /Font " + val2 + b" >>",
        )
    else:
        data = _page_pdf(
            b"BT /F1 12 Tf (Hi) Tj ET",
            page_extra=b" /Font << " + ik + b" 1 >> /Font << " + ik + b" 2 >>",
            resources=b"<< /Font << /F1 6 0 R >> >>",
            objects={6: font6},
        )
    _assert_v2_and_limit_refused(data)


@pytest.mark.parametrize(
    "extra",
    [
        b" /K /" + b"Q" * 84 + b" /K /" + b"Q" * 84,
        b" /K << /" + b"N" * 84 + b" 1 >> /K << /" + b"N" * 84 + b" 2 >>",
    ],
    ids=["value-name-84", "inner-key-84"],
)
def test_r5_name_84_as_value_leaves_integer_allowlist_refused(extra: bytes):
    # Task 176: names as duplicated values (or inner keys of value dicts) leave the
    # integer-only allowlist -> main's refusal (verified on main e488974 pattern).
    data = _page_pdf(
        b"BT /F1 12 Tf (Hi) Tj ET",
        page_extra=extra,
        resources=b"<< /Font << /F1 6 0 R >> >>",
        objects={6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"},
    )
    _assert_v2_and_limit_refused(data)


# --- Seventh review round (task 176): smallest general-48 shape ----------------


_LOST_ANNOT = Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file")


@pytest.mark.parametrize(
    "extra",
    [
        b" /F 1 /K " + b"<< /K " * 64 + b"0" + b" >>" * 64 + b" /F 4",
        # Deep structure inside FIRST /F value variant (values are dicts -> refused anyway),
        # plus deep nested dicts between two /F plain ints at 40 levels (intervening depth).
        b" /F 1 /K " + b"<< /K " * 40 + b"0" + b" >>" * 40 + b" /F 4",
    ],
    ids=["nested-64-between-Fs", "nested-40-between-Fs"],
)
def test_r7_1_deep_nesting_between_values_keeps_main_refusal(extra: bytes):
    # Reviewer task-176 snippet 1 and intervening-depth variant: object value nesting
    # exceeds 32 (65 and 41 levels). Main e488974 gives Unknown unreadable for
    # annotations() and LimitUncheckedError on paths (verified on main).
    data = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={6: b"<< /Type /Annot /Subtype /Square /Rect [1 1 4 4] " + extra + b" >>"},
    )
    with pdfacts.open(data) as doc:
        assert pdfacts.annotations(doc, 0) == _LOST_ANNOT
        assert doc._qpdf.misread() is True
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1


@pytest.mark.parametrize(
    "n_inner, rel", [(31, True), (32, False)], ids=["depth32-allows", "depth33-refuses"]
)
def test_r7_1_nesting_depth_32_boundary(n_inner: int, rel: bool):
    # Construction: outer annotation dict `<<` is depth 1; sibling `/K` value nests
    # `n_inner` dictionaries inside it, so total max dict depth is 1 + n_inner
    # (32 at n_inner=31 -> allowed; 33 at n_inner=32 -> refused).
    extra = b" /F 1 /K " + b"<< /K " * n_inner + b"0" + b" >>" * n_inner + b" /F 4"
    data = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={6: b"<< /Type /Annot /Subtype /Square /Rect [1 1 4 4] " + extra + b" >>"},
    )
    with pdfacts.open(data) as doc:
        a = pdfacts.annotations(doc, 0)
        if rel:
            assert not isinstance(a, Unknown) and a[0].annotation_flags == 4, a
            assert doc._qpdf.misread() is False
        else:
            assert a == _LOST_ANNOT and doc._qpdf.misread() is True


def test_r7_2_empty_key_not_relaxed_but_A_key_control_relaxes():
    # Reviewer snippet 2: empty key `/` -> PDFium FPDFAnnot_HasKey(b'') is 0 while QPDF
    # returns 2 -> main refusal (verified on main e488974: Unknown unreadable,
    # misread True, LimitUncheckedError). Control `/A` present and plain ints relax.
    data = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={
            6: b"<< /Type /Annot /Subtype /Square /Rect [1 1 4 4] / 1 / 2 /F 4 >>",
        },
    )
    with pdfacts.open(data) as doc:
        assert pdfacts.annotations(doc, 0) == _LOST_ANNOT
        assert doc._qpdf.misread() is True
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 1

    ctrl = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={
            6: b"<< /Type /Annot /Subtype /Square /Rect [1 1 4 4] /A 1 /A 2 /F 4 >>",
        },
    )
    with pdfacts.open(ctrl) as doc:
        a = pdfacts.annotations(doc, 0)
        assert not isinstance(a, Unknown) and a[0].annotation_flags == 4, a
        assert doc._qpdf.misread() is False


@pytest.mark.parametrize(
    "dup", [b"6 0 R", b"(a\rb)", b"12345678"], ids=["ref", "cr-string", "8digit-int"]
)
def test_r7_3_png_predictor_objstm_not_relaxed(dup: bytes):
    # Reviewer snippet 3 verbatim construction: ObjStm 7 has /Predictor 12 /Columns 64;
    # raw zlib bytes before PNG predictor contain a comment hiding `4 0  %...` and a
    # fake page-like dictionary, while real contained object 4 is the page.
    # Expected from construction (container predictor is 12, not absent/1):
    # duplicate is NOT relaxed -> main e488974's V2 Unknown unreadable and
    # LimitUncheckedError at max_forms_per_page=2 (verified on main e488974).
    from synthetic.builder import build_with_object_stream

    o = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        3: stream(b"q Q"),
        6: b"2",
    }
    h = b"4 0  %".ljust(64 * 40 + 10)
    r = h + b"<< /K 1 /K 2 >>"
    r = (
        r.ljust(len(h) + 40)
        + b"\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 3 0 R"
        b" /Resources << >> /K 1 /K " + dup + b" >>"
    )
    r = r.ljust((len(r) + 63) // 64 * 64)
    body = b"".join(b"\0" + r[i : i + 64] for i in range(0, len(r), 64))
    b = build_with_object_stream(o, [(4, b" " * 500)], {4: 0}, 1)
    s_body = stream(
        zlib.compress(body),
        b"/Type /ObjStm /N 1 /First 5 /Filter /FlateDecode "
        b"/DecodeParms << /Predictor 12 /Columns 64 >>",
    )
    i = b.index(b"7 0 obj\n") + 8
    j = b.index(b"\nendobj", i)
    data = b[:i] + s_body.ljust(j - i) + b[j:]
    with pdfacts.open(data) as doc:
        assert pdfacts.glyphs(doc, 0, rules=TextRules.V2) == _LOST_V2
        assert doc._qpdf.misread() is True
    with pdfacts.open(data, limits=Limits(max_forms_per_page=2)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 2


def test_r7_4_encrypt_key_set_exactly_four_no_O_or_U_even_for_ints():
    # Reviewer snippet 4 verbatim classifier construction: /O, /U, /V with integer
    # values on object 6 given encrypt_objgen role (6, 0). _ENCRYPT_LAST_KEYS is
    # exactly {R, P, Length, Filter} so none of O, U, V relaxes -> False, False, False.
    assert qpdf_backend._ENCRYPT_LAST_KEYS == frozenset({"R", "P", "Length", "Filter"})
    b = _page_pdf(objects={6: b"<< /O 1 /O 2 /U 1 /U 2 /V 1 /V 2 >>"})
    with qpdf_backend._opened(b, None, []) as doc:
        doc.get_object((6, 0))
        rules = qpdf_backend._DupKeyRules(doc, b, (6, 0))
        got = {}
        for w in doc.get_warnings():
            m = re.search(r"duplicated key (/\S+);", w)
            assert m is not None, w
            got[m.group(1)] = rules.relaxed(str(w))
    assert got == {"/O": False, "/U": False, "/V": False}, got


@pytest.mark.parametrize(
    "order", ["wrong_then_right", "right_then_wrong"], ids=["right-last", "wrong-last"]
)
def test_r7_encrypt_Filter_name_values_keep_main_refusal(order: str):
    # /Filter stays in the four-key name set per Lead, but its values are names
    # (/Standard), outside the integer-only value rule -> main's behaviour
    # (measured on main e488974: right-last opens with misread True and
    # lost_a_value True; wrong-last raises EngineError on open).
    data = _pack_encrypt(_encrypt_body_for(b"/Filter", order), "indirect")
    if order == "wrong_then_right":
        with pdfacts.open(data, password=_ENC_USER_PW) as doc:
            assert doc.page_count == 2
            assert doc._qpdf.misread() is True
            assert doc._qpdf.lost_a_value() is True
    else:
        with pytest.raises(pdfacts.EngineError):
            pdfacts.open(data, password=_ENC_USER_PW)


# --- Round 8: header at byte 0, exact type-1 location, no ObjStm/content relaxation ---

_WARN_IN_CONTENT = Unknown(UnknownReason.UNREADABLE, "QPDF warns while it reads the content")


@pytest.mark.parametrize("which", ["plain_x", "prefixed_y"])
def test_r8_1_header_prefix_keeps_main_answer(which: str):
    # Verbatim reviewer construction (task 180): y prepends i spaces and puts a
    # decoy `6 0 obj` body at offset i so offsets relative to %PDF- are shifted.
    x = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={
            6: b"<< /Type /Annot /Subtype /Text /Rect [0 0 8 8] /Contents (a) /Contents (a\rb) >>"
        },
    )
    i = x.index(b"6 0 obj")
    y = b"6 0 obj\n<< /Contents 1 /Contents 2 >>\nendobj\n"
    y = b" " * i + y + x
    data = x if which == "plain_x" else y
    with pdfacts.open(data) as doc:
        ann = pdfacts.annotations(doc, 0)
        assert ann == LOST, ann
        assert doc._qpdf.misread() is True
        assert any("duplicated key /Contents" in w for w in doc.warnings)
        ins = pdfacts.inspect(doc)
        assert isinstance(ins.objects, Unknown) and ins.objects.reason is UnknownReason.UNREADABLE
    with pdfacts.open(data, limits=Limits(max_forms_per_page=2)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 2


def test_r8_1_unprefixed_integer_dup_control_still_relaxes():
    # Positive control: the very same uncompressed object at byte 0 with
    # integer values /F 1 /F 4 does relax.
    plain = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={6: b"<< /Type /Annot /Subtype /Square /Rect [1 1 4 4] /F 1 /F 4 >>"},
    )
    with pdfacts.open(plain) as doc:
        got = pdfacts.annotations(doc, 0)
        assert isinstance(got, tuple) and got[0].annotation_flags == 4, got
        assert doc._qpdf.misread() is False


def test_r8_1_integer_dup_with_32_byte_prefix_keeps_main_answer():
    # Integer values /F 1 /F 4 with a 32-space prefix before %PDF- (inside the
    # old 64-byte search window) keep main's refusal: header is not at byte 0.
    plain = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={6: b"<< /Type /Annot /Subtype /Square /Rect [1 1 4 4] /F 1 /F 4 >>"},
    )
    prefixed = b" " * 32 + plain
    with pdfacts.open(prefixed) as doc:
        ann = pdfacts.annotations(doc, 0)
        assert ann == LOST, ann
        assert doc._qpdf.misread() is True
    with pdfacts.open(prefixed, limits=Limits(max_forms_per_page=2)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 2


@pytest.mark.parametrize("which", ["deep_x", "comment_z"])
def test_r8_2_comment_header_search_keeps_main_answer(which: str):
    # Verbatim reviewer construction (task 180): z puts a fake header/comment
    # layout at the xref location so a 64-byte search finds `6 0 obj` inside a
    # `%` comment and then checks depth of `null`.
    x = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={
            6: b" " * 40
            + b"<< /Type /Annot /Subtype /Text /Rect [0 0 8 8] /F 1 /F 4 /Other "
            + b"[" * 32
            + b"0"
            + b"]" * 32
            + b" >>"
        },
    )
    z = x.replace(b"6 0 obj\n" + b" " * 40, b"6%6 0 obj null\n0 obj\n".ljust(48))
    data = x if which == "deep_x" else z
    with pdfacts.open(data) as doc:
        ann = pdfacts.annotations(doc, 0)
        assert ann == LOST, ann
        assert doc._qpdf.misread() is True
        assert any("duplicated key /F" in w for w in doc.warnings)
    with pdfacts.open(data, limits=Limits(max_forms_per_page=2)) as doc:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(doc, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 2


def test_r8_2_exact_header_with_comment_separator_control_relaxes():
    # Positive control for exact header parsing: `%` is a PDF comment separator,
    # so at the exact xref offset bytes are `<num> %comment <gen> obj` and the
    # body starts right after the real `obj` keyword (not inside the comment).
    # Expected from construction: last /F is 4, plain integer, depth 1, header 0.
    base = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={6: b" " * 40 + b"<< /Type /Annot /Subtype /Text /Rect [0 0 8 8] /F 1 /F 4 >>"},
    )
    zs = base.replace(b"6 0 obj\n" + b" " * 40, b"6%comment\n0 obj\n".ljust(48))
    with pdfacts.open(zs) as doc:
        ann = pdfacts.annotations(doc, 0)
        assert isinstance(ann, tuple) and len(ann) == 1, ann
        assert ann[0].annotation_flags == 4, ann
        assert doc._qpdf.misread() is False


@pytest.mark.parametrize("n", [1, 31, 32, 63, 64])
def test_r8_3_bdc_nested_integer_dup_keeps_main_answer(n: int):
    # Verbatim reviewer construction (task 180): duplicate /A 1 /A 2 inside n
    # nested BDC dictionaries; content-stream duplicates never relax.
    data = _page_pdf(b"/Span " + b"<< /K " * n + b"<< /A 1 /A 2 >>" + b" >>" * n + b" BDC EMC")
    with pdfacts.open(data) as doc:
        for rules in (TextRules.V2, TextRules.V3):
            g = pdfacts.glyphs(doc, 0, rules=rules)
            assert g == _WARN_IN_CONTENT, (rules, g)
        assert any("(content, offset " in w and "duplicated key /A" in w for w in doc.warnings), (
            doc.warnings
        )


@pytest.mark.parametrize("cut", [0, 1, 2, 4])
def test_r8_4_truncated_objstm_flate_keeps_main_answer(cut: int):
    # Verbatim reviewer construction (task 180): object 4 (page dict) inside an
    # ObjStm whose Flate stream is cut by `cut` bytes; ObjStm never relaxes now.
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        3: stream(b"q Q"),
    }
    raw = (
        b"4 0 << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 3 0 R"
        b" /Resources << >> /K 1 /K 2 >>"
    )
    comp = zlib.compress(raw)
    b = build_with_object_stream(objects, [(4, b" " * 300)], {4: 0}, 1)
    s = stream(
        comp[: len(comp) - cut],
        b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode",
    )
    i = b.index(b"7 0 obj\n") + 8
    j = b.index(b"\nendobj", i)
    b = b[:i] + s.ljust(j - i) + b[j:]

    if cut == 0:
        want_w = [
            "stream <input> object stream 7 (object 4 0, offset 6): dictionary has duplicated"
            " key /K; last occurrence overrides earlier ones"
        ]
    else:
        want_w = [
            "stream <input> (offset 254): input stream is complete but output may still be valid",
            "stream <input> object stream 7 (object 4 0, offset 6): dictionary has duplicated"
            " key /K; last occurrence overrides earlier ones",
        ]
    with pdfacts.open(b) as d:
        assert d._qpdf.misread() is True
        assert pdfacts.glyphs(d, 0, rules="v2") == LOST
        assert list(d.warnings) == want_w, list(d.warnings)
    with pdfacts.open(b, limits=Limits(max_forms_per_page=2)) as d:
        with pytest.raises(pdfacts.LimitUncheckedError) as exc:
            pdfacts.paths(d, 0)
        assert exc.value.limit == "max_forms_per_page" and exc.value.allowed == 2


def test_r9_relaxed_requires_exact_stream_prefix_live():
    # Nonblocking point of task 196: on an eligible uncompressed /F 1 /F 4
    # duplicate at header byte 0, the actual warning (with exact prefix
    # `stream <input> `) relaxes, while stripping that prefix or replacing it
    # with `stream <input> object stream 7 ` must not relax.
    data = _page_pdf(
        page_extra=b" /Annots [6 0 R]",
        objects={6: b"<< /Type /Annot /Subtype /Text /Rect [0 0 8 8] /F 1 /F 4 >>"},
    )
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        _ = q._unwalked.get_object((6, 0)).get("/F")
        ws = q.warnings()
        matched = [w for w in ws if "duplicated key /F;" in w and "(object 6 0," in w]
        assert matched, ws
        w = matched[0]
        assert w.startswith("stream <input> "), w
        rules = q._dup_rules_for(None)
        assert rules.relaxed(w) is True, w
        w_no_prefix = w.removeprefix("stream <input> ")
        w_objstm_prefix = w.replace("stream <input> ", "stream <input> object stream 7 ", 1)
        for bad in (w_no_prefix, w_objstm_prefix):
            assert rules.relaxed(bad) is False, bad
            assert qpdf_backend._DUP_KEY_OBJECT.fullmatch(bad) is None, bad
    finally:
        q.close()


def _many_duplicated_keys(count: int) -> bytes:
    entries = b" ".join(b"/K%d 1 /K%d 2" % (i, i) for i in range(count))
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] /Annots [5 0 R] >>",
            5: b"<< /Subtype /Widget /Rect [1 1 4 4] /T (x) /FT /Tx " + entries + b" >>",
        },
        1,
    )


def test_many_duplicated_keys_in_one_object_take_linear_time():
    # Each of the keys written twice gives its own warning; judging them
    # parsed the object again for each, so 1600 keys took about 20 s (#295).
    # Every duplicate is a relaxed integer pair, so the field is known.
    for count in (800, 1600):
        data = _many_duplicated_keys(count)
        with pdfacts.open(data) as doc:
            started = time.process_time()
            found = pdfacts.fields(doc)
            pdfacts.annotations(doc, 0)
            spent = time.process_time() - started
            assert isinstance(found, tuple) and len(found) == 1, found
            assert sum("duplicated key /K" in text for text in doc.warnings) == count
        assert spent < 1.0, (count, spent)
