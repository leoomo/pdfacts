"""Check a saved static copy or create a verified copy of a trusted original.

    uv run --locked python bench/gates/static_review.py [--create] ORIGINAL COPY

This command does not read a manifest or write a receipt. It cannot certify
corpus coverage, the absence of private data or a printer's colour separations.
"""

from __future__ import annotations

import argparse
import os
import re
import tempfile
from collections.abc import Sequence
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
        case "unverified static navigation":
            return "Check the document navigation, including links, bookmarks and indexes."
        case "unsupported static field events":
            return "An interactive field event is unsupported. Request a print-ready export."
        case "more than 4096 xref entries in static copy" | "excessive static object graph":
            return "The form exceeds a resource limit. Request a simpler export."
    if re.fullmatch(r"unclaimed structure parent entry at parent key [0-9]+", reason):
        return "Check the reading order. A structure entry has no verified owner."
    return None


def review(data: bytes, saved: bytes | None = None, *, create: Path | None = None) -> int:
    if (saved is None) == (create is None):
        raise ValueError("supply either a saved copy or a new destination")
    group = gate.classify(data)
    if group != "eligible":
        print(f"cannot review original ({group})")
        return 2
    record = gate.run_mode(data, "static")
    if record["outcome"] != "success":
        print("static writer refused the original or could not make a copy")
        if record["outcome"] == "refused" and (hint := _refusal_hint(record["class"])):
            print(hint)
        return 2
    if record["verifications"]:
        print("copy verification failed before rendering")
        return 1
    # Never parse the supplied copy. Only a byte match permits using the
    # controls derived from the verified writer result.
    output = record["_data"]
    if create is not None and len(output) > MAX_BYTES:
        print("static output exceeds the review size limit")
        return 2
    if saved is not None and saved != output:
        print("saved file does not match the current static output")
        return 1
    if any(gate._area([size], max(gate.SCALES)) > MAX_PAGE_PIXELS for size in record["_sizes"]):
        print("page exceeds the review pixel limit")
        return 2
    receipt = {"visuals": {}, "omissions": {}, "failures": [], "gaps": []}
    gate.verify_visuals(data, "local", {"static": record}, receipt, gate.SCALES)
    if receipt["gaps"] or "visual" not in record:
        print("incomplete control or visual evidence")
        return 1
    gate.print_regions([record], receipt["visuals"], gate.SCALES)
    if receipt["failures"] or receipt.get("findings"):
        print("visual comparison failed")
        return 1
    gate.print_static_totals([record])
    loss = record["loss"]
    if any(row[4] == "Fo" for row in record["actions"]):
        print("A focus script was removed. Check the saved view before sharing.")
    if loss["retained_embedded_files"]:
        print("Recipients can access attachments. Check them separately before sharing.")
    if loss["logical_artifacts"]:
        print("Readers may skip text marked as an artifact despite its reading position.")
    if loss["retained_strikeouts"]:
        print("Review hidden annotation text and author details before sharing.")
    if loss["cmyk_hairlines"]:
        print("Check CMYK hairline widths and colour separations on the intended print path.")
    if loss["overprint_widgets"]:
        print("Proof checkbox colour separations on the intended print path.")
    if loss["screen_only_widgets"]:
        print("Check that the printer respects screen-only layers.")
    if create is not None:
        try:
            _publish(create, output)
        except OSError:
            print("cannot publish a new static copy")
            return 2
        print("created verified static copy")
    else:
        print("verified static copy")
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Argparse can include private filenames in the error message.
        super().error("expected [--create] ORIGINAL COPY")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--create", action="store_true", help="write a new file only after review")
    parser.add_argument("original", type=Path)
    parser.add_argument("copy", type=Path)
    args = parser.parse_args(argv)
    if args.create and os.path.lexists(args.copy):
        print("destination already exists")
        return 2
    try:
        original = _read(args.original)
        copy = None if args.create else _read(args.copy)
    except OSError:
        inputs = "original" if args.create else "both regular files"
        print(f"cannot read {inputs} within the review size limit")
        return 2
    try:
        return review(original, copy, create=args.copy if args.create else None)
    except Exception:  # noqa: BLE001 - never print an engine message containing document data
        print("unable to finish static review")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
