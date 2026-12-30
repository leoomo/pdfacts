"""Independent overlay checks for blank omissions on synthetic forms (#462)."""

import io
import json

import pikepdf as q
import pytest

from synthetic.builder import build, stream
from test_flatten_forms import _objects
from test_flatten_static import form as action_form
from test_flatten_static_blank import objects as blank_form
from test_gate_static_acceptance import end_to_end, gate, sha


def scene(*, background=b"0 1 1", decoration=b""):
    """Two 20-unit boxes on a 100 by 50 page. Only the left has saved paint."""
    objects = action_form(actions=False)
    objects[1] = objects[1].replace(b"/Fields", b"/DA (/Helv 12 Tf) /DR << >> /Fields")
    objects[3] = objects[3].replace(b"/Annots", b"/Contents 4 0 R /Annots")
    objects[4] = stream(background + b" rg 0 0 100 50 re f")
    objects[6] = objects[6].replace(b"/AP << /N 8 0 R >>", decoration)
    del objects[8]
    return build(objects, 1)


def test_hide_only_the_missing_appearance():
    data = scene()
    hidden = gate._hidden_blanks(data, {(0, 1)})
    with q.open(io.BytesIO(hidden), attempt_recovery=False) as doc:
        saved, blank = doc.pages[0].Annots
        assert saved.F == 4 and blank.F == 6 and "/AP" not in blank
        assert saved.AP.N.read_bytes() == b"0 0 1 rg 0 0 20 20 re f"
        assert not doc.get_warnings()
    for printing in (False, True):
        pixels = gate.render(hidden, 0, True, 1.0, printing=printing)
        assert tuple(pixels[30, 20]) == (0, 0, 255)
        assert tuple(pixels[30, 60]) == (0, 255, 255)


@pytest.mark.parametrize("slots", [{(0, 0)}, {(1, 1)}, {(0, 1), (0, 2)}, set()])
def test_missing_extra_or_saved_slots_refuse(slots):
    with pytest.raises(gate.VerificationError, match="omission"):
        gate._hidden_blanks(scene(), slots)


def test_shared_terminal_keeps_the_other_flags_and_link_positions():
    objects = _objects()
    for n in (11, 12):
        objects[n] = objects[n].replace(b"/AP << /N 15 0 R >>", b"")
    data = build(objects, 1)
    hidden = gate._hidden_blanks(data, {(0, 1), (1, 0)})
    with q.open(io.BytesIO(hidden), attempt_recovery=False) as doc:
        link, one, other = doc.pages[0].Annots
        two = doc.pages[1].Annots[0]
        assert link.Subtype == other.Subtype == q.Name.Link
        assert "/F" not in link and "/F" not in other
        assert one.F == 6 and two.F == 70
        assert one.Parent.objgen == two.Parent.objgen
    result = gate.compare_omissions(data, {(0, 1), (1, 0)}, gate.SCALES)
    assert result["pages"] == result["widgets"] == 2
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = result[view][str(scale)]
            assert row["pages"] == 2 and row["inside"] == row["outside"] == 0


@pytest.mark.parametrize("count", [0, 2])
def test_bad_loss_fails_before_omission_render(count, tmp_path, monkeypatch):
    run = gate.run_mode

    def changed(data, mode):
        record = run(data, mode)
        if mode == "static":
            record["loss"]["blank_widgets"] = count
        return record

    monkeypatch.setattr(gate, "run_mode", changed)
    monkeypatch.setattr(gate, "compare_omissions", lambda *a: pytest.fail("rendered"))
    status, receipt = end_to_end(tmp_path, monkeypatch, {"sample": build(blank_form(), 1)})
    assert status == 1 and not receipt["full acceptance"]
    assert any("omission count" in failure for failure in receipt["failures"])


def test_active_control_never_reaches_forms(monkeypatch):
    monkeypatch.setattr(gate.renderer.PdfDocument, "init_forms", lambda *a: pytest.fail("active"))
    with pytest.raises(gate.VerificationError, match="not inert"):
        gate.compare_omissions(build(blank_form(), 1), {(0, 1)}, gate.SCALES)


