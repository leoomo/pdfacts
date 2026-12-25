"""paths() and images() of a page with an annotation appearance give one answer on
every call and whatever was read first (issue #243).

Each file is built byte by byte. The expected values come from the construction:
an integer beyond 64 bits written as /Side of a stream dictionary (QPDF's
warning names the object and its offset whatever rule relaxes a duplicated key;
under #195 a plain /Length duplicate relaxes, so the mis-read case uses /Side),
and the placement of the appearance's
0 0 4 4 re f on the annotation's /Rect [20 20 60 60] from its /BBox [0 0 4 4].
"""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path as FsPath

import pytest

import pdfacts
from pdfacts import DisplayColour, TextRules, Unknown, UnknownReason
from pdfacts.core.geometry import Rect
from pdfacts.core.refs import AnnotationRef, GraphicRef
from pdfacts.graphics.images import Image
from pdfacts.graphics.paths import FillRule, Path

sys.path.insert(0, str(FsPath(__file__).parent))
from synthetic.builder import build, build_with_object_stream, stream  # noqa: E402
from test_text_rules_v2 import page  # noqa: E402

_PAGE = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << >>"
_ANNOT = b"<< /Type /Annot /Subtype /Square /Rect [20 20 60 60] /AP << /N 7 0 R >> >>"
_FORM_7 = stream(b"0 0 4 4 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 4 4]")
_AP_DETAIL = "QPDF warns that it misread an object of the file"
_ANNOT_REF = AnnotationRef(
    page_index=0, annotation_index=0, kind="Square", object_number=6, generation=0
)
_WHY = Unknown(UnknownReason.UNREADABLE, _AP_DETAIL)

# An annotation whose facts are unknown is one path and one image, each with
# the annotation's reference and every value unknown with the reason ("Paths
# and images"). Page content q Q draws neither a path nor an image.
EXPECTED_UNKNOWN_PATH = Path(
    ref=GraphicRef(page_index=0, annotation=_ANNOT_REF, drawing_index=0),
    subpaths=_WHY,
    fill=_WHY,
    stroke=_WHY,
    fill_colour=_WHY,
    stroke_colour=_WHY,
    line_width=_WHY,
    dash=_WHY,
    line_cap=_WHY,
    line_join=_WHY,
    annotation_flags=_WHY,
    written_line_width=_WHY,
    matrix=_WHY,
    form_depth=_WHY,
    clip_count=_WHY,
)
EXPECTED_UNKNOWN_IMAGE = Image(
    ref=GraphicRef(page_index=0, annotation=_ANNOT_REF, drawing_index=1),
    corners=_WHY,
    pixel_width=_WHY,
    pixel_height=_WHY,
    colour_space=_WHY,
    bits_per_pixel=_WHY,
    annotation_flags=_WHY,
)

# Integer beyond 64 bits in a key of a stream dictionary: QPDF's warning names
# the object and its offset whatever rule relaxes a duplicated key.
_OVERFLOW = b"18446744073709551617"


def file_with_stream4(entries: bytes) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: _PAGE + b" /Contents 4 0 R /Annots [6 0 R] >>",
            4: stream(b"q Q", entries),
            6: _ANNOT,
            7: _FORM_7,
        },
        1,
    )


def file_with_contents_array() -> bytes:
    # Two parts joined as PDFium joins them: q and Q separated by a space.
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: _PAGE + b" /Contents [4 0 R 12 0 R] /Annots [6 0 R] >>",
            4: stream(b"q"),
            12: stream(b"Q", b"/Side " + _OVERFLOW),
            6: _ANNOT,
            7: _FORM_7,
        },
        1,
    )


