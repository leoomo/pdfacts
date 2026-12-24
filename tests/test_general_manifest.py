"""The general corpus manifest: its structure, bounds and licence columns.

Offline: no network and no corpus PDF files are read here, so the tests run
where the corpus has not been fetched.
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path

import pdfacts

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "bench" / "corpus" / "general.csv"

COLUMNS = [
    "id",
    "category",
    "title",
    "file",
    "bytes",
    "sha256",
    "source_url",
    "source_state",
    "source_checked",
    "licence",
    "licence_url",
    "password",
    "pages",
    "expect",
]
CATEGORIES = {
    "forms-other",
    "tex-papers",
    "cjk",
    "rtl",
    "greek-cyrillic",
    "scans",
    "slides-drawings",
    "tagged",
    "test-suites",
}


def rows() -> list[dict[str, str]]:
    with MANIFEST.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_columns_and_count_and_category_minimums():
    listed = rows()
    assert 60 <= len(listed) <= 100
    assert list(listed[0]) == COLUMNS
    counts = Counter(r["category"] for r in listed)
    assert set(counts) == CATEGORIES
    for category in CATEGORIES:
        assert counts[category] >= 5, category


def test_unique_ids_files_hashes_and_sizes():
    listed = rows()
    for key in ("id", "file", "sha256"):
        assert len({r[key] for r in listed}) == len(listed), key
    total = 0
    for r in listed:
        size = int(r["bytes"])
        assert 0 < size <= 5 * 1024 * 1024, r["file"]
        total += size
        assert re.fullmatch(r"[0-9a-f]{64}", r["sha256"])
        assert r["file"].endswith(".pdf") and "/" not in r["file"]
        assert r["title"].strip()
        assert r["pages"].isdigit() and int(r["pages"]) >= 0
    assert total <= 250 * 1024 * 1024


def test_sources_states_and_dates():
    for r in rows():
        assert r["source_state"] == "verified"
        assert r["source_url"].startswith("https://")
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["source_checked"])


def test_every_row_states_its_licence_and_the_page_that_states_it():
    for r in rows():
        assert r["licence"].strip(), r["id"]
        assert r["licence_url"].startswith("https://"), (r["id"], r["licence_url"])


def test_expect_names_only_pdfacts_errors_and_the_damaged_files():
    damaged = []
    for r in rows():
        expect = r["expect"]
        if expect:
            assert hasattr(pdfacts, expect), expect
            assert issubclass(getattr(pdfacts, expect), pdfacts.PdfactsError)
            if expect == "DamagedFileError":
                damaged.append(r["file"])
    # The three files whose expected error is DamagedFileError (reason in README).
    assert sorted(damaged) == [
        "test-encrypted-attachment.pdf",
        "test-scan-bad.pdf",
        "test-xref-missing.pdf",
    ]


def test_unicode_charts_are_versioned_and_scans_without_text_exist():
    charts = [r for r in rows() if "unicode.org" in r["source_url"]]
    assert charts and all("/17.0.0/" in r["source_url"] for r in charts)
    ia_scans = [
        r
        for r in rows()
        if r["category"] == "scans"
        and "archive.org" in r["source_url"]
        and r["licence"] == "Public Domain Mark 1.0"
    ]
    assert len(ia_scans) >= 2  # scans without a text layer, terms stated on their item pages
