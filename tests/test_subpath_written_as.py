"""`Subpath.written_as`: how each subpath was written, checked against PDFium (#169).

Every file is built from the numbers the content writes; expected values are
the construction's.
"""

from __future__ import annotations

import dataclasses
import io
import pickle
import sys
import time
import tracemalloc
import zlib
from enum import StrEnum
from unittest.mock import patch

import pikepdf
import pytest

import pdfacts
from pdfacts import Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.protocols import DrawnPath, WalkedPath
from pdfacts.core.geometry import Rect
from pdfacts.graphics.paths import Segment, SegmentKind, ShapeKind, Subpath, SubpathSource
from pdfacts.graphics.reader import _subpaths
from synthetic.builder import PageSpec, build, document, stream

R = SubpathSource.RECTANGLE
S = SubpathSource.SEGMENTS
MOVE = Segment(SegmentKind.MOVE, (pdfacts.Point(0, 0),))
LINE = Segment(SegmentKind.LINE, (pdfacts.Point(10, 0),))


def page_file(
    content: bytes,
    resources: bytes = b"",
    extra: dict[int, bytes] | None = None,
    annots: bytes = b"",
) -> bytes:
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Resources << " + resources + b" >>"
    )
    page += b" /Contents 5 0 R" + (b" /Annots " + annots if annots else b"") + b" >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: page,
        5: stream(content),
    }
    if extra:
        objects.update(extra)
    return build(objects, 1)


def written(data: bytes, page: int = 0) -> list[tuple[SubpathSource | Unknown, ...]]:
    found = _paths(data, page)
    assert isinstance(found, tuple)
    return [tuple(s.written_as for s in p.subpaths) for p in found]


def _paths(data: bytes, page: int = 0):
    with pdfacts.open(data) as d:
        return pdfacts.paths(d, page)


def _strip(paths):
    """Every value of `paths()` but `written_as`."""
    return tuple(
        dataclasses.replace(
            p,
            subpaths=tuple(dataclasses.replace(s, written_as=R) for s in p.subpaths)
            if isinstance(p.subpaths, tuple)
            else p.subpaths,
        )
        for p in paths
    )


# The enum, default and field


def test_enum_values_export_and_caller_default():
    assert issubclass(SubpathSource, StrEnum)
    assert (R.value, S.value) == ("rectangle-operator", "segments")
    assert pdfacts.SubpathSource is SubpathSource
    assert "SubpathSource" in pdfacts.__all__
    assert dataclasses.fields(Subpath)[-1].name == "written_as"

    own = Subpath((MOVE, LINE))
    assert isinstance(own.written_as, Unknown)
    assert own.written_as.reason is UnknownReason.NOT_READ
    assert pickle.loads(pickle.dumps(own)) == own

    for bad in ("rectangle-operator", None, 1):
        with pytest.raises(TypeError):
            Subpath((MOVE, LINE), written_as=bad)


def test_written_as_does_not_change_shape_rect_or_quad():
    segs = _shape_segments()
    rect1 = Subpath(segs, written_as=R)
    rect2 = Subpath(segs, written_as=S)
    plain = Subpath(segs)
    assert (rect1.shape, rect1.rect, rect1.quad) == (plain.shape, plain.rect, plain.quad)
    assert (rect2.shape, rect2.rect, rect2.quad) == (plain.shape, plain.rect, plain.quad)
    assert plain.shape is ShapeKind.RECTANGLE


def _shape_segments():
    return (
        Segment(SegmentKind.MOVE, (pdfacts.Point(0, 0),)),
        Segment(SegmentKind.LINE, (pdfacts.Point(10, 0),)),
        Segment(SegmentKind.LINE, (pdfacts.Point(10, 10),)),
        Segment(SegmentKind.LINE, (pdfacts.Point(0, 10),)),
        Segment(SegmentKind.LINE, (pdfacts.Point(0, 0),), True),
    )


def test_the_two_pages_of_the_issue():
    data = document(
        [
            PageSpec(b"/MediaBox [0 0 600 600]", content=b"500 202 40 1 re f"),
            PageSpec(
                b"/MediaBox [0 0 600 600]", content=b"500 202 m 540 202 l 540 201 l 500 201 l h f"
            ),
        ]
    )
    with pdfacts.open(data) as d:
        p0 = pdfacts.paths(d, 0)
        p1 = pdfacts.paths(d, 1)
    assert isinstance(p0, tuple) and isinstance(p1, tuple)
    assert len(p0) == len(p1) == 1
    assert written_as_of(p0) == [(R,)] and written_as_of(p1) == [(S,)]
    assert p0[0].subpaths[0].shape is p1[0].subpaths[0].shape is ShapeKind.RECTANGLE
    corners0 = [(500, 202), (540, 202), (540, 203), (500, 203)]
    corners1 = [(500, 202), (540, 202), (540, 201), (500, 201)]
    assert p0[0].subpaths[0].rect == Rect(
        min(x for x, _ in corners0),
        min(y for _, y in corners0),
        max(x for x, _ in corners0),
        max(y for _, y in corners0),
    )
    assert p1[0].subpaths[0].rect == Rect(
        min(x for x, _ in corners1),
        min(y for _, y in corners1),
        max(x for x, _ in corners1),
        max(y for _, y in corners1),
    )


def written_as_of(paths) -> list[tuple]:
    return [tuple(s.written_as for s in p.subpaths) for p in paths]


# Subpaths read from operators, from construction


@pytest.mark.parametrize(
    "content, expected, count",
    [
        (b"10 10 20 5 re f", (R,), 1),
        (b"0 0 m 10 0 l 10 10 l 0 10 l h f", (S,), 1),
        (b"10 10 20 5 re 100 100 m 120 130 l f", (R, S), 1),  # both kinds in one path
        (b"0 0 m 10 10 l 100 100 20 5 re f", (S, R), 1),
        (b"10 10 20 5 re 50 50 20 5 re f", (R, R), 1),  # re twice
        (b"10 10 20 5 re 100 100 l S", (R, S), 1),  # l after re's closed rectangle
        (b"0 0 m 10 10 l h 50 50 l f", (S, S), 1),  # l after h: begun after h
        (b"10 10 20 5 re h 50 50 l f", (R, S), 1),
        (b"10 10 20 5 re 50 50 m 60 60 l f", (R, S), 1),  # m after re
        (b"0 0 m 10 0 l 50 50 m 80 80 l f", (S, S), 1),
        (b"0 0 m 10 0 l 50 50 m f", (S,), 1),  # a move with no line before f is dropped
        (b"0 0 100 100 re W n 50 50 10 10 re f", (R,), 1),  # W n clip is not a painted path
        (
            b"0 0 100 100 re W 50 50 10 10 re f",
            (R, R),
            1,
        ),  # W without n: PDFium keeps both subpaths
        (b"0 0 m 10 10 l W 50 50 l S", (S,), 1),  # W inside an open subpath splits none
    ],
    ids=[
        "re",
        "m-lines-h",
        "re-then-m",
        "m-then-re",
        "re-re",
        "re-then-l",
        "h-then-l",
        "re-h-then-l",
        "re-then-m2",
        "m-l-m-l",
        "trailing-m",
        "Wn-then-re",
        "W-then-re",
        "W-in-m",
    ],
)
def test_written_as_of_constructed_subpaths(content, expected, count):
    found = _paths(page_file(content))
    assert isinstance(found, tuple)
    assert len(found) == count
    assert written_as_of(found) == [expected]
    assert all(not isinstance(s.written_as, Unknown) for p in found for s in p.subpaths)


def test_clipping_alone_and_move_alone_draw_no_paths():
    for content in (b"0 0 100 100 re W n", b"10 10 m f"):
        assert _paths(page_file(content)) == ()


def test_form_drawn_several_times():
    form = stream(
        b"0 0 10 10 re f 20 0 m 40 0 l S", b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"
    )
    content = b"q 1 0 0 1 50 50 cm /F Do Q 1 0 0 1 200 200 cm /F Do"
    data = page_file(content, b"/XObject << /F 7 0 R >>", {7: form})
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 4
    assert written_as_of(found) == [(R,), (S,), (R,), (S,)]
    # Placed points come from the construction: form space, then cm, then /Matrix (none).
    moves = [(s.segments[0].end.x, s.segments[0].end.y) for p in found for s in p.subpaths]
    assert moves == [(50, 50), (70, 50), (200, 200), (220, 200)]


def test_appearance_paths_and_a_form_in_an_appearance():
    form = stream(b"0 0 5 5 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]")
    appearance = stream(
        b"0 0 10 10 re f 20 0 m 30 0 l S /Fm Do",
        b"/Type /XObject /Subtype /Form /BBox [0 0 50 50] "
        b"/Resources << /XObject << /Fm 10 0 R >> >>",
    )
    extra = {
        8: b"<< /Type /Annot /Subtype /Square /Rect [100 100 200 200] /AP << /N 9 0 R >> >>",
        9: appearance,
        10: form,
    }
    data = page_file(b"", extra=extra, annots=b"[8 0 R]")
    found = _paths(data)
    assert isinstance(found, tuple)
    appearance_paths = [p for p in found if p.annotation_flags is not None]
    assert len(appearance_paths) == 3
    assert written_as_of(appearance_paths) == [(R,), (S,), (R,)]
    assert all(p.fill is not None or p.stroke is not None for p in appearance_paths)


# Byte 0x0B, strings and inline images


@pytest.mark.parametrize(
    "data, expected",
    [
        (b"q \x0b Q", True),
        (b"(a\x0bb)", False),
        (b"(a (b\x0b) c)", False),
        (b"(a \\( \x0b)", False),  # \( is an escaped paren, string still open
        (b"(\\) \x0b)", False),  # \) does not close the string
        (b"(\\\\) \x0b", True),  # \\ is an escaped backslash, then ) closes
        (b"(a\\) \x0b", False),  # unclosed string after escaped paren: still inside
        (b"<4142\x0b>", False),
        (b"<4142> \x0b", True),
        (b"<< /K (a\x0b) /H <0B\x0b> >>", False),
        (b"<< /K 1 >> \x0b", True),  # << is a dictionary, not a hex string
        (b"(ok) <00> \x0b (a\x0b)", True),
        (b"(ok) <00>", False),
        (b"% \x0b comment", True),  # only strings hide a byte, not comments
        (b"<unclosed \x0b hex", False),
    ],
)
def test_outside_strings_on_raw_bytes(data, expected):
    assert qpdf_backend._outside_strings(data, 0x0B) is expected


def test_outside_strings_is_linear_on_deep_nesting_and_many_escapes():
    deep = b"(" * 20000 + b"\x0b" + b")" * 20000
    assert qpdf_backend._outside_strings(deep, 0x0B) is False
    escaped = b"(" + b"\\(" * 30000 + b"\x0b"
    assert qpdf_backend._outside_strings(escaped, 0x0B) is False
    hexes = b"<0041>" * 20000 + b"\x0b"
    assert qpdf_backend._outside_strings(hexes, 0x0B) is True


def test_byte_0b_inside_a_string_does_not_refuse_written_as_outside_does(monkeypatch):
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    res = b"/Font << /F1 6 0 R >>"
    font_obj = {6: font}
    inside = page_file(b"10 10 20 5 re f BT /F1 9 Tf (a\x0bb) Tj ET ", res, dict(font_obj))
    assert written(inside) == [(R,)]

    # Outside a string, 0x0B makes an operand of `re` wrong for PDFium (#276),
    # so the operand check refuses the page before the subpath walk.
    outside = page_file(b"10 10 \x0b20 5 re f", b"", None)
    expected = Unknown(UnknownReason.INVALID, "re with operands ISO 32000-1 does not allow")
    assert _paths(outside) == expected
    monkeypatch.setattr(qpdf_backend.QpdfDocument, "page_path_walk", lambda self, i, c: None)
    assert _paths(outside) == expected


def test_inline_image_counts_as_today_for_written_as():
    # Inline image draws a path? Draw a path before and after it: walk refuses
    # the content as it does for colours, and written_as is unknown on the paths.
    data = page_file(b"0 0 10 10 re f BI /W 1 /H 1 /BPC 8 /CS /G ID x EI 20 20 10 10 re f")
    got = written(data)
    assert len(got) == 2 and all(len(t) == 1 and isinstance(t[0], Unknown) for t in got)
    p = _paths(data)
    assert isinstance(p, tuple) and len(p) == 2
    assert all(s.written_as.reason is UnknownReason.UNREADABLE for pa in p for s in pa.subpaths)


# A pattern page and the colour rule kept apart


def _pattern_data(content: bytes) -> bytes:
    shading = (
        b"<< /Type /Pattern /PatternType 2 /Shading << /ShadingType 2 /ColorSpace /DeviceGray "
        b"/Coords [0 0 1 1] /Function << /FunctionType 2 /Domain [0 1] /N 1 >> >> >>"
    )
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    return page_file(
        content,
        b"/Pattern << /P 6 0 R >> /Font << /F1 7 0 R >>",
        {6: shading, 7: font},
    )


def test_a_pattern_page_gives_written_as_and_keeps_colours_rule_for_0b():
    plain = _paths(_pattern_data(b"/Pattern cs /P scn 10 10 20 20 re f"))
    assert written_as_of(plain) == [(R,)]

    # 0x0B inside a literal string: colours refuse it as always, written_as reads it.
    data = _pattern_data(b"/Pattern cs /P scn 10 10 20 20 re f BT /F1 9 Tf (a\x0bb) Tj ET ")
    p = _paths(data)
    assert written_as_of(p) == [(R,)]
    assert isinstance(p[0].fill_colour, Unknown)
    assert p[0].fill_colour.reason is UnknownReason.UNREADABLE


# Disagreements and non-regression of every other fact


