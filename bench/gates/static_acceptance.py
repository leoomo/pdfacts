"""Offline acceptance gate for form flattening snapshots (#391, #397).

Runs the four flattening calls — the default, the explicit strict, the
compatible and the static one — over every file of the forms manifest, and
checks what each gives: the refusal class or the output bytes, the action and
loss receipts, a repeated identical write, the reopened copy, the navigation
that survives, and rendering in display and print mode at four scales.
Both controls are independently verified and inert. Only the original
control has forms enabled. Both sides include other annotations.
The public display render of the copy is checked against the direct
display render. Every scale must cover the original page dimensions,
including reused comparisons and the affected subset for blank omissions.
Each input is keyed by its SHA-256. No filename, manifest
position, value or document text is recorded.

The corpus is supplied from outside the checkout and verified against the
manifest first; the run is refused when the working tree is dirty, when the
commit is not the checked-out head, or when the inputs classify otherwise
than the pinned baseline. Originals, copies and renders live in memory only.
The receipt goes to the repository's git directory, which version control
ignores; what is printed is an aggregate.

    uv run --locked python bench/gates/static_acceptance.py --commit SHA --corpus DIR
        [--baseline PATH] [--previous PATH] [--out PATH] [--scales 1,1.5,2,3]

An inert control is a file nothing can run: the receipt's verified widget
triggers, the navigation actions of the catalog and of link annotations are
removed in memory, and what remains is walked for any key an action or a
script can hang on. Marked-content attributes are inert and are verified as
preserved, distinctly from actions. A comparison against the baseline or a
previous run is regression evidence, never a correctness oracle: lost
successes and changed outputs are reported as regressions, new coverage as
new coverage, and neither decides correctness — but a run is a full
acceptance only when every check held, every success was verified, nothing
was skipped, and no regression was reported; otherwise it exits 1 with the
receipt saying which.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import dataclasses
import io
import json
import math
import platform
import re
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import numpy as np
import pikepdf as qpdf_engine
import pypdfium2 as renderer

import pdfacts

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))

from gates.m4a import commit_argument  # noqa: E402
from gates.static_copy import (  # noqa: E402
    VerificationError,
    fingerprint,
    logical_elements,
    sha,
    verify_placements,
    walk_references,
)

MANIFEST = ROOT / "bench" / "corpus" / "manifest.csv"
MODES = ("default", "strict", "compatible", "static")
SCALES = (1.0, 1.5, 2.0, 3.0)
VIEWS = (("scales", "display"), ("print scales", "print"))
ARTWORK_LIMIT = 1
MANIFEST_FILES = 104
GROUPS = ("no-fields", "encrypted", "eligible")
# The group sizes the baseline pins; the eligible denominator is fixed.
PINNED = {"no-fields": 28, "encrypted": 14, "eligible": 62}
# What an inert control may not hold: the keys an action or a script hangs
# on, anywhere in the file. Marked-content attributes are verified
# separately: they are inert structure, not actions.
FORBIDDEN_KEYS = (
    "/AA",
    "/JS",
    "/JavaScript",
    "/OpenAction",
    "/Names",
    "/XFA",
    "/Next",
    "/CO",
    "/Outlines",
    "/URI",
    "/Dest",
    "/Launch",
    "/RichMedia",
    "/EmbeddedFiles",
)
# The /S kinds of an action dictionary, and the /O owners of inert
# marked-content attributes.
ACTION_KINDS = tuple(
    qpdf_engine.Name("/" + kind)
    for kind in (
        "GoTo GoToR GoToE GoToDp Launch Thread URI Sound Movie Hide Named SubmitForm "
        "ResetForm ImportData SetOCGState Rendition Trans GoTo3DView JavaScript RichMediaExecute"
    ).split()
)
INERT_ATTRIBUTE_OWNERS = (qpdf_engine.Name.Table, qpdf_engine.Name.Layout)
# The navigation a control strips, and the keys its digest walks.
STRIPPED_ROOT_KEYS = ("/Names", "/Outlines", "/OpenAction")
NAVIGATION_KEYS = (
    "/Outlines",
    "/Names",
    "/Dests",
    "/PageMode",
    "/ViewerPreferences",
    "/OpenAction",
    "/PageLayout",
    "/Threads",
    "/SpiderInfo",
)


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

    A file that asks for a password, or that the inspection finds encrypted —
    an owner password with an empty user one opens as usual — is encrypted;
    one without verifiable fields has no fields; one with fields and widgets
    is eligible. Anything else cannot be classified and refuses the run.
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


def _click_inventory(content):
    """Match all and only linear primary Hide paths. Other graphs remain countable."""
    taken = set()
    sequences = set()
    clicks = {}
    for trigger in content.triggers:
        index = trigger.action
        if content.actions[index].kind != b"Hide":
            continue
        if trigger.place.value != "annotation" or trigger.event != b"A" or trigger.owner is None:
            return None
        slot = (trigger.page, trigger.annotation, *trigger.owner)
        if slot in clicks:
            return None
        flags = []
        while True:
            action = content.actions[index]
            if (
                index in taken
                or action.kind != b"Hide"
                or type(action.hide) is not bool
                or len(flags) >= 32
            ):
                return None
            taken.add(index)
            flags.append(action.hide)
            if action.next is None:
                break
            sequence = content.sequences[action.next]
            if len(sequence) != 1 or action.next in sequences:
                return None
            sequences.add(action.next)
            index = sequence[0]
        clicks[slot] = tuple(flags)
    if len(sequences) != len(content.sequences) or any(
        i not in taken and (a.kind == b"Hide" or a.next is not None)
        for i, a in enumerate(content.actions)
    ):
        return None
    return clicks


def _reset_inventory(content, document):
    """Match the exact terminal names independently of raw storage ownership."""
    from pdfacts.core.strings import decode_text_string

    resets = {}
    names = None
    for trigger in content.triggers:
        action = content.actions[trigger.action]
        if action.kind != b"ResetForm":
            continue
        if names is None:
            fields = pdfacts.fields(document)
            if not isinstance(fields, tuple):
                return None
            names = {field.name for field in fields}
            if len(names) != len(fields):
                return None
        slot = (trigger.page, trigger.annotation, *trigger.owner)
        if (
            trigger.place.value != "annotation"
            or trigger.event != b"A"
            or slot in resets
            or action.next is not None
            or type(action.flags) is not int
            or action.flags != 1
            or not isinstance(action.fields, tuple)
            or not action.fields
            or not all(isinstance(s, bytes) for s in action.fields)
        ):
            return None
        excluded = {decode_text_string(s) for s in action.fields}
        if len(excluded) != len(action.fields) or not excluded <= names:
            return None
        resets[slot] = len(excluded)
    return resets


def assert_no_discarded_survivor(copy) -> None:
    """No discarded click action survives anywhere in the copy: the copy
    holds no retained link whose action matches the discard profile."""
    if link_click_discards(copy):
        raise VerificationError("a discarded link click action survives in the copy")


def action_inventory(data: bytes) -> dict:
    """The triggers of a file, by where they hang and what kind they are, and
    the actions no trigger reaches. Nothing is executed."""
    with pdfacts.open(data) as document, document._access() as access:
        content = access.active_content()
        if content.warnings or content.misread:
            raise VerificationError("the active content is not readable as written")
        triggers = Counter()
        bindings = Counter()
        bound = set()
        for trigger in content.triggers:
            place = trigger.place.value
            kind = content.actions[trigger.action].kind.decode()
            triggers[place, kind] += 1
            bound.add(trigger.action)
            if kind == "JavaScript" and (
                place == "field"
                and trigger.event != b"Fo"
                or place == "annotation"
                and trigger.event == b"Fo"
            ):
                bindings[
                    trigger.page,
                    trigger.annotation,
                    *trigger.owner,
                    trigger.event.decode(),
                    kind,
                ] += 1
        # A following action need not have its own trigger. Visit shared
        # sequences once, including cycles back to a trigger's action.
        pending = list(bound)
        visited = set()
        while pending:
            sequence = content.actions[pending.pop()].next
            if sequence is None or sequence in visited:
                continue
            visited.add(sequence)
            for index in content.sequences[sequence]:
                if index not in bound:
                    bound.add(index)
                    pending.append(index)
        unbound = Counter(
            action.kind.decode()
            for index, action in enumerate(content.actions)
            if index not in bound
        )
        return {
            "triggers": triggers,
            "bindings": bindings,
            "clicks": _click_inventory(content),
            "resets": _reset_inventory(content, document),
            "chained": bool(content.sequences),
            "actions": len(content.actions),
            "embedded": (content.embedded_files, content.embedded_streams),
            "unbound": sum(unbound.values()),
            "unbound kinds": unbound,
        }


def link_click_discards(
    data: bytes | qpdf_engine.Pdf,
) -> list[tuple[int, int, tuple[int, int], tuple[int, int]]]:
    """The retained link annotations whose click action the maintainer-
    approved static discard (#612) removes, read independently of the
    library: one exclusive indirect URI action with exactly /S and /URI, a
    direct nonempty address of at most 4,096 bytes without a colon (its
    bytes may be any encoding), no catalog base, no chains and no sharing.
    Exclusive means the full reference walk finds one incoming edge only:
    the annotation's own /A. The bytes are never decoded, resolved or
    visited. Returns rows of (page index, annotation slot, link object,
    action object)."""
    discards: list[tuple[int, int, tuple[int, int], tuple[int, int]]] = []
    with contextlib.ExitStack() as stack:
        pdf = (
            data
            if isinstance(data, qpdf_engine.Pdf)
            else stack.enter_context(
                qpdf_engine.open(
                    io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
                )
            )
        )
        if "/URI" in pdf.Root:
            return discards
        referenced = walk_references(pdf)
        owners: dict = {}
        for page_index, page in enumerate(pdf.pages):
            annots = page.obj.get("/Annots", [])
            for slot, annot in enumerate(annots):
                if annot.get("/Subtype") != qpdf_engine.Name.Link or "/A" not in annot:
                    continue
                action = annot.A
                if not getattr(action, "is_indirect", False):
                    continue
                if {str(k) for k in action.keys()} != {"/S", "/URI"}:
                    continue
                if action.get("/S") != qpdf_engine.Name.URI:
                    continue
                address = action.get("/URI")
                if not isinstance(address, qpdf_engine.String) or address.is_indirect:
                    continue
                raw = bytes(address)
                if not 0 < len(raw) <= 4096 or b":" in raw:
                    continue
                owners.setdefault(action.objgen, []).append((page_index, slot, annot.objgen))
        for action, sites in owners.items():
            if len(sites) != 1 or referenced[action] != 1:
                continue
            page_index, slot, link = sites[0]
            discards.append((page_index, slot, link, action))
    return discards


def _discard_links(pdf, discards) -> None:
    """Project the verified discard in this private input view: the link
    annotation stays and its click action goes."""
    for page_index, slot, _link, _action in discards:
        annot = pdf.pages[page_index].obj.get("/Annots", [])[slot]
        del annot[qpdf_engine.Name.A]


def outline_entries(data: bytes) -> int:
    return len(outline_items(data))


def structure_ids(data: bytes) -> dict:
    """Map private ID bytes to logical child positions without retaining object numbers."""
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:
        tree = pdf.Root.get("/StructTreeRoot")
        if tree is None or "/IDTree" not in tree:
            return {}
        leaf = tree.IDTree
        if (
            not isinstance(leaf, qpdf_engine.Dictionary)
            or not leaf.is_indirect
            or {key for key, _ in leaf.items()} != {"/Names"}
        ):
            raise VerificationError("invalid structure identifier leaf")
        pairs = leaf.get("/Names")
        if (
            not isinstance(pairs, qpdf_engine.Array)
            or pairs.is_indirect
            or not 0 < len(pairs) <= 4096
            or len(pairs) % 2
        ):
            raise VerificationError("invalid structure identifier pairs")
        positions = {}
        for path, elem in logical_elements(tree):
            if "/ID" in elem:
                if not isinstance(elem.ID, qpdf_engine.String) or elem.ID.is_indirect:
                    raise VerificationError("invalid structure identifier")
                positions[elem.objgen] = (bytes(elem.ID), path, bytes(elem.S))
        result = {}
        previous = b""
        for i in range(0, len(pairs), 2):
            if not isinstance(pairs[i], qpdf_engine.String) or pairs[i].is_indirect:
                raise VerificationError("invalid structure identifier key")
            key = bytes(pairs[i])
            if key <= previous or len(key) > 4096:
                raise VerificationError("invalid structure identifier sequence")
            previous = key
            target = positions.pop(getattr(pairs[i + 1], "objgen", None), None)
            if target is None or key != target[0]:
                raise VerificationError("a structure identifier has the wrong target")
            result[key] = target[1:]
        if positions:
            raise VerificationError("a structure identifier is missing from the index")
        return result


def _bookmarks(pdf, positions, anchors):
    """Bind each live /SE to its logical path, even between headings of the same role."""
    items = []
    outlines = pdf.Root.get("/Outlines")
    if outlines is None:
        return items
    paths = None
    seen = set()
    pending = [outlines.get("/First")] if outlines.get("/First") is not None else []
    while pending:
        item = pending.pop()
        if (
            not isinstance(item, qpdf_engine.Dictionary)
            or not item.is_indirect
            or item.objgen in seen
        ):
            raise VerificationError("the outline tree is not readable")
        seen.add(item.objgen)
        entry = {"title": bytes(item["/Title"]) if "/Title" in item else None}
        for source, key in (("/Dest", "dest"), ("/A", "action")):
            if source in item:
                target = item[source]
                if (
                    isinstance(target, qpdf_engine.Array)
                    and target
                    and getattr(target[0], "is_indirect", False)
                ):
                    entry[key] = positions.get(target[0].objgen, "unknown")
                else:
                    entry[key] = "named"
            else:
                entry[key] = None
        if "/SE" in item:
            element = item.SE
            if paths is None:
                tree = pdf.Root.get("/StructTreeRoot")
                if not isinstance(tree, qpdf_engine.Dictionary):
                    raise VerificationError("missing logical tree for a bookmark")
                paths = {node.objgen: path for path, node in logical_elements(tree)}
            if (
                not isinstance(element, qpdf_engine.Dictionary)
                or not element.is_indirect
                or element.objgen not in paths
            ):
                raise VerificationError("bookmark target has no logical position")
            path = paths[element.objgen]
            anchors[element.objgen] = ("element", path)
            pg = element.get("/Pg")
            # A widget reference may become marked content at the same slot.
            entry["se"] = {
                "path": path,
                "s": bytes(element["/S"]) if "/S" in element else None,
                "pg": positions.get(pg.objgen, "unknown")
                if pg is not None and getattr(pg, "is_indirect", False)
                else None,
                "k": "/K" in element,
            }
        else:
            entry["se"] = None
        items.append(entry)
        if item.get("/Next") is not None:
            pending.append(item.get("/Next"))
        if item.get("/First") is not None:
            pending.append(item.get("/First"))
    return items


def outline_items(data: bytes) -> list[dict]:
    return _navigation(data)[1]


def empty_extensions(data: bytes) -> int:
    """The direct, empty private dictionaries the form carries beside the
    known form keys, named /[A-Z]{4}_…: what the copy omits with it."""

    count = 0
    with qpdf_engine.open(io.BytesIO(data), attempt_recovery=False) as pdf:
        form = pdf.Root.get("/AcroForm")
        if form is None:
            return 0
        known = {"/Fields", "/DR", "/DA", "/Q", "/SigFlags", "/NeedAppearances"}
        for key in form.keys():
            if str(key) in known:
                continue
            value = form[key]
            if (
                isinstance(value, qpdf_engine.Dictionary)
                and not value.is_indirect
                and not any(
                    isinstance(v, qpdf_engine.Dictionary) and len(v) for v in value.values()
                )
                and re.fullmatch(r"/[A-Z]{4}_[a-zA-Z0-9]{1,32}", str(key))
            ):
                count += 1
    return count


def text_declarations(data: bytes) -> dict:
    """Count current and default storage per owner, without reading the text."""
    counts = {"v direct": 0, "v stream": 0, "dv direct": 0, "dv stream": 0}
    with qpdf_engine.open(io.BytesIO(data), attempt_recovery=False) as pdf:
        form = pdf.Root.get("/AcroForm")
        if form is None:
            return counts
        seen: set = set()
        pending = list(form.get("/Fields", []))
        while pending:
            field = pending.pop()
            if not isinstance(field, qpdf_engine.Dictionary):
                continue
            key = field.objgen if getattr(field, "is_indirect", False) else None
            if key is not None and key in seen:
                continue
            if key is not None:
                seen.add(key)
            for name, direct, stream in (
                ("/V", "v direct", "v stream"),
                ("/DV", "dv direct", "dv stream"),
            ):
                if name not in field:
                    continue
                value = field[name]
                if isinstance(value, qpdf_engine.Stream):
                    counts[stream] += 1
                elif isinstance(value, qpdf_engine.String):
                    if value.is_indirect:
                        # Keep older records unchanged when no indirect string occurs.
                        storage = name[1:].lower() + " indirect"
                        counts[storage] = counts.get(storage, 0) + 1
                    else:
                        counts[direct] += 1
            if "/Kids" in field:
                pending.extend(field.Kids)
    return counts


def link_count(data: bytes) -> int:
    """The link annotations of a file, over all pages."""
    count = 0
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:
        for page in pdf.pages:
            for annot in page.get("/Annots", []):
                count += int(annot.get("/Subtype") == qpdf_engine.Name.Link)
    return count


def _discard_script(pdf, count, incoming):
    """Project just the verified script leaf in this private input view."""
    names = pdf.Root.get("/Names")
    if type(count) is not int or count not in (0, 1):
        raise VerificationError("invalid document script count")
    if not count:
        if names is not None and "/JavaScript" in names:
            raise VerificationError("unreported document script")
        return
    leaf = names.get("/JavaScript") if isinstance(names, qpdf_engine.Dictionary) else None
    pairs = leaf.get("/Names") if isinstance(leaf, qpdf_engine.Dictionary) else None
    if not (
        isinstance(pairs, qpdf_engine.Array)
        and not pairs.is_indirect
        and len(pairs) == 2
        and isinstance(pairs[0], qpdf_engine.String)
        and not pairs[0].is_indirect
        and 0 < len(bytes(pairs[0])) <= 4096
        and {k for k, _ in names.items()} == {"/AP", "/JavaScript"}
        and {k for k, _ in leaf.items()} == {"/Names"}
    ):
        raise VerificationError("unverified document script leaf")
    action = pairs[1]
    if not (
        all(
            isinstance(obj, qpdf_engine.Dictionary)
            and obj.is_indirect
            and incoming[obj.objgen] == 1
            for obj in (names, names.get("/AP"), leaf, action)
        )
        and {k for k, _ in action.items()} == set(action.keys()) <= {"/S", "/JS", "/Type"}
        and action.get("/S") == qpdf_engine.Name.JavaScript
        and action.get("/Type", qpdf_engine.Name.Action) == qpdf_engine.Name.Action
        and isinstance(action.get("/JS"), qpdf_engine.String)
        and not action.JS.is_indirect
    ):
        raise VerificationError("unverified document script ownership")
    del names["/JavaScript"]


def _navigation(data: bytes, *, discard_scripts=0, discard_links=()) -> tuple[str, list[dict]]:
    """Compare retained roots together, with page and logical positions stable across saves."""
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:
        positions = {page.obj.objgen: index for index, page in enumerate(pdf.pages)}
        anchors = {ref: ("page", index) for ref, index in positions.items()}
        items = _bookmarks(pdf, positions, anchors)
        if discard_scripts:
            _discard_script(pdf, discard_scripts, walk_references(pdf))
        if discard_links:
            _discard_links(pdf, discard_links)
        roots = {key: pdf.Root[key] for key in NAVIGATION_KEYS if key in pdf.Root}
        for index, page in enumerate(pdf.pages):
            # Page anchors stop the walk at page references. Compare article
            # beads and capture IDs in the same graph as their catalog roots.
            for key in ("/B", "/ID"):
                if key in page.obj:
                    roots[index, key] = page.obj[key]
            # Widget removal shifts annotation slots. Use the retained order
            # and the actual source page, even for links without a /P.
            slot = 0
            for annot in page.obj.get("/Annots", []):
                if annot.get("/Subtype") == qpdf_engine.Name.Widget:
                    continue
                if annot.get("/Subtype") == qpdf_engine.Name.Link:
                    roots[index, slot] = annot
                slot += 1
        graph = fingerprint(tuple(roots.values()), anchors=anchors)
        if pdf.get_warnings():
            raise VerificationError("the navigation of the file is not readable")
        return sha(repr((tuple(roots), graph)).encode("utf-8", "surrogatepass")), items


def navigation_digest(data: bytes) -> str:
    return _navigation(data)[0]


def run_mode(data: bytes, mode: str) -> dict:
    """One flattening call: the refusal class and detail, or the success.

    An unexpected exception is recorded by its type alone and never hidden;
    it fails the run.
    """
    operation = pdfacts.FlattenForms() if mode == "default" else pdfacts.FlattenForms(mode=mode)
    try:
        answer = pdfacts.EditSession(data).add(operation).apply()
    except pdfacts.FlattenFailedError as error:
        return {"outcome": "refused", "class": outcome_class(error.detail), "detail": error.detail}
    except pdfacts.PasswordRequiredError:
        detail = "the input is encrypted"
        return {"outcome": "refused", "class": detail, "detail": detail}
    except Exception as error:  # noqa: BLE001 - recorded by type, and it fails the run
        return {"outcome": "unexpected", "class": type(error).__name__, "detail": ""}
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
                *([list(action.hide)] if action.hide else []),
                *([action.reset_exclusions] if action.reset_exclusions else []),
            ]
            for action in answer.removed_actions
        ],
        "field_actions": [
            [action.field.object_number, action.field.generation, action.event, action.kind]
            for action in (answer.static_loss.field_actions if answer.static_loss else ())
        ],
        "generated": [
            [ref.page_index, ref.annotation_index, ref.object_number, ref.generation]
            for ref in answer.generated_appearances
        ],
        "verifications": [],
    }
    # Kept for the comparisons below and dropped before the receipt is
    # written; the receipt holds no document bytes.
    record["_data"] = answer.data
    try:
        verify_success(data, operation, answer, record)
    except VerificationError as error:
        record["verifications"].append(str(error))
    except pdfacts.PdfactsError as error:
        record["verifications"].append(f"the library raised {type(error).__name__} while verifying")
    except Exception as error:  # noqa: BLE001 - recorded by type, and it fails the run
        record["verifications"].append(f"unexpected {type(error).__name__} while verifying")
    return record


_WIDGET_LISTS = (
    "normalized_markers",
    "screen_only_widgets",
    "overlapping_markers",
    "normalized_spaces",
    "overprint_widgets",
    "cmyk_hairlines",
)


def verify_success(data: bytes, operation: pdfacts.FlattenForms, answer, record: dict) -> None:
    """What every copy has to hold: a repeated identical write, and the
    reopened copy without a form, a widget or a widget annotation, with its
    pages, geometry, navigation and the annotations that are not widgets
    kept. A static copy also carries its loss receipt, verified against
    counts read independently of it."""
    again = pdfacts.EditSession(data).add(operation).apply()
    if again != answer:
        raise VerificationError("a repeated write is not identical")
    before = action_inventory(data)
    with pdfacts.open(data) as original, pdfacts.open(answer.data) as copy:
        if original.page_count != copy.page_count or copy.page_count != answer.page_count:
            raise VerificationError("the page count changed")
        fields = pdfacts.fields(copy)
        if not isinstance(fields, tuple) or fields:
            raise VerificationError("the copy still has a form")
        retained = []
        sizes = []
        for index in range(copy.page_count):
            geometry = original.pages[index].geometry
            if geometry != copy.pages[index].geometry:
                raise VerificationError("the geometry of a page changed")
            sizes.append((geometry.width, geometry.height))
            widgets = pdfacts.widgets(copy, index)
            if not isinstance(widgets, tuple) or widgets:
                raise VerificationError("the copy still has a widget")
            # The annotations that are not widgets stay, in order: the
            # navigation the operation does not touch is retained.
            kept = _kinds(pdfacts.annotations(original, index), index)
            if kept != _kinds(pdfacts.annotations(copy, index), index):
                raise VerificationError("a retained annotation was lost or reordered")
            retained.append(kept)
        # Keep dimensions only until the visual comparisons finish.
        record["_sizes"] = sizes
        record["pages"] = copy.page_count
        record["retained"] = retained
        scripts = (
            before["triggers"]["document javascript", "JavaScript"]
            if operation.mode == "static"
            else 0
        )
        discards = link_click_discards(data) if operation.mode == "static" else []
        original_digest, before_items = _navigation(
            data, discard_scripts=scripts, discard_links=discards
        )
        record["navigation"], after_items = _navigation(answer.data)
        if record["navigation"] != original_digest:
            raise VerificationError("the navigation of the copy differs from the input's")
        if before_items != after_items:
            raise VerificationError("a bookmark or its /SE identity changed")
        record["bookmarks"] = len(after_items)
    # A changed bookmark target role also changes the reading metadata.
    # Report the more specific navigation error first.
    verify_placements(data, answer)
    after = action_inventory(answer.data)
    if after["unbound"]:
        raise VerificationError("the copy holds an action no trigger reaches")
    if after["chained"]:
        raise VerificationError("the copy holds an action chain")
    if operation.mode != "static":
        if after["triggers"] != before["triggers"]:
            raise VerificationError("the copy lost or gained a trigger")
        return
    clicks = before["clicks"]
    if clicks is None or before["chained"] != any(len(v) > 1 for v in clicks.values()):
        raise VerificationError("a static input has an unverified action chain")
    navigation = {
        key: count for key, count in before["triggers"].items() if key[1] in ("GoTo", "URI")
    }
    # The discarded click actions are the retained links' own URI triggers
    # the copy gives up (#612); every other navigation trigger survives.
    for _page, _slot, _link, _action in discards:
        entry = ("annotation", "URI")
        if navigation.get(entry, 0) < 1:
            raise VerificationError("a discarded link click action is not the input's")
        navigation[entry] -= 1
        if not navigation[entry]:
            del navigation[entry]
    if after["triggers"] != navigation:
        raise VerificationError("a navigation trigger changed or another trigger remains")
    check_no_field_records(answer.data)
    if structure_ids(data) != structure_ids(answer.data):
        raise VerificationError("a structure identifier changed its logical position or role")
    loss = answer.static_loss
    if loss is None:
        raise VerificationError("a static copy without its loss receipt")
    if loss.discarded_link_actions != len(discards):
        raise VerificationError(
            "the loss receipt does not agree with the file on discarded link actions"
        )
    with qpdf_engine.open(
        io.BytesIO(answer.data), inherit_page_attributes=False, attempt_recovery=False
    ) as raw_copy:
        assert_no_discarded_survivor(raw_copy)
    # Match the inventory independently of the raw control walk. A field
    # without a page slot must be in the separate field receipt.
    resets = before["resets"]
    if resets is None or clicks and (resets or scripts):
        raise VerificationError("unverified primary reset trigger")
    expected_clicks = sorted(
        [(*slot, "A", "Hide", flags) for slot, flags in clicks.items()]
        + [(*slot, "A", "ResetForm", count) for slot, count in resets.items()]
    )
    widget_rows = [_widget_trigger(row) for row in record["actions"]]
    if [row for row in widget_rows if row[4] == "A"] != expected_clicks or [
        (
            v.widget.page_index,
            v.widget.annotation_index,
            v.widget.object_number,
            v.widget.generation,
            v.event,
            v.kind,
            v.reset_exclusions if v.kind == "ResetForm" else v.hide,
        )
        for v in answer.removed_actions
        if v.event == "A"
    ] != expected_clicks:
        raise VerificationError("a primary widget trigger does not match the inventory")
    removed = Counter(row for row in widget_rows if row[4] != "A")
    removed.update((None, None, *row) for row in record["field_actions"])
    if (
        removed != before["bindings"]
        or before["triggers"].total()
        != sum(navigation.values())
        + removed.total()
        + len(expected_clicks)
        + scripts
        + len(discards)
        or removed.total() + len(expected_clicks)
        != len(answer.removed_actions) + len(loss.field_actions)
    ):
        raise VerificationError("the loss receipt does not hold every removed trigger")
    record["loss"] = {
        "fields": loss.fields,
        "widgets": loss.widgets,
        "blank_widgets": loss.blank_widgets,
        "alternate_names": loss.alternate_names,
        "unlinked_widgets": loss.unlinked_widgets,
        "field_actions": len(loss.field_actions),
        "retained_links": loss.retained_links,
        "discarded_link_actions": loss.discarded_link_actions,
        "retained_bookmarks": loss.retained_bookmarks,
        "discarded_bookmarks": loss.discarded_bookmarks,
        "discarded_widget_lists": loss.discarded_widget_lists,
        "discarded_field_declarations": loss.discarded_field_declarations,
        "discarded_widget_dates": loss.discarded_widget_dates,
        "discarded_field_alternate_names": loss.discarded_field_alternate_names,
        "discarded_empty_extensions": loss.discarded_empty_extensions,
        "isolated_text_slots": loss.isolated_text_slots,
        "unowned_artifacts": loss.unowned_artifacts,
        "logical_artifacts": loss.logical_artifacts,
        "retained_strikeouts": loss.retained_strikeouts,
        "retained_embedded_files": loss.retained_embedded_files,
        "discarded_document_scripts": loss.discarded_document_scripts,
    }
    for key in _WIDGET_LISTS:
        record["loss"][key] = [
            [ref.page_index, ref.annotation_index, ref.object_number, ref.generation]
            for ref in getattr(loss, key)
        ]
    # An event named /V is distinct from the current value. Record
    # the storage of the field declarations separately from the triggers.
    for action in loss.field_actions:
        if action.event not in ("K", "F", "V"):
            raise VerificationError("a field trigger of an unrecorded event")
    record["declarations"] = text_declarations(data)
    inventory = widget_inventory(data)
    with pdfacts.open(data) as original:
        input_fields = pdfacts.fields(original)
    if not isinstance(input_fields, tuple):
        raise VerificationError("the fields of the input are unknown")
    expected = {
        "fields": len(input_fields),
        "widgets": inventory["widgets"],
        # verify_placements has independently matched every generated
        # identity to a missing normal Off and the exact printed stroke.
        "blank_widgets": inventory["blanks"] - len(answer.generated_appearances),
        "alternate_names": inventory["tooltips"],
        "retained_links": link_count(answer.data),
        "retained_bookmarks": len(after_items),
        # The omitted entries are the input's old ones: each carries a GoTo
        # action that no live trigger reaches.
        "discarded_bookmarks": before["unbound kinds"].get("GoTo", 0),
        "discarded_document_scripts": scripts,
        "retained_embedded_files": embedded_count(
            data, before["embedded"], answer.data, after["embedded"]
        ),
        **annotation_losses(data),
        "discarded_empty_extensions": empty_extensions(data),
    }
    for key, count in expected.items():
        if record["loss"][key] != count:
            raise VerificationError(f"the loss receipt does not agree with the file on {key}")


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
        # Follow only field membership. An annotation's /P can lead to
        # arbitrary page resources. A /TU there is not a form label.
        form = pdf.Root.get("/AcroForm")
        pending = list(form.get("/Fields", [])) if form is not None else []
        pending.extend(
            annot
            for page in pdf.pages
            for annot in page.obj.get("/Annots", [])
            if isinstance(annot, qpdf_engine.Dictionary)
            and annot.get("/Subtype") == qpdf_engine.Name.Widget
        )
        seen = set()
        while pending:
            node = pending.pop()
            if not isinstance(node, qpdf_engine.Dictionary):
                continue
            if node.is_indirect:
                if node.objgen in seen:
                    continue
                seen.add(node.objgen)
            counts["tooltips"] += int("/TU" in node)
            kids = node.get("/Kids")
            if isinstance(kids, qpdf_engine.Array):
                pending.extend(kids)
    return counts


def embedded_count(data: bytes, before, copy: bytes, after) -> int:
    """Check both inventories independently of the writer and its loss count.

    The navigation fingerprint compares names, sharing, stream metadata and
    stored bytes across saves. Check the omitted /Length and outside owners here.
    """

    def count(source, inventory):
        specs, streams = inventory
        with qpdf_engine.open(io.BytesIO(source), attempt_recovery=False) as pdf:
            names = pdf.Root.get("/Names")
            if names is None or "/EmbeddedFiles" not in names:
                if specs != () or streams != ():
                    raise VerificationError("unindexed embedded file")
                return 0
            leaf = names.EmbeddedFiles
            pairs = leaf.get("/Names") if isinstance(leaf, qpdf_engine.Dictionary) else None
            if (
                not specs
                or len(specs) != 1
                or specs[0].streams != 0
                or not isinstance(pairs, qpdf_engine.Array)
                or len(pairs) != 2
                or not isinstance(pairs[1], qpdf_engine.Dictionary)
                or pairs[1].objgen != specs[0].specification
                or not isinstance(pairs[1].get("/EF"), qpdf_engine.Dictionary)
                or set(pairs[1].EF.keys()) != {"/F"}
                or not isinstance(pairs[1].EF.F, qpdf_engine.Stream)
            ):
                raise VerificationError("unverified embedded file binding")
            stream = pairs[1].EF.F
            roles = {o.objgen for o in (names, leaf, pairs[1], stream)}
            refs = walk_references(pdf)
            if (
                len(roles) != 4
                or streams != ((stream.objgen,),)
                or any(refs[r] != 1 for r in roles)
                or stream.get("/Length") != len(stream.read_raw_bytes())
                or pdf.get_warnings()
            ):
                raise VerificationError("unverified embedded file storage")
            return 1

    original = count(data, before)
    if count(copy, after) != original:
        raise VerificationError("changed embedded file count")
    return original


def check_no_field_records(data: bytes) -> None:
    """A public empty field list cannot detect unreachable declarations."""
    with qpdf_engine.open(io.BytesIO(data), attempt_recovery=False) as pdf:
        if "/AcroForm" in pdf.Root or any(
            isinstance(obj, (qpdf_engine.Dictionary, qpdf_engine.Stream))
            and ("/FT" in obj or obj.get("/Subtype") == qpdf_engine.Name.Widget)
            for obj in pdf.objects
        ):
            raise VerificationError("a static copy retained a field or widget record")


def annotation_losses(data: bytes) -> dict[str, int]:
    """Count unlinked widget slots and independently identify unused
    copies of page lists and field records outside the live form.
    """
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:
        tagged = "/StructTreeRoot" in pdf.Root
        unlinked = dates = 0
        wanted = set()
        for page in pdf.pages:
            entries = page.obj.get("/Annots", [])
            widgets = [a for a in entries if a.get("/Subtype") == qpdf_engine.Name.Widget]
            dates += sum("/M" in w for w in widgets)
            if tagged:
                unlinked += sum("/StructParent" not in w for w in widgets)
            if widgets and len(widgets) == len(entries):
                wanted.add(tuple(w.objgen for w in widgets))
        referenced = walk_references(pdf)
        roots = {field.objgen for field in pdf.Root.AcroForm.Fields}
        targets = set()
        labels = 0
        # Independently inventory every current field dictionary without
        # an incoming reference, even if stored outside the catalog graph.
        for obj in pdf.objects:
            if (
                not isinstance(obj, qpdf_engine.Dictionary)
                or obj.objgen in referenced
                or "/FT" not in obj
            ):
                continue
            kids = obj.get("/Kids")
            if (
                obj.FT != qpdf_engine.Name.Tx
                or not isinstance(kids, qpdf_engine.Array)
                or kids.is_indirect
                or len(kids) != 1
                or not isinstance(kids[0], qpdf_engine.Dictionary)
                or kids[0].objgen not in roots
                or kids[0].objgen in targets
                or kids[0].get("/Subtype") != qpdf_engine.Name.Widget
                or "/AP" in kids[0]
                or "/StructParent" not in kids[0]
            ):
                raise VerificationError("unexpected unused field reference")
            targets.add(kids[0].objgen)
            labels += int("/TU" in obj)
        detached = sum(
            1
            for obj in pdf.objects
            if isinstance(obj, qpdf_engine.Array)
            and obj.is_indirect
            and obj.objgen not in referenced
            and all(getattr(child, "is_indirect", False) for child in obj)
            and tuple(child.objgen for child in obj) in wanted
        )
    return {
        "unlinked_widgets": unlinked,
        "discarded_widget_lists": detached,
        "discarded_field_declarations": len(targets),
        "discarded_widget_dates": dates,
        "discarded_field_alternate_names": labels,
    }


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


def inert_walk(data: bytes) -> None:
    """That the file is inert: no key an action or a script hangs on, no
    action dictionary, in the trailer or in any object. Marked-content
    attributes are not actions: a /A that names no action but carries an
    inert layout or table attribute owner is structure, and stays."""
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:

        def check(value) -> None:
            if isinstance(value, (qpdf_engine.Stream, qpdf_engine.Dictionary)):
                found = sorted(set(FORBIDDEN_KEYS) & set(value.keys()))
                if found:
                    raise VerificationError(f"the file is not inert ({found[0]})")
                if value.get("/Type") == qpdf_engine.Name.Action:
                    raise VerificationError("the file holds an action dictionary")
                if value.get("/S") in ACTION_KINDS:
                    raise VerificationError("the file holds an action")
                if "/A" in value:
                    attributes = value.A if isinstance(value.A, qpdf_engine.Array) else [value.A]
                    for attribute in attributes:
                        if (
                            not isinstance(attribute, qpdf_engine.Dictionary)
                            or attribute.get("/O") not in INERT_ATTRIBUTE_OWNERS
                            or "/S" in attribute
                        ):
                            raise VerificationError("the file carries an action attribute")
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


def _link_slot(annot, pages):
    """Only explicit local destinations with directly checkable coordinates."""
    if "/Dest" not in annot:
        return "/A"
    dest = annot.Dest
    sizes = {"/Fit": 2, "/FitV": 3, "/FitH": 3, "/XYZ": 5}
    if (
        any(key in ("/A", "/AA") for key, _ in annot.items())
        or not isinstance(dest, qpdf_engine.Array)
        or dest.is_indirect
        or not 2 <= len(dest) <= 5
        or not isinstance(dest[0], qpdf_engine.Dictionary)
        or not dest[0].is_indirect
        or dest[0].objgen not in pages
        or dest[0].get("/Type") != qpdf_engine.Name.Page
        or not isinstance(dest[1], qpdf_engine.Name)
        or sizes.get(str(dest[1])) != len(dest)
    ):
        raise VerificationError("unverified local link destination")
    for pos in range(2, len(dest)):
        # Null cannot be distinguished here from a dangling reference.
        value = dest[pos]
        if (
            type(value) not in (int, Decimal)
            or not -1_000_000 <= value <= 1_000_000
            or (pos == 4 and value < 0)
        ):
            raise VerificationError("unverified local link coordinate")
    return "/Dest"


def rendering_untouched(original: bytes, control: bytes, record=None) -> dict:
    """That the inert control kept everything a rendering can see, compared
    against the file it was built from: every page's own dictionary, and
    every annotation, read as written. Only the slots the inerting strips
    are lifted out of the comparison — a link's /A or /Dest and a widget's verified /A or /AA at the
    annotation's own level, and the /P back-reference, read as the page's
    position; every other key, nested keys included, is compared as
    written. Returns what was compared, so nothing is skipped in silence."""
    compared = {"pages": 0, "annots": 0}
    clicks = {(row[2], row[3]) for row in (record or {}).get("actions", []) if row[4] == "A"}

    def positions(pdf) -> dict:
        return {page.obj.objgen: index for index, page in enumerate(pdf.pages)}

    def field_aware(obj, seen: dict) -> tuple:
        """A fingerprint that leaves out the /AA of a field dictionary: the
        inerting strips those, matched to the field receipts, and the
        annotation's /Parent reaches them. Streams hash their decoded
        content: the control save may write them uncompressed."""
        prefix = None
        if getattr(obj, "is_indirect", False):
            if obj.objgen in seen:
                return ("ref", seen[obj.objgen])
            seen[obj.objgen] = prefix = len(seen)
        if isinstance(obj, (qpdf_engine.Stream, qpdf_engine.Dictionary)):
            digest = None
            if isinstance(obj, qpdf_engine.Stream):
                try:
                    digest = sha(obj.read_bytes())
                except Exception:  # noqa: BLE001 - an undecodable stream, on both sides alike
                    digest = sha(obj.read_raw_bytes())
            # The action slots the inerting strips are left out wherever the
            # traversal reaches them: the /AA of a field or of a widget
            # (receipt-matched, also over /Parent and /Kids), and the /A or /Dest of a
            # retained link. The /P back-reference is page identity, verified
            # at the annotation level, and a page reached over it is compared
            # at the page level.
            skip = {"/Length"}
            subtype = obj.get("/Subtype")
            if "/FT" in obj or "/T" in obj or subtype == qpdf_engine.Name.Widget:
                skip.add("/AA")
            if subtype == qpdf_engine.Name.Widget and obj.objgen in clicks:
                # A sibling reached over /Parent and /Kids may own a click.
                skip.add("/A")
            if subtype == qpdf_engine.Name.Link or subtype == qpdf_engine.Name.Widget:
                skip.add("/P")
            return (
                prefix,
                "dict",
                digest,
                tuple(
                    (key, field_aware(obj[key], seen))
                    for key in sorted(obj.keys())
                    if key not in skip
                ),
            )
        if isinstance(obj, qpdf_engine.Array):
            return (prefix, "array", tuple(field_aware(child, seen) for child in obj))
        if isinstance(obj, (qpdf_engine.Name, qpdf_engine.String)):
            return (prefix, str(obj._type_code), bytes(obj))
        return (prefix, str(obj))

    def page_of(annot, pages):
        """The position of the page an annotation's /P names."""
        back = annot.get("/P")
        if back is None:
            return None
        if getattr(back, "is_indirect", False) and back.objgen in pages:
            return ("page", pages[back.objgen])
        return ("inline", fingerprint(back))

    with (
        qpdf_engine.open(
            io.BytesIO(original), inherit_page_attributes=False, attempt_recovery=False
        ) as before,
        qpdf_engine.open(
            io.BytesIO(control), inherit_page_attributes=False, attempt_recovery=False
        ) as after,
    ):
        if len(before.pages) != len(after.pages):
            raise VerificationError("the control has another page count")
        pages_before, pages_after = positions(before), positions(after)
        for index, (one, two) in enumerate(zip(before.pages, after.pages, strict=True)):
            compared["pages"] += 1

            def field_aware_page(obj, seen: dict) -> tuple:
                if isinstance(obj, qpdf_engine.Dictionary) or isinstance(obj, qpdf_engine.Stream):
                    return (
                        field_aware(obj, seen)
                        if not isinstance(obj, qpdf_engine.Stream)
                        else field_aware(obj, seen)
                    )
                return field_aware(obj, seen)

            if fingerprint(one.obj, skip=frozenset({"/Annots"}), decode=True) != fingerprint(
                two.obj, skip=frozenset({"/Annots"}), decode=True
            ):
                raise VerificationError(f"page {index}: the control changed the page")
            annots_one = one.obj.get("/Annots", [])
            annots_two = two.obj.get("/Annots", [])
            if len(annots_one) != len(annots_two):
                raise VerificationError(f"page {index}: the control changed the annotations")
            for annot_one, annot_two in zip(annots_one, annots_two, strict=True):
                compared["annots"] += 1
                subtype = annot_one.get("/Subtype")
                # The page back-reference names the same page on both sides.
                if page_of(annot_one, pages_before) != page_of(annot_two, pages_after):
                    raise VerificationError(f"page {index}: the control repointed an annotation")
                # The action slot the inerting strips is gone from the
                # control, and nothing was added where the input had none.
                action = (
                    _link_slot(annot_one, pages_before)
                    if subtype == qpdf_engine.Name.Link
                    else ("/AA" if subtype == qpdf_engine.Name.Widget else None)
                )
                if action is not None and action in annot_two:
                    raise VerificationError(f"page {index}: the control holds an action slot")
                # Every other key, nested keys included, reads as written;
                # a field's /AA reached over /Parent is the inerting's own
                # receipted strip and is left out on both sides.
                lift = {"/P", action} - {None}
                if subtype == qpdf_engine.Name.Widget and annot_one.objgen in clicks:
                    if "/A" not in annot_one or "/A" in annot_two:
                        raise VerificationError("the primary trigger was not removed")
                    lift.add("/A")
                keys_one = set(annot_one.keys()) - lift
                keys_two = set(annot_two.keys()) - lift
                if keys_one != keys_two or any(
                    field_aware(annot_one[key], {}) != field_aware(annot_two[key], {})
                    for key in keys_one
                ):
                    raise VerificationError(f"page {index}: the control changed an annotation")
    return compared


def _widget_trigger(row):
    if len(row) == 6 and row[4] != "A":
        return tuple(row)
    if (
        len(row) == 7
        and tuple(row[4:6]) == ("A", "Hide")
        and type(row[6]) is list
        and 1 <= len(row[6]) <= 32
        and all(type(flag) is bool for flag in row[6])
    ):
        return (*row[:6], tuple(row[6]))
    if (
        len(row) == 7
        and tuple(row[4:6]) == ("A", "ResetForm")
        and type(row[6]) is int
        and 1 <= row[6] <= 4096
    ):
        return tuple(row)
    raise VerificationError("invalid widget trigger receipt")


def _reset_targets(pdf):
    """Build full names from the page side, excluding pure widget children."""
    targets = {}
    for page in pdf.pages:
        for widget in page.obj.get("/Annots", ()):
            if widget.get("/Subtype") != qpdf_engine.Name.Widget:
                continue
            node = widget if "/T" in widget else widget.get("/Parent")
            owner = getattr(node, "objgen", None)
            parts = []
            while node is not None:
                if not (
                    isinstance(node, qpdf_engine.Dictionary)
                    and node.is_indirect
                    and isinstance(node.get("/T"), qpdf_engine.String)
                    and not node.T.is_indirect
                    and len(parts) <= 32
                ):
                    raise VerificationError("unverified reset field chain")
                part = bytes(node.T)
                if not 0 < len(part) <= 4096 or b"." in part:
                    raise VerificationError("invalid reset field name")
                parts.append(part)
                node = node.get("/Parent")
            key = b".".join(reversed(parts))
            if not 0 < len(key) <= 4096 or targets.setdefault(key, owner) != owner:
                raise VerificationError("ambiguous reset field name")
    return targets


def _reset_count(widget, incoming, seen, targets):
    action = widget.A
    names = action.get("/Fields")
    if not (
        "/T" in widget
        and "/AA" not in widget
        and action.is_indirect
        and action.objgen not in seen
        and incoming[action.objgen] == 1
        and {k for k, _ in action.items()}
        == set(action.keys())
        <= {"/Type", "/S", "/Fields", "/Flags"}
        and action.get("/Type", qpdf_engine.Name.Action) == qpdf_engine.Name.Action
        and type(action.get("/Flags")) is int
        and action.Flags == 1
        and isinstance(names, qpdf_engine.Array)
        and not names.is_indirect
        and 0 < len(names) <= len(targets)
        and all(isinstance(n, qpdf_engine.String) and not n.is_indirect for n in names)
    ):
        raise VerificationError("unverified widget reset in the control")
    excluded = {bytes(n) for n in names}
    if len(excluded) != len(names) or not excluded <= targets.keys():
        raise VerificationError("unresolved widget reset in the control")
    seen.add(action.objgen)
    return len(excluded)


def _click_steps(action, incoming, seen):
    """Check the input dictionaries independently before stripping the primary slot."""
    flags = []
    while True:
        if not (
            isinstance(action, qpdf_engine.Dictionary)
            and action.is_indirect
            and action.objgen not in seen
            and incoming[action.objgen] == 1
            and len(flags) < 32
            and {k for k, _ in action.items()}
            == set(action.keys())
            <= {"/Type", "/S", "/T", "/H", "/Next"}
            and action.get("/Type", qpdf_engine.Name.Action) == qpdf_engine.Name.Action
            and action.get("/S") == qpdf_engine.Name.Hide
            and isinstance(action.get("/T"), qpdf_engine.String)
            and not action.T.is_indirect
            and 1 <= len(bytes(action.T)) <= 4096
            and type(action.get("/H", True)) is bool
        ):
            raise VerificationError("unverified widget click in the control")
        seen.add(action.objgen)
        flags.append(action.get("/H", True))
        if "/Next" not in action:
            return tuple(flags)
        action = action.Next


def _focus_owner(widget, incoming):
    """Independently check the merged widget and private action before inerting."""
    action = widget.AA.Fo
    owner = widget
    text = False
    for _ in range(33):
        if not isinstance(owner, qpdf_engine.Dictionary) or not owner.is_indirect:
            raise VerificationError("invalid focus owner")
        if "/FT" in owner:
            if owner.FT != qpdf_engine.Name.Tx:
                raise VerificationError("unexpected focus field type")
            text = True
        for key in ("/V", "/DV"):
            if key in owner and (
                not isinstance(owner[key], qpdf_engine.String) or bytes(owner[key])
            ):
                raise VerificationError("nonblank focus field")
        if "/Parent" not in owner:
            break
        owner = owner.Parent
    else:
        raise VerificationError("excessive focus field depth")
    if not (
        text
        and isinstance(widget.get("/T"), qpdf_engine.String)
        and widget.get("/F") == 4
        and not any(k in widget for k in ("/AP", "/AS", "/A", "/Kids"))
        and isinstance(action, qpdf_engine.Dictionary)
        and action.is_indirect
        and incoming[action.objgen] == 1
        and set(action.keys()) <= {"/S", "/JS", "/Type"}
        and action.get("/S") == qpdf_engine.Name.JavaScript
        and action.get("/Type", qpdf_engine.Name.Action) == qpdf_engine.Name.Action
        and (
            isinstance(action.get("/JS"), qpdf_engine.String)
            and not action.JS.is_indirect
            or isinstance(action.get("/JS"), qpdf_engine.Stream)
            and incoming[action.JS.objgen] == 1
        )
    ):
        raise VerificationError("unverified widget focus action")


def inert_control(data: bytes, record: dict) -> bytes:
    """The inert control of one side: the file with the receipt's verified
    widget triggers and its navigation actions removed, written in memory,
    then proven to reopen as it was written, to keep everything a rendering
    sees, and to be inert. Only controls are rendered."""
    expected = [_widget_trigger(entry) for entry in record["actions"]]
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:
        pages = {page.obj.objgen for page in pdf.pages}
        removed: list[tuple] = []
        scripts = record.get("loss", {}).get("discarded_document_scripts", 0)
        incoming = (
            walk_references(pdf)
            if scripts or any(row[4] in ("A", "Fo") for row in expected)
            else Counter()
        )
        _discard_script(pdf, scripts, incoming)
        targets = _reset_targets(pdf) if any(row[5] == "ResetForm" for row in expected) else {}
        seen = set()
        for page_index, page in enumerate(pdf.pages):
            for position, annot in enumerate(page.obj.get("/Annots", [])):
                if annot.get("/Subtype") == qpdf_engine.Name.Widget and "/A" in annot:
                    if "/AA" in annot and "/Fo" in annot.AA:
                        raise VerificationError("primary click on a focus widget")
                    slot = (page_index, position, *annot.objgen, "A")
                    if (
                        isinstance(annot.A, qpdf_engine.Dictionary)
                        and annot.A.get("/S") == qpdf_engine.Name.ResetForm
                    ):
                        click = (*slot, "ResetForm", _reset_count(annot, incoming, seen, targets))
                    else:
                        click = (*slot, "Hide", _click_steps(annot.A, incoming, seen))
                    if len(removed) >= len(expected) or expected[len(removed)] != click:
                        raise VerificationError("a primary trigger the receipt does not hold")
                    removed.append(click)
                    del annot["/A"]
                if annot.get("/Subtype") == qpdf_engine.Name.Widget and "/AA" in annot:
                    events = annot.AA
                    order = ("/K", "/F", "/V", "/Fo")
                    if events.is_indirect or not set(events.keys()) <= set(order):
                        raise VerificationError("a trigger the receipt does not hold")
                    if "/Fo" in events:
                        _focus_owner(annot, incoming)
                    for event in order:
                        if event not in events:
                            continue
                        # The payload may be a direct string or a stream; the
                        # receipt holds the trigger without it, and the whole
                        # /AA goes, so the control stays inert either way.
                        if not isinstance(
                            events[event].JS, (qpdf_engine.String, qpdf_engine.Stream)
                        ):
                            raise VerificationError("a trigger the receipt does not hold")
                        removed.append(
                            (page_index, position, *annot.objgen, event[1:], "JavaScript")
                        )
                    del annot["/AA"]
                elif annot.get("/Subtype") == qpdf_engine.Name.Link:
                    if _link_slot(annot, pages) == "/Dest":
                        del annot["/Dest"]
                        continue
                    if "/A" not in annot:
                        continue
                    # A retained link's action is a web address or a local
                    # destination the library verified; both are inert once
                    # the whole action dictionary is gone.
                    if annot.A.get("/S") not in (qpdf_engine.Name.URI, qpdf_engine.Name.GoTo):
                        raise VerificationError("a link action that is not retained navigation")
                    if annot.A.get("/S") == qpdf_engine.Name.GoTo and not isinstance(
                        annot.A.get("/D"), (qpdf_engine.Array, qpdf_engine.Dictionary)
                    ):
                        raise VerificationError("a local link without a destination")
                    del annot["/A"]
        if [one[:2] + one[4:] for one in removed] != [one[:2] + one[4:] for one in expected]:
            raise VerificationError("the removed triggers are not the receipt's")
        if [one[2:4] for one in removed] != [one[2:4] for one in expected]:
            raise VerificationError("the removed triggers are not the receipt's")
        # Separate fields carry triggers of their own, receipted apart.
        field_expected = [tuple(one) for one in record.get("field_actions", [])]
        removed_fields: list[tuple] = []
        for obj in pdf.objects:
            if not isinstance(obj, qpdf_engine.Dictionary) or "/AA" not in obj:
                continue
            if obj.get("/Subtype") == qpdf_engine.Name.Widget or "/T" not in obj:
                continue
            events = obj.AA
            if events.is_indirect or not set(events.keys()) <= {"/K", "/F", "/V"}:
                raise VerificationError("a field trigger the receipt does not hold")
            for event in ("/K", "/F", "/V"):
                if event not in events:
                    continue
                if not isinstance(events[event].JS, (qpdf_engine.String, qpdf_engine.Stream)):
                    raise VerificationError("a field trigger the receipt does not hold")
                removed_fields.append((*obj.objgen, event[1], "JavaScript"))
            del obj["/AA"]
        if removed_fields != field_expected:
            raise VerificationError("the removed field triggers are not the receipt's")
        # No /Names may survive in a rendering control. The verified leaf
        # only points back to existing logical children. Keep those children
        # and their IDs. The actual output retains the entire index.
        tree = pdf.Root.get("/StructTreeRoot")
        if tree is not None and "/IDTree" in tree:
            structure_ids(data)
            del tree["/IDTree"]
        for key in STRIPPED_ROOT_KEYS:
            if key in pdf.Root:
                del pdf.Root[key]
        return _save_control(pdf)


def _save_control(pdf) -> bytes:
    """Check the entire intended graph after saving an in-memory reference."""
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
    inert_walk(control)
    return control


def _overlay_slots(data: bytes, pages: list[dict[int, str]]) -> None:
    """Compare every widget position, including any seen only by the overlay."""
    from pdfacts.core import runtime

    raw = renderer.raw
    inert_walk(data)
    runtime.start()
    with runtime.engine(), renderer.PdfDocument(data) as pdf:
        if len(pdf) != len(pages):
            raise VerificationError("overlay page count mismatch")
        pdf.init_forms()
        for index, expected in enumerate(pages):
            page = pdf[index]
            try:
                pending = dict(expected)
                count = raw.FPDFPage_GetAnnotCount(page)
                if count < 0:
                    raise VerificationError("unreadable overlay annotations")
                for slot in range(count):
                    annot = raw.FPDFPage_GetAnnot(page, slot)
                    if not annot:
                        raise VerificationError("missing overlay annotation")
                    try:
                        if raw.FPDFAnnot_GetSubtype(annot) != raw.FPDF_ANNOT_WIDGET:
                            continue
                        name = pending.pop(slot, None)
                        if name is None:
                            raise VerificationError("unexpected overlay widget")
                        # Allocate from the checked field, never an unchecked
                        # return length. Compare the terminator as well.
                        encoded = name.encode("utf-16-le") + b"\0\0"
                        size = len(encoded)
                        buf = (raw.FPDF_WCHAR * (size // 2))()
                        buf[-1] = 0xFFFF
                        used = raw.FPDFAnnot_GetFormFieldName(pdf.formenv, annot, buf, size)
                        if used != size or bytes(buf) != encoded:
                            raise VerificationError("overlay field identity mismatch")
                    finally:
                        raw.FPDFPage_CloseAnnot(annot)
                if pending:
                    raise VerificationError("missing overlay widget")
            finally:
                page.close()


def verify_overlay(data: bytes, generated=frozenset()) -> set[tuple[int, int]]:
    """Resolve the generated slots again after inerting. Only omitted text is blank."""
    blanks = set()
    pending = set(generated)
    with pdfacts.open(data) as doc:
        fields = pdfacts.fields(doc)
        if not isinstance(fields, tuple) or not fields:
            raise VerificationError("missing overlay field identity")
        owners = {}
        names = set()
        for field in fields:
            name = field.name
            if (
                not isinstance(name, str)
                or not name
                or "\0" in name
                or "\ufffd" in name
                or name in names
                or field.ref in owners
            ):
                raise VerificationError("ambiguous overlay field identity")
            owners[field.ref] = name
            names.add(name)
        claimed = set()
        pages = []
        for index in range(doc.page_count):
            widgets = pdfacts.widgets(doc, index)
            if not isinstance(widgets, tuple):
                raise VerificationError("unreadable overlay widgets")
            slots = {}
            for widget in widgets:
                field = widget.field
                slot = widget.ref.annotation_index
                if (
                    not isinstance(field, pdfacts.Field)
                    or field.ref not in owners
                    or field.name != owners[field.ref]
                    or slot in slots
                ):
                    raise VerificationError("inconsistent overlay field identity")
                if (index, slot) in pending:
                    if (
                        field.type is not pdfacts.FieldType.CHECKBOX
                        or widget.appearance is not None
                        or not isinstance(widget.state, pdfacts.Name)
                        or widget.state.raw != b"Off"
                        or widget.annotation_flags != 4
                    ):
                        raise VerificationError("inconsistent generated checkbox")
                    pending.remove((index, slot))
                elif widget.appearance is None:
                    if field.type is not pdfacts.FieldType.TEXT:
                        raise VerificationError("missing generated checkbox receipt")
                    blanks.add((index, slot))
                claimed.add(field.ref)
                slots[slot] = field.name
            pages.append(slots)
        if claimed != owners.keys():
            raise VerificationError("unclaimed overlay field identity")
        if pending:
            raise VerificationError("unknown generated checkbox")
    _overlay_slots(data, pages)
    return blanks


def render(data: bytes, index: int, forms: bool, scale: float, *, printing: bool) -> np.ndarray:
    """One page as RGB, PDFium's forms enabled only where the caller asks;
    annotations are drawn on both sides of a comparison alike."""
    from pdfacts.core import runtime

    runtime.start()
    with runtime.engine(), renderer.PdfDocument(data) as pdf:
        if forms:
            pdf.init_forms()
        page = pdf[index]
        try:
            bitmap = page.render(
                scale=scale,
                may_draw_forms=forms,
                draw_annots=True,
                optimize_mode="print" if printing else None,
            )
            try:
                return np.asarray(bitmap.to_pil().convert("RGB")).copy()
            finally:
                bitmap.close()
        finally:
            page.close()


def page_facts(data: bytes, screen=frozenset()) -> list[list[tuple]]:
    """Per page, the widget rectangles with whether they are blank, and the
    annotation position they stand at. A page whose widgets are unknown
    cannot be classified and refuses the comparison."""
    with pdfacts.open(data) as document:
        pending = set(screen)
        pages = []
        for index in range(document.page_count):
            facts = pdfacts.widgets(document, index)
            if isinstance(facts, pdfacts.Unknown):
                raise VerificationError(f"page {index}: the widgets are unknown")
            # The forms overlay can paint a screen-only widget even with
            # PDFium's print flag. Check the source declarations separately.
            for fact in facts:
                slot = index, fact.ref.annotation_index
                if (
                    slot in pending
                    and fact.annotation_flags == 0
                    and isinstance(fact.field, pdfacts.Field)
                    and fact.field.type is pdfacts.FieldType.TEXT
                    and isinstance(fact.appearance, pdfacts.AnnotationAppearance)
                ):
                    pending.remove(slot)
                elif fact.annotation_flags not in (4, 4 | 64):
                    raise VerificationError(f"page {index}: cannot verify widget print visibility")
            pages.append(
                [(fact.rect, fact.appearance is None, fact.ref.annotation_index) for fact in facts]
            )
        if pending:
            raise VerificationError("inconsistent screen-only widget slots")
        return pages


def masks(entries: Sequence[tuple], drawn: set[int], width: int, height: int, geometry) -> dict:
    """The regions of one rendered page: blank widget rectangles, those with
    saved artwork, generated artwork, and the rest."""
    blank = np.zeros((height, width), dtype=bool)
    paint = np.zeros((height, width), dtype=bool)
    generated = np.zeros((height, width), dtype=bool)
    xs, ys = width / geometry.width, height / geometry.height
    for rect, is_blank, position in entries:
        target = generated if position in drawn else (blank if is_blank else paint)
        shown = geometry.to_display.apply_rect(rect)
        # Negative slice stops wrap from the far edge of the bitmap.
        # Intersect first, including widgets entirely above or left of it.
        left = max(0, math.floor(shown.x0 * xs))
        right = min(width, math.ceil(shown.x1 * xs))
        top = max(0, math.floor((geometry.height - shown.y1) * ys))
        bottom = min(height, math.ceil((geometry.height - shown.y0) * ys))
        if left < right and top < bottom:
            target[top:bottom, left:right] = True
    outside = ~(blank | paint | generated)
    return {"blank": blank, "paint": paint, "drawn": generated, "outside": outside}


def _hidden_blanks(data: bytes, slots: set[tuple[int, int]]) -> bytes:
    """Match the omitted page slots independently, then set just Hidden."""
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:
        found = set()
        for index, page in enumerate(pdf.pages):
            for position, annot in enumerate(page.obj.get("/Annots", [])):
                if annot.get("/Subtype") != qpdf_engine.Name.Widget or "/AP" in annot:
                    continue
                flags = annot.get("/F")
                if not annot.is_indirect or type(flags) is not int or flags not in (4, 68):
                    raise VerificationError("unexpected widget in omission control")
                found.add((index, position))
                annot.F = flags | 2
        if not found or found != slots:
            raise VerificationError("inconsistent omission slots")
        return _save_control(pdf)


def _print_control(data, screen, blanks, generated=frozenset()):
    """Hide only the approved screen slots. Keep the rest of the overlay active."""
    inert_walk(data)
    page_facts(data, screen)
    with qpdf_engine.open(
        io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
    ) as pdf:
        found = set()
        for index, page in enumerate(pdf.pages):
            for pos, widget in enumerate(page.obj.get("/Annots", [])):
                if widget.get("/Subtype") != qpdf_engine.Name.Widget or widget.get("/F", 0) in (
                    4,
                    68,
                ):
                    continue
                flags = widget.get("/F", 0)
                if (
                    not widget.is_indirect
                    or type(flags) is not int
                    or flags != 0
                    or (index, pos) not in screen
                    or "/AP" not in widget
                ):
                    raise VerificationError("unverified print control target")
                widget.F = 2
                found.add((index, pos))
        if not found or found != screen:
            raise VerificationError("inconsistent print control slots")
        control = _save_control(pdf)
    if verify_overlay(control, generated) != blanks:
        raise VerificationError("print control changed widget slots")
    return control


def compare_omissions(
    data: bytes,
    slots: set[tuple[int, int]],
    scales: Sequence[float],
    *,
    screen=frozenset(),
    print_control=None,
    generated=frozenset(),
) -> dict:
    """Measure the joint visible contribution of omitted widgets in each scene."""
    inert_walk(data)
    facts = page_facts(data, screen)
    hidden = _hidden_blanks(data, slots)
    if verify_overlay(hidden, generated) != slots:
        raise VerificationError("omission control changed widget slots")
    print_hidden = hidden
    if print_control is not None:
        print_hidden = _hidden_blanks(print_control, slots)
        if verify_overlay(print_hidden, generated) != slots:
            raise VerificationError("print omission control changed widget slots")
    affected = sorted({i for i, _ in slots})
    results = {"widgets": len(slots), "pages": len(affected)}
    with pdfacts.open(data) as original:
        for printing, view in ((False, "scales"), (True, "print scales")):
            totals = {}
            for scale in scales:
                counts = Counter()
                for index in affected:
                    before = render(
                        print_control if printing and print_control is not None else data,
                        index,
                        True,
                        scale,
                        printing=printing,
                    )
                    after = render(
                        print_hidden if printing else hidden, index, True, scale, printing=printing
                    )
                    if before.shape != after.shape:
                        raise VerificationError("omission control render shape mismatch")
                    height, width = before.shape[:2]
                    geometry = original.pages[index].geometry
                    drawn = {pos for page, pos in generated if page == index}
                    blank = masks(facts[index], drawn, width, height, geometry)["blank"]
                    changed = (before != after).any(axis=2)
                    counts["pages"] += 1
                    counts["pixels"] += int(changed.size)
                    counts["blank region"] += int(blank.sum())
                    counts["inside"] += int((blank & changed).sum())
                    counts["outside"] += int((~blank & changed).sum())
                totals[str(scale)] = dict(counts)
            results[view] = totals
    return results


def _area(sizes: Sequence[tuple[float, float]], scale: float) -> int:
    """Each displayed page rounds both dimensions up before adding its pixels."""
    return sum(math.ceil(w * scale) * math.ceil(h * scale) for w, h in sizes)


def _check_omissions(
    report: dict,
    slots: set[tuple[int, int]],
    scales: Sequence[float],
    sizes: Sequence[tuple[float, float]],
) -> None:
    affected = [sizes[i] for i in {page for page, _ in slots}]
    for key, expected in (("widgets", len(slots)), ("pages", len(affected))):
        if type(report.get(key)) is not int or report[key] != expected:
            raise VerificationError("incomplete omission inventory")
    metrics = ("pages", "pixels", "blank region", "inside", "outside")
    for view in ("scales", "print scales"):
        for scale in scales:
            row = report.get(view, {}).get(str(scale), {})
            if (
                any(type(row.get(key)) is not int for key in metrics)
                or row["pages"] != len(affected)
                or row["pixels"] != _area(affected, scale)
                or not 0 < row["blank region"] <= row["pixels"]
            ):
                raise VerificationError(f"incomplete omission comparison in {view} at {scale}")
            if row["inside"] or row["outside"]:
                raise VerificationError(f"omission changed pixels in {view} at {scale}")


def compare_visual(
    original_control: bytes,
    copy_control: bytes,
    output: bytes,
    facts: Sequence[Sequence[tuple]],
    generated: Sequence[set[int]],
    scales: Sequence[float],
    *,
    print_control=None,
) -> dict:
    """Keep the original display overlay, with a separate verified print scene when needed."""
    results = {}
    failures = []
    findings = []
    for printing, key in ((False, "scales"), (True, "print scales")):
        totals = _measure_view(
            print_control if printing and print_control is not None else original_control,
            copy_control,
            output,
            facts,
            generated,
            scales,
            printing=printing,
        )
        results[key] = {scale: dict(counts) for scale, counts in totals.items()}
        for scale, counts in totals.items():
            label = f"{'print' if printing else 'display'} scale {scale}"
            for region in ("outside", "blank", "public difference", "shared changed"):
                if counts[region]:
                    failures.append(f"{label}: {region} on {counts[region]} pixels")
            if counts["saved max channel"] > ARTWORK_LIMIT:
                findings.append(
                    f"{label}: saved artwork differs on {counts['saved']} pixels,"
                    f" max channel {counts['saved max channel']}"
                )
    return {**results, "failures": failures, "findings": findings}


def _public_difference(page, reference: np.ndarray, scale: float) -> int:
    bitmap = page.render(pixel_format="rgb", scale=scale)
    if (bitmap.height, bitmap.width, bitmap.channels) != reference.shape:
        raise VerificationError(f"public render shape mismatch at {scale}")
    public = (
        np.frombuffer(bitmap.data, dtype=np.uint8)
        .reshape((bitmap.height, bitmap.row_length))[:, : bitmap.width * 3]
        .reshape((bitmap.height, bitmap.width, 3))
    )
    return int((public != reference).any(axis=2).sum())


def _public_view(output: bytes, control: bytes, scales: Sequence[float]) -> dict:
    """Same inert pair, different public PDF. Only the display check needs repeating."""
    totals = {str(scale): Counter() for scale in scales}
    with pdfacts.open(output) as copy:
        for index in range(copy.page_count):
            for scale in scales:
                reference = render(control, index, False, scale, printing=False)
                counts = totals[str(scale)]
                counts["pages"] += 1
                counts["pixels"] += reference.shape[0] * reference.shape[1]
                counts["public difference"] += _public_difference(
                    copy.pages[index], reference, scale
                )
    return totals


def _record_public(visual: dict, output: str, measurements: dict, scales: Sequence[float]) -> None:
    """Bind a complete public comparison to the exact output that was rendered."""
    evidence = {}
    metrics = ("pages", "pixels", "public difference")
    for scale in scales:
        key = str(scale)
        expected = visual["scales"][key]
        row = measurements.get(key, {})
        for metric in metrics:
            if type(row.get(metric)) is not int:
                raise VerificationError(f"incomplete public comparison at {scale}")
        if row["pages"] != expected["pages"] or row["pixels"] != expected["pixels"]:
            raise VerificationError(f"incomplete public comparison at {scale}")
        if row["public difference"]:
            raise VerificationError(
                f"public difference at {scale} on {row['public difference']} pixels"
            )
        evidence[key] = {k: row[k] for k in metrics}
    visual.setdefault("public outputs", {})[output] = evidence


def _measure_view(
    original_control: bytes,
    copy_control: bytes,
    output: bytes,
    facts: Sequence[Sequence[tuple]],
    generated: Sequence[set[int]],
    scales: Sequence[float],
    *,
    printing: bool,
) -> dict[str, Counter]:
    """Count changes in each region without retaining pages between views."""
    totals: dict[str, Counter] = {str(scale): Counter() for scale in scales}
    with pdfacts.open(output) as copy:
        if len(facts) != copy.page_count or len(generated) != copy.page_count:
            raise VerificationError("incomplete page inventory for rendering")
        for index, entries in enumerate(facts):
            geometry = copy.pages[index].geometry
            for scale in scales:
                before = render(original_control, index, True, scale, printing=printing)
                after = render(copy_control, index, False, scale, printing=printing)
                if before.shape != after.shape:
                    raise VerificationError(f"page {index}: the renders disagree on their shape")
                height, width = after.shape[:2]
                regions = masks(entries, generated[index], width, height, geometry)
                delta = np.subtract(before, after, dtype=np.int16)
                np.abs(delta, out=delta)
                peak = delta.max(axis=2)
                del delta
                changed = peak != 0
                counts = totals[str(scale)]
                counts["pages"] += 1
                counts["pixels"] += int(changed.size)
                counts["changed"] += int(changed.sum())
                counts["exact pages"] += int(not changed.any())
                counts["max channel"] = max(counts["max channel"], int(peak.max()))
                if not printing:
                    counts["public difference"] += _public_difference(
                        copy.pages[index], after, scale
                    )
                shared = (regions["blank"] & regions["paint"]) | (
                    regions["drawn"] & (regions["blank"] | regions["paint"])
                )
                counts["shared mask"] += int(shared.sum())
                counts["shared changed"] += int((shared & changed).sum())
                counts["blank region"] += int(regions["blank"].sum())
                counts["blank"] += int((regions["blank"] & changed).sum())
                for name, mask in (("saved", regions["paint"]), ("drawn", regions["drawn"])):
                    pixels = int((mask & changed).sum())
                    counts[name] += pixels
                    key = f"{name} max channel"
                    local = int(peak.max(where=mask, initial=0)) if pixels else 0
                    counts[key] = max(counts[key], local)
                counts["outside"] += int((regions["outside"] & changed).sum())
    return totals


def as_matrix(matrix: dict) -> dict:
    """A proof matrix, keyed by input hash with two-part mode entries, as a
    receipt-shaped reference."""
    return {
        "inputs": {
            key: {
                "modes": {
                    mode: (
                        {"outcome": "success", "output": output}
                        if output
                        else {"outcome": "refused", "class": outcome_class(detail)}
                    )
                    for mode, (detail, output) in modes.items()
                }
            }
            for key, modes in matrix.items()
        }
    }


def _widget(page, position, number, generation):
    return dict(
        page_index=page,
        annotation_index=position,
        kind="Widget",
        object_number=number,
        generation=generation,
    )


def _proof(record: dict, *, losses_only: bool) -> dict:
    """Expand only the measured rows. Never project away supplied evidence."""
    loss = record.get("loss")
    if loss is not None:
        loss = dict(loss)
        for key in _WIDGET_LISTS:
            loss[key] = [_widget(*row) for row in loss[key]]
        loss["field_actions"] = [
            dict(field=dict(object_number=n, generation=g, path=None), event=e, kind=k)
            for n, g, e, k in record["field_actions"]
        ]
    result = dict(
        loss=loss,
        removed=[
            dict(
                widget=_widget(*row[:4]),
                event=row[4],
                kind=row[5],
                hide=row[6] if row[5] == "Hide" else [],
                reset_exclusions=row[6] if row[5] == "ResetForm" else 0,
            )
            for row in record["actions"]
        ],
    )
    if not losses_only:
        result.update(
            output=record["output"],
            pages=record.get("pages"),
            generated=[_widget(*row) for row in record["generated"]],
        )
    return result


def _compare_proof(receipt: dict, supplied: dict, *, losses_only: bool) -> list[str]:
    """Compare the complete success set, including types, order and empty lists.

    Serialize with sorted keys because Python equality treats True, 1 and
    1.0 as interchangeable. Never put a key or value from a proof in a log.
    """
    expected = {}
    for key, entry in receipt["inputs"].items():
        if losses_only:
            row = entry["modes"]["static"]
            if row["outcome"] == "success":
                expected[key] = _proof(row, losses_only=True)
        else:
            successes = {
                mode: _proof(row, losses_only=False)
                for mode, row in entry["modes"].items()
                if row["outcome"] == "success"
            }
            if successes:
                expected[key] = successes
    if json.dumps(supplied, sort_keys=True) == json.dumps(expected, sort_keys=True):
        return []
    return [
        "the loss receipt differs from the proof"
        if losses_only
        else "the per-mode receipt differs from the proof"
    ]


def compare_losses(receipt: dict, losses: dict) -> list[str]:
    return _compare_proof(receipt, losses, losses_only=True)


def compare_receipts(receipt: dict, receipts: dict) -> list[str]:
    return _compare_proof(receipt, receipts, losses_only=False)


def _read_evidence(path: Path) -> dict:
    """Reject duplicate keys at every level before a decoder can replace a row."""

    def unique(pairs):
        obj = dict(pairs)
        if len(pairs) != len(obj):
            raise ValueError
        return obj

    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError
    return data


def check_proof(path: Path, receipt: dict, compare) -> list[str]:
    try:
        proof = _read_evidence(path)
    except (OSError, ValueError, RecursionError):
        return ["unreadable or ambiguous proof"]
    return compare(receipt, proof)


def as_reference(matrix: dict) -> dict:
    """Convert the pinned matrix without losing the classification of each input."""
    result = as_matrix({key: entry["modes"] for key, entry in matrix["items"].items()})
    for key, entry in result["inputs"].items():
        entry["group"] = matrix["items"][key]["group"]
    return result


def _valid_outcome(row, previous: bool) -> bool:
    if previous:
        if not isinstance(row, dict):
            return False
        if row.get("outcome") == "refused":
            return "output" not in row and isinstance(row.get("class"), str) and bool(row["class"])
        if row.get("outcome") != "success":
            return False
        output = row.get("output")
    else:
        if not isinstance(row, list) or len(row) != 2:
            return False
        detail, output = row
        if detail != "success":
            return isinstance(detail, str) and bool(detail) and output is None
    return isinstance(output, str) and re.fullmatch("[0-9a-f]{64}", output) is not None


def _read_comparison(path: Path, channel: str, classified: dict) -> dict:
    """Require the same population and four complete outcomes even for history."""
    data = _read_evidence(path)
    entries = (
        data if channel == "matrix" else data.get("inputs" if channel == "previous" else "items")
    )
    if not isinstance(entries, dict) or entries.keys() != classified.keys():
        raise ValueError
    for key, entry in entries.items():
        if channel == "matrix":
            rows = entry
        else:
            if not isinstance(entry, dict) or entry.get("group") != classified[key]:
                raise ValueError
            rows = entry.get("modes")
        if not isinstance(rows, dict) or rows.keys() != set(MODES):
            raise ValueError
        if not all(_valid_outcome(row, channel == "previous") for row in rows.values()):
            raise ValueError
    return data


def compare_outcomes(current: dict, reference: dict) -> dict:
    """The transition of every input and mode against a reference.

    `same` keeps the outcome and the output hash; `new success` and `lost
    success` are the coverage that moved — new static coverage is legitimate,
    a lost success is a degradation; `changed output` and `changed refusal`
    are shifts of the same outcome. None of these decides correctness, but a
    lost success or a changed output is a regression and withholds a full
    acceptance.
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


def regressions_of(comparison: dict) -> int:
    """The transitions a full acceptance cannot stand behind."""
    return comparison["transitions"].get("lost success", 0) + comparison["transitions"].get(
        "changed output", 0
    )


def git_state() -> tuple[str, bool]:
    """The checked-out head, and whether the working tree is clean."""
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()
    dirty = bool(
        subprocess.run(
            ["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    )
    return head, dirty


def git_dir() -> Path:
    found = subprocess.run(
        ["git", "rev-parse", "--git-dir"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return Path(found.stdout.strip())


def _complete_regions(counts: dict, pages: int, pixels: int) -> bool:
    """A missing measurement must not turn into zero in the coverage totals."""
    regions = ("saved", "drawn", "blank", "outside")
    metrics = (*regions, "pages", "pixels", "changed", "shared changed", "max channel")
    if any(type(counts.get(k)) is not int or counts[k] < 0 for k in metrics):
        return False
    for name in ("saved", "drawn"):
        local = counts.get(f"{name} max channel")
        if (
            type(local) is not int
            or not 0 <= local <= counts["max channel"]
            or bool(local) != bool(counts[name])
        ):
            return False
    if not (counts["blank"] or counts["outside"]) and counts["max channel"] != max(
        counts["saved max channel"], counts["drawn max channel"]
    ):
        return False
    return (
        counts["pages"] == pages
        and counts["pixels"] == pixels > 0
        and counts["changed"] <= counts["pixels"]
        and counts["max channel"] <= 255
        and bool(counts["max channel"]) == bool(counts["changed"])
        # Shared changes already fail the comparison. Only disjoint
        # changes may be summed without counting a pixel twice.
        and counts["shared changed"] == 0
        and sum(counts[k] for k in regions) == counts["changed"]
    )


def _missing_views(
    visual: dict, sizes: Sequence[tuple[float, float]], scales: Sequence[float]
) -> list[str]:
    missing = []
    for scale in scales:
        pixels = _area(sizes, scale)
        for view in ("scales", "print scales"):
            counts = visual.get(view, {}).get(str(scale), {})
            if not _complete_regions(counts, len(sizes), pixels):
                missing.append(f"{view} {scale}")
    return missing


def artwork_excesses(row: dict) -> list[str]:
    """Name only the artwork regions whose own measured peak exceeds the limit."""
    return [
        name
        for region, name in (("saved", "saved artwork"), ("drawn", "generated outline"))
        if row[f"{region} max channel"] > ARTWORK_LIMIT
    ]


def _static_artwork_failures(visual: dict, scales: Sequence[float]) -> list[str]:
    """Apply the static budget to a complete pair, whoever rendered it first."""
    return [
        f"{label} scale {scale}: {name} differs by more than one channel level"
        for view, label in VIEWS
        for scale in scales
        for name in artwork_excesses(visual[view][str(scale)])
    ]


def verify_visuals(
    data: bytes, key: str, records: dict, receipt: dict, scales: Sequence[float]
) -> None:
    """Verify one input's mode results, sharing only complete control comparisons."""
    failures = receipt["failures"]
    for mode, record in records.items():
        if record["outcome"] != "success":
            continue
        sizes = record.get("_sizes", ())
        if not sizes or len(sizes) != record.get("pages"):
            failures.append(f"{mode} {key}: incomplete page geometry")
            continue
        try:
            original_control = inert_control(data, record)
            copy_control = inert_control(record["_data"], {"actions": []})
        except VerificationError as error:
            receipt["gaps"].append(f"{mode} {key}: no verified control: {error}")
            continue
        except pdfacts.PdfactsError as error:
            receipt["gaps"].append(
                f"{mode} {key}: no verified control: the library raised {type(error).__name__}"
            )
            continue
        except Exception as error:  # noqa: BLE001 - recorded by type
            receipt["gaps"].append(
                f"{mode} {key}: no verified control: unexpected {type(error).__name__}"
            )
            continue
        # Both sides are compared against the files they were built from,
        # before any rendering or reuse of a computed visual: the
        # inerting moved nothing a rendering can see, and every page and
        # annotation was visited. A control that fails this is a fault
        # of the inerting, not a gap.
        try:
            record["integrity"] = {
                "original": rendering_untouched(data, original_control, record),
                "copy": rendering_untouched(record["_data"], copy_control),
            }
            screen = set()
            print_control = None
            if mode == "static":
                drawn = {(i, j) for i, j, _, _ in record["generated"]}
                blanks = verify_overlay(original_control, drawn)
                screen = {(i, j) for i, j, _, _ in record["loss"]["screen_only_widgets"]}
                if screen:
                    print_control = _print_control(original_control, screen, blanks, drawn)
                if len(blanks) != record.get("loss", {}).get("blank_widgets"):
                    raise VerificationError("inconsistent omission count")
                if blanks:
                    report = compare_omissions(
                        original_control,
                        blanks,
                        scales,
                        screen=screen,
                        print_control=print_control,
                        generated=drawn,
                    )
                    receipt["omissions"][key] = report
                    _check_omissions(report, blanks, scales, sizes)
        except VerificationError as error:
            failures.append(f"{mode} {key}: control verification failed: {error}")
            continue
        except pdfacts.PdfactsError as error:
            failures.append(
                f"{mode} {key}: the library raised {type(error).__name__}"
                " while checking the control"
            )
            continue
        except Exception as error:  # noqa: BLE001 - recorded by type
            failures.append(
                f"{mode} {key}: unexpected {type(error).__name__} while checking the control"
            )
            continue
        if mode == "static":
            # The anchor: flattening the original-side control gives the
            # copy-side control's graph — both sides carry the same
            # inerting, so the navigation each retains is stripped alike
            # before the comparison.
            try:
                copied = (
                    pdfacts.EditSession(original_control)
                    .add(pdfacts.FlattenForms(mode="static"))
                    .apply()
                )
                how = same_copy(copied.data, copy_control)
            except pdfacts.PdfactsError as error:
                failures.append(
                    f"{mode} {key}: the library raised {type(error).__name__}"
                    " while copying the control"
                )
                continue
            if how is None:
                failures.append(f"{mode} {key}: the control does not copy to the same bytes")
                continue
            record["control copy"] = how
        if sha(record["_data"]) != record["output"]:
            failures.append(f"{mode} {key}: public output hash mismatch")
            continue
        marker = f"{sha(original_control)}:{sha(copy_control)}"
        if print_control is not None:
            marker += f":print:{sha(print_control)}"
        cached = receipt["visuals"].get(marker)
        try:
            if cached is not None:
                if missing := _missing_views(cached, sizes, scales):
                    receipt["gaps"].append(f"{mode} {key}: incomplete {', '.join(missing)}")
                    continue
                if record["output"] not in cached["public outputs"]:
                    measurements = _public_view(record["_data"], copy_control, scales)
                    _record_public(cached, record["output"], measurements, scales)
                record["visual"] = marker
                continue
            facts = page_facts(original_control, screen)
            generated = [set() for _ in facts]
            for page, position, _, _ in record["generated"]:
                generated[page].add(position)
            visual = compare_visual(
                original_control,
                copy_control,
                record["_data"],
                facts,
                generated,
                scales,
                print_control=print_control,
            )
        except VerificationError as error:
            if cached is not None:
                failures.append(f"{mode} {key}: {error}")
            else:
                receipt["gaps"].append(f"{mode} {key}: {error}")
            continue
        except pdfacts.PdfactsError as error:
            failures.append(
                f"{mode} {key}: the library raised {type(error).__name__} while comparing"
            )
            continue
        except Exception as error:  # noqa: BLE001 - recorded by type
            failures.append(f"{mode} {key}: unexpected {type(error).__name__} while comparing")
            continue
        failures.extend(f"{mode} {key}: {one}" for one in visual.pop("failures"))
        for one in visual.pop("findings", []):
            receipt.setdefault("findings", []).append(f"{mode} {key}: {one}")
        missing_results = _missing_views(visual, sizes, scales)
        if missing_results:
            receipt["gaps"].append(f"{mode} {key}: incomplete {', '.join(missing_results)}")
            continue
        try:
            _record_public(visual, record["output"], visual["scales"], scales)
        except VerificationError as error:
            failures.append(f"{mode} {key}: {error}")
            continue
        visual["control"] = "constructed" if mode == "static" else "input"
        receipt["visuals"][marker] = visual
        record["visual"] = marker

    # The same control pair may have been measured for an ordinary
    # call. Findings belong to the pair, acceptance to each static copy.
    if (marker := records["static"].get("visual")) is not None:
        visual = receipt["visuals"][marker]
        failures.extend(f"static {key}: {one}" for one in _static_artwork_failures(visual, scales))


def static_totals(records: list[dict]) -> dict:
    """Count verified disclosures without forwarding widget addresses or action data."""
    loss = dict.fromkeys((field.name for field in dataclasses.fields(pdfacts.StaticLoss)), 0)
    actions = dict(scripts=0, focus=0, hide=0, steps=0, reset=0, exclusions=0)
    generated = 0
    for record in records:
        for name in loss:
            value = record["loss"][name]
            count = len(value) if name in _WIDGET_LISTS else value
            if type(count) is not int or count < 0:
                raise VerificationError("invalid static disclosure count")
            loss[name] += count
        generated += len(record["generated"])
        for row in record["actions"]:
            trigger = _widget_trigger(row)
            if trigger[5] == "Hide":
                actions["hide"] += 1
                actions["steps"] += len(trigger[6])
            elif trigger[5] == "ResetForm":
                actions["reset"] += 1
                actions["exclusions"] += trigger[6]
            else:
                actions["scripts"] += 1
                actions["focus"] += int(trigger[4] == "Fo")
    return {"loss": loss, "generated": generated, "actions": actions}


def print_static_totals(originals: int, totals: dict) -> None:
    print(f"Static receipts | {originals} originals | generated {totals['generated']}")
    print("StaticLoss" + "".join(f" | {name} {count}" for name, count in totals["loss"].items()))
    actions = totals["actions"]
    print(
        f"Removed widget actions | widget scripts {actions['scripts']}"
        f" | Hide clicks {actions['hide']} | Hide steps {actions['steps']}"
        f" | ResetForm clicks {actions['reset']} | exclusions {actions['exclusions']}"
    )


def _coverage(receipt: dict) -> None:
    """Summarize accepted originals once each, regardless of control reuse."""
    stats = receipt["stats"]
    eligible = stats["eligible"]
    if not receipt["full acceptance"]:
        print("Diagnostic counts only. Coverage was not accepted.")
        return
    if not eligible:
        print("No eligible inputs.")
        return
    print(
        "Accepted coverage | "
        + " | ".join(
            f"{mode} {stats[mode]}/{eligible} ({stats[mode] / eligible:.1%})"
            for mode in (*MODES, "union")
        )
    )
    print(f"Eligible inputs refused in every mode | {eligible - stats['union']}")
    static = [
        record
        for entry in receipt["inputs"].values()
        if (record := entry["modes"]["static"])["outcome"] == "success"
    ]
    if not static:
        return
    print_static_totals(len(static), static_totals(static))
    print_regions(region_totals(static, receipt["visuals"], receipt["options"]["scales"]))


def region_totals(static: list[dict], visuals: dict, scales: Sequence[float]) -> list[dict]:
    """Summarize measured regions using only the reported counts and peak."""
    rows = []
    for view, label in VIEWS:
        for scale in scales:
            total = Counter()
            peak = 0
            for record in static:
                counts = visuals[record["visual"]][view][str(scale)]
                total.update(counts)
                peak = max(peak, counts["max channel"])
            rows.append(
                {
                    "view": label,
                    "scale": scale,
                    "pages": total["pages"],
                    "pixels": total["pixels"],
                    "saved": total["saved"],
                    "drawn": total["drawn"],
                    "blank": total["blank"],
                    "shared": total["shared changed"],
                    "outside": total["outside"],
                    "peak": peak,
                }
            )
    return rows


def print_regions(rows: list[dict]) -> None:
    for row in rows:
        print(
            "static {view} {scale:g}x | {pages} pages | {pixels} pixels"
            " | saved {saved} | drawn {drawn} | blank {blank}"
            " | shared {shared} | outside {outside} | peak {peak}".format_map(row)
        )


def aggregate(receipt: dict) -> None:
    """What is printed: counts and classes only, never a name or a text."""
    environment = receipt["environment"]
    print(
        f"static-acceptance on {environment['commit']} (head {environment['head']}),"
        f" {environment['platform']}"
    )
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
        print(
            f"{mode} | {stats[mode]} eligible successes | refusals {dict(sorted(refusals.items()))}"
        )
    _coverage(receipt)
    discarded = sum(
        entry["modes"]["static"].get("loss", {}).get("discarded_link_actions", 0)
        for entry in receipt["inputs"].values()
        if entry["modes"]["static"]["outcome"] == "success"
    )
    print(f"static discarded link click actions | {discarded}")
    print(
        "default and strict: identical on every input"
        if receipt["default strict identical"]
        else "default and strict: NOT IDENTICAL"
    )
    verified = sum(
        1
        for entry in receipt["inputs"].values()
        for record in entry["modes"].values()
        if record.get("visual")
    )
    skipped = sum(
        1
        for entry in receipt["inputs"].values()
        for record in entry["modes"].values()
        if record["outcome"] == "success" and not record.get("visual")
    )
    print(f"visuals: {verified} successes compared, {skipped} skipped (not passes)")
    outputs = sum(len(v["public outputs"]) for v in receipt["visuals"].values())
    print(
        f"public display: {outputs} outputs checked across {len(receipt['visuals'])} control pairs"
    )
    for marker, visual in receipt["visuals"].items():
        for view in ("scales", "print scales"):
            print(
                f"visual {marker[:16]} ({visual['control']}, {view}): "
                + "; ".join(
                    f"scale {scale}: {counts['changed']} changed of {counts['pixels']},"
                    f" max channel {counts['max channel']}, saved {counts['saved']},"
                    f" drawn {counts['drawn']}, blank {counts['blank']},"
                    f" outside {counts['outside']}"
                    + (f", public {counts['public difference']}" if view == "scales" else "")
                    for scale, counts in visual.get(view, {}).items()
                )
            )
    if receipt["gaps"]:
        print(f"gaps: {len(receipt['gaps'])} recorded in the receipt")
    for finding in receipt.get("findings", []):
        print(f"REVIEW {finding}")
    if "comparison" in receipt:
        print("baseline:", json.dumps(receipt["comparison"]["transitions"], sort_keys=True))
    if "regression" in receipt:
        print("previous run:", json.dumps(receipt["regression"]["transitions"], sort_keys=True))
    if "matrix" in receipt:
        print("proof matrix:", json.dumps(receipt["matrix"]["transitions"], sort_keys=True))
    if "proof losses" in receipt:
        print("proof losses:", "agree" if not receipt["proof losses"] else "DIFFER")
    if "proof receipts" in receipt:
        print("proof receipts:", "agree" if not receipt["proof receipts"] else "DIFFER")
    for problem in receipt["problems"]:
        print(f"PROBLEM {problem}")
    for failure in receipt["failures"]:
        print(f"FAILED {failure}")
    print(
        f"full acceptance: {'yes' if receipt['full acceptance'] else 'NO'}"
        f"; {receipt['seconds']} s; receipt {receipt['path']}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The form snapshot acceptance gate.")
    parser.add_argument("--commit", type=commit_argument, metavar="SHA")
    parser.add_argument("--corpus", type=Path, required=True, help="the local corpus directory")
    parser.add_argument("--out", type=Path, help="the receipt to write")
    parser.add_argument("--baseline", type=Path, help="the pinned matrix, keyed by input SHA-256")
    parser.add_argument("--previous", type=Path, help="a previous receipt of this gate")
    parser.add_argument("--matrix", type=Path, help="a proof matrix keyed by input SHA-256")
    parser.add_argument("--losses", type=Path, help="a proof's static loss receipts")
    parser.add_argument("--receipts", type=Path, help="a proof's per-mode output receipts")
    parser.add_argument("--scales", type=str, default=",".join(str(one) for one in SCALES))
    arguments = parser.parse_args(argv)
    if arguments.commit is None:
        parser.error("a run needs --commit")
    scales = []
    for text in arguments.scales.split(","):
        try:
            value = float(text)
        except ValueError:
            parser.error("expected a comma-separated list of scales")
        if not math.isfinite(value) or value <= 0 or value in scales:
            parser.error("scales must be distinct, positive and finite")
        scales.append(value)

    head, dirty = git_state()
    if dirty:
        print(
            "refused: the working tree has uncommitted changes;"
            " the receipt cannot name what it ran",
            file=sys.stderr,
        )
        return 2
    if head != arguments.commit:
        print(
            f"refused: --commit {arguments.commit} is not the checked-out head {head}",
            file=sys.stderr,
        )
        return 2

    started = time.perf_counter()
    inputs = load_inputs(arguments.corpus)
    problems: list[str] = []
    failures: list[str] = []
    receipt: dict = {
        "gate": "static-acceptance",
        "environment": {
            "commit": arguments.commit,
            "head": head,
            "tree": "clean",
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "engine_info": dataclasses.asdict(pdfacts.engine_info()),
            "machine": platform.machine(),
            "platform": platform.platform(),
            "python": platform.python_version(),
        },
        "options": {"scales": scales},
        "inputs": {},
        "visuals": {},
        "omissions": {},
        "gaps": [],
        "failures": failures,
        "findings": [],
        "problems": [],
        "complete": False,
    }

    missing = [str(scale) for scale in SCALES if scale not in scales]
    if missing:
        receipt["gaps"].append("missing required scales " + ", ".join(missing))

    # The fixed matrix: every input, classified by the library, against the
    # pinned baseline where one is given. Refused before anything runs.
    classified = {}
    for key, data in inputs.items():
        group = classify(data)
        if group == "unclassified":
            problems.append("an input has fields but no widgets and cannot be classified")
        classified[key] = group
    groups = Counter(classified.values())
    if {group: groups.get(group, 0) for group in GROUPS} != PINNED:
        problems.append("the group sizes are not the pinned ones")
    comparisons = {}
    for channel in ("baseline", "previous", "matrix"):
        path = getattr(arguments, channel)
        if path is not None:
            try:
                comparisons[channel] = _read_comparison(path, channel, classified)
            except (OSError, ValueError, RecursionError):
                problems.append(f"invalid or incomplete {channel} evidence")
    if problems:
        receipt["problems"] = problems
        receipt["seconds"] = round(time.perf_counter() - started, 1)
        out = arguments.out or git_dir() / "proof" / f"static-acceptance-{head[:8]}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(receipt, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        receipt["path"] = str(out)
        print(f"refused: {'; '.join(problems)}; receipt {out}")
        return 2

    # The four calls over every input, each result verified where it is a
    # success; the union of the inputs that complete in at least one mode.
    successes = Counter()
    union: set[str] = set()
    for key, data in inputs.items():
        entry: dict = {"group": classified[key], "modes": {}}
        for mode in MODES:
            record = run_mode(data, mode)
            if record["outcome"] == "success":
                if classified[key] == "eligible":
                    successes[mode] += 1
                    union.add(key)
                else:
                    failures.append(f"{mode} {key}: success outside the eligible group")
                failures.extend(f"{mode} {key}: {one}" for one in record["verifications"])
            elif record["outcome"] == "unexpected":
                failures.append(f"{mode} {key}: unexpected {record['class']}")
            entry["modes"][mode] = record
        if sha(data) != key:
            failures.append(f"{key}: the input bytes changed while they were read")
        if classified[key] == "eligible":
            try:
                entry["structure"] = widget_inventory(data)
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
        **{mode: successes[mode] for mode in MODES},
        "union": len(union),
    }

    # The rendering comparison, once per pair of controls, reused where the
    # same pair repeats. Both sides are inert controls verified
    # independently; a control that cannot be verified is a gap, and a gap
    # withholds a full acceptance.
    for key, entry in receipt["inputs"].items():
        if entry["group"] != "eligible":
            continue
        verify_visuals(inputs[key], key, entry["modes"], receipt, scales)

    baseline = comparisons.get("baseline")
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
    if "previous" in comparisons:
        receipt["regression"] = compare_outcomes(receipt, comparisons["previous"])
    if "matrix" in comparisons:
        matrix = comparisons["matrix"]
        receipt["matrix"] = compare_outcomes(receipt, as_matrix(matrix))
        # Historical comparisons group refusals by class. A same-run proof
        # must also agree on particulars such as page and annotation slot.
        for key, entry in receipt["inputs"].items():
            for mode, record in entry["modes"].items():
                if matrix[key][mode] != [record.get("detail", "success"), record.get("output")]:
                    problems.append(f"{mode} {key}: proof matrix differs")
    if arguments.losses is not None:
        receipt["proof losses"] = check_proof(arguments.losses, receipt, compare_losses)
        problems.extend(receipt["proof losses"])
    if arguments.receipts is not None:
        receipt["proof receipts"] = check_proof(arguments.receipts, receipt, compare_receipts)
        problems.extend(receipt["proof receipts"])

    receipt["problems"] = problems
    regressions = 0
    for name in ("comparison", "regression"):
        if name in receipt:
            regressions += regressions_of(receipt[name])
    receipt["complete"] = not failures and not problems
    receipt["full acceptance"] = (
        receipt["complete"] and not receipt["gaps"] and regressions == 0 and identical
    )
    receipt["seconds"] = round(time.perf_counter() - started, 1)
    for entry in receipt["inputs"].values():
        for record in entry["modes"].values():
            record.pop("_data", None)
            record.pop("_sizes", None)

    out = arguments.out or git_dir() / "proof" / f"static-acceptance-{head[:8]}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(receipt, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    receipt["path"] = str(out)
    aggregate(receipt)
    return 2 if problems else (0 if receipt["full acceptance"] else 1)


if __name__ == "__main__":
    raise SystemExit(main())
