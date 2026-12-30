"""Different placements on one synthetic RGB group page (#507)."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_colorless import STYLE as COLORLESS
from test_static_rgb_text import BACKGROUND, CLIP, RES, SPACE, saved
from test_static_text_resources import FORM, MARKER
from test_static_unused_fields import declarations


def mixed():
    o = saved()
    o[1] = o[1].replace(b"/Fields [", b"/Fields [13 0 R ")
    o[3] = o[3].replace(b"6 0 R]", b"6 0 R 13 0 R]")
    o[5] = o[5].replace(b"/F 4", b"/F 0").replace(b"/V (A1)", COLORLESS)
    o[7] = stream(MARKER, FORM)
    o[13] = b"<< /FT /Tx /T (blank) /Subtype /Widget /F 4 /Rect [76 10 96 30] " + COLORLESS + b" >>"
    return o


def test_colorless_blank_screen_marker_and_printable_combo(tmp_path, monkeypatch):
    data = build(mixed(), 1)
    result = snapshot(data)
    loss = result.static_loss
    assert (loss.widgets, loss.fields, loss.blank_widgets) == (3, 3, 1)
    assert not loss.discarded_field_declarations and not result.generated_appearances
    (ref,) = loss.screen_only_widgets
    assert (ref.page_index, ref.annotation_index, ref.object_number) == (0, 0, 5)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        assert page.Resources.XObject.PdfactsW0.read_bytes() == MARKER
        assert page.Resources.XObject.PdfactsW1.read_bytes() == BACKGROUND + CLIP + SPACE
        assert len(page.Resources.XObject) == 2
        content = page.Contents[-1].read_bytes()
        assert (
            content.index(b"/PdfactsW0 Do")
            < content.index(b"EMC")
            < content.index(b"/PdfactsW1 Do")
        )
    status, receipt = end_to_end(tmp_path, monkeypatch, {"mixed": data})
    assert status == 0, (receipt["failures"], receipt["gaps"])
    mode = receipt["inputs"][sha(data)]["modes"]["static"]
    visual = receipt["visuals"][mode["visual"]]
    for view in ("scales", "print scales"):
        assert [visual[view][str(s)]["changed"] for s in gate.SCALES] == [0, 0, 0, 0]


@pytest.mark.parametrize("fault", ["paint", "shared", "visible", "value", "default"])
def test_grouped_permissions_do_not_transfer_between_slots(fault):
    o = mixed()
    if fault == "paint":
        o[7] = stream(BACKGROUND + CLIP + SPACE, RES)
    elif fault == "shared":
        o[5] = o[5].replace(b"/N 7 0 R", b"/N 8 0 R")
    elif fault == "visible":
        o[13] = o[13].replace(b"/BG []", b"/BG [1]")
    else:
        o[13] = o[13].replace(b"/Rect", b"/V (x) /Rect" if fault == "value" else b"/DV (x) /Rect")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_unused_field_cannot_claim_a_styled_blank():
    o = declarations()
    o[5] = o[5].replace(b"/MK << >>", COLORLESS)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
    del o[26]
    assert snapshot(build(o, 1)).static_loss.blank_widgets == 2
