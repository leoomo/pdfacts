"""The later annotations that may paint over a widget (#654).

Every expected list comes from the construction: the rectangles, the flags
and the /Annots order of the byte-built files. The render probe shows the
listed annotation is the one that hides the change of the filled value.
"""

import dataclasses
import io

import pypdfium2
import pytest

import pdfacts as p
from pdfacts.backends import pdfium as pdfium_backend
from pdfacts.core import runtime
from pdfacts.core.values import Unknown, UnknownReason
from synthetic.builder import build, stream
from test_fill_checkboxes import BOX, WHITE, _objects, _ref

# The pair of the issue: a check box, then a covering widget whose Off
# appearance is an opaque white rectangle over the whole page. The check box
# sits at [10 10 30 30] (object 20 of test_fill_checkboxes); the page is
# [0 0 80 40].
COVER_RECT = b"[0 0 80 40]"


def pair_file(cover_rect=COVER_RECT, cover_flags=b"/F 4", *, cover_ap=True, annots=None):
    """The check box and the covering widget, and nothing else on the page:
    /Annots [20 0 R 60 0 R]. The coverer's rectangle, flags and appearance
    are the case's; cover_rect None writes no /Rect at all."""
    objects = _objects()
    entries = b"/T (cover) /FT /Btn /V /Off"
    if cover_rect is not None:
        entries += b" /Rect %s" % cover_rect
    entries += b" " + cover_flags
    if cover_ap:
        entries += b" /AS /Off /AP << /N << /Off 61 0 R /On 62 0 R >> >>"
    objects[1] = objects[1].replace(b"/Fields [20 0 R 30 0 R]", b"/Fields [20 0 R 30 0 R 60 0 R]")
    objects[3] = objects[3].replace(
        b"/Annots [20 0 R 30 0 R]",
        annots if annots is not None else b"/Annots [20 0 R 60 0 R]",
    )
    objects[60] = b"<< /Type /Annot /Subtype /Widget /P 4 0 R " + entries + b" >>"
    if cover_ap:
        objects[61] = stream(WHITE, BOX)
        objects[62] = stream(WHITE, BOX)
    return build(objects, 1)


def square_annotation(rect, flags=b"/F 4", *, painted=True):
    """A non-widget annotation of the page: a square that paints white."""
    entries = flags + b" /Rect %s" % rect + (b" /AP << /N 81 0 R >>" if painted else b"")
    return {
        80: b"<< /Type /Annot /Subtype /Square /P 4 0 R " + entries + b" >>",
        81: stream(b"1 g 0 0 20 20 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]"),
    }


def widgets_of(data):
    with p.open(data) as document:
        return {w.ref.annotation_index: w for w in p.widgets(document, 0)}, document


def _one_view_changed(monkeypatch, document, at, change):
    """Run widgets() with one view of the page changed: the engines disagree
    on that annotation alone."""
    with document._access() as access:
        views = access.annotation_views(0)
    changed = tuple(
        change(view) if k == at and view is not None else view for k, view in enumerate(views)
    )

    def replaced(self, at_):
        return changed

    monkeypatch.setattr(pdfium_backend.PdfiumDocument, "annotation_views", replaced)


def test_the_first_widget_lists_the_later_one_that_covers_it():
    """The pair of the issue: the earlier widget lists the later covering
    annotation; the later one lists nothing."""
    widgets, _ = widgets_of(pair_file())
    assert widgets[0].ref.object_number == 20
    assert widgets[1].ref.object_number == 60
    assert widgets[0].covered_by == (1,)
    assert widgets[1].covered_by == ()
    # Reversing the /Annots order empties that list and fills the other
    # widget's list.
    widgets, _ = widgets_of(pair_file(annots=b"/Annots [60 0 R 20 0 R]"))
    assert widgets[0].ref.object_number == 60
    assert widgets[1].ref.object_number == 20
    assert widgets[0].covered_by == (1,)
    assert widgets[1].covered_by == ()


def test_disjoint_and_touching_rectangles_give_an_empty_tuple():
    """Disjoint rectangles never overlap; touching edges share no area.
    The check box is [10 10 30 30]."""
    widgets, _ = widgets_of(pair_file(cover_rect=b"[200 200 300 300]"))
    assert widgets[0].covered_by == ()
    widgets, _ = widgets_of(pair_file(cover_rect=b"[110 0 300 300]"))
    assert widgets[0].covered_by == ()
    widgets, _ = widgets_of(pair_file(cover_rect=b"[30 0 60 60]"))
    assert widgets[0].covered_by == ()
    widgets, _ = widgets_of(pair_file(cover_rect=b"[0 30 40 60]"))
    assert widgets[0].covered_by == ()


