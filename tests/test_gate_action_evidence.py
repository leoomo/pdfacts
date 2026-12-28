"""Constructed action graphs and receipt substitutions. Nothing is executed."""

import pytest

from synthetic.builder import build
from test_flatten_static import form
from test_gate_static_acceptance import gate
from test_static_navigation import navigation
from test_static_text_events import shared_events


@pytest.mark.parametrize("cycle", [False, True])
def test_following_actions_are_reachable_even_without_a_direct_trigger(cycle):
    o = form(False)
    o[5] = o[5][:-2] + b" /A 10 0 R >>"
    o[10] = b"<< /S /Hide /T (one) /Next [11 0 R 12 0 R] >>"
    o[11] = b"<< /S /Hide /T (two) /Next 12 0 R >>"
    o[12] = b"<< /S /GoTo /D [3 0 R /Fit]" + (b" /Next 10 0 R" if cycle else b"") + b" >>"
    o[13] = b"<< /S /GoTo /D [3 0 R /Fit] >>"
    data = build(o, 1)
    inventory = gate.action_inventory(data)
    assert inventory["triggers"] == {("annotation", "Hide"): 1}
    assert inventory["actions"] == 4
    assert inventory["unbound kinds"] == {"GoTo": 1}
    assert inventory["unbound"] == 1
    assert gate.run_mode(data, "static")["outcome"] == "refused"


@pytest.mark.parametrize("kind", [b"Hide", b"ImportData", b"GoToE", b"SetOCGState", b"GoTo3DView"])
def test_a_detached_action_is_not_inert(kind):
    o = form(False)
    o[20] = b"<< /S /" + kind + b" /T (opaque) >>"
    with pytest.raises(gate.VerificationError, match="action"):
        gate.inert_walk(build(o, 1))


@pytest.mark.parametrize(
    "section,index,value",
    [
        ("actions", 0, 1),
        ("actions", 1, 2),
        ("actions", 2, 6),
        ("actions", 3, 1),
        ("actions", 4, "F"),
        ("actions", 5, "Hide"),
        ("field_actions", 0, 13),
        ("field_actions", 1, 1),
        ("field_actions", 2, "V"),
        ("field_actions", 3, "ResetForm"),
    ],
)
def test_equal_counts_cannot_replace_one_removal(section, index, value):
    data = build(shared_events(), 1)
    op = gate.pdfacts.FlattenForms(mode="static")
    answer = gate.pdfacts.EditSession(data).add(op).apply()
    record = {
        "actions": [[0, 0, 5, 0, k, "JavaScript"] for k in "KFV"],
        "field_actions": [[12, 0, k, "JavaScript"] for k in "KFV"],
    }
    gate.verify_success(data, op, answer, record)
    record[section][0][index] = value
    with pytest.raises(gate.VerificationError, match="trigger"):
        gate.verify_success(data, op, answer, record)


def test_trigger_kinds_at_one_location_are_not_overwritten(monkeypatch):
    o = navigation()
    o[3] = o[3].replace(b"18 0 R", b"30 0 R 18 0 R")
    o[30] = o[18].replace(b"19 0 R", b"31 0 R").replace(b"80 10 95 25", b"80 30 95 45")
    o[31] = b"<< /S /GoTo /D [3 0 R /Fit] >>"
    data = build(o, 1)
    assert gate.run_mode(data, "static")["verifications"] == []
    inventory = gate.action_inventory

    def missing_jump(source):
        result = inventory(source)
        if source != data:
            del result["triggers"]["annotation", "GoTo"]
        return result

    monkeypatch.setattr(gate, "action_inventory", missing_jump)
    assert "navigation trigger" in gate.run_mode(data, "static")["verifications"][0]


@pytest.mark.parametrize(
    "change,reason",
    [
        ("next on input", "action chain"),
        ("next on copy", "action chain"),
        ("leftover script", "another trigger"),
        ("extra action", "no trigger reaches"),
    ],
)
def test_independent_action_walk_must_be_accounted_for(monkeypatch, change, reason):
    data = build(form(), 1)
    inventory = gate.action_inventory

    def changed(source):
        row = inventory(source)
        if change == "next on input" and source == data:
            row["chained"] = True
        if source != data:
            if change == "next on copy":
                row["chained"] = True
            if change == "leftover script":
                row["triggers"]["field", "JavaScript"] = 1
            if change == "extra action":
                row["unbound"] = 1
        return row

    monkeypatch.setattr(gate, "action_inventory", changed)
    record = gate.run_mode(data, "static")
    assert len(record["verifications"]) == 1
    assert reason in record["verifications"][0]


def test_an_action_tree_without_a_trigger_stays_detached():
    o = form(False)
    o[10] = b"<< /S /Hide /T (one) /Next 11 0 R >>"
    o[11] = b"<< /S /Hide /T (two) /Next 10 0 R >>"
    record = gate.action_inventory(build(o, 1))
    assert record["triggers"] == {}
    assert record["unbound kinds"] == {"Hide": 2}
    assert record["chained"]