def test_disagreements_make_written_as_unknown_and_touch_nothing_else(monkeypatch):
    data = page_file(b"10 10 20 5 re 100 100 m 120 130 l f")
    baseline = _paths(data)
    assert written_as_of(baseline) == [(R, S)]  # non-vacuous: known before patching

    real = qpdf_backend.QpdfDocument.page_path_walk
    captured = {}

    def capture(self, index, cap):
        captured["walk"] = real(self, index, cap)
        return captured["walk"]

    monkeypatch.setattr(qpdf_backend.QpdfDocument, "page_path_walk", capture)
    _paths(data)
    w = captured["walk"][0]
    sp = w.subpaths

    cases = [
        (None, UnknownReason.UNREADABLE),
        ((), UnknownReason.ENGINES_DISAGREE),
        ([w, w], UnknownReason.ENGINES_DISAGREE),
        ([dataclasses.replace(w, fill_mode=0)], UnknownReason.ENGINES_DISAGREE),
        ([dataclasses.replace(w, stroked=not w.stroked)], UnknownReason.ENGINES_DISAGREE),
        (
            [dataclasses.replace(w, first=(w.first[0] + 5.0, w.first[1]))],
            UnknownReason.ENGINES_DISAGREE,
        ),
        ([dataclasses.replace(w, subpaths=sp[:1])], UnknownReason.ENGINES_DISAGREE),
        (
            [dataclasses.replace(w, subpaths=((sp[0][0] + 5.0, sp[0][1], sp[0][2]), *sp[1:]))],
            UnknownReason.ENGINES_DISAGREE,
        ),
    ]
    for replacement, reason in cases:
        monkeypatch.setattr(
            qpdf_backend.QpdfDocument, "page_path_walk", lambda self, index, cap, r=replacement: r
        )
        with pdfacts.open(data) as d:
            after = pdfacts.paths(d, 0)
            images_after = pdfacts.images(d, 0)
        assert isinstance(after, tuple)
        assert all(
            isinstance(s.written_as, Unknown) and s.written_as.reason is reason
            for p in after
            for s in p.subpaths
        ), replacement
        with pdfacts.open(data) as d0:
            images_before = pdfacts.images(d0, 0)
        assert _strip(after) == _strip(baseline)
        assert images_after == images_before


def test_first_point_tolerance_is_the_one_colours_use(monkeypatch):
    content = b"1000 1000 20 5 re f"
    data = page_file(content)

    def fake(self, index, cap, offset):
        return (
            WalkedPath(2, False, (1000.0 + offset, 1000.0), ((1000.0 + offset, 1000.0, "re"),)),
        )

    # Within rel_tol 1e-6 + abs_tol 1e-4 (0.0011 at 1000), as colours use: one point.
    monkeypatch.setattr(
        qpdf_backend.QpdfDocument, "page_path_walk", lambda self, i, c: fake(self, i, c, 0.0005)
    )
    assert written(data) == [(R,)]
    # Outside it: not the same point, so written_as is unknown.
    monkeypatch.setattr(
        qpdf_backend.QpdfDocument, "page_path_walk", lambda self, i, c: fake(self, i, c, 0.01)
    )
    assert all(isinstance(w, Unknown) for t in written(data) for w in t)


def test_a_real_disagreement_prefers_unknown():
    # m then h before any segment: PDFium makes a closed lone-move subpath plus
    # the line's subpath; QPDF's walk counts them otherwise. written_as is
    # unknown; the subpaths' shapes and points stay.
    data = page_file(b"10 10 m h 50 50 l f")
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 1
    subs = found[0].subpaths
    assert isinstance(subs, tuple) and len(subs) > 0
    assert all(isinstance(s.written_as, Unknown) for s in subs)
    assert all(s.shape is not None for s in subs)


def test_no_other_fact_of_paths_changes_with_the_field(monkeypatch):
    form = stream(
        b"10 10 20 5 re f 30 0 m 40 10 l S", b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"
    )
    content = (
        b"1 0 0 rg 0 0 30 20 re f /F Do 100 100 m 110 100 120 110 130 120 c S 0 0 100 100 re W n"
    )
    data = page_file(content, b"/XObject << /F 7 0 R >>", {7: form})
    with pdfacts.open(data) as d:
        before_p, before_i = pdfacts.paths(d, 0), pdfacts.images(d, 0)
    assert written_as_of(before_p) and any(
        not isinstance(s.written_as, Unknown) for p in before_p for s in p.subpaths
    )
    monkeypatch.setattr(qpdf_backend.QpdfDocument, "page_path_walk", lambda self, index, cap: None)
    with pdfacts.open(data) as d:
        after_p, after_i = pdfacts.paths(d, 0), pdfacts.images(d, 0)
    assert _strip(before_p) == _strip(after_p)
    assert before_i == after_i


def test_appearance_walk_refusal_leaves_other_appearance_facts(monkeypatch):
    appearance = stream(b"0 0 10 10 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]")
    extra = {
        8: b"<< /Type /Annot /Subtype /Square /Rect [100 100 200 200] /AP << /N 9 0 R >> >>",
        9: appearance,
    }
    data = page_file(b"", extra=extra, annots=b"[8 0 R]")
    assert written(data) == [(R,)]
    before = _strip(_paths(data))
    monkeypatch.setattr(
        qpdf_backend.QpdfDocument, "appearance_path_walk", lambda self, i, p, c: None
    )
    after = _paths(data)
    assert all(isinstance(s.written_as, Unknown) for pa in after for s in pa.subpaths)
    assert _strip(after) == before


def test_no_walk_when_pdfium_gives_no_path_object(monkeypatch):
    calls = []
    real = qpdf_backend._paint_subpaths

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(qpdf_backend, "_paint_subpaths", spy)
    # Text-only page, even with a pattern colour set (so colours walk runs): no subpath walk.
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    shading = (
        b"<< /Type /Pattern /PatternType 2 /Shading << /ShadingType 2 /ColorSpace /DeviceGray "
        b"/Coords [0 0 1 1] /Function << /FunctionType 2 /Domain [0 1] /N 1 >> >> >>"
    )
    text_only = page_file(
        b"/Pattern cs /P scn BT /F1 9 Tf (a) Tj ET ",
        b"/Font << /F1 6 0 R >> /Pattern << /P 8 0 R >>",
        {6: font, 8: shading},
    )
    assert _paths(text_only) == ()
    assert calls == []


def test_one_subpath_walk_on_a_pattern_page(monkeypatch):
    calls = []
    real = qpdf_backend._paint_subpaths

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(qpdf_backend, "_paint_subpaths", spy)
    data = _pattern_data(b"/Pattern cs /P scn 10 10 20 5 re f 40 40 m 50 50 l S")
    with pdfacts.open(data) as d:
        p = pdfacts.paths(d, 0)
    assert isinstance(p, tuple) and len(p) == 2
    assert written_as_of(p) == [(R,), (S,)]
    assert calls == [1]


# One QPDF parse per content, inline images that end alike, Pattern space with a base


def test_page_written_walk_parses_each_content_once_per_call_and_no_more(monkeypatch):
    page_content = b"10 10 20 5 re f /F Do /F Do"
    form_content = b"5 5 10 5 re f"
    form = stream(form_content, b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]")
    data = page_file(page_content, b"/XObject << /F 7 0 R >>", {7: form})
    q = qpdf_backend.QpdfDocument.open(data, None)
    real = qpdf_backend._parse_content
    seen: list[bytes] = []

    def spy(owner, read, *args, **kwargs):
        seen.append(bytes(owner.read_bytes()))
        return real(owner, read, *args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_parse_content", spy)
    try:
        first = q.page_path_walk(0, 4)
        assert len(seen) == 2  # the page's content once, the form once (drawn twice)
        assert sorted(seen) == sorted([page_content, form_content])
        seen.clear()
        second = q.page_path_walk(0, 4)
        # Kept for one call only: a second call walks again, with nothing reused.
        assert first == second
        assert len(seen) == 2 and sorted(seen) == sorted([page_content, form_content])
    finally:
        q.close()


def test_pattern_page_subpath_walk_runs_once_beside_base_colour_walk(monkeypatch):
    page_content = b"/Pattern cs /P scn 10 10 20 5 re f"
    app_content = b"0.2 0.4 0.6 rg 30 30 10 10 re f"
    shading = (
        b"<< /Type /Pattern /PatternType 2 /Shading << /ShadingType 2 /ColorSpace /DeviceGray "
        b"/Coords [0 0 1 1] /Function << /FunctionType 2 /Domain [0 1] /N 1 >> >> >>"
    )
    appearance = stream(app_content, b"/Type /XObject /Subtype /Form /BBox [0 0 40 40]")
    extra = {
        6: shading,
        8: b"<< /Type /Annot /Subtype /Square /Rect [100 100 140 140] /AP << /N 9 0 R >> >>",
        9: appearance,
    }
    data = page_file(page_content, b"/Pattern << /P 6 0 R >>", extra, annots=b"[8 0 R]")
    real = qpdf_backend._paint_subpaths
    sub_calls: list[int] = []

    def spy_sub(*a, **k):
        sub_calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(qpdf_backend, "_paint_subpaths", spy_sub)
    with pdfacts.open(data) as d:
        found = pdfacts.paths(d, 0)
    assert isinstance(found, tuple) and len(found) == 2
    assert written_as_of(found) == [(R,), (R,)]
    assert sub_calls == [1, 1]  # one subpath walk for the page and one for the appearance


PIXEL = b"BI /IM true /W 1 /H 1 ID \x00\nEI "
EI_IN_DATA = b"BI /IM true /W 32 /H 1 ID \x00EI!\nEI "
ID_AFTER_DELIM_LF = b"BI/IM true/W 1/H 1/D[1 0]\nID \xff\nEI\n"


@pytest.mark.parametrize(
    "image",
    [PIXEL, EI_IN_DATA, ID_AFTER_DELIM_LF],
    ids=["pixel", "ei-in-data", "id-after-delimiter"],
)
def test_inline_image_that_ends_alike_lets_written_as_go_on(image):
    if image is EI_IN_DATA:
        start = image.index(b"ID ") + 3
        assert b"EI" in image[start : image.index(b"\nEI", start)]
    data = page_file(b"10 10 20 5 re f " + image + b" 40 40 20 5 re f")
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 2
    assert [(s.rect.x0, s.rect.y0, s.rect.x1, s.rect.y1) for p in found for s in p.subpaths] == [
        (10.0, 10.0, 30.0, 15.0),
        (40.0, 40.0, 60.0, 45.0),
    ]
    assert written_as_of(found) == [(R,), (R,)]


def test_alike_inline_image_on_a_pattern_page_keeps_colours_refused():
    data = _pattern_data(b"/Pattern cs /P scn 10 10 20 5 re f " + PIXEL + b" 40 40 20 5 re f")
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 2
    assert written_as_of(found) == [(R,), (R,)]
    for p in found:
        assert isinstance(p.fill_colour, Unknown)
        assert p.fill_colour.reason is UnknownReason.UNREADABLE


@pytest.mark.parametrize(
    "image",
    [
        b"BI /#57 112 /H 1 /IM true ID Z EI ",  # review of #166: width spelled /#57
        b"BI /W 1 /H 1 /D [1 0]ID \x00\nEI ",  # review of #166: ID after delimiter ]
    ],
    ids=["hash57-width", "id-after-delimiter"],
)
def test_inline_image_that_does_not_end_alike_refuses_written_as(image, monkeypatch):
    data = page_file(b"10 10 20 5 re f " + image + b" 40 40 20 5 re f")
    baseline = _paths(data)
    assert len(baseline) == 2
    for p in baseline:
        for s in p.subpaths:
            assert isinstance(s.written_as, Unknown)
            assert s.written_as.reason is UnknownReason.UNREADABLE
    assert [(s.rect.x0, s.rect.y0) for p in baseline for s in p.subpaths] == [
        (10.0, 10.0),
        (40.0, 40.0),
    ]
    before_strip = _strip(baseline)
    monkeypatch.setattr(qpdf_backend.QpdfDocument, "page_path_walk", lambda self, i, c: None)
    assert _strip(_paths(data)) == before_strip


def test_pattern_space_with_a_base_makes_only_colour_unknown():
    resources = b"/ColorSpace << /PC [/Pattern /DeviceRGB] >>"
    data = page_file(b"/PC cs 10 10 20 5 re f 30 30 m 40 40 l S", resources)
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 2
    assert written_as_of(found) == [(R,), (S,)]
    assert isinstance(found[0].fill_colour, Unknown)
    assert found[0].fill_colour.reason is UnknownReason.UNREADABLE
    assert isinstance(found[1].stroke_colour, Unknown)
    assert found[1].stroke_colour.reason is UnknownReason.UNREADABLE


def test_a_move_alone_stays_refused_for_written_as():
    data = page_file(b"10 10 20 5 re f 50 50 m f")
    found = _paths(data)
    assert isinstance(found, tuple) and found
    for p in found:
        for s in p.subpaths:
            assert isinstance(s.written_as, Unknown)
            assert s.written_as.reason is UnknownReason.UNREADABLE


def test_written_walk_does_not_call_pattern_in_itself(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("_pattern_in ran inside page_path_walk")

    appearance = stream(b"30 30 5 5 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 40 40]")
    extra = {
        8: b"<< /Type /Annot /Subtype /Square /Rect [100 100 140 140] /AP << /N 9 0 R >> >>",
        9: appearance,
    }
    data = page_file(b"10 10 20 5 re f", extra=extra, annots=b"[8 0 R]")
    monkeypatch.setattr(qpdf_backend, "_pattern_in", forbidden)
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        found = q.page_path_walk(0, 4)
    finally:
        q.close()
    assert found is not None and len(found) == 1


@pytest.mark.parametrize(
    "content",
    [
        b"/Pattern cs 0.5 /P scn 10 10 20 5 re f",  # pattern with components
        b"/Pattern cs /Unknown scn 10 10 20 5 re f",  # name that names no pattern
    ],
    ids=["components", "no-such-pattern"],
)
def test_a_pattern_read_otherwise_for_colour_still_reads_written_as(content):
    found = _paths(_pattern_data(content))
    assert written_as_of(found) == [(R,)]
    assert isinstance(found[0].fill_colour, Unknown)
    assert found[0].fill_colour.reason is UnknownReason.UNREADABLE


def test_inline_image_page_subpath_walk_runs_once(monkeypatch):
    content = b"10 10 20 5 re f " + PIXEL + b" 40 40 20 5 re f"
    data = page_file(content)
    calls = []
    real = qpdf_backend._paint_subpaths

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(qpdf_backend, "_paint_subpaths", spy)
    found = _paths(data)
    assert written_as_of(found) == [(R,), (R,)]
    assert calls == [1]


# Review of #169 (d62276e): six blocking findings and walk memo lifetime


def _unscanned():
    return Unknown(
        UnknownReason.UNREADABLE,
        "QPDF cannot read the content, or warns that it misread an object of the file,"
        " or reads a name without bytes in it, to see whether a pattern colour is set",
    )


def test_review_1_comment_bi_in_header_is_not_the_image_bi_token(monkeypatch):
    content = (
        b"BI /IM true /W 160 /H 1 % BI /IM true /W 1 /H 1\nID x EI 0 0 1 1 re f %  EI 0 0 m 8 8 l f"
    )
    data = page_file(content)
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 1
    for s in found[0].subpaths:
        assert not (isinstance(s.written_as, SubpathSource))
        assert isinstance(s.written_as, Unknown)
        assert s.written_as.reason is UnknownReason.UNREADABLE


def test_review_1_parser_gives_offset_of_bi_token():
    content = b"BI /IM true /W 160 /H 1 % BI /IM true /W 1 /H 1\nID x EI 0 0 1 1 re f"
    q = pikepdf.open(io.BytesIO(page_file(content)))
    try:
        stream_obj = q.pages[0].Contents
        spans: list = []
        bad = qpdf_backend._parse_content(stream_obj, lambda op, opnds, n: None, inline=spans)
        assert bad is None
        assert len(spans) == 1
        bi_at, start, length = spans[0]
        assert bi_at == 0 and content[:2] == b"BI"  # first BI token, not "% BI" at index 27
        assert content[start : start + length][:1] == b"x"
    finally:
        q.close()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"% (\n0 0 m \x0b", True),  # ( in comment does not open a string
        (b"% (\n(a\x0b)", False),  # after newline ( opens a real string hiding 0x0B
        (b"% (\r0 0 m \x0b", True),  # CR ends a comment too
        (b"% ( in comment \x0b still \n (real)", True),  # 0x0B in comment is outside a string
        (b"(% ( in string \x0b)", False),  # % and ( inside a string are string bytes
        (b"<257B> % comment\n<0B>", False),
    ],
)
def test_review_2_outside_strings_skips_comments_to_cr_or_lf(raw, expected):
    assert qpdf_backend._outside_strings(raw, 0x0B) is expected