def file_with_form_in_content() -> bytes:
    # The page content draws form 12 (/X1 Do); form 12's own stream dictionary
    # holds the overflow integer. Form 12 draws one rectangle on the page.
    resources = b"<< /XObject << /X1 12 0 R >> >>"
    page_dict = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources "
        + resources
        + b" /Contents 4 0 R /Annots [6 0 R] >>"
    )
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: page_dict,
            4: stream(b"q /X1 Do Q"),
            12: stream(
                b"0 0 2 2 re f",
                b"/Type /XObject /Subtype /Form /BBox [0 0 2 2] /Side " + _OVERFLOW,
            ),
            6: _ANNOT,
            7: _FORM_7,
        },
        1,
    )


def file_issue_243() -> bytes:
    # The exact construction of issue #243 (page from tests/test_text_rules_v2.py).
    return page(
        b"",
        objects={
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << >>"
            b" /Contents 4 0 R /Annots [6 0 R] >>",
            4: stream(b"q Q", b"/Side " + _OVERFLOW),
            6: b"<< /Type /Annot /Subtype /Square /Rect [20 20 60 60] /AP << /N 7 0 R >> >>",
            7: stream(b"0 0 4 4 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 4 4]"),
        },
    )


def file_with_warning_in_appearance_resources() -> bytes:
    # QPDF warns of appearance 9's /Resources (a key with #00, here written in
    # an indirect /XObject dictionary) only when it reads those resources.
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: _PAGE + b" /Contents 4 0 R /Annots [6 0 R] >>",
            4: stream(b"q Q"),
            6: b"<< /Type /Annot /Subtype /Square /Rect [20 20 60 60] /AP << /N 7 0 R >> >>",
            7: stream(
                b"0 0 4 4 re f",
                b"/Type /XObject /Subtype /Form /BBox [0 0 4 4] /Resources 11 0 R",
            ),
            11: b"<< /XObject << /Fx#00 12 0 R >> >>",
            12: stream(b"0 0 1 1 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 1 1]"),
        },
        1,
    )


# --- the issue's exact example: one answer whatever was read first ------------


def test_issue_example_paths_agree_across_calls_and_read_orders():
    data = file_issue_243()
    # Construction: page content `q Q` draws nothing; the annotation's appearance
    # facts are unknown because QPDF mis-reads content object 4 (overflow integer
    # in /Side, never relaxed), so paths() gives one placeholder Path.
    with pdfacts.open(data) as doc:
        pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        after_glyphs = pdfacts.paths(doc, 0)
        assert after_glyphs == (EXPECTED_UNKNOWN_PATH,)
        assert any("(object 4 0," in w and "18446744073709551617" in w for w in doc.warnings)

    with pdfacts.open(data) as doc:
        first = pdfacts.paths(doc, 0)
        second = pdfacts.paths(doc, 0)
        third = pdfacts.paths(doc, 0)
        assert first == second == third == (EXPECTED_UNKNOWN_PATH,)

    with pdfacts.open(data) as doc:
        pdfacts.images(doc, 0)
        after_images = pdfacts.paths(doc, 0)
    assert after_images == (EXPECTED_UNKNOWN_PATH,)


def test_issue_example_images_agree_across_calls_and_read_orders():
    data = file_issue_243()
    # Construction: one placeholder Image (EXPECTED_UNKNOWN_IMAGE) of the unknown
    # appearance, whatever was read before.
    with pdfacts.open(data) as doc:
        pdfacts.glyphs(doc, 0, rules=TextRules.V2)
        after_glyphs = pdfacts.images(doc, 0)
        assert after_glyphs == (EXPECTED_UNKNOWN_IMAGE,)

    with pdfacts.open(data) as doc:
        first = pdfacts.images(doc, 0)
        second = pdfacts.images(doc, 0)
        third = pdfacts.images(doc, 0)
        assert first == second == third == (EXPECTED_UNKNOWN_IMAGE,)

    with pdfacts.open(data) as doc:
        pdfacts.paths(doc, 0)
        after_paths = pdfacts.images(doc, 0)
    assert after_paths == (EXPECTED_UNKNOWN_IMAGE,)


# --- exact expected values from construction and conventions ------------------


