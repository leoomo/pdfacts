"""`Subpath.written_as`: how each subpath was written, checked against PDFium (#169).

Every file is built from the numbers the content writes; expected values are
the construction's.
"""

from __future__ import annotations

import dataclasses
import pickle
from enum import StrEnum

import pikepdf
import pytest

import pdfacts
from pdfacts import Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.protocols import WalkedPath
from pdfacts.core.geometry import Rect
from pdfacts.graphics.paths import Segment, SegmentKind, ShapeKind, Subpath, SubpathSource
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

    outside = page_file(b"10 10 \x0b20 5 re f", b"", None)
    got = written(outside)
    assert len(got) == 1 and len(got[0]) == 1 and isinstance(got[0][0], Unknown)

    # Where the byte is refused for written_as, PDFium's subpaths and shapes are
    # still given unchanged: identical to a run whose walk also refuses.
    out_paths = _paths(outside)
    assert isinstance(out_paths, tuple) and len(out_paths) == 1
    s = out_paths[0].subpaths[0]
    assert s.written_as.reason is UnknownReason.UNREADABLE
    assert s.rect is not None
    monkeypatch.setattr(qpdf_backend.QpdfDocument, "page_path_walk", lambda self, i, c: None)
    assert _strip(_paths(outside)) == _strip(out_paths)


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
    real = qpdf_backend._paint

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(qpdf_backend, "_paint", spy)
    # Text-only page: PDFium gives no path object.
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    text_only = page_file(b"BT /F1 9 Tf (a) Tj ET ", b"/Font << /F1 6 0 R >>", {6: font})
    assert _paths(text_only) == ()
    assert calls == []


def test_one_paint_walk_on_a_pattern_page_for_colours_and_subpaths(monkeypatch):
    calls = []
    real = qpdf_backend._paint

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(qpdf_backend, "_paint", spy)
    data = _pattern_data(b"/Pattern cs /P scn 10 10 20 5 re f 40 40 m 50 50 l S")
    with pdfacts.open(data) as d:
        p = pdfacts.paths(d, 0)
    assert isinstance(p, tuple) and len(p) == 2
    assert written_as_of(p) == [(R,), (S,)]
    assert calls == [1]


# One QPDF parse per content, inline images that end alike, Pattern space with a base


def _parsed_streams(monkeypatch) -> list[bytes]:
    """The bytes of each stream QPDF's _parse_stream tokenizes, in order."""
    real = pikepdf.Object._parse_stream
    seen: list[bytes] = []

    def spy(owner, parser, *args, **kwargs):
        if hasattr(owner, "read_bytes"):
            seen.append(bytes(owner.read_bytes()))
        return real(owner, parser, *args, **kwargs)

    monkeypatch.setattr(pikepdf.Object, "_parse_stream", spy)
    return seen


def test_page_and_form_each_parsed_once_in_paths(monkeypatch):
    page_content = b"10 10 20 5 re f /F Do /F Do"
    form_content = b"5 5 10 5 re f"
    form = stream(form_content, b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]")
    data = page_file(page_content, b"/XObject << /F 7 0 R >>", {7: form})
    seen = _parsed_streams(monkeypatch)
    with pdfacts.open(data) as d:
        found = pdfacts.paths(d, 0)
    assert isinstance(found, tuple) and len(found) == 3
    assert written_as_of(found) == [(R,), (R,), (R,)]
    assert seen == [page_content, form_content]


def test_pattern_page_and_appearance_parsed_once_each(monkeypatch):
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
    data = page_file(
        page_content,
        b"/Pattern << /P 6 0 R >>",
        extra,
        annots=b"[8 0 R]",
    )
    seen = _parsed_streams(monkeypatch)
    with pdfacts.open(data) as d:
        found = pdfacts.paths(d, 0)
    assert isinstance(found, tuple) and len(found) == 2
    assert sorted(seen) == sorted([page_content, app_content])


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


def test_paths_does_not_run_pattern_in_when_every_content_has_a_path(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("_pattern_in ran beside the walk")

    appearance = stream(b"30 30 5 5 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 40 40]")
    extra = {
        8: b"<< /Type /Annot /Subtype /Square /Rect [100 100 140 140] /AP << /N 9 0 R >> >>",
        9: appearance,
    }
    data = page_file(b"10 10 20 5 re f", extra=extra, annots=b"[8 0 R]")
    monkeypatch.setattr(qpdf_backend, "_pattern_in", forbidden)
    with pdfacts.open(data) as d:
        found = pdfacts.paths(d, 0)
    assert isinstance(found, tuple) and len(found) == 2
    assert written_as_of(found) == [(R,), (R,)]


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


def test_inline_image_page_also_parses_its_content_once(monkeypatch):
    image = PIXEL
    content = b"10 10 20 5 re f " + image + b" 40 40 20 5 re f"
    data = page_file(content)
    seen = _parsed_streams(monkeypatch)
    with pdfacts.open(data) as d:
        found = pdfacts.paths(d, 0)
    assert isinstance(found, tuple) and len(found) == 2
    assert written_as_of(found) == [(R,), (R,)]
    assert len(seen) == 1