def test_review_2_0x0b_after_comment_paren_refuses_written_as():
    data = page_file(b"% (\n0 0 m 8 8 l n\x0b 0 0 1 1 re\x0b f")
    found = _paths(data)
    assert isinstance(found, tuple) and found
    for p in found:
        for s in p.subpaths:
            assert isinstance(s.written_as, Unknown)
            assert s.written_as.reason is UnknownReason.UNREADABLE


def _review3_file(contents_array: bytes, extra_streams: dict[int, bytes]) -> bytes:
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Resources << >> /Contents "
        + contents_array
        + b" >>",
        **extra_streams,
    }
    return build(objects, 1)


@pytest.mark.parametrize(
    "array", [b"[5 0 R 6 1 R 7 0 R]", b"[5 0 R 42]"], ids=["wrong-gen-ref", "number-in-array"]
)
def test_review_3_non_stream_part_of_contents_leaves_written_as_unreadable(array, monkeypatch):
    from test_tokens_read_otherwise import ref_detail

    data = _review3_file(
        array,
        {5: stream(b"0 0 10 10 re"), 6: stream(b"n 0 0 m 8 8 l"), 7: stream(b"f")},
    )
    found = _paths(data)
    if array == b"[5 0 R 6 1 R 7 0 R]":
        # Rule A (#220) refuses the document-wide wrong-generation reference.
        assert found == Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(3, 0, 6, 1, 0))
        return
    assert isinstance(found, tuple)
    for p in found:
        if isinstance(p.subpaths, tuple):
            for s in p.subpaths:
                assert isinstance(s.written_as, Unknown)
                assert s.written_as.reason is UnknownReason.UNREADABLE
    before = _strip(found)
    monkeypatch.setattr(qpdf_backend.QpdfDocument, "page_path_walk", lambda self, i, c: None)
    assert _strip(_paths(data)) == before


def test_review_4a_call_order_colours_unchanged_when_appearance_resources_warn():
    # The page sets blue before the appearance resolves a resource dictionary
    # containing /Other#00. That misread leaves the appearance colour unknown.
    extra = {
        8: b"<< /Type /Annot /Subtype /Square /Rect [100 100 200 200] /AP << /N 9 0 R >> >>",
        9: stream(
            b"/Fx Do 1 0 0 rg 0 0 10 10 re f",
            b"/Type /XObject /Subtype /Form /BBox [0 0 100 100] /Resources << /XObject 11 0 R >>",
        ),
        11: b"<< /Fx 12 0 R /Other#00 12 0 R >>",
        12: stream(b"", b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"),
    }
    data = page_file(b"0 0 1 rg 0 0 20 10 re f", extra=extra, annots=b"[8 0 R]")
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 2
    assert found[0].fill_colour == pdfacts.DisplayColour(0, 0, 255, 255)
    assert isinstance(found[1].fill_colour, Unknown)
    assert found[1].fill_colour.reason is UnknownReason.UNREADABLE


def test_review_4b_call_order_colours_unchanged_other_direction():
    # Resolving the page's /Fx exposes /Other#00 before either colour is
    # established. Both the page and the appearance lose their colour.
    page_dict = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] "
        b"/Resources << /XObject 11 0 R >> /Contents 5 0 R /Annots [8 0 R] >>"
    )
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: page_dict,
        5: stream(b"/Fx Do 0 0 1 1 re f"),
        8: b"<< /Type /Annot /Subtype /Square /Rect [100 100 200 200] /AP << /N 9 0 R >> >>",
        9: stream(b"1 0 0 rg 0 0 10 10 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"),
        11: b"<< /Fx 12 0 R /Other#00 12 0 R >>",
        12: stream(b"", b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"),
    }
    data = build(objects, 1)
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 2
    for p in found:
        assert isinstance(p.fill_colour, Unknown)
        assert p.fill_colour.reason is UnknownReason.UNREADABLE


_UNPAIRED_DETAIL = (
    "a pattern colour or colour space is set here, PDFium reports a colour of its own,"
    " and QPDF cannot read the content's colours path by path"
)


@pytest.mark.parametrize(
    "prefix",
    [
        b"%\x0b\n",  # comment with 0x0B
        b"BI /W 1 /H 1 /BPC 1 /CS /G ID \x00 EI ",  # one-pixel image in place of the comment
    ],
    ids=["0b-comment", "one-pixel-image"],
)
def test_review_5_paths_leaves_glyphs_and_warnings_as_before(prefix):
    content = prefix + b"BT /F1 9 Tf (a) Tj ET q /Pattern cs /P scn Q 1 0 0 rg 0 0 1 1 re f"
    data = page_file(
        content,
        b"/Font << /F1 7 0 R >> /Pattern 6 0 R",
        {
            6: b"<< /P << /PatternType 2 >> /Other#00 0 >>",
            7: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
    )
    with pdfacts.open(data) as d:
        ps = pdfacts.paths(d, 0)
        gs = pdfacts.glyphs(d, 0, rules=pdfacts.TextRules.V2)
        assert list(d.warnings) == []
    assert isinstance(ps, tuple) and len(ps) == 1
    assert ps[0].fill_colour == Unknown(UnknownReason.UNREADABLE, _UNPAIRED_DETAIL)
    assert isinstance(gs, tuple) and [g.text for g in gs] == ["a"]


def test_review_5_written_walk_alone_does_no_colour_lookups(monkeypatch):
    content = b"10 10 20 5 re f /Pattern cs 10 20 5 5 re f"
    data = page_file(content)

    def forbidden(*args, **kwargs):
        raise AssertionError("written_as walk looked up a pattern colour space or pattern")

    monkeypatch.setattr(qpdf_backend, "_pattern_space", forbidden)
    monkeypatch.setattr(qpdf_backend, "_known_pattern", forbidden)
    monkeypatch.setattr(qpdf_backend, "_pattern_base", forbidden)
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        walked = q.page_path_walk(0, 4)
    finally:
        q.close()
    assert walked is not None


def test_review_6_unfinished_bi_at_end_leaves_colour_unknown_as_before():
    data = page_file(b"1 g 0 0 1 1 re f BI /Pattern cs")
    (p,) = _paths(data)
    assert p.fill_colour == Unknown(
        UnknownReason.UNREADABLE,
        "a pattern colour is set here, and QPDF does not confirm the colour PDFium reports"
        " for the fill",
    )


def test_walk_results_are_not_kept_for_later_calls_or_after_close():
    # 70 pages, so an old 64-entry memo would fill up.
    objects: dict[int, bytes] = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    kids = b"[" + b" ".join(b"%d 0 R" % (20 + i) for i in range(70)) + b"]"
    objects[2] = b"<< /Type /Pages /Kids " + kids + b" /Count 70 >>"
    for i in range(70):
        objects[20 + i] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents %d 0 R >>" % (200 + i)
        )
        objects[200 + i] = stream(b"10 10 20 5 re f")
    data = build(objects, 1)
    q = qpdf_backend.QpdfDocument.open(data, None)
    try:
        for i in range(70):
            assert q.page_path_walk(i, 2) is not None
        assert not getattr(q, "_walk_memo", None)
    finally:
        q.close()
    assert not getattr(q, "_walk_memo", None)

    with pdfacts.open(data) as d:
        first = _strip(pdfacts.paths(d, 0))
        w1 = d.warnings
        second = _strip(pdfacts.paths(d, 0))
        w2 = d.warnings
    assert first == second
    assert w1 == w2


# Review of #169 (27ae640): six blocking findings and the unpainted subpath list bound

_R3_R = b"0 0 5 5 re f"
_R3_MR = b"0 0 m 5 0 l 5 5 l 0 5 l h f"
_R3_L = b"0 0 m 8 8 l f"
_R3_F = b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"


def _sources_of(found) -> list:
    assert isinstance(found, tuple)
    out = []
    for p in found:
        assert isinstance(p.subpaths, tuple)
        out.extend(s.written_as for s in p.subpaths)
    return out


def _assert_all_unknown_unreadable(sources) -> None:
    assert sources
    for item in sources:
        assert isinstance(item, Unknown)
        assert item.reason is UnknownReason.UNREADABLE


def test_r3_1_part_decoding_to_nothing_refuses_written_as():
    # Part 6 starts with '>', so ASCIIHex decodes it to b""; PDFium falls back
    # to its raw bytes, in which `0 0 m 8 8 l` draws the line (0,0)-(8,8) after
    # `n` ends `0 0 5 5 re`. QPDF's join has no part 6 and reads `re f`.
    data = _review3_file(
        b"[5 0 R 6 0 R 7 0 R]",
        {
            5: stream(_R3_R[:-2]),
            6: stream(b"> n " + _R3_L[:-2], b"/Filter /ASCIIHexDecode"),
            7: stream(b"f"),
        },
    )
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 1
    segs = [(seg.kind, [(p.x, p.y) for p in seg.points]) for seg in found[0].subpaths[0].segments]
    assert segs == [(SegmentKind.MOVE, [(0.0, 0.0)]), (SegmentKind.LINE, [(8.0, 8.0)])]
    _assert_all_unknown_unreadable(_sources_of(found))


def _form_do_file(resources_ref: bytes, obj6: bytes, page_x: bytes) -> bytes:
    return page_file(
        b"/M Do",
        b"/XObject << /M 8 0 R /X 7 0 R >>",
        {
            6: stream(obj6, _R3_F),
            7: stream(page_x, _R3_F),
            8: stream(b"/X Do", _R3_F + b" /Resources " + resources_ref),
            9: b"<< /XObject << /X 6 0 R >> >>",
        },
    )


def test_r3_2_wrong_generation_form_resources_refuses_written_as():
    from test_tokens_read_otherwise import ref_detail

    # Rule A (#220) refuses `9 1 R` where xref gives object 9 generation 0 for
    # the whole document, before paths() or written_as give values.
    data = _form_do_file(
        b"9 1 R",
        _R3_L
        if "test_r3_2_wrong_generation_form_resources_refuses_written_as".endswith("written_as")
        else _R3_MR,
        _R3_R,
    )
    found = _paths(data)
    assert found == Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(8, 0, 9, 1, 0))


def test_r3_2_both_rectangles_wrong_generation_resources_refuses():
    from test_tokens_read_otherwise import ref_detail

    # Rule A (#220) refuses `9 1 R` where xref gives object 9 generation 0 for
    # the whole document, before paths() or written_as give values.
    data = _form_do_file(
        b"9 1 R",
        _R3_L
        if "test_r3_2_both_rectangles_wrong_generation_resources_refuses".endswith("written_as")
        else _R3_MR,
        _R3_R,
    )
    found = _paths(data)
    assert found == Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(8, 0, 9, 1, 0))


@pytest.mark.parametrize(
    ("resources_ref", "obj6", "page_x", "expected"),
    [
        (b"9 0 R", _R3_L, _R3_R, S),  # form's own resources: line from 6
        (b"9 0 R", _R3_MR, _R3_R, S),  # m rectangle from 6, not re from page
        (b"9 0 R", _R3_R, _R3_MR, R),  # re rectangle from 6, not m from page
        (b"<< /XObject << /X 6 0 R >> >>", _R3_L, _R3_R, S),  # inline /Resources
        (b"<< /XObject << /X 6 0 R >> >>", _R3_R, _R3_L, R),
    ],
    ids=["9-0-line", "9-0-m-rect", "9-0-re-rect", "inline-line", "inline-re-rect"],
)
def test_r3_2_resource_identity_controls(resources_ref, obj6, page_x, expected):
    data = _form_do_file(resources_ref, obj6, page_x)
    assert written(data) == [(expected,)]


@pytest.mark.parametrize("between", ["none", "images"], ids=["paths-paths", "paths-images-paths"])
def test_r3_3_warned_object_is_read_fresh_on_next_call(between):
    data = page_file(_R3_R, extra={5: stream(_R3_R, b"/Length 12")})
    with pdfacts.open(data) as d:
        first = _sources_of(pdfacts.paths(d, 0))
        if between == "images":
            assert pdfacts.images(d, 0) == ()
        second = _sources_of(pdfacts.paths(d, 0))
    _assert_all_unknown_unreadable(first)
    _assert_all_unknown_unreadable(second)


@pytest.mark.parametrize(
    "tail",
    [
        b" BI",
        b" BI /W 1 /H 1",
        b" BI /W 1 /H 1 ID",
        b" BI /W 1 /H 1 ID x",
    ],
    ids=["after-bi", "in-header", "after-id", "in-image-data"],
)
def test_r3_4_unfinished_inline_image_at_eof_refuses(tail):
    found = _paths(page_file(_R3_R + tail))
    _assert_all_unknown_unreadable(_sources_of(found))


