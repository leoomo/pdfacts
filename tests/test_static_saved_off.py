"""Constructed normal Off states with unselected names that vary by widget."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_explicit_off import ART, BLUE, RED, buttons
from test_flatten_static import static
from test_flatten_static_blank import objects, packed, snapshot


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


def test_unselected_state_name_bounds_apply_before_and_after_decoding():
    o = unselected(radio=True, key=b"#E9" * 84 + b"A")
    assert static(o).static_loss is not None
    with pytest.raises(p.FlattenFailedError):
        static(unselected(radio=True, key=b"#E9" * 85))


@pytest.mark.parametrize("extra", [b"", b"/V /Off", b"/DV /Off", b"/V /Light#20blue"])
def test_a_parent_prevents_the_local_absence_proof(extra):
    o = unselected()
    o[1] = o[1].replace(b"[10 0 R]", b"[45 0 R]")
    o[45] = b"<< /T (root) /Kids [10 0 R] " + extra + b" >>"
    o[10] = o[10].replace(b"/T (colour)", b"/Parent 45 0 R /T (colour)")
    with pytest.raises(p.FlattenFailedError):
        static(o)


@pytest.mark.parametrize("role", [b"/N", b"/D", b"/R"])
def test_inconsistent_target_or_indirect_dictionary_is_not_a_checked_key(role):
    o = unselected(radio=True, key=b"Bl#E9")
    o[45] = b"<< /Off 40 0 R /Bl#E9 42 0 R >>"
    if role == b"/R":
        o[11] = o[11].replace(b"/AP <<", b"/AP << /R 45 0 R")
    else:
        start = o[11].index(role + b" <<")
        end = o[11].index(b">>", start) + 2
        o[11] = o[11][:start] + role + b" 45 0 R" + o[11][end:]
    with pytest.raises(p.FlattenFailedError):
        static(o)


def test_packed_normal_keys_match_by_bytes_in_each_map():
    o = objects()
    o[16] = stream(RED, ART)
    o[6] = (
        b"<< /T (colour) /FT /Btn /F 4 /Subtype /Widget /Rect [50 10 70 30] /AS /Off "
        b"/AP << /N << /Off 16 0 R /Bl#E9 17 0 R >> "
        b"/R << /Off 17 0 R /Bl\xe9 16 0 R >> >> >>"
    )
    result = snapshot(packed(o))
    with q.open(io.BytesIO(result.data)) as copy:
        assert copy.pages[0].Resources.XObject.PdfactsW1.read_bytes() == RED
    o[6] = o[6].replace(b"/Bl\xe9", b"/Bl#C3#A9")
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o))
