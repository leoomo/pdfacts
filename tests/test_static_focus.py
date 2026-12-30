"""Focus belongs to the widget, even on a merged text field. Synthetic inputs only."""

from dataclasses import replace

import pytest

import pdfacts as p
from pdfacts.backends.protocols import ActionPlace
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_static import ACTION, FIRST, SECOND
from test_flatten_static_blank import objects, packed, snapshot
from test_gate_static_review import gate, review
from test_static_pipeline import nested


def focus():
    o = objects()
    o[6] = o[6].replace(b"/AA <<", b"/AA << /Fo 14 0 R /V 15 0 R /K 16 0 R")
    o[14] = o[15] = o[16] = ACTION
    return o


@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize("payload", ["string", "stream"])
def test_focus_is_independently_located_and_ordered(compressed, payload, capsys):
    o = focus()
    if payload == "stream":
        o[14] = b"<< /S /JavaScript /JS 18 0 R >>"
        o[18] = stream(b"opaque-sentinel")
    data = packed(o) if compressed else build(o, 1)
    result = snapshot(data)
    assert result.removed_actions == tuple(
        p.RemovedAction(widget=ref, event=event, kind="JavaScript")
        for ref, events in [(FIRST, ("K", "F")), (SECOND, ("K", "F", "V", "Fo"))]
        for event in events
    )
    assert result.static_loss.blank_widgets == 1
    assert not result.static_loss.field_actions
    assert "sentinel" not in repr(result)
    assert review.review(data, result.data) == 0
    out = capsys.readouterr().out
    assert "sentinel" not in out and "focus" in out
    with p.open(result.data) as doc:
        assert p.fields(doc) == p.widgets(doc, 0) == ()
        assert p.inspect(doc).active_content.triggers == ()
    for mode in ("default", "strict", "compatible"):
        assert gate.run_mode(data, mode)["outcome"] == "refused"


def test_focus_requires_a_widget_receipt_and_follows_validation():
    result = snapshot(build(focus(), 1))
    *before, v, fo = result.removed_actions
    for extra in ((fo, v), (fo, fo)):
        with pytest.raises(ValueError):
            replace(result, removed_actions=(*before, *extra))
    with pytest.raises(ValueError):
        p.RemovedFieldAction(
            field=p.FieldRef(object_number=6, generation=0, path=None),
            event="Fo",
            kind="JavaScript",
        )
    for args in (dict(event="Bl"), dict(event="FO"), dict(kind="Hide")):
        with pytest.raises(ValueError):
            replace(fo, **args)


@pytest.mark.parametrize("owner", [5, 12])
def test_focus_is_not_inherited_or_accepted_on_separate_fields(owner):
    o = nested()
    o[owner] = o[owner].replace(b"/AA <<", b"/AA << /Fo 26 0 R")
    o[26] = ACTION
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "damage",
    [
        "shared",
        "dormant",
        "chain",
        "nonblank",
        "painted",
        "duplicate",
        "direct",
        "indirect_map",
        "wrong_kind",
        "click",
        "blur",
        "flags",
    ],
)
def test_only_private_focus_on_a_blank_printable_text_widget(damage):
    o = focus()
    if damage == "shared":
        o = objects(all_blank=True)
        for i in [5, 6]:
            o[i] = o[i].replace(b"/AA <<", b"/AA << /Fo 14 0 R")
        o[14] = ACTION
    elif damage == "dormant":
        o[19] = b"[14 0 R]"
    elif damage == "chain":
        o[14] = ACTION.replace(b"/JS", b"/Next 10 0 R /JS")
    elif damage == "nonblank":
        o[6] = o[6].replace(b"/FT", b"/V (x) /FT")
    elif damage == "painted":
        o[5] = o[5].replace(b"/AA <<", b"/AA << /Fo 18 0 R")
        o[18] = ACTION
    elif damage == "duplicate":
        o[6] = o[6].replace(b"/Fo", b"/F#6f 18 0 R /Fo")
        o[18] = ACTION
    elif damage == "direct":
        o[6] = o[6].replace(b"14 0 R", ACTION)
    elif damage == "indirect_map":
        o[18] = o[6].split(b"/AA ")[1][:-3]
        o[6] = o[6].split(b"/AA ")[0] + b"/AA 18 0 R >>"
    elif damage == "wrong_kind":
        o[14] = b"<< /S /ResetForm >>"
    elif damage == "click":
        o[6] = o[6].replace(b"/AA", b"/A 18 0 R /AA")
        o[18] = b"<< /S /Hide /T (one) >>"
    elif damage == "blur":
        o[6] = o[6].replace(b"/Fo", b"/Bl")
    else:
        o[6] = o[6].replace(b"/F 4", b"/F 68")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "change",
    [
        dict(place=ActionPlace.FIELD),
        dict(annotation=0),
        dict(event=b"F"),
        dict(page=None, annotation=None),
    ],
)
def test_wrong_trigger_location_in_the_independent_inventory(monkeypatch, change):
    read = QpdfDocument.active_content
    seen = []

    def altered(self):
        actual = read(self)
        focus = next(t for t in actual.triggers if t.event == b"Fo")
        seen.append(focus.place)
        return replace(
            actual,
            triggers=tuple(replace(t, **change) if t == focus else t for t in actual.triggers),
        )

    monkeypatch.setattr(QpdfDocument, "active_content", altered)
    with pytest.raises(p.FlattenFailedError, match="unverified static copy actions"):
        snapshot(build(focus(), 1))
    assert seen == [ActionPlace.ANNOTATION]


def test_gate_distinguishes_focus_and_format_and_checks_ownership():
    o = focus()
    data = build(o, 1)
    r = gate.run_mode(data, "static")
    assert r["outcome"] == "success" and not r["verifications"]
    rows = r["actions"]
    assert rows[-1] == [0, 1, 6, 0, "Fo", "JavaScript"]
    for changed in (rows[:-1], rows[:-1] + [rows[-3]], rows[::-1]):
        with pytest.raises(gate.VerificationError):
            gate.inert_control(data, dict(r, actions=changed))
    for value in (b"<< /S /JavaScript /JS (x) /Next 10 0 R >>", b"[14 0 R]"):
        bad = {**o, 19 if value.startswith(b"[") else 14: value}
        with pytest.raises(gate.VerificationError):
            gate.inert_control(build(bad, 1), r)


def test_focus_cannot_be_a_click_or_claim_an_existing_drawing():
    result = snapshot(build(focus(), 1))
    fo = result.removed_actions[-1]
    click = p.RemovedAction(widget=SECOND, event="A", kind="Hide", hide=(True,))
    with pytest.raises(ValueError):
        replace(result, removed_actions=(click, fo))
    with pytest.raises(ValueError):
        replace(result, static_loss=None)
    with pytest.raises(ValueError):
        replace(result, static_loss=replace(result.static_loss, blank_widgets=0))


def test_inherited_text_type_and_empty_default_are_checked_twice():
    o = focus()
    o[1] = o[1].replace(b"[6 0 R 5 0 R]", b"[18 0 R 5 0 R]")
    o[6] = o[6].replace(b"/FT /Tx", b"/Parent 18 0 R")
    o[18] = b"<< /FT /Tx /T (group) /DV () /Kids [6 0 R] >>"
    data = build(o, 1)
    r = gate.run_mode(data, "static")
    assert r["outcome"] == "success" and not r["verifications"]
    gate.inert_control(data, r)
    o[18] = o[18].replace(b"/DV ()", b"/DV (x)")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
    with pytest.raises(gate.VerificationError):
        gate.inert_control(build(o, 1), r)
