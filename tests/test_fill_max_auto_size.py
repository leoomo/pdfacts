"""The caller-supplied ceiling for the automatic text size (#655).

Every expected Tf size comes from the construction: the box, the border,
the font metrics and the text. Helvetica's W is 944/1000 em wide and its
font box spans (931 + 225) / 1000 em; a single line reserves 0.1 unit for
the fit allowance and 2 times max(166/1000, 0.2) = 0.4 em for side
bearings, and no border is painted for a widget without one. With no
existing appearance and neither /MK colour the border is 0, so the width
bound for "W" repeated n times in a box of width w is
(w - 0.1) / (0.944 * n + 0.4) and the height bound (24 - 0.1) / 1.156,
about 20.67, which never binds below the 12-unit default.
"""

import math

import pytest

import pdfacts as p
from pdfacts.core.strings import decode_name
from synthetic.builder import build
from test_fill_choices import ITEMS, REF
from test_fill_choices import _form as _choice_form
from test_fill_multiline import _commands
from test_fill_multiline import _form as _multiline_form
from test_fill_text import FONT

REF_ = p.FieldRef(object_number=20, generation=0, path=None)


def _file(rect=b"[10 8 230 32]", da=b"/Body 0 Tf 0 g"):
    """One 220 by 24 Helvetica text field with the given declaration."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [20 0 R]"
        b" /DR << /Font << /Body 60 0 R >> >> /DA (" + da + b") >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 40] /Resources << >>"
        b" /Annots [20 0 R] >>",
        4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 40] /Resources << >> /Annots [] >>",
        20: b"<< /FT /Tx /T (town) /V (Old) /Type /Annot /Subtype /Widget /Rect "
        + rect
        + b" /F 4 >>",
        60: FONT,
    }
    return build(objects, 1)


def _write(data, value, ref=REF_, **kwargs):
    return p.EditSession(data).add(p.Fill(ref, value, **kwargs)).apply().data


def _single(data):
    with p.open(data) as doc:
        row = p.appearances(doc, 0, 65536)[0]
        return row.data


def test_without_the_bound_short_text_is_written_at_twelve():
    """219.9 / (0.944 * 6 + 0.4) = 36.26: only the 12-unit rule binds."""
    data = _write(_file(), "WWWWWW")
    assert b"12 Tf" in _single(data)


def test_the_bound_replaces_twelve():
    data = _write(_file(), "WWWWWW", max_auto_size=11)
    assert b"11 Tf" in _single(data)
    assert b"12 Tf" not in _single(data)


def test_the_bound_never_enlarges():
    """217.361 / (0.944 * 35 + 0.4) = 6.50003: the fit binds below the
    ceiling of 8, and stays at 6.5."""
    data = _write(_file(rect=b"[10 8 227.461 32]"), "W" * 35, max_auto_size=8)
    assert b"6.5 Tf" in _single(data)


def test_text_that_fits_only_below_the_floor_fails():
    """219.9 / (0.944 * 60 + 0.4) = 3.855: no ceiling can rescue it."""
    with pytest.raises(p.FillFailedError):
        _write(_file(), "W" * 60, max_auto_size=8)


def test_an_explicit_size_ignores_the_bound():
    data = _write(_file(da=b"/Body 14 Tf 0 g"), "WWWWWW", max_auto_size=11)
    assert b"14 Tf" in _single(data)


def test_a_multiline_field_respects_the_bound():
    """Ten Courier digits take 6 em: in the 80 by 40 box one row fits at
    11 (room 6863 thousandths) as at 12 (6258)."""
    data = _write(_multiline_form(80, 40, size=0), "1234567890", max_auto_size=11)
    assert b"11 Tf" in _commands(data)
    assert b"12 Tf" not in _commands(data)


def test_a_combo_label_respects_the_bound():
    """The label "Red" takes 1.834 em; the dropdown leaves 132 of the 150
    units, so the width bound is 131.9 / 2.234 = 59.04 and the ceiling
    binds."""
    data = _write(build(_choice_form(da=b"/Body 0 Tf"), 1), ITEMS[0], ref=REF, max_auto_size=8)
    with p.open(data) as doc:
        rows = p.appearances(doc, 0, 65536)
        widget = p.widgets(doc, 0)[-1]
        (row,) = [a for a in rows if a.annotation == widget.ref]
    assert b"8 Tf" in row.data
    assert b"12 Tf" not in row.data


def test_the_saved_declaration_still_says_size_zero():
    data = _write(_file(), "WWWWWW", max_auto_size=11)
    assert b"/Body 0 Tf 0 g" in data


@pytest.mark.parametrize("ceiling", ["11", b"11", object()])
def test_a_ceiling_that_is_no_real_number_refuses(ceiling):
    with pytest.raises(TypeError):
        p.Fill(REF_, "WW", max_auto_size=ceiling)


def test_a_bool_ceiling_refuses():
    with pytest.raises(TypeError):
        p.Fill(REF_, "WW", max_auto_size=True)


@pytest.mark.parametrize("ceiling", [13, 3.9, 4 - 1e-9, 12 + 1e-9, math.nan, math.inf, -math.inf])
def test_a_ceiling_out_of_range_or_not_finite_refuses(ceiling):
    with pytest.raises(ValueError):
        p.Fill(REF_, "WW", max_auto_size=ceiling)


def test_a_ceiling_with_a_boolean_value_or_a_radio_name_refuses():
    with pytest.raises(TypeError):
        p.Fill(REF_, True, max_auto_size=11)
    with pytest.raises(TypeError):
        p.Fill(REF_, decode_name(b"X"), max_auto_size=11)


def test_a_ceiling_is_accepted_for_a_choice_and_a_bool_ceiling_is_not():
    p.Fill(REF_, ITEMS[0], max_auto_size=8)
    with pytest.raises(TypeError):
        p.Fill(REF_, ITEMS[0], max_auto_size=True)


def test_conflicting_ceilings_fail_for_one_field():
    data = _file()
    session = (
        p.EditSession(data)
        .add(p.Fill(REF_, "WW", max_auto_size=11))
        .add(p.Fill(REF_, "WW", max_auto_size=8))
    )
    with pytest.raises(p.FillFailedError):
        session.apply()
    # Agreement applies the session.
    p.EditSession(data).add(p.Fill(REF_, "WW", max_auto_size=11)).add(
        p.Fill(REF_, "WW", max_auto_size=11)
    ).apply()