def test_a_partial_overlap_is_listed():
    """The coverer reaches 10 units into the box: the overlap has area."""
    widgets, _ = widgets_of(pair_file(cover_rect=b"[20 0 300 300]"))
    assert widgets[0].covered_by == (1,)


@pytest.mark.parametrize(
    ("label", "flags"),
    [
        ("hidden", b"/F 6"),
        ("no view", b"/F 36"),
        ("hidden with NoZoom", b"/F 10"),
        ("no view with NoRotate", b"/F 48"),
    ],
)
def test_hidden_and_no_view_annotations_do_not_count(label, flags):
    widgets, _ = widgets_of(pair_file(cover_flags=flags))
    assert widgets[0].covered_by == ()


def test_an_annotation_without_an_appearance_counts():
    widgets, _ = widgets_of(pair_file(cover_ap=False))
    assert widgets[0].covered_by == (1,)


def test_a_later_non_widget_annotation_counts():
    """The square overlaps only the box. The disjoint note
    between them keeps its original place in the array."""
    objects = _objects()
    objects.update(square_annotation(b"[0 0 20 20]"))
    objects[3] = objects[3].replace(b"/Annots [20 0 R 30 0 R]", b"/Annots [20 0 R 30 0 R 80 0 R]")
    widgets, _ = widgets_of(build(objects, 1))
    assert widgets[0].covered_by == (2,)
    assert widgets[1].covered_by == ()


def test_no_zoom_or_no_rotate_on_an_annotation_involved_gives_unknown(monkeypatch):
    """The painted area depends on the viewer: the flag on the covering
    annotation or on the widget itself makes the fact unknown, with the
    reason."""
    # NoZoom on the later square: unknown for both widgets it stands after.
    objects = _objects()
    objects.update(square_annotation(b"[0 0 20 20]", flags=b"/F 12"))
    objects[3] = objects[3].replace(b"/Annots [20 0 R 30 0 R]", b"/Annots [20 0 R 30 0 R 80 0 R]")
    widgets, _ = widgets_of(build(objects, 1))
    for place in (0, 1):
        assert isinstance(widgets[place].covered_by, Unknown)
        assert widgets[place].covered_by.reason == UnknownReason.UNREADABLE
        assert "place 2" in widgets[place].covered_by.detail
    # NoRotate on the covering widget itself, and on the check box.
    widgets, _ = widgets_of(pair_file(cover_flags=b"/F 20"))
    for place in (0, 1):
        assert isinstance(widgets[place].covered_by, Unknown)
        assert widgets[place].covered_by.reason == UnknownReason.UNREADABLE
    # NoZoom on the covered check box only: the fact is unknown for it, and
    # the coverer, which stands last, still lists nothing.
    objects = _objects()
    objects[20] = objects[20].replace(b"/F 4", b"/F 12")
    objects[1] = objects[1].replace(b"/Fields [20 0 R 30 0 R]", b"/Fields [20 0 R 30 0 R 60 0 R]")
    objects[3] = objects[3].replace(b"/Annots [20 0 R 30 0 R]", b"/Annots [20 0 R 60 0 R]")
    objects[60] = (
        b"<< /Type /Annot /Subtype /Widget /P 4 0 R /T (cover) /FT /Btn /V /Off"
        b" /Rect [0 0 80 40] /F 4 /AS /Off /AP << /N << /Off 61 0 R /On 62 0 R >> >> >>"
    )
    objects[61] = stream(WHITE, BOX)
    objects[62] = stream(WHITE, BOX)
    widgets, _ = widgets_of(build(objects, 1))
    assert isinstance(widgets[0].covered_by, Unknown)
    assert widgets[0].covered_by.reason == UnknownReason.UNREADABLE
    assert widgets[1].covered_by == ()


def test_an_unknown_rectangle_gives_unknown():
    """The coverer without a /Rect: no rectangle to intersect with, for the
    widget it stands after or for itself."""
    widgets, _ = widgets_of(pair_file(cover_rect=None))
    for place in (0, 1):
        assert isinstance(widgets[place].covered_by, Unknown)
        assert widgets[place].covered_by.reason == UnknownReason.INVALID


