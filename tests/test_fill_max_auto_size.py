"""The caller-supplied ceiling for the automatic text size (#655).

Every expected Tf size comes from the construction: the box, the border,
the font metrics and the text, and the operand is compared exactly. The
derivations: Helvetica's W is 944/1000 em wide and its font box spans
(931 + 225) / 1000 em; a single line reserves 0.1 unit for the fit
allowance and 2 times max(166/1000, 0.2) = 0.4 em for side bearings, and
no border is painted for a widget without one, so the width bound for "W"
repeated n times in a box of width w is (w - 0.1) / (0.944 * n + 0.4) and
the height bound (24 - 0.1) / 1.156, about 20.67, which never binds below
the 12-unit default. The multiline rooms are Courier's: inner width times
1000, divided by the size in millionths, less 400. The stored ceiling is
the one every writer uses, rounded down to thousandths at construction.
"""

import math
import re
from fractions import Fraction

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


def _tfs(data):
    """Every size the stream sets for /Body, exactly as written."""
    return re.findall(rb"/Body ([\d.]+) Tf", data)


def test_without_the_bound_short_text_is_written_at_twelve():
    """219.9 / (0.944 * 6 + 0.4) = 36.26: only the 12-unit rule binds."""
    data = _write(_file(), "WWWWWW")
    assert _tfs(_single(data)) == [b"12"]


def test_the_bound_replaces_twelve():
    data = _write(_file(), "WWWWWW", max_auto_size=11)
    assert _tfs(_single(data)) == [b"11"]


def test_the_bound_never_enlarges():
    """217.361 / (0.944 * 35 + 0.4) = 6.50003: the fit binds below the
    ceiling of 8, and stays at 6.5."""
    data = _write(_file(rect=b"[10 8 227.461 32]"), "W" * 35, max_auto_size=8)
    assert _tfs(_single(data)) == [b"6.5"]


def test_text_that_fits_only_below_the_floor_fails():
    """219.9 / (0.944 * 60 + 0.4) = 3.855: no ceiling can rescue it."""
    with pytest.raises(p.FillFailedError):
        _write(_file(), "W" * 60, max_auto_size=8)


def test_an_explicit_size_ignores_the_bound():
    data = _write(_file(da=b"/Body 14 Tf 0 g"), "WWWWWW", max_auto_size=11)
    assert _tfs(_single(data)) == [b"14"]


def test_a_multiline_field_respects_the_bound():
    """Ten Courier digits take 6 em: in the 80 by 40 box one row fits at
    11 (room 6863 thousandths) as at 12 (6258)."""
    data = _write(_multiline_form(80, 40, size=0), "1234567890", max_auto_size=11)
    assert _tfs(_commands(data)) == [b"11"]


def test_a_multiline_search_finds_the_largest_fit_below_the_ceiling():
    """In the 44 by 18 box the ceiling does not fit: at 8 the room is
    43900000000 // 8000000 - 400 = 5087 thousandths, so ten digits wrap
    over two rows, and their height (1055 + 1200) * 8000000 = 18.04e9
    exceeds the inner 17.9e9. The search walks down to 7.937, where two
    rows stand (room 43900000000 // 7937000 - 400 = 5131, so eight digits
    and two) and (1055 + 1200) * 7937000 = 17.899e9 fits; at 7.938 the
    height is 17.901e9 and fails. Nothing above fits: one row needs the
    6000 of the row, which ends at 6.859."""
    data = _write(_multiline_form(44, 18, size=0), "1234567890", max_auto_size=8)
    assert _tfs(_commands(data)) == [b"7.937"]


def test_a_combo_label_respects_the_bound():
    """The label "Red" takes 1.834 em; the dropdown leaves 132 of the 150
    units, so the width bound is 131.9 / 2.234 = 59.04 and the ceiling
    binds."""
    data = _write(build(_choice_form(da=b"/Body 0 Tf"), 1), ITEMS[0], ref=REF, max_auto_size=8)
    with p.open(data) as doc:
        rows = p.appearances(doc, 0, 65536)
        widget = p.widgets(doc, 0)[-1]
        (row,) = [a for a in rows if a.annotation == widget.ref]
    assert _tfs(row.data) == [b"8"]


def test_a_list_respects_the_bound():
    """The list of Red, Green and Blue in the 150 by 60 box: the widest
    label Green takes 2.779 em (G 778, r 333, e 556, e 556, n 556), so the
    width bound is 149.9 / 3.179 = 47.15 and the height bound
    59.9 / 1.256 = 47.69 for the one selected row; the ceiling binds."""
    data = _write(
        build(_choice_form(flags=0, da=b"/Body 0 Tf"), 1), ITEMS[0], ref=REF, max_auto_size=7.25
    )
    with p.open(data) as doc:
        rows = p.appearances(doc, 0, 65536)
        widget = p.widgets(doc, 0)[-1]
        (row,) = [a for a in rows if a.annotation == widget.ref]
    assert _tfs(row.data) == [b"7.25"]


