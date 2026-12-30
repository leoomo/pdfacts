"""Static snapshots after a separate fill on byte-built synthetic forms (#485)."""

from dataclasses import replace

import numpy as np
import pypdfium2 as renderer
import pytest
from pypdfium2.raw import FPDF_LCD_TEXT

import pdfacts as p
from pdfacts.core import runtime
from test_fill_choices import COMBO, MULTI
from test_fill_radio import EAST
from test_flatten_forms import filled_form
from test_gate_static_acceptance import gate


def snapshot(flags):
    # Both pages show the same choice. The radio kids are in reverse page order.
    data = filled_form(flags, split=True)
    gate.inert_walk(data)
    assert gate.verify_overlay(data) == set()
    with p.open(data) as doc:
        fields = {field.name: field.value for field in p.fields(doc)}
        assert fields["town"] == "Ready"
        assert fields["accept"].raw == b"X"
        assert fields["route"] == EAST
        assert fields["colour"] == (("r", "b") if flags == MULTI else ("b",))
    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    assert result.generated_appearances == result.removed_actions == result.warnings == ()
    loss = result.static_loss
    assert (loss.fields, loss.widgets, loss.blank_widgets) == (4, 6, 0)
    gate.inert_walk(result.data)
    gate.verify_placements(data, result)
    with p.open(result.data) as doc:
        assert doc.page_count == 2 and not p.fields(doc)
        assert not p.widgets(doc, 0) and not p.widgets(doc, 1)
    return data, result


@pytest.mark.parametrize("flags", [COMBO, MULTI])
def test_populated_static_display_and_print(flags):
    data, result = snapshot(flags)
    assert result.data.count(b"<5265616479> Tj") == 1  # Ready
    assert result.data.count(b"<426c7565> Tj") == 2  # Blue, not the export code b
    for printing in (False, True):
        for index in range(2):
            for scale in gate.SCALES:
                before = gate.render(data, index, True, scale, printing=printing)
                after = gate.render(result.data, index, False, scale, printing=printing)
                assert before.shape == after.shape == (int(180 * scale), int(200 * scale), 3)
                for image in (before, after):
                    _check_ink(image, index, scale, flags)
                # Overlay and page glyph edges can use different antialiasing.
                # All non-text paint, including highlights and buttons, must agree.
                changed = (before != after).any(axis=2)
                for x, y, w, h in _text_boxes(index, flags):
                    changed[
                        int(y * scale) : int((y + h) * scale), int(x * scale) : int((x + w) * scale)
                    ] = False
                assert not changed.any()
                # Additional diagnostic only. This fixture has no page text
                # outside the form. Match the overlay's LCD setting on the
                # copy and check every pixel, including each text run.
                lcd = _lcd_copy(result.data, index, scale, printing)
                assert np.array_equal(before, lcd)


def _lcd_copy(data, index, scale, printing):
    runtime.start()
    with runtime.engine(), renderer.PdfDocument(data) as doc:
        page = doc[index]
        try:
            bitmap = page.render(
                scale=scale,
                draw_annots=True,
                may_draw_forms=False,
                optimize_mode="print" if printing else None,
                extra_flags=FPDF_LCD_TEXT,
            )
            try:
                return np.asarray(bitmap.to_pil().convert("RGB")).copy()
            finally:
                bitmap.close()
        finally:
            page.close()


def _text_boxes(index, flags):
    # Top-down bands for the 12 pt Helvetica runs from the construction.
    if index == 0:
        yield 10, 148, 42, 24
    if flags == COMBO:
        yield 10, 56, 35, 24
    else:
        yield 10, 20, 42, 46


def _check_ink(image, index, scale, flags):
    for x, y, w, h in _text_boxes(index, flags):
        band = image[int(y * scale) : int((y + h) * scale), int(x * scale) : int((x + w) * scale)]
        assert np.any(band.max(axis=2) < 64)
    if index == 0:
        assert tuple(image[int(160 * scale), int(180 * scale)]) == (0, 0, 0)
        assert tuple(image[int(120 * scale), int(20 * scale)]) == (255, 255, 255)
    else:
        assert tuple(image[int(120 * scale), int(60 * scale)]) == (0, 0, 0)
    if flags == MULTI:
        for y in (27, 57):
            r, _, b = image[int(y * scale), int(130 * scale)]
            assert int(b) - int(r) > 60
        assert tuple(image[int(42 * scale), int(130 * scale)]) == (255, 255, 255)


@pytest.mark.parametrize(
    "old,new",
    [
        (b"5265616479", b"5265616478"),  # change one character of Ready
        (b"426c7565", b"426c7566"),  # change the choice on one page only
        (b"0 g 4 4 12 12 re f", b"1 g 4 4 12 12 re f"),  # erase the radio mark
        (b"0.08 0.32 0.64 rg", b"1.00 1.00 1.00 rg"),  # erase a list highlight
    ],
)
def test_one_altered_placement_rejected(old, new):
    data, answer = snapshot(MULTI)
    assert old in answer.data and len(old) == len(new)
    altered = replace(answer, data=answer.data.replace(old, new, 1))
    with pytest.raises(gate.VerificationError, match="selected artwork"):
        gate.verify_placements(data, altered)