def test_an_annotation_of_no_named_kind_gives_unknown():
    """The entry of /Annots after the widget that names no /Subtype: whether
    it paints is not decidable, for it and for the widget before it."""
    objects = _objects()
    objects[1] = objects[1].replace(b"/Fields [20 0 R 30 0 R]", b"/Fields [20 0 R 30 0 R 60 0 R]")
    objects[3] = objects[3].replace(b"/Annots [20 0 R 30 0 R]", b"/Annots [20 0 R 30 0 R 60 0 R]")
    objects[60] = b"<< /Type /Annot /P 4 0 R /Rect [0 0 80 40] /F 4 /AP << /N 61 0 R >> >>"
    objects[61] = stream(WHITE, BOX)
    widgets, _ = widgets_of(build(objects, 1))
    for place in (0, 1):
        assert isinstance(widgets[place].covered_by, Unknown)
        assert widgets[place].covered_by.reason == UnknownReason.INVALID
        assert "place 2" in widgets[place].covered_by.detail


def test_an_appearance_of_no_decided_state_gives_unknown():
    """The later square's /AS is a number, which names no state of its /N:
    which stream it draws is not decided, so it may paint. Where it
    overlaps, the fact is unknown; where it does not, it does not matter."""
    objects = _objects()
    objects[80] = (
        b"<< /Type /Annot /Subtype /Square /P 4 0 R /Rect [0 0 20 20] /F 4"
        b" /AS 5 /AP << /N << /X 81 0 R >> >> >>"
    )
    objects[81] = stream(b"1 g 0 0 20 20 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]")
    objects[3] = objects[3].replace(b"/Annots [20 0 R 30 0 R]", b"/Annots [20 0 R 30 0 R 80 0 R]")
    widgets, _ = widgets_of(build(objects, 1))
    assert isinstance(widgets[0].covered_by, Unknown)
    assert widgets[0].covered_by.reason == UnknownReason.UNREADABLE
    assert "place 2" in widgets[0].covered_by.detail
    # The square does not reach the note: the note's fact stays.
    assert widgets[1].covered_by == ()


@pytest.mark.parametrize("state", [b"5", b"/Missing", b"(X)"])
def test_a_later_widget_of_no_decided_appearance_gives_unknown(state):
    """The covering widget's /AS is invalid or unmatched: unknown for the
    widget it stands after and for the note between them."""
    objects = _objects()
    objects[1] = objects[1].replace(b"/Fields [20 0 R 30 0 R]", b"/Fields [20 0 R 30 0 R 60 0 R]")
    objects[3] = objects[3].replace(b"/Annots [20 0 R 30 0 R]", b"/Annots [20 0 R 30 0 R 60 0 R]")
    objects[60] = (
        b"<< /Type /Annot /Subtype /Widget /P 4 0 R /T (cover) /FT /Btn /V /Off"
        b" /Rect [0 0 80 40] /F 4 /AS " + state + b" /AP << /N << /X 62 0 R >> >> >>"
    )
    objects[62] = stream(WHITE, BOX)
    widgets, _ = widgets_of(build(objects, 1))
    for place in (0, 1):
        assert isinstance(widgets[place].covered_by, Unknown)
        assert widgets[place].covered_by.reason == UnknownReason.UNREADABLE
        assert "place 2" in widgets[place].covered_by.detail
    if state == b"(X)":
        assert widgets[2].appearance.ref.object_number == 62
        assert "coverage" in widgets[0].covered_by.detail


def test_a_short_deadline_stops_the_scan():
    """Six thousand widgets that all overlap: the scan polls the deadline
    for each widget, so a short one raises LimitExceededError instead of
    returning late. The measured sizes: opening the page takes about 0.02
    seconds, the scan several seconds."""
    listing = b" ".join(b"%d 0 R" % n for n in range(20, 6020))
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 80 40] /Resources << >>"
        b" /Annots [" + listing + b"] >>",
    }
    for n in range(20, 6020):
        objects[n] = b"<< /Type /Annot /Subtype /Widget /Rect [0 0 80 40] /F 4 >>"
    data = build(objects, 1)
    with pytest.raises(p.LimitExceededError):
        with p.open(data, limits=p.Limits(deadline_seconds=0.5)) as document:
            p.widgets(document, 0)


def test_the_engines_disagreeing_on_an_annotation_involved_gives_unknown(monkeypatch):
    """PDFium reads the covering widget's flags one higher: the fact is
    unknown for the check box it stands after, and for itself."""
    with p.open(pair_file()) as document:
        _one_view_changed(
            monkeypatch,
            document,
            1,
            lambda view: dataclasses.replace(view, flags=view.flags + 1),
        )
        widgets = p.widgets(document, 0)
    for place in (0, 1):
        assert isinstance(widgets[place].covered_by, Unknown)
        assert widgets[place].covered_by.reason == UnknownReason.ENGINES_DISAGREE


