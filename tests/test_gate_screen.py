"""Two independent views of synthetic forms with screen-only text."""

import io

import pikepdf as q
import pytest

from synthetic.builder import build
from test_flatten_static import form
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_screen import screen


def test_print_overlay_excludes_only_the_screen_slot(tmp_path, monkeypatch):
    data = build(screen(), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"pair": data})
    assert status == 0, (receipt["failures"], receipt["gaps"])
    mode = receipt["inputs"][sha(data)]["modes"]["static"]
    assert mode["loss"]["screen_only_widgets"] == [[0, 0, 5, 0]]
    assert ":print:" in mode["visual"]
    visual = receipt["visuals"][mode["visual"]]
    for view in ("scales", "print scales"):
        assert [visual[view][str(s)]["changed"] for s in gate.SCALES] == [0, 0, 0, 0]


@pytest.mark.parametrize("flags", [b"", b"/F 0"])
def test_hide_only_screen_and_keep_printable_ink(flags):
    data = build(screen(flags), 1)
    assert gate.verify_overlay(data) == set()
    hidden = gate._print_control(data, {(0, 0)}, set())
    with q.open(io.BytesIO(hidden), attempt_recovery=False) as pdf:
        assert [x.F for x in pdf.pages[0].Annots] == [2, 4]
    for scale in gate.SCALES:
        rgb = gate.render(hidden, 0, True, scale, printing=True)
        assert tuple(rgb[int(30 * scale), int(20 * scale)]) == (255, 255, 255)
        assert tuple(rgb[int(30 * scale), int(60 * scale)]) == (0, 0, 255)


@pytest.mark.parametrize("bad", [set(), {(0, 1)}, {(0, 0), (0, 1)}])
def test_bad_screen_slots_stop_before_rendering(bad, monkeypatch):
    monkeypatch.setattr(gate, "render", lambda *a, **kw: pytest.fail("rendered"))
    with pytest.raises(gate.VerificationError):
        gate._print_control(build(screen(), 1), bad, set())


def test_no_active_screen_reference(monkeypatch):
    monkeypatch.setattr(gate, "verify_overlay", lambda *a: pytest.fail("opened overlay"))
    with pytest.raises(gate.VerificationError):
        gate._print_control(build(form(), 1), {(0, 0)}, set())


def test_screen_and_omission_use_distinct_controls(tmp_path, monkeypatch):
    from test_gate_omissions import scene

    data = scene().replace(b"/F 4", b"/F 0", 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"mixed": data})
    assert status == 0, (receipt["failures"], receipt["gaps"])
    omission = receipt["omissions"][sha(data)]
    assert omission["widgets"] == 1
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = omission[view][str(scale)]
            assert row["inside"] == row["outside"] == 0


@pytest.mark.parametrize(
    ("fault", "display", "printing"),
    [
        ("always on", True, False),
        ("always off", False, True),
        ("shift", False, True),
        ("neighbour", True, False),
        ("lost", False, False),
    ],
)
def test_incorrect_placements_fail_structure_and_pixels(fault, display, printing):
    from dataclasses import replace

    from test_flatten_static_blank import snapshot

    data = build(screen(), 1)
    answer = snapshot(data)
    assert gate.verify_overlay(data) == set()
    slots = {(0, 0)}
    control = gate._print_control(data, slots, set())
    with q.open(io.BytesIO(answer.data), attempt_recovery=False) as doc:
        stream = doc.pages[0].Contents[-1]
        opening = b"/OC /PdfactsScreen BDC\n"
        closing = b"EMC\n"
        left = b"q 1 0 0 1 10 10 cm /PdfactsW0 Do Q\n"
        right = b"q 1 0 0 1 50 10 cm /PdfactsW1 Do Q\n"
        commands = stream.read_bytes()
        assert commands.endswith(opening + left + closing + right)
        wrong = {
            "always on": left + right,
            "always off": right,
            "shift": opening + left.replace(b"10 10", b"11 10") + closing + right,
            "neighbour": left + opening + right + closing,
            "lost": opening + left + closing,
        }
        stream.write(commands.split(opening)[0] + wrong[fault])
        changed = gate._save_control(doc)
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, replace(answer, data=changed))
    gate.inert_walk(changed)
    visual = gate.compare_visual(
        data,
        changed,
        changed,
        gate.page_facts(data, slots),
        [set()],
        gate.SCALES,
        print_control=control,
    )
    for view, matches in (("scales", display), ("print scales", printing)):
        for scale in gate.SCALES:
            assert (visual[view][str(scale)]["changed"] == 0) is matches
    assert visual["failures"] or visual["findings"]


def test_receipt_must_match_the_actual_nonprinting_slot():
    from dataclasses import replace

    from test_flatten_static import FIRST, SECOND
    from test_flatten_static_blank import snapshot

    data = build(screen(), 1)
    answer = snapshot(data)
    for wrong in ((), (SECOND,), (FIRST, SECOND)):
        loss = replace(answer.static_loss, screen_only_widgets=wrong)
        with pytest.raises(gate.VerificationError, match="screen-only widgets"):
            gate.verify_placements(data, replace(answer, static_loss=loss))
    for wrong in ((FIRST, FIRST), (SECOND, FIRST)):
        with pytest.raises(ValueError):
            replace(answer.static_loss, screen_only_widgets=wrong)
    with pytest.raises(ValueError):
        replace(answer.static_loss, normalized_markers=(FIRST,))
