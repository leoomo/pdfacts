"""max_forms_per_page with string and other non-name operands of Do and gs,
and string operands of Tf (#271).

Every file is synthetic, built byte by byte. What PDFium draws is measured
with PDFium's own page objects and bitmap rendering through `pypdfium2.raw`,
never through pdfacts, and the expected numbers come from the construction.
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import pypdfium2.raw as pdfium_c
import pytest

import pdfacts
from pdfacts import LimitExceededError, Limits, LimitUncheckedError, Unknown, UnknownReason

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build, stream  # noqa: E402

PAGE_W, PAGE_H = 200, 200

# Form object 10 paints a 40 x 40 rectangle; the four keys stand for the
# name operand (/F), the string operand ("F"), the boolean true (/true) and
# the boolean false (/false) that PDFium's GetString reads.
FORM_40 = stream(b"0 0 40 40 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 40 40]")

GLYPH_T3 = stream(b"100 0 0 100 100 d1 0 0 80 80 re f")
TYPE3 = (
    b"<< /Type /Font /Subtype /Type3 /BaseFont /T3Base /FontBBox [0 0 100 100]"
    b" /FontMatrix [0.01 0 0 0.01 0 0] /CharProcs << /a 31 0 R >>"
    b" /Encoding << /Differences [97 /a] >> /FirstChar 97 /LastChar 97 /Widths [100] >>"
)
HELV = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"

# Object 20 is an empty soft mask group form: a mask whose group paints
# nothing has alpha 0 everywhere, so PDFium masks away the red rectangle.
EMPTY_GROUP = stream(b"", b"/Type /XObject /Subtype /Form /BBox [0 0 200 200]")


def _load(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    doc = pdfium_c.FPDF_LoadMemDocument(buf, len(data), None)
    assert doc
    page = pdfium_c.FPDF_LoadPage(doc, 0)
    assert page
    return buf, doc, page


def pdfium_form_objects(data: bytes) -> list[tuple[float, float, float, float]]:
    """The bounds PDFium gives the form XObjects of page 0's content.

    Read straight from PDFium's page object list, never from pdfacts.
    """
    buf, doc, page = _load(data)
    try:
        boxes = []
        for i in range(pdfium_c.FPDFPage_CountObjects(page)):
            obj = pdfium_c.FPDFPage_GetObject(page, i)
            # Type 5 is FPDF_PAGEOBJ_FORM (measured, PDFium 161).
            if pdfium_c.FPDFPageObj_GetType(obj) == 5:
                x0, y0, x1, y1 = (ctypes.c_float() for _ in range(4))
                pdfium_c.FPDFPageObj_GetBounds(obj, x0, y0, x1, y1)
                boxes.append(
                    (round(x0.value, 1), round(y0.value, 1), round(x1.value, 1), round(y1.value, 1))
                )
        return boxes
    finally:
        pdfium_c.FPDF_ClosePage(page)
        pdfium_c.FPDF_CloseDocument(doc)


def pdfium_text_boxes(data: bytes) -> list[tuple[float, float, float, float]]:
    """The bounds of every top-level page object PDFium creates (type 1 text,
    type 5 form), in drawing order, straight from PDFium."""
    buf, doc, page = _load(data)
    try:
        boxes = []
        for i in range(pdfium_c.FPDFPage_CountObjects(page)):
            obj = pdfium_c.FPDFPage_GetObject(page, i)
            x0, y0, x1, y1 = (ctypes.c_float() for _ in range(4))
            pdfium_c.FPDFPageObj_GetBounds(obj, x0, y0, x1, y1)
            boxes.append(
                (round(x0.value, 1), round(y0.value, 1), round(x1.value, 1), round(y1.value, 1))
            )
        return boxes
    finally:
        pdfium_c.FPDF_ClosePage(page)
        pdfium_c.FPDF_CloseDocument(doc)


def pdfium_red_pixels(data: bytes) -> int:
    """How many pure-red pixels PDFium renders on page 0 (BGRx bitmap)."""
    buf, doc, page = _load(data)
    try:
        bmp = pdfium_c.FPDFBitmap_Create(PAGE_W, PAGE_H, 0)
        try:
            pdfium_c.FPDFBitmap_FillRect(bmp, 0, 0, PAGE_W, PAGE_H, 0xFFFFFFFF)
            pdfium_c.FPDF_RenderPageBitmap(bmp, page, 0, 0, PAGE_W, PAGE_H, 0, 0)
            stride = pdfium_c.FPDFBitmap_GetStride(bmp)
            raw = ctypes.string_at(pdfium_c.FPDFBitmap_GetBuffer(bmp), stride * PAGE_H)
            red = 0
            for y in range(PAGE_H):
                row = raw[y * stride : (y + 1) * stride]
                for x in range(PAGE_W):
                    off = x * 4
                    if row[off + 2] > 200 and row[off] < 50 and row[off + 1] < 50:
                        red += 1
            return red
        finally:
            pdfium_c.FPDFBitmap_Destroy(bmp)
    finally:
        pdfium_c.FPDF_ClosePage(page)
        pdfium_c.FPDF_CloseDocument(doc)


def do_pdf(content: bytes, xobject_body: bytes) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources "
                b"<< /XObject << " + xobject_body + b" >> >> /Contents 4 0 R >>"
            ),
            4: stream(content),
            10: FORM_40,
            11: FORM_40,
            12: FORM_40,
        },
        1,
    )


XOBJ_F = b"/F 10 0 R /true 11 0 R /false 12 0 R"


@pytest.mark.parametrize(
    "content, pdfium_forms",
    [
        (b"/F Do", 1),
        (b"(F) Do", 1),
        (b"true Do", 1),
        (b"(true) Do", 1),
        (b"(F) (F) Do", 1),  # last operand (both F)
        (b"(F) Do (F) Do", 2),
    ],
    ids=["name-F", "string-F", "bool-true", "string-true", "two-strings-F-F", "two-string-Dos"],
)
def test_do_string_or_form_drawn_by_pdfium_is_not_left_uncounted(content, pdfium_forms):
    # PDFium draws `pdfium_forms` form objects (from PDFium itself).
    assert len(pdfium_form_objects(do_pdf(content, XOBJ_F))) == pdfium_forms

    data = do_pdf(content, XOBJ_F)
    if content.startswith(b"/F"):
        # A name operand is counted as before: 1 form parse per drawing.
        with pdfacts.open(data, limits=Limits(max_forms_per_page=pdfium_forms)) as doc:
            doc.pages[0]
        return
    # Non-name operand: refused with LimitUncheckedError so the count can
    # never fall below what PDFium parses (#271 plan).
    with pdfacts.open(data, limits=Limits(max_forms_per_page=pdfium_forms)) as doc:
        with pytest.raises(LimitUncheckedError) as raised:
            doc.pages[0]
    assert raised.value.limit == "max_forms_per_page"


@pytest.mark.parametrize("operand", [b"(off) (F) Do", b"(F) (off) Do"], ids=["off-F", "F-off"])
def test_do_string_operand_uses_last_operand_per_pdfium(operand):
    # Keys: /F -> form 10, /off -> form 12; PDFium draws only the last one.
    content = operand
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources "
                b"<< /XObject << /F 10 0 R /off 12 0 R >> >> /Contents 4 0 R >>"
            ),
            4: stream(content),
            10: FORM_40,
            12: stream(
                b"1 0 0 rg 0 0 20 20 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]"
            ),
        },
        1,
    )
    boxes = pdfium_form_objects(data)
    expected_box = (0.0, 0.0, 40.0, 40.0) if operand == b"(off) (F) Do" else (0.0, 0.0, 20.0, 20.0)
    assert boxes == [expected_box]
    # Both /F and /off name forms, so non-name Do refuses either way.
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(LimitUncheckedError):
            doc.pages[0]


def test_do_non_name_with_no_forms_in_resources_is_allowed():
    # PDFium draws nothing for integer 0, and the XObject dictionary holds no
    # form (only an image or non-form dictionary): count stays 0, limit 0 passes.
    image = stream(
        b"\x00",
        b"/Type /XObject /Subtype /Image /Width 1 /Height 1 "
        b"/ColorSpace /DeviceGray /BitsPerComponent 8",
    )
    data_no_form = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources "
                b"<< /XObject << /I 10 0 R >> >> /Contents 4 0 R >>"
            ),
            4: stream(b"0 Do"),
            10: image,
        },
        1,
    )
    assert pdfium_form_objects(data_no_form) == []
    assert (
        pdfacts.open(data_no_form, limits=Limits(max_forms_per_page=1))._qpdf.parsed_streams(0) == 0
    )
    with pdfacts.open(data_no_form, limits=Limits(max_forms_per_page=1)) as doc:
        doc.pages[0]


def gs_pdf(content: bytes, states_body: bytes) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources "
                b"<< /ExtGState << " + states_body + b" >> >> /Contents 4 0 R >>"
            ),
            4: stream(content),
            20: EMPTY_GROUP,
            21: b"<< /Type /ExtGState /SMask << /Type /Mask /S /Alpha /G 20 0 R >> >>",
            22: b"<< /Type /ExtGState /SMasExtra << /Type /Mask /S /Alpha /G 20 0 R >> >>",
            23: b"<< /Type /ExtGState /SMasOther << /Type /Mask /S /Alpha /G 20 0 R >> >>",
        },
        1,
    )


@pytest.mark.parametrize(
    "content, states, red_px",
    [
        (b"1 0 0 rg 0 0 200 200 re f", b"/GS 21 0 R", 40000),
        (b"/GS gs 1 0 0 rg 0 0 200 200 re f", b"/GS 21 0 R", 0),
        (b"(GS) gs 1 0 0 rg 0 0 200 200 re f", b"/GS 21 0 R", 0),
        (b"true gs 1 0 0 rg 0 0 200 200 re f", b"/true 21 0 R", 0),
        (b"(true) gs 1 0 0 rg 0 0 200 200 re f", b"/true 21 0 R", 0),
        (b"0 gs 1 0 0 rg 0 0 200 200 re f", b"/GS 21 0 R", 40000),
    ],
    ids=["no-gs", "name-GS", "string-GS", "bool-true", "string-true", "int-0"],
)
def test_gs_mask_application_by_pdfium_matches_construction(content, states, red_px):
    # PDFium rendering itself: the empty mask group masks the red rectangle to
    # zero red pixels only where PDFium applies the state.
    assert pdfium_red_pixels(gs_pdf(content, states)) == red_px


@pytest.mark.parametrize(
    "operand",
    [b"(GS)", b"true", b"(true)"],
    ids=["string-GS", "bool-true", "string-true"],
)
def test_gs_non_name_with_mask_group_is_refused(operand):
    # PDFium applies the mask (red pixels 0), so its group stream is parsed.
    content = operand + b" gs 1 0 0 rg 0 0 200 200 re f"
    key = b"/GS" if operand == b"(GS)" else b"/true"
    data = gs_pdf(content, key + b" 21 0 R")
    assert pdfium_red_pixels(data) == 0
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        with pytest.raises(LimitUncheckedError) as raised:
            doc.pages[0]
    assert raised.value.limit == "max_forms_per_page"


def test_gs_non_name_without_mask_group_is_allowed():
    # State 24 holds no mask group; PDFium masks nothing (40000 red pixels).

    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources "
                b"<< /ExtGState << /GS 24 0 R >> >> /Contents 4 0 R >>"
            ),
            4: stream(b"(GS) gs 1 0 0 rg 0 0 200 200 re f"),
            24: b"<< /Type /ExtGState /ca 1 >>",
        },
        1,
    )
    assert pdfium_red_pixels(data) == 40000
    assert pdfacts.open(data, limits=Limits(max_forms_per_page=1))._qpdf.parsed_streams(0) == 0
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        doc.pages[0]


def test_named_gs_finds_mask_group_under_smas_prefix_key():
    # PDFium takes any key beginning with the four bytes `SMas` as /SMask:
    # rendering with /GS naming state 22 (mask under /SMasExtra) masks red to 0.
    # pdfacts must count that group stream (1 parse), not only /SMask's.
    data = gs_pdf(b"/GS gs 1 0 0 rg 0 0 200 200 re f", b"/GS 22 0 R")
    assert pdfium_red_pixels(data) == 0
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        doc.pages[0]
        assert doc._qpdf.parsed_streams(0) == 1
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as doc:
        assert doc._qpdf.parsed_streams(0) == 1


def _inherited_resources_pdf(content: bytes, resources: bytes) -> bytes:
    """Only the middle page inherits the resources. Object 9 is malformed."""
    plain = b"<< /Type /Page /Parent 2 0 R /Resources << >> /Contents 6 0 R >>"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: (
                b"<< /Type /Pages /MediaBox [0 0 200 200] /Kids [3 0 R 4 0 R 5 0 R]"
                b" /Count 3 /Resources << " + resources + b" >> >>"
            ),
            3: plain,
            4: b"<< /Type /Page /Parent 2 0 R /Contents 7 0 R >>",
            5: plain,
            6: stream(b"q Q"),
            7: stream(content),
            9: b"]",
            10: FORM_40,
            20: EMPTY_GROUP,
        },
        1,
    )


@pytest.mark.parametrize("operand", [b"(F) ", b""], ids=["string", "missing"])
@pytest.mark.parametrize(
    "operator, resources, detail",
    [
        (b"Do", b"/XObject << /F 10 0 R >>", "Do has no name operand and /XObject contains a form"),
        (
            b"gs",
            b"/ExtGState << /F << /SMasExtra << /G 20 0 R >> >> >>",
            "gs has no name operand and a state in /ExtGState has a mask group",
        ),
    ],
    ids=["Do", "gs"],
)
@pytest.mark.parametrize(
    "limits, name, allowed",
    [
        (Limits(max_forms_per_page=3), "max_forms_per_page", 3),
        (Limits(max_content_bytes_per_page=1000), "max_content_bytes_per_page", 1000),
        (
            Limits(max_forms_per_page=3, max_content_bytes_per_page=1000),
            "max_content_bytes_per_page",
            1000,
        ),
    ],
    ids=["forms", "bytes", "both"],
)
def test_refusal_explains_the_non_name_operand(
    operand, operator, resources, detail, limits, name, allowed
):
    data = _inherited_resources_pdf(operand + operator, resources)
    with pdfacts.open(data, limits=limits) as doc:
        with pytest.raises(LimitUncheckedError) as raised:
            doc.pages[1]
        assert raised.value.limit == name
        assert raised.value.allowed == allowed
        assert raised.value.reason == Unknown(
            UnknownReason.UNREADABLE, f"cannot count page 1 because {detail}"
        )
        assert doc.warnings == ()
        doc.pages[2]


@pytest.mark.parametrize(
    "operator, resources",
    [
        (b"Do", b"/XObject << /F 10 0 R /Unused 9 0 R >>"),
        (b"gs", b"/ExtGState << /F << >> /Unused << /SMasExtra << /G 9 0 R >> >> >>"),
    ],
    ids=["Do", "gs"],
)
@pytest.mark.parametrize(
    "limits",
    [
        Limits(max_forms_per_page=3),
        Limits(max_content_bytes_per_page=1000),
        Limits(max_forms_per_page=3, max_content_bytes_per_page=1000),
    ],
    ids=["forms", "bytes", "both"],
)
def test_non_name_count_can_warn_about_an_unselected_resource(operator, resources, limits):
    data = _inherited_resources_pdf(b"(F) " + operator, resources)
    with pdfacts.open(data) as doc:
        doc.pages[1]
        assert doc.warnings == ()
    named = _inherited_resources_pdf(b"/F " + operator, resources)
    with pdfacts.open(named, limits=limits) as doc:
        doc.pages[1]
        assert doc.warnings == ()
    with pdfacts.open(data, limits=limits) as doc:
        assert pdfacts.annotations(doc, 0) == ()
        assert doc.warnings == ()
        # A misread still takes precedence, even when Do also finds a form.
        with pytest.raises(LimitUncheckedError) as raised:
            doc.pages[1]
        assert "misread an object" in raised.value.reason.detail
        (warning,) = doc.warnings
        assert "(object 9 0, offset " in warning
        assert "unexpected array close" in warning
        with pytest.raises(LimitUncheckedError):
            doc.pages[2]
        annotations = pdfacts.annotations(doc, 0)
        assert isinstance(annotations, Unknown)
        assert annotations.reason is UnknownReason.UNREADABLE
        assert doc.warnings == (warning,)


def test_non_name_gs_does_not_read_unrelated_state_entries():
    data = _inherited_resources_pdf(b"(F) gs", b"/ExtGState << /F << /Other 9 0 R >> >>")
    with pdfacts.open(data, limits=Limits(max_forms_per_page=3)) as doc:
        doc.pages[1]
        assert doc.warnings == ()


def _tf_bounds_expected(x0: float, y0: float) -> tuple[float, float, float, float]:
    # From construction: /Widths 100, FontMatrix 0.01, font size 100, char 'a'.
    return (round(x0, 1), round(y0, 1), round(x0 + 100.0, 1), round(y0 + 100.0, 1))


def tf_pdf(page_content: bytes, page_resources: bytes, form_obj: bytes | None = None) -> bytes:
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources "
            + page_resources
            + b" /Contents 4 0 R >>"
        ),
        4: stream(page_content),
        30: TYPE3,
        31: GLYPH_T3,
        32: HELV,
    }
    if form_obj is not None:
        objs[40] = form_obj
    return build(objs, 1)


def test_tf_string_operand_selects_type3_font_as_pdfium_reads_it():
    # PDFium places a text object with the Type 3 font's exact advance box:
    # proves PDFium reads (T3) as font name /T3, not from pdfacts.
    data = tf_pdf(b"BT (T3) 100 Tf 10 100 Td (a) Tj ET", b"<< /Font << /T3 30 0 R >> >>")
    assert pdfium_text_boxes(data) == [_tf_bounds_expected(10.0, 100.0)]
    # Fallback check with no matching font gives different PDFium bounds.
    other = tf_pdf(b"BT (T3) 100 Tf 10 100 Td (a) Tj ET", b"<< >>")
    assert pdfium_text_boxes(other) != [_tf_bounds_expected(10.0, 100.0)]
    # Counted by #266's Type 3 reachability: 257 for this 1-parse glyph proc.
    with pdfacts.open(data, limits=Limits(max_forms_per_page=257)) as doc:
        doc.pages[0]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=256)) as doc:
        with pytest.raises(LimitExceededError) as raised:
            doc.pages[0]
    assert raised.value.found == 257


@pytest.mark.parametrize(
    "form_resources",
    [
        b" /Resources << /Font << /T3 30 0 R >> >>",
        None,
    ],
    ids=["own-resources", "inherited-page-resources"],
)
def test_tf_string_operand_of_type3_font_counted_inside_forms(form_resources):
    f_dict = stream(
        b"BT (T3) 100 Tf 10 100 Td (a) Tj ET",
        b"/Type /XObject /Subtype /Form /BBox [0 0 200 200]" + (form_resources or b""),
    )
    page_res = (
        b"<< /XObject << /F 40 0 R >> /Font << /T3 30 0 R >> >>"
        if form_resources is None
        else b"<< /XObject << /F 40 0 R >> >>"
    )
    data = tf_pdf(b"/F Do", page_res, f_dict)
    # PDFium draws form object covering the Type 3 glyph box from construction.
    assert pdfium_text_boxes(data) == [_tf_bounds_expected(10.0, 100.0)]
    # 1 form parse + 257 Type 3 glyph bound = 258; both counted once for page.
    with pdfacts.open(data, limits=Limits(max_forms_per_page=258)) as doc:
        doc.pages[0]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=257)) as doc:
        with pytest.raises(LimitExceededError) as raised:
            doc.pages[0]
    assert raised.value.found == 258


def test_tf_long_string_operand_uses_full_string_bytes_like_pdfium():
    # 255-byte string operand finds a key of 255 bytes in PDFium (strings are
    # not cut to 254 like name tokens; measured 2026-12-25).
    key = b"K" * 255
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /"
            + key
            + b" 30 0 R >> >> /Contents 4 0 R >>",
            4: stream(b"BT (" + key + b") 100 Tf 10 100 Td (a) Tj ET"),
            30: TYPE3,
            31: GLYPH_T3,
        },
        1,
    )
    assert pdfium_text_boxes(data) == [_tf_bounds_expected(10.0, 100.0)]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=257)) as doc:
        doc.pages[0]
