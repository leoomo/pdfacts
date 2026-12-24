"""Facts of widgets and annotations read in the quiet view (#202, #190).

`widgets()` fills `contents`, `colour` and `appearance` as `annotations()`
does (#202), and both `Annotation` and `Widget` have `written_page`, the
object `/P` names (#190, as its last comment renames and refines it). These
four reads go through `_QuietView` so that a QPDF warning they cause costs
only them. Files come from the byte-level builder and expected values from
their construction (AGENTS.md, rule 2); the sweep values are those of
tests/test_annotations.py.
"""

from __future__ import annotations

import dataclasses

import pytest

import pdfacts
from pdfacts import (
    AnnotationAppearance,
    DeviceColour,
    DisplayColour,
    Limits,
    Unknown,
    UnknownReason,
)
from pdfacts.annotation import reader as annotation_reader
from pdfacts.annotation.model import Annotation
from pdfacts.backends import pdfium as pdfium_backend
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.core.geometry import Matrix, Rect
from pdfacts.core.refs import AnnotationRef, ObjectRef
from synthetic.builder import build, stream
from test_annotations import SWEEP_VALUES

INVALID = UnknownReason.INVALID
UNREADABLE = UnknownReason.UNREADABLE
DISAGREE = UnknownReason.ENGINES_DISAGREE

P_NOT_REF_DETAIL = "the /P of the annotation is not a reference to a dictionary"

# Fixed object numbers of the furniture every file here shares.
FONT_OBJ = 90
PAGE0_STREAM = 91
PAGE1_STREAM = 92
AP_STREAM = 93  # /BBox [0 0 40 40] /Matrix [2 0 0 2 1 0]
AP_PLAIN_STREAM = 94  # /BBox [0 0 20 10], no /Matrix
NON_PAGE_DICT = 95  # an ordinary dictionary that is no page
PLAIN_STREAM = 96  # a stream object (not a reference to a dictionary)

AP_EXPECTED = AnnotationAppearance(
    ref=ObjectRef(object_number=AP_STREAM, generation=0),
    bbox=Rect(0.0, 0.0, 40.0, 40.0),
    matrix=Matrix(2.0, 0.0, 0.0, 2.0, 1.0, 0.0),
)
AP_PLAIN_EXPECTED = AnnotationAppearance(
    ref=ObjectRef(object_number=AP_PLAIN_STREAM, generation=0),
    bbox=Rect(0.0, 0.0, 20.0, 10.0),
    matrix=None,
)


def furniture() -> dict[int, bytes]:
    return {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        FONT_OBJ: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        PAGE0_STREAM: stream(b"BT /F1 12 Tf 20 40 Td (page zero) Tj ET 0 1 0 rg 10 60 30 20 re f"),
        PAGE1_STREAM: stream(b"BT /F1 12 Tf 20 40 Td (page one) Tj ET 1 0 0 rg 20 70 30 20 re f"),
        AP_STREAM: stream(
            b"0 0 m 12 0 l S",
            b"/Type /XObject /Subtype /Form /BBox [0 0 40 40] /Matrix [2 0 0 2 1 0]",
        ),
        AP_PLAIN_STREAM: stream(
            b"0 0 m 6 0 l S", b"/Type /XObject /Subtype /Form /BBox [0 0 20 10]"
        ),
        NON_PAGE_DICT: b"<< /Kind /JustADictionary /Number 7 >>",
        PLAIN_STREAM: stream(b"hello"),
    }


def page_dict(page_number: int, annots: bytes) -> bytes:
    resources = b" /Resources << /Font << /F1 " + b"%d 0 R" % FONT_OBJ + b" >> >>"
    content = b" /Contents %d 0 R" % (PAGE0_STREAM if page_number == 3 else PAGE1_STREAM)
    annots_entry = b" /Annots [" + annots + b"]" if annots else b""
    return (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
        + resources
        + content
        + annots_entry
        + b" >>"
    )


def two_pages(
    widget_extra: bytes = b"",
    link_extra: bytes = b"",
    widget_p: bytes = b"/P 3 0 R",
    link_p: bytes = b"/P 4 0 R",
    extra_objects: dict[int, bytes] | None = None,
    annots0: bytes | None = None,
    annots1: bytes = b"",
) -> bytes:
    widget = (
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (w) /Rect [10 10 110 30] /F 4 "
        + widget_p
        + b" "
        + widget_extra
        + b" >>"
    )
    link = (
        b"<< /Type /Annot /Subtype /Link /Rect [10 10 110 30] /F 4 "
        + link_p
        + b" "
        + link_extra
        + b" >>"
    )
    objects = {
        **furniture(),
        5: widget,
        7: link,
        3: page_dict(3, b"5 0 R 7 0 R" if annots0 is None else annots0),
        4: page_dict(4, annots1),
        **(extra_objects or {}),
    }
    return build(objects, 1)


def read_both(data: bytes):
    with pdfacts.open(data) as document:
        return pdfacts.widgets(document, 0), pdfacts.annotations(document, 0)


