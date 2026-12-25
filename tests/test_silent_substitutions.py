"""#276: silent engine substitutions must not reach facts as known values.

Decisions of the Lead on issue #276:
- Rotation (R-0): documented page check rule of conventions (:664) applies;
  a /Rotate that is not an integer multiple of 90 (such as (90) or 45) counts
  as 0, with known page ref on cross-check pass. No PageGeometry code change.
- Paths (round 2: every page and every selected appearance, pattern or not):
  paths() gives whole-page Unknown invalid-in-file when QPDF's reading finds a
  listed non-colour operator with operands of wrong type or count; on a scope
  that sets a pattern colour a colour-operator fault keeps the documented
  colour answer. images() is unaffected. Type/count only, no ranges.
- V1 omissions: PDFium-only V1 behaviours documented as pure additions.

Files are built with the byte-level builder (synthetic.builder). Expected
values come from construction and the documented rule (AGENTS.md, rule 2).
Synthetic test inputs only.
"""

from __future__ import annotations

import pytest

import pdfacts
from pdfacts import DisplayColour, LineCap, LineJoin, Rect, Unknown, UnknownReason
from synthetic.builder import PageSpec, build, document, stream

_W_FAULT = Unknown(UnknownReason.INVALID, "w with operands ISO 32000-1 does not allow")
_RG_FAULT = Unknown(UnknownReason.INVALID, "rg with operands ISO 32000-1 does not allow")


def _page_pdf(
    content: bytes,
    *,
    page_extra: bytes = b"",
    resources: bytes = b"<< >>",
    objects: dict[int, bytes] | None = None,
) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources "
                + resources
                + b" /Contents 4 0 R"
                + page_extra
                + b" >>"
            ),
            4: stream(content),
            **(objects or {}),
        },
        1,
    )


def _form_stream(body: bytes, resources: bytes = b"<< >>") -> bytes:
    return stream(body, b"/Type /XObject /Subtype /Form /BBox [0 0 4 4] /Resources " + resources)


# --- 1. Rotation R-0: documented rule pins (no code change) ---------------------


@pytest.mark.parametrize("rotate", [b"45", b"(90)"], ids=["Rotate-45", "Rotate-string-90"])
def test_rotation_non_multiple_and_non_integer_pin_documented_zero(rotate: bytes):
    # Construction writes /Rotate 45 (or (90)) on a 200x120 MediaBox page; by
    # conventions' page check rule a value that is not a multiple of 90 (and a
    # string is not a multiple of 90) counts as 0, and PDFium's page rotation
    # is 0 here so the cross-check agrees: known ref, rotation int 0.
    data = document([PageSpec(b"/MediaBox [0 0 200 120] /Rotate " + rotate, b"")])
    with pdfacts.open(data) as doc:
        page = doc.pages[0]
        rot = page.geometry.rotation
        obj_number = page.ref.object_number
        unit = page.geometry.user_unit
        dw = list(doc.warnings)
    assert rot == 0 and type(rot) is int, rot
    assert isinstance(obj_number, int) and not isinstance(obj_number, bool), obj_number
    assert not isinstance(unit, Unknown), unit
    assert dw == [], dw


# --- 2. Paths P-whole: red-first malformed/incomplete operand tests -------------


def test_issue_276_verbatim_construction_paths_unknown_images_and_v2():
    # Verbatim construction of issue #276: in content order `0 1 rg` (incomplete)
    # precedes `(3) w` (string operand for w), so paths() refuses with the rg
    # detail. No images are drawn, so images() stays (); /Absent Tf still makes
    # V2 text invalid-in-file while V1's omissions are documented.
    data = document(
        [
            PageSpec(
                b"/MediaBox [0 0 80 120] /Rotate 45",
                b"1 0 0 rg 0 1 rg (3) w 1 1 3 3 re B BT /Absent 14 Tf 10 10 Td (A) Tj ET",
            )
        ]
    )
    with pdfacts.open(data) as doc:
        dw0 = list(doc.warnings)
        paths = pdfacts.paths(doc, 0)
        images = pdfacts.images(doc, 0)
        v1 = pdfacts.glyphs(doc, 0, rules="v1")
        v2 = pdfacts.glyphs(doc, 0, rules="v2")
        dw1 = list(doc.warnings)
    assert dw0 == [] and dw1 == [], (dw0, dw1)
    assert paths == _RG_FAULT, paths
    assert images == (), images
    assert isinstance(v1, tuple) and len(v1) == 1 and v1[0].text == "A" and v1[0].size == 14.0, v1
    assert v2 == Unknown(UnknownReason.INVALID, "Tf names a font the resources do not hold"), v2


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"(3) w 1 1 3 3 re S", id="string-w"),
        pytest.param(b"1 2 w 1 1 3 3 re S", id="two-numbers-w"),
        pytest.param(b"/W w 1 1 3 3 re S", id="name-w"),
    ],
)
def test_path_malformed_line_width_gives_unknown_invalid(content: bytes):
    data = _page_pdf(content)
    with pdfacts.open(data) as doc:
        r1 = pdfacts.paths(doc, 0)
        r2 = pdfacts.paths(doc, 0)
    assert r1 == r2 == _W_FAULT, r1


