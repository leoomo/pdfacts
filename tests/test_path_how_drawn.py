"""`Path.written_line_width`, `matrix`, `form_depth` and `clip_count` (#207).

Every file is synthetic and built byte by byte with the builder. Expected
values come from the construction parameters and the rules stated in
docs/conventions.md, "Paths and images": the clip rules are implemented by
`expected_clip_counts` below and applied to the same construction `tokens`
that `content_bytes` writes into the content stream.
"""

from __future__ import annotations

import ctypes
import dataclasses
import pickle

import pypdfium2.raw as pdfium_c
import pytest

import pdfacts
from pdfacts import Matrix, Point, Unknown, UnknownReason
from pdfacts.backends import pdfium as pdfium_backend
from pdfacts.graphics.paths import Path, Subpath
from synthetic.builder import build, stream

UNREADABLE = UnknownReason.UNREADABLE
INVALID = UnknownReason.INVALID
NOT_READ = UnknownReason.NOT_READ
IDENTITY = Matrix(1, 0, 0, 1, 0, 0)
# Initial stroke width of the graphics state (ISO 32000-1, 8.4.3.2).
INITIAL_LINE_WIDTH = 1.0
# Text rendering modes that add text to the clipping path (ISO 32000-1, 5.3.2).
CLIP_TR_MODES = (4, 5, 6, 7)
FONT_DICT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
# Name of the rule for a single content stream with no clip.
R_NO_CLIP = "no clip gives 0"


def page_file(
    content: bytes,
    resources: bytes = b"",
    extra: dict[int, bytes] | None = None,
    annots: bytes = b"",
) -> bytes:
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Resources << "
        + resources
        + b" >> /Contents 4 0 R"
    )
    if annots:
        page += b" /Annots " + annots
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: page + b" >>",
        4: stream(content),
    }
    objects.update(extra or {})
    return build(objects, 1)


def read(data: bytes) -> list[Path]:
    with pdfacts.open(data) as d:
        found = pdfacts.paths(d, 0)
    assert isinstance(found, tuple), found
    return list(found)


def without_how(found: list[Path]) -> tuple[Path, ...]:
    """`found` with the four new fields replaced by valid, fixed values."""
    return tuple(
        dataclasses.replace(
            p,
            written_line_width=0.0,
            matrix=IDENTITY,
            form_depth=0,
            clip_count=0,
        )
        for p in found
    )


def own_kwargs(**changes) -> dict:
    values = dict(
        ref=pdfacts.GraphicRef(page_index=0, annotation=None, drawing_index=0),
        subpaths=(
            Subpath(
                (
                    pdfacts.Segment(pdfacts.SegmentKind.MOVE, (Point(0, 0),)),
                    pdfacts.Segment(pdfacts.SegmentKind.LINE, (Point(10, 0),)),
                )
            ),
        ),
        fill=None,
        stroke=True,
        fill_colour=None,
        stroke_colour=pdfacts.DisplayColour(0, 0, 0, 255),
        line_width=1.0,
        dash=None,
        line_cap=pdfacts.LineCap.BUTT,
        line_join=pdfacts.LineJoin.MITER,
        annotation_flags=None,
    )
    values.update(changes)
    return values


# --- The model ----------------------------------------------------------------------


def test_fields_are_last_documented_and_default_to_not_read():
    names = [f.name for f in dataclasses.fields(Path)]
    assert names[-4:] == ["written_line_width", "matrix", "form_depth", "clip_count"]
    for name in names[-4:]:
        assert name in (Path.__doc__ or "")
    p = Path(**own_kwargs())
    for value in (p.written_line_width, p.matrix, p.form_depth, p.clip_count):
        assert isinstance(value, Unknown)
        assert value.reason is NOT_READ
    assert pickle.loads(pickle.dumps(p)) == p


@pytest.mark.parametrize(
    ("field", "bad", "exc"),
    [
        ("written_line_width", "1", TypeError),
        ("written_line_width", -0.5, ValueError),
        ("written_line_width", True, TypeError),
        ("written_line_width", float("nan"), ValueError),
        ("matrix", (1, 0, 0, 1, 0, 0), TypeError),
        ("matrix", 1, TypeError),
        ("form_depth", -1, ValueError),
        ("form_depth", True, TypeError),
        ("form_depth", 1.5, TypeError),
        ("form_depth", None, TypeError),
        ("clip_count", -1, ValueError),
        ("clip_count", True, TypeError),
        ("clip_count", "0", TypeError),
        ("clip_count", None, TypeError),
    ],
)
def test_fields_refuse_values_of_another_kind(field, bad, exc):
    with pytest.raises(exc):
        Path(**own_kwargs(**{field: bad}))