# --- widgets' /Contents, /C and /AP (#202) -------------------------------------


@pytest.mark.parametrize(
    "extra, expected_contents, expected_colour, expected_appearance",
    [
        (
            b"/Contents (a note) /C [1 0 0] /AP << /N 93 0 R >>",
            "a note",
            DeviceColour((1.0, 0.0, 0.0)),
            AP_EXPECTED,
        ),
        (
            b"/Contents (\xfe\xff\x00a\x00b) /C [0.5] /AS /Off"
            b" /AP << /N << /Yes 93 0 R /Off 94 0 R >> >>",
            "ab",
            DeviceColour((0.5,)),
            AP_PLAIN_EXPECTED,
        ),
        (
            b"/C [0 0.25 0.5 1] /Contents (cmyk)",
            "cmyk",
            DeviceColour((0.0, 0.25, 0.5, 1.0)),
            None,
        ),
        (
            b"/C [] /Contents (\xef\xbb\xbfok) /AP << /N 94 0 R >>",
            "ok",
            DeviceColour(()),
            AP_PLAIN_EXPECTED,
        ),
        (b"", None, None, None),
    ],
    ids=["all three", "utf-16 and state", "cmyk and no ap", "grey and bom", "all absent"],
)
def test_widget_three_facts_as_annotations_reads_them(
    extra, expected_contents, expected_colour, expected_appearance
):
    data = two_pages(widget_extra=extra, link_extra=extra)
    widgets, annots = read_both(data)
    assert not isinstance(widgets, Unknown) and len(widgets) == 1
    assert not isinstance(annots, Unknown) and len(annots) == 1
    w = widgets[0]
    link = annots[0]
    assert w.contents == expected_contents
    assert w.colour == expected_colour
    assert w.appearance == expected_appearance
    assert w.written_page == ObjectRef(object_number=3, generation=0)
    assert (w.contents, w.colour, w.appearance) == (
        link.contents,
        link.colour,
        link.appearance,
    )


@pytest.mark.parametrize(
    "extra, expected_contents, expected_colour",
    [
        (b"/Contents 5", Unknown(INVALID, "/Contents is not a string"), None),
        (b"/Contents true", Unknown(INVALID, "/Contents is not a string"), None),
        (b"/Contents [1]", Unknown(INVALID, "/Contents is not a string"), None),
        (b"/C (red)", None, Unknown(INVALID, "/C is not an array")),
        (b"/C [0 1]", None, Unknown(INVALID, "/C has not 0, 1, 3 or 4 components")),
        (b"/C [0 (x) 1]", None, Unknown(INVALID, "/C is not an array of numbers")),
        (b"/C [0 1.5 0]", None, Unknown(INVALID, "a component of /C is not between 0 and 1")),
        (
            b"/Contents 5 /C [2]",
            Unknown(INVALID, "/Contents is not a string"),
            Unknown(INVALID, "a component of /C is not between 0 and 1"),
        ),
    ],
    ids=[
        "contents int",
        "contents bool",
        "contents array",
        "c string",
        "c two",
        "c non-number",
        "c out of range",
        "both malformed",
    ],
)
def test_widget_three_facts_malformed_details(extra, expected_contents, expected_colour):
    widgets, annots = read_both(two_pages(widget_extra=extra, link_extra=extra))
    assert not isinstance(widgets, Unknown) and not isinstance(annots, Unknown)
    w, link = widgets[0], annots[0]
    assert w.contents == expected_contents
    assert w.colour == expected_colour
    assert w.appearance is None
    assert (w.contents, w.colour, w.appearance) == (
        link.contents,
        link.colour,
        link.appearance,
    )


def _widget_three_case(value: bytes, key: str) -> dict[int, bytes]:
    """Object 5, a widget with `value` at `key` and clean values elsewhere,
    and Link object 7 with the same /Contents, /C, /AS and /AP (no /P).

    Modelled on annot_case of tests/test_annotations.py, with /T (w) /FT /Tx.
    """
    contents = b"(note)"
    c = b"[1 0 0]"
    ap = b" /AP << /N << /Yes 93 0 R /Off 94 0 R >> >>"
    as_entry = b" /AS /Yes"
    stream93_bbox = b"[0 0 40 40]"
    stream93_matrix = b" /Matrix [2 0 0 2 1 0]"

    if key == "Contents":
        contents = value
    elif key == "C":
        c = value
    elif key == "AP":
        ap = b" /AP " + value
    elif key == "N":
        ap = b" /AP << /N " + value + b" >>"
    elif key == "AP-state":
        ap = b" /AP << /N << /Yes " + value + b" /Off 94 0 R >> >>"
    elif key == "BBox":
        stream93_bbox = value
    elif key == "Matrix":
        stream93_matrix = b" /Matrix " + value
    elif key == "AS":
        as_entry = b" /AS " + value

    shared = b" /Contents " + contents + b" /C " + c + as_entry + ap
    widget = (
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (w) /Rect [10 10 110 30] /F 4 "
        + shared
        + b" >>"
    )
    link = b"<< /Type /Annot /Subtype /Link /Rect [20 20 60 40] /F 4 " + shared + b" >>"
    return {
        5: widget,
        7: link,
        93: stream(
            b"0 0 m 12 0 l S",
            b"/Type /XObject /Subtype /Form /BBox " + stream93_bbox + stream93_matrix,
        ),
    }


