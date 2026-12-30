"""Fixed cohort and per-input visual summaries on constructed forms."""

import pytest

from synthetic import cases
from synthetic.builder import build
from synthetic.encryption import encrypt
from test_flatten_static import form
from test_gate_static_acceptance import end_to_end, gate, sha


@pytest.mark.parametrize("protected", [True, False])
def test_outside_success_fails_before_control_construction(
    tmp_path, monkeypatch, capsys, protected
):
    data = cases.three_pages().data
    if protected:
        data = encrypt(build(form(), 1), user="reader", owner="owner")
    called = []

    def unexpected(source, mode):
        assert source == data
        called.append(mode)
        return {"outcome": "success", "output": "a" * 64, "verifications": []}

    monkeypatch.setattr(gate, "run_mode", unexpected)
    monkeypatch.setattr(gate, "inert_control", lambda *_: pytest.fail("unclassified control"))
    status, receipt = end_to_end(tmp_path, monkeypatch, {"outside": data})
    assert called == ["default", "strict", "compatible", "static"]
    assert status == 1 and not receipt["full acceptance"]
    assert len(receipt["failures"]) == 4 and not receipt["gaps"]
    assert all("outside the eligible group" in error for error in receipt["failures"])
    assert all(receipt["stats"][key] == 0 for key in (*called, "union"))
    assert receipt["inputs"][sha(data)]["modes"]["static"]["output"] == "a" * 64
    assert "Accepted coverage" not in capsys.readouterr().out


def test_distinct_coverage_and_static_view_totals(tmp_path, monkeypatch, capsys):
    bad = form(False)
    bad[5] = bad[5].replace(b"/F 4", b"/F 2")
    files = {
        "all": build(form(False), 1),
        "static": build(form(), 1),
        "refused": build(bad, 1),
        "empty": cases.three_pages().data,
    }
    status, receipt = end_to_end(tmp_path, monkeypatch, files)
    assert status == 0, receipt["failures"]
    out = capsys.readouterr().out
    for mode in ("default", "strict", "compatible"):
        assert f"{mode} 1/3 (33.3%)" in out
    assert "static 2/3 (66.7%)" in out
    assert "union 2/3 (66.7%)" in out
    assert "Eligible inputs refused in every mode | 1" in out
    # The two one-page originals have identical drawings and controls.
    # Count each original once, even when other modes use the same pair.
    for view in ("display", "print"):
        for scale in (1, 1.5, 2, 3):
            assert (
                f"static {view} {scale:g}x | 2 pages | {int(10000 * scale**2)} pixels"
                " | saved 0 | drawn 0 | blank 0 | shared 0 | outside 0 | peak 0"
            ) in out


def test_no_coverage_claim_on_partial_run(tmp_path, monkeypatch, capsys):
    data = build(form(), 1)
    status, _ = end_to_end(tmp_path, monkeypatch, {"one": data}, extra=["--scales", "1"])
    out = capsys.readouterr().out
    assert status == 1 and "Diagnostic counts only" in out
    assert "Accepted coverage" not in out and "static display " not in out


def test_no_rate_with_an_empty_denominator(tmp_path, monkeypatch, capsys):
    status, _ = end_to_end(tmp_path, monkeypatch, {"empty": cases.three_pages().data})
    out = capsys.readouterr().out
    assert status == 0 and "No eligible inputs" in out
    assert "Accepted coverage" not in out and "static display " not in out


@pytest.mark.parametrize("view", ["scales", "print scales"])
@pytest.mark.parametrize(
    "key,value",
    [
        ("saved", None),
        ("drawn", False),
        ("shared changed", None),
        ("blank", -1),
        ("outside", 1),
        ("max channel", 256),
        ("changed", 1),
        ("pixels", 0.5),
    ],
)
def test_incomplete_or_inconsistent_regions_cannot_be_summarized(
    tmp_path, monkeypatch, capsys, view, key, value
):
    compare = gate.compare_visual

    def incomplete(*args, **kwargs):
        visual = compare(*args, **kwargs)
        row = visual[view]["1.5"]
        if value is None:
            del row[key]
        else:
            row[key] = value
        return visual

    monkeypatch.setattr(gate, "compare_visual", incomplete)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"one": build(form(), 1)})
    assert status == 1 and not receipt["full acceptance"]
    assert "Accepted coverage" not in capsys.readouterr().out
    assert not receipt["visuals"]