def test_overflow_in_page_content_gives_unknown_appearance_paths_every_time():
    data = file_with_stream4(b"/Side " + _OVERFLOW)
    with pdfacts.open(data) as doc:
        results = [pdfacts.paths(doc, 0) for _ in range(3)]
        assert all(r == (EXPECTED_UNKNOWN_PATH,) for r in results)
        assert doc.warnings  # QPDF warned of object 4


def test_overflow_in_page_content_gives_unknown_appearance_images_every_time():
    data = file_with_stream4(b"/Side " + _OVERFLOW)
    with pdfacts.open(data) as doc:
        results = [pdfacts.images(doc, 0) for _ in range(3)]
        assert all(r == (EXPECTED_UNKNOWN_IMAGE,) for r in results)
        assert doc.warnings


def test_overflow_in_second_content_part_gives_one_answer_on_every_call():
    data = file_with_contents_array()
    with pdfacts.open(data) as doc:
        p1, p2 = pdfacts.paths(doc, 0), pdfacts.paths(doc, 0)
        i1, i2 = pdfacts.images(doc, 0), pdfacts.images(doc, 0)
    assert p1 == p2 == (EXPECTED_UNKNOWN_PATH,)
    assert i1 == i2 == (EXPECTED_UNKNOWN_IMAGE,)


def test_overflow_in_a_form_the_page_draws_gives_one_answer_on_every_call():
    data = file_with_form_in_content()
    with pdfacts.open(data) as doc:
        p1, p2 = pdfacts.paths(doc, 0), pdfacts.paths(doc, 0)
        i1, i2 = pdfacts.images(doc, 0), pdfacts.images(doc, 0)
    assert p1 == p2
    assert isinstance(p1, tuple) and len(p1) == 2
    # Drawing indices are shared by paths and images in drawing order: the
    # page's rectangle from form 12 is 0, the annotation's placeholder path 1.
    expected_path = dataclasses.replace(
        EXPECTED_UNKNOWN_PATH,
        ref=GraphicRef(page_index=0, annotation=_ANNOT_REF, drawing_index=1),
    )
    assert p1[1] == expected_path
    # The form's rectangle is still drawn, with its colour unknown where QPDF
    # warns that it misread an object ("Paths and images").
    assert isinstance(p1[0].fill_colour, Unknown)
    assert p1[0].annotation_flags is None  # from the page's content, no annotation
    expected_image = dataclasses.replace(
        EXPECTED_UNKNOWN_IMAGE,
        ref=GraphicRef(page_index=0, annotation=_ANNOT_REF, drawing_index=2),
    )
    assert i1 == i2 == (expected_image,)


# --- Lead's named read orders: images after glyphs, paths after words ---------


@pytest.mark.parametrize("kind", ["overflow-in-4", "overflow"])
@pytest.mark.parametrize("rules", [TextRules.V1, TextRules.V2, TextRules.V3])
def test_images_after_glyphs_are_the_same_on_every_call_and_order(kind, rules):
    data = file_issue_243() if kind == "overflow-in-4" else file_with_stream4(b"/Side " + _OVERFLOW)
    with pdfacts.open(data) as doc:
        pdfacts.glyphs(doc, 0, rules=rules)
        after_first = pdfacts.images(doc, 0)
        after_second = pdfacts.images(doc, 0)

    with pdfacts.open(data) as doc:
        fresh_images = [pdfacts.images(doc, 0) for _ in range(2)]

    assert after_first == after_second == (EXPECTED_UNKNOWN_IMAGE,)
    assert fresh_images == [(EXPECTED_UNKNOWN_IMAGE,), (EXPECTED_UNKNOWN_IMAGE,)]