WIDGET_THREE_SWEEP_KEYS = ["Contents", "C", "AP", "N", "AP-state", "BBox", "Matrix", "AS"]


@pytest.mark.parametrize("key", WIDGET_THREE_SWEEP_KEYS)
@pytest.mark.parametrize(("value", "label"), SWEEP_VALUES, ids=[label for _, label in SWEEP_VALUES])
def test_widget_three_facts_over_the_sweep(key, value, label):
    objects = {**furniture(), **_widget_three_case(value, key)}
    objects[3] = page_dict(3, b"5 0 R 7 0 R")
    objects[4] = page_dict(4, b"")
    objects[94] = stream(b"0 0 m 6 0 l S", b"/Type /XObject /Subtype /Form /BBox [0 0 20 10]")
    data = build(objects, 1)

    with pdfacts.open(data) as document:
        widgets = pdfacts.widgets(document, 0)
        annots = pdfacts.annotations(document, 0)

    if isinstance(widgets, Unknown):
        # Where main-view widget entries themselves mis-read (#201).
        assert widgets.reason is UNREADABLE
        return
    assert len(widgets) == 1
    w = widgets[0]
    if isinstance(w.field, Unknown):
        # A widget whose check fails: every fact is that widget's Unknown.
        assert w.field.reason is DISAGREE
        for fact in (w.contents, w.colour, w.appearance, w.written_page):
            assert fact == w.field
        return

    # Check passed: no fabricated None where the entry is written and not null.
    if key == "Contents" and value not in (b"null", b"99 0 R", b"18446744073709551617"):
        assert w.contents is not None
    if key == "C" and value not in (b"null", b"99 0 R", b"18446744073709551617"):
        assert w.colour is not None

    # Where QPDF does not warn in the quiet step, the widget's three facts equal
    # those of a Link with the same entries, from the same reader functions.
    if label not in ("a name without bytes", "an integer beyond 64 bits"):
        assert not isinstance(annots, Unknown)
        (link,) = [a for a in annots if a.ref.object_number == 7]
        assert (w.contents, w.colour, w.appearance) == (
            link.contents,
            link.colour,
            link.appearance,
        )


# --- written_page (#190 as its last comment states) ------------------------------


@pytest.mark.parametrize(
    "p_entry, expected",
    [
        (None, None),
        (b"3 0 R", ObjectRef(object_number=3, generation=0)),
        (b"4 0 R", ObjectRef(object_number=4, generation=0)),
        (b"95 0 R", ObjectRef(object_number=95, generation=0)),
        (b"1 0 R", ObjectRef(object_number=1, generation=0)),
        (b"null", None),
        (b"4", Unknown(INVALID, P_NOT_REF_DETAIL)),
        (b"0", Unknown(INVALID, P_NOT_REF_DETAIL)),
        (b"<< /Type /Page >>", Unknown(INVALID, P_NOT_REF_DETAIL)),
        (b"99 0 R", None),
        (b"96 0 R", Unknown(INVALID, P_NOT_REF_DETAIL)),
        (b"/Page1", Unknown(INVALID, P_NOT_REF_DETAIL)),
        (b"true", Unknown(INVALID, P_NOT_REF_DETAIL)),
        (b"(page 1)", Unknown(INVALID, P_NOT_REF_DETAIL)),
        (b"[3 0 R]", Unknown(INVALID, P_NOT_REF_DETAIL)),
    ],
    ids=[
        "absent",
        "listing page",
        "another page",
        "no page object",
        "catalog",
        "null",
        "number",
        "zero",
        "direct dictionary",
        "no such object",
        "stream reference",
        "name",
        "boolean",
        "string",
        "array",
    ],
)
def test_written_page_for_widget_and_link(p_entry, expected):
    widget_p = b" /P " + p_entry if p_entry is not None else b""
    link_p = b" /P " + p_entry if p_entry is not None else b""
    data = two_pages(widget_p=widget_p, link_p=link_p)
    widgets, annots = read_both(data)
    assert not isinstance(widgets, Unknown) and not isinstance(annots, Unknown)
    w, link = widgets[0], annots[0]
    assert not isinstance(w.field, Unknown)
    assert w.written_page == expected
    assert link.written_page == expected


def test_written_page_on_a_direct_annotation():
    direct = b"<< /Subtype /Link /Rect [10 10 110 30] /F 4 /P 4 0 R >>"
    data = two_pages(annots0=direct)
    _, annots = read_both(data)
    assert not isinstance(annots, Unknown) and len(annots) == 1
    assert annots[0].written_page == ObjectRef(object_number=4, generation=0)


