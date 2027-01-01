"""Synthetic form preview, in an 80 by 40 page with two 20-unit-high widgets."""

from dataclasses import replace

import pytest

import pdfacts as p
from pdfacts.backends import pdfium
from pdfium_handles import watch
from synthetic.builder import build, stream
from test_fill_checkboxes import BOX, _objects, _ref


def _form(state=b"Yes", flags=0, rotation=0, grey=True, need=False, value=b"Kept"):
    objects = _objects(on=b"Yes")
    objects[1] = objects[1].replace(
        b"/Fields",
        b"/DR << /Font << /Helv 50 0 R >> >> /DA (/Helv 10 Tf 0 g) /NeedAppearances "
        + (b"true" if need else b"false")
        + b" /Fields",
    )
    objects[3] = objects[3].replace(b"/Annots", b"/Rotate %d /Annots" % rotation)
    objects[20] = (
        objects[20].replace(b"/AS /Off", b"/AS /" + state).replace(b"/F 4", b"/F %d" % flags)
    )
    objects[40] = stream(b"", BOX)
    objects[41] = stream(b"0 g 0 0 20 20 re f", BOX)
    objects[50] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    objects[30] = objects[30].replace(b"(Kept)", b"(" + value + b")")
    if grey:
        objects[30] = objects[30][:-2] + b"/AP << /N 42 0 R >> >>"
        objects[42] = stream(b"0.4 g 0 0 20 20 re f", BOX)
    return build(objects, 1)


@pytest.mark.parametrize("rotation", [0, 90])
def test_preview(rotation):
    with p.open(_form(rotation=rotation)) as doc:
        page = doc.pages[0]

        def facts():
            return p.glyphs(doc, 0), p.paths(doc, 0), p.images(doc, 0), p.fields(doc)

        before = facts()
        plain = page.render()
        assert plain.data == bytes([255]) * 3200
        preview = page.render(widgets=True)
        assert replace(preview, data=plain.data) == plain
        for y in range(40):
            for x in range(80):
                display = (
                    p.Point(x + 0.5, y + 0.5) if not rotation else p.Point(y + 0.5, 80 - x - 0.5)
                )
                point = preview.display_to_pixel.apply(display)
                expected = 255
                if 10 <= y < 30:
                    if 10 <= x < 30:
                        expected = 0
                    elif 40 <= x < 70:
                        expected = 102
                assert preview.data[int(point.y) * preview.row_length + int(point.x)] == expected
        assert facts() == before
        assert page.render(widgets=False) == plain


@pytest.mark.parametrize("state,flags", [(b"Off", 0), (b"Yes", 2)])
def test_not_painted(state, flags):
    with p.open(_form(state, flags)) as doc:
        bitmap = doc.pages[0].render(region=p.Rect(10, 10, 30, 30), widgets=True)
        assert bitmap.data == bytes([255]) * 400


def test_cut():
    with p.open(_form()) as doc:
        bitmap = doc.pages[0].render(
            2, region=p.Rect(5, 15, 15, 25), widgets=True, pixel_format="rgb"
        )
        assert bitmap.data == (bytes([255]) * 30 + bytes(30)) * 20


@pytest.mark.parametrize("need", [False, True])
def test_value_without_appearance(need):
    # Exclude two units on each side so a border alone cannot pass.
    interior = p.Rect(42, 12, 68, 28)
    with p.open(_form(grey=False, need=need, value=b"")) as empty:
        blank = empty.pages[0].render(region=interior, widgets=True)
        assert blank.data == bytes([255]) * (26 * 16)
    with p.open(_form(grey=False, need=need, value=b"Kept")) as filled:
        ink = filled.pages[0].render(region=interior, widgets=True)
        assert min(ink.data) < 255


def test_fill():
    data = (
        p.EditSession(_form(b"Off", grey=False))
        .add(p.Fill(_ref(), True))
        .add(p.Fill(_ref(30), "A"))
        .apply()
        .data
    )
    with p.open(data) as doc:
        page = doc.pages[0]
        assert page.render(region=p.Rect(10, 10, 30, 30), widgets=True).data == bytes(400)
        text = page.render(region=p.Rect(40, 10, 70, 30), widgets=True)
        assert min(text.data) < 102 and max(text.data) == 255


def test_guard(monkeypatch):
    with p.open(_form()) as doc:
        info = replace(pdfium.versions(), flags=("V8",))
        monkeypatch.setattr(pdfium, "versions", lambda: info)
        with pytest.raises(p.EngineError):
            doc.pages[0].render(widgets=True)
        assert doc.pages[0].render().data == bytes([255]) * 3200


def test_limit():
    with p.open(_form(), limits=p.Limits(max_render_pixels=3199)) as doc:
        with pytest.raises(p.LimitExceededError):
            doc.pages[0].render(widgets=True)


def test_missing_state():
    # Missing names neither of the supplied streams. Neither a solid
    # square nor an empty appearance describes the generated border.
    with p.open(_form(b"Missing")) as doc:
        bitmap = doc.pages[0].render(region=p.Rect(10, 10, 30, 30), widgets=True)
        assert min(bitmap.data[:20]) < 255
        assert bitmap.data[10 * 20 + 10] == 255


def test_separate_preview_lifetime(monkeypatch):
    handles = watch(monkeypatch)
    with p.open(_form()) as doc:
        opened = len(handles.loaded)
        page = doc.pages[0]
        page.render(widgets=True)
        page.render(2, widgets=True)
        assert len(handles.loaded) == opened + 1
        page.render()
        assert len(handles.loaded) == opened + 2
    assert sorted(handles.loaded) == sorted(handles.freed)


@pytest.mark.parametrize("value", ["False", 0, 1, None])
def test_widgets_requires_bool(value):
    with p.open(_form()) as doc:
        page = doc.pages[0]
        with pytest.raises(TypeError, match="widgets"):
            page.render(widgets=value)
    with pytest.raises(p.ClosedError):
        page.render(widgets=value)
