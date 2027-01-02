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
import math
import re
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


_DIGEST = re.compile(r"[0-9a-f]{64}")
# The reasons of pdfacts.UnknownReason and the names of the PdfactsError classes,
# written here for the standard library alone; tests/test_general_compare.py
# checks them against pdfacts.
REASONS = frozenset({"engines-disagree", "unreadable", "invalid-in-file", "not-read"})
ERRORS = frozenset(
    {
        "ClosedError",
        "ConfigurationError",
        "DamagedFileError",
        "DecryptionFailedError",
        "EmptyInputError",
        "EngineError",
        "FillFailedError",
        "FlattenFailedError",
        "InputError",
        "LimitError",
        "LimitExceededError",
        "LimitUncheckedError",
        "NotEncryptedError",
        "NotPdfError",
        "OverlayFailedError",
        "PageEditFailedError",
        "PasswordRequiredError",
        "PdfactsError",
        "RecoveryFailedError",
        "UnsupportedError",
    }
)
OPENED_KEYS = frozenset({"page_count", "warnings_at_open", "warnings", "open_seconds", "functions"})
FACT_KEYS = frozenset({"digest", "count", "unknown", "errors", "seconds"})


def _count(value: object) -> bool:
    return type(value) is int and value >= 0


def _seconds(value: object) -> bool:
    """A time that is not negative and that a float holds, as the table writes it."""
    if not _is_number(value) or value < 0:
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _unknown_key(key: object) -> bool:
    """A reason of pdfacts, a space and a detail."""
    if not isinstance(key, str):
        return False
    reason, _, detail = key.partition(" ")
    return reason in REASONS and bool(detail)


def _unit(value: object) -> bool:
    return _count(value) or value == "document"


def valid_facts(facts: object) -> bool:
    """What one function gave over a file: exactly its keys, a SHA-256 digest,
    counts that are not negative, the units of each error, and its time."""
    return (
        isinstance(facts, dict)
        and set(facts) == FACT_KEYS
        and isinstance(facts["digest"], str)
        and _DIGEST.fullmatch(facts["digest"]) is not None
        and _count(facts["count"])
        and _seconds(facts["seconds"])
        and isinstance(facts["unknown"], dict)
        and all(_unknown_key(k) and _count(n) and n > 0 for k, n in facts["unknown"].items())
        and isinstance(facts["errors"], dict)
        and all(
            k in ERRORS and isinstance(units, list) and units and all(map(_unit, units))
            for k, units in facts["errors"].items()
        )
    )


def valid_opened(entry: object, more: frozenset[str] = frozenset()) -> bool:
    """A file that opened, read by every function: exactly the keys of a child's
    entry and `more`, counts that are not negative and the time of opening."""
    return (
        isinstance(entry, dict)
        and set(entry) == OPENED_KEYS | more
        and all(_count(entry[k]) for k in ("page_count", "warnings_at_open", "warnings"))
        and _seconds(entry["open_seconds"])
        and isinstance(entry["functions"], dict)
        and set(entry["functions"]) == set(FUNCTIONS)
        and all(map(valid_facts, entry["functions"].values()))
    )


def _valid_file_entry(entry: object) -> bool:
    """A complete entry of a receipt: an expected error, or every function; with
    the time of opening and the peak memory of the child that read it."""
    if not isinstance(entry, dict) or not _count(entry.get("peak_kib")):
        return False
    if "error" in entry:
        return (
            set(entry) == {"error", "open_seconds", "peak_kib"}
            and isinstance(entry["error"], str)
            and entry["error"] in ERRORS
            and _seconds(entry["open_seconds"])
        )
    return valid_opened(entry, frozenset({"peak_kib"}))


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
