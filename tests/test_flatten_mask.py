"""Explicitly disabled masks in a constructed nested appearance (#368)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_forms import ART, _flat, _objects, _pixel, _shown
from test_flatten_tagged import tagged

DISABLED = b"/SMask /None"
PAINT = b"/Style gs " + ART


def nested(state=DISABLED, factory=_objects):
    objects = factory()
    objects[16] = stream(PAINT, b"/Subtype /Form /BBox [10 20 30 30] /Resources 40 0 R")
    objects[40] = b"<< /ExtGState 41 0 R >>"
    objects[41] = b"<< /Style 42 0 R >>"
    objects[42] = b"<< " + state + b" >>"
    return objects


@pytest.mark.parametrize("factory", [_objects, tagged])
def test_nested_state_and_placement_survive_reopening(factory):
    source = build(nested(b"/Type /ExtGState /SM#61sk /N#6Fne /ca 1", factory), 1)
    result = _flat(source)
    assert result == _flat(source)
    assert _shown(source).getpixel((35, 60)) == (0, 0, 255)
    with p.open(result) as doc, q.open(io.BytesIO(result)) as saved:
        assert not p.fields(doc) and not doc.warnings
        for i, (x, y) in enumerate([(35, 30), (35, 50)]):
            assert not p.widgets(doc, i)
            assert _pixel(doc.pages[i].render(pixel_format="rgb"), x, y) == (0, 0, 255)
            page = saved.pages[i]
            inner = page.Resources.XObject.PdfactsW1.Resources.XObject.Inner
            assert inner.read_bytes() == PAINT
            gs = inner.Resources.ExtGState.Style
            assert gs.SMask == q.Name("/None") and gs.ca == 1
            assert b"/PdfactsW1 Do" in page.Contents[-1].read_bytes()


@pytest.mark.parametrize("factory", [_objects, tagged])
@pytest.mark.parametrize(
    "state",
    [
        b"/SMask << /S /Alpha >>",
        b"/SMask /Other",
        b"/SMask (/None)",
        b"/SMask null",
        b"/SMask 99 0 R",
        b"/SMask 43 0 R",
        b"/SMask /None /SMask null",
        b"/SMasAlias << >>",
        b"/SMask /None /SMas null",
        b"/SMask /None /FontAlias []",
        b"/SMask /None /Font null",
        b"/SMask /None /Font [5 0 R 11]",
        b"/SMask /None /Type /Other",
        b"/SMask /None /ca 99 0 R",
    ],
)
def test_uncertain_or_active_masks_and_fonts_fail(state, factory):
    objects = nested(state, factory)
    objects[43] = b"null"
    with pytest.raises(p.FlattenFailedError):
        _flat(build(objects, 1))


def test_disabled_mask_bound_and_unrelated_untagged_state():
    keys = b" ".join(b"/K%d 1" % i for i in range(63))
    assert _flat(build(nested(DISABLED + b" " + keys), 1))
    with pytest.raises(p.FlattenFailedError):
        _flat(build(nested(DISABLED + b" " + keys + b" /Extra 1"), 1))
    assert _flat(build(nested(keys + b" /X 1 /Y 2"), 1))


def test_changed_mask_in_saved_appearance_fails(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def corrupt(*args):
        out = original(*args)
        assert DISABLED in out.data
        return replace(out, data=out.data.replace(DISABLED, b"/SMask /Else"))

    monkeypatch.setattr(QpdfDocument, "write_flattened", corrupt)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        _flat(build(nested(), 1))