def test_r3_5_images_never_runs_written_walk():
    # Main's images() opens its own colour-pairing views via _opened, so assert
    # directly that images() never invokes the written_as walk methods.
    appearance = stream(_R3_R, b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]")
    image = stream(
        b"\x00",
        b"/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray"
        b" /BitsPerComponent 8",
    )
    files = [
        (page_file(_R3_R), 0),
        (
            page_file(
                b"",
                extra={
                    8: (
                        b"<< /Type /Annot /Subtype /Square /Rect [10 10 20 20]"
                        b" /AP << /N 9 0 R >> >>"
                    ),
                    9: appearance,
                },
                annots=b"[8 0 R]",
            ),
            0,
        ),
        (page_file(b"/Im Do", b"/XObject << /Im 6 0 R >>", {6: image}), 1),
    ]
    with (
        patch.object(
            qpdf_backend.QpdfDocument,
            "page_path_walk",
            side_effect=AssertionError("images() ran page written walk"),
        ) as wp,
        patch.object(
            qpdf_backend.QpdfDocument,
            "appearance_path_walk",
            side_effect=AssertionError("images() ran appearance written walk"),
        ) as ap,
    ):
        for data, image_count in files:
            with pdfacts.open(data) as d:
                found = pdfacts.images(d, 0)
            assert isinstance(found, tuple) and len(found) == image_count
            if image_count:
                assert (found[0].pixel_width, found[0].pixel_height) == (1, 1)
        assert wp.call_count == 0 and ap.call_count == 0


def test_r3_5_qpdf_failure_in_paths_is_contained_to_written_as():
    data = page_file(_R3_R)
    clean = _paths(data)
    assert isinstance(clean, tuple) and len(clean) == 1
    with pdfacts.open(data) as d:
        with patch.object(
            qpdf_backend, "_page_subpaths_walk", side_effect=pikepdf.PdfError("walk failed")
        ):
            found = pdfacts.paths(d, 0)
    assert isinstance(found, tuple) and len(found) == 1
    assert _strip(found) == _strip(clean)
    _assert_all_unknown_unreadable(_sources_of(found))

    # A failure opening only the walk's view is likewise contained.
    with pdfacts.open(data) as d:
        with patch.object(
            qpdf_backend.QpdfDocument,
            "_fresh_written_view",
            side_effect=pikepdf.PdfError("walk view failed"),
        ):
            found = pdfacts.paths(d, 0)
    assert isinstance(found, tuple) and len(found) == 1
    assert _strip(found) == _strip(clean)
    _assert_all_unknown_unreadable(_sources_of(found))


@pytest.mark.parametrize("error", [MemoryError, KeyboardInterrupt])
def test_r3_5_interrupts_from_walk_still_propagate(error):
    data = page_file(_R3_R)
    with pdfacts.open(data) as d:
        with patch.object(qpdf_backend, "_page_subpaths_walk", side_effect=error):
            with pytest.raises(error):
                pdfacts.paths(d, 0)


def test_r3_6_close_retry_still_closes_written_view():
    d = pdfacts.open(page_file(_R3_R))
    pdfacts.paths(d, 0)
    v = d._qpdf._written_view
    assert v is not None
    real_close_each = qpdf_backend.close_each
    raised = []

    def flaky(*closables):
        if not raised and any(x is d._qpdf._walked for x in closables):
            raised.append(True)
            raise KeyboardInterrupt
        return real_close_each(*closables)

    with patch.object(qpdf_backend, "close_each", side_effect=flaky) as spy:
        with pytest.raises(KeyboardInterrupt):
            d.close()
        assert raised
        retry_start = len(spy.call_args_list)
        d.close()
    retry_args = [x for c in spy.call_args_list[retry_start:] for x in c.args]
    assert any(x is v for x in retry_args)
    d.close()


def test_r3_minor_unpainted_subpath_list_is_bounded():
    content = b"0 0 1 1 re " * 100000 + b"n " + _R3_R
    data = page_file(content)
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=1)) as d:
        tracemalloc.start()
        found = pdfacts.paths(d, 0)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    assert isinstance(found, tuple) and len(found) == 1
    assert peak < 5 * 1024 * 1024, f"tracemalloc peak {peak} bytes"
    _assert_all_unknown_unreadable(_sources_of(found))


def _drawn(segments: tuple[tuple[int, float, float, bool], ...]) -> DrawnPath:
    return DrawnPath(
        matrix=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        segments=segments,
        fill_mode=2,
        stroke=False,
        fill_colour=None,
        stroke_colour=None,
        width=None,
        dash=None,
        dash_phase=None,
        cap=None,
        join=None,
        form_depth=0,
        clip_count=0,
    )


@pytest.mark.parametrize(
    ("segments", "kind", "expected"),
    [
        (
            ((2, 0.0, 0.0, False), (0, 8.0, 8.0, False)),
            "re",
            None,
        ),
        (
            (
                (2, 0.0, 0.0, False),
                (0, 5.0, 0.0, False),
                (0, 5.0, 5.0, False),
                (0, 0.0, 5.0, False),
                (0, 0.0, 0.0, False),
            ),
            "re",
            None,
        ),
        (
            (
                (2, 0.0, 0.0, False),
                (1, 2.0, 0.0, False),
                (1, 4.0, 1.0, False),
                (1, 5.0, 0.0, False),
                (0, 0.0, 5.0, False),
                (0, 0.0, 0.0, True),
            ),
            "re",
            None,
        ),
        (
            (
                (2, 0.0, 0.0, False),
                (0, 5.0, 0.0, False),
                (0, 5.0, 5.0, False),
                (0, 0.0, 5.0, False),
                (0, 0.0, 0.0, True),
            ),
            "re",
            R,
        ),
        (
            ((2, 0.0, 0.0, False), (0, 8.0, 8.0, False)),
            "m",
            S,
        ),
    ],
    ids=[
        "line-labelled-re",
        "open-lines-labelled-re",
        "curve-labelled-re",
        "re-control",
        "m-control",
    ],
)
def test_r3_2_re_origin_requires_four_closed_line_edges(segments, kind, expected):
    walk = WalkedPath(2, False, (0.0, 0.0), ((0.0, 0.0, kind),))
    (subpath,) = _subpaths(_drawn(segments), (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), walk)
    if kind == "re" and expected is not R:
        assert isinstance(subpath.written_as, Unknown)
        assert subpath.written_as.reason is UnknownReason.ENGINES_DISAGREE
    else:
        assert subpath.written_as is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            b"<< /BBox [.5 0 +1 -2.5 1e-3] /N#41 6 0 R /A /X >>",
            {b"/BBox": "LIST", b"/NA": (6, 0), b"/A": b"/X"},
        ),
        (
            b"<< /A (a\\)b (% x) [ ] << >>) /B <257B> /C null /D /Name% c\n >>",
            {b"/C": None, b"/D": b"/Name"},
        ),
        (b"<< /X [1 2 R 3 /S [4 5] << /Y (>>) >>] /Z 6 0 R >>", {b"/Z": (6, 0)}),
    ],
    ids=["decimals-and-escapes", "strings-hex-comments", "nested-refs"],
)
def test_r3_raw_dictionary_reader_handles_tokens(raw, expected):
    value, end = qpdf_backend._rawvalue(raw, 0, 0)
    assert isinstance(value, dict)
    for key, expected_value in expected.items():
        if expected_value == "LIST":
            assert isinstance(value[key], list) and len(value[key]) == 5
        elif expected_value is qpdf_backend._RAW_OTHER:
            assert value[key] is qpdf_backend._RAW_OTHER
        else:
            assert value[key] == expected_value
    assert qpdf_backend._rawskip(raw, end) == len(raw)


# Review of #169 at 9c6e7fc (round 4): six new blocking findings and xref sharing

_R4_R = b"0 0 5 5 re f"
_R4_S = b"0 0 m 7 0 l 7 9 l 0 9 l h f"
_R4_F = b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"


@pytest.mark.parametrize("bad_byte", [b"\x80", b"\xff"], ids=["0x80", "0xff"])
@pytest.mark.parametrize(
    "layout", ["inline", "indirect"], ids=["inline-xobject", "indirect-xobject"]
)
def test_r4_1_ambiguous_raw_name_bytes_in_xobject_refuse(bad_byte, layout):
    raw_group = b"<< /X 6 0 R /X" + bad_byte + b" 7 0 R >>"
    if layout == "inline":
        data = page_file(
            b"/X Do", b"/XObject " + raw_group, {6: stream(_R4_S, _R4_F), 7: stream(_R4_R, _R4_F)}
        )
    else:
        data = page_file(
            b"/X Do",
            b"/XObject 12 0 R",
            {6: stream(_R4_S, _R4_F), 7: stream(_R4_R, _R4_F), 12: raw_group},
        )
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 1
    sub = found[0].subpaths[0]
    # PDFium treats the literal byte as white space and reads a second /X = 7 0 R,
    # so it draws form 7's `0 0 5 5 re f` (first line to (5, 0)).
    assert (sub.segments[1].end.x, sub.segments[1].end.y) == (5.0, 0.0)
    assert sub.shape is ShapeKind.RECTANGLE
    assert isinstance(sub.written_as, Unknown)


@pytest.mark.parametrize("bad_byte", [b"\x80", b"\xff"], ids=["0x80", "0xff"])
def test_r4_1_ambiguous_raw_name_bytes_on_page_contents_refuse(bad_byte):
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Resources << >>"
                b" /Contents 5 0 R /Contents" + bad_byte + b" 6 0 R >>"
            ),
            5: stream(_R4_S),
            6: stream(_R4_R),
        },
        1,
    )
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 1
    sub = found[0].subpaths[0]
    # PDFium reads /Contents twice and the second (/Contents 6 0 R) wins: r.
    assert (sub.segments[1].end.x, sub.segments[1].end.y) == (5.0, 0.0)
    assert isinstance(sub.written_as, Unknown)


def test_r4_rawname_rejects_non_printable_bytes_literal_or_escaped():
    # Round 5 rule (1): a byte outside 0x21..0x7E in a resource name, literal or
    # escaped, is refused; no attempt to tell escapes from literal bytes.
    for raw in (
        b"/X\x80",
        b"/X\xff",
        b"/X\x7f",
        b"/X\x0b",
        b"/X\x01",
        b"/X#80",
        b"/X#ff",
        b"/X#20",
        b"/X#7F",
        b"/X#0B",
        b"/X#00",
    ):
        with pytest.raises(qpdf_backend._CannotCount):
            qpdf_backend._rawname(raw, 0)
    # In-range printable ASCII still decodes and passes, escaped or not.
    name, end = qpdf_backend._rawname(b"/X#21", 0)
    assert name == b"/X!" and end == len(b"/X#21")
    with pytest.raises(qpdf_backend._CannotCount):
        qpdf_backend._rawvalue(b"<< /X 6 0 R /X 7 0 R >>", 0, 0)


def test_r4_2_wrong_generation_filter_ref_refuses():
    from test_tokens_read_otherwise import ref_detail

    raw = b"% " + _R4_S.hex().encode() + b">\n" + _R4_R
    data = page_file(raw, extra={5: stream(raw, b"/Filter 9 1 R"), 9: b"/ASCIIHexDecode"})
    # Rule A (#220) refuses 9 1 R document-wide before paths() gives subpaths.
    assert _paths(data) == Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(5, 0, 9, 1, 0))


def test_r4_2_wrong_generation_decode_parms_ref_refuses():
    from test_tokens_read_otherwise import ref_detail

    compressed = zlib.compress(_R4_R)
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
                b" /Resources << >> /Contents 5 0 R >>"
            ),
            5: stream(compressed, b"/Filter /FlateDecode /DecodeParms 9 1 R"),
            9: b"<< /Predictor 1 >>",
        },
        1,
    )
    assert _paths(data) == Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(5, 0, 9, 1, 0))


@pytest.mark.parametrize(
    ("filter_dict", "obj9", "known"),
    [
        (b"/Filter 9 0 R", b"/ASCIIHexDecode", False),
        (b"/Filter [/ASCIIHexDecode]", None, True),
        (b"/Filter [9 0 R]", b"/ASCIIHexDecode", False),
        (b"/Filter /ASCIIHexDecode", None, True),
    ],
    ids=["indirect-name", "inline-array", "ref-array", "direct-name"],
)
def test_r4_2_valid_filter_references_control(filter_dict, obj9, known):
    # Round 5 rule (2): an indirect reference anywhere in /Filter is refused
    # even at the generation written; direct names/arrays of names stay known.
    valid_hex = _R4_S.hex().encode() + b">"
    extra = {5: stream(valid_hex, filter_dict)}
    if obj9 is not None:
        extra[9] = obj9
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
                b" /Resources << >> /Contents 5 0 R >>"
            ),
            **extra,
        },
        1,
    )
    if known:
        assert written(data) == [(S,)]
    else:
        ws = [w for tup in written(data) for w in tup]
        assert ws and all(
            isinstance(w, Unknown) and w.reason is UnknownReason.UNREADABLE for w in ws
        )


def test_r4_3_warned_walk_view_not_reused_by_next_walk_in_same_paths():
    # Page draws form 9 (`/M Do`), which draws form 11 whose /Length warns QPDF.
    # The page's annotation appearance /N is also form 9, so a walk that reuses
    # the warned view finds form 11 already resolved and gives known RECTANGLE.
    a = b"<< /Type /Annot /Subtype /Square /Rect [10 10 20 20] /AP << /N 9 0 R >> >>"
    data = page_file(
        b"/M Do",
        b"/XObject << /M 9 0 R >>",
        {
            8: a,
            9: stream(b"/X Do", _R4_F + b" /Resources << /XObject << /X 11 0 R >> >>"),
            11: stream(_R4_R, _R4_F + b" /Length 12"),
        },
        b"[8 0 R]",
    )
    found = _paths(data)
    assert isinstance(found, tuple) and len(found) == 2
    sources = []
    for p in found:
        assert isinstance(p.subpaths, tuple), p.subpaths
        for s in p.subpaths:
            sources.append(s.written_as)
    assert sources
    for w in sources:
        assert isinstance(w, Unknown), f"spent warning reused in same call: {sources}"