@pytest.mark.parametrize("kind", ["overflow-in-4", "overflow"])
@pytest.mark.parametrize("rules", [TextRules.V1, TextRules.V2, TextRules.V3])
def test_paths_after_words_are_the_same_on_every_call_and_order(kind, rules):
    data = file_issue_243() if kind == "overflow-in-4" else file_with_stream4(b"/Side " + _OVERFLOW)
    with pdfacts.open(data) as doc:
        pdfacts.words(doc, 0, rules=rules)
        after_first = pdfacts.paths(doc, 0)
        after_second = pdfacts.paths(doc, 0)

    with pdfacts.open(data) as doc:
        fresh_paths = [pdfacts.paths(doc, 0) for _ in range(2)]

    assert after_first == after_second == (EXPECTED_UNKNOWN_PATH,)
    assert fresh_paths == [(EXPECTED_UNKNOWN_PATH,), (EXPECTED_UNKNOWN_PATH,)]


@pytest.mark.parametrize("first_reader", ["glyphs", "words", "annotations", "widgets"])
def test_other_readers_before_paths_and_images_give_constructed_unknowns(first_reader):
    data = file_with_stream4(b"/Side " + _OVERFLOW)
    readers = {
        "glyphs": lambda d: pdfacts.glyphs(d, 0),
        "words": lambda d: pdfacts.words(d, 0),
        "annotations": lambda d: pdfacts.annotations(d, 0),
        "widgets": lambda d: pdfacts.widgets(d, 0),
    }
    with pdfacts.open(data) as doc:
        readers[first_reader](doc)
        p1, p2 = pdfacts.paths(doc, 0), pdfacts.paths(doc, 0)
        i1, i2 = pdfacts.images(doc, 0), pdfacts.images(doc, 0)
    assert p1 == p2 == (EXPECTED_UNKNOWN_PATH,)
    assert i1 == i2 == (EXPECTED_UNKNOWN_IMAGE,)


def test_images_first_then_paths_matches_paths_first_then_images():
    data = file_with_stream4(b"/Side " + _OVERFLOW)
    with pdfacts.open(data) as doc:
        i_first = pdfacts.images(doc, 0)
        p_after = pdfacts.paths(doc, 0)
        i_second = pdfacts.images(doc, 0)
    with pdfacts.open(data) as doc:
        p_first = pdfacts.paths(doc, 0)
        i_after = pdfacts.images(doc, 0)
        p_second = pdfacts.paths(doc, 0)
    assert i_first == i_after == i_second == (EXPECTED_UNKNOWN_IMAGE,)
    assert p_first == p_after == p_second == (EXPECTED_UNKNOWN_PATH,)


# --- warnings heard while reading the appearances themselves ------------------


def test_warning_in_appearance_resources_gives_same_answer_on_every_call():
    data = file_with_warning_in_appearance_resources()
    with pdfacts.open(data) as doc:
        p1, p2 = pdfacts.paths(doc, 0), pdfacts.paths(doc, 0)
        i1, i2 = pdfacts.images(doc, 0), pdfacts.images(doc, 0)

    assert p1 == p2
    assert i1 == i2
    # Once the warning of the appearance's resources has been heard before the
    # appearance is decided, the appearance's facts are unknown ("Paths and
    # images"): one path and one image, all of their values unknown.
    assert p1 == (EXPECTED_UNKNOWN_PATH,)
    assert i1 == (EXPECTED_UNKNOWN_IMAGE,)


# --- control: clean page keeps its constructed facts on every call ------------


def test_clean_page_keeps_its_constructed_path_and_no_images_on_every_order():
    data = file_with_stream4(b"")

    def check(doc) -> None:
        found = pdfacts.paths(doc, 0)
        assert isinstance(found, tuple) and len(found) == 1
        path = found[0]
        assert not isinstance(path.subpaths, Unknown)
        assert len(path.subpaths) == 1
        sub = path.subpaths[0]
        # 0 0 4 4 re in a /BBox [0 0 4 4] stream placed on /Rect [20 20 60 60]:
        # scale 10 in both axes, moved by (20, 20).
        assert sub.rect == Rect(20.0, 20.0, 60.0, 60.0)
        assert path.fill is FillRule.NONZERO  # f
        assert path.stroke is False
        assert path.fill_colour == DisplayColour(0, 0, 0, 255)  # default black fill
        assert path.annotation_flags == 0  # no /F, 0 ("Paths and images")
        assert path.ref.annotation == _ANNOT_REF
        assert pdfacts.images(doc, 0) == ()

    with pdfacts.open(data) as doc:
        check(doc)
        check(doc)

    for reader in (pdfacts.glyphs, pdfacts.words, pdfacts.annotations):
        with pdfacts.open(data) as doc:
            reader(doc, 0)
            check(doc)


