"""Field identity in synthetic forms, including packed and inherited names (#468)."""

import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_blank import paper
from test_flatten_forms import _pixel
from test_flatten_static import form, static
from test_flatten_static_blank import objects, packed, snapshot
from test_static_pipeline import nested, packed_form


def spelling(data):
    return b"<" + data.hex().encode() + b">"


@pytest.mark.parametrize("pack", [False, True])
@pytest.mark.parametrize("name", [b"North\x07side", b"North\r", b"North\x01side", b"North\x17side"])
def test_one_control_keeps_saved_art_and_independent_blank(name, pack):
    o = objects()
    o[5] = o[5].replace(b"(one)", spelling(name))
    data = packed(o) if pack else build(o, 1)
    with p.open(data) as document:
        assert p.widgets(document, 0)[0].field.name == name.decode("ascii")
    result = snapshot(data)
    assert result.static_loss.fields == 2
    assert result.static_loss.blank_widgets == 1
    assert len(result.removed_actions) == 3
    assert "North" not in repr(result)
    assert b"North" not in result.data
    assert not result.generated_appearances
    with p.open(result.data) as copy:
        assert p.fields(copy) == p.widgets(copy, 0) == ()
        pixels = copy.pages[0].render(pixel_format="rgb")
        assert _pixel(pixels, 20, 20) == (0, 0, 255)
        assert _pixel(pixels, 60, 20) == (0, 255, 255)


@pytest.mark.parametrize("pack", [False, True])
@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16-be", "utf-16-le"])
def test_shared_widgets_count_the_terminal_once(pack, encoding):
    name = "Area\tcode"
    encoded = name.encode(encoding)
    if encoding != "utf-8-sig":
        encoded = "\ufeff".encode(encoding) + encoded
    o = nested()
    o[12] = o[12].replace(b"(child)", spelling(encoded))
    data = packed_form(o) if pack else build(o, 1)
    with p.open(data) as doc:
        assert [w.field.name for w in p.widgets(doc, 0)][:2] == ["ancestor." + name] * 2
    result = snapshot(data)
    assert result.static_loss.fields == 2
    assert result.static_loss.widgets == 3
    assert result.static_loss.blank_widgets == 2
    assert "Area" not in repr(result)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("a", "b"),
    [
        (b"A\x07B", b"A\x07B"),
        (b"A\x07B", b"AB"),
        (b"A\x07B", b"A B"),
        (b"A\x07B", b"A"),
        (b"A\x07B", b"A\rC"),
        (b"Ab\nC", b"A\tb"),
        (b" A\n", b"A"),
        (b"A\x07B", b" AB "),
        (b"A\x07B", b"\xfe\xff\0A\0B"),
    ],
)
def test_collisions_including_across_spellings_refuse_before_write(a, b, reverse):
    o = objects()
    if reverse:
        a, b = b, a
    o[5] = o[5].replace(b"(one)", spelling(a))
    o[6] = o[6].replace(b"(two)", spelling(b))
    with pytest.raises(p.FlattenFailedError, match="ambiguous names in static copy"):
        static(o)


@pytest.mark.parametrize(
    "name",
    [
        b"\x07B",
        b" \x07B",
        b"\x07",
        b"A\x07B\x07",
        b"A\0B",
        b"A\x7fB",
        b"A\xadB",
        b"\xef\xbb\xbfA\xffB",
        b"\xfe\xff\0A\0\x18",
        b"\xfe\xff\0A\x20\x0b",
    ],
)
def test_missing_identity_or_other_nonprinting_character(name):
    o = form(False)
    o[5] = o[5].replace(b"(one)", spelling(name))
    with pytest.raises(p.FlattenFailedError, match="ambiguous names in static copy"):
        static(o)


@pytest.mark.parametrize(
    ("parent", "child"), [(b"Root\tX", b"leaf"), (b"", b"A\tB"), (b"Root", b"\tB")]
)
def test_ancestor_cannot_hide_a_bad_component(parent, child):
    o = nested()
    o[13] = o[13].replace(b"(ancestor)", spelling(parent))
    o[12] = o[12].replace(b"(child)", spelling(child))
    with pytest.raises(p.FlattenFailedError, match="ambiguous names in static copy"):
        static(o)


def test_printable_only_names_still_use_exact_spelling():
    o = form(False)
    o[6] = o[6].replace(b"(two)", b"(one )")
    assert static(o).static_loss.fields == 2


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_ordinary_blank_modes_still_refuse_controls(mode):
    o = paper()
    o[5] = o[5].replace(b"(optional)", b"(opt\\007ional)")
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError, match="ambiguous names on a form with blank text"):
        p.EditSession(build(o, 1)).add(op).apply()


def test_truncated_component_with_a_literal_space_keeps_its_qualified_identity():
    o = nested()
    o[12] = o[12].replace(b"(child)", b"( \\007child)")
    o[14] = o[14].replace(b"(choice)", b"( \\007choice) /Parent 25 0 R")
    o[1] = o[1].replace(b"13 0 R 14 0 R", b"13 0 R 25 0 R")
    o[25] = b"<< /T (other) /Kids [14 0 R] >>"
    assert static(o).static_loss.fields == 2
    o[25] = o[25].replace(b"(other)", b"(ancestor)")
    with pytest.raises(p.FlattenFailedError, match="ambiguous names in static copy"):
        static(o)
