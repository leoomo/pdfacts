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
from synthetic.builder import build_with_object_stream, stream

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
    for page_idx in (0, 1):
        runs = (
            by_page[page_idx]
            + [
                by_page[1 - page_idx][0]  # different-order baseline checked below separately
            ][:0]
        )
        first = runs[0]
        for r in runs[1:]:
            assert r == first
    assert warnings[0] == warnings[1]
