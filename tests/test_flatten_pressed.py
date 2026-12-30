"""Normal and pressed checkbox drawings from construction (#379)."""

import io
import zlib

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_blank import BOX, paper
from test_flatten_detail import refusal
from test_flatten_forms import _flat, _pixel, _shown

DOWN = b"/D << /Off 11 0 R >>"
PRESSED = b"1 1 0 rg 0 0 20 20 re f"
MESSAGE = "no verified normal appearance at input page 0, annotation 2"
MISSING = MESSAGE + " (checkbox /AS /Off has no matching normal state)"
NOTE = " (the readable pressed Off stream cannot replace normal artwork)"


def pressed(extra=DOWN, *, normal=False):
    """Cyan page, red On, optional blue Off, yellow pressed Off."""
    o = paper()
    o[6] = o[6].replace(b"/V /Done /AS /Done", b"/V /Off /AS /Off")
    if not normal:
        o[6] = o[6].replace(b"/Off 8 0 R", b"")
    o[6] = o[6].replace(b"/AP <<", b"/AP << " + extra + b" ")
    o[11] = stream(PRESSED, BOX)
    return o


def test_pressed_off_is_not_a_blank_normal_appearance():
    o = pressed()
    data = build(o, 1)
    assert _shown(data).getpixel((90, 40)) == (0, 255, 255)
    assert refusal(o) == MISSING + NOTE
    o[11] = stream(b"", BOX)
    assert refusal(o) == MISSING + NOTE


def test_decoded_pressed_name_with_several_states():
    o = pressed(b"/D << /Done 8 0 R /O#66f 11 0 R >>")
    assert refusal(o) == MISSING + NOTE


def test_pressed_off_is_never_used_for_the_valid_normal_state():
    data = build(pressed(normal=True), 1)
    assert _shown(data).getpixel((90, 40)) == (0, 0, 255)
    result = _flat(data)
    with p.open(result) as doc, q.open(io.BytesIO(result)) as saved:
        assert _pixel(doc.pages[0].render(pixel_format="rgb"), 90, 20) == (0, 0, 255)
        assert not p.widgets(doc, 0)
        art = saved.pages[0].Resources.XObject.PdfactsW0
        assert art.read_bytes() == b"0 0 1 rg 0 0 20 20 re f"
        assert PRESSED not in result


@pytest.mark.parametrize(
    "extra",
    [
        b"",
        b"/D << >>",
        b"/D 11 0 R",
        b"/D << /Off null >>",
        b"/D << /Off 99 0 R >>",
        b"/D << /Off (private) >>",
        b"/D << /Off 5 0 R >>",
        b"/D << /Other 11 0 R >>",
        b"/D << /off 11 0 R >>",
        b"/R << /Off 11 0 R >>",
        b"/D << /Done 11 0 R >> /R << /Off 11 0 R >>",
    ],
)
def test_no_note_without_this_exact_down_state(extra):
    assert refusal(pressed(extra)) == MISSING


@pytest.mark.parametrize(
    "payload,settings",
    [
        (b"broken", b"/Filter /FlateDecode"),
        (PRESSED, b"/Filter /Bogus"),
        (PRESSED, b"/F (private)"),
        (zlib.compress(b" " * (8 * 1024 * 1024)), b"/Filter /FlateDecode"),
    ],
    ids=["damaged", "unknown-filter", "external", "exceeds-page-budget"],
)
def test_failed_or_unread_stream_is_not_evidence(payload, settings):
    o = pressed()
    o[11] = stream(payload, BOX + b" " + settings)
    assert refusal(o) == MISSING


def test_another_checkbox_has_its_own_down_state():
    o = pressed(b"")
    o[5] = (
        pressed(normal=True)[6]
        .replace(b"80 10 100 30", b"10 10 30 30")
        .replace(b"(mark)", b"(other)")
    )
    assert refusal(o) == MISSING


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/AS /Off", b"/AS (Off)"),
        (b"/AS /Off", b""),
        (b"/AS /Off", b"/AS /Else"),
        (b"/FT /Btn", b"/FT /Btn /Ff 32768"),
        (b"/N << /Done 7 0 R  >>", b"/N 4"),
        (b"/Done 7 0 R", b"/Done 7 0 R /Off 123"),
    ],
)
def test_existing_explicit_checkbox_missing_match_is_required(old, new):
    o = pressed()
    assert old in o[6]
    o[6] = o[6].replace(old, new)
    assert refusal(o) == MESSAGE


def test_nonempty_text_with_an_off_state_is_not_a_checkbox():
    o = pressed()
    o[6] = o[6].replace(b"/FT /Btn", b"/FT /Tx").replace(b"/V /Off", b"/V (text)")
    assert refusal(o) == MESSAGE


def test_one_bounded_read_even_with_shared_streams(monkeypatch):
    from pdfacts.forms.edit import flatten

    calls = []
    read = flatten.appearances

    def counted(doc, index, limit):
        calls.append((index, limit))
        return read(doc, index, limit)

    monkeypatch.setattr(flatten, "appearances", counted)
    assert refusal(pressed(b"/D << /Off 7 0 R >>")) == MISSING + NOTE
    assert calls == [(0, 8 * 1024 * 1024)]
