"""Constructed text editing events. Never run the opaque payloads (#413)."""

import io
import zlib
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_static import ACTION, BLUE, FIRST, SECOND
from test_flatten_static_blank import objects, packed, snapshot
from test_static_pipeline import nested, packed_form
from test_static_revisions import update

PAYLOAD = b"opaque-stream-sentinel"
VALIDATE = b"<< /Type /Action /S /JavaScript /JS 15 0 R >>"


def event_form(filter_entry=b"/Filter [/FlateDecode]"):
    o = objects()
    o[5] = o[5].replace(b"/AA <<", b"/AA << /V 14 0 R")
    o[14] = VALIDATE
    o[15] = stream(zlib.compress(PAYLOAD) if filter_entry else PAYLOAD, filter_entry)
    return o


@pytest.mark.parametrize("storage", ["plain", "packed", "incremental"])
@pytest.mark.parametrize("entry", [b"", b"/Filter /FlateDecode", b"/Filter [/FlateDecode]"])
def test_one_receipt_per_trigger_and_no_script_in_the_copy(storage, entry):
    o = event_form(entry)
    data = build(o, 1) if storage == "plain" else packed(o)
    if storage == "incremental":
        data = update(packed({**o, 5: objects()[5]}), o[5])
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.removed_actions == tuple(
        p.RemovedAction(widget=ref, event=event, kind="JavaScript")
        for ref, event in [(FIRST, "K"), (FIRST, "F"), (FIRST, "V"), (SECOND, "F")]
    )
    assert result.static_loss.blank_widgets == 1 and not result.static_loss.field_actions
    assert "sentinel" not in repr(result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        assert "/AcroForm" not in doc.Root and not doc.get_warnings()
        assert next(iter(doc.pages[0].Resources.XObject.values())).read_bytes() == BLUE
        for obj in doc.objects:
            if isinstance(obj, (q.Stream, q.Dictionary)):
                assert not {"/JS", "/AA", "/FT"} & set(obj.keys())
            if isinstance(obj, q.Stream):
                assert PAYLOAD not in obj.read_bytes()
    for order in [(2, 1), (1, 2, 2), (0, 2, 1)]:
        with pytest.raises(ValueError):
            replace(result, removed_actions=tuple(result.removed_actions[i] for i in order))


@pytest.mark.parametrize("slot", [b"K", b"F", b"V"])
@pytest.mark.parametrize("compressed", [True, False])
def test_plain_and_stream_actions_follow_the_same_owner_rules(slot, compressed):
    o = nested()
    o[12] = o[12].replace(b"/K 10 0 R /F 11 0 R", b"/" + slot + b" 26 0 R")
    o[26] = VALIDATE.replace(b"15 0 R", b"27 0 R")
    o[27] = stream(PAYLOAD)
    data = packed_form(o) if compressed else build(o, 1)
    result = snapshot(data)
    (field,) = result.static_loss.field_actions
    assert field.event == slot.decode() and field.field.object_number == 12
    assert result.removed_actions == (p.RemovedAction(widget=FIRST, event="K", kind="JavaScript"),)
    o[26] = ACTION
    del o[27]
    direct = snapshot(packed_form(o) if compressed else build(o, 1))
    assert (
        direct.static_loss == result.static_loss
        and direct.removed_actions == result.removed_actions
    )


def test_separate_terminal_field_receipt_order():
    o = nested()
    o[12] = o[12].replace(b"/AA <<", b"/AA << /V 26 0 R")
    o[26] = ACTION
    result = snapshot(build(o, 1))
    loss = result.static_loss
    k, f, v = loss.field_actions
    assert [a.event for a in (k, f, v)] == ["K", "F", "V"]
    for invalid in [(v, f), (k, v, f), (f, v, v)]:
        with pytest.raises(ValueError):
            replace(loss, field_actions=invalid)


def shared_events():
    o = nested()
    o[5] = o[5].replace(b"/K 10 0 R", b"/F 11 0 R /V 26 0 R /K 10 0 R")
    o[6] = o[6].replace(b"/DA", b"/AA << >> /DA")
    o[12] = o[12].replace(b"/AA <<", b"/AA << /V 26 0 R")
    o[26] = ACTION
    o[27] = ACTION  # Unused, still part of the definition inventory.
    return o


@pytest.mark.parametrize("packed_input", [False, True])
def test_shared_definitions_count_once_per_written_owner_and_event(packed_input):
    o = shared_events()
    result = snapshot(packed_form(o) if packed_input else build(o, 1))
    owner = p.FieldRef(object_number=12, generation=0, path=None)
    assert result.removed_actions == tuple(
        p.RemovedAction(widget=FIRST, event=k, kind="JavaScript") for k in ("K", "F", "V")
    )
    assert result.static_loss.field_actions == tuple(
        p.RemovedFieldAction(field=owner, event=k, kind="JavaScript") for k in ("K", "F", "V")
    )
    # All incoming counts are still correct, but definitions now span different events.
    o[5] = o[5].replace(b"/F 11 0 R /V 26", b"/F 26 0 R /V 11")
    with pytest.raises(p.FlattenFailedError, match="shared or unverified static action"):
        snapshot(packed_form(o) if packed_input else build(o, 1))


@pytest.mark.parametrize("damage", ["missing", "extra", "duplicate", "unused", "saved"])
def test_independent_inventory_must_match_each_binding_and_definition(monkeypatch, damage):
    read = QpdfDocument.active_content
    changed = []

    def altered(self):
        actual = read(self)
        if damage == "saved" and not changed:
            changed.append("input")
            return actual
        changed.append(damage)
        rows = actual.triggers
        if damage == "saved":
            (opening,) = rows
            return replace(actual, triggers=(opening, opening))
        if damage == "unused":
            assert actual.actions[-1].written_in == (27, 0)
            return replace(actual, actions=actual.actions[:-1])
        widget = next(t for t in rows if t.owner == (5, 0) and t.event == b"V")
        field = next(t for t in rows if t.owner == (12, 0) and t.event == b"V")
        if damage == "missing":
            return replace(actual, triggers=tuple(t for t in rows if t != field))
        if damage == "extra":
            return replace(actual, triggers=(*rows, widget))
        return replace(actual, triggers=tuple(widget if t == field else t for t in rows))

    monkeypatch.setattr(QpdfDocument, "active_content", altered)
    with pytest.raises(p.FlattenFailedError, match="unverified static copy actions"):
        snapshot(packed_form(shared_events()))
    assert changed == (["input", "saved"] if damage == "saved" else [damage])


@pytest.mark.parametrize(
    "number,old,new",
    [
        (5, b"/V 14 0 R", b"/C 14 0 R"),
        (5, b"/V 14 0 R", b"/Fo 14 0 R"),
        (5, b"/V 14 0 R", b"/V 14 0 R /#56 14 0 R"),
        (5, b"/V 14 0 R", b"/V 14 1 R"),
        (5, b"/V 14 0 R", b"/V 10 0 R"),
        (5, b"/V 14 0 R", b""),
        (6, b"/F 12 0 R", b"/V 14 0 R"),
        (14, b"/JS 15", b"/JS 15 0 R /Next 10"),
        (14, b"/JS 15", b"/JS 15 0 R /Other 15"),
        (14, b"15 0 R", b"15 1 R"),
        (15, b"/Length", b"/Subtype /Form /Length"),
        (15, b"/Length", b"/F (external) /Length"),
        (15, b"/Length", b"/DecodeParms << >> /Length"),
        (15, b"/Length", b"/Resources null /Length"),
        (15, b"[/FlateDecode]", b"[/FlateDecode /FlateDecode]"),
        (15, b"[/FlateDecode]", b"/ASCIIHexDecode"),
        (15, b"[/FlateDecode]", b"null"),
        (15, b"[/FlateDecode]", b"[]"),
    ],
)
def test_unverified_owner_or_storage_stays_refused(number, old, new):
    o = event_form()
    assert old in o[number]
    o[number] = o[number].replace(old, new, 1)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("extra", [b"[15 0 R]", b"<< /Other 15 0 R >>", b"[14 0 R]", VALIDATE])
def test_extra_edges_in_detached_objects_fail(extra):
    o = {**event_form(), 16: extra}
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o))


