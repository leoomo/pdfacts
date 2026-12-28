"""Inject faults between appearance resolution and page assembly on byte-built forms."""

import pytest

import pdfacts as p
from pdfacts.backends.qpdf import _FlatContent
from synthetic.builder import build
from test_flatten_blank import paper
from test_flatten_compatible import missing
from test_flatten_static_blank import objects, packed
from test_static_appearances import marked


def altered(monkeypatch, data, mode, index, change):
    """The input is accepted before the fault, which must reach the requested slot."""

    def copy():
        return p.EditSession(data).add(p.FlattenForms(mode=mode)).apply()

    assert copy().page_count == 1
    resolve = _FlatContent.appearance
    hit = []

    def inject(self, annot, placement, *args):
        stream, normalized = resolve(self, annot, placement, *args)
        if placement.index != index:
            return stream, normalized
        hit.append(index)
        if change == "drop":
            assert stream is not None
            return None, False
        if change == "paint blank":
            assert stream is None
            return self.pdf.get_object((7, 0)), False
        if change == "switch":
            assert stream.objgen == (7, 0)
            return annot.AP.N.Off, False
        assert change == "flip marker"
        return stream, not normalized

    monkeypatch.setattr(_FlatContent, "appearance", inject)
    with pytest.raises(p.FlattenFailedError):
        copy()
    assert hit == [index]


@pytest.mark.parametrize("mode", ["strict", "compatible"])
@pytest.mark.parametrize("change", ["drop", "switch", "paint blank", "flip marker"])
def test_selected_button_and_blank_text(monkeypatch, mode, change):
    index = 0 if change == "paint blank" else 2
    altered(monkeypatch, build(paper(), 1), mode, index, change)


@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize("factory", [objects, marked])
@pytest.mark.parametrize("change", ["drop", "flip marker"])
def test_selected_static_stream_and_marker(monkeypatch, compressed, factory, change):
    data = packed(factory()) if compressed else build(factory(), 1)
    altered(monkeypatch, data, "static", 0, change)


@pytest.mark.parametrize("change", ["drop", "flip marker"])
def test_generated_checkbox(monkeypatch, change):
    altered(monkeypatch, build(missing(), 1), "compatible", 2, change)
