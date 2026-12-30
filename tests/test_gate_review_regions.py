"""Static review guidance on synthetic inputs with measured visual differences."""

import json

import pytest

from synthetic.builder import build, stream
from test_flatten_static_blank import BLANK, snapshot
from test_gate_static_review import gate, pair, review
from test_static_hairline import mixed
from test_static_rgb_text import saved


@pytest.mark.parametrize("as_json", [False, True])
@pytest.mark.parametrize("create", [False, True])
def test_saved_lettering_fails_without_publishing_or_guessing_a_cause(
    tmp_path, capsys, create, as_json
):
    source, copy = pair(tmp_path, build(saved(), 1))
    original = copy.read_bytes()
    options = ["--json"] if as_json else []
    if create:
        copy.unlink()
        options.append("--create")
    assert review.main([*options, str(source), str(copy)]) == 1
    out, err = capsys.readouterr()
    assert not err and "private-" not in out and "sentinel" not in out
    if as_json:
        result = json.loads(out)
        assert set(result) == {"version", "status", "reason", "hint"}
        assert result["status"] == 1 and result["reason"] == "visual_failure"
        hint = result["hint"]
    else:
        assert "visual comparison failed" in out and "StaticLoss" not in out
        hint = out.splitlines()[-1]
    assert "saved artwork" in hint and "display" in hint and "print" in hint
    assert "generated" not in hint and "outside" not in hint and "text" not in hint
    assert not copy.exists() if create else copy.read_bytes() == original


def test_hint_uses_each_local_peak_and_exact_view():
    # A one-level edge remains within budget even when a different region
    # fails on the same page. Blank and exterior changes have zero allowance.
    visual = {
        view: {
            str(scale): {"saved max channel": 1, "drawn max channel": 1, "outside": 0, "blank": 0}
            for scale in gate.SCALES
        }
        for view in ("scales", "print scales")
    }
    assert review._visual_hint(visual) is None
    visual["scales"]["1.5"]["saved max channel"] = 2
    visual["scales"]["2.0"]["saved max channel"] = 255
    visual["print scales"]["3.0"]["drawn max channel"] = 2
    visual["print scales"]["1.0"]["outside"] = 1
    visual["scales"]["1.5"]["blank"] = 1
    visual["scales"]["1.5"]["private-sentinel"] = 1
    visual["print scales"]["3.0"]["message"] = "private-sentinel"
    hint = review._visual_hint(visual)
    assert "saved artwork (display 1.5x, 2x)" in hint
    assert "generated outline (print 3x)" in hint
    assert "outside widgets (print 1x)" in hint
    assert "blank widgets (display 1.5x)" in hint
    assert "private" not in hint


def test_incomplete_measurement_cannot_report_a_region(tmp_path, monkeypatch, capsys):
    source, copy = pair(tmp_path, build(saved(), 1))
    compare = gate.compare_visual

    def incomplete(*args, **kwargs):
        visual = compare(*args, **kwargs)
        del visual["print scales"]["3.0"]["saved max channel"]
        return visual

    monkeypatch.setattr(gate, "compare_visual", incomplete)
    assert review.main(["--json", str(source), str(copy)]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "version": 1,
        "status": 1,
        "reason": "incomplete_evidence",
    }


@pytest.mark.parametrize("blank", [True, False])
def test_changes_under_and_beyond_the_second_control(blank):
    objects = mixed()
    if blank:
        # The second widget has the same rectangle but no appearance or ink.
        objects[6] = (
            b"<< /FT /Tx /T (two) /Subtype /Widget /F 4 /Rect [50 10 70 30] " + BLANK + b" >>"
        )
        del objects[8], objects[11]
    original = build(objects, 1)
    # Alter the page behind the control and a second patch clear of both widgets.
    objects[4] = stream(b"0 1 1 rg 0 0 100 50 re f 1 0 0 rg 55 15 5 5 re f 85 15 5 5 re f")
    altered = snapshot(build(objects, 1)).data
    gate.inert_walk(original)
    gate.inert_walk(altered)
    visual = gate.compare_visual(
        original,
        altered,
        altered,
        gate.page_facts(original),
        [set() if blank else {1}],
        gate.SCALES,
    )
    hint = review._visual_hint(visual)
    assert "saved artwork" not in hint
    assert ("blank widgets" in hint) == blank
    assert ("generated outline" in hint) != blank
    for view in ("display", "print"):
        assert f"outside widgets ({view} 1x, 1.5x, 2x, 3x)" in hint