def _pixels(data):
    """The rendered page: one byte of the middle row, through PDFium. The
    form environment is initialised first, as in test_fill_checkboxes."""
    runtime.start()
    with runtime.engine(), pypdfium2.PdfDocument(io.BytesIO(data)) as document:
        document.init_forms()
        page = document[0]
        try:
            bitmap = page.render(scale=2, may_draw_forms=True, draw_annots=True, grayscale=True)
            try:
                return bytes(bitmap.buffer[30 * bitmap.stride : 30 * bitmap.stride + bitmap.width])
            finally:
                bitmap.close()
        finally:
            page.close()


def test_the_render_shows_the_listed_annotation_hides_the_change():
    """The pair of the issue: filling the box changes no pixel while the
    listed annotation paints over it, and changes pixels once the /Annots
    order is reversed."""
    data = pair_file()
    ref = _ref()
    off = _pixels(data)
    on = _pixels(p.EditSession(data).add(p.Fill(ref, True)).apply().data)
    assert on == off
    # The reversal: the covering widget first, the box second. The box's
    # covered_by is empty, and its fill is visible.
    reversed_data = pair_file(annots=b"/Annots [60 0 R 20 0 R]")
    widgets, _ = widgets_of(reversed_data)
    assert widgets[0].covered_by == (1,)
    assert widgets[1].covered_by == ()
    on_reversed = _pixels(p.EditSession(reversed_data).add(p.Fill(ref, True)).apply().data)
    off_reversed = _pixels(reversed_data)
    assert on_reversed != off_reversed


def test_the_render_shows_a_disjoint_coverer_hides_nothing():
    """A coverer off the box lists for nobody, and the fill stays visible."""
    data = pair_file(cover_rect=b"[50 0 70 40]")
    widgets, _ = widgets_of(data)
    assert widgets[0].covered_by == ()
    off = _pixels(data)
    on = _pixels(p.EditSession(data).add(p.Fill(_ref(), True)).apply().data)
    assert on != off


def _overprint(kind, *, before=False, alone=False):
    """Synthetic checked black box on a mid-grey page and a coincident annotation."""
    objects = _objects(on=b"Yes")
    objects[20] = objects[20].replace(b"/Off", b"/Yes", 2)
    objects[50] = stream(b"0.502 g 0 0 80 40 re f")
    other = b"60 0 R"
    box = b"20 0 R"
    order = other if alone else (other + b" " + box if before else box + b" " + other)
    objects[3] = objects[3].replace(
        b"/Annots [20 0 R 30 0 R]", b"/Contents 50 0 R /Annots [" + order + b"]"
    )
    objects[1] = objects[1].replace(
        b"20 0 R 30 0 R", order if kind != "square" else (b"" if alone else box)
    )
    rect = b"/Rect [10 10 30 30] /F 4"
    tx = b"/Subtype /Widget /T (cover) /FT /Tx /V ()"
    white = b" /AP << /N 61 0 R >>"
    entries = {
        "saved": tx + white,
        "none": tx,
        "mk": tx + b" /MK << /BG [1 1 1] >>",
        "mk-button": b"/Subtype /Widget /T (cover) /FT /Btn /AS /Off /V /Off "
        b"/MK << /BG [1 1 1] /BC [1 1 1] >> /BS << /S /S /W 7 >>",
        "square": b"/Subtype /Square" + white,
    }
    objects[60] = b"<< /Type /Annot " + rect + b" " + entries[kind] + b" >>"
    if kind in ("saved", "square"):
        objects[61] = stream(WHITE, BOX)
    return build(objects, 1)


@pytest.mark.parametrize("kind", ["saved", "none", "mk", "mk-button", "square"])
@pytest.mark.parametrize("before", [False, True])
def test_candidate_places_do_not_depend_on_saved_artwork(kind, before):
    widgets, _ = widgets_of(_overprint(kind, before=before))
    target = widgets[int(before)]
    assert target.ref.object_number == 20
    assert target.covered_by == (() if before else (1,))


def _centre(data, forms):
    runtime.start()
    with runtime.engine(), pypdfium2.PdfDocument(io.BytesIO(data)) as doc:
        if forms:
            doc.init_forms()
        page = doc[0]
        try:
            bitmap = page.render(scale=1, may_draw_forms=forms, draw_annots=True, grayscale=True)
            try:
                return bitmap.buffer[20 * bitmap.stride + 20]
            finally:
                bitmap.close()
        finally:
            page.close()