@pytest.mark.parametrize(
    "content, line_width, fill_colour",
    [
        pytest.param(b"2 w 1 1 3 3 re S", 2.0, None, id="valid-w-2"),
        pytest.param(b"0.5 w 1 1 3 3 re S", 0.5, None, id="valid-w-real"),
        pytest.param(
            b"1 0 0 rg 0 1 0 rg 1 1 3 3 re f",
            None,
            DisplayColour(red=0, green=255, blue=0, alpha=255),
            id="valid-rg-green",
        ),
    ],
)
def test_path_clean_line_width_and_colour_controls(content, line_width, fill_colour):
    data = _page_pdf(content)
    with pdfacts.open(data) as doc:
        r = pdfacts.paths(doc, 0)
    assert isinstance(r, tuple) and len(r) == 1, r
    if line_width is not None:
        assert r[0].line_width == line_width, r[0].line_width
    if fill_colour is not None:
        assert r[0].fill_colour == fill_colour, r[0].fill_colour


def test_path_incomplete_fill_and_stroke_colour_give_unknown_invalid():
    with pdfacts.open(_page_pdf(b"1 0 0 rg 0 1 rg 1 1 3 3 re f")) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == _RG_FAULT, got
    rg2 = Unknown(UnknownReason.INVALID, "RG with operands ISO 32000-1 does not allow")
    with pdfacts.open(_page_pdf(b"1 0 RG 1 1 3 3 re S")) as doc:
        got2 = pdfacts.paths(doc, 0)
    assert got2 == rg2, got2


def test_path_negative_width_not_refused_by_operand_type_count_check():
    # Lead's rule: type and count only, NO value ranges and no `w >= 0` check.
    # Whatever existing rule gives for -2 w (line width -2 or invalid-in-file
    # width), it must not be our operand type/count fault detail.
    with pdfacts.open(_page_pdf(b"-2 w 1 1 3 3 re S")) as doc:
        r = pdfacts.paths(doc, 0)
    assert not (isinstance(r, Unknown) and r.detail == _W_FAULT.detail), r


def test_images_unaffected_by_malformed_path_operand_on_same_page():
    # 2x1 DeviceGray image (2 bytes data) drawn by /Im Do on a page that also
    # has malformed `(3) w`: paths() is Unknown invalid-in-file, while images()
    # keeps the constructed 2x1 image (and is stable across call orders).
    raw_img = b"\x00\xff"
    data = _page_pdf(
        b"(3) w q 20 0 0 20 10 10 cm /Im Do Q",
        resources=b"<< /XObject << /Im 10 0 R >> >>",
        objects={
            10: stream(
                raw_img,
                b"/Type /XObject /Subtype /Image /Width 2 /Height 1"
                b" /ColorSpace /DeviceGray /BitsPerComponent 8",
            )
        },
    )
    with pdfacts.open(data) as doc:
        paths = pdfacts.paths(doc, 0)
        im1 = pdfacts.images(doc, 0)
        im2 = pdfacts.images(doc, 0)
    assert paths == _W_FAULT, paths
    assert im1 == im2
    assert isinstance(im1, tuple) and len(im1) == 1, im1
    assert im1[0].pixel_width == 2 and im1[0].pixel_height == 1, im1[0]


