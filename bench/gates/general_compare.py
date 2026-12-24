"""Compare receipts of the general gate: what each platform read, and
whether every platform agrees.

Takes two or more receipts written by bench/gates/general.py. The other
gates' receipts and bench/gates/compare.py are left untouched: compare.py
does not know the general gate.

Refused with status 2 (nothing compared): fewer than two paths, a receipt
that cannot be read or is malformed, a receipt of another gate, a partial
receipt, and receipts that name other commits or other engines. Status 1
when a receipt carries any findings ("a receipt with findings does not
pass"), or when the limits or any file differ across receipts. Status 0 only
when every receipt has no findings and every file and the limits are
identical in every receipt.

Compared for each file is everything except times, memory sizes and the
environment: digests, counts, unknown pages with reasons, errors by page,
warnings, page counts and expected errors (two equal expected errors of a
file are equal). `limits` of the run are compared too. Standard library
only.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence

GATE = "general"
# Keys that hold a time or a memory size: never compared.
EXCLUDED_KEYS = frozenset(
    {"seconds", "open_seconds", "wall_seconds", "peak_kib", "peak_rss_kib", "memory_kib"}
)
FUNCTIONS = (
    "geometry",
    "glyphs-v1",
    "words-v1",
    "lines-v1",
    "glyphs-v2",
    "words-v2",
    "lines-v2",
    "glyphs-v3",
    "words-v3",
    "lines-v3",
    "widgets",
    "annotations",
    "paths",
    "images",
    "fields",
    "inspect",
)


def comparable(value):
    """`value` without any key that holds a time or a memory size."""
    if isinstance(value, dict):
        return {k: comparable(v) for k, v in value.items() if k not in EXCLUDED_KEYS}
    if isinstance(value, list):
        return [comparable(v) for v in value]
    return value


def refuse(path: str, reason: str) -> int:
    print(f"{path}: {reason}", file=sys.stderr)
    return 2


def _is_number(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _valid_file_entry(entry: object) -> bool:
    """A complete entry: an expected error, or every function; with the peak
    memory of the child that read it."""
    if not isinstance(entry, dict) or type(entry.get("peak_kib")) is not int:
        return False
    if "error" in entry:
        return (
            set(entry) == {"error", "open_seconds", "peak_kib"}
            and isinstance(entry["error"], str)
            and bool(entry["error"])
        )
    if not {"page_count", "warnings_at_open", "warnings", "functions"} <= set(entry):
        return False
    if any(type(entry[k]) is not int for k in ("page_count", "warnings_at_open", "warnings")):
        return False
    functions = entry["functions"]
    if not isinstance(functions, dict) or set(functions) != set(FUNCTIONS):
        return False
    for facts in functions.values():
        if not isinstance(facts, dict):
            return False
        if not {"digest", "count", "unknown", "errors"} <= set(facts):
            return False
        if (
            not isinstance(facts["digest"], str)
            or type(facts["count"]) is not int
            or not isinstance(facts["unknown"], dict)
            or not isinstance(facts["errors"], dict)
        ):
            return False
    return True


def read_receipt(path: str) -> tuple[dict | None, int]:
    try:
        with open(path, encoding="utf-8") as handle:
            receipt = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        return None, refuse(path, f"cannot be read: {error}")
    if not isinstance(receipt, dict):
        return None, refuse(path, "not a receipt object")
    needed = {"gate", "environment", "partial", "files", "errors", "findings", "limits"}
    if not needed <= set(receipt):
        return None, refuse(path, "not a receipt: a required key is missing")
    if receipt["gate"] != GATE:
        return None, refuse(path, f"is a receipt of the gate {receipt['gate']!r}, not {GATE!r}")
    if receipt["partial"] is not False:
        return None, refuse(path, "partial is not false")
    env = receipt["environment"]
    if not isinstance(env, dict) or not {
        "engine_info",
        "commit",
        "platform",
        "machine",
        "python",
        "date",
    } <= set(env):
        return None, refuse(path, "environment is incomplete")
    if not isinstance(env["engine_info"], dict) or not isinstance(env["commit"], str):
        return None, refuse(path, "environment engine_info or commit is malformed")
    if not isinstance(receipt["files"], dict) or not all(
        _valid_file_entry(e) for e in receipt["files"].values()
    ):
        return None, refuse(path, "files holds an entry that is neither an entry nor an error")
    if not isinstance(receipt["errors"], dict) or not all(
        isinstance(v, str) for v in receipt["errors"].values()
    ):
        return None, refuse(path, "errors is not a dictionary of strings")
    if not isinstance(receipt["findings"], dict) or not all(
        isinstance(v, str) for v in receipt["findings"].values()
    ):
        return None, refuse(path, "findings is not a dictionary of strings")
    if set(receipt["files"]) & set(receipt["errors"]):
        return None, refuse(path, "a file appears both in files and in errors")
    if not isinstance(receipt["limits"], dict) or not all(
        isinstance(k, str) and _is_number(v) for k, v in receipt["limits"].items()
    ):
        return None, refuse(path, "limits is not a dictionary of numbers")
    if not _is_number(receipt.get("seconds")):
        return None, refuse(path, "seconds is not a number")
    return receipt, 0


def compare_dicts(receipts: list[dict]) -> int:
    """The status of already-read receipts: 0 identical and clean, 1 otherwise."""
    first = receipts[0]

    names = sorted({name for r in receipts for name in (*r["files"], *r["errors"])})
    if not names:
        print("no receipt names a file", file=sys.stderr)
        return 2

    clean = True
    for path_index, r in enumerate(receipts):
        findings_count = len(r["findings"])
        if r["errors"] or r["findings"]:
            clean = False
            print(
                f"receipt {path_index + 1}: {len(r['errors'])} errors, {findings_count} findings"
                " — a receipt with findings does not pass"
            )
            for name, reason in sorted(r["findings"].items()):
                print(f"  finding {name}: {reason}")
            for name, err in sorted(r["errors"].items()):
                if name not in r["findings"]:
                    print(f"  error {name}: {err}")

    limits_equal = all(r["limits"] == first["limits"] for r in receipts)
    print(f"limits: {'equal in every receipt' if limits_equal else 'DIFFER across receipts'}")

    columns = ("page count / warnings", *FUNCTIONS)
    print("| file | " + " | ".join(columns) + " |")
    print("| " + " | ".join(["---"] * (len(columns) + 1)) + " |")
    identical = dict.fromkeys(columns, 0)

    for name in names:
        cells = []
        for label in columns:
            values = []
            for r in receipts:
                if name not in r["files"]:
                    values.append(("finding", r["errors"].get(name, "missing")))
                else:
                    entry = r["files"][name]
                    if "error" in entry:
                        values.append(comparable(entry))
                    elif label == "page count / warnings":
                        values.append(
                            (entry["page_count"], entry["warnings_at_open"], entry["warnings"])
                        )
                    else:
                        values.append(comparable(entry["functions"].get(label)))
            cells.append("identical" if all(v == values[0] for v in values) else "differs")
        print("| " + name + " | " + " | ".join(cells) + " |")
        for label, cell in zip(columns, cells, strict=True):
            if cell == "identical":
                identical[label] += 1

    print()
    every_cell_identical = True
    for label in columns:
        count = identical[label]
        print(f"{label}: identical in {count} of {len(names)} files")
        if count != len(names):
            every_cell_identical = False
    return 0 if clean and limits_equal and every_cell_identical else 1


def main(argv: Sequence[str] | None = None) -> int:
    paths = list(sys.argv[1:] if argv is None else argv)
    if len(paths) < 2:
        print(f"a comparison takes at least two receipts, {len(paths)} given", file=sys.stderr)
        return 2
    receipts = []
    for path in paths:
        receipt, status = read_receipt(path)
        if receipt is None:
            return status
        receipts.append(receipt)
    disagreeing = disagreement(paths, receipts)
    if disagreeing is not None:
        return refuse(*disagreeing)
    return compare_dicts(receipts)


def disagreement(paths: Sequence[str], receipts: list[dict]) -> tuple[str, str] | None:
    """(path, reason) of the first receipt that names another commit, other
    engines or another set of files than the first; None where all agree."""
    first = receipts[0]
    named = set(first["files"]) | set(first["errors"])
    for path, receipt in zip(paths, receipts, strict=True):
        if receipt["environment"]["commit"] != first["environment"]["commit"]:
            return path, "names another commit than " + paths[0]
        if receipt["environment"]["engine_info"] != first["environment"]["engine_info"]:
            differing = sorted(
                k
                for k in set(receipt["environment"]["engine_info"])
                | set(first["environment"]["engine_info"])
                if receipt["environment"]["engine_info"].get(k)
                != first["environment"]["engine_info"].get(k)
            )
            return path, "engine_info differs in " + ", ".join(differing)
        if set(receipt["files"]) | set(receipt["errors"]) != named:
            return path, "names other files than " + paths[0]
    return None


if __name__ == "__main__":
    raise SystemExit(main())