def _label_row(data):
    """The appearance of the last widget of the page (the choice label)."""
    with p.open(data) as doc:
        rows = p.appearances(doc, 0, 65536)
        widget = p.widgets(doc, 0)[-1]
        (row,) = [a for a in rows if a.annotation == widget.ref]
    return row.data


@pytest.mark.parametrize(
    ("ceiling", "written"),
    [(8.12, b"8.12"), (4.02, b"4.02"), (8.03, b"8.03")],
)
@pytest.mark.parametrize("multiline", [False, True])
def test_an_exact_thousandth_ceiling_stays_exact(multiline, ceiling, written):
    """8.12, 4.02 and 8.03 are exact thousandths whose doubles sit a hair
    low (8.12 * 1000 is 8119.999999999999): the stored ceiling is the
    exact thousandth, and every writer writes it. The 80 by 40 multiline
    box fits the ceiling, so it is the ceiling that is written."""
    if multiline:
        data = _write(_multiline_form(80, 40, size=0), "1234567890", max_auto_size=ceiling)
        assert _tfs(_commands(data)) == [written]
    else:
        data = _write(_file(), "WWWWWW", max_auto_size=ceiling)
        assert _tfs(_single(data)) == [written]


@pytest.mark.parametrize(
    ("x1", "written"),
    [(26.105696, b"11.908"), (26.115104, b"11.915"), (26.148704, b"11.94")],
)
def test_a_fit_just_below_a_thousandth_stays_byte_identical(x1, written):
    """No ceiling. The box is x1 - 10 wide, and the width bound times 1000
    lands a hair below a whole thousandth (16.005696 / 1.344 * 1000 is
    11908.999999999998): the size is the floor of it, exactly as the
    default rule has always written, and the fill is not refused."""
    data = _write(_file(rect=(f"[10 8 {x1} 32]").encode()), "W")
    assert _tfs(_single(data)) == [written]


@pytest.mark.parametrize("ceiling", [8.12, 4.02, 8.03])
def test_an_exact_thousandth_ceiling_for_a_combo(ceiling):
    data = _write(
        build(_choice_form(da=b"/Body 0 Tf"), 1), ITEMS[0], ref=REF, max_auto_size=ceiling
    )
    assert _tfs(_label_row(data)) == [str(ceiling).encode()]


def test_an_exact_thousandth_ceiling_for_a_list():
    """The list fit binds at 47.15, above the stored 8.12, so the ceiling
    is written."""
    data = _write(
        build(_choice_form(flags=0, da=b"/Body 0 Tf"), 1),
        ITEMS[0],
        ref=REF,
        max_auto_size=8.12,
    )
    assert _tfs(_label_row(data)) == [b"8.12"]


def test_a_ceiling_beyond_a_float_raises_value_error():
    """A huge int or Fraction is a real number a float cannot hold: the
    issue asks for ValueError, not OverflowError."""
    with pytest.raises(
        ValueError, match="max_auto_size is a ceiling for the automatic fit, from 4 through 12"
    ):
        p.Fill(REF_, "WW", max_auto_size=10**400)
    with pytest.raises(
        ValueError, match="max_auto_size is a ceiling for the automatic fit, from 4 through 12"
    ):
        p.Fill(REF_, "WW", max_auto_size=Fraction(10, 3) ** 400)


def test_ceilings_are_compared_after_the_rounding():
    """8.1234 and 8.1239 both store 8.123: the requests agree and the
    session applies."""
    data = _file()
    p.EditSession(data).add(p.Fill(REF_, "WW", max_auto_size=8.1234)).add(
        p.Fill(REF_, "WW", max_auto_size=8.1239)
    ).apply()


def test_a_fractional_ceiling_is_rounded_down_single_line():
    """The single-line writer floors min(ceiling, available) itself."""
    data = _write(_file(), "WWWWWW", max_auto_size=11.5555)
    assert _tfs(_single(data)) == [b"11.555"]


def test_a_fractional_ceiling_is_rounded_down_multiline():
    """The multiline writer tries the ceiling itself first: it must use the
    stored 11.555, not the given 11.5555."""
    data = _write(_multiline_form(80, 40, size=0), "1234567890", max_auto_size=11.5555)
    assert _tfs(_commands(data)) == [b"11.555"]


def test_a_fractional_ceiling_is_rounded_down_combo():
    data = _write(build(_choice_form(da=b"/Body 0 Tf"), 1), ITEMS[0], ref=REF, max_auto_size=7.9999)
    assert _tfs(_label_row(data)) == [b"7.999"]