@pytest.mark.parametrize(
    "content, detail",
    [
        pytest.param(
            b"/X J 0 0 2 2 re S", "J with operands ISO 32000-1 does not allow", id="J-name"
        ),
        pytest.param(
            b"0 1 j 0 0 2 2 re S", "j with operands ISO 32000-1 does not allow", id="j-count"
        ),
        pytest.param(
            b"(10) M 0 0 2 2 re S", "M with operands ISO 32000-1 does not allow", id="M-string"
        ),
        pytest.param(
            b"[1 2] (0) d 0 0 2 2 re S",
            "d with operands ISO 32000-1 does not allow",
            id="d-bad-phase",
        ),
        pytest.param(
            b"0.1 0.2 g 0 0 2 2 re f", "g with operands ISO 32000-1 does not allow", id="g-count"
        ),
        pytest.param(
            b"/G G 0 0 2 2 re f", "G with operands ISO 32000-1 does not allow", id="G-name"
        ),
        pytest.param(
            b"0 1 0 1 RG 0 0 2 2 re S", "RG with operands ISO 32000-1 does not allow", id="RG-count"
        ),
        pytest.param(
            b"0 1 k 0 0 2 2 re f", "k with operands ISO 32000-1 does not allow", id="k-count"
        ),
        pytest.param(
            b"(DeviceRGB) cs", "cs with operands ISO 32000-1 does not allow", id="cs-string"
        ),
        pytest.param(b"/A /B CS", "CS with operands ISO 32000-1 does not allow", id="CS-count"),
        pytest.param(b"(x) sc", "sc with operands ISO 32000-1 does not allow", id="sc-string"),
        pytest.param(b"/P SC", "SC with operands ISO 32000-1 does not allow", id="SC-name"),
        pytest.param(
            b"1 (x) scn", "scn with operands ISO 32000-1 does not allow", id="scn-bad-type"
        ),
        pytest.param(b"(x) SCN", "SCN with operands ISO 32000-1 does not allow", id="SCN-bad-type"),
        pytest.param(b"0 0 m 10 l", "l with operands ISO 32000-1 does not allow", id="l-count"),
        pytest.param(b"(0) 0 m", "m with operands ISO 32000-1 does not allow", id="m-string"),
        pytest.param(b"0 0 0 0 0 c", "c with operands ISO 32000-1 does not allow", id="c-count"),
        pytest.param(b"0 1 2 v", "v with operands ISO 32000-1 does not allow", id="v-count"),
        pytest.param(b"0 1 2 y", "y with operands ISO 32000-1 does not allow", id="y-count"),
        pytest.param(b"0 0 10 re", "re with operands ISO 32000-1 does not allow", id="re-count"),
        pytest.param(
            b"1 h 0 0 2 2 re S", "h with operands ISO 32000-1 does not allow", id="h-operand"
        ),
        pytest.param(b"1 q Q", "q with operands ISO 32000-1 does not allow", id="q-operand"),
        pytest.param(b"0 Q", "Q with operands ISO 32000-1 does not allow", id="Q-operand"),
        pytest.param(b"1 S", "S with operands ISO 32000-1 does not allow", id="S-operand"),
        pytest.param(b"1 f", "f with operands ISO 32000-1 does not allow", id="f-operand"),
        pytest.param(b"1 n", "n with operands ISO 32000-1 does not allow", id="n-operand"),
    ],
)
def test_path_operator_type_count_allowlist(content: bytes, detail: str):
    data = _page_pdf(content)
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == Unknown(UnknownReason.INVALID, detail), got


def test_clean_operators_used_validly_still_give_known_paths():
    # Valid uses of every signature group in one content: numbers and integers
    # as written, no ranges applied by this check (colours 0..1 valid anyway).
    content = (
        b"q 2 w 0 J 1 j 10 M [3 1] 0 d 0.2 g 0.3 G 0.1 0.2 0.3 rg 0.4 0.5 0.6 RG "
        b"0.1 0.2 0.3 0.4 k 0.5 0.6 0.7 0.8 K /DeviceRGB cs 0.1 0.2 0.3 sc "
        b"/DeviceGray CS 0.4 SC 0 0 m 5 5 l 1 1 2 2 3 3 c 1 2 3 4 v 4 3 2 1 y "
        b"0 0 3 3 re h Q "
        b"0 0 2 2 re S 0 0 2 2 re f 0 0 2 2 re B 0 0 2 2 re n"
    )
    data = _page_pdf(content)
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert isinstance(got, tuple), got


def test_path_fault_inside_drawn_do_form_and_nested_form():
    # Page content `q /X1 Do Q` is clean; form 10 draws form 11 via its own
    # /Resources, and form 11 holds `(3) w`.
    data = _page_pdf(
        b"q /X1 Do Q",
        resources=b"<< /XObject << /X1 10 0 R >> >>",
        objects={
            10: _form_stream(b"0 0 2 2 re f /X2 Do", b"<< /XObject << /X2 11 0 R >> >>"),
            11: _form_stream(b"(3) w 0 0 2 2 re S"),
        },
    )
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
        imgs = pdfacts.images(doc, 0)
    assert got == _W_FAULT, got
    assert imgs == (), imgs


def test_path_fault_in_selected_normal_appearance_only():
    # Two widgets: object 6 selects /On stream 7 (which has `(3) w`) via /AS /On;
    # object 8 has /AP /N states with clean /Off stream 10 and malformed /On
    # stream 7-like object 11 but /AS /Off, so paths() reads its /Off stream 10
    # and must not refuse for the unselected /On 11.
    data = _page_pdf(
        b"",
        page_extra=b" /Annots [6 0 R]",
        objects={
            6: (
                b"<< /Type /Annot /Subtype /Widget /Rect [10 10 20 20]"
                b" /AP << /N << /On 7 0 R /Off 12 0 R >> >> /AS /On >>"
            ),
            7: _form_stream(b"(3) w 0 0 2 2 re S"),
            12: _form_stream(b"0 0 1 1 re f"),
        },
    )
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == _W_FAULT, got

    data_off = _page_pdf(
        b"",
        page_extra=b" /Annots [8 0 R]",
        objects={
            8: (
                b"<< /Type /Annot /Subtype /Widget /Rect [10 10 20 20]"
                b" /AP << /N << /On 11 0 R /Off 12 0 R >> >> /AS /Off >>"
            ),
            11: _form_stream(b"(3) w 0 0 2 2 re S"),
            12: _form_stream(b"0 0 1 1 re f"),
        },
    )
    with pdfacts.open(data_off) as doc:
        got_off = pdfacts.paths(doc, 0)
    assert isinstance(got_off, tuple), got_off
    assert not (isinstance(got_off, Unknown) and got_off.detail == _W_FAULT.detail), got_off


