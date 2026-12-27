"""Offline acceptance gate for form flattening snapshots (issue #391).

Runs the four flattening calls — the default, the explicit strict, the
compatible and the static one — over every file of the forms manifest, and
checks what each gives: the refusal class or the output bytes, the action and
loss receipts, a repeated identical write, the reopened copy, and, where a
verified action-free input or control exists, a rendering comparison of the
control against the copy at four scales. Everything is keyed by the input's
SHA-256; no filename, manifest position, value or document text is recorded.

The corpus is supplied from outside the checkout and verified against the
manifest first. Originals, copies and renders live in memory only. The
receipt goes to the repository's git directory by default, which version
control ignores; what is printed is an aggregate.

    uv run --locked python bench/gates/static_acceptance.py --commit SHA --corpus DIR
        [--out PATH] [--baseline PATH] [--previous PATH] [--scales 1,1.5,2,3]

Exit status 0 when every input was read and every check held; 1 when a check
failed — an unexpected exception, a repeated write that differs, a copy that
does not reopen as required, a default and strict call that disagree, or
pixels that changed where none may; 2 when the run was refused (the manifest
or the corpus is not the pinned one, or the inputs classify otherwise than
the baseline pins). A comparison against the baseline or a previous run is
regression evidence, never a correctness oracle: its differences are
reported and recorded, and they do not change the exit status. Where no
verified action-free control exists, the rendering comparison is skipped and
recorded as a gap, never assumed to pass.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import io
import json
import math
import platform
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pikepdf as qpdf_engine
import pypdfium2 as renderer

import pdfacts

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))

from gates.m4a import commit_argument  # noqa: E402

MANIFEST = ROOT / "bench" / "corpus" / "manifest.csv"
MODES = ("default", "strict", "compatible", "static")
SCALES = (1.0, 1.5, 2.0, 3.0)
MANIFEST_FILES = 104
GROUPS = ("no-fields", "encrypted", "eligible")
# The group sizes the baseline pins; the eligible denominator is fixed.
PINNED = {"no-fields": 28, "encrypted": 14, "eligible": 62}
# Keys whose presence means a file carries an action or a form script. A
# rendering never executes them, but an input or control with any of them is
# not action-free, and an action-bearing original is never rendered
# interactively. The keys are as pikepdf names them.
ACTION_KEYS = (
    "/A",
    "/AA",
    "/JS",
    "/JavaScript",
    "/OpenAction",
    "/Names",
    "/XFA",
    "/CO",
    "/Outlines",
    "/Next",
)
# What the comparison of two runs reports, per input and mode: the classes of
# compare_outcomes().
TRANSITIONS = (
    "same",
    "changed output",
    "new success",
    "lost success",
    "same refusal",
    "changed refusal",
)


class VerificationError(Exception):
    """One failed check of a copy or a control; the message says which."""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def outcome_class(detail: str) -> str:
    """The refusal class: the detail without the place and the particulars."""
    return detail.split(" at input page")[0].split(" (")[0]


def read_manifest() -> list[dict]:
    """The manifest rows, refused unless the pinned number of files."""
    with MANIFEST.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != MANIFEST_FILES:
        raise SystemExit(f"the manifest holds {len(rows)} files, not {MANIFEST_FILES}")
    names = [row["file"] for row in rows]
    if len(set(names)) != len(names):
        raise SystemExit("the manifest names a file twice")
    return rows


def load_inputs(corpus: Path) -> dict[str, bytes]:
    """Every manifest file, verified against its SHA-256, keyed by that hash.

    Missing, changed and duplicated inputs are refused; nothing is written.
    """
    inputs: dict[str, bytes] = {}
    for row in read_manifest():
        try:
            data = (corpus / row["file"]).read_bytes()
        except OSError as error:
            raise SystemExit(f"the corpus is missing a manifest file: {error}") from None
        if sha(data) != row["sha256"]:
            raise SystemExit("a corpus file does not match the manifest SHA-256")
        if row["sha256"] in inputs:
            raise SystemExit("the manifest holds the same bytes twice")
        inputs[row["sha256"]] = data
    return inputs


def classify(data: bytes) -> str:
    """`encrypted`, `no-fields` or `eligible`, from the library's own reading.

    A file that asks for a password, or that the inspection finds encrypted
    — an owner password with an empty user one opens as usual — is
    encrypted; one without verifiable fields has no fields; one with fields
    and widgets is eligible. Anything else cannot be classified and refuses
    the run.
    """
    try:
        document = pdfacts.open(data)
    except pdfacts.PasswordRequiredError:
        return "encrypted"
    with document:
        report = pdfacts.inspect(document)
        encrypted = report.encryption
        if isinstance(encrypted, pdfacts.Unknown) or encrypted is not None:
            return "encrypted"
        fields = pdfacts.fields(document)
        if isinstance(fields, pdfacts.Unknown) or not fields:
            return "no-fields"
        widgets = 0
        for index in range(document.page_count):
            facts = pdfacts.widgets(document, index)
            if isinstance(facts, pdfacts.Unknown):
                return "unclassified"
            widgets += len(facts)
    return "eligible" if widgets else "unclassified"


def run_mode(data: bytes, mode: str) -> dict:
    """One flattening call: the refusal class and detail, or the success.

    An unexpected exception is recorded as such and never hidden; it fails
    the run.
    """
    operation = pdfacts.FlattenForms() if mode == "default" else pdfacts.FlattenForms(mode=mode)
    try:
        answer = pdfacts.EditSession(data).add(operation).apply()
    except pdfacts.FlattenFailedError as error:
        return {"outcome": "refused", "class": outcome_class(error.detail), "detail": error.detail}
    except pdfacts.PasswordRequiredError:
        detail = "the input is encrypted"
        return {"outcome": "refused", "class": detail, "detail": detail}
    except Exception as error:  # noqa: BLE001 - recorded, and it fails the run
        return {"outcome": "unexpected", "class": type(error).__name__, "detail": str(error)}
    record: dict = {
        "outcome": "success",
        "output": sha(answer.data),
        "actions": [
            [
                action.widget.page_index,
                action.widget.annotation_index,
                action.widget.object_number,
                action.widget.generation,
                action.event,
                action.kind,
            ]
            for action in answer.removed_actions
        ],
        "generated": [
            [ref.page_index, ref.annotation_index] for ref in answer.generated_appearances
        ],
        "verifications": [],
    }
    # Kept for the control comparison and dropped before the receipt is
    # written; the receipt holds no document bytes.
    record["_data"] = answer.data
    try:
        verify_success(data, operation, answer, record)
    except VerificationError as error:
        record["verifications"].append(str(error))
    return record


def verify_success(data: bytes, operation: pdfacts.FlattenForms, answer, record: dict) -> None:
    """What every copy has to hold: a repeated identical write, and the
    reopened copy without a form, a widget or an annotation, with its pages,
    geometry and the annotations that are not widgets kept in order."""
    again = pdfacts.EditSession(data).add(operation).apply()
    if again != answer:
        raise VerificationError("a repeated write is not identical")
    with pdfacts.open(data) as original, pdfacts.open(answer.data) as copy:
        if original.page_count != copy.page_count or copy.page_count != answer.page_count:
            raise VerificationError("the page count changed")
        fields = pdfacts.fields(copy)
        if not isinstance(fields, tuple) or fields:
            raise VerificationError("the copy still has a form")
        retained = []
        for index in range(copy.page_count):
            if original.pages[index].geometry != copy.pages[index].geometry:
                raise VerificationError("the geometry of a page changed")
            widgets = pdfacts.widgets(copy, index)
            if not isinstance(widgets, tuple) or widgets:
                raise VerificationError("the copy still has a widget")
            # The annotations that are not widgets stay, in order: the
            # navigation the operation does not touch is retained.
            kept = _kinds(pdfacts.annotations(original, index), index)
            if kept != _kinds(pdfacts.annotations(copy, index), index):
                raise VerificationError("a retained annotation was lost or reordered")
            retained.append(kept)
        record["pages"] = copy.page_count
        record["retained"] = retained


def _kinds(found, index: int) -> list[str]:
    """The kinds of the annotations that are not widgets, in order."""
    if isinstance(found, pdfacts.Unknown):
        raise VerificationError(f"page {index}: the annotations are unknown")
    return [fact.ref.kind for fact in found if fact.ref.kind != "Widget"]


def widget_inventory(data: bytes) -> dict:
    """The widget inventory of an input, from the file's own dictionaries:
    widgets, with saved artwork, without, whose appearance the readers cannot
    tell, and carrying a tooltip. Counts only; no text."""
    counts = {"pages": 0, "widgets": 0, "blanks": 0, "saved": 0, "unknown": 0, "tooltips": 0}
    with pdfacts.open(data) as document:
        counts["pages"] = document.page_count
        for index in range(document.page_count):
            facts = pdfacts.widgets(document, index)
            if isinstance(facts, pdfacts.Unknown):
                raise VerificationError(f"page {index}: the widgets are unknown")
            counts["widgets"] += len(facts)
            for fact in facts:
                if fact.appearance is None:
                    counts["blanks"] += 1
                elif isinstance(fact.appearance, pdfacts.Unknown):
                    counts["unknown"] += 1
                else:
                    counts["saved"] += 1
    with qpdf_engine.open(io.BytesIO(data), attempt_recovery=False) as pdf:
        for page in pdf.pages:
            for annot in page.get("/Annots", []):
                counts["tooltips"] += int("/TU" in annot)
    return counts


def action_free(data: bytes) -> None:
    """That the file carries no action: no key an action or a script hangs
    on, in the trailer or in any object, direct children included. Navigation
    keys stay forbidden too, so that only a verified action-free input or
    control is ever rendered interactively."""
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:

        def check(value) -> None:
            if isinstance(value, (qpdf_engine.Stream, qpdf_engine.Dictionary)):
                found = sorted(set(ACTION_KEYS) & set(value.keys()))
                if found:
                    raise VerificationError(f"the file carries an action ({found[0]})")
                if value.get("/Type") == qpdf_engine.Name.Action:
                    raise VerificationError("the file holds an action dictionary")
                if value.get("/S") == qpdf_engine.Name.JavaScript:
                    raise VerificationError("the file holds a JavaScript action")
                for child in value.values():
                    if not getattr(child, "is_indirect", False):
                        check(child)
            elif isinstance(value, qpdf_engine.Array):
                for child in value:
                    if not getattr(child, "is_indirect", False):
                        check(child)

        check(pdf.trailer)
        for obj in pdf.objects:
            check(obj)


def fingerprint(obj) -> tuple:
    """A fingerprint of an object graph: sharing by first visit, keys without
    /Length, stream bytes hashed, scalars as written."""
    seen: dict = {}

    def entry(obj):
        prefix = None
        if getattr(obj, "is_indirect", False):
            if obj.objgen in seen:
                return ("ref", seen[obj.objgen])
            seen[obj.objgen] = prefix = len(seen)
        if isinstance(obj, (qpdf_engine.Stream, qpdf_engine.Dictionary)):
            digest = sha(obj.read_raw_bytes()) if isinstance(obj, qpdf_engine.Stream) else None
            return (
                prefix,
                "dict",
                digest,
                tuple((key, entry(obj[key])) for key in sorted(obj.keys()) if key != "/Length"),
            )
        if isinstance(obj, qpdf_engine.Array):
            return (prefix, "array", tuple(entry(child) for child in obj))
        if isinstance(obj, (qpdf_engine.Name, qpdf_engine.String)):
            return (prefix, str(obj._type_code), bytes(obj))
        return (prefix, str(obj))

    return entry(obj)


def build_control(data: bytes, record: dict) -> bytes:
    """The action-free control of a static copy: the input with the verified
    widget triggers removed, written in memory, then proven to reopen as it
    was written. Only the control is ever rendered with forms enabled."""
    expected = [tuple(entry) for entry in record["actions"]]
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:
        if "/StructTreeRoot" in pdf.Root or "/OpenAction" in pdf.Root:
            raise VerificationError("the input is tagged or opens with an action")
        removed: list[tuple] = []
        for page_index, page in enumerate(pdf.pages):
            for position, annot in enumerate(page.obj.get("/Annots", [])):
                if annot.Subtype != qpdf_engine.Name.Widget or "/AA" not in annot:
                    continue
                events = annot.AA
                if events.is_indirect or annot.get("/FT") != qpdf_engine.Name.Tx:
                    raise VerificationError("a trigger the receipt does not hold")
                if not set(events.keys()) <= {"/K", "/F"}:
                    raise VerificationError("a trigger the receipt does not hold")
                for event in ("/K", "/F"):
                    if event not in events:
                        continue
                    if not isinstance(events[event].JS, qpdf_engine.String):
                        raise VerificationError("a trigger the receipt does not hold")
                    removed.append((page_index, position, *annot.objgen, event[1], "JavaScript"))
                del annot["/AA"]
        if [one[:2] + one[4:] for one in removed] != [one[:2] + one[4:] for one in expected]:
            raise VerificationError("the removed triggers are not the receipt's")
        if [one[2:4] for one in removed] != [one[2:4] for one in expected]:
            raise VerificationError("the removed triggers are not the receipt's")
        plan = fingerprint(pdf.Root)
        out = io.BytesIO()
        pdf.save(
            out,
            object_stream_mode=qpdf_engine.ObjectStreamMode.disable,
            deterministic_id=True,
            fix_metadata_version=False,
            compress_streams=False,
            stream_decode_level=qpdf_engine.StreamDecodeLevel.none,
        )
    control = out.getvalue()
    with qpdf_engine.open(
        io.BytesIO(control), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:
        if fingerprint(pdf.Root) != plan:
            raise VerificationError("the control does not reopen as it was written")
    action_free(control)
    return control


def render(data: bytes, index: int, forms: bool, scale: float) -> np.ndarray:
    """One page as RGB, PDFium's forms enabled only where the caller asks."""
    from pdfacts.core import runtime

    runtime.start()
    with runtime.engine(), renderer.PdfDocument(data) as pdf:
        if forms:
            pdf.init_forms()
        page = pdf[index]
        try:
            bitmap = page.render(scale=scale, may_draw_forms=forms, draw_annots=forms)
            try:
                return np.asarray(bitmap.to_pil().convert("RGB")).copy()
            finally:
                bitmap.close()
        finally:
            page.close()