def test_the_model_holds_and_refuses_written_page():
    values = dict(
        ref=AnnotationRef(
            page_index=0, annotation_index=0, kind="Link", object_number=7, generation=0
        ),
        rect=Rect(0, 0, 10, 10),
        annotation_flags=0,
    )
    assert Annotation(**values).written_page is None
    ref = ObjectRef(object_number=3, generation=0)
    assert Annotation(**values, written_page=ref).written_page == ref
    why = Unknown(UnknownReason.INVALID, "why")
    assert Annotation(**values, written_page=why).written_page is why
    with pytest.raises(TypeError):
        Annotation(**values, written_page="3 0 R")
    with pytest.raises(TypeError):
        Annotation(**values, written_page=4)

    widgets, _ = read_both(two_pages())
    with pytest.raises(TypeError):
        dataclasses.replace(widgets[0], written_page="3 0 R")
    with pytest.raises(TypeError):
        dataclasses.replace(widgets[0], written_page=4)


def test_a_disagreed_widget_gives_its_unknown_for_all_four(monkeypatch):
    data = two_pages(
        widget_extra=b"/Contents (note) /C [1 0 0] /AP << /N 93 0 R >>",
        widget_p=b"/P 4 0 R",
    )
    real_views = pdfium_backend.PdfiumDocument.annotation_views

    def another_rect(self, index):
        return tuple(
            dataclasses.replace(view, rect=(0.0, 0.0, 1.0, 1.0)) if view is not None else None
            for view in real_views(self, index)
        )

    monkeypatch.setattr(pdfium_backend.PdfiumDocument, "annotation_views", another_rect)
    with pdfacts.open(data) as document:
        (w,) = pdfacts.widgets(document, 0)
        (link,) = pdfacts.annotations(document, 0)

    assert isinstance(w.contents, Unknown) and w.contents.reason is DISAGREE
    assert "another rectangle" in w.contents.detail
    assert w.colour == w.contents
    assert w.appearance == w.contents
    assert w.written_page == w.contents
    assert w.field == w.contents
    assert link.written_page == ObjectRef(object_number=4, generation=0)


# --- the quiet view's key and view sharing --------------------------------------


def test_quiet_key_is_the_same_for_the_same_annotation(monkeypatch):
    """Widget 5 is listed on page 0 and again on page 1; each read of it gives
    `_QuietView.read` the same key."""
    data = build(
        {
            **furniture(),
            5: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (w) /Rect [10 10 110 30] /F 4 >>",
            3: page_dict(3, b"5 0 R"),
            4: page_dict(4, b"5 0 R"),
        },
        1,
    )
    keys: list[object] = []
    real_read = qpdf_backend._QuietView.read

    def record(self, key, function, **kwargs):
        keys.append(key)
        return real_read(self, key, function, **kwargs)

    monkeypatch.setattr(qpdf_backend._QuietView, "read", record)
    with pdfacts.open(data) as document:
        for page_index in (0, 1):
            found = pdfacts.widgets(document, page_index)
            assert not isinstance(found, Unknown) and len(found) == 1
            assert found[0].written_page is None
        again = pdfacts.widgets(document, 0)
        assert not isinstance(again, Unknown)
    assert len(keys) == 3
    assert keys[0] == keys[1] == keys[2]


# --- no other fact is lost -------------------------------------------------------


OVERFLOW_INT = b"18446744073709551617"
# A warning that still counts in _loses_a_value after #195 relaxed duplicate keys
# (a broken hex string <zz> in the noise dictionary, still a mis-read of it).
WARN_HEX_DICT = b"<< /A <zz> >>"

NOISE_CASES = [
    ("P-overflow", b"/P 31 0 R", {31: OVERFLOW_INT}, True),
    ("P-warn-hex", b"/P 31 0 R", {31: WARN_HEX_DICT}, True),
    ("Contents-warn-hex", b"/Contents 31 0 R", {31: WARN_HEX_DICT}, True),
    ("C-overflow", b"/C 31 0 R", {31: OVERFLOW_INT}, True),
    (
        "AP-BBox-overflow",
        b"/AP << /N 32 0 R >>",
        {
            32: stream(b"0 0 m 4 0 l S", b"/Type /XObject /Subtype /Form /BBox 31 0 R"),
            31: OVERFLOW_INT,
        },
        False,
    ),
    (
        "AP-Matrix-warn-hex",
        b"/AP << /N 32 0 R >>",
        {
            32: stream(
                b"0 0 m 4 0 l S",
                b"/Type /XObject /Subtype /Form /BBox [0 0 20 20] /Matrix 31 0 R",
            ),
            31: WARN_HEX_DICT,
        },
        False,
    ),
]


def path_colours(data_paths):
    assert not isinstance(data_paths, Unknown) and data_paths
    return [(p.fill_colour, p.stroke_colour) for p in data_paths]


