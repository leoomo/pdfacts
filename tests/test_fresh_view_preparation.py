"""Shared file-level preparation of fresh QPDF views (#277).

Every file is built from the byte-level builder; expected facts come from the
construction (one `re` path per page from `10 10 50 50 re f`, no images on
pages that draw no image, and `trailer` warnings unchanged). The #243 tests
in `test_graphics_read_order.py` stay unchanged and verify the answers.
"""

from __future__ import annotations

import pikepdf
import pytest

import pdfacts
from pdfacts.backends import qpdf as qpdf_backend
from synthetic.builder import build, build_with_object_stream, stream

_PATTERN_CELL = stream(
    b"1 0 0 rg 0 0 5 5 re f",
    b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1"
    b" /BBox [0 0 10 10] /XStep 10 /YStep 10 /Resources << >>",
)


def _two_page_pattern_file() -> bytes:
    # Object numbers avoid 7 and 8, which the builder reserves for the object
    # stream and its cross-reference stream.
    resources = b"<< /Pattern << /P0 30 0 R >> >>"
    p4 = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
        b" /Contents 20 0 R /Resources " + resources + b" >>"
    )
    p9 = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
        b" /Contents 21 0 R /Resources " + resources + b" >>"
    )
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R 9 0 R] /Count 2 >>",
        4: p4,
        9: p9,
        20: stream(b"/Pattern cs /P0 scn 10 10 50 50 re f"),
        21: stream(b"/Pattern cs /P0 scn 10 10 50 50 re f"),
        30: _PATTERN_CELL,
    }
    return build_with_object_stream(objs, [(40, b"/On")], {40: 0}, 1)


def test_fresh_colour_views_do_not_repeat_file_level_python_preparation(monkeypatch):
    data = _two_page_pattern_file()
    with pdfacts.open(data) as d:
        first_p1 = pdfacts.paths(d, 1)
        first_i1 = pdfacts.images(d, 1)
        # Construction: one `re` rectangle per page and zero images.
        assert isinstance(first_p1, tuple) and len(first_p1) == 1
        assert first_i1 == ()

        counts = {"xt": 0, "objstm": 0, "tree": 0}
        real_xt = pikepdf.Pdf.get_xref_table
        real_oaw = qpdf_backend._objects_as_written
        real_tree = qpdf_backend._page_objects_as_written

        def spy_xt(self):
            # written_as walks use their own separate walk view (#169); this
            # test measures fresh colour views only.
            if self is not getattr(d._qpdf, "_written_view", None):
                counts["xt"] += 1
            return real_xt(self)

        def spy_oaw(view, table):
            counts["objstm"] += 1
            return real_oaw(view, table)

        def spy_tree(view):
            counts["tree"] += 1
            return real_tree(view)

        monkeypatch.setattr(pikepdf.Pdf, "get_xref_table", spy_xt)
        monkeypatch.setattr(qpdf_backend, "_objects_as_written", spy_oaw)
        monkeypatch.setattr(qpdf_backend, "_page_objects_as_written", spy_tree)

        again_p1 = pdfacts.paths(d, 1)
        again_i0 = pdfacts.images(d, 0)
        assert again_p1 == first_p1
        assert isinstance(again_i0, tuple) and len(again_i0) == 0
        # File-level preparation products were computed once at open(); fresh
        # views must not rebuild the xref dict, recheck ObjStm headers or walk
        # the page tree in Python on every call.
        assert counts == {"xt": 0, "objstm": 0, "tree": 0}, counts


@pytest.mark.parametrize(
    "order",
    [
        ("paths", "images", "paths"),
        ("images", "paths", "images"),
        ("paths", "paths", "images"),
    ],
    ids=["p-i-p", "i-p-i", "p-p-i"],
)
def test_shared_preparation_keeps_same_answers_and_warnings_across_orders(order):
    data = _two_page_pattern_file()
    by_page = {0: [], 1: []}
    warnings = []
    for page_idx in (0, 1):
        with pdfacts.open(data) as d:
            out = []
            for step in order:
                fn = pdfacts.paths if step == "paths" else pdfacts.images
                found = fn(d, page_idx)
                if step == "paths":
                    # Construction: one rectangle path on the page.
                    assert isinstance(found, tuple) and len(found) == 1
                else:
                    assert found == ()
                out.append(found)
            by_page[page_idx].append(out)
            warnings.append(d.warnings)
    # Baseline order P-then-I on a fresh open per page, computed separately
    # from `order` so the comparison below is never vacuous.
    baseline = {}
    for page_idx in (0, 1):
        with pdfacts.open(data) as d:
            p_first = pdfacts.paths(d, page_idx)
            i_first = pdfacts.images(d, page_idx)
            assert isinstance(p_first, tuple) and len(p_first) == 1
            assert i_first == ()
            baseline[page_idx] = (p_first, i_first)
    # Every run in `order` has length 3; its `paths` items and `images` items
    # are collected in call order and compared with the baseline.
    for page_idx in (0, 1):
        runs = by_page[page_idx]
        assert len(runs) == 1 and len(runs[0]) == len(order)
        assert baseline[page_idx][0] != baseline[1 - page_idx][0]  # pages differ in ref
        for found, step in zip(runs[0], order, strict=True):
            if step == "paths":
                assert found == baseline[page_idx][0]
            else:
                assert found == baseline[page_idx][1]
    assert warnings[0] == warnings[1]