@pytest.mark.parametrize("underlay,changed", [(b"0 0 1", 0), (b"0 1 1", 400)])
def test_missing_artwork_can_still_paint(underlay, changed):
    data = scene(background=underlay, decoration=b"/MK << /BG [0 0 1] >>")
    result = gate.compare_omissions(data, {(0, 1)}, gate.SCALES)
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = result[view][str(scale)]
            assert row["inside"] == changed * scale**2 and row["outside"] == 0
            assert row["blank region"] == 400 * scale**2
            assert row["pixels"] == 5000 * scale**2


def test_gate_receipt_records_only_counts_for_affected_inputs(tmp_path, monkeypatch):
    blank = build(blank_form(), 1)
    full = build(action_form(), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"blank": blank, "saved": full})
    assert status == 0
    assert receipt["omissions"].keys() == {sha(blank)}
    report = receipt["omissions"][sha(blank)]
    assert report["widgets"] == report["pages"] == 1
    assert set(report) == {"widgets", "pages", "scales", "print scales"}
    assert "sentinel" not in json.dumps(report)
    for view in ("scales", "print scales"):
        assert set(report[view]) == {"1.0", "1.5", "2.0", "3.0"}
        for row in report[view].values():
            assert row["pages"] == 1 and row["inside"] == row["outside"] == 0


@pytest.mark.parametrize("view", ["scales", "print scales"])
@pytest.mark.parametrize("fault", ["inside", "outside", "page", "scale", "pixels", "blank region"])
def test_failed_or_partial_evidence_blocks_visual_reuse(tmp_path, monkeypatch, view, fault):
    data = scene()
    original = gate.compare_omissions

    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        row = result[view]["1.5"]
        if fault == "scale":
            del result[view]["1.5"]
        elif fault in ("inside", "outside"):
            row[fault] = 1
        else:
            row["pages" if fault == "page" else fault] = 0
        return result

    monkeypatch.setattr(gate, "compare_omissions", changed)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"pair": data})
    modes = receipt["inputs"][sha(data)]["modes"]
    assert modes["strict"]["visual"] in receipt["visuals"]
    assert modes["static"]["output"] == modes["strict"]["output"]
    assert status == 1 and not receipt["full acceptance"]
    assert "visual" not in modes["static"]
    assert any("omission" in failure and view in failure for failure in receipt["failures"])


@pytest.mark.parametrize("flag", [b"0", b"2", b"3.5", b"true", b"null", b"128"])
def test_hidden_or_ambiguous_flags_cannot_supply_a_reference(flag):
    objects = blank_form()
    objects[6] = objects[6].replace(b"/F 4", b"/F " + flag)
    with pytest.raises(gate.VerificationError, match="omission"):
        gate._hidden_blanks(build(objects, 1), {(0, 1)})


def test_overlapping_omissions_are_counted_separately_and_measured_once():
    objects = blank_form(all_blank=True)
    objects[6] = objects[6].replace(b"[50 10 70 30]", b"[20 10 40 30]")
    control = gate.inert_control(
        build(objects, 1),
        {
            "actions": [
                (0, 0, 5, 0, "K", "JavaScript"),
                (0, 0, 5, 0, "F", "JavaScript"),
                (0, 1, 6, 0, "F", "JavaScript"),
            ]
        },
    )
    slots = gate.verify_overlay(control)
    assert slots == {(0, 0), (0, 1)}
    report = gate.compare_omissions(control, slots, gate.SCALES)
    assert report["widgets"] == 2 and report["pages"] == 1
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = report[view][str(scale)]
            assert row["blank region"] == 600 * scale**2
            assert row["inside"] == row["outside"] == 0


def test_control_save_must_match_the_planned_graph(monkeypatch):
    save = q.Pdf.save

    def change_neighbour(pdf, *args, **kwargs):
        pdf.pages[0].Annots[0].F = 6
        save(pdf, *args, **kwargs)

    monkeypatch.setattr(q.Pdf, "save", change_neighbour)
    monkeypatch.setattr(gate, "render", lambda *a, **k: pytest.fail("rendered"))
    with pytest.raises(gate.VerificationError, match="does not reopen"):
        gate.compare_omissions(scene(), {(0, 1)}, gate.SCALES)