def test_r4_4_5_interrupts_in_session_or_view_leak_no_state_or_sources():
    q = qpdf_backend.QpdfDocument
    targets = []
    for attr in ("written_walk_session", "_fresh_written_view"):
        fn = getattr(q, attr)
        raw_fn = getattr(fn, "__wrapped__", fn)
        lines = sorted({e[2] for e in raw_fn.__code__.co_lines() if e[2] is not None})
        targets.append((raw_fn.__code__, lines))

    failures = []
    checked = 0
    for code, lines in targets:
        for n in lines:
            seen_sources = []
            seen_views = []
            fired = []

            def trace(
                fr,
                event,
                arg,
                _c=code,
                _n=n,
                _fired=fired,
                _ss=seen_sources,
                _sv=seen_views,
            ):
                if not _fired and event == "line" and fr.f_code is _c and fr.f_lineno == _n:
                    _fired.append(1)
                    src = fr.f_locals.get("sources")
                    if isinstance(src, list):
                        _ss.extend(list(src))
                    v = fr.f_locals.get("view")
                    if isinstance(v, pikepdf.Pdf):
                        _sv.append(v)
                    sys.settrace(None)
                    raise KeyboardInterrupt
                return trace

            data = page_file(_R4_R, extra={5: stream(_R4_R, b"/Length 12")})
            d = pdfacts.open(data)
            try:
                sys.settrace(trace)
                interrupted = False
                try:
                    pdfacts.paths(d, 0)
                except KeyboardInterrupt:
                    interrupted = True
                finally:
                    sys.settrace(None)
                if not interrupted:
                    continue
                checked += 1
                session_val = getattr(d._qpdf, "_written_session", 0)
                after = [pdfacts.paths(d, 0)[0].subpaths[0].written_as for _ in range(2)]
                bad_known = any(not isinstance(w, Unknown) for w in after)
                d.close()
                unclosed = [x.closed for x in seen_sources if not x.closed]
                # Close any local view that leaked outside self so the test itself leaks none.
                for v in seen_views:
                    try:
                        v.close()
                    except Exception:
                        pass
                clean_ok = True
                with pdfacts.open(page_file(_R4_R)) as d2:
                    clean_ws = [
                        s.written_as
                        for pa in pdfacts.paths(d2, 0)
                        for s in (pa.subpaths if isinstance(pa.subpaths, tuple) else ())
                    ]
                    clean_ok = bool(clean_ws) and all(w is R for w in clean_ws)
                if bad_known or unclosed or not clean_ok:
                    failures.append(
                        (
                            n,
                            session_val,
                            [str(w) for w in after] if bad_known else "unknown-ok",
                            len(unclosed),
                            clean_ok,
                        )
                    )
            finally:
                sys.settrace(None)
                d.close()

    assert checked >= 10, f"sweep barely hit any lines: {checked}"
    assert not failures, f"interrupt failures ({len(failures)} of {checked} lines): {failures[:10]}"


def test_r4_6_close_failure_contained_and_old_view_retained_for_retry():
    from unittest.mock import patch

    data = page_file(_R4_R)
    with pdfacts.open(data) as d:
        first = pdfacts.paths(d, 0)
        v = d._qpdf._written_view
        assert v is not None
        with patch.object(
            qpdf_backend, "close_each", side_effect=pikepdf.PdfError("close oops")
        ) as spy:
            found = pdfacts.paths(d, 0)  # must not raise EngineFailure or EngineError
        assert isinstance(found, tuple) and len(found) == 1
        assert _strip(found) == _strip(first)
        assert any(x is v for c in spy.call_args_list for x in c.args), (
            "old view was not offered to close_each or not retained"
        )
        # After the failure has passed, close() retries close_each with old v.
        real_ce = qpdf_backend.close_each
        with patch.object(qpdf_backend, "close_each", wraps=real_ce) as retry_spy:
            d.close()
        assert any(x is v for c in retry_spy.call_args_list for x in c.args)


def test_r4_xref_table_shared_per_clean_view(monkeypatch):
    # Page draws one re path; 100 annotations each draw form 9 through their own
    # appearance stream with an indirect /Resources (object 12). Every Do runs
    # raw resource identity checks that read the xref table.
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        12: b"<< /XObject << /M 9 0 R >> >>",
    }
    annot_refs = []
    for i in range(100):
        annot_num = 100 + i
        ap_num = 500 + i
        annot_refs.append(f"{annot_num} 0 R".encode())
        objects[annot_num] = (
            b"<< /Type /Annot /Subtype /Square /Rect [10 10 20 20] /AP << /N "
            + str(ap_num).encode()
            + b" 0 R >> >>"
        )
        objects[ap_num] = stream(
            b"/M Do",
            _R4_F + b" /Resources 12 0 R",
        )
    objects[3] = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Resources 12 0 R"
        b" /Contents 4 0 R /Annots [" + b" ".join(annot_refs) + b"] >>"
    )
    objects[4] = stream(_R4_R)
    objects[9] = stream(_R4_R, _R4_F + b" /Resources << >>")
    for k in range(10_000):
        objects[2000 + k] = str(k).encode()
    data = build(objects, 1)

    with pdfacts.open(data) as d:
        main_pdf_ids = {id(v) for v in vars(d._qpdf).values() if isinstance(v, pikepdf.Pdf)}
        real_xt = pikepdf.Pdf.get_xref_table
        walk_xt_calls = []

        def spy_xt(pdf_self):
            if id(pdf_self) not in main_pdf_ids:
                walk_xt_calls.append(id(pdf_self))
            return real_xt(pdf_self)

        monkeypatch.setattr(pikepdf.Pdf, "get_xref_table", spy_xt)
        t0 = time.process_time()
        found = pdfacts.paths(d, 0)
        cpu = time.process_time() - t0

    assert isinstance(found, tuple) and len(found) == 101, (
        len(found) if isinstance(found, tuple) else found
    )
    for p in found:
        for s in p.subpaths:
            assert s.written_as is R, s.written_as
    assert len(walk_xt_calls) == 1, (
        f"xref table fetched {len(walk_xt_calls)} times on one clean view (cpu={cpu:.3f}s)"
    )


def test_r4_4_5_second_interrupt_during_cleanup_still_restores_clean_state():
    # First interrupt during view opening, second interrupt inside the
    # except-BaseException cleanup block: state must still end clean and
    # sources closed after close().
    import inspect as _inspect

    q = qpdf_backend.QpdfDocument
    fn = getattr(q._fresh_written_view, "__wrapped__", q._fresh_written_view)
    code = fn.__code__
    src_lines, start_ln = _inspect.getsourcelines(fn)
    exc_ln = next(
        start_ln + i
        for i, s in enumerate(src_lines)
        if s.lstrip().startswith("except BaseException:")
    )
    clean_lines = [
        start_ln + i
        for i in range(exc_ln - start_ln + 1, len(src_lines))
        if any(e[2] == start_ln + i for e in code.co_lines() if e[2] is not None)
    ]
    trigger_ln = next(
        start_ln + i for i, s in enumerate(src_lines) if s.lstrip().startswith("view = _opened(")
    )
    assert clean_lines

    failures = []
    hit_count = 0
    for second_ln in clean_lines:
        d = pdfacts.open(page_file(_R4_R, extra={5: stream(_R4_R, b"/Length 12")}))
        seen_sources = []
        hits = []

        def two_stage(
            fr, event, arg, _t=trigger_ln, _s=second_ln, _c=code, _h=hits, _ss=seen_sources
        ):
            if event == "line" and fr.f_code is _c:
                if not _h and fr.f_lineno == _t:
                    _h.append(_t)
                    src = fr.f_locals.get("sources")
                    if isinstance(src, list):
                        _ss.extend(list(src))
                    raise KeyboardInterrupt
                if len(_h) == 1 and fr.f_lineno == _s:
                    _h.append(_s)
                    src = fr.f_locals.get("sources")
                    if isinstance(src, list):
                        _ss.extend(list(src))
                    raise KeyboardInterrupt
            return two_stage

        sys.settrace(two_stage)
        try:
            pdfacts.paths(d, 0)
        except KeyboardInterrupt:
            pass
        finally:
            sys.settrace(None)
        fired_n = len(hits)
        after = [pdfacts.paths(d, 0)[0].subpaths[0].written_as for _ in range(2)]
        session_left = d._qpdf._written_session
        scope_left = d._qpdf._written_scope
        d.close()
        unclosed = [x.closed for x in seen_sources if not x.closed]
        d.close()
        if fired_n:
            hit_count += 1
            if (
                session_left != 0
                or scope_left is not None
                or unclosed
                or any(not isinstance(w, Unknown) for w in after)
            ):
                failures.append(
                    (second_ln, fired_n, session_left, scope_left is not None, len(unclosed))
                )
    assert hit_count >= 2, f"second interrupt never fired on cleanup lines: {hit_count}"
    assert not failures, f"double interrupt cleanup failures: {failures[:10]}"


def test_r4_page_contents_array_synthetic_stream_not_checked_against_file_xref():
    # `/Contents` is an array (here indirect array 8, and also direct array):
    # the walk joins decoded parts into a synthetic stream in a scratch Pdf,
    # which has its own indirect objgen (e.g. (3,0)). That synthetic stream
    # must never be looked up as object (3,0) of the real file (which here is
    # an ObjStm stream with /Filter /FlateDecode).
    part_a = b"0 0 5 5 re "
    part_b = b"f"
    for contents_ref in (b"[5 0 R 6 0 R]", b"8 0 R"):
        objs = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Resources << >> /Contents "
            + contents_ref
            + b" >>",
            5: stream(part_a),
            6: stream(part_b),
            8: b"[5 0 R 6 0 R]",
        }
        data = build(objs, 1)
        found = _paths(data)
        assert isinstance(found, tuple) and len(found) == 1, (contents_ref, found)
        assert written_as_of(found) == [(R,)], (contents_ref, found[0].subpaths[0].written_as)


# --- Round 5 (task 139 + Lead refuse-over-verify rules (1)-(6)) ----------------


def _r5_written_unknown(data: bytes) -> list:
    out = [w for tup in written(data) for w in tup]
    assert out, f"no subpaths read from construction: {data!r}"
    return out


@pytest.mark.parametrize(
    ("content", "resources", "extra"),
    [
        (
            b"/X\x80 Do",
            b"/XObject << /X 6 0 R /X#80 7 0 R >>",
            {6: stream(_R4_S, _R4_F), 7: stream(_R4_R, _R4_F)},
        ),
        (
            b"/X\xff Do",
            b"/XObject << /X 6 0 R /X#ff 7 0 R >>",
            {6: stream(_R4_S, _R4_F), 7: stream(_R4_R, _R4_F)},
        ),
        # Escaped in the Do operand too: QPDF and PDFium see different names for
        # literal bytes; under rule (1) both forms are refused outright.
        (b"/X#80 Do", b"/XObject << /X#80 6 0 R >>", {6: stream(_R4_S, _R4_F)}),
        (b"/X#ff Do", b"/XObject << /X#ff 6 0 R >>", {6: stream(_R4_S, _R4_F)}),
        (b"/X Do", b"/XObject << /X 6 0 R /Y#20 7 0 R >>", {6: stream(_R4_R, _R4_F)}),
        (b"/X#7F Do", b"/XObject << /X#7F 6 0 R >>", {6: stream(_R4_S, _R4_F)}),
        # Escaped byte outside 0x21..0x7E only in a resource name never drawn as
        # the Do name itself (key beside a clean key).
        (b"/X Do", b"/XObject << /X 6 0 R /Y#80 7 0 R >>", {6: stream(_R4_R, _R4_F)}),
    ],
    ids=[
        "literal-80-do",
        "literal-ff-do",
        "escaped-80-do",
        "escaped-ff-do",
        "escaped-20-resource-key",
        "escaped-7f-do",
        "escaped-80-resource-key",
    ],
)
def test_r5_1_names_outside_0x21_0x7e_literal_or_escaped_refused(content, resources, extra):
    ws = _r5_written_unknown(page_file(content, resources, extra))
    assert all(isinstance(w, Unknown) and w.reason is UnknownReason.UNREADABLE for w in ws), ws


def test_r5_1_printable_boundary_0x21_name_control_known():
    # 0x21 ('!') is the lowest allowed byte and neither delimiter nor whitespace.
    ws = [
        w
        for tup in written(
            page_file(b"/X#21 Do", b"/XObject << /X#21 6 0 R >>", {6: stream(_R4_S, _R4_F)})
        )
        for w in tup
    ]
    assert ws and all(w is S for w in ws), ws


@pytest.mark.parametrize("gen", [b"1", b"0"], ids=["gen-1", "gen-0-even-right"])
def test_r5_2_indirect_decode_parms_wrong_gen_inside_refused(gen):
    from test_tokens_read_otherwise import ref_detail

    r, s = _R4_R, _R4_S
    a = b"%\n" + s + b"\n%"
    n = len(a)
    delta = bytes((c - d) % 256 for c, d in zip(a, b"\0" + a, strict=False))
    raw = delta + (b"%\n" + r + b"\n%").ljust(n)
    data = page_file(
        r,
        extra={
            5: stream(zlib.compress(raw), b"/Filter /FlateDecode /DecodeParms 9 0 R"),
            9: b"<< /Columns %d /Predictor 10 " % n + gen + b" R >>",
            10: b"2",
        },
    )
    if gen == b"1":
        assert _paths(data) == Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(9, 0, 10, 1, 0))
        return
    ws = _r5_written_unknown(data)
    assert all(isinstance(w, Unknown) and w.reason is UnknownReason.UNREADABLE for w in ws), ws


@pytest.mark.parametrize(
    "decode_extra",
    [
        b"<< /Predictor 1 /Extra [1 << /Ref 10 0 R >>] >>",
        b"[9 0 R]",
        b"<< /Predictor (1) >>",
        b"<< /Predictor true >>",
        b"null",
        b"<< /Predictor 10 0 R >>",
    ],
    ids=[
        "deep-nested-ref-right-gen",
        "ref-in-array",
        "string-value",
        "bool-value",
        "null",
        "predictor-indirect-num",
    ],
)
def test_r5_2_decode_parms_any_ref_any_depth_or_nondirect_value_refused(decode_extra):
    data = page_file(
        _R4_R,
        extra={
            5: stream(zlib.compress(_R4_R), b"/Filter /FlateDecode /DecodeParms " + decode_extra),
            9: b"<< /Predictor 1 >>",
            10: b"2",
        },
    )
    if decode_extra in (b"<< /Predictor (1) >>", b"<< /Predictor true >>"):
        # A string or boolean Predictor prevents decoding the stream for
        # the path operand check (#276).
        assert _paths(data) == Unknown(
            UnknownReason.UNREADABLE, "QPDF cannot read the content to check path operands"
        )
        return
    ws = _r5_written_unknown(data)
    assert all(isinstance(w, Unknown) and w.reason is UnknownReason.UNREADABLE for w in ws), ws


@pytest.mark.parametrize(
    "filter_and_parms",
    [
        b"/Filter /FlateDecode /DecodeParms << /Predictor 1 >>",
        b"/Filter [/FlateDecode] /DecodeParms [<< /Predictor 1 >>]",
        b"/Filter /FlateDecode",
    ],
    ids=["inline-predictor-dict", "direct-arrays", "filter-only"],
)
def test_r5_2_3_direct_decode_parms_known_controls(filter_and_parms):
    # Construction draws `r` (one `re` rectangle) after Flate decoding with Predictor 1.
    data = page_file(
        _R4_R,
        extra={5: stream(zlib.compress(_R4_R), filter_and_parms)},
    )
    assert written(data) == [(R,)]