@pytest.mark.parametrize(
    "payload",
    [
        b"bad",
        zlib.compress(b""),
        zlib.compress(PAYLOAD)[:-1],
        zlib.compress(PAYLOAD) + b"extra",
        zlib.compress(b"x" * (8 * 1024 * 1024 + 1)),
    ],
)
def test_incomplete_or_excessive_stream(payload):
    o = event_form()
    o[15] = stream(payload, b"/Filter /FlateDecode")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_ordinary_modes_keep_rejecting_field_events(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(event_form(), 1)).add(op).apply()


@pytest.mark.parametrize("what", ["receipt", "saved"])
def test_lost_validation_receipt_or_reintroduced_binding(monkeypatch, what):
    write = QpdfDocument.write_flattened
    calls = []

    def changed(*args):
        written = write(*args)
        calls.append(True)
        if what == "receipt":
            return replace(written, removed=tuple(t for t in written.removed if t.event != b"V"))
        with q.open(io.BytesIO(written.data)) as doc:
            doc.Root.Left = doc.make_indirect(
                q.Dictionary(S=q.Name.JavaScript, JS=doc.make_stream(PAYLOAD))
            )
            out = io.BytesIO()
            doc.save(out)
            return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(event_form(), 1))
    assert calls == [True]


def test_action_streams_share_the_decoded_budget_with_the_saved_artwork():
    o = event_form()
    eight_mib = stream(zlib.compress(b"x" * (8 * 1024 * 1024)), b"/Filter /FlateDecode")
    for action, payload in [(10, 20), (11, 21), (12, 22), (14, 15)]:
        o[action] = VALIDATE.replace(b"15 0 R", b"%d 0 R" % payload)
        o[payload] = eight_mib
    # Four legal streams use up all 32 MiB before the page and Form.
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
    o[15] = stream(PAYLOAD)
    assert len(snapshot(build(o, 1)).removed_actions) == 4
