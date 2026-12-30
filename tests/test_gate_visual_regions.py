"""Synthetic visual checks for clipping and attribution to distinct widget regions."""

import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_static import BOX, form
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import end_to_end, gate
from test_static_hairline import mixed


@pytest.mark.parametrize("rect", [b"-30 10 -10 30", b"10 60 30 80"])
def test_off_page_artwork_cannot_mask_an_exterior_change(rect):
    objects = form(False)
    objects[5] = objects[5].replace(b"10 10 30 30", rect)
    original = build(objects, 1)
    # A red square at [10, 10, 30, 30] misses both the off-page widget
    # and the second widget at [50, 10, 70, 30].
    objects[3] = objects[3].replace(b"/Annots", b"/Contents 4 0 R /Annots")
    objects[4] = stream(b"1 0 0 rg 10 10 20 20 re f")
    altered = snapshot(build(objects, 1)).data
    gate.inert_walk(original)
    gate.inert_walk(altered)
    visual = gate.compare_visual(
        original, altered, altered, gate.page_facts(original), [set()], gate.SCALES
    )
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = visual[view][str(scale)]
            assert row["outside"] == row["changed"] == (20 * scale) ** 2
            assert row["saved"] == row["saved max channel"] == 0
    assert len(visual["failures"]) == 2 * len(gate.SCALES)
    assert not visual["findings"]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("region", ["blank", "drawn", "paint"])
def test_clip_before_indexing_the_rotated_crop(rotation, region):
    objects = form(False)
    objects[3] = objects[3].replace(
        b"/Annots", b"/CropBox [10 10 90 40] /Rotate %d /Annots" % rotation
    )
    with p.open(build(objects, 1)) as doc:
        geometry = doc.pages[0].geometry
    # At 2x only the 10 by 5 intersection with the lower left of the
    # crop remains. The other four rectangles lie beyond the crop.
    boxes = [(0, 0, 20, 15), (0, 20, 5, 25), (20, 41, 30, 45), (95, 20, 99, 25), (20, 2, 30, 5)]
    entries = [(p.Rect(*box), region != "paint", i) for i, box in enumerate(boxes)]
    width, height = (160, 60) if rotation in (0, 180) else (60, 160)
    drawn = set(range(len(boxes))) if region == "drawn" else set()
    masks = gate.masks(entries, drawn, width, height, geometry)
    x, y, w, h = {
        0: (0, 50, 20, 10),
        90: (0, 0, 10, 20),
        180: (140, 0, 20, 10),
        270: (50, 140, 10, 20),
    }[rotation]
    assert masks[region][y : y + h, x : x + w].all()
    assert masks[region].sum() == 200
    assert masks["outside"].sum() == width * height - 200


@pytest.mark.parametrize("blue,peak", [(b"0.996", 1), (b"0.949", 13)])
def test_saved_finding_uses_only_the_saved_peak(blue, peak):
    objects = mixed()
    original = build(objects, 1)
    # Keep a nearly blue saved square. Change cyan to red under the
    # generated checkbox, where the full channel difference is 255.
    objects[7] = stream(b"0 0 " + blue + b" rg 0 0 20 20 re f", BOX)
    objects[4] = stream(b"0 1 1 rg 0 0 100 50 re f 1 0 0 rg 50 10 20 20 re f")
    altered = snapshot(build(objects, 1)).data
    gate.inert_walk(original)
    gate.inert_walk(altered)
    visual = gate.compare_visual(
        original, altered, altered, gate.page_facts(original), [{1}], [1.0]
    )
    for view in ("scales", "print scales"):
        row = visual[view]["1.0"]
        assert row["saved"] == row["drawn"] == 400
        assert row["outside"] == 0
        assert row["saved max channel"] == peak
        assert row["max channel"] == row["drawn max channel"] == 255
    assert not visual["failures"]
    failures = gate._static_artwork_failures(visual, [1.0])
    assert sum("generated outline" in message for message in failures) == 2
    assert sum("saved artwork" in message for message in failures) == (2 if peak > 1 else 0)
    assert len(failures) == (4 if peak > 1 else 2)
    assert len(visual["findings"]) == (2 if peak > 1 else 0)
    assert all(f"max channel {peak}" in message for message in visual["findings"])


