"""The static acceptance gate: what it pins, runs, verifies and compares.

The gate (bench/gates/static_acceptance.py) is built here on forms the
byte-level builder made; the values expected follow from the construction
(AGENTS.md, rule 2). No action or script runs; only verified action-free
inputs and controls are rendered.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.core import runtime

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench" / "gates"))

import static_acceptance as gate  # noqa: E402

from synthetic import cases  # noqa: E402
from synthetic.builder import build  # noqa: E402
from synthetic.encryption import encrypt  # noqa: E402
from test_flatten_forms import _objects  # noqa: E402
from test_flatten_static import form as action_form  # noqa: E402
from test_flatten_static_blank import objects as blank_form  # noqa: E402
from test_static_navigation import navigation  # noqa: E402


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def corpus_of(tmp_path: Path, files: dict[str, bytes]) -> Path:
    """A corpus folder with a manifest of the files given, named by their key."""
    folder = tmp_path / "corpus"
    folder.mkdir(exist_ok=True)
    rows = ["file,bytes,sha256,source_state"]
    for name, data in files.items():
        (folder / f"{name}.pdf").write_bytes(data)
        rows.append(f"{name}.pdf,{len(data)},{sha(data)},verified")
    (folder / "manifest.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return folder


def pinned(monkeypatch, tmp_path: Path, files: dict[str, bytes]) -> Path:
    """The gate's manifest, file count and group sizes pointed at a corpus
    the test built, with the groups the library itself gives these files."""
    folder = corpus_of(tmp_path, files)
    monkeypatch.setattr(gate, "MANIFEST", folder / "manifest.csv")
    monkeypatch.setattr(gate, "MANIFEST_FILES", len(files))
    counts = {group: 0 for group in gate.GROUPS}
    for data in files.values():
        counts[gate.classify(data)] += 1
    monkeypatch.setattr(gate, "PINNED", counts)
    return folder


def test_the_manifest_is_pinned():
    rows = gate.read_manifest()
    assert len(rows) == 104
    assert len({row["file"] for row in rows}) == 104
    assert len({row["sha256"] for row in rows}) == 104


def test_inputs_are_verified_against_the_manifest(monkeypatch, tmp_path):
    data = build(action_form(), 1)
    corpus = pinned(monkeypatch, tmp_path, {"a": data})
    assert gate.load_inputs(corpus) == {sha(data): data}
    (corpus / "a.pdf").write_bytes(b"changed")
    with pytest.raises(SystemExit, match="SHA-256"):
        gate.load_inputs(corpus)
    (corpus / "a.pdf").unlink()
    with pytest.raises(SystemExit, match="missing"):
        gate.load_inputs(corpus)


def test_duplicated_and_extra_files_are_refused(monkeypatch, tmp_path):
    data = build(action_form(), 1)
    corpus = corpus_of(tmp_path, {"a": data})
    (corpus / "b.pdf").write_bytes(data)
    rows = (corpus / "manifest.csv").read_text()
    (corpus / "manifest.csv").write_text(rows + f"b.pdf,{len(data)},{sha(data)},verified\n")
    monkeypatch.setattr(gate, "MANIFEST", corpus / "manifest.csv")
    monkeypatch.setattr(gate, "MANIFEST_FILES", 2)
    with pytest.raises(SystemExit, match="same bytes twice"):
        gate.load_inputs(corpus)


@pytest.mark.parametrize(
    ("data", "group"),
    [
        (build(action_form(), 1), "eligible"),
        (build(blank_form(), 1), "eligible"),
        (cases.three_pages().data, "no-fields"),
        (encrypt(build(action_form(), 1), user="reader", owner="owner"), "encrypted"),
        (
            encrypt(build(action_form(), 1), user="", owner="owner"),
            "encrypted",
        ),
    ],
    ids=["static form", "blank form", "no fields", "encrypted", "owner password only"],
)
def test_inputs_are_classified_from_the_library(data, group):
    assert gate.classify(data) == group


def test_a_refusal_class_holds_the_place_and_the_particulars():
    detail = "no verified normal appearance at input page 0, annotation 3 (a button)"
    assert gate.outcome_class(detail) == "no verified normal appearance"


def test_the_modes_give_the_receipts_the_construction_makes():
    data = build(action_form(), 1)
    static = gate.run_mode(data, "static")
    assert static["outcome"] == "success" and static["verifications"] == []
    # Two widgets, each with a keystroke and a format trigger, in input order.
    assert static["actions"] == [
        [0, 0, 5, 0, "K", "JavaScript"],
        [0, 0, 5, 0, "F", "JavaScript"],
        [0, 1, 6, 0, "F", "JavaScript"],
    ]
    strict = gate.run_mode(data, "strict")
    assert strict["outcome"] == "refused" and "action" in strict["class"]
    assert strict["detail"].startswith(strict["class"])
    for mode in ("default", "strict", "compatible"):
        record = gate.run_mode(data, mode)
        assert record["outcome"] == "refused"
        assert record["class"] == "unsupported form field or action"
    plain = gate.run_mode(build(action_form(actions=False), 1), "default")
    assert plain["outcome"] == "success" and plain["actions"] == []


def test_a_success_reopens_without_a_form_and_keeps_the_links():
    data = build(_objects(), 1)
    record = gate.run_mode(data, "strict")
    assert record["outcome"] == "success" and record["verifications"] == []
    # The two links of the first page stay, the widgets are gone.
    assert record["retained"] == [["Link", "Link"], []]
    assert record["pages"] == 2


def test_a_failed_check_is_recorded_and_never_hidden(monkeypatch):
    monkeypatch.setattr(
        gate,
        "verify_success",
        lambda *given: (_ for _ in ()).throw(gate.VerificationError("broken")),
    )
    record = gate.run_mode(build(action_form(), 1), "static")
    assert record["outcome"] == "success"
    assert record["verifications"] == ["broken"]


def test_an_unexpected_exception_is_recorded(monkeypatch):
    class Exploding:
        def add(self, operation):
            raise TypeError("no session")

    monkeypatch.setattr(gate.pdfacts, "EditSession", lambda *given: Exploding())
    record = gate.run_mode(build(action_form(), 1), "static")
    assert record["outcome"] == "unexpected" and record["class"] == "TypeError"


def test_an_inventory_counts_widgets_and_tooltips():
    counts = gate.widget_inventory(build(action_form(), 1))
    assert counts["widgets"] == 2 and counts["saved"] == 2 and counts["blanks"] == 0
    assert counts["tooltips"] == 0
    # The blank widget carries a tooltip; no text of it is recorded.
    blank = gate.widget_inventory(build(blank_form(), 1))
    assert blank["blanks"] == 1 and blank["saved"] == 1 and blank["tooltips"] == 1


@pytest.mark.parametrize(
    "entry",
    [
        {5: b"<< /FT /Tx /T (one) /Subtype /Widget /F 4 /Rect [0 0 1 1] /AA << /K 9 0 R >> >>"},
        {
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 /OpenAction 9 0 R >>",
            9: b"<< /S /GoTo /D [3 0 R /Fit] >>",
        },
        {2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 /Names << >> >>"},
        {
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10] /Annots [4 0 R] >>",
            4: b"<< /Subtype /Link /Rect [0 0 1 1] /A << /S /URI /URI (https://a.invalid) >> >>",
        },
    ],
    ids=["a widget trigger", "an opening action", "a name tree", "a web link"],
)
def test_a_file_that_carries_an_action_is_not_inert(entry):
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10] >>",
        9: b"<< >>",
    }
    objects.update(entry)
    with pytest.raises(gate.VerificationError, match="inert|action"):
        gate.inert_walk(build(objects, 1))
    gate.inert_walk(cases.three_pages().data)


def test_the_control_is_inert_on_both_sides_and_keeps_the_rendering():
    data = build(navigation(), 1)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    original = gate.inert_control(data, record)
    copy = gate.inert_control(record["_data"], {"actions": []})
    gate.inert_walk(original)
    gate.inert_walk(copy)
    # Nothing a rendering sees was touched by the inerting, on either side.
    gate.rendering_untouched(data, original)
    gate.rendering_untouched(record["_data"], copy)
    # The soundness anchor: flattening the original-side control gives the
    # copy-side control's graph — both sides carry the same inerting. The
    # synthetic input has no trailer ID, so the copies agree as a graph.
    copied = p.EditSession(original).add(p.FlattenForms(mode="static")).apply()
    assert gate.same_copy(copied.data, copy) == "graph"
    with q.open(io.BytesIO(copy)) as pdf:
        assert "/Outlines" not in pdf.Root and "/Names" not in pdf.Root
        for obj in pdf.objects:
            if isinstance(obj, q.Dictionary):
                assert "/AA" not in obj


def test_the_control_refuses_triggers_the_receipt_does_not_hold():
    data = build(action_form(), 1)
    record = gate.run_mode(data, "static")
    record["actions"] = []
    with pytest.raises(gate.VerificationError, match="receipt"):
        gate.inert_control(data, record)


def test_navigation_is_counted_and_digested():
    data = build(navigation(), 1)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    loss = record["loss"]
    assert loss["retained_links"] == 1 and loss["retained_bookmarks"] == 3
    assert loss["discarded_bookmarks"] == 0 and loss["widgets"] == 2
    assert record["navigation"] == gate.navigation_digest(data)
    assert gate.outline_entries(data) == 3 and gate.link_count(data) == 1
    inventory = gate.action_inventory(data)
    assert inventory["triggers"] == {
        ("outline item", "GoTo"): 2,
        ("annotation", "URI"): 1,
        ("field", "JavaScript"): 3,
    }
    assert inventory["unbound"] == 0
    # The copy keeps the navigation triggers; the script triggers are gone.
    after = gate.action_inventory(record["_data"])
    assert after["triggers"] == {
        ("outline item", "GoTo"): 2,
        ("annotation", "URI"): 1,
    }
    assert after["unbound"] == 0


def test_the_masks_separate_blank_saved_and_drawn_regions():
    geometry = p.open(cases.three_pages().data).pages[0].geometry
    # The page is 400 x 300; the scale doubles it to 800 x 600.
    entries = [
        (p.Rect(0.0, 0.0, 20.0, 20.0), True, 0),
        (p.Rect(30.0, 0.0, 50.0, 20.0), False, 1),
        (p.Rect(60.0, 0.0, 80.0, 20.0), True, 2),
    ]
    regions = gate.masks(entries, {2}, 800, 600, geometry)
    assert regions["blank"].sum() == 40 * 40
    assert regions["paint"].sum() == 40 * 40
    # The third widget has no artwork, but the compatible mode drew it.
    assert regions["drawn"].sum() == 40 * 40
    assert regions["outside"].sum() == 800 * 600 - 3 * 40 * 40
    assert not (regions["blank"] & regions["paint"]).any()


def test_the_comparison_holds_a_copy_to_its_control():
    runtime.start()
    data = build(blank_form(), 1)
    record = gate.run_mode(data, "static")
    original = gate.inert_control(data, record)
    copy = gate.inert_control(record["_data"], {"actions": []})
    facts = gate.page_facts(original)
    visual = gate.compare_visual(
        original, copy, record["_data"], facts, [set() for _ in facts], [1.0]
    )
    assert visual["failures"] == []
    counts = visual["scales"]["1.0"]
    # The blank contributes no ink and the saved artwork is painted twice
    # from the same stream: nothing changes, the public render agrees.
    assert counts["changed"] == 0 and counts["public difference"] == 0
    assert counts["blank region"] > 0 and counts["saved"] == 0


def test_a_copy_that_differs_outside_the_widgets_fails():
    runtime.start()
    data = build(blank_form(), 1)
    record = gate.run_mode(data, "static")
    original = gate.inert_control(data, record)
    # A page whose own content paints in another colour than the control's.
    other = blank_form()
    other[4] = other[4].replace(b"0 1 1 rg", b"1 1 0 rg")
    changed = p.EditSession(build(other, 1)).add(p.FlattenForms(mode="static")).apply()
    assert changed.data != record["_data"]
    copy = gate.inert_control(changed.data, {"actions": []})
    facts = gate.page_facts(original)
    visual = gate.compare_visual(original, copy, changed.data, facts, [set() for _ in facts], [1.0])
    assert any("outside" in one for one in visual["failures"])


def test_outcomes_are_classified_against_a_reference():
    def modes(outcome, value, klass=None):
        one = {"outcome": outcome}
        if outcome == "success":
            one["output"] = value
        else:
            one["class"] = klass
        return {mode: dict(one) for mode in gate.MODES}

    current = {
        "inputs": {
            "a": {"modes": modes("success", "1")},
            "b": {"modes": modes("success", "2")},
            "c": {"modes": modes("refused", None, "x")},
            "d": {"modes": modes("refused", None, "y")},
        }
    }
    reference = {
        "inputs": {
            "a": {"modes": modes("success", "1")},
            "b": {"modes": modes("success", "3")},
            "c": {"modes": modes("success", "9")},
            "d": {"modes": modes("refused", None, "z")},
        }
    }
    report = gate.compare_outcomes(current, reference)
    assert report["transitions"] == {
        "same": 4,
        "changed output": 4,
        "lost success": 4,
        "changed refusal": 4,
    }
    assert report["by mode"]["default"]["lost success"] == 1
    assert report["by mode"]["default"].get("new success", 0) == 0


def test_a_pinned_matrix_is_read_as_a_reference():
    matrix = {
        "head": "a" * 40,
        "items": {
            "a": {
                "group": "eligible",
                "modes": {"static": ["success", "1"], "strict": ["refused here", None]},
            }
        },
    }
    reference = gate.as_reference(matrix)
    assert reference["inputs"]["a"]["group"] == "eligible"
    assert reference["inputs"]["a"]["modes"]["static"] == {"outcome": "success", "output": "1"}
    assert reference["inputs"]["a"]["modes"]["strict"]["class"] == "refused here"


def end_to_end(tmp_path, monkeypatch, files, **options):
    corpus = pinned(monkeypatch, tmp_path, files)
    monkeypatch.setattr(gate, "git_state", lambda: ("a" * 40, False))
    given = [
        "--commit",
        "a" * 40,
        "--corpus",
        str(corpus),
        "--out",
        str(tmp_path / "receipt.json"),
        "--scales",
        "1",
        *options.pop("extra", []),
    ]
    status = gate.main(given)
    receipt = json.loads((tmp_path / "receipt.json").read_text())
    return status, receipt


def test_a_run_over_a_small_corpus(tmp_path, monkeypatch, capsys):
    files = {
        "a": build(blank_form(), 1),
        "b": cases.three_pages().data,
        "c": encrypt(build(blank_form(), 1), user="reader", owner="owner"),
    }
    status, receipt = end_to_end(tmp_path, monkeypatch, files)
    assert status == 0, receipt["failures"]
    assert receipt["complete"] is True
    assert receipt["stats"]["inputs"] == 3
    assert receipt["stats"]["eligible"] == 1 and receipt["stats"]["union"] == 1
    assert receipt["default strict identical"] is True
    # The static success has its action and loss receipts, and its visual.
    static = receipt["inputs"][sha(files["a"])]["modes"]["static"]
    assert static["outcome"] == "success" and static["loss"]["alternate_names"] == 1
    assert static["control copy"] == "graph"
    visual = receipt["visuals"][static["visual"]]
    assert visual["control"] == "constructed"
    assert visual["control"] == "constructed" and visual["scales"]["1.0"]["changed"] == 0
    assert visual["scales"]["1.0"]["blank region"] > 0
    # The encrypted input is refused in every mode and never read further.
    encrypted = receipt["inputs"][sha(files["c"])]["modes"]
    assert all(one["class"] == "the input is encrypted" for one in encrypted.values())
    # The file without fields is refused alike in all four modes.
    empty = receipt["inputs"][sha(files["b"])]["modes"]
    assert all(one["class"] == "no verifiable AcroForm fields" for one in empty.values())
    assert "static-acceptance" in capsys.readouterr().out


def test_a_run_against_a_pinned_baseline(tmp_path, monkeypatch):
    files = {"a": build(action_form(), 1), "b": cases.three_pages().data}
    status, receipt = end_to_end(tmp_path, monkeypatch, files)
    assert status == 0
    baseline = {
        "head": "a" * 40,
        "items": {
            sha(files["a"]): {
                "group": "eligible",
                "modes": {
                    mode: [
                        receipt["inputs"][sha(files["a"])]["modes"][mode].get("detail", "success"),
                        receipt["inputs"][sha(files["a"])]["modes"][mode].get("output"),
                    ]
                    for mode in gate.MODES
                },
            },
            sha(files["b"]): {
                "group": "no-fields",
                "modes": {
                    mode: [
                        receipt["inputs"][sha(files["b"])]["modes"][mode].get("detail", "success"),
                        receipt["inputs"][sha(files["b"])]["modes"][mode].get("output"),
                    ]
                    for mode in gate.MODES
                },
            },
        },
    }
    (tmp_path / "baseline.json").write_text(json.dumps(baseline))
    status, again = end_to_end(
        tmp_path, monkeypatch, files, extra=["--baseline", str(tmp_path / "baseline.json")]
    )
    assert status == 0, again["failures"] + again["problems"]
    # Seven refusals and one static success, all as the baseline pins them.
    assert again["comparison"]["transitions"] == {"same": 1, "same refusal": 7}
    # A changed output at the pinned commit is a failure, a misclassified
    # input is refused.
    baseline["items"][sha(files["a"])]["modes"]["static"][1] = "0" * 64
    (tmp_path / "baseline.json").write_text(json.dumps(baseline))
    status, third = end_to_end(
        tmp_path, monkeypatch, files, extra=["--baseline", str(tmp_path / "baseline.json")]
    )
    assert status == 1 and any("pinned baseline" in one for one in third["failures"])
    baseline["items"][sha(files["a"])]["group"] = "encrypted"
    (tmp_path / "baseline.json").write_text(json.dumps(baseline))
    status, fourth = end_to_end(
        tmp_path, monkeypatch, files, extra=["--baseline", str(tmp_path / "baseline.json")]
    )
    assert status == 2 and fourth["problems"]


def test_a_run_against_a_previous_receipt_reports_transitions(tmp_path, monkeypatch):
    files = {"a": build(action_form(), 1), "b": cases.three_pages().data}
    status, receipt = end_to_end(tmp_path, monkeypatch, files)
    assert status == 0
    (tmp_path / "previous.json").write_text(json.dumps(receipt))
    status, again = end_to_end(
        tmp_path, monkeypatch, files, extra=["--previous", str(tmp_path / "previous.json")]
    )
    assert status == 0
    assert again["regression"]["transitions"] == {"same": 1, "same refusal": 7}
    assert set(again["regression"]["by mode"]) == set(gate.MODES)