def page_facts(data: bytes) -> list[list[tuple]]:
    """Per page, the widget rectangles with whether they are blank, and the
    annotation position they stand at. A page whose widgets are unknown
    cannot be classified and refuses the comparison."""
    with pdfacts.open(data) as document:
        pages = []
        for index in range(document.page_count):
            facts = pdfacts.widgets(document, index)
            if isinstance(facts, pdfacts.Unknown):
                raise VerificationError(f"page {index}: the widgets are unknown")
            pages.append(
                [(fact.rect, fact.appearance is None, fact.ref.annotation_index) for fact in facts]
            )
        return pages


def masks(entries: Sequence[tuple], drawn: set[int], width: int, height: int, geometry) -> dict:
    """The regions of one rendered page: blank widget rectangles, those with
    saved artwork, those whose artwork the compatible mode drew, and the rest."""
    blank = np.zeros((height, width), dtype=bool)
    paint = np.zeros((height, width), dtype=bool)
    generated = np.zeros((height, width), dtype=bool)
    xs, ys = width / geometry.width, height / geometry.height
    for rect, is_blank, position in entries:
        target = generated if position in drawn else (blank if is_blank else paint)
        shown = geometry.to_display.apply_rect(rect)
        target[
            max(0, math.floor((geometry.height - shown.y1) * ys)) : math.ceil(
                (geometry.height - shown.y0) * ys
            ),
            max(0, math.floor(shown.x0 * xs)) : math.ceil(shown.x1 * xs),
        ] = True
    outside = ~(blank | paint | generated)
    return {"blank": blank, "paint": paint, "drawn": generated, "outside": outside}