@pytest.mark.parametrize(
    ("kind", "after", "off", "alone"),
    [
        ("saved", 255, 128, 255),
        ("none", 0, 128, 128),
        ("mk", 255, 128, 255),
        ("mk-button", 255, 128, 255),
        ("square", 0, 255, 255),
    ],
)
def test_pdfium_centre_with_and_without_the_widget_pass(kind, after, off, alone):
    for before in (False, True):
        data = _overprint(kind, before=before)
        assert _centre(data, True) == (0 if before else after)
        assert _centre(data, False) == off
    assert _centre(_overprint(kind, alone=True), True) == alone


def test_mixed_candidates_keep_original_places():
    objects = _objects()
    objects.update(square_annotation(b"[10 10 30 30]", painted=False))
    objects[82] = objects[80].replace(b"/F 4", b"/F 6")
    objects[83] = objects[80].replace(b"[10 10 30 30]", b"[30 10 50 30]")
    objects[84] = objects[80].replace(b"/F 4", b"/F 36")
    objects[85] = objects[80]
    objects[3] = objects[3].replace(b"30 0 R]", b"30 0 R 80 0 R 82 0 R 83 0 R 84 0 R 85 0 R]")
    widgets, _ = widgets_of(build(objects, 1))
    assert widgets[0].covered_by == (2, 6)
    assert widgets[1].covered_by == (4,)


@pytest.mark.parametrize(
    ("flags", "undecided"), [(b"/F 4", True), (b"/F 6", False), (b"/F 36", False)]
)
@pytest.mark.parametrize("state", [b"/Missing", b"(X)"])
def test_invalid_state_matters_only_for_shown_overlaps(flags, undecided, state):
    objects = _objects()
    objects.update(square_annotation(b"[10 10 30 30]", flags))
    objects[80] = objects[80].replace(
        b"/AP << /N 81 0 R >>", b"/AS " + state + b" /AP << /N << /X 81 0 R >> >>"
    )
    objects[3] = objects[3].replace(b"30 0 R]", b"30 0 R 80 0 R]")
    widgets, _ = widgets_of(build(objects, 1))
    if undecided:
        assert widgets[0].covered_by.reason == UnknownReason.UNREADABLE
    else:
        assert widgets[0].covered_by == ()
    assert widgets[1].covered_by == ()


@pytest.mark.parametrize("widget", [True, False])
@pytest.mark.parametrize("value", [b"/X", b"/Missing"])
def test_empty_state_name_leaves_selection_to_the_value(widget, value):
    """Synthetic /AS / makes no choice. /V selects object 62 or no artwork."""
    objects = _objects()
    subtype = b"/Square"
    if widget:
        subtype = b"/Widget /T (cover) /FT /Btn"
        objects[1] = objects[1].replace(b"/Fields [", b"/Fields [60 0 R ")
    objects[3] = objects[3].replace(b"30 0 R]", b"30 0 R 60 0 R]")
    objects[60] = (
        b"<< /Type /Annot /Subtype "
        + subtype
        + b" /Rect [0 0 80 40] /AS / /V "
        + value
        + b" /AP << /N << /X 62 0 R >> >> >>"
    )
    objects[62] = stream(WHITE, BOX)
    with p.open(build(objects, 1)) as document:
        widgets = p.widgets(document, 0)
        cover = widgets[-1] if widget else p.annotations(document, 0)[-1]
        assert cover.ref.annotation_index == 2
        if value == b"/X":
            assert cover.appearance.ref.object_number == 62
        else:
            assert cover.appearance is None
        assert widgets[0].covered_by == (2,)


@pytest.mark.parametrize("flags", [b"/F 2", b"/F 32", b"/F 10", b"/F 48", b"/F 0", b"/F (2)"])
def test_unreadable_later_rectangle(flags):
    """Synthetic square at slot 2. Only readable Hidden or NoView excludes it."""
    objects = _objects()
    objects.update(square_annotation(b"[10 10 20]", flags=flags))
    objects[3] = objects[3].replace(b"/Annots [20 0 R 30 0 R]", b"/Annots [20 0 R 30 0 R 80 0 R]")
    widgets, _ = widgets_of(build(objects, 1))
    for widget in widgets.values():
        if flags in (b"/F 0", b"/F (2)"):
            assert widget.covered_by.reason == UnknownReason.INVALID
            assert ("flags" if flags == b"/F (2)" else "rectangle") in widget.covered_by.detail
        else:
            assert widget.covered_by == ()