# --- Task 134 review of #243: warning repeated in words already in warnings ----

_COLOUR_PAIR_UNKNOWN = Unknown(
    UnknownReason.UNREADABLE,
    "a pattern colour or colour space is set here, PDFium reports a colour of its own,"
    " and QPDF cannot read the content's colours path by path",
)


def _truncated_objstm_pattern_pdf(*, in_appearance: bool) -> bytes:
    # Pattern object 9 (`<< /PatternType 2 >>`) inside an ObjStm whose Flate data is
    # cut short: QPDF warns "input stream is complete but output may still be valid"
    # (a warning that already sits in Document.warnings from open(), so Document.warnings
    # never changes while paths() is called). Built exactly per task-134's repro.
    import struct
    import zlib

    o = b"<< /PatternType 2 >>"
    if not in_appearance:
        page_extra = b"/Contents 4 0 R /Resources << /Pattern << /P 9 0 R >> >>"
        content = stream(b"q /Pattern cs /P scn Q 0 0 4 4 re f")
        extra: dict[int, bytes] = {}
    else:
        page_extra = b"/Contents 4 0 R /Resources << >> /Annots [5 0 R]"
        content = stream(b"q Q")
        extra = {
            5: b"<< /Type /Annot /Subtype /Square /Rect [20 20 60 60] /F 4 /AP << /N 6 0 R >> >>",
            6: stream(
                b"q /Pattern cs /P scn 0 0 4 4 re f Q",
                b"/Type /XObject /Subtype /Form /BBox [0 0 4 4]"
                b" /Resources << /Pattern << /P 9 0 R >> >>",
            ),
        }
    b = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] " + page_extra + b" >>",
            4: content,
            **extra,
        },
        [(9, o)],
        {9: 0},
        1,
    )
    cut = zlib.compress(b"9 0 " + o + b" ")[:-2]
    h = (
        b[: b.index(b"7 0 obj")]
        + b"7 0 obj\n"
        + stream(cut, b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode")
        + b"\nendobj\n"
    )
    i = b.index(b"8 0 obj")

    def row(n: int) -> bytes:
        return struct.pack(">BIH", 1, n, 0)

    return h + b[i:].replace(row(i), row(len(h))).replace(
        b"startxref\n%d" % i, b"startxref\n%d" % len(h)
    )


def test_task134_page_pattern_fill_unknown_on_every_call_whatever_first():
    data = _truncated_objstm_pattern_pdf(in_appearance=False)
    for first_reader in (None, "images", "glyphs"):
        with pdfacts.open(data) as d:
            w = d.warnings
            if first_reader == "images":
                assert pdfacts.images(d, 0) == ()
            elif first_reader == "glyphs":
                pdfacts.glyphs(d, 0)
            fills = [pdfacts.paths(d, 0) for _ in range(3)]
            for p in fills:
                assert isinstance(p, tuple) and len(p) == 1, p
                assert p[0].fill_colour == _COLOUR_PAIR_UNKNOWN, (first_reader, p[0].fill_colour)
            assert fills[0] == fills[1] == fills[2]
            assert pdfacts.images(d, 0) == ()
            # Public warnings stay deduplicated and unchanged.
            assert d.warnings == w


def test_task134_appearance_pattern_unknown_on_every_call_whatever_first():
    data = _truncated_objstm_pattern_pdf(in_appearance=True)
    for first_reader in (None, "images", "glyphs"):
        with pdfacts.open(data) as d:
            if first_reader == "images":
                pdfacts.images(d, 0)
            elif first_reader == "glyphs":
                pdfacts.glyphs(d, 0)
            found = [pdfacts.paths(d, 0) for _ in range(3)]
            for p in found:
                assert isinstance(p, tuple) and len(p) == 1, p
                path = p[0]
                assert not isinstance(path.subpaths, Unknown)
                assert path.annotation_flags == 4
                assert path.fill_colour == _COLOUR_PAIR_UNKNOWN, (first_reader, path.fill_colour)
            assert found[0] == found[1] == found[2]
            assert pdfacts.images(d, 0) == ()


# --- Task 161 (#243 review): ObjStm spent by earlier readers, independent red ----


def _reviewer_shared_objstm_pdf() -> bytes:
    # Reviewer task-161 verbatim construction: pattern 9 is `<< /PatternType 2 >>`
    # inside truncated Flate object stream 7 (with `(abc)` object 10 that the
    # annotation's /Contents also names). Page content sets `/P` (in ObjStm 7),
    # while annotation 5's appearance 6 has its own clean, uncompressed pattern
    # 11 (`/G`) and paints `1 0 0 rg` red after `Q` restores the graphics state.
    import struct
    import zlib

    o = b"<< /PatternType 2 >>"
    b = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Annots [5 0 R]"
                b" /Contents 4 0 R /Resources << /Pattern << /P 9 0 R >> >> >>"
            ),
            11: o,
            5: (
                b"<< /Type /Annot /Subtype /Square /Rect [20 20 60 60] /F 4"
                b" /Contents 10 0 R /AP << /N 6 0 R >> >>"
            ),
            6: stream(
                b"q /Pattern cs /G scn Q 1 0 0 rg 0 0 4 4 re f",
                b"/Type /XObject /Subtype /Form /BBox [0 0 4 4]"
                b" /Resources << /Pattern << /G 11 0 R >> >>",
            ),
            4: stream(b"q /Pattern cs /P scn Q 0 0 4 4 re f"),
        },
        [(9, o), (10, b"(abc)")],
        {9: 0, 10: 1},
        1,
    )
    cut = zlib.compress(b"9 0 10 21 " + o + b" (abc) ")[:-2]
    h = (
        b[: b.index(b"7 0 obj")]
        + b"7 0 obj\n"
        + stream(cut, b"/Type /ObjStm /N 2 /First 10 /Filter /FlateDecode")
        + b"\nendobj\n"
    )
    i = b.index(b"8 0 obj")

    def row(n: int) -> bytes:
        return struct.pack(">BIH", 1, n, 0)

    return h + b[i:].replace(row(i), row(len(h))).replace(
        b"startxref\n%d" % i, b"startxref\n%d" % len(h)
    )


