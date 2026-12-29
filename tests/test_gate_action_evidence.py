"""Constructed action graphs and receipt substitutions. Nothing is executed."""

import io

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


def _hide_page_and_unbound_actions(content, drop_written_in=()):
    """Simulate the shared reader omitting page events and definitions.

    The library and the gate read the same active content; the audit's
    blind spot was a reader whose omission removes both the trigger and
    the action it names. Indices shift to keep every reference valid."""
    from dataclasses import replace

    if not isinstance(content.actions, tuple):
        return content
    drop = {t.action for t in content.triggers if t.place == "page" and t.event == b"O"}
    drop |= {i for i, action in enumerate(content.actions) if action.written_in in drop_written_in}
    if not drop:
        return content
    keep = [i for i in range(len(content.actions)) if i not in drop]
    remap = {old: new for new, old in enumerate(keep)}
    return replace(
        content,
        actions=tuple(content.actions[i] for i in keep),
        triggers=tuple(
            replace(t, action=remap[t.action]) for t in content.triggers if t.action not in drop
        ),
        sequences=tuple(tuple(remap[i] for i in seq if i not in drop) for seq in content.sequences),
    )


def _resave(data, tamper=None):
    """One deterministic resave of the copy, with an optional page edit.

    The tamper returns where it hung the injected definition, so the
    reader simulation can hide exactly the objects the saved file gives
    them (saving renumbers)."""
    import pikepdf as q

    with q.open(io.BytesIO(data), attempt_recovery=False) as copy:
        find = tamper(copy) if tamper is not None else None
        out = io.BytesIO()
        copy.save(
            out,
            object_stream_mode=q.ObjectStreamMode.disable,
            deterministic_id=True,
            fix_metadata_version=False,
            compress_streams=False,
            stream_decode_level=q.StreamDecodeLevel.none,
        )
    if find is None:
        return out.getvalue(), ()
    with q.open(io.BytesIO(out.getvalue()), attempt_recovery=False) as saved:
        return out.getvalue(), tuple(find(saved))


def _injected(monkeypatch, page_tamper, injected=()):
    """Run the writer with a byte injection the library cannot see.

    The audit's premise: the writer returned a copy it believed clean, the
    shared reader omitted the injected entry, and the library's own checks
    passed. The structural reopen is answered with the honest navigation,
    so the gate's structural stage faces the tampered bytes alone."""
    from dataclasses import replace

    from pdfacts.backends.qpdf import QpdfDocument

    data = build(form(), 1)
    write = QpdfDocument.write_flattened
    captured = {}

    def probe_write(*args):
        result = write(*args)
        captured["written"] = result
        return result

    monkeypatch.setattr(QpdfDocument, "write_flattened", probe_write)
    probe = gate.pdfacts.EditSession(data).add(gate.pdfacts.FlattenForms(mode="static")).apply()
    with gate.pdfacts.open(probe.data) as doc, doc._access() as access:
        honest_navigation = access.verify_flattened(
            tuple((p.ref.object_number, p.ref.generation) for p in doc.pages),
            captured["written"],
        )

    active = QpdfDocument.active_content

    state = {"injected": (), "tampered": None}

    def changed_reopen(self, pages, written):
        return honest_navigation

    def changed_write(*args):
        answer = write(*args)
        saved, injected = _resave(answer.data, page_tamper)
        state["injected"] = injected
        state["tampered"] = saved
        return replace(answer, data=saved)

    def changed_reader(self):
        content = active(self)
        # Only the copy the writer returned carries the injection; the
        # input's own read stays exactly as the reader saw it.
        if getattr(self, "_data", None) != state["tampered"]:
            return content
        if not isinstance(content.actions, tuple):
            return content
        # The reader omits the page event and every definition the saved
        # file gave the injection, keeping every index valid.
        drop = {t.action for t in content.triggers if t.place == "page" and t.event == b"O"}
        drop |= {
            i for i, action in enumerate(content.actions) if action.written_in in state["injected"]
        }
        if not drop:
            return content
        keep = [i for i in range(len(content.actions)) if i not in drop]
        remap = {old: new for new, old in enumerate(keep)}
        # Sequences that only named dropped actions disappear; the surviving
        # actions' /Next indexes shift with them.
        kept_sequences = [
            (old, tuple(remap[i] for i in seq if i not in drop))
            for old, seq in enumerate(content.sequences)
        ]
        kept_sequences = [(old, seq) for old, seq in kept_sequences if seq]
        seq_remap = {old: new for new, (old, _seq) in enumerate(kept_sequences)}
        return replace(
            content,
            actions=tuple(
                replace(a, next=seq_remap[a.next])
                if a.next is not None and a.next in seq_remap
                else a
                for a in (content.actions[i] for i in keep)
            ),
            triggers=tuple(
                replace(t, action=remap[t.action]) for t in content.triggers if t.action not in drop
            ),
            sequences=tuple(seq for _old, seq in kept_sequences),
        )

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed_write)
    monkeypatch.setattr(QpdfDocument, "active_content", changed_reader)
    monkeypatch.setattr(QpdfDocument, "verify_flattened", changed_reopen)
    return data


