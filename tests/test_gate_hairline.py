"""Independent, inert synthetic hairline controls for both display and print."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

from synthetic.builder import build
from test_flatten_compatible import group, missing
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


@pytest.mark.parametrize("fault", ["missing", "shift", "width", "wide"])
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
        data, result.data, result.data, gate.page_facts(data), [{2}], gate.SCALES
    )
    assert not good["failures"]
    assert not gate._static_artwork_failures(good, gate.SCALES)
    with q.open(io.BytesIO(result.data)) as pdf:
        suffix = pdf.pages[0].Contents[-1]
        assert suffix.read_bytes() == b"\nn Q\n" + edge
        changed = {
            "missing": b"",
            "shift": edge.replace(b"80", b"81"),
            "width": edge.replace(b"0 w", b"1 w"),
            "wide": edge.replace(b"0 w", b"2 w"),
        }[fault]
        suffix.write(b"\nn Q\n" + changed)
        bad = gate._save_control(pdf)
    with pytest.raises(gate.VerificationError, match="placement"):
        gate.verify_placements(data, replace(result, data=bad))
    gate.inert_walk(bad)
    v = gate.compare_visual(data, bad, bad, gate.page_facts(data), [{2}], gate.SCALES)
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            assert good[view][str(scale)]["changed"] == 0
            counts = v[view][str(scale)]
            assert counts["drawn"] and counts["outside"]
    assert v["failures"]
    assert sum("outside" in message for message in v["failures"]) == 2 * len(gate.SCALES)
    failures = gate._static_artwork_failures(v, gate.SCALES)
    # A one-unit stroke can be as thin as a device hairline at 1x.
    # A two-unit stroke must exceed that thickness at every scale.
    for scale in gate.SCALES:
        if fault != "width" or scale > 1:
            for label in ("display", "print"):
                assert any(f"{label} scale {scale}: generated outline" in msg for msg in failures)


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


def tagged_article(both):
    o = group(both=both)
    o[1] = o[1].replace(b"/Pages", b"/Threads [50 0 R] /Pages")
    o[3] = o[3].replace(b"/Annots", b"/B [51 0 R] /Annots")
    o[4] = o[4].replace(b"/Rotate 90", b"/B [52 0 R]")
    o[12] = o[12].replace(b"/F 68", b"/F 4")
    o[50] = b"<< /F 51 0 R >>"
    o[51] = b"<< /T 50 0 R /N 52 0 R /V 52 0 R /P 3 0 R /R [5 5 80 40] >>"
    o[52] = b"<< /N 51 0 R /V 51 0 R /P 4 0 R /R [5 5 90 40] >>"
    return build(o, 1)


@pytest.mark.parametrize("both", [True, False])
def test_article_and_reading_order_survive_shared_checkbox_placement(both):
    data = tagged_article(both)
    result = snapshot(data)
    gate.verify_placements(data, result)
    navigation = gate.navigation_digest(data)
    assert navigation == gate.navigation_digest(result.data)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        first, second = doc.pages
        bead = doc.Root.Threads[0].F
        assert first.obj.B[0].objgen == bead.N.N.objgen == bead.objgen
        assert second.obj.B[0].objgen == bead.N.objgen
        assert first.obj.objgen == bead.P.objgen
        assert second.obj.objgen == bead.N.P.objgen
        # The reading order starts on page two and interleaves old and new marks.
        old2, new2, old1, link, new1 = doc.Root.StructTreeRoot.K.K
        assert old2.K.MCID == old1.K == 1
        assert new2.K[0].MCID == 3 and new1.K.MCID == 2
        assert old2.K.Pg.objgen == new2.K[0].Pg.objgen == second.obj.objgen
        assert old1.Pg.objgen == new1.K.Pg.objgen == first.obj.objgen
        assert link.K.Obj.objgen == first.Annots[0].objgen

        # Neither change touches a single painting command.
        bead.N.P = first.obj
        assert navigation != gate.navigation_digest(gate._save_control(doc))
        bead.N.P = second.obj
        old2.K.Pg = first.obj
        moved = gate._save_control(doc)
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, replace(result, data=moved))