# --- Round 2 (review task 212: damaged /Kids object QPDF reads as null) -------


def _r2_damaged_kids_pdf(kids_body: bytes, node_type: bytes = b"/Pages") -> bytes:
    # Construction from reviewer task 212: `/Pages` (object 2) lists node 3;
    # node 3 has /MediaBox, pattern resources /P (red cell pattern 7), stamp
    # annotation 8 and `/Kids 6 0 R`; object 6 holds kids_body; page 5 draws
    # `/Pattern cs /P scn 1 1 9 9 re f 0 0 1 rg 10 10 30 30 re f` (pattern path
    # and blue path at 10,10 to 30,30); stamp appearance 9 is green (`0 1 0 rg`).
    # Node 3 and page 5 share content stream 4, resources and annotation 8 so
    # path geometry and annotation counts match between the two readings.
    pres = b"<< /Pattern << /P 7 0 R >> >>"
    common = b" /MediaBox [0 0 600 600] /Resources " + pres + b" /Annots [8 0 R] /Contents 4 0 R"
    n3 = b"<< /Type " + node_type + b" /Parent 2 0 R" + common + b" /Kids 6 0 R >>"
    pg5 = b"<< /Type /Page /Parent 2 0 R" + common + b" >>"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: n3,
            4: stream(b"/Pattern cs /P scn 1 1 9 9 re f 0 0 1 rg 10 10 30 30 re f"),
            5: pg5,
            6: kids_body,
            7: stream(
                b"1 0 0 rg 0 0 5 5 re f",
                b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1"
                b" /BBox [0 0 10 10] /XStep 10 /YStep 10 /Resources << >>",
            ),
            8: b"<< /Type /Annot /Subtype /Stamp /Rect [20 20 40 40] /AP << /N 9 0 R >> >>",
            9: stream(
                b"0 1 0 rg 0 0 10 10 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]"
            ),
        },
        1,
    )


@pytest.mark.parametrize("node_type", [b"/Page", b"/Pages"], ids=["type-Page", "type-Pages"])
@pytest.mark.parametrize(
    "body",
    [
        b"[5 0 R " + b")" * 20 + b"]",
        b"[5 0 R " + b">" * 40 + b"]",
        b"[5 0 R " + b"[" * 600 + b"]" * 600 + b"]",
        b"[5 0 R ",
    ],
    ids=["20-parens", "40-gt", "600-nested-arrays", "unclosed-array"],
)
def test_r2_damaged_kids_objects_never_give_known_colours(node_type, body):
    data = _r2_damaged_kids_pdf(body, node_type)
    with pdfacts.open(data) as d:
        assert d.page_count == 1
        first = pdfacts.paths(d, 0)
        assert isinstance(first, tuple) and len(first) == 3  # pattern rect, blue rect, stamp
        # Expected from construction damage: QPDF mis-reads `/Kids` object 6,
        # so QPDF-dependent fills are unreadable on every path — never a
        # known grey 191, blue or green from an unrepaired object view.
        for path in first:
            fc = path.fill_colour
            assert isinstance(fc, pdfacts.Unknown), (node_type, fc)
            assert fc.reason is pdfacts.UnknownReason.UNREADABLE
        second = pdfacts.paths(d, 0)
        assert second == first


@pytest.mark.parametrize("node_type", [b"/Page", b"/Pages"], ids=["type-Page", "type-Pages"])
def test_r2_clean_kids_control_gives_constructed_colours(node_type):
    data = _r2_damaged_kids_pdf(b"[5 0 R]", node_type)
    with pdfacts.open(data) as d:
        found = pdfacts.paths(d, 0)
        assert isinstance(found, tuple) and len(found) == 3
        # Construction: blue rect `0 0 1 rg` and green stamp `0 1 0 rg` are known.
        blue, green = found[1].fill_colour, found[2].fill_colour
        assert not isinstance(blue, pdfacts.Unknown) and (blue.red, blue.green, blue.blue) == (
            0,
            0,
            255,
        )
        assert not isinstance(green, pdfacts.Unknown) and (green.red, green.green, green.blue) == (
            0,
            255,
            0,
        )