@pytest.mark.parametrize(
    "noisy_entries, extra_objects, paths_safe_on_main_view",
    [(e, o, safe) for _, e, o, safe in NOISE_CASES],
    ids=[name for name, _, _, _ in NOISE_CASES],
)
def test_widget_noise_costs_no_other_fact(noisy_entries, extra_objects, paths_safe_on_main_view):
    clean0 = (
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (clean) /Rect [20 20 60 40] /F 4"
        b" /Contents (clean) /C [0 0 1] /AP << /N 94 0 R >> /P 3 0 R >>"
    )
    clean1 = (
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (clean2) /Rect [20 20 60 40] /F 4"
        b" /Contents (clean2) /C [1 0 0] /P 4 0 R >>"
    )
    noisy = (
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (noisy) /Rect [10 10 110 30] /F 4 "
        + noisy_entries
        + b" >>"
    )
    data = build(
        {
            **furniture(),
            22: clean0,
            23: clean1,
            30: noisy,
            3: page_dict(3, b"22 0 R 30 0 R"),
            4: page_dict(4, b"23 0 R"),
            **extra_objects,
        },
        1,
    )
    limits = Limits(max_forms_per_page=20)
    warn_unread = Unknown(UNREADABLE, "QPDF warns while the entries of the annotation are read")

    # Clean widgets without paths() ever running (for the /AP cases paths()
    # itself resolves /BBox or /Matrix on the main view and warns there).
    with pdfacts.open(data, limits=limits) as clean_doc:
        clean_widgets0 = pdfacts.widgets(clean_doc, 0)
        clean_widgets1 = pdfacts.widgets(clean_doc, 1)
        assert clean_doc.warnings == ()
    assert isinstance(clean_widgets0, tuple) and isinstance(clean_widgets1, tuple)
    assert clean_widgets0[0].contents == "clean"
    assert clean_widgets1[0].contents == "clean2"
    assert clean_widgets1[0].written_page == ObjectRef(object_number=4, generation=0)

    # Baseline on a fresh document: pages under max_forms_per_page, glyphs V2
    # and V3 of every page, and paths with their colours of every page (no
    # widgets() or annotations() called before paths()).
    with pdfacts.open(data, limits=limits) as baseline:
        base_pages = [baseline.pages[i].geometry for i in (0, 1)]
        base_g2 = [pdfacts.glyphs(baseline, i, rules=pdfacts.TextRules.V2) for i in (0, 1)]
        base_g3 = [pdfacts.glyphs(baseline, i, rules=pdfacts.TextRules.V3) for i in (0, 1)]
        base_paths = [pdfacts.paths(baseline, i) for i in (0, 1)]
        assert all(isinstance(g, tuple) and g for g in (*base_g2, *base_g3))
        if paths_safe_on_main_view:
            assert any(fc == DisplayColour(0, 255, 0, 255) for fc, _ in path_colours(base_paths[0]))
            assert any(fc == DisplayColour(255, 0, 0, 255) for fc, _ in path_colours(base_paths[1]))

    # Order 1: glyphs and pages read first; widgets()/annotations() before
    # and after leave every one of them and the other widgets as they were.
    with pdfacts.open(data, limits=limits) as doc:
        assert doc.warnings == ()
        pages_before = [doc.pages[i].geometry for i in (0, 1)]
        g2_before = [pdfacts.glyphs(doc, i, rules=pdfacts.TextRules.V2) for i in (0, 1)]
        g3_before = [pdfacts.glyphs(doc, i, rules=pdfacts.TextRules.V3) for i in (0, 1)]
        paths_before = [pdfacts.paths(doc, i) for i in (0, 1)] if paths_safe_on_main_view else None

        other_before = (
            pdfacts.widgets(doc, 0),
            pdfacts.widgets(doc, 1),
            pdfacts.annotations(doc, 0),
        )
        assert doc.warnings == ()

        _ = pdfacts.widgets(doc, 0)
        _ = pdfacts.annotations(doc, 0)

        other_after = (
            pdfacts.widgets(doc, 0),
            pdfacts.widgets(doc, 1),
            pdfacts.annotations(doc, 0),
        )
        pages_after = [doc.pages[i].geometry for i in (0, 1)]
        g2_after = [pdfacts.glyphs(doc, i, rules=pdfacts.TextRules.V2) for i in (0, 1)]
        g3_after = [pdfacts.glyphs(doc, i, rules=pdfacts.TextRules.V3) for i in (0, 1)]
        paths_after = [pdfacts.paths(doc, i) for i in (0, 1)] if paths_safe_on_main_view else None

        assert other_before == other_after
        assert other_before[0][0] == clean_widgets0[0]
        assert other_before[1][0] == clean_widgets1[0]
        assert pages_before == pages_after == base_pages
        assert g2_before == g2_after == base_g2
        assert g3_before == g3_after == base_g3
        if paths_safe_on_main_view:
            assert paths_before == paths_after == base_paths
            assert [path_colours(p) for p in paths_after] == [path_colours(p) for p in base_paths]
        assert doc.warnings == ()

    # Order 2: widgets() and annotations() FIRST on a fresh document, before
    # any glyphs or paths of any page are read.
    with pdfacts.open(data, limits=limits) as doc:
        w0_first = pdfacts.widgets(doc, 0)
        w1_first = pdfacts.widgets(doc, 1)
        _ = pdfacts.annotations(doc, 0)
        assert doc.warnings == ()

        pages_first = [doc.pages[i].geometry for i in (0, 1)]
        g2_first = [pdfacts.glyphs(doc, i, rules=pdfacts.TextRules.V2) for i in (0, 1)]
        g3_first = [pdfacts.glyphs(doc, i, rules=pdfacts.TextRules.V3) for i in (0, 1)]
        assert pages_first == base_pages
        assert g2_first == base_g2 and all(isinstance(g, tuple) for g in g2_first)
        assert g3_first == base_g3 and all(isinstance(g, tuple) for g in g3_first)
        assert doc.warnings == ()

        paths_first = [pdfacts.paths(doc, i) for i in (0, 1)]
        assert paths_first == base_paths
        assert path_colours(paths_first[0]) == path_colours(base_paths[0])
        assert path_colours(paths_first[1]) == path_colours(base_paths[1])

        assert isinstance(w0_first, tuple) and isinstance(w1_first, tuple)
        assert w0_first[0] == clean_widgets0[0]
        assert w1_first[0] == clean_widgets1[0]
        assert w0_first[0].written_page == ObjectRef(object_number=3, generation=0)

        # The noisy widget: its four quiet facts are unreadable, its other
        # facts stay known and as constructed.
        noisy_w = w0_first[1]
        assert noisy_w.rect == Rect(10, 10, 110, 30)
        assert noisy_w.annotation_flags == 4
        assert not isinstance(noisy_w.field, Unknown)
        assert (
            noisy_w.contents,
            noisy_w.colour,
            noisy_w.appearance,
            noisy_w.written_page,
        ) == (warn_unread, warn_unread, warn_unread, warn_unread)