def test_r5_3_check_written_value_accepts_str_keys_without_typeerror():
    assert (
        qpdf_backend._check_written_value({b"/Predictor": 1}, pikepdf.Dictionary(Predictor=1), None)
        is None
    )
    with pytest.raises(qpdf_backend._CannotCount):
        qpdf_backend._check_written_value({b"/Predictor": (10, 0)}, pikepdf.Dictionary(), None)


def test_r5_3_check_written_value_refuses_non_direct_value_without_broad_catch():
    # A non-direct value is refused by _CannotCount, never by a TypeError swallowed
    # from somewhere else; a valid inline predictor dict returns cleanly.
    with pytest.raises(qpdf_backend._CannotCount):
        qpdf_backend._check_written_value(
            {b"/Predictor": None}, pikepdf.Dictionary(Predictor=None), None
        )
    assert (
        qpdf_backend._check_written_value({b"/Colors": 3}, pikepdf.Dictionary(Colors=3), None)
        is None
    )


@pytest.mark.parametrize(
    "exc", [MemoryError, AssertionError, RuntimeError, TypeError, KeyboardInterrupt]
)
def test_r5_4_close_each_propagates_memory_and_programming_errors(exc):
    with pdfacts.open(page_file(_R4_R)) as d:
        pdfacts.paths(d, 0)
        with patch.object(qpdf_backend, "close_each", side_effect=exc("boom")):
            with pytest.raises(exc):
                pdfacts.paths(d, 0)
        # With the fault removed, closing the document finishes cleanly.
        d.close()
        d.close()


@pytest.mark.parametrize(
    "exc",
    [
        pikepdf.PdfError("oops"),
        qpdf_backend.EngineFailure(qpdf_backend.FailureKind.OTHER, "close failed"),
    ],
    ids=["pdf-error", "engine-failure"],
)
def test_r5_5_failed_retirement_keeps_pending_and_blocks_new_views_until_retry(exc, monkeypatch):
    fresh_calls = []
    orig_fresh = qpdf_backend.QpdfDocument._fresh_written_view
    orig_close_each = qpdf_backend.close_each

    def counting_fresh(self):
        fresh_calls.append(1)
        return orig_fresh(self)

    doc_box = []

    def close_only_walk_retired(*closables):
        # Main's colour pairing and path scan also close views with close_each:
        # fail only the walk-retirement close so walk retirement is tested in
        # isolation on the merged graphics reader.
        if doc_box:
            q = doc_box[0]._qpdf
            walk_ids = {id(c) for c in q._written_retired}
            if walk_ids and any(id(c) in walk_ids for c in closables):
                raise exc
        return orig_close_each(*closables)

    monkeypatch.setattr(qpdf_backend.QpdfDocument, "_fresh_written_view", counting_fresh)
    with pdfacts.open(page_file(_R4_R)) as d:
        doc_box.append(d)
        first = pdfacts.paths(d, 0)
        assert all(s.written_as is R for p in first for s in p.subpaths)
        fresh_calls.clear()
        lens = []
        with patch.object(qpdf_backend, "close_each", side_effect=close_only_walk_retired):
            for _ in range(5):
                out = pdfacts.paths(d, 0)
                lens.append(len(d._qpdf._written_retired))
                assert isinstance(out, tuple) and out
                ws = [s.written_as for p in out for s in p.subpaths]
                assert ws and all(
                    isinstance(w, Unknown) and w.reason is UnknownReason.UNREADABLE for w in ws
                ), ws
            assert len(set(lens)) == 1, f"pending set grew across failed calls: {lens}"
            assert not fresh_calls, f"opened {len(fresh_calls)} new views after failed retirement"
        after = pdfacts.paths(d, 0)
        assert all(s.written_as is R for p in after for s in p.subpaths)
        assert d._qpdf._written_retired == []


def test_r5_5_failed_retirement_retry_at_close_closes_all(monkeypatch):
    captured_inputs = []
    with pdfacts.open(page_file(_R4_R)) as d:
        pdfacts.paths(d, 0)
        q = d._qpdf
        with patch.object(qpdf_backend, "close_each", side_effect=pikepdf.PdfError("oops")):
            pdfacts.paths(d, 0)
            assert q._written_retired
            captured_inputs.extend([c for c in q._written_retired if hasattr(c, "closed")])
        # Retry at close(), with close_each working again: nothing stays open.
        d.close()
        d.close()
        assert q._written_retired == []
        assert all(x.closed for x in captured_inputs)


def test_r5_6_opened_line_sweep_leaves_no_input_unclosed_after_close():
    import io as _io

    from synthetic.encryption import encrypt

    code = qpdf_backend._opened.__code__
    plain = page_file(_R4_R)
    encrypted = encrypt(plain, user="pw", owner="pw")
    lines = sorted({e[2] for e in code.co_lines() if e[2] is not None})
    assert len(lines) >= 15, f"_opened has too few traced lines: {len(lines)}"

    failures = []
    hit_count = 0
    for data, pw in ((plain, None), (encrypted, "pw")):
        for target in lines:
            seen_inputs = []
            fired = []

            def trace(fr, event, arg, _c=code, _n=target, _f=fired, _s=seen_inputs):
                if not _f and event == "line" and fr.f_code is _c and fr.f_lineno == _n:
                    _f.append(1)
                    for v in list(fr.f_locals.values()):
                        if isinstance(v, _io.BytesIO):
                            _s.append(v)
                        elif isinstance(v, list):
                            _s.extend(x for x in v if isinstance(x, _io.BytesIO))
                    sys.settrace(None)
                    raise KeyboardInterrupt
                return trace

            d = pdfacts.open(data, password=pw)
            try:
                sys.settrace(trace)
                try:
                    pdfacts.paths(d, 0)
                except KeyboardInterrupt:
                    pass
                finally:
                    sys.settrace(None)
                d.close()
                d.close()
                unclosed = {id(x): x for x in seen_inputs if not x.closed}
                if unclosed:
                    failures.append((data is encrypted, target, len(unclosed)))
            finally:
                sys.settrace(None)
                d.close()
            if fired:
                hit_count += 1

    assert hit_count >= 15, f"only {hit_count} lines of _opened were hit by sweep"
    assert not failures, f"unclosed inputs after close() on _opened lines: {failures[:10]}"


# --- Round 6 (review task 156: ObjStm container filter, _opened close priority) ---


def _r6_tiff_objstm_file(pv: bytes) -> bytes:
    """Reviewer task 156 repro 1 construction verbatim (TIFF body in ObjStm 7)."""
    from synthetic.builder import build_with_object_stream

    f = b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
            b" /Resources 6 0 R /Contents 5 0 R >>"
        ),
        5: stream(b"/X Do"),
        10: b"2",
        11: stream(b"0 0 m 7 0 l 7 9 l 0 9 l h f", f),
        12: stream(b"0 0 5 5 re f", f),
    }
    a = b"6 0 %\n << /XObject << /X 11 0 R >> >> %"
    raw = bytes((c - d) % 256 for c, d in zip(a, b"\0" * 5 + a, strict=False))
    raw += b"\n<< /XObject << /X 12 0 R >> >> "
    raw = raw.ljust((len(raw) + 4) // 5 * 5)
    obj = stream(
        zlib.compress(raw),
        b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode "
        b"/DecodeParms << /Columns %d /Colors 5 /Predictor " % (len(raw) // 5) + pv + b" >>",
    )
    data = build_with_object_stream(objs, [(6, b" " * 300)], {6: 0}, 1)
    i = data.index(b"7 0 obj\n") + len(b"7 0 obj\n")
    j = data.index(b"\nendobj", i)
    return data[:i] + obj.ljust(j - i) + data[j:]


@pytest.mark.parametrize("pv", [b"10 1 R", b"10 0 R"], ids=["gen-1-mismatch", "gen-0-indirect-ref"])
def test_r6_1_objstm_container_indirect_predictor_refuses_walk(pv):
    from test_tokens_read_otherwise import ref_detail

    data = _r6_tiff_objstm_file(pv)
    with pdfacts.open(data) as d:
        if pv == b"10 1 R":
            # Rule A (#220) refuses 10 1 R document-wide before paths() returns a tuple.
            p = pdfacts.paths(d, 0)
            assert p == Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(7, 0, 10, 1, 0))
            return
        x = pdfacts.paths(d, 0)[0].subpaths[0]
        # PDFium draws form 11's segment to (7, 0) from construction.
        assert x.segments[1].end.x == pytest.approx(7.0)
        assert isinstance(x.written_as, Unknown), f"expected Unknown, got known {x.written_as}"
        assert x.written_as.reason is UnknownReason.UNREADABLE, x.written_as


@pytest.mark.parametrize(
    "parms",
    [
        b"<< /Predictor 1 >>",
        b"",
    ],
    ids=["direct-predictor-1", "no-decode-parms"],
)
def test_r6_1_objstm_container_direct_filter_controls_known(parms):
    # Direct /DecodeParms << /Predictor 1 >> (names/numbers/dict, no refs) with plain
    # Flate body holding object 6 = << /XObject << /X 11 0 R >> >> -> form 11 (segments).
    import zlib as _zlib

    obj_body = b"<< /XObject << /X 11 0 R >> >>"
    head = b"6 0 "
    assert len(head) == 4  # /First 4
    extra = b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode"
    if parms:
        extra += b" /DecodeParms " + parms
    stm_bytes = stream(_zlib.compress(head + obj_body), extra)
    f = b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
            b" /Resources 6 0 R /Contents 5 0 R >>"
        ),
        5: stream(b"/X Do"),
        11: stream(b"0 0 m 7 0 l 7 9 l 0 9 l h f", f),
        12: stream(b"0 0 5 5 re f", f),
    }
    data = _build_clean_objstm_container_file(objs, stm_bytes)
    with pdfacts.open(data) as d:
        x = pdfacts.paths(d, 0)[0].subpaths[0]
        assert x.segments[1].end.x == pytest.approx(7.0)
        assert x.written_as is S, x.written_as


def _build_clean_objstm_container_file(uncompressed_objs, objstm_stream_obj: bytes) -> bytes:
    """Byte-level file with object 6 at slot 0 of object stream 7 (from construction)."""
    import struct as _struct

    header = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
    out = bytearray(header)
    where = {}
    for num in sorted(uncompressed_objs):
        where[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, uncompressed_objs[num])
    where[7] = len(out)
    # object 6 in ObjStm slot 0 (objstm_stream_obj built for body '6 0 ' + object 6)
    out += b"7 0 obj\n" + objstm_stream_obj + b"\nendobj\n"
    at = len(out)
    where[8] = at
    size = 13
    rows = []
    for num in range(size):
        if num in where:
            rows.append(_struct.pack(">BIH", 1, where[num], 0))
        elif num == 6:
            rows.append(_struct.pack(">BIH", 2, 7, 0))
        else:
            rows.append(_struct.pack(">BIH", 0, 0, 65535 if num == 0 else 0))
    table = b"".join(rows)
    out += b"8 0 obj\n<< /Type /XRef /Size %d /W [1 4 2] /Root 1 0 R /Length %d >>\nstream\n" % (
        size,
        len(table),
    )
    out += table + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % at
    return bytes(out)


@pytest.mark.parametrize(
    "exc", [KeyboardInterrupt, MemoryError, AssertionError], ids=["ctrl-c", "memory", "assertion"]
)
def test_r6_2_opened_cleanup_propagates_interrupts_memory_and_programming_errors(exc):
    """_opened called directly: close_each raising exc during cleanup must not be swallowed."""
    real = qpdf_backend._Input.close
    seen = []

    def once(self):
        if not seen:
            seen.append(self)
            raise exc("boom")
        real(self)

    srcs = []
    from unittest.mock import patch as _patch

    with _patch.object(qpdf_backend._Input, "close", once):
        with pytest.raises(exc):
            qpdf_backend._opened(
                b"x" * 1024 + page_file(b"0 0 5 5 re f"),
                None,
                srcs,
                attempt_recovery=False,
                inherit_page_attributes=False,
            )
    assert len(seen) == 1
    assert all(s.closed for s in srcs), "input left open after close_each retried"


@pytest.mark.parametrize("exc", [KeyboardInterrupt, MemoryError], ids=["ctrl-c", "memory"])
def test_r6_2_pdfacts_open_failure_cleanup_interrupts_win_over_document(exc):
    # Reviewer repro verbatim for KeyboardInterrupt, plus MemoryError per closing.py priority.
    real = qpdf_backend._Input.close
    seen = []

    def once(self):
        if not seen:
            seen.append(self)
            raise exc("boom")
        real(self)

    holder = []
    from unittest.mock import patch as _patch

    try:
        with _patch.object(qpdf_backend._Input, "close", once):
            with pytest.raises(exc):
                holder.append(pdfacts.open(b"x" * 1024 + page_file(b"0 0 5 5 re f")))
    finally:
        for d in holder:
            d.close()
    assert len(seen) == 1


def test_r6_2_expected_engine_close_failure_in_open_cleanup_still_suppressed():
    real = qpdf_backend._Input.close
    seen = []

    def once(self):
        if not seen:
            seen.append(self)
            raise pikepdf.PdfError("expected engine close failure")
        real(self)

    from unittest.mock import patch as _patch

    with _patch.object(qpdf_backend._Input, "close", once):
        with pdfacts.open(b"x" * 1024 + page_file(b"0 0 5 5 re f")) as d:
            assert len(seen) == 1
            assert isinstance(d.trailer_size, Unknown)  # original QPDF failure reported as before
            assert d.pages[0].geometry.visible_box is not None


@pytest.mark.parametrize("exc", [KeyboardInterrupt, MemoryError], ids=["ctrl-c", "memory"])
def test_r6_2_paths_optional_open_cleanup_interrupts_win_over_unreadable(exc):
    """Optional open in paths(): open failure + close error -> exc propagates."""
    from unittest.mock import patch as _patch

    data = page_file(b"0 0 5 5 re f")
    with pdfacts.open(data) as d:
        real_close = qpdf_backend._Input.close
        seen = []

        def once(self):
            if not seen:
                seen.append(self)
                raise exc("close interrupt during optional open cleanup")
            real_close(self)

        with (
            _patch.object(qpdf_backend._Input, "close", once),
            _patch.object(
                qpdf_backend.pikepdf, "open", side_effect=pikepdf.PdfError("walk open failed")
            ),
        ):
            with pytest.raises(exc):
                pdfacts.paths(d, 0)
        # After patch removed, document closes cleanly:
        d.close()
        assert seen, "close_each never called _Input.close during failed optional open cleanup"