def test_path_scan_warnings_kept_out_of_document_warnings():
    # `(3) w` after a stray-# name `/X#zz` makes QPDF emit a `name with stray #`
    # warning inside the path operand scan's own view. Those warnings must not
    # reach Document.warnings, and the answer must be identical across calls.
    data = _page_pdf(b"/X#zz w (3) w 1 1 3 3 re S")
    with pdfacts.open(data) as doc:
        pdfacts.images(doc, 0)
        after_images = list(doc.warnings)
        r1 = pdfacts.paths(doc, 0)
        r2 = pdfacts.paths(doc, 0)
        after_paths = list(doc.warnings)
    assert after_paths == after_images, (after_images, after_paths)
    assert r1 == r2 == _W_FAULT, (r1, r2)


# --- 3. V1 omissions pins (V1 itself unchanged; measured values) ----------------


def _v1_page(content: bytes) -> bytes:
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /Font << /F1 9 0 R >> >> /Contents 4 0 R >>"
            ),
            4: stream(content),
            9: font,
        },
        1,
    )


def test_v1_absent_font_omission_pin():
    data = _v1_page(b"BT /Absent 14 Tf 10 10 Td (A) Tj ET")
    with pdfacts.open(data) as doc:
        v1 = pdfacts.glyphs(doc, 0, rules="v1")
        dw = list(doc.warnings)
    assert isinstance(v1, tuple) and len(v1) == 1, v1
    assert (v1[0].text, v1[0].size, v1[0].render_mode) == ("A", 14.0, 0), v1[0]
    assert dw == [], dw


def test_v1_out_of_range_integer_tr_omission_pin():
    data = _v1_page(b"BT /F1 14 Tf 3 Tr (A) Tj 19 Tr (B) Tj ET")
    with pdfacts.open(data) as doc:
        v1 = pdfacts.glyphs(doc, 0, rules="v1")
        dw = list(doc.warnings)
    assert isinstance(v1, tuple) and len(v1) == 2, v1
    assert [(g.text, g.render_mode) for g in v1] == [("A", 3), ("B", 3)], v1
    assert dw == [], dw


def test_v1_non_integer_tr_operand_omission_pin():
    # Measured on PDFium 161.0.8216.0 V1: `(3) Tr` resets PDFium's render mode
    # to 0 (so "B" gets render_mode 0 after "A" had 3), silently; V2/V3 refuse
    # whole-page with invalid-in-file.
    data = _v1_page(b"BT /F1 14 Tf 3 Tr (A) Tj (3) Tr (B) Tj ET")
    with pdfacts.open(data) as doc:
        v1 = pdfacts.glyphs(doc, 0, rules="v1")
        v2 = pdfacts.glyphs(doc, 0, rules="v2")
        v3 = pdfacts.glyphs(doc, 0, rules="v3")
        dw = list(doc.warnings)
    assert isinstance(v1, tuple) and len(v1) == 2, v1
    assert [(g.text, g.render_mode) for g in v1] == [("A", 3), ("B", 0)], v1
    assert dw == [], dw
    want = Unknown(UnknownReason.INVALID, "Tr with operands ISO 32000-1 does not allow")
    assert v2 == want and v3 == want, (v2, v3)


# --- Round 2 (#276 review 213, Lead's decisions) --------------------------------

_SCAN_UNREAD_DETAIL = "QPDF cannot read the content to check path operands"

PAT_CELL = stream(
    b"0 0 1 1 re f",
    b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1"
    b" /BBox [0 0 10 10] /XStep 10 /YStep 10 /Resources << >>",
)


def _pattern_page(
    content: bytes, *, page_extra: bytes = b"", objects: dict[int, bytes] | None = None
) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /Pattern << /P 5 0 R >> >> /Contents 4 0 R" + page_extra + b" >>"
            ),
            4: stream(content),
            5: PAT_CELL,
            **(objects or {}),
        },
        1,
    )