def test_fields_accept_unknown_and_none_where_allowed():
    u = Unknown(UNREADABLE, "why")
    p = Path(**own_kwargs(written_line_width=None, matrix=None, form_depth=u, clip_count=u))
    assert p.written_line_width is None and p.matrix is None
    p2 = Path(**own_kwargs(written_line_width=u, matrix=u, form_depth=0, clip_count=0))
    assert p2.form_depth == 0 and p2.clip_count == 0


def test_an_unstroked_path_refuses_a_numeric_written_width():
    kwargs = own_kwargs(
        stroke=False,
        stroke_colour=None,
        line_width=None,
        dash=None,
        line_cap=None,
        line_join=None,
    )
    assert Path(**own_kwargs(**kwargs, written_line_width=None)).written_line_width is None
    with pytest.raises(ValueError):
        Path(**own_kwargs(**kwargs, written_line_width=2.0))


# --- written_line_width, matrix and form_depth from construction ----------------------


def test_uneven_scaling_keeps_written_width_known_and_line_width_unknown():
    (p,) = read(page_file(b"2 0 0 5 30 40 cm 0.75 w 10 10 20 10 re S"))
    assert p.written_line_width == 0.75
    assert isinstance(p.line_width, Unknown) and p.line_width.reason is UNREADABLE
    assert p.matrix == Matrix(2, 0, 0, 5, 30, 40)
    # Local move point (10, 10) goes to (2*10 + 30, 5*10 + 40) = (50, 90).
    assert p.matrix.apply(Point(10, 10)) == Point(50, 90)
    assert p.subpaths[0].segments[0].points[0] == Point(50, 90)


def test_turned_matrix_is_reported_and_width_kept_before_it():
    (p,) = read(page_file(b"0 2 -2 0 100 0 cm 0.5 w 10 10 20 10 re S"))
    assert p.written_line_width == 0.5
    assert p.line_width == 1.0  # a turn with scale 2 has one width on the page
    assert p.matrix == Matrix(0, 2, -2, 0, 100, 0)
    assert p.matrix.apply(Point(10, 10)) == Point(80, 20)


def test_stroked_path_without_a_w_operator_has_initial_width():
    (p,) = read(page_file(b"0 0 10 10 re S"))
    assert p.written_line_width == INITIAL_LINE_WIDTH
    assert p.matrix == IDENTITY


def test_an_unstroked_path_has_no_written_width_but_has_a_matrix():
    (p,) = read(page_file(b"0 0 10 10 re f"))
    assert p.written_line_width is None and p.line_width is None
    assert p.matrix == IDENTITY
    assert p.form_depth == 0
    assert p.clip_count == expected_clip_counts([("re", 0, 0, 10, 10), ("f",)])[0]


def test_a_negative_written_width_is_unknown_invalid():
    (p,) = read(page_file(b"-2 w 0 0 10 10 re S"))
    assert isinstance(p.written_line_width, Unknown) and p.written_line_width.reason is INVALID
    assert isinstance(p.line_width, Unknown) and p.line_width.reason is INVALID


def test_nested_forms_give_matrix_and_depth_from_construction():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] "
                b"/Resources << /XObject << /A 6 0 R >> >> /Contents 4 0 R >>"
            ),
            4: stream(b"2 0 0 2 100 0 cm /A Do 0 0 3 3 re f"),
            6: stream(
                b"0 0 2 2 re S 1 0 0 1 3 4 cm /B Do",
                b"/Type /XObject /Subtype /Form /BBox [0 0 100 100] "
                b"/Matrix [1 0.5 0 1 10 20] "
                b"/Resources << /XObject << /B 7 0 R >> >>",
            ),
            7: stream(
                b"0.5 0 0 0.5 1 1 cm 0.75 w 2 3 4 2 re S",
                b"/Type /XObject /Subtype /Form /BBox [0 0 100 100] /Matrix [0 1 -1 0 5 6]",
            ),
        },
        1,
    )
    pa, pb, pp = read(data)
    # Path in /A directly (no internal cm before it): /A /Matrix then page cm.
    assert pa.matrix == Matrix(2.0, 1.0, 0.0, 2.0, 120.0, 40.0)
    assert pa.form_depth == 1 and pa.written_line_width == INITIAL_LINE_WIDTH
    # Path in /B: inner cm, /B /Matrix, cm in /A before Do, /A /Matrix, page cm.
    assert pb.matrix == Matrix(0.0, 1.0, -1.0, -0.5, 134.0, 69.0)
    assert pb.form_depth == 2 and pb.written_line_width == 0.75
    assert pb.matrix.apply(Point(2, 3)) == Point(131.0, 69.5)
    assert pb.subpaths[0].segments[0].points[0] == Point(131.0, 69.5)
    assert isinstance(pb.line_width, Unknown) and pb.line_width.reason is UNREADABLE
    # Path directly in page content: the page cm only.
    assert pp.matrix == Matrix(2.0, 0.0, 0.0, 2.0, 100.0, 0.0)
    assert pp.form_depth == 0 and pp.written_line_width is None


