"""Independent, inert synthetic hairline controls for both display and print."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

from synthetic.builder import build
from test_flatten_compatible import missing
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_hairline import EDGE, mixed, repeated


@pytest.mark.parametrize("o", [missing(), mixed(), mixed(screen=True)])
def test_generated_is_neither_a_blank_nor_a_saved_form(tmp_path, monkeypatch, o):
    # This verified empty extension is static-only. Compatible has a
    # different frame and its intentional exterior differences are separate.
    o[1] = o[1].replace(b"/Fields", b"/TEST_Empty << >> /Fields")
    data = build(o, 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"hairline": data})
    mode = receipt["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success"
    assert mode["loss"]["discarded_empty_extensions"] == 1
    assert status == 0, (receipt["failures"], receipt["gaps"])
    assert mode["generated"] == [[0, 2 if 9 in o else 1, 6, 0]]
    assert mode["loss"]["blank_widgets"] == int(9 in o)
    if 9 in o:
        omitted = receipt["omissions"][sha(data)]
        assert omitted["widgets"] == 1
        assert omitted["scales"]["1.0"]["blank region"] == 60 * 30
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = receipt["visuals"][mode["visual"]][view][str(scale)]
            assert row["outside"] == row["blank"] == row["shared changed"] == 0
            assert row["drawn"] == 0 or row["max channel"] <= 1


@pytest.mark.parametrize("fault", ["missing", "shift", "width"])
def test_mutations_fail_structure_and_both_rendered_views(fault):
    o = missing()
    o[3] = o[3].replace(b"140 60", b"139.25 59.25")
    o[6] = o[6].replace(b"80 10 100 30", b"80.125 10.25 100.125 30.25")
    edge = EDGE.replace(b"80 10", b"80.125 10.25")
    data = build(o, 1)
    gate.inert_walk(data)
    result = snapshot(data)
    gate.verify_placements(data, result)
    gate.inert_walk(result.data)
    good = gate.compare_visual(
        data, result.data, result.data, gate.page_facts(data), [{2}], gate.SCALES, hairlines=True
    )
    assert not good["failures"]
    with q.open(io.BytesIO(result.data)) as pdf:
        suffix = pdf.pages[0].Contents[-1]
        assert suffix.read_bytes() == b"\nn Q\n" + edge
        changed = {
            "missing": b"",
            "shift": edge.replace(b"80", b"81"),
            "width": edge.replace(b"0 w", b"1 w"),
        }[fault]
        suffix.write(b"\nn Q\n" + changed)
        bad = gate._save_control(pdf)
    with pytest.raises(gate.VerificationError, match="placement"):
        gate.verify_placements(data, replace(result, data=bad))
    gate.inert_walk(bad)
    v = gate.compare_visual(
        data, bad, bad, gate.page_facts(data), [{2}], gate.SCALES, hairlines=True
    )
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            assert good[view][str(scale)]["changed"] == 0
            counts = v[view][str(scale)]
            assert counts["drawn"] and counts["outside"]
    assert v["failures"]


def test_gate_rejects_receipt_at_another_input_slot():
    data = build(missing(), 1)
    result = snapshot(data)
    (ref,) = result.generated_appearances
    for wrong in ((), (replace(ref, annotation_index=0),), (replace(ref, object_number=5),)):
        with pytest.raises(gate.VerificationError):
            gate.verify_placements(data, replace(result, generated_appearances=wrong))


def test_gate_rejects_swapped_strokes_even_when_both_are_present():
    data = build(repeated(), 1)
    result = snapshot(data)
    gate.verify_placements(data, result)
    first, last = (EDGE.replace(b"80", x) for x in (b"75", b"50"))
    assert result.data.count(first) == result.data.count(last) == 1
    prefix, rest = result.data.split(first)
    middle, suffix = rest.split(last)
    wrong = prefix + last + middle + first + suffix
    with pytest.raises(gate.VerificationError, match="incorrect hairline"):
        gate.verify_placements(data, replace(result, data=wrong))
