"""Construction controls for the geometry handed to the form writer."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from pdfacts.forms.edit import flatten
from synthetic.builder import build
from test_flatten_compatible import missing
from test_flatten_forms import _objects, _pixel
from test_flatten_static import form
from test_flatten_static_blank import objects, packed
from test_static_appearances import marked


def copy(data, mode):
    return p.EditSession(data).add(p.FlattenForms(mode=mode)).apply().data


@pytest.mark.parametrize("mode", ["strict", "compatible", "static"])
@pytest.mark.parametrize("shared", [False, True])
def test_exchanged_placements_do_not_move_ink(monkeypatch, mode, shared):
    source = form(actions=False)
    if shared:
        source[6] = source[6].replace(b"/N 8", b"/N 7")
        del source[8]
    data = build(source, 1)
    with p.open(copy(data, mode)) as document:
        image = document.pages[0].render(pixel_format="rgb")
        assert _pixel(image, 20, 20) == (0, 0, 255)
        assert _pixel(image, 60, 20) == ((0, 0, 255) if shared else (255, 255, 255))
    exchange(monkeypatch, data, mode)


def exchange(monkeypatch, data, mode):
    write = QpdfDocument.write_flattened

    def switched(self, pages, mode):
        [page] = pages
        first, second = page.widgets
        assert first.placement != second.placement
        widgets = (
            replace(first, placement=second.placement),
            replace(second, placement=first.placement),
        )
        return write(self, (replace(page, widgets=widgets),), mode)

    monkeypatch.setattr(QpdfDocument, "write_flattened", switched)
    with pytest.raises(p.FlattenFailedError, match="placement"):
        copy(data, mode)


@pytest.mark.parametrize("make", [objects, marked])
@pytest.mark.parametrize("compressed", [False, True])
def test_a_blank_cannot_exchange_places_with_artwork(monkeypatch, make, compressed):
    data = packed(make()) if compressed else build(make(), 1)
    assert copy(data, "static")
    exchange(monkeypatch, data, "static")


def test_a_generated_drawing_is_placed_at_its_own_widget(monkeypatch):
    data = build(missing(), 1)
    assert copy(data, "compatible")
    exchange(monkeypatch, data, "compatible")


@pytest.mark.parametrize("mode", ["strict", "compatible", "static"])
def test_a_stale_transformed_box_is_detected_before_writing(monkeypatch, mode):
    data = build(form(actions=False), 1)
    assert copy(data, mode)
    place = flatten._place

    def stale(rect, art):
        return place(rect, replace(art, matrix=p.Matrix(1, 0, 0, 1, 7, 0)))

    monkeypatch.setattr(flatten, "_place", stale)
    with pytest.raises(p.FlattenFailedError, match="placement"):
        copy(data, mode)


@pytest.mark.parametrize("reverse", [False, True])
def test_rotated_form_fits_each_page_of_a_shared_appearance(reverse):
    source = _objects()
    if reverse:
        source[11] = source[11].replace(b"20 10 60 70", b"60 70 20 10")
    with q.open(io.BytesIO(copy(build(source, 1), "strict"))) as pdf:
        # The Form matrix turns [10 20 30 30] into [0 0 10 20].
        # The target rectangles have widths 40 and 20, heights 60 and 40.
        a, b = pdf.pages
        assert b"q 4 0 0 3 20 10 cm /PdfactsW1 Do Q" in a.Contents[-1].read_bytes()
        assert b"q 2 0 0 2 50 20 cm /PdfactsW1 Do Q" in b.Contents[-1].read_bytes()
        assert a.Resources.XObject.PdfactsW1.objgen == b.Resources.XObject.PdfactsW1.objgen


@pytest.mark.parametrize(
    "matrix,operands",
    [
        (b"1 0 -1 1 0 0", b"0.5 0 0 1 20 10"),
        (b"-1 0 0 1 0 0", b"1 0 0 1 30 10"),
        (b"3 0 0 2 0 0", b"0.333333333333 0 0 0.5 10 10"),
    ],
)
@pytest.mark.parametrize("mode", ["strict", "compatible", "static"])
def test_enclose_the_four_corners_not_just_a_diagonal(matrix, operands, mode):
    source = form(actions=False)
    # A 20 by 20 square goes to [10 10 30 30]. Shearing the first
    # square gives x in [-20,20] even though both diagonal x values are 0.
    source[7] = source[7].replace(b"/BBox", b"/Matrix [" + matrix + b"] /BBox")
    with q.open(io.BytesIO(copy(build(source, 1), mode))) as pdf:
        assert b"q " + operands + b" cm /PdfactsW0 Do Q" in pdf.pages[0].Contents[-1].read_bytes()


@pytest.mark.parametrize("mode,make", [("compatible", missing), ("static", objects)])
def test_no_saved_bounds_for_an_omission_or_generated_drawing(monkeypatch, mode, make):
    place = flatten._place

    def stale(rect, art):
        plan = place(rect, art)
        if plan.source is None:
            return replace(plan, source=(0, 0, 20, 20))
        return plan

    monkeypatch.setattr(flatten, "_place", stale)
    with pytest.raises(p.FlattenFailedError, match="placement"):
        copy(build(make(), 1), mode)