def test_appearance_matrix_and_depth_from_construction():
    app = stream(
        b"1 0 0 1 5 0 cm 0 0 2 2 re S /G Do",
        b"/Type /XObject /Subtype /Form /BBox [0 0 40 20] "
        b"/Matrix [2 0 0 2 1 3] /Resources << /XObject << /G 11 0 R >> >>",
    )
    g = stream(
        b"1 0 0 1 2 0 cm 0.5 w 1 1 2 2 re S",
        b"/Type /XObject /Subtype /Form /BBox [0 0 30 30] /Matrix [1 0 0 1 4 0]",
    )
    data = page_file(
        b"",
        extra={
            8: b"<< /Type /Annot /Subtype /Square /Rect [200 300 260 340] /AP << /N 9 0 R >> >>",
            9: app,
            11: g,
        },
        annots=b"[8 0 R]",
    )
    direct, in_form = read(data)
    assert direct.ref.annotation is not None and in_form.ref.annotation is not None
    # /Matrix then /BBox [0 0 40 20] mapped to /Rect [200 300 260 340] is (1.5, 0, 0, 2, 200, 300).
    assert direct.matrix == Matrix(1.5, 0.0, 0.0, 2.0, 207.5, 300.0)
    assert direct.form_depth == 0 and direct.written_line_width == INITIAL_LINE_WIDTH
    assert in_form.matrix == Matrix(1.5, 0.0, 0.0, 2.0, 216.5, 300.0)
    assert in_form.form_depth == 1 and in_form.written_line_width == 0.5
    assert in_form.matrix.apply(Point(1, 1)) == Point(218.0, 302.0)
    assert in_form.subpaths[0].segments[0].points[0] == Point(218.0, 302.0)


# --- Rules for clip_count (stated in docs/conventions.md, "Paths and images") ----------


# Named rules, as written in the convention's clip-count rules.
R_TEXT_CLIP = "a text clip is not counted"
R_TEXT_HOLDS_RECT = "text clip prevents dropping one rectangle clip"
R_CONTAINING_RECT = "a rectangle clip containing the path's box is not counted"
R_MERGE = "a new clip replaces the last rectangle clip that contains its box"
R_NON_RECT = "a non-rectangle clip is its own entry"
R_EMPTY_W = "W on an empty path sets no clip"
R_MOVE_W = "W after a move only adds one degenerate clip entry"
R_QQ = "q saves and Q restores the clip state"
R_BBOX = "/BBox starts the form's or appearance's clip list with one rectangle"
R_DO_FORM = "a clip around Do is held on the form object, not inner paths"
R_SPACES = "containment is compared in the coordinates PDFium holds them in"


MOVE = 0
LINE = 1
IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_then(first, second):
    """Apply matrix `first`, then matrix `second`; each (a, b, c, d, e, f)."""
    a1, b1, c1, d1, e1, f1 = first
    a2, b2, c2, d2, e2, f2 = second
    return (
        a2 * a1 + c2 * b1,
        b2 * a1 + d2 * b1,
        a2 * c1 + c2 * d1,
        b2 * c1 + d2 * d1,
        a2 * e1 + c2 * f1 + e2,
        b2 * e1 + d2 * f1 + f2,
    )