def test_devicen_five_component_scn_gives_known_paths():
    tint = stream(
        b"{}",
        b"/FunctionType 4 /Domain [0 1 0 1 0 1 0 1 0 1 0 1 0 1 0 1] /Range [0 1 0 1 0 1]",
    )
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /ColorSpace << /N [/DeviceN [/A /B /C /D /E]"
                b" /DeviceRGB 31 0 R] >> >> /Contents 4 0 R >>"
            ),
            4: stream(b"/N cs 0.1 0.2 0.3 0.4 0.5 scn 10 10 30 30 re B"),
            31: tint,
        },
        1,
    )
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert isinstance(got, tuple) and len(got) == 1, got
    assert got[0].line_width == 1.0 and not isinstance(got[0].subpaths, Unknown), got[0]


def test_large_dash_array_no_arbitrary_count_limit():
    dash = b"[" + b"1 " * 5000 + b"] 0 d 10 10 30 30 re S"
    with pdfacts.open(_page_pdf(dash)) as doc:
        got = pdfacts.paths(doc, 0)
    assert isinstance(got, tuple) and len(got) == 1, got
    assert got[0].line_width == 1.0 and not isinstance(got[0].dash, Unknown), got[0]


@pytest.mark.parametrize(
    "content, expected_op",
    [
        pytest.param(
            b"/Pattern cs /P scn 5 w (3) w 10 10 30 30 re B", "w", id="row1-bad-w-on-pattern"
        ),
        pytest.param(b"/Pattern cs /P scn 10 10 30 re B", "re", id="row2-bad-re-on-pattern"),
        pytest.param(b"/Pattern cs /P scn (20) 5 m 9 9 l 5 l S", "m", id="row3-bad-m-on-pattern"),
    ],
)
def test_reviewer_pattern_page_non_colour_faults_refuse_whole_paths(content, expected_op):
    data = _pattern_page(content)
    want = Unknown(UnknownReason.INVALID, f"{expected_op} with operands ISO 32000-1 does not allow")
    with pdfacts.open(data) as doc:
        r1 = pdfacts.paths(doc, 0)
        r2 = pdfacts.paths(doc, 0)
        im = pdfacts.images(doc, 0)
    assert r1 == r2 == want, (r1, r2)
    assert im == (), im


def test_reviewer_row4_annotation_with_colour_fault_checked_on_its_own():
    data = _pattern_page(
        b"/Pattern cs /P scn 10 10 30 30 re f",
        page_extra=b" /Annots [6 0 R]",
        objects={
            6: b"<< /Type /Annot /Subtype /Square /Rect [50 50 80 80] /AP << /N 7 0 R >> >>",
            7: stream(
                b"0 1 rg (3) w 0 0 2 2 re B",
                b"/Type /XObject /Subtype /Form /BBox [0 0 4 4] /Resources << >>",
            ),
        },
    )
    want = Unknown(UnknownReason.INVALID, "rg with operands ISO 32000-1 does not allow")
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == want, got


def test_pattern_page_colour_fault_keeps_documented_colour_answer():
    data = _pattern_page(b"/Pattern cs /P scn 0 1 rg 10 10 30 30 re f")
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert isinstance(got, tuple) and len(got) == 1, got


def test_pattern_appearance_colour_fault_exempt_but_non_colour_fault_refuses():
    ap_col = stream(
        b"/Pattern cs /P0 scn 0 1 rg 0 0 2 2 re f",
        b"/Type /XObject /Subtype /Form /BBox [0 0 4 4] /Resources << /Pattern << /P0 5 0 R >> >>",
    )
    ap_w = stream(
        b"/Pattern cs /P0 scn (3) w 0 0 2 2 re f",
        b"/Type /XObject /Subtype /Form /BBox [0 0 4 4] /Resources << /Pattern << /P0 5 0 R >> >>",
    )
    for label, body, expect_tuple in (("colour", ap_col, True), ("width", ap_w, False)):
        data = _page_pdf(
            b"",
            page_extra=b" /Annots [6 0 R]",
            objects={
                5: PAT_CELL,
                6: b"<< /Type /Annot /Subtype /Square /Rect [10 10 30 30] /AP << /N 7 0 R >> >>",
                7: body,
            },
        )
        with pdfacts.open(data) as doc:
            got = pdfacts.paths(doc, 0)
        if expect_tuple:
            assert isinstance(got, tuple), (label, got)
        else:
            assert got == _W_FAULT, (label, got)


def test_stray_close_bracket_in_xobject_dict_case():
    # `expected endobj` on object 9 is a warning, not an exception: with point 4
    # narrowed to exceptions only it leaves the page to the operand check, which
    # enters form 10 and finds `(3) w` (string operand for `w`) from construction.
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /XObject 9 0 R >> /Contents 4 0 R >>"
            ),
            4: stream(b"/X1 Do"),
            9: b"<< /X1 10 0 R >> ]",
            10: _form_stream(b"(3) w 0 0 2 2 re S"),
        },
        1,
    )
    want = Unknown(UnknownReason.INVALID, "w with operands ISO 32000-1 does not allow")
    with pdfacts.open(data) as doc:
        r1 = pdfacts.paths(doc, 0)
        r2 = pdfacts.paths(doc, 0)
    assert r1 == r2 == want, (r1, r2)