# --- Round 7 (review task 175: Filter/DecodeParms shape, all ObjStm containers) ---


def _r7_delta(a: bytes, k: int) -> bytes:
    return bytes((c - d) % 256 for c, d in zip(a, b"\0" * k + a, strict=False))


def _r7_filter_pair_file(h: bytes) -> bytes:
    # Reviewer task 175 filter construction verbatim: `a` is the 7-wide
    # segmented path, `r` the 5-wide `re`; TIFF predictor 2 decodes to `r`
    # when PDFium and QPDF disagree on parameter array shape.
    s = b"0 0 m 7 0 l 7 9 l 0 9 l h f"
    r = b"0 0 5 5 re f"
    a = b"%\n" + s + b"\n%"
    raw = _r7_delta(a, 1) + (b"%\n" + r + b"\n%").ljust(len(a))
    return page_file(
        r,
        extra={
            5: stream(
                zlib.compress(raw),
                b"/Filter " + h + b" /DecodeParms [<< /Columns %d /Predictor 2 >>]" % len(a),
            )
        },
    )


def test_r7_filter_name_with_decode_parms_array_is_unreadable_not_wrong_label():
    data = _r7_filter_pair_file(b"/FlateDecode")
    with pdfacts.open(data) as d:
        p = pdfacts.paths(d, 0)
        assert isinstance(p, tuple) and len(p) == 1
        sub = p[0].subpaths[0]
        # Construction: the mismatched pair makes PDFium decode `r` (`0 0 5 5 re f`).
        assert sub.segments[1].end.x == pytest.approx(5.0)
        assert isinstance(sub.written_as, Unknown)
        assert sub.written_as.reason is UnknownReason.UNREADABLE
        assert d.warnings == ()


def test_r7_filter_array_with_decode_parms_array_known_control():
    data = _r7_filter_pair_file(b"[/FlateDecode]")
    with pdfacts.open(data) as d:
        p = pdfacts.paths(d, 0)
        assert isinstance(p, tuple) and len(p) == 1
        sub = p[0].subpaths[0]
        # Construction: the matching array/array pair decodes `s` (7-wide, segments).
        assert sub.segments[1].end.x == pytest.approx(7.0)
        assert sub.written_as is S
        assert d.warnings == ()


@pytest.mark.parametrize(
    ("filter_and_parms", "known"),
    [
        (b"/Filter [/FlateDecode] /DecodeParms << /Predictor 1 >>", False),
        (
            b"/Filter [/FlateDecode] /DecodeParms [<< /Predictor 1 >> << /Predictor 1 >>]",
            False,
        ),
        (b"/Filter [/FlateDecode]", True),
        (b"/Filter /FlateDecode /DecodeParms << /Predictor 1 >>", True),
    ],
    ids=[
        "array-filter-with-dict-parms",
        "mismatched-array-lengths",
        "array-filter-without-parms",
        "name-filter-with-matching-dict-control",
    ],
)
def test_r7_filter_decode_parms_shape_rules(filter_and_parms, known):
    data = page_file(
        b"0 0 5 5 re f",
        extra={5: stream(zlib.compress(b"0 0 5 5 re f"), filter_and_parms)},
    )
    with pdfacts.open(data) as d:
        p = pdfacts.paths(d, 0)
        if filter_and_parms.startswith(b"/Filter [/FlateDecode] /DecodeParms ["):
            # As on main alone (#276): operand scan fails to decode the stream,
            # whole paths() is Unknown(unreadable).
            assert p == Unknown(
                UnknownReason.UNREADABLE, "QPDF cannot read the content to check path operands"
            )
            return
        assert isinstance(p, tuple) and p and p[0].subpaths
        if known:
            assert p[0].subpaths[0].written_as is R
        else:
            assert isinstance(p[0].subpaths[0].written_as, Unknown)
            assert p[0].subpaths[0].written_as.reason is UnknownReason.UNREADABLE


def _r7_row(prefix: bytes, v: bytes, w: bytes) -> bytes:
    return (_r7_delta(prefix + b"%\n /" + v + b" %", 10) + b"\n/" + w + b" ").ljust(40)


def _r7_objstm_dependency_data(case: int, gen: int) -> bytes:
    from synthetic.builder import build_with_object_stream

    s = b"0 0 m 7 0 l 7 9 l 0 9 l h f"
    r = b"0 0 5 5 re f"
    f = b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"
    o = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        10: b"2",
        11: stream(s, f),
        12: stream(r, f),
    }
    if case == 0:
        page = b"/Contents 6 0 R"
        x, y = b"[11 0 R]", b"[12 0 R]"
    elif case == 1:
        page = b"/Annots [5 0 R]"
        o[5] = b"<< /Type /Annot /Subtype /Square /Rect [0 0 50 50] /F 4 /AP 6 0 R >>"
        for i in [11, 12]:
            o[i + 2] = stream(b"/X Do", f + b" /Resources << /XObject << /X %d 0 R >> >>" % i)
        x, y = b"<< /N 13 0 R >>", b"<< /N 14 0 R >>"
    else:
        page = b"/Resources << /XObject << /X 11 0 R /Y 12 0 R >> >> /Contents 5 0 R"
        o[5] = stream(b"/X Do /Y Do")
        for i, j in [(11, 6), (12, 9)]:
            o[i] = o[i].replace(b"/Form", b"%d 0 R" % j)
    if case < 2:
        page += b" /Resources << >>"
    o[4] = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] " + page + b" >>"
    if case < 2:
        raw = _r7_delta(b"6 0 %\n " + x + b" %", 5) + b"\n" + y + b" "
        raw = raw.ljust((len(raw) + 4) // 5 * 5)
        t = (1, 4, len(raw) // 5, 5)
        slots = [(6, b" " * 300)]
    else:
        raw = _r7_row(b"6 0 9 31 ", b"Form", b"Null") + _r7_row(b" " * 9, b"Null", b"Form")
        t = (2, 9, 4, 10)
        slots = [(6, b" " * 31), (9, b" " * 300)]
    b = build_with_object_stream(o, slots, {k: i for i, (k, _v) in enumerate(slots)}, 1)
    obj = stream(
        zlib.compress(raw),
        b"/Type /ObjStm /N %d /First %d /Filter /FlateDecode "
        b"/DecodeParms << /Columns %d /Colors %d /Predictor 10 %d R >>" % (t + (gen,)),
    )
    # Builder writes uncompressed objects in ascending number order, then
    # object 7 (the ObjStm), then object 8 (the XRef stream). Re-lay out from
    # object 7 on with exact new offsets for 7, 8 and unchanged uncompressed ones.
    i7 = b.index(b"7 0 obj\n")
    i8 = b.index(b"8 0 obj\n", i7)
    body = b[:i7] + b"7 0 obj\n" + obj + b"\nendobj\n"
    where7 = i7
    at_xref = len(body)
    import struct as _st

    where_uncomp = {n: b.index(b"%d 0 obj\n" % n) for n in o}
    xsize = max(max(o), 20) + 1
    comp_map = {num: idx for idx, (num, _b) in enumerate(slots)}
    rows = []
    for n in range(xsize):
        if n in where_uncomp:
            rows.append(_st.pack(">BIH", 1, where_uncomp[n], 0))
        elif n == 7:
            rows.append(_st.pack(">BIH", 1, where7, 0))
        elif n == 8:
            rows.append(_st.pack(">BIH", 1, at_xref, 0))
        elif n in comp_map:
            rows.append(_st.pack(">BIH", 2, 7, comp_map[n]))
        else:
            rows.append(_st.pack(">BIH", 0, 0, 65535 if n == 0 else 0))
    table = b"".join(rows)
    xobj = (
        b"8 0 obj\n<< /Type /XRef /Size %d /W [1 4 2] /Root 1 0 R /Length %d >>\nstream\n"
        % (xsize, len(table))
        + table
        + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % at_xref
    )
    _ = i8
    return bytes(body) + xobj


@pytest.mark.parametrize("case", [0, 1, 2], ids=["contents-array", "ap-dict", "subtype"])
@pytest.mark.parametrize("gen", [1, 0], ids=["gen-1", "gen-0"])
def test_r7_objstm_container_refusal_reaches_all_dependencies(case, gen):
    from test_tokens_read_otherwise import ref_detail

    data = _r7_objstm_dependency_data(case, gen)
    with pdfacts.open(data) as d:
        p = pdfacts.paths(d, 0)
        if gen == 1:
            # Rule A (#220) refuses 10 1 R document-wide before paths() returns a tuple.
            assert p == Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(7, 0, 10, 1, 0))
            return
        assert isinstance(p, tuple) and p
        subs = [s for pa in p for s in pa.subpaths]
        assert subs
        assert subs[0].segments[1].end.x == pytest.approx(7.0)
        assert all(
            isinstance(s.written_as, Unknown) and s.written_as.reason is UnknownReason.UNREADABLE
            for s in subs
        ), [s.written_as for s in subs]


def _r7_standalone_bad_objstm_file() -> bytes:
    """File whose page content is a plain uncompressed stream, plus an
    unreferenced compressed object 20 in ObjStm 7 whose /Filter is a name and
    /DecodeParms an array (shape mismatch on the container)."""
    import struct as _struct

    stm_data = zlib.compress(b"20 0 2")
    stm_obj = stream(
        stm_data,
        b"/Type /ObjStm /N 1 /First 5 /Filter /FlateDecode /DecodeParms [<< /Predictor 1 >>]",
    )
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents 5 0 R >>",
        5: stream(b"0 0 5 5 re f"),
        7: stm_obj,
    }
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    where = {}
    for num in sorted(objects):
        where[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, objects[num])
    at_xref = len(out)
    size = 21
    rows = []
    for n in range(size):
        if n in where:
            rows.append(_struct.pack(">BIH", 1, where[n], 0))
        elif n == 20:
            rows.append(_struct.pack(">BIH", 2, 7, 0))
        else:
            rows.append(_struct.pack(">BIH", 0, 0, 65535 if n == 0 else 0))
    table = b"".join(rows)
    out += b"8 0 obj\n<< /Type /XRef /Size %d /W [1 4 2] /Root 1 0 R /Length %d >>\nstream\n" % (
        size,
        len(table),
    )
    out += table + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % at_xref
    return bytes(out)


def test_r7_unused_bad_objstm_container_also_refuses_wholesale():
    # Page 0's own content stream is plain and clean, and object 20 in the bad
    # ObjStm is never referenced by the page: under wholesale refusal the
    # document's written_as is still Unknown(unreadable).
    data = _r7_standalone_bad_objstm_file()
    with pdfacts.open(data) as d:
        p = pdfacts.paths(d, 0)
        assert isinstance(p, tuple) and p
        ws = [s.written_as for pa in p for s in pa.subpaths]
        assert ws and all(
            isinstance(w, Unknown) and w.reason is UnknownReason.UNREADABLE for w in ws
        ), ws


def test_r7_clean_objstm_with_matching_array_filter_and_parms_stays_known():
    # A cleanly decodable object stream whose own /Filter and /DecodeParms are
    # direct and matching in shape (array/array of length 1, Predictor 1).
    obj_body = b"<< /XObject << /X 11 0 R >> >>"
    head = b"6 0 "
    stm_bytes = stream(
        zlib.compress(head + obj_body),
        b"/Type /ObjStm /N 1 /First 4 /Filter [/FlateDecode] /DecodeParms [<< /Predictor 1 >>]",
    )
    f = b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
            b" /Resources 6 0 R /Contents 5 0 R >>"
        ),
        5: stream(b"/X Do"),
        11: stream(b"0 0 m 7 0 l 7 9 l 0 9 l h f", f),
    }
    data = _build_clean_objstm_container_file(objs, stm_bytes)
    with pdfacts.open(data) as d:
        x = pdfacts.paths(d, 0)[0].subpaths[0]
        assert x.segments[1].end.x == pytest.approx(7.0)
        assert x.written_as is S


# --- Round 8 (review task 193: header origin byte 0, absence both ways, long numbers) ---


