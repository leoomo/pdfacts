"""Synthetic tagged page with focus, spot colour and both kinds of placement."""

import pytest

import pdfacts as p
from synthetic.builder import stream
from test_flatten_compatible import missing
from test_flatten_static import ACTION
from test_flatten_static_blank import snapshot
from test_gate_static_review import gate, review
from test_static_cmyk import GROUP, SPOT
from test_static_logical_artifacts import PAGE, conflict, encode


def combined():
    o = conflict()
    # Both widgets are on the first page. Their reading order is reversed.
    del o[10], o[15], o[16]
    o[1] = o[1].replace(b"/Fields [10 0 R]", b"/Fields [11 0 R 12 0 R]")
    o[3] = o[3].replace(b"14 0 R]", b"14 0 R 12 0 R]")
    o[4] = o[4].replace(b"/Annots [12 0 R]", b"")
    o[24] = o[24].replace(b"/Pg 4", b"/Pg 3").replace(b"Second page", b"Blank text")
    o[25] = o[25].replace(b"First page", b"Checkbox")
    off = missing()
    o[11] = (
        off[6]
        .replace(b"11 0 R", b"45 0 R")
        .replace(b"7 0 R", b"46 0 R")
        .replace(b"/Rect [80 10 100 30]", b"/StructParent 8 /P 3 0 R /Rect [20 10 40 30]")
    )
    o[45], o[46] = off[11], off[7]
    o[12] = (
        b"<< /Type /Annot /Subtype /Widget /F 4 /FT /Tx /T (blank) "
        b"/P 3 0 R /Rect [50 20 70 60] /StructParent 7 /AA << /Fo 47 0 R >> >>"
    )
    o[47] = ACTION
    resources = o[5].replace(b"/Font", b"/ColorSpace << /Spot 49 0 R >> /Font")
    o[3] = o[3].replace(b"/Type", b"/Group 50 0 R /Resources " + resources + b" /Type")
    o[49], o[50] = SPOT, GROUP
    o[6] = stream(PAGE + b" q /Spot cs .5 scn 3 4 5 6 re f Q")
    return o


@pytest.mark.parametrize("packed", [False, True])
def test_one_tagged_page_keeps_all_three_disclosures(packed, capsys):
    o = combined()
    if packed:
        o[3] = o[3].replace(b" 8 0 R", b" 43 0 R")
    data = encode(o, packed)
    result = snapshot(data)
    loss = result.static_loss
    assert (loss.widgets, loss.blank_widgets, loss.logical_artifacts) == (2, 1, 1)
    assert loss.cmyk_hairlines == result.generated_appearances
    (box,) = result.generated_appearances
    assert (box.page_index, box.annotation_index, box.object_number) == (0, 1, 11)
    (action,) = result.removed_actions
    assert action.event == "Fo" and action.widget.object_number == 12
    assert review.review(data, result.data) == 0
    out = capsys.readouterr().out
    assert all(message in out for message in ("focus script", "separations", "Readers may skip"))
    assert not any(token in out for token in ("sentinel", "sample", "Ink one"))
    for mode in ("default", "strict", "compatible"):
        assert gate.run_mode(data, mode)["outcome"] == "refused"


@pytest.mark.parametrize(
    ("target", "before", "after"),
    [
        (47, b"/JS", b"/Next 47 0 R /JS"),
        (31, b"22 0 R]", b"23 0 R]"),
        (49, b"/N 1 ", b"/N 2 "),
        (50, b"/I false", b"/I true"),
    ],
)
def test_no_combined_exception(target, before, after):
    o = combined()
    assert before in o[target]
    o[target] = o[target].replace(before, after)
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, False))
