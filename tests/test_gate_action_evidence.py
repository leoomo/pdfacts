"""Constructed action graphs and receipt substitutions. Nothing is executed."""

import io

import pytest

from synthetic.builder import build
from test_flatten_static import form
from test_gate_static_acceptance import gate
from test_static_navigation import navigation
from test_static_pipeline import nested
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


def _tampered_apply(monkeypatch, tamper):
    """The audit's harness: both returned answers carry the injection, the
    library has already verified the honest bytes, and the shared reader
    omits the injected entries. No structural patch fakes the library."""
    from dataclasses import replace

    import pikepdf as q

    from pdfacts.edit.session import EditSession

    apply = EditSession.apply

    def changed_apply(self):
        result = apply(self)
        with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
            tamper(copy)
            out = io.BytesIO()
            copy.save(
                out,
                object_stream_mode=q.ObjectStreamMode.disable,
                deterministic_id=True,
                fix_metadata_version=False,
                compress_streams=False,
                stream_decode_level=q.StreamDecodeLevel.none,
            )
        return replace(result, data=out.getvalue())

    monkeypatch.setattr(EditSession, "apply", changed_apply)


def _hidden_page_events(monkeypatch, drop_actions):
    """The shared reader omits every page open/close event, and — in the
    audit's last row — the action each one names; indices shift to stay
    valid."""
    from dataclasses import replace

    from pdfacts.backends.qpdf import QpdfDocument

    active = QpdfDocument.active_content

    def changed_reader(self):
        content = active(self)
        if not isinstance(content.actions, tuple):
            return content
        drop = {t.action for t in content.triggers if t.place == "page"}
        drop = drop if drop_actions else set()
        triggers = tuple(t for t in content.triggers if t.place != "page")
        if not drop:
            return replace(content, triggers=triggers)
        keep = [i for i in range(len(content.actions)) if i not in drop]
        remap = {old: new for new, old in enumerate(keep)}
        sequences = [tuple(remap[i] for i in seq if i not in drop) for seq in content.sequences]
        return replace(
            content,
            actions=tuple(content.actions[i] for i in keep),
            triggers=tuple(
                replace(t, action=remap[t.action]) for t in triggers if t.action not in drop
            ),
            sequences=tuple(seq for seq in sequences if seq),
        )

    monkeypatch.setattr(QpdfDocument, "active_content", changed_reader)


@pytest.fixture
def page_script():
    import pikepdf as q

    def tamper(copy):
        copy.pages[0].obj["/AA"] = copy.make_indirect(
            q.Dictionary(
                {
                    "/O": copy.make_indirect(
                        q.Dictionary({"/S": q.Name.JavaScript, "/JS": q.String("opaque-sentinel")})
                    )
                }
            )
        )

    return tamper


def test_the_simultaneous_omission_is_refused_before_rendering(monkeypatch, page_script):
    """The audit's reproduction: a page open script in both returned
    answers, with its trigger and its action missing from the shared
    reader, passed every structural check. The raw scan rejects the copy
    inside verify_success, before any rendering control is built."""
    data = build(form(), 1)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success" and record["verifications"] == []
    _tampered_apply(monkeypatch, page_script)
    _hidden_page_events(monkeypatch, drop_actions=True)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    assert len(record["verifications"]) == 1
    assert record["verifications"][0] in (
        "the static copy holds an additional-action entry",
        "the static copy holds JavaScript",
    )


@pytest.mark.parametrize(
    ("omission", "drop_actions"),
    [
        ("reader intact", False),
        ("page triggers hidden", False),
        ("trigger and action hidden", True),
    ],
)
def test_the_omission_ladder_matches_the_audit(monkeypatch, page_script, omission, drop_actions):
    """The three audit rows: the unmodified reader refuses while the
    writer runs, hiding only the trigger leaves the action unbound, and
    hiding both lets the scan speak."""
    data = build(form(), 1)
    _tampered_apply(monkeypatch, page_script)
    if omission != "reader intact":
        _hidden_page_events(monkeypatch, drop_actions=drop_actions)
        record = gate.run_mode(data, "static")
        if omission == "page triggers hidden":
            assert record["verifications"] == ["the copy holds an action no trigger reaches"]
        else:
            assert len(record["verifications"]) == 1
            assert record["verifications"][0].startswith("the static copy holds")
    else:
        record = gate.run_mode(data, "static")
        assert record["verifications"] == ["the static copy holds JavaScript"]


