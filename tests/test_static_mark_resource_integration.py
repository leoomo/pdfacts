"""Synthetic combinations of editing maps, original page marks and retained text."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_artifact_ownership import ART
from test_static_equivalent_encodings import FONT, LOCAL, TABLE, TWIN
from test_static_pipeline import nested, packed_form
from test_static_saved_space import SLOT, two_pages


def decorated():
    o = nested()
    o[22] = o[22].replace(b">>", b"/Artifact /P >>")
    o[20] = o[20].replace(b"[21 0 R]", b"[21 0 R null null]")
    o[4] = stream(b"/P << /MCID 0 >> BDC EMC " + ART.replace(b"MCID 6", b"MCID 1"))
    o[30], o[31], o[40] = FONT, TABLE, TWIN
    o[6] = o[6].replace(b"/DA", b"/DR " + LOCAL + b" /DA")
    return o


def spaced():
    o = two_pages(legacy=True)
    o[30], o[40] = FONT, TWIN
    return o


def test_packed_field_with_null_slot_artwork_and_duplicate_tables(tmp_path, monkeypatch):
    data = packed_form(decorated())
    status, receipt = end_to_end(tmp_path, monkeypatch, {"decorated": data})
    assert status == 0, (receipt["failures"], receipt["gaps"])
    modes = receipt["inputs"][sha(data)]["modes"]
    assert all(modes[m]["outcome"] == "refused" for m in ("default", "strict", "compatible"))
    mode = modes["static"]
    assert mode["outcome"] == "success"
    assert mode["loss"]["unowned_artifacts"] == 1
    assert mode["loss"]["blank_widgets"] == 2
    assert mode["loss"]["unlinked_widgets"] == 3
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = receipt["visuals"][mode["visual"]][view][str(scale)]
            assert row["blank"] == row["outside"] == 0


def test_editing_twins_leave_the_shared_space_font_intact():
    data = build(spaced(), 1)
    result = snapshot(data)
    assert result.static_loss.normalized_spaces == (SLOT,)
    assert result.static_loss.blank_widgets == 0
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        left, right = (page.Resources.XObject.PdfactsW0.Resources.Font.Local for page in doc.pages)
        assert left.objgen == right.objgen
        assert left.Encoding.BaseEncoding == q.Name.MacRomanEncoding
        assert list(left.Encoding.Differences) == [60, q.Name.less, q.Name.equal]


@pytest.mark.parametrize("source", [decorated, spaced])
@pytest.mark.parametrize("change", ["glyph", "table_owner", "font_owner"])
def test_table_equality_never_grants_ownership(source, change):
    o = source()
    if change == "glyph":
        o[40] = TABLE.replace(b"/B", b"/X")
    elif change == "table_owner":
        o[41] = b"[40 0 R]"
    else:
        o[41] = b"[30 0 R]"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("position", [0, 3])
def test_logical_or_new_position_still_refuses(position):
    o = decorated()
    o[4] = stream(b"/P << /MCID 0 >> BDC EMC " + ART.replace(b"MCID 6", b"MCID %d" % position))
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed_form(o))


def test_equal_paint_fonts_cannot_split_a_sibling_binding():
    o = spaced()
    o[41] = o[10]
    o[8] = o[8].replace(b"/Local 10 0 R", b"/Local 41 0 R")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