@pytest.mark.parametrize("view", ["scales", "print scales"])
@pytest.mark.parametrize("region", ["saved", "drawn"])
@pytest.mark.parametrize("value", [None, False, 1])
def test_region_peaks_are_required_for_acceptance(tmp_path, monkeypatch, view, region, value):
    compare = gate.compare_visual

    def incomplete(*args, **kwargs):
        visual = compare(*args, **kwargs)
        row = visual[view]["1.5"]
        if value is None:
            row.pop(region + " max channel", None)
        else:
            row[region + " max channel"] = value
        return visual

    monkeypatch.setattr(gate, "compare_visual", incomplete)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"form": build(form(), 1)})
    assert status == 1 and not receipt["full acceptance"]
    assert not receipt["visuals"] and receipt["gaps"]


def _change_input_pixel(monkeypatch, x, target, delta):
    render = gate.render

    def change(data, index, forms, scale, *, printing):
        pixels = render(data, index, forms, scale, printing=printing)
        if forms and printing == target and scale == 1.5:
            # One pixel at PDF y=20 on a 50-unit page. Both the saved
            # blue square and the cyan checkbox background have B=255.
            assert pixels[45, int(x * scale), 2] == 255
            pixels[45, int(x * scale), 2] = 255 - delta
        return pixels

    monkeypatch.setattr(gate, "render", change)


@pytest.mark.parametrize("printing", [False, True])
@pytest.mark.parametrize("delta", [1, 2])
@pytest.mark.parametrize("case", ["first", "reused", "generated"])
def test_static_artwork_limit_for_each_call(tmp_path, monkeypatch, capsys, case, delta, printing):
    generated = case == "generated"
    objects = mixed() if generated else form(actions=case == "first")
    if generated:
        objects[1] = objects[1].replace(b"/Fields", b"/TEST_Empty << >> /Fields")
    _change_input_pixel(monkeypatch, 60 if generated else 20, printing, delta)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"form": build(objects, 1)})
    [entry] = receipt["inputs"].values()
    modes = entry["modes"]
    marker = modes["static"]["visual"]
    assert (marker == modes["default"].get("visual")) == (case == "reused")
    [visual] = receipt["visuals"].values()
    region = "drawn" if generated else "saved"
    row = visual["print scales" if printing else "scales"]["1.5"]
    assert row[region] == 1 and row[region + " max channel"] == delta
    assert row["outside"] == 0
    assert len(receipt["findings"]) == int(not generated and delta > 1)
    assert status == int(delta > 1)
    assert receipt["full acceptance"] == (delta == 1)
    output = capsys.readouterr().out
    assert ("Accepted coverage" in output) == ("Static receipts" in output) == (delta == 1)
    if delta > 1:
        [failure] = receipt["failures"]
        assert failure.startswith("static ")
        assert ("print scale 1.5" if printing else "display scale 1.5") in failure
        assert ("generated outline" if generated else "saved artwork") in failure


def test_ordinary_saved_difference_still_reports_a_finding(tmp_path, monkeypatch):
    objects = form(False)
    objects[1] = objects[1].replace(b"/Pages", b"/Names 21 0 R /Pages")
    objects[21] = b"<< /IDS 22 0 R >>"
    objects[22] = b"<< /Names [(key) 23 0 R] >>"
    objects[23] = b"<< >>"
    _change_input_pixel(monkeypatch, 20, False, 2)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"form": build(objects, 1)})
    [entry] = receipt["inputs"].values()
    assert entry["modes"]["static"]["outcome"] == "refused"
    assert status == 0 and receipt["full acceptance"]
    [finding] = receipt["findings"]
    assert finding.startswith("default ") and "saved artwork" in finding