@pytest.mark.parametrize(
    "content, detail",
    [
        pytest.param(
            b"2 2 cm 10 10 30 30 re B",
            "cm with operands ISO 32000-1 does not allow",
            id="cm-2-nums",
        ),
        pytest.param(
            b"2 0 0 2 0 cm 10 10 30 30 re B",
            "cm with operands ISO 32000-1 does not allow",
            id="cm-5-nums",
        ),
    ],
)
def test_reviewer_cm_malformed_operand_refuses_paths(content: bytes, detail: str):
    with pdfacts.open(_page_pdf(content)) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == Unknown(UnknownReason.INVALID, detail), got


def test_valid_cm_six_numbers_control():
    with pdfacts.open(_page_pdf(b"1 0 0 1 5 6 cm 10 10 30 30 re S")) as doc:
        got = pdfacts.paths(doc, 0)
    assert isinstance(got, tuple) and len(got) == 1, got


def test_reviewer_bad_do_operands_refused():
    data = _page_pdf(
        b"1 /X Do",
        resources=b"<< /XObject << /X 10 0 R >> >>",
        objects={10: _form_stream(b"0 0 2 2 re f")},
    )
    want = Unknown(UnknownReason.INVALID, "Do with operands ISO 32000-1 does not allow")
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == want, got


@pytest.mark.parametrize(
    "content, expected",
    [
        pytest.param(
            b"0 1 rg\x80 10 10 30 30 re f",
            Unknown(UnknownReason.INVALID, "rg with operands ISO 32000-1 does not allow"),
            id="0-1-rg-80",
        ),
        pytest.param(
            b"0 1\x80rg 10 10 30 30 re f",
            Unknown(UnknownReason.INVALID, "rg with operands ISO 32000-1 does not allow"),
            id="0-1-80-rg",
        ),
        pytest.param(
            b"(3)\xffw 10 10 30 30 re S",
            _W_FAULT,
            id="3-ff-w",
        ),
    ],
)
def test_reviewer_pdfium_white_80_ff_operands(content: bytes, expected: Unknown):
    with pdfacts.open(_page_pdf(content)) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == expected, got


def test_reviewer_pdfium_white_name_x_ff_do():
    data = _page_pdf(
        b"/X\xff Do 20 20 30 30 re S",
        resources=b"<< /XObject << /X 10 0 R >> >>",
        objects={10: _form_stream(b"(3) w 0 0 2 2 re S")},
    )
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == _W_FAULT, got


def test_scan_exception_unknown_filter_gives_paths_unreadable():
    raw_form = _form_stream(b"0 0 2 2 re f").replace(b"<< ", b"<< /Filter /NoSuchFilterXYZ ", 1)
    data = _page_pdf(
        b"/X Do 10 10 30 30 re S",
        resources=b"<< /XObject << /X 10 0 R >> >>",
        objects={10: raw_form},
    )
    want = Unknown(UnknownReason.UNREADABLE, _SCAN_UNREAD_DETAIL)
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == want, got


@pytest.mark.parametrize("prefix", [b"(a) ", b"(a\x0b) "], ids=["string", "string-vtab"])
def test_string_operand_left_before_m_gives_unknown_paths(prefix: bytes):
    # m receives three operands (the string and two numbers), not two numbers.
    with pdfacts.open(_page_pdf(prefix + b"0 0 m 1 0 l S ")) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == Unknown(UnknownReason.INVALID, "m with operands ISO 32000-1 does not allow"), got


# --- Round 3 (review 221) -------------------------------------------------------


def test_appearance_under_undecodable_filter_keeps_main_placeholder():
    # Review 221 blocking 2: QPDF cannot decode the appearance stream, so main's
    # convention already makes that annotation's facts unknown (one unknown
    # path and one unknown image beside the page's facts). The scan's exception
    # for that annotation must not take the whole page down with it.
    data = _page_pdf(
        b"1 0 0 rg 10 10 30 30 re f",
        page_extra=b" /Annots [5 0 R]",
        objects={
            5: b"<< /Type /Annot /Subtype /Square /Rect [50 50 80 80] /AP << /N 6 0 R >> >>",
            6: stream(b"0 0 5 5 re f", b"/Filter /Foo"),
        },
    )
    why = Unknown(UnknownReason.UNREADABLE, "QPDF cannot decode the appearance stream")
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
        pictures = pdfacts.images(doc, 0)
    assert isinstance(got, tuple), got
    assert len(got) == 2
    page_path, annot_path = got
    assert page_path.fill_colour == DisplayColour(255, 0, 0, 255)
    assert page_path.subpaths[0].rect == Rect(10.0, 10.0, 40.0, 40.0)
    assert page_path.ref.annotation is None
    assert annot_path.ref.annotation is not None
    assert annot_path.ref.annotation.annotation_index == 0
    assert annot_path.ref.annotation.kind == "Square"
    assert annot_path.subpaths == why, annot_path
    assert annot_path.line_width == why
    assert annot_path.fill == why
    assert annot_path.fill_colour == why
    assert isinstance(pictures, tuple) and len(pictures) == 1
    assert pictures[0].corners == why