def test_a_duplicate_key_noise_in_quiet_view_costs_no_quiet_fact():
    """#195: a noise object that only repeats a key no longer makes the quiet
    annotation view warn-count it, so the widget's quiet facts are read."""
    clean = (
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (noisy) /Rect [10 10 110 30] /F 4"
        b" /Contents (note) /C [0 1 0] /P 3 0 R >>"
    )
    dup_noise = (
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (noisy) /Rect [10 10 110 30] /F 4"
        b" /Contents (note) /C [0 1 0] /P 31 0 R >>"
    )
    objs = {
        **furniture(),
        22: clean,
        30: dup_noise,
        31: b"<< /A 1 /A 2 >>",
        3: page_dict(3, b"22 0 R 30 0 R"),
        4: page_dict(4, b""),
    }
    data = build(objs, 1)
    with pdfacts.open(data, limits=Limits(max_forms_per_page=20)) as doc:
        widgets = pdfacts.widgets(doc, 0)
        assert isinstance(widgets, tuple) and len(widgets) == 2, widgets
        w_clean, w_dup = widgets
        # Contents, colour and appearance do not depend on /P's object: known in both.
        assert w_dup.contents == "note" and w_dup.colour == w_clean.colour
        assert w_dup.appearance == w_clean.appearance
        # /P names object 31 (an indirect object the file places there).
        assert w_dup.written_page == pdfacts.ObjectRef(object_number=31, generation=0)


def test_link_P_noise_leaves_links_other_facts_and_the_page_alone():
    link_clean = (
        b"<< /Type /Annot /Subtype /Link /Rect [20 20 60 40] /F 4"
        b" /Contents (clean link) /P 4 0 R >>"
    )
    link_noisy = (
        b"<< /Type /Annot /Subtype /Link /Rect [10 10 110 30] /F 4"
        b" /Contents (noisy link) /C [0 1 0] /AP << /N 94 0 R >> /P 31 0 R >>"
    )
    data = build(
        {
            **furniture(),
            22: link_clean,
            30: link_noisy,
            31: WARN_HEX_DICT,
            3: page_dict(3, b"22 0 R 30 0 R"),
            4: page_dict(4, b""),
        },
        1,
    )
    limits = Limits(max_forms_per_page=20)
    with pdfacts.open(data, limits=limits) as doc:
        warn_open = list(doc.warnings)
        clean_g2 = [pdfacts.glyphs(doc, p, rules=pdfacts.TextRules.V2) for p in (0, 1)]
        # annotations() first, before glyphs V3 is ever read.
        annots_first = pdfacts.annotations(doc, 0)
        assert list(doc.warnings) == warn_open
        pages_under_limit = [doc.pages[i].geometry for i in (0, 1)]
        g3_after = [pdfacts.glyphs(doc, p, rules=pdfacts.TextRules.V3) for p in (0, 1)]
        g2_after = [pdfacts.glyphs(doc, p, rules=pdfacts.TextRules.V2) for p in (0, 1)]
        assert g2_after == clean_g2 and all(isinstance(g, tuple) for g in g2_after)
        assert all(isinstance(g, tuple) for g in g3_after)
        assert len(pages_under_limit) == 2 and list(doc.warnings) == warn_open

    assert not isinstance(annots_first, Unknown) and len(annots_first) == 2
    clean_link, noisy_link = annots_first
    assert isinstance(noisy_link.written_page, Unknown)
    assert noisy_link.written_page.reason is UNREADABLE
    # Only written_page is from the quiet step for a non-widget.
    assert noisy_link.contents == "noisy link"
    assert noisy_link.colour == DeviceColour((0.0, 1.0, 0.0))
    assert noisy_link.appearance == AP_PLAIN_EXPECTED
    assert clean_link.written_page == ObjectRef(object_number=4, generation=0)
    assert clean_link.contents == "clean link"