def test_a_fractional_ceiling_is_rounded_down_list():
    """The list of Red, Green and Blue with a ceiling of 7.9999: the fit
    binds at 47.15, so the written size is the stored 7.999."""
    data = _write(
        build(_choice_form(flags=0, da=b"/Body 0 Tf"), 1),
        ITEMS[0],
        ref=REF,
        max_auto_size=7.9999,
    )
    assert _tfs(_label_row(data)) == [b"7.999"]


def test_the_saved_declaration_still_says_size_zero():
    data = _write(_file(), "WWWWWW", max_auto_size=11)
    assert b"/Body 0 Tf 0 g" in data


def test_a_fraction_ceiling_is_a_real_number():
    """A Fraction is a real number: 23/2 is accepted and stored as 11.5."""
    fill = p.Fill(REF_, "WW", max_auto_size=Fraction(23, 2))
    assert fill.max_auto_size == 11.5


def test_repr_shows_the_ceiling():
    assert "max_auto_size=11.0" in repr(p.Fill(REF_, "WW", max_auto_size=11))


@pytest.mark.parametrize("ceiling", ["11", b"11", object()])
def test_a_ceiling_that_is_no_real_number_refuses(ceiling):
    with pytest.raises(TypeError, match="max_auto_size must be a real number or None"):
        p.Fill(REF_, "WW", max_auto_size=ceiling)


def test_a_bool_ceiling_refuses():
    with pytest.raises(TypeError, match="max_auto_size must be a real number or None"):
        p.Fill(REF_, "WW", max_auto_size=True)


@pytest.mark.parametrize("ceiling", [13, 3.9, 4 - 1e-9, 12 + 1e-9, math.nan, math.inf, -math.inf])
def test_a_ceiling_out_of_range_or_not_finite_refuses(ceiling):
    with pytest.raises(
        ValueError, match="max_auto_size is a ceiling for the automatic fit, from 4 through 12"
    ):
        p.Fill(REF_, "WW", max_auto_size=ceiling)


def test_a_ceiling_with_a_boolean_value_or_a_radio_name_refuses():
    with pytest.raises(TypeError, match="max_auto_size applies to text and choice labels"):
        p.Fill(REF_, True, max_auto_size=11)
    with pytest.raises(TypeError, match="max_auto_size applies to text and choice labels"):
        p.Fill(REF_, decode_name(b"X"), max_auto_size=11)


def test_a_ceiling_is_accepted_for_a_choice_and_a_bool_ceiling_is_not():
    p.Fill(REF_, ITEMS[0], max_auto_size=8)
    with pytest.raises(TypeError, match="max_auto_size must be a real number or None"):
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


@pytest.mark.parametrize(
    ("cap", "expected"),
    [
        (math.nextafter(11.0, 0.0), 10.999),
        (10.9999999999, 10.999),
        (Fraction(11) - Fraction(1, 10**18), 10.999),
        (math.nextafter(8.12, 0.0), 8.119),
        (4, 4.0),
        (12, 12.0),
        (8.12, 8.12),
        (4.02, 4.02),
        (8.03, 8.03),
        (Fraction(17, 2), 8.5),
    ],
)
def test_floor_grid(cap, expected):
    value = p.Fill(REF_, "W", max_auto_size=cap).max_auto_size
    assert type(value) is float and value == expected


@pytest.mark.parametrize("cap", [4 - Fraction(1, 10**18), 12 + Fraction(1, 10**18)])
def test_exact_range(cap):
    with pytest.raises(ValueError):
        p.Fill(REF_, "W", max_auto_size=cap)


@pytest.mark.parametrize(
    "cap", [math.nextafter(11.0, 0.0), 10.9999999999, Fraction(11) - Fraction(1, 10**18)]
)
def test_all_writers_floor_below_eleven(cap):
    for data, value, ref, commands in [
        (_file(), "W", REF_, _single),
        (_multiline_form(80, 40, size=0), "W", REF_, _commands),
        (build(_choice_form(da=b"/Body 0 Tf"), 1), ITEMS[0], REF, _label_row),
        (build(_choice_form(flags=0, da=b"/Body 0 Tf"), 1), ITEMS[0], REF, _label_row),
    ]:
        result = _write(data, value, ref=ref, max_auto_size=cap)
        assert _tfs(commands(result)) == [b"10.999"]
        assert b"/Body 0 Tf" in result


@pytest.mark.parametrize("reverse", [False, True])
def test_duplicate_grid_requests(reverse):
    def pair(a, b):
        session = p.EditSession(_file())
        for size in (b, a) if reverse else (a, b):
            session.add(p.Fill(REF_, "W", max_auto_size=size))
        return session.apply()

    assert _tfs(_single(pair(8.1234, 8.1239).data)) == [b"8.123"]
    with pytest.raises(p.FillFailedError):
        pair(math.nextafter(11.0, 0.0), 11.0)
