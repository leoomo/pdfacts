"""The general comparison and the general table: what they compare and refuse.

Receipts here are built in the tests in the shape bench/gates/general.py
writes; nothing reads a receipt written by another tool. Expected values are
the constructed values.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench" / "gates"))

import compare  # noqa: E402
import general_compare  # noqa: E402
import general_table  # noqa: E402
import run  # noqa: E402

ENGINE_INFO = {
    "font_policy": "embedded-only",
    "pdfacts": "0.3.0",
    "pdfium": "153.0.7999.0",
    "pdfium_flags": [],
    "pdfium_origin": "pdfium-binaries",
    "pikepdf": "10.14.0",
    "pypdfium2": "5.13.0",
    "qpdf": "12.4.1",
}


def fn_facts(digest: str = "1" * 64, count: int = 3, unknown=None, errors=None, seconds=0.5):
    return {
        "digest": digest,
        "count": count,
        "unknown": unknown or {},
        "errors": errors or {},
        "seconds": seconds,
    }


def opened_entry(page_count=2, warnings=0, digest="1" * 64, count=3) -> dict:
    return {
        "page_count": page_count,
        "warnings_at_open": 0,
        "warnings": warnings,
        "open_seconds": 0.1,
        "peak_kib": 50_000,
        "functions": {name: fn_facts(digest, count) for name in general_compare.FUNCTIONS},
    }


def failed(kind: str) -> dict:
    """The entry of a file that gave its expected error."""
    return {"error": kind, "open_seconds": 0.1, "peak_kib": 40_000}


def receipt(files=None, **changes) -> dict:
    base = {
        "gate": "general",
        "environment": {
            "commit": "0" * 40,
            "date": "2026-12-23T08:00:00+00:00",
            "engine_info": dict(ENGINE_INFO),
            "machine": "arm64",
            "platform": "macOS-27-arm64",
            "python": "3.13.5",
        },
        "errors": {},
        "findings": {},
        "files": files or {"a.pdf": opened_entry()},
        "limits": {"seconds": 120.0, "seconds_per_page": 3.0, "memory_mib": 2048},
        "partial": False,
        "seconds": 5.0,
    }
    base.update(changes)
    return base


def run_compare(tmp_path, *receipts):
    paths = []
    for n, r in enumerate(receipts):
        p = tmp_path / f"receipt-{n}.json"
        p.write_text(json.dumps(r), encoding="utf-8")
        paths.append(str(p))
    return general_compare.main(paths)


def test_1_identical_receipts_and_ignored_times_and_environment(tmp_path):
    r1, r2 = receipt(), copy.deepcopy(receipt())
    r2["files"]["a.pdf"]["functions"]["glyphs-v2"]["seconds"] = 99.9
    r2["files"]["a.pdf"]["open_seconds"] = 42.0
    r2["files"]["a.pdf"]["peak_kib"] = 99_999
    r2["seconds"] = 888.0
    r2["environment"]["platform"] = "Linux-6.1-aarch64"
    r2["environment"]["machine"] = "aarch64"
    assert run_compare(tmp_path, r1, r2) == 0


def test_2_expected_errors_that_are_equal_compare_equal(tmp_path):
    files = {"a.pdf": failed("DamagedFileError")}
    assert run_compare(tmp_path, receipt(files=dict(files)), receipt(files=dict(files))) == 0
    files2 = {"a.pdf": failed("PasswordRequiredError")}
    assert run_compare(tmp_path, receipt(files=dict(files)), receipt(files=dict(files2))) == 1
    # An expected error on one platform and an opened document on another differs.
    assert (
        run_compare(tmp_path, receipt(files={"a.pdf": failed("DamagedFileError")}), receipt()) == 1
    )


@pytest.mark.parametrize(
    ("target", "change"),
    [
        ("digest", lambda e: e["functions"]["glyphs-v2"].update(digest="2" * 64)),
        ("count", lambda e: e["functions"]["words-v1"].update(count=4)),
        ("unknown", lambda e: e["functions"]["lines-v3"].update(unknown={"not-read CMap": 1})),
        (
            "errors by page",
            lambda e: e["functions"]["paths"].update(errors={"LimitExceededError": [0]}),
        ),
        ("warnings", lambda e: e.update(warnings=3)),
        ("warnings at open", lambda e: e.update(warnings_at_open=1)),
        ("page count", lambda e: e.update(page_count=5)),
    ],
    ids=[
        "digest",
        "count",
        "unknown with reasons",
        "errors by page",
        "warnings",
        "warnings at open",
        "page count",
    ],
)
def test_3_what_is_not_a_time_or_memory_is_compared(tmp_path, target, change):
    second = copy.deepcopy(receipt())
    change(second["files"]["a.pdf"])
    assert run_compare(tmp_path, receipt(), second) == 1


def test_4_limits_are_compared(tmp_path):
    second = copy.deepcopy(receipt())
    second["limits"]["memory_mib"] = 4096
    assert run_compare(tmp_path, receipt(), second) == 1


def test_5_a_receipt_with_findings_does_not_pass_even_if_identical(tmp_path):
    bad = receipt(
        files={"a.pdf": failed("DamagedFileError")},
        errors={"b.pdf": "crashed (exit 9)"},
        findings={"b.pdf": "crashed"},
    )
    clean = receipt(files={"a.pdf": opened_entry(), "b.pdf": opened_entry()})
    assert run_compare(tmp_path, clean, bad) == 1
    assert run_compare(tmp_path, bad, copy.deepcopy(bad)) == 1
    # errors without findings is also a finding-carrying receipt.
    errs_only = receipt(files={"a.pdf": failed("DamagedFileError")}, errors={"b.pdf": "crashed"})
    assert run_compare(tmp_path, errs_only, copy.deepcopy(errs_only)) == 1


def _mangle_partial(r):
    r["partial"] = True


def _mangle_other_gate(r):
    r["gate"] = "m1"


def _mangle_commit(r):
    r["environment"]["commit"] = "1" * 40


def _mangle_engine(r):
    r["environment"]["engine_info"]["pdfium"] = "999.0.0.0"


def _mangle_missing_digest(r):
    del r["files"]["a.pdf"]["functions"]["glyphs-v1"]["digest"]


def _mangle_missing_function(r):
    # Missing on both sides, it would compare equal (review of #194).
    del r["files"]["a.pdf"]["functions"]["glyphs-v3"]


def _mangle_missing_peak(r):
    del r["files"]["a.pdf"]["peak_kib"]


def _mangle_other_files(r):
    r["files"]["b.pdf"] = opened_entry()


def _mangle_blank_digest(r):
    r["files"]["a.pdf"]["functions"]["words-v2"]["digest"] = ""


def _mangle_negative_count(r):
    r["files"]["a.pdf"]["functions"]["words-v2"]["count"] = -1


def _mangle_missing_seconds(r):
    del r["files"]["a.pdf"]["functions"]["words-v2"]["seconds"]


def _mangle_missing_open_seconds(r):
    del r["files"]["a.pdf"]["open_seconds"]


def _mangle_extra_key(r):
    r["files"]["a.pdf"]["extra"] = "text of the document"


def _mangle_unknown_without_reason(r):
    r["files"]["a.pdf"]["functions"]["words-v2"]["unknown"] = {"text of the document": 1}


def _mangle_error_of_no_pdfacts_class(r):
    r["files"]["a.pdf"]["functions"]["words-v2"]["errors"] = {"ValueError": [0]}


def _mangle_endless_seconds(r):
    r["files"]["a.pdf"]["open_seconds"] = float("inf")


def _mangle_error_of_a_list(r):
    r["files"]["a.pdf"] = {"error": [], "open_seconds": 0.1, "peak_kib": 10}


def _mangle_error_of_a_dict(r):
    r["files"]["a.pdf"] = {"error": {}, "open_seconds": 0.1, "peak_kib": 10}


def _mangle_seconds_beyond_a_float(r):
    r["files"]["a.pdf"]["open_seconds"] = 10**400


def _mangle_missing_top(r):
    del r["findings"]


def _mangle_both_lists(r):
    r["errors"]["a.pdf"] = "crash"


@pytest.mark.parametrize(
    "mangle",
    [
        _mangle_partial,
        _mangle_other_gate,
        _mangle_commit,
        _mangle_engine,
        _mangle_missing_digest,
        _mangle_missing_function,
        _mangle_missing_peak,
        _mangle_other_files,
        _mangle_blank_digest,
        _mangle_negative_count,
        _mangle_missing_seconds,
        _mangle_missing_open_seconds,
        _mangle_extra_key,
        _mangle_unknown_without_reason,
        _mangle_error_of_no_pdfacts_class,
        _mangle_endless_seconds,
        _mangle_error_of_a_list,
        _mangle_error_of_a_dict,
        _mangle_seconds_beyond_a_float,
        _mangle_missing_top,
        _mangle_both_lists,
    ],
    ids=[
        "partial",
        "other gate",
        "another commit",
        "another engine",
        "missing function digest",
        "missing function",
        "missing peak memory",
        "other files",
        "blank digest",
        "negative count",
        "missing seconds",
        "missing open seconds",
        "extra key",
        "unknown without a reason",
        "error of no pdfacts class",
        "endless seconds",
        "error of a list",
        "error of a dict",
        "seconds beyond a float",
        "missing top key",
        "file in files and errors",
    ],
)
def test_6_receipts_that_cannot_be_compared_are_refused(tmp_path, mangle):
    broken = receipt()
    mangle(broken)
    assert run_compare(tmp_path, receipt(), broken) == 2
    assert run_compare(tmp_path, broken, receipt()) == 2
    if mangle not in (_mangle_commit, _mangle_engine, _mangle_other_files):
        # Malformed in itself: refused even beside a copy of itself.
        assert run_compare(tmp_path, broken, copy.deepcopy(broken)) == 2
    assert not (tmp_path / "refused-wrote.json").exists()


def test_6b_fewer_than_two_receipts_or_unreadable_receipt(tmp_path):
    assert general_compare.main([]) == 2
    assert general_compare.main([str(tmp_path / "one.json")]) == 2
    (tmp_path / "one.json").write_text("{broken", encoding="utf-8")
    assert general_compare.main([str(tmp_path / "one.json"), str(tmp_path / "one.json")]) == 2


def test_7_other_gates_are_untouched_and_do_not_take_general(tmp_path, monkeypatch):
    assert "general" not in compare.GATES
    assert set(compare.GATES) == {"m1", "m4a", "m4b", "m5a", "m5b", "damage"}
    general_paths = []
    for n in range(2):
        p = tmp_path / f"g{n}.json"
        p.write_text(json.dumps(receipt()), encoding="utf-8")
        general_paths.append(str(p))
    # compare.py refuses general receipts: it does not know the gate.
    assert compare.main(general_paths) == 2
    # run.py does not run general (choices of its parser come from compare.GATES).
    assert "general" not in run.GATES
    monkeypatch.setattr(
        run, "verify_corpus", lambda *a: (_ for _ in ()).throw(AssertionError("ran"))
    )
    with pytest.raises(SystemExit) as raised:
        run.main(["general"])
    assert raised.value.code == 2


def test_8_two_real_gate_runs_compare_identical(tmp_path, monkeypatch):
    import test_gate_general as gate_tests

    folder = gate_tests.corpus(
        tmp_path,
        monkeypatch,
        [
            gate_tests.Spec("a.pdf", gate_tests.PLAIN, pages=1),
            gate_tests.Spec("d.pdf", gate_tests.DAMAGED, expect="DamagedFileError"),
        ],
    )
    outs = []
    for n in range(2):
        out = tmp_path / f"real-{n}.json"
        assert gate_tests.run(folder, out) == 0
        outs.append(str(out))
    assert general_compare.main(outs) == 0


# --- the table --------------------------------------------------------------


def manifest_rows():
    return [
        {"category": "forms-other", "file": "f1.pdf", "bytes": "100", "expect": ""},
        {"category": "forms-other", "file": "f2.pdf", "bytes": "200", "expect": ""},
        {"category": "tex-papers", "file": "t1.pdf", "bytes": "400", "expect": ""},
    ]


def test_9_the_table_from_manifest_counts_from_the_rows():
    text = general_table.table_from_manifest(manifest_rows())
    assert "| forms of other countries | 2 | 300 | none |" in text
    assert "| scientific papers made with TeX | 1 | 400 | none |" in text
    assert "| together | 3 | 700 | |" in text


def test_10_the_table_from_receipts_counts_from_the_receipt():
    e1, e2 = opened_entry(page_count=3, count=100), opened_entry(page_count=4, count=50)
    e1["functions"]["glyphs-v2"]["unknown"] = {"not-read CMap /X": 1}
    e1["functions"]["words-v2"]["unknown"] = {"not-read CMap /X": 2}
    e1["functions"]["lines-v2"]["unknown"] = {"not-read CMap /X": 3}
    e2["functions"]["glyphs-v2"]["unknown"] = {"not-read CMap /Y": 2}
    files = {"f1.pdf": e1, "t1.pdf": e2, "f2.pdf": failed("DamagedFileError")}
    rows = [
        {**r, "expect": "DamagedFileError" if r["file"] == "f2.pdf" else r["expect"]}
        for r in manifest_rows()
    ]
    text = general_table.table_from_receipts([receipt(files=files), receipt(files=files)], rows)
    # forms-other: listed 2, read 1, pages 3, glyphs 100, words 100, lines 100
    assert "| forms of other countries | 2 | 1 | 300 | 3 | 100 | 100 | 100 |" in text
    assert "| scientific papers made with TeX | 1 | 1 | 400 | 4 | 50 | 50 | 50 |" in text
    assert "| together | 3 | 2 | 700 | 7 | 150 | 150 | 150 |" in text
    assert "| not-read CMap /X | 1 | 2 | 3 |" in text
    assert "| not-read CMap /Y | 2 | 0 | 0 |" in text
    assert "`f2.pdf`: `DamagedFileError` (expected: `DamagedFileError`)" in text


def _table_refuses(*receipts) -> None:
    with pytest.raises(ValueError):
        general_table.table_from_receipts(list(receipts), manifest_rows())


@pytest.mark.parametrize(
    "mangle",
    [_mangle_error_of_a_list, _mangle_error_of_a_dict, _mangle_seconds_beyond_a_float],
    ids=["error of a list", "error of a dict", "seconds beyond a float"],
)
def test_11b_the_table_refuses_values_no_receipt_holds(mangle):
    """Review of #194: refused as malformed, not raised from the check."""
    broken = receipt()
    mangle(broken)
    _table_refuses(broken, copy.deepcopy(broken))