_RED_FILL = DisplayColour(255, 0, 0, 255)
_AP_RED_REF = AnnotationRef(
    page_index=0, annotation_index=0, kind="Square", object_number=5, generation=0
)


def _assert_page_unread_and_appearance_red(found):
    # Expected from construction:
    # - item 0 is the page's rectangle (`annotation is None`, drawing_index 0): page
    #   content sets `/P` whose object 9 sits in the truncated ObjStm 7, and reading
    #   the page's colours hears QPDF's warning -> fill unread with _COLOUR_PAIR_UNKNOWN;
    # - item 1 is annotation 5's appearance rectangle (`/Rect` [20 20 60 60] mapped from
    #   `/BBox` [0 0 4 4], `/F` 4, drawing_index 1): its stream 6 restores colour with
    #   `Q`, sets `1 0 0 rg` red and fills -> fill_colour is red (its clean pattern /G
    #   is uncompressed object 11 and independent of ObjStm 7).
    assert isinstance(found, tuple) and len(found) == 2, found
    page_path, ap_path = found
    assert page_path.ref == GraphicRef(page_index=0, annotation=None, drawing_index=0)
    assert page_path.annotation_flags is None
    assert page_path.fill_colour == _COLOUR_PAIR_UNKNOWN, page_path.fill_colour
    assert ap_path.ref == GraphicRef(page_index=0, annotation=_AP_RED_REF, drawing_index=1)
    assert ap_path.annotation_flags == 4
    assert ap_path.fill_colour == _RED_FILL, ap_path.fill_colour


