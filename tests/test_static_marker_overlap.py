"""Overlapping, independently stored typed markers on synthetic forms (#537)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_static import FIRST, SECOND, form, static
from test_gate_static_acceptance import gate
from test_static_appearances import MARK

BOX = b"/Subtype /Form /FormType 1 /BBox [0 0 20 20] /Resources << /ProcSet [/PDF] >>"


def intersecting():
    o = form(False)
    o[5] = o[5].replace(b"/V (value-sentinel)", b"")
    o[6] = o[6].replace(b"50 10 70 30", b"25 10 45 30")
    o[7] = stream(MARK, BOX)
    o[8] = stream(b"/Tx BMC EMC", BOX)
    return o


@pytest.mark.parametrize("reverse", [False, True])
def test_keep_both_calls_in_page_order(reverse):
    o = intersecting()
    if reverse:
        o[3] = o[3].replace(b"5 0 R 6 0 R", b"6 0 R 5 0 R")
    result = static(o)
    loss = result.static_loss
    assert loss.overlapping_markers == (
        (replace(FIRST, object_number=6), replace(SECOND, object_number=5))
        if reverse
        else (FIRST, SECOND)
    )
    assert not loss.normalized_markers and not loss.blank_widgets
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0]
        x = page.Resources.XObject
        assert x.PdfactsW0.objgen != x.PdfactsW1.objgen
        expected = [MARK, b"/Tx BMC EMC"]
        assert [x.PdfactsW0.read_bytes(), x.PdfactsW1.read_bytes()] == (
            expected[::-1] if reverse else expected
        )
        assert page.Contents[-1].read_bytes().count(b" Do ") == 2
    data = build(o, 1)
    assert gate.run_mode(data, "static")["verifications"] == []
    for mode in ("strict", "compatible"):
        with pytest.raises(p.FlattenFailedError, match="overlapping"):
            p.EditSession(data).add(p.FlattenForms(mode=mode)).apply()


@pytest.mark.parametrize("index", [5, 6])
@pytest.mark.parametrize(
    "change",
    [
        "text",
        "default",
        "ink",
        "empty",
        "alias",
        "untyped",
        "action",
        "color",
        "private",
        "screen",
        "rollover",
    ],
)
def test_either_ambiguous_marker_still_stops_the_copy(index, change):
    o = intersecting()
    target = index + 2
    if change == "action":
        o[10] = b"<< /S /JavaScript /JS (opaque) >>"
    if change == "alias":
        o[10] = b"[%d 0 R]" % target
    if change in ("ink", "empty"):
        o[target] = stream(b"0 0 1 1 re f" if change == "ink" else b"", BOX)
    if change == "untyped":
        o[target] = o[target].replace(b"/Subtype /Form /FormType 1", b"")
    if change == "screen":
        o[index] = o[index].replace(b"/F 4", b"/F 0")
    if change == "rollover":
        o[index] = o[index].replace(b"/N ", b"/R 10 0 R /N ")
        o[10] = stream(MARK, BOX)
    extra = {
        "text": b"/V ( )",
        "default": b"/DV (x)",
        "action": b"/AA << /F 10 0 R >>",
        "private": b"/Border [0 0 1]",
        "color": b"/MK << /BG [1] >>",
    }.get(change, b"")
    o[index] = o[index][:-2] + extra + b" >>"
    with pytest.raises(p.FlattenFailedError):
        static(o)


def test_receipt_requires_both_original_slots():
    data = build(intersecting(), 1)
    result = static(intersecting())
    loss = result.static_loss
    with pytest.raises(ValueError):
        replace(loss, overlapping_markers=(FIRST,))
    for refs in ((), (FIRST, replace(SECOND, object_number=99))):
        changed = replace(result, static_loss=replace(loss, overlapping_markers=refs))
        with pytest.raises(gate.VerificationError, match="wrong overlapping markers"):
            gate.verify_placements(data, changed)


def test_chain_keeps_each_input_marker_once_and_checks_later_neighbours():
    o = intersecting()
    o[1] = o[1].replace(b"/Fields [", b"/Fields [9 0 R ")
    o[3] = o[3].replace(b"6 0 R]", b"6 0 R 9 0 R]")
    o[9] = (
        o[6]
        .replace(b"(two)", b"(third)")
        .replace(b"25 10 45 30", b"40 10 60 30")
        .replace(b"8 0 R", b"10 0 R")
    )
    o[10] = stream(MARK, BOX)
    third = replace(SECOND, annotation_index=2, object_number=9)
    result = static(o)
    assert result.static_loss.overlapping_markers == (FIRST, SECOND, third)
    gate.verify_placements(build(o, 1), result)
    o[10] = stream(b"1 g 0 0 20 20 re f", BOX)
    with pytest.raises(p.FlattenFailedError, match="overlapping"):
        static(o)
