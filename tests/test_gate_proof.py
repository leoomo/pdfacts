"""Exact optional evidence channels on synthetic forms. No rendering."""

import copy
import sys
from pathlib import Path

import pytest

from synthetic.builder import build
from test_flatten_compatible import missing
from test_static_marker_integration import slots

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench" / "gates"))
import static_acceptance as gate  # noqa: E402


def widget(position, number):
    return dict(
        page_index=0, annotation_index=position, kind="Widget", object_number=number, generation=0
    )


def cases(mode, make):
    # Exercise one successful call in isolation. Only its mode may
    # appear in the proof. Other calls have no successful record here.
    data = build(make(), 1)
    item = gate.run_mode(data, mode)
    assert item["outcome"] == "success" and not item["verifications"]
    key = gate.sha(data)
    modes = {m: {"outcome": "refused"} for m in gate.MODES}
    modes[mode] = item
    item["output"] = "a" * 64  # Fixed digest for this comparison only.
    return key, {"inputs": {key: {"modes": modes}}}, "a" * 64


@pytest.fixture(scope="module")
def marked():
    key, batch, output = cases("static", slots)
    # The first slot is blank, the second is a marker, and the third
    # carries saved artwork. Field 12 has two editing events.
    loss = dict(
        fields=3,
        widgets=3,
        blank_widgets=1,
        alternate_names=1,
        unlinked_widgets=0,
        retained_links=0,
        retained_bookmarks=0,
        discarded_bookmarks=0,
        discarded_widget_lists=0,
        discarded_field_declarations=0,
        discarded_widget_dates=0,
        discarded_field_alternate_names=0,
        discarded_empty_extensions=0,
        isolated_text_slots=0,
        unowned_artifacts=0,
        logical_artifacts=0,
        detached_layout_paragraphs=0,
        discarded_parent_entries=0,
        discarded_structure_titles=0,
        discarded_unlisted_links=0,
        retained_strikeouts=0,
        retained_embedded_files=0,
        discarded_document_scripts=0,
        discarded_link_actions=0,
        screen_only_widgets=[],
        normalized_spaces=[],
        overprint_widgets=[],
        cmyk_hairlines=[],
        overlapping_markers=[],
        normalized_markers=[widget(1, 6)],
        field_actions=[
            dict(field=dict(object_number=12, generation=0, path=None), event=e, kind="JavaScript")
            for e in ("K", "F")
        ],
    )
    actions = [dict(widget=widget(0, 5), event="K", kind="JavaScript", hide=[], reset_exclusions=0)]
    return key, batch, dict(output=output, pages=1, generated=[], loss=loss, removed=actions)


@pytest.mark.parametrize("channel", ["receipts", "losses"])
@pytest.mark.parametrize(
    "change",
    [
        "marker",
        "overprint",
        "cmyk",
        "field",
        "path",
        "widget",
        "kind",
        "missing",
        "extra",
        "type",
        "omitted",
        "keys",
        "order",
        "malformed",
    ],
)
def test_independent_proof(marked, channel, change):
    key, batch, original = marked
    entry = copy.deepcopy(original)
    if channel == "receipts":
        compare = gate.compare_receipts
        proof = {key: {"static": entry}}
    else:
        compare = gate.compare_losses
        proof = {key: {"removed": entry["removed"], "loss": entry["loss"]}}
    assert not compare(batch, proof)
    loss = entry["loss"]
    if change == "marker":
        loss["normalized_markers"][0]["object_number"] += 1
    elif change == "overprint":
        loss["overprint_widgets"].append(widget(2, 7))
    elif change == "cmyk":
        loss["cmyk_hairlines"].append(widget(2, 7))
    elif change == "field":
        loss["field_actions"][0]["field"]["generation"] += 1
    elif change == "path":
        loss["field_actions"][0]["field"]["path"] = [3]
    elif change == "widget":
        entry["removed"].clear()
    elif change == "kind":
        entry["removed"][0]["widget"]["kind"] = "Link"
    elif change == "missing":
        del proof[key]
    elif change == "extra":
        proof["0" * 64] = copy.deepcopy(proof[key])
    elif change == "type":
        loss["blank_widgets"] = True
    elif change == "omitted":
        del loss["field_actions"]
    elif change == "keys":
        loss["normalized_markers"][0]["private-value"] = None
    elif change == "order":
        loss["field_actions"].reverse()
    else:
        proof[key] = None
    problems = compare(batch, proof)
    assert problems and "private-value" not in repr(problems)


def test_generated_appearance_and_exact_mode_set():
    key, batch, output = cases("compatible", missing)
    ref = widget(2, 6)
    record = dict(output=output, pages=1, removed=[], generated=[ref], loss=None)
    proof = {key: {"compatible": record}}
    assert not gate.compare_receipts(batch, proof)
    proof[key]["unsupported"] = None
    assert gate.compare_receipts(batch, proof)
    del proof[key]["unsupported"]
    ref["object_number"] += 1
    assert gate.compare_receipts(batch, proof)
    del record["generated"]
    assert gate.compare_receipts(batch, proof)


@pytest.mark.parametrize(
    "text", ['{"private": 0, "private": 0}', '{"slot": {"key": 1, "key": 1}}', "not JSON"]
)
def test_invalid_proof_is_a_problem_without_echoing_it(tmp_path, text):
    path = tmp_path / "input.json"
    path.write_text(text)
    assert gate.check_proof(path, {"inputs": {}}, gate.compare_receipts) == [
        "unreadable or ambiguous proof"
    ]