def compare_visual(
    control: bytes,
    output: bytes,
    facts: Sequence[Sequence[tuple]],
    generated: Sequence[set[int]],
    scales: Sequence[float],
) -> dict:
    """The control rendered with forms against the copy rendered without, at
    every scale and page. Changes outside widgets, inside blank rectangles,
    against the library's own render, or contradicting a blank rectangle are
    failures; changes where the compatible mode drew artwork or where saved
    artwork is painted are recorded, never silently passed."""
    totals: dict[str, Counter] = {str(scale): Counter() for scale in scales}
    with pdfacts.open(output) as copy:
        for index, entries in enumerate(facts):
            geometry = copy.pages[index].geometry
            for scale in scales:
                before = render(control, index, True, scale)
                paper = render(control, index, False, scale)
                after = render(output, index, False, scale)
                if before.shape != after.shape or paper.shape != after.shape:
                    raise VerificationError(f"page {index}: the renders disagree on their shape")
                height, width = after.shape[:2]
                regions = masks(entries, generated[index], width, height, geometry)
                bitmap = copy.pages[index].render(pixel_format="rgb", scale=scale)
                public = (
                    np.frombuffer(bitmap.data, dtype=np.uint8)
                    .reshape((bitmap.height, bitmap.row_length))[:, : bitmap.width * 3]
                    .reshape((bitmap.height, bitmap.width, 3))
                )
                changed = (before != after).any(axis=2)
                ink = (before != paper).any(axis=2)
                counts = totals[str(scale)]
                counts["pixels"] += int(changed.size)
                counts["changed"] += int(changed.sum())
                counts["exact pages"] += int(not changed.any())
                counts["max channel"] = max(
                    counts["max channel"],
                    int(np.max(np.abs(before.astype(np.int16) - after.astype(np.int16)))),
                )
                counts["public difference"] += int((public != after).any(axis=2).sum())
                shared = regions["blank"] & regions["paint"]
                counts["shared mask"] += int(shared.sum())
                counts["shared changed"] += int((shared & changed).sum())
                counts["blank region"] += int(regions["blank"].sum())
                counts["blank control ink"] += int((regions["blank"] & ink).sum())
                counts["blank output vs paper"] += int(
                    (regions["blank"] & (paper != after).any(axis=2)).sum()
                )
                counts["blank"] += int((regions["blank"] & changed).sum())
                counts["drawn"] += int((regions["drawn"] & changed).sum())
                counts["saved"] += int((regions["paint"] & changed).sum())
                counts["outside"] += int((regions["outside"] & changed).sum())
    failures = []
    for scale, counts in totals.items():
        for key in (
            "outside",
            "blank",
            "public difference",
            "blank control ink",
            "blank output vs paper",
            "shared changed",
        ):
            if counts[key]:
                failures.append(f"scale {scale}: {key} on {counts[key]} pixels")
    return {
        "scales": {scale: dict(counts) for scale, counts in totals.items()},
        "failures": failures,
    }


