"""Constructed normal Off states with unselected names that vary by widget."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_explicit_off import BLUE, RED, buttons
from test_flatten_static import static


def unselected(*, radio=False, key=b"Light#20blue"):
    o = buttons(repeats=False, section=b"")
    o[10] = o[10].replace(b"/V /Off", b"")
    if radio:
        o[10] = o[10].replace(b"/Ff 0", b"/Ff 49152")
    o[11] = o[11].replace(b"Light#20blue", key)
    for n, on in [(11, key), (12, b"Light#20red")]:
        o[n] = o[n].replace(b"/AP << /N", b"/AP << /D << /Off 42 0 R /" + on + b" 40 0 R >> /N")
    return o


@pytest.mark.parametrize(
    "radio,key",
    [
        (False, b"Light#20blue"),
        (True, b"Bl#E9"),
        (True, b"Bl\xe9"),
        (True, b"Light#20bl#C3#A9"),
        (False, b"Bl#E9"),
    ],
)
def test_each_widget_keeps_its_own_normal_off_even_without_a_field_value(radio, key):
    o = unselected(radio=radio, key=key)
    result = static(o)
    assert result == static(o) and result.generated_appearances == ()
    assert result.static_loss.blank_widgets == 0
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        for page, commands in zip(copy.pages, [BLUE, RED], strict=True):
            assert page.Resources.XObject.PdfactsW1.read_bytes() == commands
            assert b"/PdfactsW1 Do Q" in page.Contents[-1].read_bytes()
    if not radio:
        for op in (
            p.FlattenForms(),
            p.FlattenForms(mode="strict"),
            p.FlattenForms(mode="compatible"),
        ):
            with pytest.raises(p.FlattenFailedError, match="incompatible checkbox states"):
                p.EditSession(build(o, 1)).add(op).apply()


@pytest.mark.parametrize(
    "n,old,new",
    [
        (10, b"/T (colour)", b"/DV /Off /T (colour)"),
        (10, b"/T (colour)", b"/DV /Light#20blue /T (colour)"),
        (10, b"/T (colour)", b"/V /Other /T (colour)"),
        (11, b"/AS /Off", b"/AS /Light#20blue"),
        (11, b"/AS /Off", b""),
        (11, b"/AS /Off", b"/V /Off /AS /Off"),
        (12, b"/Off 41 0 R", b""),
        (12, b"/Off 41 0 R", b"/Off 42 0 R"),
        (12, b"/Off 41 0 R", b"/Other 41 0 R"),
        (11, b"/Off 40 0 R", b"/Off 40 0 R /#4Fff 40 0 R"),
    ],
)
def test_absent_value_never_selects_or_repairs_a_state(n, old, new):
    o = unselected()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        static(o)


@pytest.mark.parametrize(
    "key", [b"Bl#00", b"Bl#0B", b"Bl#7F", b"Bl#01#E9", b"B#E9" + b"x" * 84, b"Bad#Z1#E9"]
)
def test_unused_key_still_needs_an_unambiguous_bounded_spelling(key):
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        static(unselected(radio=True, key=key))


@pytest.mark.parametrize(
    "n,old,new",
    [
        (11, b"/D << /Off 42 0 R /Bl#E9", b"/D << /Off 42 0 R /Other"),
        (11, b"/Bl#E9 42 0 R", b"/Bl#E9 40 0 R"),
        (11, b"/D << /Off 42 0 R", b"/D << /Off null"),
        (11, b"/AS /Off", b"/AS /Bl#E9"),
        (11, b"/AS /Off", b"/Other << /Bl#E9 1 >> /AS /Off"),
        (11, b"/AS /Off", b"/Other /Bl#E9 /AS /Off"),
        (12, b"/AS /Off", b"/Other << /Bl#E9 1 >> /AS /Off"),
        (1, b"/Pages", b"/Other << /Bl#E9 1 >> /Pages"),
    ],
)
def test_only_the_same_unused_key_in_checked_state_maps(n, old, new):
    o = unselected(radio=True, key=b"Bl#E9")
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        static(o)