def _r8_reviewer_file(which: int) -> tuple[bytes, float]:
    from synthetic.builder import build_with_object_stream

    s = b"0 0 m 7 0 l 7 9 l 0 9 l h f"
    r = b"0 0 5 5 re f"

    def delta(a: bytes, k: int) -> bytes:
        return bytes((c - d) % 256 for c, d in zip(a, b"\0" * k + a, strict=False))

    a = b"%\n" + s + b"\n%"
    raw = delta(a, 1) + (b"%\n" + r + b"\n%").ljust(len(a))
    long_num = b"0" * 256 + b"2"  # 257-byte numeric token: QPDF 2, PDFium 0

    def content(parms: bytes) -> bytes:
        return page_file(
            r,
            extra={5: stream(zlib.compress(raw), b"/Filter /FlateDecode /DecodeParms " + parms)},
        )

    f = b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]"
    o = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600]"
            b" /Contents 6 0 R /Resources << >> >>"
        ),
        10: b"2",
        11: stream(s, f),
        12: stream(r, f),
    }
    b = build_with_object_stream(o, [(6, b" " * 700)], {6: 0}, 1)
    i = b.index(b"7 0 obj\n") + len(b"7 0 obj\n")
    j = b.index(b"\nendobj", i)

    def container(pred: bytes) -> bytes:
        v = delta(b"6 0 %\n [11 0 R] %", 5) + b"\n[12 0 R] "
        v = v.ljust((len(v) + 4) // 5 * 5)
        obj = stream(
            zlib.compress(v),
            b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode "
            b"/DecodeParms << /Columns %d /Colors 5 /Predictor " % (len(v) // 5) + pred + b" >>",
        )
        return b[:i] + obj.ljust(j - i) + b[j:]

    x = content(b"[<< /Columns %d /Predictor 2 >>]" % len(a))
    if which == 0:
        data = (
            x.split(b"\nxref\n")[0]
            .replace(b"%PDF-", b"%DEF-")
            .replace(b"/Filter", b"/Fxxxxx")
            .replace(b"/DecodeParms", b"/XecodeParms")
            + b"\n"
            + x
        )
        drawn_x1 = 5.0  # construction r: 0 0 5 5 re f
    elif which == 1:
        data = b[:i].replace(b"%PDF-", b"%DEF-") + b"<< >>\n" + container(b"10 1 R")
        drawn_x1 = 7.0  # construction s: 0 0 m 7 0 l ... (7-wide segments)
    elif which == 2:
        data = content(b"<< /Columns %d /Predictor " % len(a) + long_num + b" >>")
        drawn_x1 = 5.0
    else:
        data = container(long_num)
        drawn_x1 = 5.0
    return data, drawn_x1


@pytest.mark.parametrize(
    "which",
    [0, 1, 2, 3],
    ids=["prefix-raw-dict", "prefix-container", "long-num-stream", "long-num-container"],
)
def test_r8_reviewer_four_cases_give_unreadable_never_wrong_label(which):
    data, drawn_x1 = _r8_reviewer_file(which)
    with pdfacts.open(data) as d:
        p = pdfacts.paths(d, 0)
        if which in (1, 2, 3):
            # Rule A (#220) refuses document-wide (wrong-gen ref for case 1,
            # 257-byte run for cases 2 and 3): paths() is that Unknown.
            from test_tokens_read_otherwise import ref_detail

            expected = (
                Unknown(UnknownReason.ENGINES_DISAGREE, ref_detail(7, 0, 10, 1, 0))
                if which == 1
                else _rule_a_257_unknown()
            )
            assert p == expected
            assert d.trailer_size == expected
            assert expected.detail in d.warnings
            return
        assert isinstance(p, tuple) and p and p[0].subpaths
        sub = p[0].subpaths[0]
        assert sub.segments[1].end.x == pytest.approx(drawn_x1)
        assert isinstance(sub.written_as, Unknown), sub.written_as
        assert sub.written_as.reason is UnknownReason.UNREADABLE
        assert d.warnings == ()
        assert all(
            isinstance(s.written_as, Unknown) and s.written_as.reason is UnknownReason.UNREADABLE
            for pa in p
            for s in pa.subpaths
        )


def test_r8_any_nonzero_header_origin_refuses_even_clean_file():
    # A completely clean `re` page with 1 or 36 prefix bytes: byte-0 header rule.
    for pre in (b" ", b"\n%comment\n"):
        with pdfacts.open(pre + page_file(b"0 0 5 5 re f")) as d:
            sub = pdfacts.paths(d, 0)[0].subpaths[0]
            assert sub.segments[1].end.x == pytest.approx(5.0)
            assert isinstance(sub.written_as, Unknown)
            assert sub.written_as.reason is UnknownReason.UNREADABLE


@pytest.mark.parametrize(
    ("num", "known"),
    [
        (b"0" * 9 + b"1", True),  # 10 bytes, value 1 -> valid Predictor 1, known
        (b"0" * 10 + b"1", False),  # 11 bytes, value 1 -> refused by >10 rule
    ],
    ids=["at-10-byte-limit", "over-10-bytes-11"],
)
def test_r8_numeric_token_length_boundary(num, known):
    assert len(num) == (10 if known else 11)
    data = page_file(
        b"0 0 5 5 re f",
        extra={
            5: stream(
                zlib.compress(b"0 0 5 5 re f"),
                b"/Filter /FlateDecode /DecodeParms << /Predictor " + num + b" >>",
            )
        },
    )
    with pdfacts.open(data) as d:
        ws = [s.written_as for p in pdfacts.paths(d, 0) for s in p.subpaths]
        if known:
            assert ws and all(w is R for w in ws), ws
        else:
            assert ws and all(
                isinstance(w, Unknown) and w.reason is UnknownReason.UNREADABLE for w in ws
            ), ws


def test_r8_number_length_check_recurses_arrays_and_dicts():
    q = qpdf_backend
    long_num = q._RawNumber(12)
    short_num = q._RawNumber(10)
    # Unit check on raw values: nested arrays and dicts must both reach numbers.
    checker = getattr(q, "_check_filter_number_lengths", None)
    assert checker is not None
    assert checker({b"/A": [1, {b"/B": short_num}]}, 0) is None
    for nested in (
        [long_num],
        {b"/K": long_num},
        [{b"/A": [short_num, long_num]}],
        {b"/Outer": {b"/Inner": [long_num]}},
    ):
        with pytest.raises(q._CannotCount):
            checker(nested, 0)


def test_r8_key_absence_checked_both_ways_before_get():
    # Unit check through _check_decode_refs helper or raw membership: raw has
    # /Filter while QPDF dict has none (or reverse) refuses without .get.
    # Verified via a stub stream object recording .get calls.
    class FakeStream:
        is_indirect = True
        objgen = (5, 0)

        def __init__(self, keys):
            self._keys = set(keys)
            self.get_calls = []

        def __contains__(self, key):
            return key in self._keys

        def get(self, key):
            self.get_calls.append(key)
            return None

    class FakeRaw:
        def __init__(self, d):
            self.d = d

        def dict_at(self, objgen):
            return self.d

    for raw_d, q_keys in (
        ({b"/Filter": b"/FlateDecode"}, set()),  # in raw, absent in QPDF
        ({}, {"/Filter"}),  # absent in raw, present in QPDF
        (
            {b"/DecodeParms": {b"/Predictor": 1}},
            {"/DecodeParms"} - {"/DecodeParms"},
        ),  # raw has /DecodeParms, QPDF none
        ({}, {"/DecodeParms"}),  # QPDF has /DecodeParms, raw none
    ):
        fs = FakeStream(q_keys)
        with pytest.raises(qpdf_backend._CannotCount):
            qpdf_backend._check_decode_refs(fs, FakeRaw(raw_d))
        assert fs.get_calls == [], f".get called before absence check: {fs.get_calls}"


# --- Round 9 (review task 197: valid header, ObjStm header pairs, /Contents arrays) ---


def _r9_page(c: bytes) -> bytes:
    return (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents "
        + c
        + b" /Resources << >> >>"
    )


@pytest.mark.parametrize("case", ["control-re", "control-segments", "false-header"])
def test_r9_header_group(case):
    s = b"0 0 m 7 0 l 7 9 l 0 9 l h f"
    r = b"0 0 5 5 re f".ljust(len(s))
    x, y = page_file(r), page_file(s)
    if case == "control-re":
        data, drawn_x, expected_label = x, 5.0, R
    elif case == "control-segments":
        data, drawn_x, expected_label = y, 7.0, S
    else:
        data, drawn_x, expected_label = b"%PDF-X.X" + x[8:] + y, 5.0, None
    with pdfacts.open(data) as d:
        sub = pdfacts.paths(d, 0)[0].subpaths[0]
        assert sub.segments[1].end.x == pytest.approx(drawn_x), (case, sub)
        if expected_label is not None:
            assert sub.written_as is expected_label, (case, sub.written_as)
        else:
            assert isinstance(sub.written_as, Unknown), sub.written_as
            assert sub.written_as.reason is UnknownReason.UNREADABLE
        assert d.warnings == ()


def _r9_objstm_slot_file(t: bytes) -> bytes:
    from synthetic.builder import build_with_object_stream

    s = b"0 0 m 7 0 l 7 9 l 0 9 l h f"
    r = b"0 0 5 5 re f".ljust(len(s))
    o = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: _r9_page(b"6 0 R"),
        5: stream(s),
        50: stream(r),
    }
    b = build_with_object_stream(o, [(6, b" " * 700)], {6: 0}, 1)
    i = b.index(b"7 0 obj\n") + len(b"7 0 obj\n")
    j = b.index(b"\nendobj", i)
    h = b"6 " + t + b" "
    v = h + b" " * 10 + b"[5 0 R]".ljust(90) + b"[50 0 R]"
    obj = stream(v, b"/Type /ObjStm /N 1 /First %d" % len(h))
    return b[:i] + obj.ljust(j - i) + b[j:]


@pytest.mark.parametrize(
    "t", [b"10", b"100", b"0" * 254 + b"100"], ids=["off-10", "off-100", "off-257-bytes"]
)
def test_r9_objstm_header_group(t):
    data = _r9_objstm_slot_file(t)
    with pdfacts.open(data) as d:
        if t == b"0" * 254 + b"100":
            p = pdfacts.paths(d, 0)
            expected = _rule_a_257_unknown()
            assert p == expected
            assert d.trailer_size == expected
            assert expected.detail in d.warnings
            return
        drawn_x, expected_label = (7.0, S) if t == b"10" else (5.0, R)
        sub = pdfacts.paths(d, 0)[0].subpaths[0]
        assert sub.segments[1].end.x == pytest.approx(drawn_x)
        assert sub.written_as is expected_label, (t, sub.written_as)
        assert d.warnings == ()


@pytest.mark.parametrize(
    "t", [b"5", b"50", b"0" * 255 + b"50"], ids=["obj-5", "obj-50", "obj-257-bytes"]
)
@pytest.mark.parametrize("placement", ["direct", "indirect"])
def test_r9_contents_array_group(t, placement):
    s = b"0 0 m 7 0 l 7 9 l 0 9 l h f"
    r = b"0 0 5 5 re f".ljust(len(s))
    a = b"[" + t + b" 0 R]"
    if placement == "direct":
        data = page_file(s, extra={4: _r9_page(a), 50: stream(r)})
    else:
        data = page_file(s, extra={4: _r9_page(b"6 0 R"), 6: a, 50: stream(r)})
    with pdfacts.open(data) as d:
        if len(t) > 256:
            p = pdfacts.paths(d, 0)
            expected = _rule_a_257_unknown()
            assert p == expected
            assert d.trailer_size == expected
            assert expected.detail in d.warnings
            return
        drawn_x, expected_label = (7.0, S) if t == b"5" else (5.0, R)
        sub = pdfacts.paths(d, 0)[0].subpaths[0]
        assert sub.segments[1].end.x == pytest.approx(drawn_x)
        assert sub.written_as is expected_label, (t, placement, sub.written_as)
        assert d.warnings == ()


@pytest.mark.parametrize("placement", ["direct", "indirect"])
def test_r9_contents_ref_number_token_13_digits_refused(placement):
    # A reference whose object number token has 13 digits (leading zeros) is
    # read by _rawvalue as a (num, gen) reference, not a _RawNumber: its token
    # byte length must still refuse (11-40 digits, all under QPDF's range).
    t = b"0" * 12 + b"5"  # 13 digits, value 5
    assert len(t) == 13
    s = b"0 0 m 7 0 l 7 9 l 0 9 l h f"
    a = b"[" + t + b" 0 R]"
    if placement == "direct":
        data = page_file(s, extra={4: _r9_page(a)})
    else:
        data = page_file(s, extra={4: _r9_page(b"6 0 R"), 6: a})
    with pdfacts.open(data) as d:
        sub = pdfacts.paths(d, 0)[0].subpaths[0]
        assert isinstance(sub.written_as, Unknown)
        assert sub.written_as.reason is UnknownReason.UNREADABLE


def test_r9_strict_uint_token_reader_rules():
    fn = qpdf_backend._strict_uint
    assert fn(b"  123 ", 0) == (123, 5)
    assert fn(b"0000000001", 0) == (1, 10)  # exactly 10 bytes, leading zeros allowed
    for bad in (
        b"00000000001",  # 11 digits
        b"+12",  # sign not accepted by strict unsigned header/ref reader
        b"12x",  # not on token boundary
        b"",  # no token
    ):
        with pytest.raises(qpdf_backend._CannotCount):
            fn(bad, 0)


# --- Review 200 round 10: page-tree /Kids and catalog /Pages 257-byte refs ---
# Closed by #220's document-wide rule A verdict after merging #220; no separate
# identity scan is added to `written_as`. Expected from construction: a
# 257-byte number-character run (255 leading zeros + two-digit object number).


def _r10_tree_kids_pdf(kids_inner: bytes) -> bytes:
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [" + kids_inner + b"] /Count 1 /MediaBox [0 0 100 100] >>",
        5: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] "
            b"/Contents 6 0 R /Resources << >> >>"
        ),
        50: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] "
            b"/Contents 7 0 R /Resources << >> >>"
        ),
        6: stream(b"0 0 5 5 re f"),
        7: stream(b"0 0 m 7 0 l 7 5 l 0 5 l h f"),
    }
    return build(objs, 1)


def _r10_tree_pages_pdf(pages_ref: bytes) -> bytes:
    objs = {
        1: b"<< /Type /Catalog /Pages " + pages_ref + b" >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 /MediaBox [0 0 100 100] >>",
        20: b"<< /Type /Pages /Kids [40 0 R] /Count 1 /MediaBox [0 0 100 100] >>",
        4: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] "
            b"/Contents 6 0 R /Resources << >> >>"
        ),
        40: (
            b"<< /Type /Page /Parent 20 0 R /MediaBox [0 0 100 100] "
            b"/Contents 7 0 R /Resources << >> >>"
        ),
        6: stream(b"0 0 5 5 re f"),
        7: stream(b"0 0 m 7 0 l 7 5 l 0 5 l h f"),
    }
    return build(objs, 1)


def _rule_a_257_unknown() -> Unknown:
    from test_tokens_read_otherwise import raw_long_detail

    return Unknown(UnknownReason.ENGINES_DISAGREE, raw_long_detail(257))


def _single_written_as(data: bytes):
    with pdfacts.open(data) as doc:
        found = pdfacts.paths(doc, 0)
        warnings = tuple(doc.warnings)
    return found, warnings


def test_169r10_kids_ref_over_256_digits_is_unknown_by_rule_a():
    expected = _rule_a_257_unknown()
    found, warnings = _single_written_as(_r10_tree_kids_pdf(b"0" * 255 + b"50 0 R"))
    assert found == expected
    assert expected.detail in warnings

    # Short controls from construction: Kids [5 0 R] draws re page 5, Kids [50 0 R] m/l page 50.
    f5, _ = _single_written_as(_r10_tree_kids_pdf(b"5 0 R"))
    assert isinstance(f5, tuple) and f5[0].subpaths[0].written_as is SubpathSource.RECTANGLE
    f50, _ = _single_written_as(_r10_tree_kids_pdf(b"50 0 R"))
    assert isinstance(f50, tuple) and f50[0].subpaths[0].written_as is SubpathSource.SEGMENTS


def test_169r10_pages_ref_over_256_digits_is_unknown_by_rule_a():
    expected = _rule_a_257_unknown()
    found, warnings = _single_written_as(_r10_tree_pages_pdf(b"0" * 255 + b"20 0 R"))
    assert found == expected
    assert expected.detail in warnings

    # Short controls: /Pages 2 draws re page 4, /Pages 20 draws m/l page 40.
    f2, _ = _single_written_as(_r10_tree_pages_pdf(b"2 0 R"))
    assert isinstance(f2, tuple) and f2[0].subpaths[0].written_as is SubpathSource.RECTANGLE
    f20, _ = _single_written_as(_r10_tree_pages_pdf(b"20 0 R"))
    assert isinstance(f20, tuple) and f20[0].subpaths[0].written_as is SubpathSource.SEGMENTS