def test_verified_roles_and_an_unchanged_resave_pass_the_scan():
    """The verified roles pass with zero verifications, and a resave of
    the copy passes the raw scan with the same action count."""
    import pikepdf as q

    from test_flatten_tagged import tagged
    from test_static_appearances import linked_pair
    from test_static_navigation import navigation

    for maker in (form, navigation, nested, tagged, linked_pair):
        record = gate.run_mode(build(maker(), 1), "static")
        assert record["outcome"] == "success", (maker, record["verifications"])
        assert record["verifications"] == []
        with q.open(io.BytesIO(record["_data"]), attempt_recovery=False) as copy:
            count = gate.verify_copy_actions(copy)
        assert count == gate.action_inventory(record["_data"])["actions"]


@pytest.mark.parametrize(
    ("label", "extra", "page_annots"),
    [
        ("direct entry control", {4: b"<< /AA << >> >>"}, False),
        ("indirect array child", {4: b"[<< /AA << >> >>]"}, False),
        ("direct array child", {4: b"<< /Extra [<< /AA << >> >>] >>"}, False),
        (
            "unowned role shape",
            {4: b"<< /S /GoTo /D [3 0 R /Fit] /P 3 0 R >>"},
            False,
        ),
        (
            "link shape outside pages",
            {4: b"<< /Subtype /Link /A 5 0 R >>", 5: b"<< /S /GoTo /D [3 0 R /Fit] >>"},
            False,
        ),
        ("typed unrecognized action", {4: b"<< /Type /Action /S /Trans >>"}, False),
        (
            "extra owner of a jump",
            {
                4: b"<< /Subtype /Link /A 5 0 R /Rect [0 0 10 10] >>",
                5: b"<< /S /GoTo /D [3 0 R /Fit] >>",
                6: b"<< /Alias 5 0 R >>",
            },
            True,
        ),
        (
            "alias through a nested container",
            {
                4: b"<< /Subtype /Link /A 5 0 R /Rect [0 0 10 10] >>",
                5: b"<< /S /GoTo /D [3 0 R /Fit] >>",
                6: b"<< /Deep [<< /X 5 0 R >>] >>",
            },
            True,
        ),
    ],
)
def test_the_scan_refuses_unowned_definitions(label, extra, page_annots):
    """Byte-built definitions the roles do not own: additional actions in
    direct entries, arrays and nested containers; a detached jump with a
    parent shape; a link shape off the pages; a typed transition; and an
    action a second key or container also names."""
    annots = b"/Annots [4 0 R] " if page_annots else b""
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R " + annots + b"/Resources << >>"
            b" /MediaBox [0 0 100 100] >>",
            **extra,
        },
        1,
    )
    with gate.qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as copy:
        with pytest.raises(gate.VerificationError):
            gate.verify_copy_actions(copy)
        assert not copy.get_warnings()


def test_the_scan_decodes_nothing_and_accepts_null_like_values():
    """A string that spells null is a string, a name is a name, and a
    stream is never read: the scan accepts all three and adds no QPDF
    warning."""
    from synthetic.builder import stream

    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /Extra (null) /Other /null >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /Resources << >> /MediaBox [0 0 100 100] >>",
            4: stream(b"ab", b"/Filter /FlateDecode"),
        },
        1,
    )
    with gate.qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as copy:
        assert gate.verify_copy_actions(copy) == 0
        assert not copy.get_warnings()


@pytest.mark.parametrize(
    ("label", "extra", "root", "page"),
    [
        ("unowned attribute", {4: b"<< /A << /O /Layout >> >>"}, b"", b""),
        ("non-element attribute", {}, b"", b"/A << /O /Layout >>"),
        ("empty action type", {4: b"<< /Type /Action >>"}, b"", b""),
        (
            "typed structure kid",
            {
                4: b"<< /Type /StructTreeRoot /K 5 0 R >>",
                5: b"<< /Type /Action /S /GoTo /D [3 0 R /Fit] >>",
            },
            b"/StructTreeRoot 4 0 R",
            b"",
        ),
        ("unlisted action kind", {4: b"<< /S /GoToDp >>"}, b"", b""),
        ("wide direct array", {4: b"[" + b"0 " * 131073 + b"]"}, b"", b""),
        (
            "cyclic sibling",
            {
                4: b"<< /Type /Outlines /First 5 0 R /Last 5 0 R >>",
                5: b"<< /Parent 4 0 R /Title (A) /Next 5 0 R >>",
            },
            b"/Outlines 4 0 R",
            b"",
        ),
        (
            "aliased opening jump",
            {4: b"<< /S /GoTo /D [3 0 R /Fit] >>", 5: b"<< /Extra [4 0 R] >>"},
            b"/OpenAction 4 0 R",
            b"",
        ),
    ],
)
def test_the_scan_refuses_the_review_controls(label, extra, root, page):
    """The review round's construction controls: an attribute no structure
    graph claims, a page wearing one, an empty or unlisted typed
    definition, a typed child under the structure root, a transition kind
    reached through the shared list, an array wider than the budget, a
    cyclic sibling chain, and an opening jump a second container names."""
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R " + root + b" >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Resources << >> /Parent 2 0 R /MediaBox [0 0 100 100] "
            + page
            + b" >>",
            **extra,
        },
        1,
    )
    with gate.qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as copy:
        assert not copy.get_warnings()
        with pytest.raises(gate.VerificationError):
            gate.verify_copy_actions(copy)
        assert not copy.get_warnings()