def test_unclosed_dict_warning_boundary_for_issue_297():
    # Boundary pin for issue #297 (review 221 blocking 3, decision of Lead:
    # refused content warnings move to #297 because 8 of main's tests pin known
    # answers there). `<<` is never closed: QPDF warns `parse error while
    # reading object` and swallows the rest of the content, so the scan sees no
    # operand fault and discards the warning. PDFium reads on and gives main's
    # known rectangle with hairline width 0.0 and black fill and stroke.
    data = _page_pdf(b"<< 1 n 5 w (3) w 10 10 30 30 re B")
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
        heard = list(doc.warnings)
    assert isinstance(got, tuple), got
    assert len(got) == 1
    (path,) = got
    assert path.subpaths[0].rect == Rect(10.0, 10.0, 40.0, 40.0)
    assert path.stroke is True
    assert path.line_width == 0.0
    assert path.fill_colour == DisplayColour(0, 0, 0, 255)
    assert path.stroke_colour == DisplayColour(0, 0, 0, 255)
    assert any("parse error while reading object" in w for w in heard), heard


@pytest.mark.parametrize(
    ("content", "attr", "expected"),
    [
        pytest.param(b"1.0 J 10 50 m 90 50 l 10 w S", "line_cap", LineCap.ROUND, id="J-1.0"),
        pytest.param(b"2.0 J 10 50 m 90 50 l 10 w S", "line_cap", LineCap.SQUARE, id="J-2.0"),
        pytest.param(b"0.0 J 10 50 m 90 50 l 10 w S", "line_cap", LineCap.BUTT, id="J-0.0"),
        pytest.param(
            b"0.0 j 20 30 m 80 30 l 80 90 l 20 w S", "line_join", LineJoin.MITER, id="j-0.0"
        ),
        pytest.param(
            b"1.0 j 20 30 m 80 30 l 80 90 l 20 w S", "line_join", LineJoin.ROUND, id="j-1.0"
        ),
        pytest.param(
            b"2.0 j 20 30 m 80 30 l 80 90 l 20 w S", "line_join", LineJoin.BEVEL, id="j-2.0"
        ),
    ],
)
def test_J_and_j_accept_whole_valued_reals(content, attr, expected):
    # Whole-valued reals: verified by rendering on PDFium 161.0.8216.0 that
    # `0.0`/`1.0`/`2.0` render pixel-identically to `0`/`1`/`2` (nothing substituted).
    with pdfacts.open(_page_pdf(content)) as doc:
        got = pdfacts.paths(doc, 0)
    assert isinstance(got, tuple), got
    assert getattr(got[0], attr) == expected, got


def test_J_still_refuses_a_string_operand():
    with pdfacts.open(_page_pdf(b"(1) J 10 50 m 90 50 l 10 w S")) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == Unknown(UnknownReason.INVALID, "J with operands ISO 32000-1 does not allow"), got


def test_non_pattern_scope_with_colour_fault_first_gives_that_colour_fault():
    # On a page that sets no pattern colour a colour fault is not exempt: the
    # first fault in scan order is `rg` here, before `(y) w`.
    with pdfacts.open(_page_pdf(b"(x) rg (y) w 0 0 2 2 re S")) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == Unknown(UnknownReason.INVALID, "rg with operands ISO 32000-1 does not allow"), got


def test_scan_colour_operator_set_matches_reader_exemption_set():
    from pdfacts.backends import qpdf as qpdf_backend
    from pdfacts.graphics.reader import _PATH_COLOUR_OPS

    assert qpdf_backend._PATH_COLOUR_OPS == _PATH_COLOUR_OPS


_MEM_CHILD = r"""
import json
import resource
import sys
import warnings

import pdfacts

warnings.simplefilter("ignore")
FACTOR = 1 if sys.platform == "darwin" else 1024
data = sys.stdin.buffer.read()
with pdfacts.open(
    data, limits=pdfacts.Limits(max_forms_per_page=5000, max_items_per_page=50000)
) as doc:
    found = pdfacts.paths(doc, 0)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR
ok = isinstance(found, tuple)
n = len(found) if ok else -1
print(json.dumps({"ok": ok, "n": n, "peak": peak}))
"""

# Re-exec from a tiny parent so on Linux the child's ru_maxrss is not the
# pytest process's pre-exec address space size (same idiom as #255 tests).
_MEM_SMALL_PARENT = (
    "import subprocess, sys; data = sys.stdin.buffer.read(); "
    "r = subprocess.run([sys.executable, '-c', sys.argv[1]], input=data, timeout=120); "
    "sys.exit(r.returncode)"
)