@pytest.mark.parametrize(
    "prior",
    [None, "images", "annotations", "images_twice", "words"],
    ids=["fresh", "images-first", "annotations-first", "images-twice", "words-first"],
)
def test_t161_shared_objstm_page_unknown_and_independent_appearance_red_all_orders(prior):
    data = _reviewer_shared_objstm_pdf()
    # Fresh documents with different first readers (verbatim reviewer repro).
    with pdfacts.open(data) as doc:
        w = doc.warnings
        if prior == "images":
            pdfacts.images(doc, 0)
        elif prior == "annotations":
            pdfacts.annotations(doc, 0)
        elif prior == "images_twice":
            pdfacts.images(doc, 0)
            pdfacts.images(doc, 0)
        elif prior == "words":
            pdfacts.words(doc, 0)
        p1 = pdfacts.paths(doc, 0)
        i1 = pdfacts.images(doc, 0)
        p2 = pdfacts.paths(doc, 0)
        i2 = pdfacts.images(doc, 0)
        assert i1 == i2 == (), (prior, i1, i2)
        _assert_page_unread_and_appearance_red(p1)
        assert p1 == p2, (prior, p1, p2)
        assert doc.warnings == w, (prior, doc.warnings, w)
        assert doc._qpdf.misread() is False

    # One document read in many interleaved orders (no reopening between calls).
    with pdfacts.open(data) as doc:
        w = doc.warnings
        _assert_page_unread_and_appearance_red(pdfacts.paths(doc, 0))
        pdfacts.annotations(doc, 0)
        _assert_page_unread_and_appearance_red(pdfacts.paths(doc, 0))
        assert pdfacts.images(doc, 0) == ()
        _assert_page_unread_and_appearance_red(pdfacts.paths(doc, 0))
        assert doc.warnings == w


