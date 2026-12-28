"""Read-only local check of one trusted original and its saved static copy.

    uv run --locked python bench/gates/static_review.py ORIGINAL COPY

This command does not read a manifest or write a receipt. It cannot certify
corpus coverage, the absence of private data or a printer's colour separations.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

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


def review(data: bytes, saved: bytes) -> int:
    group = gate.classify(data)
    if group != "eligible":
        print(f"cannot review original ({group})")
        return 2
    record = gate.run_mode(data, "static")
    if record["outcome"] != "success":
        print("static writer refused the original or could not make a copy")
        return 2
    if record["verifications"]:
        print("copy verification failed before rendering")
        return 1
    # Never parse the supplied copy. Only a byte match permits using the
    # controls derived from the verified writer result.
    if saved != record["_data"]:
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
    if loss["retained_strikeouts"]:
        print("Review hidden annotation text and author details before sharing.")
    if loss["overprint_widgets"]:
        print("Proof checkbox colour separations on the intended print path.")
    if loss["screen_only_widgets"]:
        print("Check that the printer respects screen-only layers.")
    print("verified static copy")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("copy", type=Path)
    args = parser.parse_args(argv)
    try:
        original, copy = _read(args.original), _read(args.copy)
    except OSError:
        print("cannot read both regular files within the review size limit")
        return 2
    try:
        return review(original, copy)
    except Exception:  # noqa: BLE001 - never print an engine message containing document data
        print("unable to finish static review")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