def point_via(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _box_of(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _norm(rect):
    x0, y0, x1, y1 = rect
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _contains(outer, inner):
    """Whether rectangle `outer` contains rectangle `inner` (edges included)."""
    o = _norm(outer)
    i = _norm(inner)
    return i[0] >= o[0] and i[2] <= o[2] and i[1] >= o[1] and i[3] <= o[3]


def _near(a, b):
    return abs(a - b) <= 0.0001


def _is_rect(pts):
    """Whether `pts` form an axis-aligned rectangle (PDFium's rect test)."""
    n = len(pts)
    if n not in (4, 5):
        return False
    if n == 4 and not pts[3][3]:
        return False
    if n == 5 and not (_near(pts[0][0], pts[4][0]) and _near(pts[0][1], pts[4][1])):
        return False
    if (_near(pts[0][0], pts[2][0]) and _near(pts[0][1], pts[2][1])) or (
        _near(pts[1][0], pts[3][0]) and _near(pts[1][1], pts[3][1])
    ):
        return False
    for p in pts[1:]:
        if p[2] != LINE:
            return False
    pairs = ((pts[0], pts[1]), (pts[1], pts[2]), (pts[2], pts[3]), (pts[0], pts[3]))
    return all(_near(a[0], b[0]) or _near(a[1], b[1]) for a, b in pairs)


class _Entry:
    __slots__ = ("box", "is_rect")

    def __init__(self, pts):
        self.box = _box_of([(p[0], p[1]) for p in pts])
        self.is_rect = _is_rect(pts)


def _append_clip(clips, entry):
    """The merge rule: replace a last rectangle that holds the new clip's box."""
    out = list(clips)
    if out and out[-1].is_rect and _contains(out[-1].box, entry.box):
        out.pop()
    out.append(entry)
    return tuple(out)


def _rect_points(x, y, w, h):
    return [
        (x, y, MOVE, False),
        (x + w, y, LINE, False),
        (x + w, y + h, LINE, False),
        (x, y + h, LINE, False),
        (x, y, LINE, True),
    ]


def _transformed(pts, m):
    out = []
    for x, y, kind, closed in pts:
        tx, ty = point_via(m, x, y)
        out.append((tx, ty, kind, closed))
    return out


def expected_clip_counts(tokens, bbox=None, form_matrix=IDENT):
    """Expected `clip_count` for each path painted in one content stream.

    Paths directly in the stream are given in stream order, with a form
    called by `("Do", name, (inner_tokens, inner_bbox, inner_matrix))`
    expanded at its place. `bbox` and `form_matrix` are the stream's form's
    `/BBox` and `/Matrix` (None and IDENT on the page).
    """
    clips = ()
    if bbox is not None:
        x0, y0, x1, y1 = _norm(bbox)
        bpts = _transformed(_rect_points(x0, y0, x1 - x0, y1 - y0), form_matrix)
        clips = _append_clip(clips, _Entry(bpts))

    lctm = IDENT
    text_clip = False
    stack = []
    pts = []
    pstart = (0.0, 0.0)
    pcur = (0.0, 0.0)
    clip_pending = False
    out_counts = []

    def add_point(x, y, kind):
        nonlocal pstart, pcur
        if kind == MOVE and pts and not pts[-1][3] and pts[-1][2] == MOVE and pts[-1][:2] == (x, y):
            return
        pcur = (x, y)
        if kind == MOVE:
            pstart = (x, y)
            if pts and pts[-1][2] == MOVE and not pts[-1][3]:
                pts[-1] = (x, y, MOVE, False)
                return
        elif not pts:
            return
        pts.append((x, y, kind, False))

    def emit(box, cl, tp):
        if len(cl) == 1 and not tp and cl[0].is_rect and _contains(cl[0].box, box):
            out_counts.append(0)
        else:
            out_counts.append(len(cl))

    def end_path(paint):
        nonlocal pts, clip_pending, clips
        has_clip = clip_pending
        clip_pending = False
        if not pts:
            return
        if len(pts) == 1:
            if has_clip:
                zero = _rect_points(0.0, 0.0, 0.0, 0.0)
                clips = _append_clip(clips, _Entry(zero))
            pts = []
            return
        work = list(pts)
        if work[-1][2] == MOVE and not work[-1][3]:
            work.pop()
        m = mat_then(lctm, form_matrix)
        tpts = _transformed(work, m)
        if paint:
            bx = _box_of([(p[0], p[1]) for p in work])
            corners = [
                point_via(m, bx[0], bx[1]),
                point_via(m, bx[0], bx[3]),
                point_via(m, bx[2], bx[1]),
                point_via(m, bx[2], bx[3]),
            ]
            emit(_box_of(corners), clips, text_clip)
        if has_clip:
            clips = _append_clip(clips, _Entry(tpts))
        pts = []

    for op, *args in tokens:
        if op == "q":
            stack.append((lctm, clips, text_clip))
        elif op == "Q":
            if stack:
                lctm, clips, text_clip = stack.pop()
        elif op == "cm":
            lctm = mat_then(tuple(args), lctm)
        elif op == "m":
            add_point(args[0], args[1], MOVE)
        elif op == "l":
            add_point(args[0], args[1], LINE)
        elif op == "re":
            for x, y, kind in (
                (args[0], args[1], MOVE),
                (args[0] + args[2], args[1], LINE),
                (args[0] + args[2], args[1] + args[3], LINE),
                (args[0], args[1] + args[3], LINE),
            ):
                add_point(x, y, kind)
            add_point(args[0], args[1], LINE)
            last = pts[-1]
            pts[-1] = (last[0], last[1], LINE, True)
            pcur = (args[0], args[1])
        elif op == "h":
            if pts:
                if pstart != pcur:
                    add_point(pstart[0], pstart[1], LINE)
                    pts[-1] = (pts[-1][0], pts[-1][1], LINE, True)
                else:
                    last = pts[-1]
                    pts[-1] = (last[0], last[1], last[2], True)
        elif op in ("W", "W*"):
            clip_pending = True
        elif op == "n":
            end_path(False)
        elif op == "f":
            end_path(True)
        elif op == "text_clip":
            if int(args[0]) in (4, 5, 6, 7):
                text_clip = True
        elif op == "Do":
            inner_tokens, inner_bbox, inner_matrix = args[1]
            out_counts.extend(
                expected_clip_counts(inner_tokens, bbox=inner_bbox, form_matrix=inner_matrix)
            )
        else:
            raise ValueError(f"unsupported operator {op}")
    return tuple(out_counts)


def _num(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def content_bytes(tokens, default_name: bytes = b"Inner") -> bytes:
    """The PDF operators of the construction `tokens`."""
    out = []
    for op, *a in tokens:
        if op in ("m", "l", "S"):
            if op == "S":
                out.append(b"S ")
            else:
                out.append(f"{_num(a[0])} {_num(a[1])} {op} ".encode())
        elif op == "re":
            out.append(f"{_num(a[0])} {_num(a[1])} {_num(a[2])} {_num(a[3])} re ".encode())
        elif op == "cm":
            out.append((" ".join(_num(v) for v in a) + " cm ").encode())
        elif op == "text_clip":
            out.append(f"BT /F1 12 Tf {int(a[0])} Tr (A) Tj ET ".encode())
        elif op == "Do":
            name = a[0] or default_name
            out.append(b"/" + name + b" Do ")
        else:
            out.append((op + " ").encode())
    return b"".join(out)


def test_no_clip_gives_zero():
    tokens = [
        (
            "re",
            10,
            10,
            20,
            20,
        ),
        ("f",),
    ]
    (p,) = read(page_file(content_bytes(tokens)))
    assert p.clip_count == expected_clip_counts(tokens)[0]


@pytest.mark.parametrize("mode", [0, 1, 2, 3, 4, 5, 6, 7])
def test_clip_count_by_text_rendering_mode(mode):
    tokens = [("text_clip", mode), ("re", 100, 100, 20, 20), ("f",)]
    # Rule: a text clip is not counted when `mode` is in CLIP_TR_MODES (4 to 7);
    # other modes set no clip.
    rule = R_TEXT_CLIP if mode in CLIP_TR_MODES else R_NO_CLIP
    expected = expected_clip_counts(tokens)
    (p,) = read(page_file(content_bytes(tokens), b"/Font << /F1 5 0 R >>", {5: FONT_DICT}))
    assert p.clip_count == expected[0], rule


PAGE_CLIP_CASES = [
    (
        R_CONTAINING_RECT,
        [("re", 0, 0, 100, 100), ("W",), ("n",), ("re", 10, 10, 20, 20), ("f",)],
        "rect-contains-path-box",
    ),
    (
        R_CONTAINING_RECT,
        [("re", 0, 0, 20, 20), ("W",), ("n",), ("re", 10, 10, 50, 50), ("f",)],
        "rect-kept-path-not-contained",
    ),
    (
        R_CONTAINING_RECT,
        [("re", 0, 0, 20, 20), ("W*",), ("n",), ("re", 10, 10, 50, 50), ("f",)],
        "evenodd-W*-same-as-W",
    ),
    (
        R_MERGE,
        [
            ("re", 0, 0, 200, 200),
            ("W",),
            ("n",),
            ("re", 50, 50, 100, 100),
            ("W",),
            ("n",),
            ("re", 60, 60, 5, 5),
            ("f",),
        ],
        "nested-rects-merged-then-dropped",
    ),
    (
        R_MERGE,
        [
            ("re", 0, 0, 200, 200),
            ("W",),
            ("n",),
            ("re", 50, 50, 100, 100),
            ("W",),
            ("n",),
            ("re", 300, 300, 5, 5),
            ("f",),
        ],
        "nested-rects-merged-kept",
    ),
    (
        R_NON_RECT,
        [
            ("re", 0, 0, 100, 100),
            ("W",),
            ("n",),
            ("re", 50, 50, 100, 100),
            ("W",),
            ("n",),
            ("re", 60, 60, 5, 5),
            ("f",),
        ],
        "two-uncontained-rectangles",
    ),
    (
        R_NON_RECT,
        [
            ("m", 0, 0),
            ("l", 300, 0),
            ("l", 0, 300),
            ("h",),
            ("W",),
            ("n",),
            ("m", 50, 50),
            ("l", 250, 50),
            ("l", 50, 250),
            ("h",),
            ("W",),
            ("n",),
            ("re", 60, 60, 5, 5),
            ("f",),
        ],
        "two-triangles-stay-two-entries",
    ),
    (
        R_MERGE,
        [
            ("re", 0, 0, 100, 100),
            ("W",),
            ("n",),
            ("m", 0, 0),
            ("l", 80, 0),
            ("l", 0, 80),
            ("h",),
            ("W",),
            ("n",),
            ("re", 200, 200, 5, 5),
            ("f",),
        ],
        "rect-followed-by-triangle-inside-replaces-rect",
    ),
    (
        R_MERGE,
        [
            ("m", 0, 0),
            ("l", 80, 0),
            ("l", 0, 80),
            ("h",),
            ("W",),
            ("n",),
            ("re", 0, 0, 20, 20),
            ("W",),
            ("n",),
            ("re", 200, 200, 5, 5),
            ("f",),
        ],
        "triangle-then-rect-keeps-both",
    ),
    (R_EMPTY_W, [("W",), ("n",), ("re", 10, 10, 20, 20), ("f",)], "empty-path-W"),
    (R_MOVE_W, [("m", 0, 0), ("W",), ("n",), ("re", 10, 10, 20, 20), ("f",)], "move-only-W"),
    (
        R_QQ,
        [("q",), ("re", 0, 0, 20, 20), ("W",), ("n",), ("Q",), ("re", 10, 10, 50, 50), ("f",)],
        "q-W-Q-restores-no-clip",
    ),
    (
        R_QQ,
        [
            ("q",),
            ("re", 0, 0, 20, 20),
            ("W",),
            ("n",),
            ("re", 10, 10, 50, 50),
            ("f",),
            ("Q",),
            ("re", 60, 60, 5, 5),
            ("f",),
        ],
        "inside-and-after-Q",
    ),
    (
        R_TEXT_HOLDS_RECT,
        [
            ("text_clip", 7),
            ("re", 0, 0, 100, 100),
            ("W",),
            ("n",),
            ("re", 10, 10, 20, 20),
            ("f",),
        ],
        "text-clip-keeps-containing-rect-entry",
    ),
    (
        R_NO_CLIP,
        [
            ("q",),
            ("re", 0, 0, 200, 200),
            ("W",),
            ("n",),
            ("Q",),
            ("re", 300, 300, 10, 10),
            ("f",),
        ],
        "restored-to-empty-after-Q",
    ),
]


@pytest.mark.parametrize(
    ("rule", "tokens"),
    [(r, t) for r, t, _ in PAGE_CLIP_CASES],
    ids=[i for _, _, i in PAGE_CLIP_CASES],
)
def test_clip_count_rules_on_page_paths(rule, tokens):
    expected = expected_clip_counts(tokens)
    found = read(page_file(content_bytes(tokens)))
    assert [p.clip_count for p in found] == list(expected), rule


FORM_CLIP_CASES = [
    (
        R_BBOX,
        (0, 0, 15, 15),
        (1, 0, 0, 1, 0, 0),
        [],
        [("re", 10, 10, 20, 5), ("f",)],
        "bbox-15-kept",
    ),
    (
        R_CONTAINING_RECT,
        (0, 0, 200, 200),
        (1, 0, 0, 1, 0, 0),
        [],
        [("re", 10, 10, 20, 5), ("f",)],
        "bbox-200-dropped",
    ),
    (
        R_DO_FORM,
        (0, 0, 15, 15),
        (1, 0, 0, 1, 0, 0),
        [("re", 0, 0, 12, 12), ("W",), ("n",)],
        [("re", 10, 10, 20, 5), ("f",)],
        "outer-clip-around-Do-not-on-inner-path",
    ),
    (
        R_BBOX,
        (0, 0, 200, 200),
        (1, 0, 0, 1, 0, 0),
        [],
        [("re", 0, 0, 12, 12), ("W",), ("n",), ("re", 10, 10, 20, 5), ("f",)],
        "inner-clip-kept-bbox-dropped",
    ),
    (
        R_BBOX,
        (0, 0, 50, 30),
        (2, 0, 0, 2, 10, 20),
        [("cm", 1, 0, 0, 1, 15, 25)],
        [("re", 20, 20, 20, 5), ("f",)],
        "bbox-with-form-Matrix-compared-in-form-space",
    ),
    (
        R_SPACES,
        (0, 0, 80, 80),
        (1, 0.5, 0, 1, 10, 20),
        [("cm", 2, 0, 0, 2, 30, 40)],
        [("re", 5, 5, 30, 30), ("W",), ("n",), ("re", 10, 10, 5, 5), ("f",)],
        "sheared-form-Matrix-with-inner-clip",
    ),
]


@pytest.mark.parametrize(
    ("rule", "bbox", "form_matrix", "outer_tokens", "inner_tokens"),
    [(r, b, m, o, i) for r, b, m, o, i, _ in FORM_CLIP_CASES],
    ids=[i for *_, i in FORM_CLIP_CASES],
)
def test_clip_count_in_a_form(rule, bbox, form_matrix, outer_tokens, inner_tokens):
    bdict = " ".join(str(v) for v in bbox).encode()
    mdict = " ".join(str(v) for v in form_matrix).encode()
    form = stream(
        content_bytes(inner_tokens),
        b"/Type /XObject /Subtype /Form /BBox [" + bdict + b"] /Matrix [" + mdict + b"]",
    )
    page_tokens = outer_tokens + [("Do", b"F", (inner_tokens, bbox, form_matrix))]
    data = page_file(
        content_bytes(page_tokens),
        b"/XObject << /F 5 0 R >>",
        {5: form},
    )
    found = read(data)
    inner_found = [p for p in found if p.form_depth == 1]
    assert [p.clip_count for p in inner_found] == list(
        expected_clip_counts(inner_tokens, bbox=bbox, form_matrix=form_matrix)
    ), rule
    assert len(found) == len(inner_found), "outer_tokens draw no path"


def test_page_paths_before_and_after_do_keep_page_clip_state():
    inner_tokens = [("re", 0, 0, 40, 40), ("W",), ("n",), ("re", 10, 10, 10, 10), ("f",)]
    before = [("re", 0, 0, 300, 300), ("W",), ("n",), ("re", 5, 5, 20, 20), ("f",)]
    after = [("re", 50, 50, 10, 10), ("f",)]
    bbox = (0, 0, 100, 100)
    form_matrix = (1, 0, 0, 1, 0, 0)
    model_tokens = before + [("Do", b"F", (inner_tokens, bbox, form_matrix))] + after
    expected = expected_clip_counts(model_tokens)
    data = page_file(
        content_bytes(before + [("Do", b"F", None)] + after),
        b"/XObject << /F 5 0 R >>",
        {
            5: stream(
                content_bytes(inner_tokens), b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
            )
        },
    )
    found = read(data)
    assert [p.clip_count for p in found] == list(expected)
    expected_depths = [0, 1, 0]
    assert [p.form_depth for p in found] == expected_depths


@pytest.mark.parametrize("fm", [(1, 0, 0, 1, 0, 0), (2, 0, 0, 2, 10, 5), (0, 1, -1, 0, 30, 40)])
def test_clip_count_in_an_appearance_and_local_space_rule(fm):
    bbox = (0, 0, 20, 20)
    tokens = [
        ("re", 0, 0, 15, 15),
        ("W",),
        ("n",),
        ("re", 2, 2, 4, 4),
        ("f",),
        ("re", 30, 30, 5, 5),
        ("f",),
    ]
    # Appearance paths compare /BBox and inner clips in the appearance stream's own
    # coordinates (before its /Matrix and /Rect placement): form_matrix=IDENTITY here.
    expected = expected_clip_counts(tokens, bbox=bbox, form_matrix=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    app = stream(
        content_bytes(tokens),
        b"/Type /XObject /Subtype /Form /BBox [0 0 20 20] "
        + f"/Matrix [{' '.join(str(v) for v in fm)}]".encode(),
    )
    data = page_file(
        b"",
        extra={
            8: b"<< /Type /Annot /Subtype /Square /Rect [100 100 200 200] /AP << /N 9 0 R >> >>",
            9: app,
        },
        annots=b"[8 0 R]",
    )
    found = read(data)
    assert len(found) == len(tokens_paths_count(tokens))
    assert [p.clip_count for p in found] == list(expected), R_SPACES
    assert all(p.form_depth == 0 for p in found)


def tokens_paths_count(tokens):
    return [t for t in tokens if t[0] == "f"]


# --- Failures of PDFium are Unknown with a reason, never -1 or a default ---------------


def test_clip_handle_failure_is_unknown_and_changes_no_other_fact(monkeypatch):
    tokens = [
        (
            "re",
            10,
            10,
            20,
            20,
        ),
        ("f",),
    ]
    data = page_file(content_bytes(tokens))
    baseline = read(data)
    assert baseline[0].clip_count == expected_clip_counts(tokens)[0]

    monkeypatch.setattr(pdfium_c, "FPDFPageObj_GetClipPath", lambda *a: None)
    after = read(data)
    assert isinstance(after[0].clip_count, Unknown) and after[0].clip_count.reason is UNREADABLE
    assert after[0].clip_count != -1
    assert without_how(after) == without_how(baseline)


def test_clip_count_minus_one_is_no_clip_and_other_negatives_are_unknown(monkeypatch):
    unclipped_tokens = [("re", 10, 10, 20, 20), ("f",)]
    clipped_tokens = [("re", 0, 0, 20, 20), ("W",), ("n",), ("re", 10, 10, 50, 50), ("f",)]
    monkeypatch.setattr(pdfium_c, "FPDFClipPath_CountPaths", lambda *a: -1)
    assert [p.clip_count for p in read(page_file(content_bytes(unclipped_tokens)))] == list(
        expected_clip_counts(unclipped_tokens)
    )
    assert [p.clip_count for p in read(page_file(content_bytes(clipped_tokens)))] == [
        expected_clip_counts(unclipped_tokens)[0]
    ]

    monkeypatch.setattr(pdfium_c, "FPDFClipPath_CountPaths", lambda *a: -7)
    found = read(page_file(content_bytes(clipped_tokens)))
    for p in found:
        assert isinstance(p.clip_count, Unknown) and p.clip_count.reason is UNREADABLE


def test_stroke_width_failure_is_unknown_and_keeps_matrix_and_depth(monkeypatch):
    monkeypatch.setattr(pdfium_c, "FPDFPageObj_GetStrokeWidth", lambda *a: 0)
    (p,) = read(page_file(b"2 0 0 5 0 0 cm 3 w 0 0 10 10 re S"))
    assert isinstance(p.written_line_width, Unknown) and p.written_line_width.reason is UNREADABLE
    assert p.matrix == Matrix(2, 0, 0, 5, 0, 0) and p.form_depth == 0


def test_matrix_failure_is_unknown_and_keeps_depth_and_width(monkeypatch):
    monkeypatch.setattr(pdfium_c, "FPDFPageObj_GetMatrix", lambda *a: 0)
    (p,) = read(page_file(b"0.5 w 10 10 20 20 re S"))
    assert isinstance(p.matrix, Unknown) and p.matrix.reason is UNREADABLE
    assert p.form_depth == 0 and p.written_line_width == 0.5
    assert p.clip_count == expected_clip_counts([("re", 10, 10, 20, 20)])[0]


def test_non_finite_matrix_from_pdfium_is_unknown_and_never_raises(monkeypatch):
    def set_inf(obj, out_ptr):
        m = ctypes.cast(out_ptr, ctypes.POINTER(pdfium_c.FS_MATRIX)).contents
        m.a = float("inf")
        return 1

    monkeypatch.setattr(pdfium_c, "FPDFPageObj_GetMatrix", set_inf)
    (p,) = read(page_file(b"0.5 w 10 10 20 20 re S"))
    assert isinstance(p.matrix, Unknown) and p.matrix.reason is UNREADABLE


def test_matrix_failure_on_an_enclosing_form_leaves_matrix_unknown(monkeypatch):
    real = pdfium_c.FPDFPageObj_GetMatrix

    def only_form(obj, out):
        if pdfium_c.FPDFPageObj_GetType(obj) == pdfium_c.FPDF_PAGEOBJ_FORM:
            return 0
        return real(obj, out)

    form = stream(b"10 10 20 5 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 50 50]")
    data = page_file(b"/F Do", b"/XObject << /F 5 0 R >>", {5: form})
    monkeypatch.setattr(pdfium_c, "FPDFPageObj_GetMatrix", only_form)
    (p,) = read(data)
    assert isinstance(p.matrix, Unknown) and p.matrix.reason is UNREADABLE
    assert p.form_depth == 1


def test_unknown_annotation_placeholder_has_unknown_how_fields():
    # /Rect not four numbers leaves the annotation's facts unknown as a whole.
    data = page_file(
        b"",
        extra={
            8: b"<< /Type /Annot /Subtype /Square /Rect [10 20 30] /AP << /N 9 0 R >> >>",
            9: stream(b"0 0 10 10 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]"),
        },
        annots=b"[8 0 R]",
    )
    (p,) = read(data)
    for value in (p.written_line_width, p.matrix, p.form_depth, p.clip_count):
        assert isinstance(value, Unknown)
        assert value.reason is not NOT_READ


def test_no_extra_pdfium_walk_for_the_four_fields(monkeypatch):
    # page_drawing is asked once per paths() call, and no second enumeration
    # of page objects happens outside that walk.
    calls = []
    real = pdfium_backend.PdfiumDocument.page_drawing

    def spy(self, index, cap):
        calls.append(index)
        return real(self, index, cap)

    monkeypatch.setattr(pdfium_backend.PdfiumDocument, "page_drawing", spy)
    data = page_file(b"10 10 20 20 re S")
    (p,) = read(data)
    assert calls == [0]
    assert p.written_line_width == INITIAL_LINE_WIDTH and p.form_depth == 0