def as_reference(matrix: dict) -> dict:
    """A pinned baseline as a receipt-shaped reference: outcome, class and
    output hash per input and mode."""
    inputs = {}
    for key, entry in matrix["items"].items():
        modes = {}
        for mode, (detail, output) in entry["modes"].items():
            modes[mode] = (
                {"outcome": "success", "output": output}
                if output
                else {"outcome": "refused", "class": outcome_class(detail)}
            )
        inputs[key] = {"group": entry["group"], "modes": modes}
    return {"inputs": inputs}


def same_copy(first: bytes, second: bytes) -> str | None:
    """How two copies of one input relate: byte for byte, or as the same
    object graph. The trailer ID alone may differ where the input had none:
    the extra save that makes a control gives it one."""
    if first == second:
        return "bytes"
    with (
        qpdf_engine.open(
            io.BytesIO(first), inherit_page_attributes=False, attempt_recovery=False
        ) as left,
        qpdf_engine.open(
            io.BytesIO(second), inherit_page_attributes=False, attempt_recovery=False
        ) as right,
    ):
        if len(left.pages) == len(right.pages) and fingerprint(left.Root) == fingerprint(
            right.Root
        ):
            return "graph"
    return None


def compare_outcomes(current: dict, reference: dict) -> dict:
    """The transition of every input and mode against a reference.

    `same` keeps the outcome and the output hash; `new success` and `lost
    success` are the coverage that moved — new static coverage is legitimate,
    a lost success is a degradation; `changed output` and `changed refusal`
    are shifts of the same outcome. None of these decides the exit status.
    """
    transitions: Counter[str] = Counter()
    by_mode: dict[str, Counter[str]] = {mode: Counter() for mode in MODES}
    for key, entry in current["inputs"].items():
        other = reference["inputs"].get(key)
        if other is None:
            transitions["input not in the reference"] += 1
            continue
        for mode in MODES:
            mine, theirs = entry["modes"][mode], other["modes"][mode]
            if mine["outcome"] == "success" and theirs["outcome"] == "success":
                kind = "same" if mine.get("output") == theirs.get("output") else "changed output"
            elif mine["outcome"] == "success":
                kind = "new success"
            elif theirs["outcome"] == "success":
                kind = "lost success"
            elif mine.get("class") == theirs.get("class"):
                kind = "same refusal"
            else:
                kind = "changed refusal"
            transitions[kind] += 1
            by_mode[mode][kind] += 1
    return {
        "transitions": dict(transitions),
        "by mode": {mode: dict(count) for mode, count in by_mode.items()},
    }