def test_more_than_eight_warning_steps_spend_the_views():
    objects = {**furniture()}
    entries0 = []
    for i in range(12):
        number = 40 + i
        warn_obj = 60 + i
        objects[number] = (
            b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (w%d) /Rect [10 10 110 30] /F 4"
            b" /Contents (note) /C [0 1 0] /P %d 0 R >>" % (i, warn_obj)
        )
        objects[warn_obj] = WARN_HEX_DICT
        entries0.append(b"%d 0 R" % number)
    # Two more noisy Links on page 1: the budget is per document, not per page.
    objects[80] = WARN_HEX_DICT
    objects[81] = WARN_HEX_DICT
    objects[82] = b"<< /Type /Annot /Subtype /Link /Rect [0 0 20 20] /P 80 0 R >>"
    objects[83] = b"<< /Type /Annot /Subtype /Link /Rect [20 0 40 20] /P 81 0 R >>"
    objects[3] = page_dict(3, b" ".join(entries0))
    objects[4] = page_dict(4, b"82 0 R 83 0 R")
    data = build(objects, 1)

    with pdfacts.open(data, limits=Limits(max_forms_per_page=20)) as doc:
        warn_open = list(doc.warnings)
        widgets = pdfacts.widgets(doc, 0)
        assert not isinstance(widgets, Unknown) and len(widgets) == 12
        assert list(doc.warnings) == warn_open

        first_eight = widgets[:8]
        rest = widgets[8:]
        warn_unread = Unknown(UNREADABLE, "QPDF warns while the entries of the annotation are read")
        spent_unread = Unknown(
            UNREADABLE,
            "the entries of the annotation were not read: the document has opened"
            " the views it allows for the annotations",
        )
        for w in first_eight:
            assert (w.contents, w.colour, w.appearance, w.written_page) == (
                warn_unread,
                warn_unread,
                warn_unread,
                warn_unread,
            )
            assert w.rect == Rect(10, 10, 110, 30)
            assert w.annotation_flags == 4
            assert not isinstance(w.field, Unknown)

        for w in rest:
            assert (w.contents, w.colour, w.appearance, w.written_page) == (
                spent_unread,
                spent_unread,
                spent_unread,
                spent_unread,
            )
            assert w.rect == Rect(10, 10, 110, 30)
            assert not isinstance(w.field, Unknown)

        # Still unreadable on later calls, and page 1's noisy /P finds no view left.
        again = pdfacts.widgets(doc, 0)
        assert again == widgets
        links = pdfacts.annotations(doc, 1)
        assert not isinstance(links, Unknown) and len(links) == 2
        for link in links:
            assert link.written_page == spent_unread

        # Text and page opening are unaffected.
        g2 = pdfacts.glyphs(doc, 0, rules=pdfacts.TextRules.V2)
        assert isinstance(g2, tuple) and g2
        assert doc.pages[1].geometry is not None
        assert list(doc.warnings) == warn_open


def test_a_direct_annotation_that_pages_share_is_read_once():
    """Nine pages with one indirect /Annots, whose entry names a broken /P."""
    pages = range(40, 49)
    objects = {
        **furniture(),
        2: b"<< /Type /Pages /Kids [%s] /Count 9 >>" % b" ".join(b"%d 0 R" % n for n in pages),
        30: b"[null << /Subtype /Link /Rect [10 10 20 20] /P 31 0 R >>]",
        31: WARN_HEX_DICT,
        32: stream(b"BT /F1 10 Tf /G gs (A) Tj ET"),
    }
    for number in pages:
        objects[number] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Annots 30 0 R /Contents 32 0 R"
            b" /Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>"
            b" /ExtGState << /G << /ca 0.5 >> >> >> >>"
        )
    unread = Unknown(UNREADABLE, "QPDF warns while the entries of the annotation are read")
    with pdfacts.open(build(objects, 1)) as doc:
        for index in range(9):
            (link,) = pdfacts.annotations(doc, index)
            assert link.written_page == unread
        with doc._access() as access:
            assert access._qpdf._annotation_view.openings == 1