def test_form_with_pdfium_white_drawn_300_times_keeps_one_scratch_copy():
    # One ~1 MiB form holding 0x80 and 0xFF (inside a comment line, so replacing
    # them by spaces keeps tokens intact) drawn 300 times: one copy in the
    # scan's scratch document, not 300. Bound is far below the ~300 MiB peak
    # measured without the cache and above main's ~50 MiB peak (review 221).
    import json
    import subprocess
    import sys

    pad_len = 1024 * 1024 - 3
    pad = b"%" + b"\x80\xff" * (pad_len // 2) + b"\n"
    form = stream(
        pad + b"0 0 1 1 re f",
        b"/Type /XObject /Subtype /Form /BBox [0 0 2 2]",
    )
    data = _page_pdf(
        b" ".join([b"/X Do"] * 300),
        resources=b"<< /XObject << /X 5 0 R >> >>",
        objects={5: form},
    )
    done = subprocess.run(
        [sys.executable, "-c", _MEM_SMALL_PARENT, _MEM_CHILD],
        input=data,
        capture_output=True,
        timeout=180,
        check=True,
    )
    info = json.loads(done.stdout.decode().strip().splitlines()[-1])
    assert info["ok"] and info["n"] == 300, info
    assert info["peak"] < 120 * 2**20, info


# --- Review 230 final checks -----------------------------------------------------


def test_annotation_drawing_foo_filter_form_still_gives_page_unreadable():
    # Review 230: an appearance draws `/F Do` from a form under `/Filter /Foo`
    # whose plain bytes are `0 0 1 rg (3) w 10 10 30 30 re B`. PDFium reads those
    # undecoded bytes as content and draws blue with width 0; QPDF raises on
    # `/Foo`, so the scan cannot check that form and gives whole-page unreadable
    # (annotation's facts on PDFium are not all unknown, so decision-2 exemption
    # does not apply). Must fail if `unreadable` is skipped for every annotation.
    inner = stream(
        b"0 0 1 rg (3) w 10 10 30 30 re B",
        b"/Type /XObject /Subtype /Form /BBox [0 0 100 100] /Filter /Foo",
    )
    outer = stream(
        b"/F Do",
        b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
        b" /Resources << /XObject << /F 10 0 R >> >>",
    )
    data = _page_pdf(
        b"0 0 2 2 re f",
        page_extra=b" /Annots [5 0 R]",
        objects={
            5: b"<< /Type /Annot /Subtype /Square /Rect [50 50 150 150] /AP << /N 6 0 R >> >>",
            6: outer,
            10: inner,
        },
    )
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == Unknown(UnknownReason.UNREADABLE, _SCAN_UNREAD_DETAIL), got


@pytest.mark.parametrize(
    ("content", "op"),
    [
        pytest.param(b"1.5 J 10 50 m 90 50 l 10 w S", "J", id="J-1.5"),
        pytest.param(b"1.5 j 20 30 m 80 30 l 80 90 l 20 w S", "j", id="j-1.5"),
    ],
)
def test_J_and_j_refuse_non_whole_reals(content: bytes, op: str):
    # Only whole-valued reals are accepted: accepting any real fails this test.
    with pdfacts.open(_page_pdf(content)) as doc:
        got = pdfacts.paths(doc, 0)
    assert got == Unknown(
        UnknownReason.INVALID, f"{op} with operands ISO 32000-1 does not allow"
    ), got


def test_raw_0x0b_between_3_and_w_is_not_read_as_3w_by_scan():
    # QPDF takes 0x0B for white space and reads `3 w`; PDFium does not and draws
    # with width 0. In the scan's copy 0x0B becomes non-white-space 0x01, so `w`
    # reaches the scan without its one number: Unknown invalid-in-file.
    data = _page_pdf(b"5 w 3\x0b w 10 10 30 30 re B")
    want = Unknown(UnknownReason.INVALID, "w with operands ISO 32000-1 does not allow")
    with pdfacts.open(data) as doc:
        got = pdfacts.paths(doc, 0)
        pictures = pdfacts.images(doc, 0)
    assert got == want, got
    assert isinstance(pictures, tuple), pictures


def test_raw_0x0b_after_w_keeps_page_answer():
    # 0x0B right after `w` also joins the token in the copy (`w\x01`), which the
    # listed-operator scan skips, as PDFium reads no `w` there: known width stays
    # the default 1.0 (measured on PDFium 161.0.8216.0 on main before the change).
    with pdfacts.open(_page_pdf(b"3 w\x0b 10 10 30 30 re S")) as doc:
        got = pdfacts.paths(doc, 0)
    assert isinstance(got, tuple) and len(got) == 1, got
    assert got[0].line_width == 1.0, got