def _r3_walk_and_unwalked_warn_pdf(cut: int) -> bytes:
    """One page without MediaBox (the walk warns twice on `walked`) and one
    non-page object 30 in a Flate object stream 7 whose data is cut by `cut`
    bytes (`unwalked` warns on object stream 7 while `_prepared` reads its
    header; `walked` never resolves object 30)."""
    import struct
    import zlib

    head = b"30 0 "
    comp = zlib.compress(head + b"<< /A 1 >>")
    if cut:
        comp = comp[:-cut]
    body7 = (
        b"<< /Type /ObjStm /N 1 /First %d /Length %d /Filter /FlateDecode >>\nstream\n"
        % (len(head), len(comp))
        + comp
        + b"\nendstream"
    )
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R >>",
        5: stream(b"q Q"),
        7: body7,
    }
    raw = bytearray(b"%PDF-1.7\n")
    offsets = {}
    for n in sorted(objs):
        offsets[n] = len(raw)
        raw += b"%d 0 obj\n%s\nendobj\n" % (n, objs[n])
    xref_pos = len(raw)
    by_num = {
        0: (0, 0, 65535),
        1: (1, offsets[1], 0),
        2: (1, offsets[2], 0),
        3: (1, offsets[3], 0),
        5: (1, offsets[5], 0),
        7: (1, offsets[7], 0),
        8: (1, xref_pos, 0),
        30: (2, 7, 0),
    }
    rows = bytearray()
    for n in range(31):
        t, a, b = by_num.get(n, (0, 0, 0))
        rows += struct.pack(">BIH", t, a, b)
    raw += (
        b"8 0 obj\n<< /Type /XRef /Size 31 /Root 1 0 R /W [1 4 2] /Length %d >>\nstream\n"
        % len(rows)
        + bytes(rows)
        + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % xref_pos
    )
    return bytes(raw)


def test_r3_warning_order_after_open_walk_first_then_unwalked():
    data = _r3_walk_and_unwalked_warn_pdf(cut=1)
    expected = (
        "stream <input>, object 3 0 at offset 125: kid 0 (from 0) MediaBox is undefined; "
        "setting to letter / ANSI A",
        "stream <input>, object 3 0 at offset 125: kid 0 (from 0) Resources is missing "
        "or invalid; repairing",
        "stream <input> (offset 311): input stream is complete but output may still be valid",
    )
    with pdfacts.open(data) as doc:
        # Plan gate stays off because the unprepared view warned.
        assert doc._qpdf._prep_plan is None
        assert doc.warnings == expected
        assert doc.warnings == expected

    # Clean control: uncut stream warns only of the walk, gives a plan, and the
    # walk's warnings are handed to the document unchanged.
    clean = _r3_walk_and_unwalked_warn_pdf(cut=0)
    with pdfacts.open(clean) as doc:
        assert doc._qpdf._prep_plan is not None
        assert doc.warnings == expected[:2]


def test_r3_plan_gate_not_relaxed_for_195_relaxed_duplicate():
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 200 200] >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources << >> "
        b"/Contents 5 0 R /K 1 /K 2 >>",
        5: stream(b"q Q"),
    }
    with pdfacts.open(build(objs, 1)) as doc:
        ws = list(doc.warnings)
        assert len(ws) == 1 and "duplicated key /K;" in ws[0], ws
        # It is one #195 relaxes for object values, but the plan gate asks for
        # no warning at all: full preparation on every fresh view.
        assert doc._qpdf._dup_rules_for(None).relaxed(ws[0]) is True
        assert doc._qpdf._prep_plan is None


def test_r3_plan_records_tree_order_in_one_preparation(monkeypatch):
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids 20 0 R /Count 2 /MediaBox [0 0 200 200] /Resources << >> >>",
        20: b"[4 0 R 5 0 R]",
        4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents 8 0 R >>",
        5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 120 100] /Contents 8 0 R >>",
        8: stream(b"q Q"),
    }
    real_tree = qpdf_backend._page_objects_as_written
    calls = 0

    def spy_tree(view, *args, **kwargs):
        nonlocal calls
        calls += 1
        return real_tree(view, *args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_page_objects_as_written", spy_tree)
    with pdfacts.open(build(objs, 1)) as doc:
        # One page-tree pass at open() (the walk itself uses walked.pages; Python
        # _page_objects_as_written runs once and records the order).
        assert calls == 1, calls
        plan = doc._qpdf._prep_plan
        assert plan is not None
        # From construction: catalog 1, page tree root 2, indirect Kids array 20,
        # page objects 4 and 5 in Kids order.
        assert plan[0] == ((1, 0), (2, 0), (20, 0), (4, 0), (5, 0))
        assert calls == 1