def git_dir() -> Path:
    found = subprocess.run(
        ["git", "rev-parse", "--git-dir"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return Path(found.stdout.strip())


def aggregate(receipt: dict) -> None:
    """What is printed: counts and classes only, never a name or a text."""
    environment = receipt["environment"]
    print(f"static-acceptance on {environment['commit']}, {environment['platform']}")
    stats = receipt["stats"]
    print(
        f"inputs: {stats['inputs']} verified; "
        + ", ".join(f"{stats[group]} {group}" for group in GROUPS)
    )
    for mode in MODES:
        refusals = Counter(
            entry["modes"][mode].get("class", "success")
            for entry in receipt["inputs"].values()
            if entry["modes"][mode]["outcome"] != "success"
        )
        print(f"{mode}: {stats[mode]} success; refusals: {dict(sorted(refusals.items()))}")
    print(f"union: {stats['union']} inputs complete in at least one mode")
    print(
        "default and strict: identical on every input"
        if receipt["default strict identical"]
        else "default and strict: NOT IDENTICAL"
    )
    for marker, visual in receipt["visuals"].items():
        print(
            f"visual {marker} ({visual['control']}): "
            + "; ".join(
                f"scale {scale}: {counts['changed']} changed of {counts['pixels']},"
                f" max channel {counts['max channel']}, saved {counts['saved']},"
                f" drawn {counts['drawn']}, public {counts['public difference']}"
                for scale, counts in visual["scales"].items()
            )
        )
    if receipt["gaps"]:
        print(f"gaps: {len(receipt['gaps'])} recorded in the receipt")
    if "comparison" in receipt:
        print("baseline:", json.dumps(receipt["comparison"]["transitions"], sort_keys=True))
    if "regression" in receipt:
        print("previous run:", json.dumps(receipt["regression"]["transitions"], sort_keys=True))
    for problem in receipt["problems"]:
        print(f"PROBLEM {problem}")
    for failure in receipt["failures"]:
        print(f"FAILED {failure}")
    print(f"{receipt['seconds']} s; receipt {receipt['path']}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The form snapshot acceptance gate.")
    parser.add_argument("--commit", type=commit_argument, metavar="SHA")
    parser.add_argument("--corpus", type=Path, required=True, help="the local corpus directory")
    parser.add_argument("--out", type=Path, help="the receipt to write")
    parser.add_argument("--baseline", type=Path, help="the pinned matrix, keyed by input SHA-256")
    parser.add_argument("--previous", type=Path, help="a previous receipt of this gate")
    parser.add_argument("--scales", type=str, default=",".join(str(one) for one in SCALES))
    arguments = parser.parse_args(argv)
    if arguments.commit is None:
        parser.error("a run needs --commit")
    scales = []
    for text in arguments.scales.split(","):
        value = float(text)
        if value <= 0:
            parser.error("a scale is above 0")
        scales.append(value)

    started = time.perf_counter()
    inputs = load_inputs(arguments.corpus)
    problems: list[str] = []
    failures: list[str] = []
    receipt: dict = {
        "gate": "static-acceptance",
        "environment": {
            "commit": arguments.commit,
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "engine_info": dataclasses.asdict(pdfacts.engine_info()),
            "machine": platform.machine(),
            "platform": platform.platform(),
            "python": platform.python_version(),
        },
        "options": {"scales": scales},
        "inputs": {},
        "visuals": {},
        "gaps": [],
        "failures": [],
        "problems": [],
        "complete": False,
    }

    # The fixed matrix: every input, classified by the library, against the
    # pinned baseline where one is given.
    classified = {}
    for key, data in inputs.items():
        group = classify(data)
        if group == "unclassified":
            problems.append("an input has fields but no widgets and cannot be classified")
        classified[key] = group
    groups = Counter(classified.values())
    if {group: groups.get(group, 0) for group in GROUPS} != PINNED:
        problems.append("the group sizes are not the pinned ones")
    baseline = None
    if arguments.baseline is not None:
        baseline = json.loads(arguments.baseline.read_text(encoding="utf-8"))
        if set(baseline["items"]) != set(inputs):
            problems.append("the baseline does not pin exactly these inputs")
        elif {key: baseline["items"][key]["group"] for key in inputs} != classified:
            problems.append("an input is classified otherwise than the baseline pins it")

    # The four calls over every input, each result verified where it is a
    # success; the union of the inputs that complete in at least one mode.
    union: set[str] = set()
    for key, data in inputs.items():
        entry: dict = {"group": classified[key], "modes": {}}
        for mode in MODES:
            record = run_mode(data, mode)
            if record["outcome"] == "success":
                union.add(key)
                failures.extend(f"{mode} {key}: {one}" for one in record["verifications"])
            elif record["outcome"] == "unexpected":
                failures.append(f"{mode} {key}: unexpected {record['class']}: {record['detail']}")
            entry["modes"][mode] = record
        if sha(data) != key:
            failures.append(f"{key}: the input bytes changed while they were read")
        if classified[key] == "eligible":
            try:
                entry["structure"] = widget_inventory(data)
                for mode in MODES:
                    if entry["modes"][mode]["outcome"] == "success":
                        entry["modes"][mode]["losses"] = {
                            "tooltips": entry["structure"]["tooltips"]
                        }
            except VerificationError as error:
                failures.append(f"{key}: {error}")
        receipt["inputs"][key] = entry

    identical = True
    for key, entry in receipt["inputs"].items():
        mine, strict = entry["modes"]["default"], entry["modes"]["strict"]
        if (mine["outcome"], mine.get("output"), mine.get("detail")) != (
            strict["outcome"],
            strict.get("output"),
            strict.get("detail"),
        ):
            identical = False
            failures.append(f"{key}: the default and the strict call disagree")
    receipt["default strict identical"] = identical
    receipt["stats"] = {
        "inputs": len(inputs),
        **{group: groups.get(group, 0) for group in GROUPS},
        **{
            mode: sum(
                1 for e in receipt["inputs"].values() if e["modes"][mode]["outcome"] == "success"
            )
            for mode in MODES
        },
        "union": len(union),
    }

    # The rendering comparison, once per control and output, reused where the
    # same bytes repeat. Only verified action-free inputs and controls are
    # rendered interactively; the rest is recorded as a gap.
    for key, entry in receipt["inputs"].items():
        data = inputs[key]
        for mode in MODES:
            record = entry["modes"][mode]
            if record["outcome"] != "success":
                continue
            try:
                if mode == "static":
                    control, kind = build_control(data, record), "constructed"
                    copied = (
                        pdfacts.EditSession(control)
                        .add(pdfacts.FlattenForms(mode="static"))
                        .apply()
                    )
                    how = same_copy(copied.data, record["_data"])
                    if how is None:
                        raise VerificationError("the control does not copy to the same bytes")
                    record["control copy"] = how
                else:
                    control, kind = data, "input"
                    action_free(control)
            except VerificationError as error:
                receipt["gaps"].append(f"{mode} {key}: no verified control: {error}")
                continue
            marker = f"{kind}:{record['output']}"
            if marker in receipt["visuals"]:
                record["visual"] = marker
                continue
            try:
                facts = page_facts(control)
                generated = [set() for _ in facts]
                for page, position in record["generated"]:
                    generated[page].add(position)
                visual = compare_visual(control, record["_data"], facts, generated, scales)
            except VerificationError as error:
                receipt["gaps"].append(f"{mode} {key}: {error}")
                continue
            failures.extend(f"{mode} {key}: {one}" for one in visual.pop("failures"))
            visual["control"] = kind
            receipt["visuals"][marker] = visual
            record["visual"] = marker

    if baseline is not None:
        receipt["comparison"] = compare_outcomes(receipt, as_reference(baseline))
        if baseline.get("head") == arguments.commit:
            # The same commit has to reproduce the pinned outputs exactly; on
            # a later commit the transitions are regression evidence only.
            for key, entry in receipt["inputs"].items():
                for mode in MODES:
                    theirs = baseline["items"][key]["modes"][mode]
                    mine = entry["modes"][mode]
                    if mine["outcome"] == "success" and theirs[1] and mine["output"] != theirs[1]:
                        failures.append(
                            f"{mode} {key}: the output differs from the pinned baseline"
                        )
    if arguments.previous is not None:
        previous = json.loads(arguments.previous.read_text(encoding="utf-8"))
        receipt["regression"] = compare_outcomes(receipt, previous)

    receipt["problems"] = problems
    receipt["failures"] = failures
    receipt["complete"] = not failures and not problems
    receipt["seconds"] = round(time.perf_counter() - started, 1)
    for entry in receipt["inputs"].values():
        for record in entry["modes"].values():
            record.pop("_data", None)

    out = arguments.out or git_dir() / "proof" / "static-acceptance.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(receipt, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    receipt["path"] = str(out)
    aggregate(receipt)
    return 2 if problems else (1 if failures else 0)


if __name__ == "__main__":
    raise SystemExit(main())
