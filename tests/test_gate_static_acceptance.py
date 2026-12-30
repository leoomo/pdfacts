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
from synthetic.builder import build, stream  # noqa: E402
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
        counts[gate.corpus_group(data)] += 1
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
    assert loss["discarded_empty_extensions"] == gate.empty_extensions(data) == 0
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


def test_a_bookmark_s_se_identity_survives_the_substitution():
    """The outline trees walk in parallel and each bookmark's title, target
    page and /SE element — /S, /Pg position, /K presence — agree; the /K
    itself is what the writer substitutes."""
    from test_static_structure_navigation import headings

    data = build(headings(), 1)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    before, after = gate.outline_items(data), gate.outline_items(record["_data"])
    assert len(before) == len(after) == 2
    for one, two in zip(before, after, strict=True):
        assert one["title"] == two["title"]
        assert one["dest"] == two["dest"] == 0
        assert one["se"] is not None and two["se"] is not None
        assert one["se"]["s"] == two["se"]["s"]
        assert one["se"]["pg"] == two["se"]["pg"] == 0
        assert one["se"]["k"] == two["se"]["k"]
    # The plain navigation digest still covers the rest of the tree.
    assert record["navigation"] == gate.navigation_digest(data)


def test_a_validation_trigger_is_recorded_with_its_payload_ownership():
    """A /V JavaScript trigger on a merged field and widget is a removed
    trigger of the validation event, beside the direct /V payload."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R] >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 100 50] >>",
        3: b"<< /Type /Page /Parent 2 0 R /Resources << >> /Annots [5 0 R] >>",
        5: b"<< /FT /Tx /T (one) /V () /Subtype /Widget /F 4 /Rect [10 10 30 30] >>",
        9: b"<< /S /JavaScript /JS (sentinel) >>",
    }
    objects[5] = objects[5][:-2] + b" /AA << /V 9 0 R >> >>"
    data = build(objects, 1)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    assert record["actions"] == [[0, 0, 5, 0, "V", "JavaScript"]]
    assert record["field_actions"] == []
    inventory = gate.action_inventory(data)
    assert inventory["triggers"] == {("field", "JavaScript"): 1}
    # The copy drops the trigger and the field's empty /V declaration.
    assert record["loss"]["fields"] == 1
    assert record["declarations"] == {
        "v direct": 1,
        "v stream": 0,
        "dv direct": 0,
        "dv stream": 0,
    }


def test_a_stream_payload_trigger_is_stripped_by_its_receipt():
    """The JS payload of a widget trigger may be an indirect compressed
    stream beside the action dictionary; the receipt holds the trigger
    without its payload, and the whole /AA goes."""
    import zlib

    payload = zlib.compress(b"never runs at all")
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [6 0 R] >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 100 50] >>",
        3: b"<< /Type /Page /Parent 2 0 R /Resources << >> /Annots [6 0 R] >>",
        6: b"<< /FT /Tx /T (two) /V () /Subtype /Widget /F 4 /Rect [50 10 70 30]"
        b" /AP << /N 7 0 R >> /AA << /K 10 0 R /F 10 0 R /V 10 0 R >> >>",
        7: b"<< /Length 3 /Subtype /Form /BBox [0 0 20 20] >>\nstream\nq Q\nendstream",
        10: b"<< /S /JavaScript /JS 20 0 R >>",
        20: b"<< /Length "
        + str(len(payload)).encode()
        + b" /Filter /FlateDecode >>\nstream\n"
        + payload
        + b"\nendstream",
    }
    data = build(objects, 1)
    record = {
        "actions": [
            [0, 0, 6, 0, "K", "JavaScript"],
            [0, 0, 6, 0, "F", "JavaScript"],
            [0, 0, 6, 0, "V", "JavaScript"],
        ],
        "field_actions": [],
    }
    control = gate.inert_control(data, record)
    gate.inert_walk(control)
    gate.rendering_untouched(data, control)
    with q.open(io.BytesIO(control), inherit_page_attributes=False, attempt_recovery=False) as pdf:
        for obj in pdf.objects:
            if isinstance(obj, q.Dictionary):
                assert "/AA" not in obj


def test_empty_private_extensions_are_counted():
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /ABCD_1 << >> /WXYZ_2 << >>"
        b" /Fields [5 0 R] >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 100 50] >>",
        3: b"<< /Type /Page /Parent 2 0 R /Resources << >> /Annots [5 0 R] >>",
        5: b"<< /FT /Tx /T (one) /V () /Subtype /Widget /F 4 /Rect [10 10 30 30] >>",
    }
    data = build(objects, 1)
    assert gate.empty_extensions(data) == 2
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    assert record["loss"]["discarded_empty_extensions"] == 2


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


def tamper(control: bytes, kind: str, pdf_pages: int) -> bytes:
    """One kind of visible change to a built control, written anew."""
    with q.open(io.BytesIO(control), inherit_page_attributes=False, attempt_recovery=False) as pdf:
        page = pdf.pages[0].obj
        annots = page.get("/Annots", [])
        if kind == "a page dictionary":
            page.Dur = 5
        elif kind == "an adjacent page":
            pdf.pages[1].obj.Rotate = 180
        elif kind == "a widget appearance":
            annots[0].AP.N.write(b"q Q")
        elif kind == "a widget rectangle":
            annots[0].Rect = q.Array([0, 0, 5, 5])
        elif kind == "a nested appearance key":
            annots[0].AP.N.Resources = q.Dictionary({"/X": 1})
        elif kind == "a link rectangle":
            annots[1].Rect = q.Array([0, 0, 4, 4])
        elif kind == "a restored link action":
            annots[1].A = q.Dictionary({"/S": q.Name.URI, "/URI": "https://x.invalid"})
        elif kind == "a repointed back-reference":
            annots[1].P = pdf.pages[1].obj
        else:
            raise AssertionError(kind)
        out = io.BytesIO()
        pdf.save(
            out,
            object_stream_mode=q.ObjectStreamMode.disable,
            deterministic_id=True,
            fix_metadata_version=False,
            compress_streams=False,
            stream_decode_level=q.StreamDecodeLevel.none,
        )
    return out.getvalue()


TAMPER_MATCH = {
    "a page dictionary": "changed the page",
    "an adjacent page": "changed the page",
    "a widget appearance": "changed an annotation",
    "a widget rectangle": "changed an annotation",
    "a nested appearance key": "changed an annotation",
    "a link rectangle": "changed an annotation",
    "a restored link action": "holds an action slot",
    "a repointed back-reference": "repointed an annotation",
}


@pytest.mark.parametrize("kind", sorted(TAMPER_MATCH), ids=lambda one: one)
def test_a_batch_catches_a_changed_control(tmp_path, monkeypatch, kind):
    """The batch compares both controls against the files they were built
    from, before rendering: each kind of visible change is caught there."""
    files = {"a": build(navigation(), 1), "b": cases.three_pages().data}
    original = files["a"]
    corpus = pinned(monkeypatch, tmp_path, files)
    monkeypatch.setattr(gate, "git_state", lambda: ("a" * 40, False))
    real = gate.inert_control

    def wrapper(data, record):
        control = real(data, record)
        if data == original:
            return tamper(control, kind, 2)
        return control

    monkeypatch.setattr(gate, "inert_control", wrapper)
    out = tmp_path / "receipt.json"
    given = [
        "--commit",
        "a" * 40,
        "--corpus",
        str(corpus),
        "--out",
        str(out),
        "--scales",
        "1",
    ]
    assert gate.main(given) == 1
    receipt = json.loads(out.read_text())
    assert any(TAMPER_MATCH[kind] in one for one in receipt["failures"]), receipt["failures"]
    assert receipt["full acceptance"] is False


def test_a_normalized_marker_keeps_its_bytes():
    """The library's own marker fixture: the nonpainting text appearance
    gains a Form subtype in the copy, and the stored bytes survive."""
    from test_static_marker_integration import slots

    data = build(slots(), 1)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    (marker,) = record["loss"]["normalized_markers"]
    assert marker[:2] == [0, 1]
    assert not record["verifications"]
    # The input has no placement calls and cannot serve as its own copy.
    from dataclasses import replace

    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    with pytest.raises(gate.VerificationError, match="placement"):
        gate.verify_placements(data, replace(result, data=data))


def test_a_detached_widget_list_is_counted():
    objects = blank_form()
    assert gate.annotation_losses(build(objects, 1))["discarded_widget_lists"] == 0
    # An unreferenced copy of the page's whole widget list is counted once.
    objects[20] = b"[ 5 0 R 6 0 R ]"
    assert gate.annotation_losses(build(objects, 1))["discarded_widget_lists"] == 1
    objects[21] = b"[ 5 0 R 6 0 R ]"
    assert gate.annotation_losses(build(objects, 1))["discarded_widget_lists"] == 2


def test_a_saved_artwork_difference_beyond_one_channel_is_a_finding():
    runtime.start()
    data = build(blank_form(), 1)
    record = gate.run_mode(data, "static")
    original = gate.inert_control(data, record)
    # A copy whose saved artwork paints in another colour than the
    # original's does, at the same rectangle.
    other = blank_form()
    other[17] = other[17].replace(b"0 0 1 rg", b"1 0 0 rg")
    changed = p.EditSession(build(other, 1)).add(p.FlattenForms(mode="static")).apply()
    copy = gate.inert_control(changed.data, {"actions": []})
    facts = gate.page_facts(original)
    visual = gate.compare_visual(original, copy, changed.data, facts, [set() for _ in facts], [1.0])
    counts = visual["scales"]["1.0"]
    assert counts["saved"] > 0 and counts["max channel"] > 1
    assert visual["failures"] == []
    assert any("saved artwork" in one for one in visual["findings"])
    assert visual["print scales"]["1.0"]["saved"] > 0
    assert any("print" in one and "saved artwork" in one for one in visual["findings"])


def test_the_proof_matrix_and_losses_are_compared(tmp_path, monkeypatch):
    files = {"a": build(navigation(), 1), "b": cases.three_pages().data}
    status, receipt = end_to_end(tmp_path, monkeypatch, files)
    assert status == 0
    matrix = {
        key: {
            mode: [
                record.get("detail", "success"),
                record.get("output"),
            ]
            for mode, record in entry["modes"].items()
        }
        for key, entry in receipt["inputs"].items()
    }
    (tmp_path / "matrix.json").write_text(json.dumps(matrix))
    losses = {
        key: {
            "loss": {
                **entry["modes"]["static"]["loss"],
                "normalized_markers": [
                    {"page_index": one[0], "annotation_index": one[1]}
                    for one in entry["modes"]["static"]["loss"]["normalized_markers"]
                ],
                "field_actions": [],
            },
            "removed": [
                {
                    "widget": {
                        "page_index": one[0],
                        "annotation_index": one[1],
                        "kind": "Widget",
                        "object_number": one[2],
                        "generation": one[3],
                    },
                    "event": one[4],
                    "kind": one[5],
                    "hide": [],
                    "reset_exclusions": 0,
                }
                for one in entry["modes"]["static"]["actions"]
            ],
        }
        for key, entry in receipt["inputs"].items()
        if entry["modes"]["static"]["outcome"] == "success"
    }
    (tmp_path / "losses.json").write_text(json.dumps(losses))
    status, again = end_to_end(
        tmp_path,
        monkeypatch,
        files,
        extra=[
            "--matrix",
            str(tmp_path / "matrix.json"),
            "--losses",
            str(tmp_path / "losses.json"),
        ],
    )
    assert status == 0, again["failures"] + again["problems"]
    assert again["matrix"]["transitions"] == {"same": 1, "same refusal": 7}
    assert again["proof losses"] == []
    # A differing loss receipt is refused as a problem.
    losses[sha(files["a"])]["loss"]["widgets"] += 1
    (tmp_path / "losses.json").write_text(json.dumps(losses))
    status, third = end_to_end(
        tmp_path,
        monkeypatch,
        files,
        extra=[
            "--matrix",
            str(tmp_path / "matrix.json"),
            "--losses",
            str(tmp_path / "losses.json"),
        ],
    )
    assert status == 2 and any("loss receipt differs" in one for one in third["problems"])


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
    # Both sides were compared before rendering, and every page and
    # annotation was visited: the input's two widgets, the copy's none.
    assert static["integrity"]["original"] == {"pages": 1, "annots": 2}
    assert static["integrity"]["copy"] == {"pages": 1, "annots": 0}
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


def test_each_view_covers_all_four_scales(tmp_path, monkeypatch):
    data = build(blank_form(), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"a": data})
    assert status == 0 and receipt["full acceptance"]
    [visual] = receipt["visuals"].values()
    for view in ("scales", "print scales"):
        assert set(visual[view]) == {"1.0", "1.5", "2.0", "3.0"}
        for scale, counts in visual[view].items():
            assert counts["pixels"] == 5000 * float(scale) ** 2
            assert counts["changed"] == 0
            assert ("public difference" in counts) == (view == "scales")


def test_a_partial_comparison_is_diagnostic_only(tmp_path, monkeypatch):
    data = build(blank_form(), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"a": data}, extra=["--scales", "1"])
    assert status == 1
    assert receipt["complete"] and not receipt["full acceptance"]
    assert any("1.5" in gap and "2.0" in gap and "3.0" in gap for gap in receipt["gaps"])
    [visual] = receipt["visuals"].values()
    assert set(visual["scales"]) == set(visual["print scales"]) == {"1.0"}


@pytest.mark.parametrize("view", ["scales", "print scales"])
@pytest.mark.parametrize("missing", ["scale", "page", "pixels"])
def test_a_missing_result_cannot_be_certified(tmp_path, monkeypatch, view, missing):
    compare = gate.compare_visual

    def incomplete(*args, **kwargs):
        visual = compare(*args, **kwargs)
        if missing == "scale":
            del visual[view]["1.5"]
        elif missing == "page":
            visual[view]["1.5"]["pages"] -= 1
        else:
            visual[view]["1.5"]["pixels"] = 0
        return visual

    monkeypatch.setattr(gate, "compare_visual", incomplete)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"a": build(blank_form(), 1)})
    assert status == 1 and not receipt["full acceptance"]
    assert not receipt["visuals"]
    assert any(view in message and "1.5" in message for message in receipt["gaps"])


@pytest.mark.parametrize("scales", ["1,1.0", "nan", "inf", "0", "-1", "1,,2", "one"])
def test_invalid_or_repeated_scales_fail_before_input_read(scales, tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        gate.main(["--commit", "a" * 40, "--corpus", str(tmp_path), "--scales", scales])
    assert exc.value.code == 2
    assert "scale" in capsys.readouterr().err


@pytest.mark.parametrize("flags", [0, 2, 6, 36, 68])
def test_check_print_eligibility_independently_of_the_overlay(flags):
    objects = action_form(actions=False)
    objects[5] = objects[5].replace(b"/F 4", b"/F %d" % flags)
    data = build(objects, 1)
    if flags == 68:
        assert len(gate.page_facts(data)[0]) == 2
    else:
        with pytest.raises(gate.VerificationError, match="print"):
            gate.page_facts(data)


def test_print_only_difference_outside_widgets_fails_even_when_display_matches():
    # The same blue square is a screen-only stamp on one page and page
    # content on the other. Only the latter should print.
    runtime.start()
    base = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
    }
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 50] /Resources << >> "
    ink = b"0 0 1 rg 0 0 20 20 re f"
    original = build(
        {
            **base,
            3: page + b"/Annots [4 0 R] >>",
            4: b"<< /Subtype /Stamp /F 0 /Rect [0 0 20 20] /AP << /N 5 0 R >> >>",
            5: stream(ink, b"/Subtype /Form /BBox [0 0 20 20] /Resources << >>"),
        },
        1,
    )
    copy = build({**base, 3: page + b"/Contents 4 0 R >>", 4: stream(ink)}, 1)
    gate.inert_walk(original)
    gate.inert_walk(copy)
    visual = gate.compare_visual(original, copy, copy, [[]], [set()], [1.0])
    assert visual["scales"]["1.0"]["changed"] == 0
    assert visual["print scales"]["1.0"]["outside"] == 400
    assert any("print" in one and "outside" in one for one in visual["failures"])


def test_structure_identifiers_keep_logical_positions_across_widget_replacement():
    from test_static_structure_ids import encode, indexed

    data = encode(indexed(), True)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success" and not record["verifications"]
    expected = {
        b"\x00\x80": ((0, 0), b"/Form"),
        b"A": ((0, 1), b"/Form"),
        b"heading": ((0,), b"/H1"),
        b"\xff": ((1,), b"/H2"),
    }
    assert gate.structure_ids(data) == gate.structure_ids(record["_data"]) == expected
    # Moving both the ID and the index slot keeps a valid bijection, but
    # the two Forms occupy different positions in the reading order.
    o = indexed()
    o[21] = o[21].replace(b"<0080>", b"(A)")
    o[25] = o[25].replace(b"(A)", b"<0080>")
    with pytest.raises(gate.VerificationError, match="wrong target"):
        gate.structure_ids(build(o, 1))
    o[40] = o[40].replace(b"21 0 R <41> 25 0 R", b"25 0 R <41> 21 0 R")
    moved = gate.structure_ids(build(o, 1))
    assert moved[b"A"] == ((0, 0), b"/Form")
    assert moved[b"\x00\x80"] == ((0, 1), b"/Form")
    o[40] = o[40].replace(b"<41> 21 0 R", b"")
    with pytest.raises(gate.VerificationError, match="missing"):
        gate.structure_ids(build(o, 1))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"<0080> 21 0 R <41> 25 0 R", b"<41> 25 0 R <0080> 21 0 R"),
        (b"<41>", b"100"),
        (b"25 0 R", b"false"),
        (b"/Names", b"/Kids"),
    ],
)
def test_structure_inventory_rejects_malformed_indices(old, new):
    from test_static_structure_ids import indexed

    o = indexed()
    o[40] = o[40].replace(old, new)
    with pytest.raises(gate.VerificationError, match="structure identifier"):
        gate.structure_ids(build(o, 1))


def test_only_controls_strip_the_verified_structure_index():
    from test_static_structure_ids import encode, indexed

    data = encode(indexed(), True)
    record = gate.run_mode(data, "static")
    output = record["_data"]
    assert gate.structure_ids(data) == gate.structure_ids(output) != {}
    original = gate.inert_control(data, record)
    copy = gate.inert_control(output, {"actions": []})
    for source, control in [(data, original), (output, copy)]:
        gate.rendering_untouched(source, control)
        gate.inert_walk(control)
        assert not gate.structure_ids(control)
        with q.open(io.BytesIO(control), attempt_recovery=False) as doc:
            assert bytes(doc.Root.StructTreeRoot.K[0].ID) == b"heading"
    assert gate.same_copy(
        p.EditSession(original).add(p.FlattenForms(mode="static")).apply().data, copy
    )


@pytest.mark.parametrize("change", ["extra", "swapped", "shared"])
def test_a_structure_index_cannot_hide_actions_or_leave_a_name_tree(change):
    from test_static_structure_ids import encode, indexed

    o = indexed()
    record = gate.run_mode(encode(o, False), "static")
    if change == "extra":
        o[40] = o[40].replace(b"/Names", b"/JS (never) /Names")
    elif change == "swapped":
        o[40] = o[40].replace(b"25 0 R", b"21 0 R")
    else:
        o[1] = o[1].replace(b"/Pages", b"/Alias 40 0 R /Pages")
    with pytest.raises(gate.VerificationError, match="not inert|structure identifier"):
        gate.inert_control(encode(o, False), record)


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("structure", ["none", "linked", "unlinked"])
def test_a_repeated_but_wrong_unlinked_count_fails(monkeypatch, packed, structure):
    from dataclasses import replace

    from test_flatten_static_blank import packed as pack_blank
    from test_static_pipeline import nested, packed_form
    from test_static_structure_ids import encode, indexed

    if structure == "none":
        data = pack_blank(blank_form()) if packed else build(blank_form(), 1)
    elif structure == "linked":
        data = encode(indexed(), packed)
    else:
        data = packed_form(nested()) if packed else build(nested(), 1)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success" and not record["verifications"]
    assert record["loss"]["unlinked_widgets"] == (3 if structure == "unlinked" else 0)
    apply = p.EditSession.apply

    def miscount(session):
        result = apply(session)
        loss = result.static_loss
        wrong = replace(loss, unlinked_widgets=loss.widgets - loss.unlinked_widgets)
        return replace(result, static_loss=wrong)

    monkeypatch.setattr(p.EditSession, "apply", miscount)
    assert gate.run_mode(data, "static")["verifications"] == [
        "the loss receipt does not agree with the file on unlinked_widgets"
    ]


def test_only_field_and_widget_labels_belong_to_the_form():
    from test_static_pipeline import nested, packed_form

    o = nested()
    o[13] = o[13].replace(b"/FT", b"/TU (ancestor) /FT")
    o[5] = o[5].replace(b"/Subtype", b"/TU (widget) /P 3 0 R /Subtype")
    o[3] = o[3].replace(b"/Resources << >>", b"/Resources << /Other 45 0 R >>")
    o[45] = b"<< /TU (resource) >>"
    o[46] = b"<< /TU (unused) >>"
    # Ancestor, shared terminal and separate widget, even with a page backlink.
    for data in (build(o, 1), packed_form(o)):
        assert gate.widget_inventory(data)["tooltips"] == 3


@pytest.mark.parametrize("source", ["stream", "trailer", "unused", "live"])
def test_referenced_widget_arrays_are_never_detached(source):
    objects = blank_form()
    objects[20] = b"[5 0 R 6 0 R]"
    if source == "stream":
        objects[21] = stream(b"", b"/Binding [<< /A 20 0 R >>]")
    elif source == "unused":
        objects[21] = b"<< /Other 22 0 R >>"
        objects[22] = b"[21 0 R [20 0 R]]"
    elif source == "live":
        objects[3] = objects[3].replace(objects[20], b"20 0 R")
    data = build(objects, 1)
    if source == "trailer":
        data = data.replace(b"/Root 1 0 R", b"/Root 1 0 R /Extra << /Names [20 0 R] >>")
    assert gate.annotation_losses(data)["discarded_widget_lists"] == 0


def test_a_stream_payload_is_not_an_incoming_reference():
    objects = blank_form()
    objects[20] = b"[5 0 R 6 0 R]"
    objects[21] = stream(b"20 0 R")
    objects[22] = b"[5 0 R 6 0 R 1]"
    objects[23] = b"[6 0 R 5 0 R]"
    assert gate.annotation_losses(build(objects, 1)) == {
        "discarded_widget_lists": 1,
        "discarded_field_declarations": 0,
        "discarded_widget_dates": 0,
        "discarded_field_alternate_names": 0,
        "unlinked_widgets": 0,
    }


def _shared_control():
    """Two page slots share one nested field. Slot zero is a link."""
    objects = action_form(actions=False)
    objects[1] = objects[1].replace(b"6 0 R 5 0 R", b"11 0 R")
    objects[2] = objects[2].replace(b"[3 0 R] /Count 1", b"[3 0 R 4 0 R] /Count 2")
    objects[4] = objects[3].replace(b"5 0 R 6 0 R", b"6 0 R")
    objects[3] = objects[3].replace(b"5 0 R 6 0 R", b"9 0 R 5 0 R")
    objects[9] = b"<< /Subtype /Link /Rect [1 1 4 4] >>"
    objects[10] = b"<< /Parent 11 0 R /FT /Tx /T <feff4e2d> /Kids [6 0 R 5 0 R] >>"
    objects[11] = b"<< /T (group) /Kids [10 0 R] >>"
    for num in (5, 6):
        objects[num] = b"<< /Parent 10 0 R /Subtype" + objects[num].split(b"/Subtype", 1)[1]
    return build(objects, 1)


def test_overlay_binds_one_terminal_to_each_of_its_actual_slots():
    data = _shared_control()
    gate.verify_overlay(data)
    gate.verify_overlay(build(action_form(actions=False), 1))


@pytest.mark.parametrize("name", [b"(one)", b"()", b"(has.period)", b"<efbbbfff>", b"<610062>"])
def test_overlay_rejects_ambiguous_names_even_when_artwork_survives(name):
    objects = action_form(actions=False)
    objects[6] = objects[6].replace(b"(two)", name)
    with pytest.raises(gate.VerificationError, match="identity"):
        gate.verify_overlay(build(objects, 1))


def test_overlay_never_opens_forms_on_an_active_input(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("active input reached forms")

    monkeypatch.setattr(gate.renderer.PdfDocument, "init_forms", forbidden)
    with pytest.raises(gate.VerificationError, match="not inert"):
        gate.verify_overlay(build(action_form(), 1))


def test_overlay_checks_all_slots_before_visual_reuse(tmp_path, monkeypatch):
    data = build(action_form(actions=False), 1)
    corpus = pinned(monkeypatch, tmp_path, {"shared": data})
    monkeypatch.setattr(gate, "git_state", lambda: ("a" * 40, False))

    def conflict(control, generated):
        raise gate.VerificationError("overlay identity mismatch")

    monkeypatch.setattr(gate, "verify_overlay", conflict)
    out = tmp_path / "receipt.json"
    status = gate.main(["--commit", "a" * 40, "--corpus", str(corpus), "--out", str(out)])
    result = json.loads(out.read_text())
    modes = result["inputs"][sha(data)]["modes"]
    assert modes["strict"]["visual"] in result["visuals"]
    assert modes["static"]["output"] == modes["strict"]["output"]
    assert status == 1 and not result["full acceptance"]
    assert any("overlay identity mismatch" in msg for msg in result["failures"])
    assert "visual" not in modes["static"]


@pytest.mark.parametrize(
    ("pages", "reason"),
    [
        ([], "page count"),
        ([{1: "group.中"}, {}], "unexpected overlay widget"),
        ([{0: "group.中"}, {0: "group.中"}], "unexpected overlay widget"),
        ([{0: "unused", 1: "group.中"}, {0: "group.中"}], "missing overlay widget"),
        ([{1: "group.中"}, {0: "group.文"}], "identity mismatch"),
        ([{1: "group.中"}, {0: "group"}], "identity mismatch"),
        ([{1: "group.中"}, {0: "group.中suffix"}], "identity mismatch"),
    ],
)
def test_overlay_requires_the_whole_name_in_the_right_slot(pages, reason):
    with pytest.raises(gate.VerificationError, match=reason) as exc:
        gate._overlay_slots(_shared_control(), pages)
    assert "group" not in str(exc.value)


def test_overlay_checks_the_utf16_length_including_the_terminator():
    # A two-unit supplementary character occurs in an otherwise ASCII name.
    objects = action_form(actions=False)
    objects[5] = objects[5].replace(b"(one)", b"<feff0061d83dde000062>")
    data = build(objects, 1)
    gate._overlay_slots(data, [{0: "a\U0001f600b", 1: "two"}])
    gate.verify_overlay(data)


def test_overlay_checks_unclaimed_terminals():
    objects = action_form(actions=False)
    objects[3] = objects[3].replace(b"5 0 R 6 0 R", b"5 0 R")
    with pytest.raises(gate.VerificationError, match="unclaimed"):
        gate.verify_overlay(build(objects, 1))


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("wrong", [0, 2])
def test_isolated_slots_are_counted_from_both_files(monkeypatch, packed, wrong):
    from dataclasses import replace

    from test_static_detached_marks import isolated, source

    data = source(isolated(), packed)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success" and not record["verifications"]
    assert record["loss"]["isolated_text_slots"] == 1
    apply = p.EditSession.apply

    def miscount(session):
        result = apply(session)
        return replace(result, static_loss=replace(result.static_loss, isolated_text_slots=wrong))

    monkeypatch.setattr(p.EditSession, "apply", miscount)
    assert gate.run_mode(data, "static")["verifications"] == [
        "placement check failed: wrong isolated text count"
    ]


def test_equal_count_does_not_cover_a_different_gap():
    from dataclasses import replace

    from test_static_detached_marks import PARAGRAPHS, isolated, snapshot

    o = isolated()
    o[31] = o[31].replace(b"58 0 R", b"58 0 R 59 0 R")
    o[59] = o[58].replace(b"/K 6", b"/K 7")
    o[6] = stream(PARAGRAPHS)
    data = build(o, 1)
    o[6] = stream(PARAGRAPHS.replace(b"/MCID 6", b"/MCID 7"))
    other = snapshot(build(o, 1))
    first = snapshot(data)
    assert first.static_loss.isolated_text_slots == other.static_loss.isolated_text_slots == 1
    with pytest.raises(gate.VerificationError, match="changed isolated text slots"):
        gate.verify_placements(data, replace(first, data=other.data))


def test_named_page_property_marks_are_not_gaps():
    from test_static_detached_marks import PARAGRAPHS, isolated

    o = isolated()
    o[5] = o[5].replace(b"/XObject", b"/Properties << /Named << /MCID 6 >> >> /XObject")
    o[6] = stream(PARAGRAPHS.replace(b"<< /MCID 6 >>", b"/Named"))
    record = gate.run_mode(build(o, 1), "static")
    assert record["outcome"] == "success" and not record["verifications"]
    assert record["loss"]["isolated_text_slots"] == 0


def test_latin_web_domain_is_checked_without_disclosing_the_target():
    from test_static_navigation import web_input

    data = web_input("https://café.invalid/sentinel".encode())
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success" and not record["verifications"]
    assert record["loss"]["retained_links"] == 1
    record.pop("_data")
    receipt = json.dumps(record, ensure_ascii=False)
    assert "sentinel" not in receipt and "invalid" not in receipt


def comparison_file(channel, key, modes):
    if channel == "matrix":
        return {key: modes}
    entry = {"group": "no-fields", "modes": modes}
    if channel == "baseline":
        return {"head": "b" * 40, "items": {key: entry}}
    entry["modes"] = {
        mode: {"outcome": "refused", "class": detail} for mode, (detail, _) in modes.items()
    }
    return {"inputs": {key: entry}}


@pytest.mark.parametrize("channel", ["matrix", "baseline", "previous"])
@pytest.mark.parametrize("fault", ["duplicate", "absent", "extra", "mode", "shape", "digest"])
def test_incomplete_comparison_is_refused(tmp_path, monkeypatch, channel, fault):
    data = cases.three_pages().data
    key = sha(data)
    modes = {mode: ["no verifiable AcroForm fields", None] for mode in gate.MODES}
    evidence = comparison_file(channel, key, modes)
    entries = evidence if channel == "matrix" else evidence.get("items", evidence.get("inputs"))
    rows = modes if channel == "matrix" else entries[key]["modes"]
    if fault == "absent":
        del entries[key]
    elif fault == "extra":
        entries["private-sentinel"] = entries[key]
    elif fault == "mode":
        del rows["default"]
    elif fault == "shape":
        rows["default"] = "private-sentinel"
    elif fault == "digest":
        rows["default"] = (
            {"outcome": "success", "output": False} if channel == "previous" else ["success", False]
        )
    raw = json.dumps(evidence)
    if fault == "duplicate":
        raw = raw.replace('"default":', '"default": "private-sentinel", "default":')
    path = tmp_path / "input.json"
    path.write_text(raw)
    status, result = end_to_end(
        tmp_path, monkeypatch, {"a": data}, extra=["--" + channel, str(path)]
    )
    assert status == 2 and result["problems"] and not result["complete"]
    assert "private-sentinel" not in json.dumps(result)


@pytest.mark.parametrize(
    "pair",
    [
        ["no verifiable AcroForm fields (private-sentinel)", None],
        ["private-sentinel", None],
        ["success", "a" * 64],
        ["no verifiable AcroForm fields", ""],
        ["success", None],
    ],
)
def test_current_matrix_requires_exact_agreement(tmp_path, monkeypatch, pair, capsys):
    data = cases.three_pages().data
    modes = {mode: ["no verifiable AcroForm fields", None] for mode in gate.MODES}
    modes["compatible"] = pair
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps({sha(data): modes}))
    status, result = end_to_end(tmp_path, monkeypatch, {"a": data}, extra=["--matrix", str(path)])
    assert status == 2 and result["problems"] and not result["complete"]
    assert "private-sentinel" not in json.dumps(result) + capsys.readouterr().out


@pytest.mark.parametrize("channel", ["baseline", "previous"])
def test_history_allows_different_refusal_classes(tmp_path, monkeypatch, channel):
    data = cases.three_pages().data
    modes = {mode: ["earlier refusal", None] for mode in gate.MODES}
    path = tmp_path / "input.json"
    path.write_text(json.dumps(comparison_file(channel, sha(data), modes)))
    status, result = end_to_end(
        tmp_path, monkeypatch, {"a": data}, extra=["--" + channel, str(path)]
    )
    assert status == 0 and result["full acceptance"]
    report = result["comparison" if channel == "baseline" else "regression"]
    assert report["transitions"] == {"changed refusal": 4}


def test_changed_hash_blocks_the_matrix_even_with_the_same_successes(tmp_path, monkeypatch):
    data = build(action_form(), 1)
    status, original = end_to_end(tmp_path, monkeypatch, {"a": data})
    assert status == 0
    rows = original["inputs"][sha(data)]["modes"]
    assert rows["static"]["outcome"] == "success"
    matrix = {
        mode: [record.get("detail", "success"), record.get("output")]
        for mode, record in rows.items()
    }
    matrix["static"][1] = "0" * 64
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps({sha(data): matrix}))
    status, result = end_to_end(tmp_path, monkeypatch, {"a": data}, extra=["--matrix", str(path)])
    assert status == 2 and not result["full acceptance"]
    assert result["matrix"]["by mode"]["static"] == {"changed output": 1}


def test_new_static_success_is_allowed_against_previous_outcomes(tmp_path, monkeypatch):
    data = build(action_form(), 1)
    previous = {
        "group": "eligible",
        "modes": {mode: {"outcome": "refused", "class": "earlier refusal"} for mode in gate.MODES},
    }
    path = tmp_path / "previous.json"
    path.write_text(json.dumps({"inputs": {sha(data): previous}}))
    status, report = end_to_end(tmp_path, monkeypatch, {"a": data}, extra=["--previous", str(path)])
    assert status == 0 and report["regression"]["by mode"]["static"] == {"new success": 1}
    previous["group"] = "no-fields"
    path.write_text(json.dumps({"inputs": {sha(data): previous}}))
    status, report = end_to_end(tmp_path, monkeypatch, {"a": data}, extra=["--previous", str(path)])
    assert status == 2 and report["problems"]


@pytest.mark.parametrize("stage", ["action scan", "loss receipt"])
def test_failed_copy_verification_stops_before_controls(tmp_path, monkeypatch, stage):
    drawing = action_form(False)
    drawing[5] = drawing[5].replace(b"/F 4", b"/F 0")
    data = build(drawing, 1)  # Only the static writer succeeds.

    def refuse_scan(*args):
        raise gate.VerificationError("synthetic scan refusal")

    def unexpected(*args, **kwargs):
        pytest.fail("unverified copies must not reach control construction or rendering")

    if stage == "action scan":
        monkeypatch.setattr(gate, "verify_copy_actions", refuse_scan)
        error = "synthetic scan refusal"
    else:
        monkeypatch.setattr(gate, "empty_extensions", lambda data: 1)
        error = "the loss receipt does not agree with the file on discarded_empty_extensions"
    monkeypatch.setattr(gate, "inert_control", unexpected)
    monkeypatch.setattr(gate, "render", unexpected)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"a": data})
    assert status == 1 and not receipt["full acceptance"]
    record = receipt["inputs"][sha(data)]["modes"]["static"]
    assert record["outcome"] == "success" and record["verifications"] == [error]
    assert receipt["failures"] == [f"static {sha(data)}: {error}"]
    assert not receipt["gaps"] and not receipt["visuals"] and "visual" not in record


def test_unverified_mode_cannot_borrow_a_verified_visual(tmp_path, monkeypatch):
    data = build(_objects(), 1)
    run = gate.run_mode

    def reject_one(original, mode):
        record = run(original, mode)
        if mode == "strict":
            record["verifications"].append("synthetic refusal")
        return record

    monkeypatch.setattr(gate, "run_mode", reject_one)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"a": data})
    assert status == 1 and not receipt["full acceptance"]
    modes = receipt["inputs"][sha(data)]["modes"]
    assert modes["default"]["output"] == modes["strict"]["output"]
    assert modes["default"]["visual"] in receipt["visuals"]
    assert "visual" not in modes["strict"] and "integrity" not in modes["strict"]
    assert receipt["failures"] == [f"strict {sha(data)}: synthetic refusal"]