def test_a_simultaneous_page_script_omission_fails_before_rendering(monkeypatch):
    """The audit reproduced this on the audit branch: a page open script
    injected into both returned copies, with its trigger and its action
    hidden from the shared reader, passed every structural check and was
    caught only by the inert rendering control. The raw scan rejects the
    copy inside verify_success, before any rendering control is built."""
    import pikepdf as q

    def page_script(copy):
        copy.pages[0].obj["/AA"] = copy.make_indirect(
            q.Dictionary(
                {
                    "/O": copy.make_indirect(
                        q.Dictionary({"/S": q.Name.JavaScript, "/JS": q.String("opaque-sentinel")})
                    )
                }
            )
        )

    data = _injected(monkeypatch, page_script)
    record = gate.run_mode(data, "static")
    # The write succeeded twice; the rejection is structural and names the
    # entry. No rendering control ran to find it. The scan stops at its
    # first finding: the injected entry is both an /AA and a script.
    assert record["outcome"] == "success"
    assert record["verifications"] == [pytest.approx(record["verifications"][0])]
    assert record["verifications"][0] in (
        "the static copy holds an additional-action entry",
        "the static copy holds JavaScript",
    )


def test_an_unmodified_reader_refuses_the_injected_script(monkeypatch):
    """Control: the same injection under the unmodified reader is refused
    while the writer runs, so the new scan never replaces that path."""
    from dataclasses import replace

    import pikepdf as q

    from pdfacts.backends.qpdf import QpdfDocument

    def page_script(copy):
        copy.pages[0].obj["/AA"] = copy.make_indirect(
            q.Dictionary(
                {
                    "/O": copy.make_indirect(
                        q.Dictionary({"/S": q.Name.JavaScript, "/JS": q.String("opaque-sentinel")})
                    )
                }
            )
        )

    write = QpdfDocument.write_flattened

    def changed_write(*args):
        answer = write(*args)
        saved, _ = _resave(answer.data, page_script)
        return replace(answer, data=saved)

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed_write)
    record = gate.run_mode(build(form(), 1), "static")
    assert record["outcome"] == "refused"
    assert "unaccounted field or action" in record["detail"]


def test_a_detached_definition_hidden_from_the_reader_is_refused(monkeypatch):
    """A detached action definition outside the reachable page graph, with
    the reader omitting it, is caught by the raw scan."""
    import pikepdf as q

    def dormant(copy):
        page = copy.pages[0].obj
        jump = copy.make_indirect(
            q.Dictionary({"/S": q.Name.GoTo, "/D": q.Array([page, q.Name.Fit])})
        )
        page["/Meta"] = jump
        return lambda saved: [saved.pages[0].obj["/Meta"].objgen]

    data = _injected(monkeypatch, dormant)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    assert record["verifications"] == ["the static copy holds a detached action"]


def test_a_page_level_next_is_not_a_bookmark_sibling(monkeypatch):
    """A chain of two detached jumps, with the reader omitting both, is
    refused by the raw scan before any rendering control is built."""
    import pikepdf as q

    def chain(copy):
        page = copy.pages[0].obj
        jump = copy.make_indirect(
            q.Dictionary({"/S": q.Name.GoTo, "/D": q.Array([page, q.Name.Fit])})
        )
        follower = copy.make_indirect(
            q.Dictionary({"/S": q.Name.GoTo, "/D": q.Array([page, q.Name.Fit])})
        )
        jump["/Next"] = follower
        page["/Meta"] = jump
        return lambda saved: [
            saved.pages[0].obj["/Meta"].objgen,
            saved.pages[0].obj["/Meta"]["/Next"].objgen,
        ]

    data = _injected(monkeypatch, chain)
    record = gate.run_mode(data, "static")
    assert record["verifications"] == ["the static copy holds a detached action"]


def test_an_action_chain_edge_is_not_a_bookmark_sibling(monkeypatch):
    """A /Next edge on an action dictionary is a chain, never a bookmark
    sibling; the scan names it before the definition it points to."""
    import pikepdf as q

    def chain(copy):
        page = copy.pages[0].obj
        follower = copy.make_indirect(
            q.Dictionary({"/S": q.Name.GoTo, "/D": q.Array([page, q.Name.Fit])})
        )
        head = q.Dictionary(
            {"/Next": follower, "/S": q.Name.GoTo, "/D": q.Array([page, q.Name.Fit])}
        )
        page["/Meta"] = copy.make_indirect(head)
        return lambda saved: [
            saved.pages[0].obj["/Meta"].objgen,
            saved.pages[0].obj["/Meta"]["/Next"].objgen,
        ]

    data = _injected(monkeypatch, chain)
    record = gate.run_mode(data, "static")
    # The scan stops at its first finding: the chain head is both a
    # detached definition and the /Next edge the roles do not name.
    assert len(record["verifications"]) == 1
    assert record["verifications"][0] in (
        "the static copy holds a detached action",
        "the static copy holds an unexpected /Next",
    )


def test_an_unchanged_resave_and_verified_roles_still_pass():
    """Controls: an honest copy, its unchanged resave, a retained opening
    view and structure attribute dictionaries all pass the scan."""
    from test_flatten_tagged import tagged
    from test_static_appearances import linked_pair
    from test_static_navigation import navigation

    for maker in (form, navigation, tagged, linked_pair):
        record = gate.run_mode(build(maker(), 1), "static")
        assert record["outcome"] == "success", (maker, record["verifications"])
        assert record["verifications"] == []
        resaved, _ = _resave(record["_data"])
        with gate.qpdf_engine.open(io.BytesIO(resaved), attempt_recovery=False) as raw:
            count = gate.verify_copy_actions(raw)
        assert count == gate.action_inventory(record["_data"])["actions"]