def test_11_the_table_refuses_findings_partial_or_disagreeing_receipts():
    def files() -> dict:
        return {
            "f1.pdf": opened_entry(),
            "f2.pdf": failed("DamagedFileError"),
            "t1.pdf": opened_entry(),
        }

    # Accepted as it is: what each case below changes is what refuses it.
    general_table.table_from_receipts(
        [receipt(files=files()), receipt(files=files())], manifest_rows()
    )
    _table_refuses(receipt(files=files(), findings={"x": "crash"}))
    _table_refuses(receipt(files=files(), partial=True))
    other = files()
    other["f1.pdf"] = opened_entry(digest="9" * 64)
    _table_refuses(receipt(files=files()), receipt(files=other))
    # Review of #194: an incomplete entry, files that are not the manifest's,
    # and receipts of another commit, other engines or other limits.
    incomplete = files()
    del incomplete["f1.pdf"]["functions"]["glyphs-v3"]
    _table_refuses(receipt(files=incomplete), receipt(files=copy.deepcopy(incomplete)))
    fewer = files()
    del fewer["t1.pdf"]
    _table_refuses(receipt(files=fewer))
    more = {**files(), "x.pdf": opened_entry()}
    _table_refuses(receipt(files=more))
    later = receipt(files=files())
    later["environment"]["commit"] = "1" * 40
    _table_refuses(receipt(files=files()), later)
    newer = receipt(files=files())
    newer["environment"]["engine_info"]["pdfium"] = "999.0.0.0"
    _table_refuses(receipt(files=files()), newer)
    looser = receipt(files=files())
    looser["limits"]["memory_mib"] = 4096
    _table_refuses(receipt(files=files()), looser)


def test_12_write_block_replaces_only_the_marked_block(tmp_path):
    doc = tmp_path / "capabilities.md"
    doc.write_text(
        f"head\n{general_table.START}\nold\n{general_table.END}\ntail\n", encoding="utf-8"
    )
    general_table.write_block(doc, "NEW TABLE")
    text = doc.read_text(encoding="utf-8")
    assert text.startswith("head\n") and text.endswith("\ntail\n")
    assert "NEW TABLE" in text and "old" not in text


def test_the_reasons_and_errors_it_knows_are_those_of_pdfacts():
    """general_compare names them with the standard library alone."""
    import inspect

    import pdfacts
    from pdfacts.core import errors

    assert {reason.value for reason in pdfacts.UnknownReason} == general_compare.REASONS
    assert {
        name
        for name, kind in inspect.getmembers(errors, inspect.isclass)
        if issubclass(kind, pdfacts.PdfactsError)
    } == general_compare.ERRORS
