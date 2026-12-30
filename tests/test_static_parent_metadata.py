"""Synthetic static copies. Derive label and print declarations from the tree."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, build_with_object_stream
from test_flatten_static import BLUE, FIRST, form
from test_flatten_static_blank import snapshot
from test_static_pipeline import nested, packed_form


def grouped():
    o = form(False)
    o[1] = o[1].replace(b"[6 0 R 5 0 R]", b"[12 0 R]")
    o[12] = b"<< /T (group) /TU (group-sentinel) /F 4 /Kids [6 0 R 5 0 R] >>"
    for n in (5, 6):
        o[n + 10] = o.pop(n + 2)
        o[n] = (
            o[n]
            .replace(b"/FT", b"/Parent 12 0 R /FT")
            .replace(b"/N %d " % (n + 2), b"/N %d " % (n + 10))
        )
    return o


def encode(o, packed):
    if not packed:
        return build(o, 1)
    ordinary = o.copy()
    members = [(n, ordinary.pop(n)) for n in (12, 6, 5)]
    return build_with_object_stream(ordinary, members, {12: 0, 6: 1, 5: 2}, 1, deflate=True)


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("flag,label", [(True, True), (False, True), (True, False)])
def test_parent_of_two_merged_widgets(packed, flag, label):
    o = grouped()
    if not flag:
        o[12] = o[12].replace(b"/F 4", b"")
    if not label:
        o[12] = o[12].replace(b"/TU (group-sentinel)", b"")
    data = encode(o, packed)
    out = snapshot(data)
    assert out == snapshot(data)
    assert encode(o, packed) == data
    assert out.static_loss == p.StaticLoss(
        fields=2,
        widgets=2,
        blank_widgets=0,
        alternate_names=int(label),
        unlinked_widgets=0,
        field_actions=(),
    )
    assert out.removed_actions == out.generated_appearances == ()
    assert b"group-sentinel" not in out.data
    with q.open(io.BytesIO(out.data), attempt_recovery=False) as copy:
        pg = copy.pages[0].obj
        assert "/AcroForm" not in copy.Root and "/Annots" not in pg
        assert pg.Resources.XObject.PdfactsW0.read_bytes() == BLUE
        assert pg.Resources.XObject.PdfactsW1.read_bytes() == b"q Q"
        assert not copy.get_warnings()


@pytest.mark.parametrize("packed", [False, True])
def test_separate_terminal_and_intermediate_labels_are_counted_once(packed):
    o = nested()
    o[12] = o[12].replace(b"/Kids", b"/F 4 /Kids")
    o[13] = o[13].replace(b"/Kids", b"/TU (ancestor-label) /Kids")
    o[14] = o[14].replace(b"/Kids", b"/F 4 /Kids")
    result = snapshot(packed_form(o) if packed else build(o, 1))
    loss = result.static_loss
    assert (loss.fields, loss.widgets, loss.blank_widgets, loss.alternate_names) == (2, 3, 2, 2)
    assert [a.event for a in loss.field_actions] == ["K", "F"]
    assert [a.event for a in result.removed_actions] == ["K"]
    assert b"ancestor-label" not in result.data


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "n,old,new",
    [
        (12, b"/F 4", b"/F 0"),
        (12, b"/F 4", b"/F 132"),
        (12, b"/F 4", b"/F 4.0"),
        (12, b"/F 4", b"/F true"),
        (12, b"/F 4", b"/F 4 /F 4"),
        (12, b"/F 4", b"/F 4 /Subtype /Widget"),
        (12, b"/F 4", b"/F 4 /AA << >>"),
        (12, b"/F 4", b"/F 4 /Ff 8"),
        (12, b"/F 4", b"/F 4 /Rect [0 0 1 1]"),
        (5, b"/F 4", b""),
        (5, b"/F 4", b"/F 0"),
        (6, b"/F 4", b"/F 132"),
        (6, b"/F 4", b"/F 4.0"),
        (6, b"/F 4", b"/F 4 /F 4"),
        (12, b"(group-sentinel)", b"null"),
        (12, b"(group-sentinel)", b"/Wrong"),
        (12, b"[6 0 R 5 0 R]", b"[5 0 R 5 0 R]"),
        (5, b"/Parent 12 0 R", b"/Parent 6 0 R"),
    ],
)
def test_no_implicit_or_conflicting_declarations(packed, n, old, new):
    o = grouped()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, packed))


@pytest.mark.parametrize(
    "n,key,body",
    [(12, b"/F 4", b"4"), (5, b"/F 4", b"4"), (12, b"/TU (group-sentinel)", b"(label)")],
)
def test_direct_only(n, key, body):
    o = grouped()
    o[n] = o[n].replace(key, key.split()[0] + b" 19 0 R")
    o[19] = body
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_flag_cannot_skip_a_generation():
    o = nested()
    o[13] = o[13].replace(b"/Kids", b"/F 4 /Kids")
    o[12] = o[12].replace(b"/Kids", b"/F 4 /Kids")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_refuse_unrepresentable_losses_before_returning_a_copy():
    o = grouped()
    for n in (5, 6):
        o[n] = o[n].replace(b"/T ", b"/TU (leaf) /T ")
    o[1] = o[1].replace(b"[12 0 R]", b"[13 0 R]")
    o[12] = o[12].replace(b"/Kids", b"/Parent 13 0 R /Kids")
    o[13] = b"<< /T (middle) /TU (middle) /Kids [12 0 R] >>"
    assert snapshot(build(o, 1)).static_loss.alternate_names == 4
    o[1] = o[1].replace(b"[13 0 R]", b"[14 0 R]")
    o[13] = o[13].replace(b"/Kids", b"/Parent 14 0 R /Kids")
    o[14] = b"<< /T (top) /TU (top) /Kids [13 0 R] >>"
    with pytest.raises(p.FlattenFailedError, match="alternate name"):
        snapshot(build(o, 1))


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("definition", [4, 31])
def test_merged_widget_action_is_not_a_structure_attribute(packed, definition):
    o = grouped()
    assert definition not in o
    o[5] = o[5].replace(b"/Subtype", b"/A %d 0 R /Subtype" % definition)
    o[definition] = b"<< /S /Hide /T (private) >>"
    assert snapshot(encode(o, packed)).removed_actions == (
        p.RemovedAction(widget=FIRST, event="A", kind="Hide", hide=(True,)),
    )
    o[definition] = b"<< /S /ResetForm >>"
    with pytest.raises(p.FlattenFailedError) as err:
        snapshot(encode(o, packed))
    assert (
        err.value.detail
        == "unsupported static widget action (/A entry at input page 0, annotation 0)"
    )
