"""Public rendering follows actual copy bytes even when controls coincide (#466)."""

import pytest

from synthetic.builder import build
from test_flatten_static import form
from test_gate_static_acceptance import end_to_end, gate, sha


def run_pair(tmp_path, monkeypatch, *, distinct=True):
    # All four modes accept this constructed one-page form. Extra whitespace
    # after EOF survives in the output but disappears on control serialization.
    data = build(form(actions=False), 1)
    run = gate.run_mode

    def copy(original, mode):
        record = run(original, mode)
        assert not record["verifications"]
        if mode == "static" and distinct:
            record["_data"] += b"\n"
            record["output"] = sha(record["_data"])
        return record

    monkeypatch.setattr(gate, "run_mode", copy)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"source": data})
    modes = receipt["inputs"][sha(data)]["modes"]
    assert (modes["default"]["output"] != modes["static"]["output"]) == distinct
    return status, receipt, modes


@pytest.mark.parametrize("distinct", [True, False])
def test_one_control_comparison_and_exact_public_coverage(tmp_path, monkeypatch, distinct):
    import pdfacts as p

    render = p.Page.render
    calls = []

    def observe(page, **kwargs):
        calls.append(kwargs["scale"])
        return render(page, **kwargs)

    monkeypatch.setattr(p.Page, "render", observe)
    status, receipt, modes = run_pair(tmp_path, monkeypatch, distinct=distinct)
    assert status == 0 and receipt["full acceptance"]
    [visual] = receipt["visuals"].values()
    assert {m["visual"] for m in modes.values()} == set(receipt["visuals"])
    hashes = {m["output"] for m in modes.values()}
    assert len(hashes) == 1 + distinct
    assert calls == list(gate.SCALES) * len(hashes)
    assert visual["public outputs"] == {
        digest: {
            str(scale): {"pages": 1, "pixels": int(5000 * scale**2), "public difference": 0}
            for scale in gate.SCALES
        }
        for digest in hashes
    }


@pytest.mark.parametrize("fault", ["pixel", "shape"])
def test_a_second_output_must_match_the_direct_view(tmp_path, monkeypatch, fault):
    from dataclasses import replace

    import pdfacts as p

    render = p.Page.render
    seen = 0

    def change(page, **kwargs):
        nonlocal seen
        bitmap = render(page, **kwargs)
        seen += 1
        if seen != 6:
            return bitmap
        if fault == "shape":
            return render(page, pixel_format="rgb", scale=1)
        return replace(bitmap, data=bytes([bitmap.data[0] ^ 1]) + bitmap.data[1:])

    monkeypatch.setattr(p.Page, "render", change)
    status, receipt, modes = run_pair(tmp_path, monkeypatch)
    assert status == 1 and not receipt["full acceptance"]
    assert modes["default"]["visual"] in receipt["visuals"]
    assert "visual" not in modes["static"]
    assert any("public" in item and "1.5" in item for item in receipt["failures"] + receipt["gaps"])


@pytest.mark.parametrize("stage", ["first", "reused"])
@pytest.mark.parametrize("fault", ["scale", "page", "area", "missing", "bool", "difference"])
def test_missing_or_changed_public_evidence_invalidates_one_output(
    tmp_path, monkeypatch, stage, fault
):
    name = "compare_visual" if stage == "first" else "_public_view"
    check = getattr(gate, name)

    def damage(*args, **kwargs):
        result = check(*args, **kwargs)
        measurements = result["scales"] if stage == "first" else result
        row = measurements["1.5"]
        if fault == "scale":
            del measurements["1.5"]
        elif fault == "page":
            row["pages"] -= 1
        elif fault == "area":
            row["pixels"] = 0
        elif fault == "missing":
            del row["public difference"]
        elif fault == "bool":
            row["public difference"] = False
        else:
            row["public difference"] = 1
        return result

    monkeypatch.setattr(gate, name, damage)
    status, receipt, modes = run_pair(tmp_path, monkeypatch)
    assert status == 1 and not receipt["full acceptance"]
    assert "visual" not in modes["static"]
    if stage == "first":
        assert not receipt["visuals"]
    else:
        visual = receipt["visuals"][modes["default"]["visual"]]
        assert set(visual["public outputs"]) == {modes["default"]["output"]}
        assert any("public" in item and "1.5" in item for item in receipt["failures"])


def test_stale_output_hash_cannot_reuse_a_public_result(tmp_path, monkeypatch):
    data = build(form(actions=False), 1)
    run = gate.run_mode

    def stale(original, mode):
        record = run(original, mode)
        if mode == "static":
            record["_data"] += b"\n"
        return record

    monkeypatch.setattr(gate, "run_mode", stale)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"source": data})
    assert status == 1 and not receipt["full acceptance"]
    modes = receipt["inputs"][sha(data)]["modes"]
    assert "visual" not in modes["static"]
    assert modes["strict"]["visual"] in receipt["visuals"]
    assert any("public output hash mismatch" in failure for failure in receipt["failures"])
