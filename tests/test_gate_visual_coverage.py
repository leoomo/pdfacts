"""Complete frame sizes for synthetic form comparisons and blank controls."""

import math

import pytest

from synthetic.builder import build
from test_flatten_static_blank import objects
from test_gate_static_acceptance import end_to_end, gate, sha


def pages():
    # The second page has no widgets and is absent from omission checks.
    o = objects()
    o[2] = o[2].replace(b"3 0 R]", b"3 0 R 30 0 R]").replace(b"/Count 1", b"/Count 2")
    o[30] = (
        b"<< /Type /Page /Parent 2 0 R /Resources << >> /Rotate 90 "
        b"/MediaBox [0 0 90 60] /CropBox [5 5 86.25 56.75] >>"
    )
    return build(o, 1)


def test_each_page_rounds_outward_before_summing(tmp_path, monkeypatch):
    data = pages()
    status, receipt = end_to_end(tmp_path, monkeypatch, {"source": data})
    assert status == 0 and receipt["full acceptance"]
    [visual] = receipt["visuals"].values()
    omission = receipt["omissions"][sha(data)]
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            first = int(5000 * scale**2)
            second = math.ceil(51.75 * scale) * math.ceil(81.25 * scale)
            assert visual[view][str(scale)]["pixels"] == first + second
            assert omission[view][str(scale)]["pixels"] == first
    for result in receipt["inputs"][sha(data)]["modes"].values():
        assert "_sizes" not in result


@pytest.mark.parametrize("view", ["scales", "print scales"])
@pytest.mark.parametrize("delta", [-1, 1])
def test_first_public_area_cannot_validate_itself(tmp_path, monkeypatch, view, delta):
    compare = gate.compare_visual

    def change(*args, **kwargs):
        result = compare(*args, **kwargs)
        result[view]["1.5"]["pixels"] += delta
        return result

    monkeypatch.setattr(gate, "compare_visual", change)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"source": pages()})
    assert status == 1 and not receipt["full acceptance"]
    assert not receipt["visuals"]
    assert any(view in message and "1.5" in message for message in receipt["gaps"])


@pytest.mark.parametrize("view", ["scales", "print scales"])
@pytest.mark.parametrize(
    "key,value",
    [
        ("pixels", 11249),
        ("pixels", 11251),
        ("pixels", 11250.0),
        ("pages", True),
        ("blank region", True),
        ("inside", False),
        ("outside", 0.0),
    ],
)
def test_incomplete_omissions_cannot_borrow_a_shared_view(tmp_path, monkeypatch, view, key, value):
    from test_gate_omissions import scene

    compare = gate.compare_omissions

    def change(*args, **kwargs):
        result = compare(*args, **kwargs)
        result[view]["1.5"][key] = value
        return result

    monkeypatch.setattr(gate, "compare_omissions", change)
    data = scene()
    status, receipt = end_to_end(tmp_path, monkeypatch, {"source": data})
    assert status == 1 and not receipt["full acceptance"]
    modes = receipt["inputs"][sha(data)]["modes"]
    assert modes["strict"]["visual"] in receipt["visuals"]
    assert "visual" not in modes["static"]
    assert any("omission" in failure and view in failure for failure in receipt["failures"])


def test_reused_visual_must_match_each_calls_geometry(tmp_path, monkeypatch):
    from test_flatten_static import form

    run = gate.run_mode

    def change(original, mode):
        record = run(original, mode)
        if mode == "static":
            assert record["_sizes"] == [(100, 50)]
            record["_sizes"] = [(101, 50)]
        return record

    monkeypatch.setattr(gate, "run_mode", change)
    data = build(form(actions=False), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"source": data})
    assert status == 1 and not receipt["full acceptance"]
    modes = receipt["inputs"][sha(data)]["modes"]
    assert modes["strict"]["visual"] in receipt["visuals"]
    assert "visual" not in modes["static"] and "_sizes" not in modes["static"]
    assert any("incomplete" in message and "scales" in message for message in receipt["gaps"])


@pytest.mark.parametrize("key", ["widgets", "pages"])
def test_one_omission_must_be_an_integer_count(key):
    with pytest.raises(gate.VerificationError, match="omission inventory"):
        gate._check_omissions(
            {"pages": 1, "widgets": 1, key: True}, {(0, 1)}, gate.SCALES, [(100, 50)]
        )
