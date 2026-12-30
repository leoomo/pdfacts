"""Synthetic terminal text fields with redundant widget declarations (#432)."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, build_with_object_stream
from test_flatten_forms import _pixel
from test_flatten_static import BLUE, FIRST, form
from test_flatten_static_blank import snapshot
from test_static_appearances import marker


def siblings(kind="art", extra=b"/FT /Tx /Ff 2 /Q 0"):
    o = form(False)
    o[1] = o[1].replace(b"[6 0 R 5 0 R]", b"[13 0 R]")
    o[13] = b"<< /T (group) /Kids [12 0 R] >>"
    o[12] = b"<< /Parent 13 0 R /T (name) /FT /Tx /Ff 2 /Kids [6 0 R 5 0 R] >>"
    for n in (5, 6):
        part = extra if n == 5 else b""
        o[n] = b"<< /Parent 12 0 R " + part + b" /Subtype" + o[n].split(b"/Subtype")[1]
        if kind == "blank":
            o[n] = o[n].split(b"/AP")[0] + b">>"
            del o[n + 2]
    if kind == "marker":
        o[7] = marker(resources=b"/Resources << >>")
    # The packed builder reserves 7 and 8.
    if kind != "blank":
        for n in (5, 6):
            o[n + 10] = o.pop(n + 2)
            o[n] = o[n].replace(b"/N %d " % (n + 2), b"/N %d " % (n + 10))
    return o


def encode(o, packed):
    if not packed:
        return build(o, 1)
    o = o.copy()
    rows = [(n, o.pop(n)) for n in (5, 13, 12, 6)]
    return build_with_object_stream(
        o, rows, {n: i for i, (n, _) in enumerate(rows)}, 1, deflate=True
    )


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("kind", ["art", "blank", "marker"])
@pytest.mark.parametrize("extra", [b"/FT /Tx", b"/Ff 2", b"/Q 0", b"/FT /Tx /Ff 2 /Q 0"])
def test_one_field_with_two_widgets_in_reverse_order(packed, kind, extra):
    o = siblings(kind, extra)
    data = encode(o, packed)
    answer = snapshot(data)
    assert answer == snapshot(data)
    assert encode(o, packed) == data
    assert answer.static_loss == p.StaticLoss(
        fields=1,
        widgets=2,
        blank_widgets=2 if kind == "blank" else 0,
        alternate_names=0,
        unlinked_widgets=0,
        field_actions=(),
        normalized_markers=(FIRST,) if kind == "marker" else (),
    )
    assert answer.removed_actions == answer.generated_appearances == answer.warnings == ()
    with p.open(answer.data) as copy:
        assert p.fields(copy) == p.widgets(copy, 0) == ()
        page = copy.pages[0]
        assert (page.geometry.width, page.geometry.height) == (100, 50)
        image = page.render(pixel_format="rgb")
        assert _pixel(image, 20, 20) == ((0, 0, 255) if kind == "art" else (255, 255, 255))
        assert _pixel(image, 60, 20) == (255, 255, 255)
    with q.open(io.BytesIO(answer.data), attempt_recovery=False) as copy:
        page = copy.pages[0].obj
        assert "/Annots" not in page and "/AcroForm" not in copy.Root
        if kind == "art":
            assert page.Resources.XObject.PdfactsW0.read_bytes() == BLUE
        assert not copy.get_warnings()


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "n,old,new",
    [
        (5, b"/FT /Tx", b"/FT /Ch"),
        (5, b"/FT /Tx", b"/FT 18 0 R"),
        (5, b"/FT /Tx", b"/FT null"),
        (5, b"/Ff 2", b"/Ff 0"),
        (5, b"/Ff 2", b"/Ff 2.0"),
        (5, b"/Ff 2", b"/Ff 2 /Ff 2"),
        (5, b"/Q 0", b"/Q 1"),
        (5, b"/Q 0", b"/Q 0.0"),
        (5, b"/Q 0", b"/Q 19 0 R"),
        (5, b"/Q 0", b"/Q null"),
        (5, b"/Q 0", b"/Q false"),
        (5, b"/Q 0", b"/Q 0 /Q 0"),
        (5, b"/Q 0", b"/V ()"),
        (5, b"/Q 0", b"/DV ()"),
        (5, b"/Q 0", b"/Opt []"),
        (6, b"/F 4", b"/F 4 /Ff 1"),
        (6, b"/F 4", b"/F 4 /V (other)"),
        (1, b"/Fields", b"/Q 2 /Fields"),
        (13, b"/Kids", b"/Q 2 /Kids"),
        (12, b"/Kids", b"/Q 1 /Kids"),
        (12, b"/Ff 2", b""),
        (12, b"/Ff 2", b"/Ff 2.0"),
        (12, b"/Ff 2", b"/Ff 20 0 R"),
        (12, b"/FT /Tx", b"/FT /Ch"),
        (12, b"/FT /Tx", b"/FT 18 0 R"),
        (5, b"/Parent 12", b"/Parent 13"),
        (12, b"[6 0 R 5 0 R]", b"[5 0 R 5 0 R]"),
    ],
)
def test_conflicts_hidden_values_and_other_field_keys_fail(packed, n, old, new):
    o = siblings()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    o.update({18: b"/Tx", 19: b"0", 20: b"2"})
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, packed))


@pytest.mark.parametrize("key", [b"/FT /Tx", b"/Ff 2"])
def test_a_grandparent_cannot_supply_a_missing_literal(key):
    o = siblings(extra=key)
    o[12] = o[12].replace(key, b"")
    o[13] = o[13].replace(b"/Kids", key + b" /Kids")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("kind", ["blank", "marker"])
def test_repetition_does_not_hide_an_ancestor_value(kind):
    o = siblings(kind)
    o[13] = o[13].replace(b"/Kids", b"/V (nonempty) /Kids")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "operation",
    [p.FlattenForms(), p.FlattenForms(mode="strict"), p.FlattenForms(mode="compatible")],
)
def test_other_modes_still_reject_repeated_text_declarations(operation):
    with pytest.raises(p.FlattenFailedError, match="inconsistent field widget ownership"):
        p.EditSession(build(siblings(), 1)).add(operation).apply()


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("extra", [b"/Q 0", b"/FT /Tx /Ff 0", b"/Ff 0"])
def test_absent_flags_cannot_supply_zero_and_a_choice_is_not_text(packed, extra):
    o = siblings(extra=extra)
    o[12] = o[12].replace(b"/Ff 2", b"")
    if extra == b"/Q 0":
        o[12] = o[12].replace(b"/FT /Tx", b"/FT /Ch /Opt [(Green)]")
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, packed))


@pytest.mark.parametrize("packed", [False, True])
def test_both_siblings_can_repeat_independent_subsets(packed):
    o = siblings(extra=b"/Ff 2")
    o[6] = o[6].replace(b"/F 4", b"/FT /Tx /Q 0 /F 4")
    result = snapshot(encode(o, packed))
    assert result.static_loss.fields == 1 and result.static_loss.widgets == 2


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("key", [b"/V", b"/DV"])
@pytest.mark.parametrize("where", ["merged", "terminal", "shadowed"])
def test_untyped_appearance_conflict_names_only_the_input_slot(packed, key, where):
    if where == "merged":
        objects = siblings("marker")
        # Give the second, merged widget the untyped stream instead.
        objects[1] = objects[1].replace(b"[13 0 R]", b"[13 0 R 6 0 R]")
        objects[12] = objects[12].replace(b"6 0 R 5 0 R", b"5 0 R")
        objects[6] = objects[6].replace(b"/Parent 12 0 R", b"/FT /Tx /T (private-name)")
        objects[15], objects[16] = objects[16], objects[15]
        owner = 6
        slot = 1
    else:
        objects = siblings("marker")
        owner = 12 if where == "terminal" else 13
        if where == "shadowed":
            objects[13] = objects[13].replace(b"/T (group)", b"/FT /Tx /T (group)")
            objects[12] = objects[12][:-2] + key + b" () >>"
        slot = 0
    objects[owner] = objects[owner][:-2] + key + b" (private-value) >>"
    data = encode(objects, packed)
    with pytest.raises(p.FlattenFailedError) as error:
        snapshot(data)
    assert error.value.detail == (
        f"unverified empty text or default for marker at input page 0, annotation {slot}"
    )
    assert "private" not in repr(error.value)
