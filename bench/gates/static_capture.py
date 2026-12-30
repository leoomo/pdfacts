"""Collect independent evidence for static_acceptance.py without rendering.

Read public results directly. The second pass reconstructs the records with
its own checks. Neither pass uses the other to decide which inputs to run.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

import pikepdf
import static_acceptance as gate

import pdfacts


def _check_copy(original: bytes, result) -> None:
    with pdfacts.open(original) as before, pdfacts.open(result.data) as after:
        if (
            result.warnings
            or before.page_count != after.page_count
            or after.page_count != result.page_count
            or pdfacts.fields(after)
        ):
            raise gate.VerificationError("unexpected copy inventory")
        for index in range(after.page_count):
            if (
                before.pages[index].geometry != after.pages[index].geometry
                or pdfacts.widgets(after, index)
                or len(pdfacts.annotations(before, index)) != len(pdfacts.annotations(after, index))
            ):
                raise gate.VerificationError("changed page geometry or annotation inventory")
    with pikepdf.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        if (
            "/AcroForm" in copy.Root
            or len(copy.pages) != result.page_count
            or any(
                item.get("/Subtype") == pikepdf.Name.Widget
                for page in copy.pages
                for item in page.obj.get("/Annots", ())
            )
            or copy.get_warnings()
        ):
            raise gate.VerificationError("copy failed independent reopen")


def _apply(data: bytes, mode: str):
    operation = pdfacts.FlattenForms() if mode == "default" else pdfacts.FlattenForms(mode=mode)
    return pdfacts.EditSession(data).add(operation).apply()


def collect(inputs: dict[str, bytes]) -> dict[str, dict]:
    matrix = {}
    losses = {}
    receipts = {}
    for key, data in inputs.items():
        row = matrix[key] = {}
        for mode in gate.MODES:
            try:
                result = _apply(data, mode)
            except pdfacts.FlattenFailedError as error:
                row[mode] = [error.detail, None]
                continue
            except pdfacts.PasswordRequiredError:
                row[mode] = ["the input is encrypted", None]
                continue
            if mode == "static":
                if result.static_loss is None or result != _apply(data, mode):
                    raise gate.VerificationError("missing or inconsistent static result")
            elif result.static_loss is not None or result.removed_actions:
                raise gate.VerificationError("unexpected static losses")
            _check_copy(data, result)
            digest = gate.sha(result.data)
            row[mode] = ["success", digest]
            evidence = {
                "loss": asdict(result.static_loss) if result.static_loss is not None else None,
                "removed": [asdict(item) for item in result.removed_actions],
            }
            if mode == "static":
                losses[key] = evidence
            receipts.setdefault(key, {})[mode] = {
                **evidence,
                "output": digest,
                "pages": result.page_count,
                "generated": [asdict(item) for item in result.generated_appearances],
            }
        if gate.sha(data) != key or row["default"] != row["strict"]:
            raise gate.VerificationError("input changed or default and strict disagree")
    return {"matrix": matrix, "losses": losses, "receipts": receipts}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", type=gate.commit_argument, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="a new evidence directory")
    args = parser.parse_args(argv)
    expected = (args.commit, False)
    if gate.git_state() != expected or args.out.exists():
        print("Need a clean matching checkout and a new output directory.", file=sys.stderr)
        return 2
    if not Path(pdfacts.__file__).resolve().is_relative_to(gate.ROOT / "src"):
        print("Capture needs the library from this checkout.", file=sys.stderr)
        return 2
    try:
        inputs = gate.load_inputs(args.corpus)
    except (OSError, SystemExit):
        print("The manifest or corpus could not be verified.", file=sys.stderr)
        return 2
    try:
        if Counter(map(gate.corpus_group, inputs.values())) != Counter(gate.PINNED):
            raise gate.VerificationError("unexpected input groups")
        evidence = collect(inputs)
        if gate.git_state() != expected:
            raise gate.VerificationError("checkout changed during capture")
        args.out.mkdir(parents=True, mode=0o700)
        for name, rows in evidence.items():
            with (args.out / f"{name}.json").open("x", encoding="utf-8") as handle:
                json.dump(rows, handle, sort_keys=True, indent=2)
                handle.write("\n")
    except Exception as error:  # noqa: BLE001 - never include private paths or values
        print(f"Capture failed ({type(error).__name__}).", file=sys.stderr)
        return 2
    copies = sum(map(len, evidence["receipts"].values()))
    print(f"Captured {args.commit} | {len(inputs)} inputs | {copies} copies | no visual checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
