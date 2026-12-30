"""Check a saved static copy or create a verified copy of a trusted original.

    uv run --locked python bench/gates/static_review.py [--create] [--json] ORIGINAL COPY

This command does not read a manifest or write a receipt file. It cannot certify
corpus coverage, the absence of private data or a printer's colour separations.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import NoReturn

import static_acceptance as gate

# Keep large local files and oversized rendering surfaces out of this tool.
MAX_BYTES = 64 * 1024 * 1024
MAX_PAGE_PIXELS = 16_000_000


def _read(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise OSError
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise OSError
    return data


def _publish(destination: Path, data: bytes) -> None:
    # Stage in the trusted destination directory. A hard link publishes the
    # complete file without replacing even a dangling link or a racing writer.
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete_on_close=False) as staged:
        staged.write(data)
        staged.flush()
        os.fsync(staged.fileno())
        staged.seek(0)
        if staged.read(len(data) + 1) != data:
            raise OSError
        staged.close()
        os.link(staged.name, destination)


def _refusal_hint(reason: str) -> str | None:
    """Explain the first obstacle without printing any part of the engine message."""
    match reason:
        case "unsupported signature field":
            return "The form has a signature field. Keep the original for verification."
        case "a full rewrite cannot preserve a signature":
            return "A rewrite could affect a signature. Keep the original for verification."
        case "locked widget" | "content-locked widget":
            return "The form has a locked widget. Ask the author for a print-ready export."
        case "hidden widget":
            return "The form has a hidden widget. Ask the author to check visibility."
        case "unsupported pushbutton field":
            return "A pushbutton cannot be flattened. Ask the author for a print-ready export."
        case "unverifiable field tree or value":
            return "The field tree or value could not be verified. Check the source form."
        case "no verified normal appearance" | "unverifiable selected normal appearance":
            return "Check the saved appearance of the affected control in the source form."
        case "overlapping annotations have ambiguous layering":
            return "Overlapping items have uncertain stacking order. Check the page layout."
        case "unverified detached page mark" | "unverified closed parent record":
            return "Check the reading order. A structure entry could not be verified."
        case "unverified static navigation":
            return "Check the document navigation, including links, bookmarks and indexes."
        case "unsupported static field events":
            return "An interactive field event is unsupported. Request a print-ready export."
        case "more than 4096 xref entries in static copy" | "excessive static object graph":
            return "The form exceeds a resource limit. Request a simpler export."
    if re.fullmatch(r"unclaimed structure parent entry at parent key [0-9]+", reason):
        return "Check the reading order. A structure entry has no verified owner."
    return None


def _visual_hint(visual: dict) -> str | None:
    """Summarize complete measurements without quoting failures or inferring causes."""
    hints = []
    for view, label in gate.VIEWS:
        affected: dict[str, list[str]] = {}
        for scale in gate.SCALES:
            row = visual[view][str(scale)]
            regions = gate.artwork_excesses(row)
            if row["outside"]:
                regions.append("outside widgets")
            if row["blank"]:
                regions.append("blank widgets")
            for region in regions:
                affected.setdefault(region, []).append(f"{scale:g}x")
        for region, scales in affected.items():
            hints.append(f"Check {region} ({label} {', '.join(scales)}).")
    return " ".join(hints) or None


def _warnings(totals: dict) -> Iterator[str]:
    loss = totals["loss"]
    actions = totals["actions"]
    if actions["scripts"] or loss["field_actions"] or loss["discarded_document_scripts"]:
        focus = "A focus script was removed. " if actions["focus"] else ""
        yield focus + "Scripts did not run. Check the saved view against the intended values."
    if loss["unlinked_widgets"]:
        yield (
            "The original has widgets outside the reading order. "
            "Check the copy with the intended assistive reader."
        )
    if loss["retained_embedded_files"]:
        yield "Recipients can access attachments. Check them separately before sharing."
    if loss["discarded_parent_entries"]:
        yield "Independent reading index records were removed. Keep the original for this metadata."
    if loss["discarded_unlisted_links"]:
        yield "Unlisted links, their annotation contents and web actions were removed."
    if loss["discarded_link_actions"]:
        yield (
            "A scheme-less link lost its click action. The link stays but no longer opens"
            " a target. Page or annotation text in the copy may still contain the address."
        )
    if loss["logical_artifacts"]:
        yield "Readers may skip text marked as an artifact despite its reading position."
    if loss["detached_layout_paragraphs"]:
        yield "Readers may skip paragraphs outside the reading order. Check before sharing."
    if loss["retained_strikeouts"]:
        yield "Review hidden annotation text and author details before sharing."
    if loss["cmyk_hairlines"]:
        yield "Check CMYK hairline widths and colour separations on the intended print path."
    if loss["overprint_widgets"]:
        yield "Proof checkbox colour separations on the intended print path."
    if loss["screen_only_widgets"]:
        yield "Check that the printer respects screen-only layers."


def _failure(as_json: bool, status: int, reason: str, message: str, hint: str | None = None) -> int:
    if as_json:
        result = {"version": 1, "status": status, "reason": reason}
        if hint:
            result["hint"] = hint
        print(json.dumps(result))
    else:
        print(message)
        if hint:
            print(hint)
    return status


def review(
    data: bytes, saved: bytes | None = None, *, create: Path | None = None, as_json: bool = False
) -> int:
    if (saved is None) == (create is None):
        raise ValueError("supply either a saved copy or a new destination")
    group = gate.classify(data)
    if group in ("encrypted", "no-fields", "unknown-encryption", "unknown-fields"):
        return _failure(as_json, 2, group, f"cannot review original ({group})")
    if group != "eligible":
        raise gate.VerificationError("unknown input classification")
    record = gate.run_mode(data, "static")
    if record["outcome"] != "success":
        refused = record["outcome"] == "refused"
        return _failure(
            as_json,
            2,
            "writer_refused" if refused else "writer_failed",
            "static writer refused the original or could not make a copy",
            _refusal_hint(record["class"]) if refused else None,
        )
    if record["verifications"]:
        return _failure(
            as_json, 1, "verification_failed", "copy verification failed before rendering"
        )
    # Never parse the supplied copy. Only a byte match permits using the
    # controls derived from the verified writer result.
    output = record["_data"]
    if create is not None and len(output) > MAX_BYTES:
        return _failure(as_json, 2, "output_limit", "static output exceeds the review size limit")
    if saved is not None and saved != output:
        return _failure(
            as_json, 1, "copy_mismatch", "saved file does not match the current static output"
        )
    if any(gate._area([size], max(gate.SCALES)) > MAX_PAGE_PIXELS for size in record["_sizes"]):
        return _failure(as_json, 2, "page_limit", "page exceeds the review pixel limit")
    receipt = {"visuals": {}, "omissions": {}, "failures": [], "gaps": []}
    gate.verify_visuals(data, "local", {"static": record}, receipt, gate.SCALES)
    if receipt["gaps"] or "visual" not in record:
        return _failure(as_json, 1, "incomplete_evidence", "incomplete control or visual evidence")
    regions = gate.region_totals([record], receipt["visuals"], gate.SCALES)
    if not as_json:
        gate.print_regions(regions)
    if receipt["failures"] or receipt.get("findings"):
        return _failure(
            as_json,
            1,
            "visual_failure",
            "visual comparison failed",
            _visual_hint(receipt["visuals"][record["visual"]]),
        )
    totals = gate.static_totals([record])
    warnings = list(_warnings(totals))
    if as_json:
        # Encode only aggregate values before publication. Emit success only
        # after the final no-overwrite operation has succeeded.
        message = json.dumps(
            {
                "version": 1,
                "status": 0,
                "outcome": "created" if create is not None else "verified",
                **totals,
                "regions": regions,
                "warnings": warnings,
            },
            allow_nan=False,
        )
    else:
        gate.print_static_totals(1, totals)
        for warning in warnings:
            print(warning)
        message = "created verified static copy" if create is not None else "verified static copy"
    if create is not None:
        try:
            _publish(create, output)
        except OSError:
            return _failure(as_json, 2, "publish_failed", "cannot publish a new static copy")
    print(message)
    return 0


class _Parser(argparse.ArgumentParser):
    json_errors = False

    def error(self, message: str) -> NoReturn:
        # Argparse can include private filenames in the error message.
        usage = "expected [--create] [--json] ORIGINAL COPY"
        if self.json_errors:
            self.exit(_failure(True, 2, "usage", usage))
        super().error(usage)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--create", action="store_true", help="write a new file only after review")
    parser.add_argument("--json", action="store_true", help="print one redacted JSON result")
    parser.add_argument("original", type=Path)
    parser.add_argument("copy", type=Path)
    # Parse errors happen before there is a namespace. Respect literal filenames after --.
    tokens = list(sys.argv[1:] if argv is None else argv)
    options = tokens[: tokens.index("--")] if "--" in tokens else tokens
    parser.json_errors = "--json" in options
    args = parser.parse_args(tokens)
    if args.create and os.path.lexists(args.copy):
        return _failure(args.json, 2, "destination_exists", "destination already exists")
    try:
        original = _read(args.original)
        copy = None if args.create else _read(args.copy)
    except OSError:
        inputs = "original" if args.create else "both regular files"
        return _failure(
            args.json, 2, "read_failed", f"cannot read {inputs} within the review size limit"
        )
    try:
        return review(original, copy, create=args.copy if args.create else None, as_json=args.json)
    except Exception:  # noqa: BLE001 - never print an engine message containing document data
        return _failure(args.json, 2, "internal_error", "unable to finish static review")


if __name__ == "__main__":
    raise SystemExit(main())