def test_the_annotations_spend_no_view_of_the_text():
    objects = {
        **furniture(),
        4: page_dict(4, b""),
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 32 0 R /Annots [%s]"
        b" /Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>"
        b" /ExtGState << /G << /ca 0.5 >> >> >> >>"
        % b" ".join(b"<< /Subtype /Link /Rect [0 0 9 9] /P %d 0 R >>" % n for n in range(60, 70)),
        32: stream(b"BT /F1 10 Tf /G gs (A) Tj ET"),
        **{n: WARN_HEX_DICT for n in range(60, 70)},
    }
    with pdfacts.open(build(objects, 1)) as doc:
        links = pdfacts.annotations(doc, 0)
        assert len(links) == 10
        assert all(link.written_page.reason is UNREADABLE for link in links)
        (glyph,) = pdfacts.glyphs(doc, 0, rules=pdfacts.TextRules.V2)
        assert glyph.fill_alpha == 0.5


@pytest.mark.parametrize("extra", [b"/Bad /foo#", b"/Foo#g (x)"])
def test_a_name_qpdf_keeps_costs_no_value(extra):
    """A stray # is warned of, and the name is kept."""
    widget = b"/Contents (note) /C [1 0 0] " + extra
    widgets, links = read_both(two_pages(widget_extra=widget, link_extra=extra))
    assert widgets[0].contents == "note"
    assert widgets[0].colour == DeviceColour((1.0, 0.0, 0.0))
    for annotation in (widgets[0], links[0]):
        assert not isinstance(annotation.written_page, Unknown)


def forty_widgets(entry: bytes, shared: bytes) -> bytes:
    """A page of 40 widgets with the same entry, which leads to object 33."""
    objects = {**furniture(), 4: page_dict(4, b""), 33: shared}
    for n in range(40, 80):
        objects[n] = (
            b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (w%d) /Rect [0 0 9 9] " % n
            + entry
            + b" >>"
        )
    objects[3] = page_dict(3, b" ".join(b"%d 0 R" % n for n in range(40, 80)))
    return build(objects, 1)


def test_a_shared_array_is_converted_once(monkeypatch):
    """Forty widgets whose /C is one array of 5000 numbers."""
    data = forty_widgets(b"/C 33 0 R", b"[" + b"0 " * 5000 + b"]")
    lengths = []
    real = qpdf_backend._converted

    def converted(value, depth, kept):
        found = real(value, depth, kept)
        if found.kind == "array":
            lengths.append(len(found.data))
        return found

    monkeypatch.setattr(qpdf_backend, "_converted", converted)
    with pdfacts.open(data) as doc:
        widgets = pdfacts.widgets(doc, 0)
    assert len(widgets) == 40
    assert all(widget.colour.reason is UnknownReason.INVALID for widget in widgets)
    assert lengths.count(5000) == 1


@pytest.mark.parametrize("entry", [b"/BBox", b"/Matrix"])
def test_an_appearance_many_widgets_share_is_read_once(monkeypatch, entry):
    """Its /BBox and /Matrix are written in it, not as objects of their own."""
    form = stream(b"", b"/Type /XObject /Subtype /Form " + entry + b" [" + b"0 " * 5000 + b"]")
    data = forty_widgets(b"/AP << /N 33 0 R >>", form)
    lengths = []
    real = qpdf_backend._converted

    def converted(value, depth, kept):
        found = real(value, depth, kept)
        if found.kind == "array":
            lengths.append(len(found.data))
        return found

    monkeypatch.setattr(qpdf_backend, "_converted", converted)
    with pdfacts.open(data) as doc:
        widgets = pdfacts.widgets(doc, 0)
    assert len(widgets) == 40
    for widget in widgets:
        value = widget.appearance.bbox if entry == b"/BBox" else widget.appearance.matrix
        assert value.reason is UnknownReason.INVALID
    assert lengths.count(5000) == 1


@pytest.mark.parametrize(
    ("key", "decode", "value", "wanted"),
    [
        (b"/Contents", "_contents", b"(shared)", "shared"),
        (b"/C", "_colour", b"[1 0 0]", pdfacts.DeviceColour((1.0, 0.0, 0.0))),
    ],
)
def test_a_value_many_widgets_share_is_decoded_once(monkeypatch, key, decode, value, wanted):
    decoded = []
    real = getattr(annotation_reader, decode)
    monkeypatch.setattr(
        annotation_reader, decode, lambda written: decoded.append(written) or real(written)
    )
    with pdfacts.open(forty_widgets(key + b" 33 0 R", value)) as doc:
        widgets = pdfacts.widgets(doc, 0)
    facts = [widget.contents if key == b"/Contents" else widget.colour for widget in widgets]
    assert facts == [wanted] * 40
    assert len({id(fact) for fact in facts}) == 1
    assert len(decoded) == 1


def test_nothing_but_the_page_is_read_apart_for_a_link(monkeypatch):
    seen = []
    real = qpdf_backend._quiet_annotation

    def quiet_annotation(*arguments):
        seen.append(real(*arguments))
        return seen[-1]

    monkeypatch.setattr(qpdf_backend, "_quiet_annotation", quiet_annotation)
    _, links = read_both(two_pages(link_extra=b"/Contents (note) /C [1 0 0]", link_p=b"/P 4 0 R"))
    assert links[0].contents == "note"
    assert (None, None, None, (4, 0)) in seen
