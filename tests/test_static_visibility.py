"""Synthetic primary widget clicks. Never execute instructions or look up targets."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_compatible import group
from test_flatten_static import FIRST, SECOND, form, static
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import end_to_end, gate
from test_static_blank_evidence import blanks
from test_static_hairline import mixed
from test_static_navigation import navigation

STEP = b"<< /S /Hide /T (opaque-sentinel) >>"


def click(o, owner=5, head=31):
    o[owner] = o[owner].replace(b"/Subtype", b"/A %d 0 R /Subtype" % head, 1)
    o[head] = STEP[:-2] + b"/Next %d 0 R >>" % (head + 1)
    o[head + 1] = b"<< /S /Hide /H false /T <ff00> /Next %d 0 R >>" % (head + 2)
    o[head + 2] = b"<< /Type /Action /S /Hide /H true /T (not a field) >>"
    return o


def receipt(ref):
    return p.RemovedAction(widget=ref, event="A", kind="Hide", hide=(True, False, True))


@pytest.mark.parametrize("packed", [False, True])
def test_visible_state_and_exact_trigger_survive_planning(packed):
    o = click(form(False))
    if packed:
        for i in (5, 6):
            o[i + 10] = o.pop(i + 2)
            o[i] = o[i].replace(b"/N %d " % (i + 2), b"/N %d " % (i + 10))
        members = [(n, o.pop(n)) for n in (33, 32, 31, 5)]
        data = build_with_object_stream(
            o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
        )
    else:
        data = build(o, 1)
    result = snapshot(data)
    assert snapshot(data) == result
    assert result.removed_actions == (receipt(FIRST),)
    (action,) = result.removed_actions
    assert (action.hide_count, action.show_count) == (2, 1)
    assert b"opaque-sentinel" not in result.data and "sentinel" not in repr(result)
    with q.open(io.BytesIO(result.data)) as copy:
        assert "/AcroForm" not in copy.Root and "/Annots" not in copy.pages[0].obj
        assert all(
            obj.get("/S") != q.Name.Hide for obj in copy.objects if isinstance(obj, q.Dictionary)
        )
    assert gate.action_inventory(result.data)["actions"] == 0
    for mode in ("strict", "compatible"):
        with pytest.raises(p.FlattenFailedError):
            p.EditSession(data).add(p.FlattenForms(mode=mode)).apply()


def test_blank_and_drawn_slots_do_not_remove_each_others_receipts():
    o = click(click(mixed(), 6, 41))
    o[5] = o[5].replace(b"/V (value-sentinel)", b"").replace(b"/AP << /N 7 0 R >>", b"")
    result = static(o)
    assert result.static_loss.blank_widgets == 1
    assert result.generated_appearances == (SECOND,)
    assert result.removed_actions == (receipt(FIRST), receipt(SECOND))
    with pytest.raises(ValueError):
        replace(result, removed_actions=(receipt(replace(SECOND, object_number=12)),))
    with pytest.raises(ValueError):
        replace(result, removed_actions=(receipt(replace(SECOND, annotation_index=0)),))


def test_separate_group_reversed_kids_and_two_drawings():
    o = click(group(), 11, 51)
    o[4] = o[4].replace(b"/Rotate 90", b"")
    o[12] = o[12].replace(b"/F 68", b"/F 4")
    result = static(o)
    assert len(result.generated_appearances) == 2
    assert result.removed_actions == (
        receipt(next(w for w in result.generated_appearances if w.object_number == 11)),
    )


def test_independent_navigation_and_script_events():
    o = click(navigation())
    data = build(o, 1)
    result = snapshot(data)
    assert result.removed_actions[0] == receipt(FIRST)
    assert [a.event for a in result.removed_actions] == ["A", "K", "F", "F"]
    assert result.static_loss.retained_links == 1 and result.static_loss.retained_bookmarks == 3
    assert gate.run_mode(data, "static")["verifications"] == []


@pytest.mark.parametrize(
    "bad",
    [
        b"/T ()",
        b"/T (" + b"x" * 4097 + b")",
        b"/T 5 0 R",
        b"/T 40 0 R",
        b"/T [(x)]",
        b"/T /Name",
        b"/T null",
        b"/T (x) /H 1",
        b"/T (x) /H /False",
        b"/T (x) /H (true)",
        b"/T (x) /H true /Next 33 0 R /Other 42",
        b"/T (x) /Next 000000000033 0 R",
        b"/T (x) /H 41 0 R",
        b"/T (x) /H null",
        b"/T (x) /Next [33 0 R]",
        b"/T (x) /Next << /S /Hide /T (x) >>",
        b"/T (x) /Next 31 0 R",
        b"/T (x) /Next 32 0 R",
        b"/T (x) /Next 33 1 R",
        b"/T (x) /Next null",
        b"/T (x) /X null",
        b"/T (x) /Type /Other",
        b"/T (x) /H false /#48 true",
        b"/T (x) /Next 33 0 R /JS (x)",
    ],
)
def test_reject_bad_steps(bad):
    o = click(form(False))
    o[40] = b"(x)"
    o[41] = b"true"
    o[32] = b"<< /S /Hide " + bad + b" >>"
    if b"33 " not in bad:
        del o[33]
    with pytest.raises(p.FlattenFailedError):
        static(o)


@pytest.mark.parametrize(
    "damage",
    [
        "cycle",
        "tail",
        "primary",
        "dormant",
        "standalone",
        "mixed",
        "stream",
        "inline",
        "extra trigger",
        "detached cycle",
        "flags",
        "field",
    ],
)
def test_account_every_incoming_edge(damage):
    o = click(form(False))
    if damage == "cycle":
        o[33] = STEP[:-2] + b"/Next 31 0 R >>"
    if damage == "tail":
        o[40] = b"<< /Other [<< /X 33 0 R >>] >>"
    if damage == "primary":
        o[6] = o[6][:-2] + b"/A 31 0 R >>"
    if damage == "dormant":
        o[40] = b"[31 0 R]"
    if damage == "standalone":
        o[40] = STEP
    if damage == "mixed":
        o[33] = b"<< /S /ResetForm >>"
    if damage == "stream":
        o[33] = stream(b"", b"/S /Hide /T (x)")
    if damage == "inline":
        o[5] = o[5].replace(b"31 0 R", STEP)
    if damage == "extra trigger":
        o[6] = o[6][:-2] + b"/AA << /K 32 0 R >> >>"
    if damage == "detached cycle":
        o[40] = b"<< /S /Hide /T (x) /Next 40 0 R >>"
    if damage == "flags":
        o[5] = o[5].replace(b"/F 4", b"/F 6")
    if damage == "field":
        o[1] = o[1].replace(b"/Fields", b"/A 31 0 R /Fields")
    with pytest.raises(p.FlattenFailedError):
        static(o)


def test_depth_and_public_evidence_limits():
    o = click(form(False))
    for n in range(31, 62):
        o[n] = STEP[:-2] + b"/Next %d 0 R >>" % (n + 1)
    o[62] = STEP
    (item,) = static(o).removed_actions
    assert item.hide == (True,) * 32
    o[62] = STEP[:-2] + b"/Next 63 0 R >>"
    o[63] = STEP
    with pytest.raises(p.FlattenFailedError):
        static(o)
    for bad in ((), [True], (1,), (True,) * 33):
        with pytest.raises((ValueError, TypeError)):
            replace(item, hide=bad)
    with pytest.raises(ValueError):
        replace(item, event="K", kind="JavaScript")


@pytest.mark.parametrize("damage", ["flags", "sequence", "owner", "output"])
def test_independent_inventory_and_reopen(monkeypatch, damage):
    original = QpdfDocument.active_content

    def changed(self):
        facts = original(self)
        if not facts.actions:
            return facts
        if damage == "owner":
            return replace(facts, triggers=(replace(facts.triggers[0], annotation=1),))
        if damage == "flags":
            return replace(facts, actions=tuple(replace(a, hide=False) for a in facts.actions))
        return replace(facts, sequences=tuple(reversed(facts.sequences)))

    if damage == "output":
        write = QpdfDocument.write_flattened

        def damaged(self, *args, **kw):
            result = write(self, *args, **kw)
            with q.open(io.BytesIO(result.data)) as copy:
                copy.Root.Left = copy.make_indirect(
                    q.Dictionary(S=q.Name.Hide, T=q.String("opaque"))
                )
                saved = io.BytesIO()
                copy.save(saved, compress_streams=False)
            return replace(result, data=saved.getvalue())

        monkeypatch.setattr(QpdfDocument, "write_flattened", damaged)
    else:
        monkeypatch.setattr(QpdfDocument, "active_content", changed)
    with pytest.raises(p.FlattenFailedError):
        static(click(form(False)))


@pytest.mark.parametrize("owner", [5, 6])
def test_mixed_blank_pair_still_requires_no_widget_events(owner):
    with pytest.raises(p.FlattenFailedError):
        static(click(blanks(), owner))


def test_equal_instructions_are_not_sharing_but_equal_references_are():
    o = click(click(form(False)), 6, 41)
    assert static(o).removed_actions == (receipt(FIRST), receipt(SECOND))
    o[41] = o[41].replace(b"42 0 R", b"32 0 R")
    del o[42], o[43]
    with pytest.raises(p.FlattenFailedError):
        static(o)


@pytest.mark.parametrize("damage", ["missing", "changed", "slot", "index", "extra"])
def test_verify_loss_against_actual_paths(monkeypatch, damage):
    write = QpdfDocument.write_flattened

    def changed(self, *args, **kw):
        answer = write(self, *args, **kw)
        (item,) = answer.static.visibility
        path = (item,)
        if damage == "missing":
            path = ()
        elif damage == "changed":
            path = (item._replace(steps=tuple((r, not flag) for r, flag in item.steps)),)
        elif damage == "slot":
            path = (item._replace(annotation=1),)
        elif damage == "index":
            path = (item._replace(steps=tuple(reversed(item.steps))),)
        else:
            path = (item, item)
        return replace(answer, static=replace(answer.static, visibility=path))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        static(click(form(False)))


def test_control_checks_owner_order_and_original_flags():
    o = click(navigation())
    data = build(o, 1)
    record = gate.run_mode(data, "static")
    assert not record["verifications"]
    control = gate.inert_control(data, record)
    assert gate.rendering_untouched(data, control, record) == {"pages": 2, "annots": 3}
    gate.inert_walk(control)
    for i, bad in ((1, 1), (2, 6), (3, 1), (6, [True, True, False]), (6, [1, False, True])):
        altered = {**record, "actions": [row.copy() for row in record["actions"]]}
        altered["actions"][0][i] = bad
        with pytest.raises(gate.VerificationError):
            gate.inert_control(data, altered)
        with pytest.raises(gate.VerificationError):
            gate.verify_success(data, p.FlattenForms(mode="static"), snapshot(data), altered)
    o[40] = b"[32 0 R]"
    with pytest.raises(gate.VerificationError):
        gate.inert_control(build(o, 1), record)
    o.pop(40)
    o[5] = o[5].replace(b"/F 4", b"/F 6")
    with pytest.raises(gate.VerificationError):
        gate.rendering_untouched(build(o, 1), control, record)


def test_gate_receipts_and_views(tmp_path, monkeypatch):
    o = click(click(mixed(), 6, 41))
    o[5] = o[5].replace(b"/V (value-sentinel)", b"").replace(b"/AP << /N 7 0 R >>", b"")
    data = build(o, 1)
    status, report = end_to_end(tmp_path, monkeypatch, {"visibility": data})
    assert status == 0, (report["failures"], report["gaps"])
    mode = report["inputs"][gate.sha(data)]["modes"]["static"]
    assert mode["actions"] == [[0, j, 5 + j, 0, "A", "Hide", [True, False, True]] for j in (0, 1)]
    assert mode["loss"]["blank_widgets"] == 1 and mode["generated"] == [[0, 1, 6, 0]]
    assert "opaque-sentinel" not in repr(report)
    visual = report["visuals"][mode["visual"]]
    for view in ("scales", "print scales"):
        assert all(not row["outside"] and not row["blank"] for row in visual[view].values())
