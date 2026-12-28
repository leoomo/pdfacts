"""Constructed, never executed, reset clicks and document script entries (#536)."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import gate
from test_static_passive_indexes import RED, indexes, packed


def controls():
    o = indexes()
    o[21] = b"<< /AP 40 0 R /JavaScript 50 0 R >>"
    del o[22]
    o[28] = b"<< /S /GoTo /D [16 0 R /Fit] >>"
    o[50] = b"<< /Names [(private-key) 51 0 R] >>"
    o[51] = b"<< /S /JavaScript /JS (private-payload) >>"
    o[5] = (
        o[5]
        .replace(b"/Subtype", b"/A 52 0 R /Subtype")
        .replace(b"/AA << /F 11 0 R /K 10 0 R >>", b"")
    )
    del o[10], o[11]
    o[52] = b"<< /S /ResetForm /Flags 1 /Fields [(two) (one)] >>"
    return o


@pytest.mark.parametrize("compressed", [False, True])
def test_keep_named_paint_and_navigation_while_discarding_private_actions(compressed):
    o = controls()
    if compressed:
        # The packed builder includes object 22. Use it for the script leaf.
        o[22] = o.pop(50)
        o[21] = o[21].replace(b"50 0 R", b"22 0 R")
    data = packed(o) if compressed else build(o, 1)
    inventory = gate.action_inventory(data)
    assert inventory["triggers"]["document javascript", "JavaScript"] == 1
    assert inventory["triggers"]["annotation", "ResetForm"] == 1
    assert inventory["triggers"]["field", "JavaScript"] == 1
    answer = snapshot(data)
    assert answer == snapshot(data)
    assert answer.static_loss.discarded_document_scripts == 1
    click, event = answer.removed_actions
    assert (click.widget.object_number, click.event, click.kind) == (5, "A", "ResetForm")
    assert click.reset_exclusions == 2 and not click.hide
    assert (event.widget.object_number, event.event, event.kind) == (6, "F", "JavaScript")
    assert event.reset_exclusions == 0
    assert "private-" not in repr(answer) and b"private-" not in answer.data
    with q.open(io.BytesIO(answer.data), attempt_recovery=False) as doc:
        assert set(doc.Root.Names.keys()) == {"/AP"}
        assert doc.Root.Names.AP.Names[1].read_bytes() == RED
        assert doc.Root.Outlines.First.A.D[0].objgen == doc.pages[1].obj.objgen
        assert "/AcroForm" not in doc.Root
        assert not doc.get_warnings()
    remaining = gate.action_inventory(answer.data)
    assert not remaining["unbound"]
    assert all(kind in ("GoTo", "URI") for _, kind in remaining["triggers"])


@pytest.mark.parametrize(
    "n,old,new",
    [
        (52, b"(one)", b"(missing)"),
        (52, b"(one)", b"(two)"),
        (52, b"(one)", b"5 0 R"),
        (52, b"(one)", b"60 0 R"),
        (52, b"[(two) (one)]", b"[]"),
        (52, b"/Flags 1", b"/Flags 1.0"),
        (52, b"/Flags 1", b"/Flags 3"),
        (52, b"/Flags 1", b"/Flags 1 /Next 12 0 R"),
        (52, b"/Flags 1", b"/Flags 1 /Other null"),
        (51, b"/S", b"/Next 12 0 R /S"),
        (51, b"(private-payload)", b"60 0 R"),
        (50, b"(private-key)", b"(private-key) 12 0 R (second)"),
        (50, b"/Names", b"/Kids [] /Names"),
        (50, b"51 0 R", b"12 0 R"),
        (21, b"50 0 R", b"40 0 R"),
    ],
)
def test_ambiguous_or_unowned_action_refuses(n, old, new):
    o = controls()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    if b"60 0 R" in new:
        o[60] = b"(one)"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("ref", [21, 40, 50, 51, 52])
def test_incoming_edge_outside_catalog_disqualifies_private_role(ref):
    o = controls()
    o[60] = b"[%d 0 R]" % ref
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_click_and_document_script_are_independent():
    for script in (True, False):
        o = controls()
        if script:
            o[5] = o[5].replace(b"/A 52 0 R", b"")
            del o[52]
        else:
            o[21] = o[21].replace(b"/JavaScript 50 0 R", b"")
            del o[50], o[51]
        data = build(o, 1)
        result = snapshot(data)
        assert result.static_loss.discarded_document_scripts == int(script)
        assert len(result.removed_actions) == 2 - int(script)
        assert not gate.run_mode(data, "static")["verifications"]
        for mode in (None, "compatible", "strict"):
            op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
            with pytest.raises(p.FlattenFailedError):
                p.EditSession(data).add(op).apply()


def test_exclusions_bind_qualified_terminal_names_in_order():
    o = controls()
    o[1] = o[1].replace(b"6 0 R 5 0 R", b"60 0 R 5 0 R")
    o[6] = o[6].replace(b"/T (two)", b"/Parent 60 0 R /T (two)")
    o[60] = b"<< /T (group) /Kids [6 0 R] >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
    o[52] = o[52].replace(b"(two)", b"(group.two)")
    data = build(o, 1)
    result = snapshot(data)
    assert result.removed_actions[0].reset_exclusions == 2
    record = gate.run_mode(data, "static")
    assert record["verifications"] == []
    gate.inert_control(data, record)


def test_empty_event_dictionary_on_blank_and_separate_click():
    o = controls()
    o[6] = o[6].replace(b"/AA << /F 12 0 R >>", b"/AA << >>").replace(b"/AP << /N 8 0 R >>", b"")
    del o[8], o[12]
    data = build(o, 1)
    result = snapshot(data)
    assert result.static_loss.blank_widgets == 1
    assert len(result.removed_actions) == 1
    assert not gate.run_mode(data, "static")["verifications"]
    o[6] = o[6].replace(b"/AA << >>", b"/AA << /V null >>")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_equal_reset_lists_are_not_shared_actions():
    o = controls()
    o[6] = o[6].replace(b"/AA << /F 12 0 R >>", b"/A 53 0 R")
    del o[12]
    o[53] = o[52]
    assert [a.reset_exclusions for a in snapshot(build(o, 1)).removed_actions] == [2, 2]
    o[6] = o[6].replace(b"/A 53", b"/A 52")
    del o[53]
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_public_reset_count_is_bounded_and_exclusive():
    from dataclasses import replace

    answer = snapshot(build(controls(), 1))
    click, field = answer.removed_actions
    for changes in (
        dict(reset_exclusions=True),
        dict(reset_exclusions=0),
        dict(reset_exclusions=4097),
        dict(hide=(True,)),
        dict(kind="Hide"),
        dict(event="F"),
    ):
        with pytest.raises((ValueError, TypeError)):
            replace(click, **changes)
    with pytest.raises(ValueError):
        replace(field, reset_exclusions=1)
    with pytest.raises(ValueError):
        replace(answer, removed_actions=(replace(click, reset_exclusions=3),))
    for value in (True, -1, 2):
        with pytest.raises((TypeError, ValueError)):
            replace(answer.static_loss, discarded_document_scripts=value)


@pytest.mark.parametrize("damage", ["order", "flags", "owner", "document", "binding"])
def test_verify_independent_inventory(monkeypatch, damage):
    from dataclasses import replace

    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.active_content

    def changed(self):
        facts = original(self)
        actions = list(facts.actions)
        triggers = list(facts.triggers)
        for i, t in enumerate(triggers):
            action = actions[t.action]
            if t.place.value == "document javascript" and damage == "document":
                triggers[i] = replace(t, owner=(21, 0))
            if action.kind == b"ResetForm":
                if damage == "order":
                    actions[t.action] = replace(action, fields=tuple(reversed(action.fields)))
                if damage == "flags":
                    actions[t.action] = replace(action, flags=True)
                if damage == "owner":
                    triggers[i] = replace(t, owner=(6, 0))
                if damage == "binding":
                    triggers[i] = replace(t, annotation=2)
        return replace(facts, actions=tuple(actions), triggers=tuple(triggers))

    monkeypatch.setattr(QpdfDocument, "active_content", changed)
    with pytest.raises(p.FlattenFailedError, match="unverified static copy actions"):
        snapshot(build(controls(), 1))


@pytest.mark.parametrize("damage", ["retarget", "retained", "script", "reset"])
def test_verify_saved_copy_and_passive_sibling(monkeypatch, damage):
    from dataclasses import replace

    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def changed(self, *args, **kw):
        answer = original(self, *args, **kw)
        if damage == "retarget":
            return replace(
                answer, static=replace(answer.static, document_script=((50, 0), (12, 0)))
            )
        with q.open(io.BytesIO(answer.data)) as doc:
            if damage == "retained":
                doc.Root.Names.AP.Names[1].write(b"q Q")
            elif damage == "script":
                doc.Root.Names.JavaScript = doc.make_indirect(q.Dictionary(Names=q.Array([])))
            else:
                doc.Root.Other = doc.make_indirect(
                    q.Dictionary(S=q.Name.ResetForm, Flags=1, Fields=q.Array(["two"]))
                )
            saved = io.BytesIO()
            doc.save(saved, compress_streams=False)
        return replace(answer, data=saved.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(controls(), 1))


def test_gate_receipt_controls_and_display_print(tmp_path, monkeypatch):
    from test_gate_static_acceptance import end_to_end, sha

    data = build(controls(), 1)
    status, report = end_to_end(tmp_path, monkeypatch, {"actions": data})
    assert status == 0, (report["failures"], report["gaps"])
    mode = report["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success"
    assert mode["actions"] == [[0, 0, 5, 0, "A", "ResetForm", 2], [0, 2, 6, 0, "F", "JavaScript"]]
    assert mode["loss"]["discarded_document_scripts"] == 1
    assert "private-" not in repr(report)
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            assert not report["visuals"][mode["visual"]][view][str(scale)]["outside"]
    mode["loss"]["discarded_document_scripts"] = 0
    with pytest.raises(gate.VerificationError, match="script"):
        gate.inert_control(data, mode)
    mode["loss"]["discarded_document_scripts"] = 1
    mode["actions"][0][-1] = 1
    with pytest.raises(gate.VerificationError, match="trigger"):
        gate.inert_control(data, mode)


@pytest.mark.parametrize("keep_reset", [False, True])
def test_visibility_cannot_mix_with_document_script_or_resets(keep_reset):
    o = controls()
    if keep_reset:
        del o[50], o[51]
        o[21] = b"<< /AP 40 0 R >>"
        o[6] = o[6].replace(b"/AA << /F 12 0 R >>", b"/A 53 0 R")
        del o[12]
    else:
        o[5] = o[5].replace(b"/A 52", b"/A 53")
        del o[52]
    o[53] = b"<< /S /Hide /T (one) >>"
    with pytest.raises(p.FlattenFailedError, match="mixed primary"):
        snapshot(build(o, 1))