def _two_pages_sharing_pattern_in_objstm() -> bytes:
    # Reviewer's graphics-only cross-page variant of task 134's script:
    # Kids [3 0 R 5 0 R], Count 2, object 3 copied as 5 (both use /P in ObjStm 7).
    import struct
    import zlib

    o = b"<< /PatternType 2 >>"
    page_body = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300]"
        b" /Contents 4 0 R /Resources << /Pattern << /P 9 0 R >> >> >>"
    )
    b = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
            3: page_body,
            5: page_body,
            4: stream(b"q /Pattern cs /P scn Q 0 0 4 4 re f"),
        },
        [(9, o)],
        {9: 0},
        1,
    )
    cut = zlib.compress(b"9 0 " + o + b" ")[:-2]
    h = (
        b[: b.index(b"7 0 obj")]
        + b"7 0 obj\n"
        + stream(cut, b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode")
        + b"\nendobj\n"
    )
    i = b.index(b"8 0 obj")

    def row(n: int) -> bytes:
        return struct.pack(">BIH", 1, n, 0)

    return h + b[i:].replace(row(i), row(len(h))).replace(
        b"startxref\n%d" % i, b"startxref\n%d" % len(h)
    )


@pytest.mark.parametrize(
    "prior",
    [None, "images1", "images0", "paths1", "images1_paths1_images0"],
    ids=["fresh", "images-page1", "images-page0", "paths-page1", "interleaved"],
)
def test_t161_first_page_using_shared_pattern_not_depended_on_prior_pages(prior):
    data = _two_pages_sharing_pattern_in_objstm()
    with pdfacts.open(data) as d:
        w = d.warnings
        if prior == "images1":
            assert pdfacts.images(d, 1) == ()
        elif prior == "images0":
            assert pdfacts.images(d, 0) == ()
        elif prior == "paths1":
            r = pdfacts.paths(d, 1)
            assert isinstance(r, tuple) and len(r) == 1 and r[0].fill_colour == _COLOUR_PAIR_UNKNOWN
        elif prior == "images1_paths1_images0":
            pdfacts.images(d, 1)
            pdfacts.paths(d, 1)
            pdfacts.images(d, 0)
        # Page 0 and page 1 both use pattern 9 in the same truncated ObjStm 7;
        # every page's own colour read sees QPDF's warning on every call.
        for _ in range(3):
            r0 = pdfacts.paths(d, 0)
            assert isinstance(r0, tuple) and len(r0) == 1, r0
            assert r0[0].fill_colour == _COLOUR_PAIR_UNKNOWN, (prior, r0[0].fill_colour)
            assert pdfacts.images(d, 0) == ()
        assert d.warnings == w


# --- Task 173 (#243 round 8): shared selection view contract ------------------


@pytest.mark.parametrize(
    "annots, first_obj, second_obj",
    [
        pytest.param(b"[8 0 R 12 0 R]", 8, 12, id="bad-then-clean"),
        pytest.param(b"[12 0 R 8 0 R]", 12, 8, id="clean-then-bad"),
    ],
)
def test_r8_selection_warning_leaves_all_appearances_undecided_in_both_orders(
    annots, first_obj, second_obj
):
    from test_pattern_paths import FORM, RECT, page_file

    # Construction: page content paints blue (`0 0 1 rg`), annotation 8's appearance
    # 9 names bad `/Resources` 11 (`/Fx#00` -> QPDF mis-reads during selection), and
    # annotation 12's appearance 13 is an independent green square with clean inline
    # resources. Lead's decision for the one shared selection view: warnings heard
    # while selecting appearances leave EVERY appearance of that page undecided
    # (one placeholder unknown path and one placeholder unknown image per appearance),
    # while the page's own blue path stays blue.
    extra = {
        8: b"<< /Type /Annot /Subtype /Square /Rect [100 100 140 130] /AP << /N 9 0 R >> >>",
        9: stream(
            b"1 0 0 rg 0 0 10 10 re f",
            FORM + b" /Resources 11 0 R",
        ),
        11: b"<< /XObject << /Fx#00 7 0 R >> >>",
        12: b"<< /Type /Annot /Subtype /Square /Rect [100 100 140 130] /AP << /N 13 0 R >> >>",
        13: stream(b"0 1 0 rg 0 0 10 10 re f", FORM + b" /Resources << >>"),
    }
    data = page_file(b"0 0 1 rg" + RECT + b"f", annots=annots, extra=extra)
    blue = DisplayColour(0, 0, 255, 255)
    unk = Unknown(UnknownReason.UNREADABLE, "QPDF warns that it misread an object of the file")
    with pdfacts.open(data) as doc:
        p1, i1 = pdfacts.paths(doc, 0), pdfacts.images(doc, 0)
        p2, i2 = pdfacts.paths(doc, 0), pdfacts.images(doc, 0)
        assert p1 == p2 and i1 == i2
    assert isinstance(p1, tuple) and len(p1) == 3, p1
    assert [x.fill_colour for x in p1] == [blue, unk, unk], [x.fill_colour for x in p1]
    assert p1[0].ref.annotation is None and p1[0].annotation_flags is None
    assert (
        p1[1].ref.annotation.annotation_index == 0
        and p1[1].ref.annotation.object_number == first_obj
    )
    assert (
        p1[2].ref.annotation.annotation_index == 1
        and p1[2].ref.annotation.object_number == second_obj
    )
    assert p1[1].subpaths == unk and p1[2].subpaths == unk
    assert isinstance(i1, tuple) and len(i1) == 2, i1
    assert all(isinstance(x.corners, Unknown) and x.corners == unk for x in i1)