def test_the_scan_keeps_the_two_valid_controls():
    """The valid review controls: an opening GoTo is owned by the catalog
    role, and a dictionary /S is not an action and does not crash the
    kind check."""
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Resources << >> /Parent 2 0 R /MediaBox [0 0 100 100] >>",
            4: b"<< /S /GoTo /D [3 0 R /Fit] >>",
            5: b"<< /S << >> >>",
        },
        1,
    )
    with gate.qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as copy:
        assert gate.verify_copy_actions(copy) == 1
        assert not copy.get_warnings()


def test_a_referenced_stream_is_never_decoded():
    """The no-decode control with the stream actually referenced: the
    scan reads no payload of it, directly or through a nested container,
    and adds no warning."""
    from synthetic.builder import stream

    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /Extra 4 0 R /Deep [<< /Inner 4 0 R >>] >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Resources << >> /Parent 2 0 R /MediaBox [0 0 100 100] >>",
            4: stream(b"opaque-payload", b"/Filter /FlateDecode"),
        },
        1,
    )
    with gate.qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as copy:
        assert gate.verify_copy_actions(copy) == 0
        assert not copy.get_warnings()


def test_a_page_listed_link_control_passes_with_its_single_action():
    """The smallest honest copy with a retained jump: the link is listed
    on one page and its action has one incoming edge."""
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /Annots [4 0 R] /Resources << >>"
            b" /MediaBox [0 0 100 100] >>",
            4: b"<< /Subtype /Link /A 5 0 R /Rect [0 0 10 10] >>",
            5: b"<< /S /GoTo /D [3 0 R /Fit] >>",
        },
        1,
    )
    with gate.qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as copy:
        assert gate.verify_copy_actions(copy) == 1
        assert not copy.get_warnings()


def test_packed_navigation_after_renumbering():
    from test_static_parent_integration import joint, packed

    data = packed(joint(), extra=(60, 70, 71, 72, 73, 74, 75, 61, 62))
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    assert record["verifications"] == []
    with gate.qpdf_engine.open(io.BytesIO(record["_data"]), attempt_recovery=False) as copy:
        first, second = copy.pages[0].obj.Annots
        assert "/A" not in first
        assert second.A.objgen != (62, 0)
        assert bytes(second.A.URI) == b"https://example.invalid/kept"
        assert gate.verify_copy_actions(copy) == 1


@pytest.mark.parametrize("kind", [b"GoTo", b"URI", b"ResetForm", b"Hide"])
def test_a_structure_claim_cannot_authorize_an_action_kind(kind):
    objects = nested()
    objects[21] = b"<< /S /" + kind + b" /P 20 0 R /Pg 3 0 R /K 0 >>"
    # Start from the tagged graph, without widgets or their event dictionaries.
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R /StructTreeRoot 20 0 R >>"
    objects[3] = (
        b"<< /Type /Page /Parent 2 0 R /Resources << >> /StructParents 3 "
        b"/MediaBox [0 0 100 100] /Contents 4 0 R >>"
    )
    data = build({i: objects[i] for i in (1, 2, 3, 4, 20, 21, 22)}, 1)
    with gate.qpdf_engine.open(io.BytesIO(data), attempt_recovery=False) as copy:
        with pytest.raises(gate.VerificationError, match="detached action"):
            gate.verify_copy_actions(copy)


def test_repeated_parent_array_visits_consume_the_scan_budget():
    # The array has one definition and many independent index entries.
    rows = b" ".join(b"%d 6 0 R" % n for n in range(512))
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /StructTreeRoot 4 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Resources << >> /Parent 2 0 R /MediaBox [0 0 100 100] >>",
            4: b"<< /Type /StructTreeRoot /ParentTree 5 0 R >>",
            5: b"<< /Nums [" + rows + b"] >>",
            6: b"[" + b"null " * 256 + b"]",
        },
        1,
    )
    with gate.qpdf_engine.open(io.BytesIO(data), attempt_recovery=False) as copy:
        with pytest.raises(gate.VerificationError, match="excessive static action scan"):
            gate.verify_copy_actions(copy)
