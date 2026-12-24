"""The general-corpus gate: what one file's reading records, the digest's
unambiguity, and when a finding is recorded.

The gate (bench/gates/general.py) reads each file in a process of its own
with a time and a memory limit. Every file here is built with the byte-level
builder (or encrypted by the synthetic encryptor from construction
parameters); expected numbers come from what was written (AGENTS.md, rule 2).
Faults of the child (a crash, a child that hangs, an exception that is no
PdfactsError, an incomplete report, a peak above the memory limit after a
normal end) are driven through the real gate over constructed files by a
dispatch wrapper standing in for the child command.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import pytest

import pdfacts
from pdfacts import Unknown, UnknownReason

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench" / "gates"))

import general  # noqa: E402

from synthetic.builder import build, stream  # noqa: E402
from synthetic.cases import TEXT_DESCRIPTOR, TEXT_FONT  # noqa: E402
from synthetic.encryption import encrypt  # noqa: E402

# One page of 400 x 300 with the codes "(SECRET-PHRASE-42)": 16 codes, one
# word of 16 characters, one line.
CONTENT_TEXT = "SECRET-PHRASE-42"
CODES = len(CONTENT_TEXT)


def page_file(*contents: bytes) -> bytes:
    """A file with one page per content string, each showing CONTENT_TEXT at
    size 10 in Helvetica, plus that page's own content stream."""
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids ["
        + b" ".join(b"%d 0 R" % (10 + 2 * i) for i in range(len(contents)))
        + f"] /Count {len(contents)} >>".encode(),
        5: TEXT_FONT + b" >>",
        6: TEXT_DESCRIPTOR,
    }
    for i, content in enumerate(contents):
        page_number, stream_number = 10 + 2 * i, 11 + 2 * i
        objects[page_number] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents %d 0 R"
            b" /Resources << /Font << /F1 5 0 R >> >> >>" % stream_number
        )
        objects[stream_number] = stream(content)
    return build(objects, 1)


CONTENT_STREAM = b"BT /F1 10 Tf 40 200 Td (" + CONTENT_TEXT.encode() + b") Tj ET"
PLAIN = page_file(CONTENT_STREAM)
# A page whose crop box is flat for QPDF but ignored by PDFium — kept for
# in-process entry checks; DamagedFileError on open is tested with `DAMAGED`.
DAMAGED = PLAIN + b"\x01\x02\x03 non-white bytes after the end"
PROTECTED = encrypt(PLAIN, user="u", owner="o")
TWO_PAGES = page_file(CONTENT_STREAM, CONTENT_STREAM)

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


class Spec:
    def __init__(
        self,
        name: str,
        data: bytes,
        pages: int = 1,
        expect: str = "",
        password: str = "",
        listed_sha: str | None = None,
    ) -> None:
        self.name, self.data, self.pages, self.expect, self.password = (
            name,
            data,
            pages,
            expect,
            password,
        )
        self.listed_sha = listed_sha or (
            hashlib.sha256(data).hexdigest() if data is not None else "0" * 64
        )


def corpus(tmp_path, monkeypatch, specs: list[Spec]) -> Path:
    folder = tmp_path / "corpus"
    folder.mkdir()
    manifest = tmp_path / "general.csv"
    with manifest.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for number, s in enumerate(specs, 1):
            if s.data is not None:
                (folder / s.name).write_bytes(s.data)
            writer.writerow(
                [
                    f"{number:02d}",
                    "test",
                    s.name,
                    s.name,
                    str(len(s.data) if s.data is not None else 0),
                    s.listed_sha,
                    f"https://forms.example/{s.name}",
                    "verified",
                    "2026-12-23",
                    "a test licence",
                    "https://forms.example/licence",
                    s.password,
                    str(s.pages),
                    s.expect,
                ]
            )
    monkeypatch.setattr(general, "MANIFEST", manifest)
    return folder


def run(folder: Path, out: Path, *more: str) -> int:
    return general.main(
        [
            "--commit",
            "0" * 40,
            "--out",
            str(out),
            "--corpus",
            str(folder),
            *more,
        ]
    )


def receipt_of(out: Path) -> dict:
    return json.loads(out.read_text(encoding="utf-8"))


# --- the digest ------------------------------------------------------------


class PixelFormat(Enum):
    RED = 1


class Shape(Enum):
    CIRCLE = 1


@dataclass(frozen=True)
class BoxA:
    left: int


@dataclass(frozen=True)
class BoxB:
    left: int


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (("ab", "c"), ("a", "bc")),
        (("a\nb",), ("a", "b")),
        (("a\x00b",), ("a", "b")),
        (["a", "b"], ("a", "b")),
        ({"a": "bc"}, {"ab": "c"}),
        ({"a": 1}, {"a": 1, "b": 1}),
        ((1, 2), (1.0, 2.0)),
        ((1, 0), (True, False)),
        (None, "none"),
        (b"ab", "ab"),
        (b"", ""),
        ((), ""),
        ([], ()),
        ({}, []),
        (PixelFormat.RED, Shape.CIRCLE),
        (PixelFormat.RED, 1),
        (BoxA(1), BoxB(1)),
        (BoxA(1), (1,)),
        (Unknown(UnknownReason.UNREADABLE, "a b"), Unknown(UnknownReason.UNREADABLE, "ab")),
        (Unknown(UnknownReason.NOT_READ, "x"), "unknown not-read x"),
    ],
    ids=[
        "two strings against one joined string",
        "newline inside string against split",
        "NUL inside string against separator",
        "list against tuple",
        "key/value boundary moved",
        "one-key dict against two-key dict",
        "int against float",
        "int against bool",
        "none against 'none'",
        "bytes against str",
        "empty bytes against empty str",
        "empty tuple against empty str",
        "empty list against empty tuple",
        "empty dict against empty list",
        "two enums with the same value",
        "enum against its value",
        "two dataclasses with same field and value",
        "dataclass against tuple of its field",
        "unknown details differing in one space",
        "unknown against its string spelling",
    ],
)
def test_1_the_digest_walk_is_unambiguous(one, other):
    assert general.digest_of(one) != general.digest_of(other)


def test_1b_the_digest_walk_is_deterministic_and_refuses_unknown_types():
    assert general.digest_of({"a": [1, 2], "b": 3}) == general.digest_of({"b": 3, "a": [1, 2]})
    # -0.0 and 0.0 are one float in bench/digest.py's own encoding (value + 0.0).
    assert general.digest_of(-0.0) == general.digest_of(0.0)

    class Strange:
        pass

    for unknown_value in (Strange(), {1, 2}, object()):
        with pytest.raises(TypeError):
            general.digest_of(unknown_value)


# --- what one document gives -----------------------------------------------


def test_2_a_constructed_file_is_read_with_every_function_and_no_text(tmp_path, monkeypatch):
    folder = corpus(tmp_path, monkeypatch, [Spec("a.pdf", PLAIN, pages=1)])
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 0
    raw = out.read_text(encoding="utf-8")
    assert CONTENT_TEXT not in raw  # no text of the document in the receipt
    receipt = json.loads(raw)
    assert receipt["gate"] == "general" and receipt["partial"] is False
    assert receipt["errors"] == {} and receipt["findings"] == {}
    entry = receipt["files"]["a.pdf"]
    assert entry["page_count"] == 1 and entry["warnings_at_open"] == entry["warnings"] == 0
    assert isinstance(entry["peak_kib"], int) and entry["peak_kib"] > 0
    fns = entry["functions"]
    assert fns["glyphs-v2"]["count"] == CODES
    assert fns["words-v2"]["count"] == 1
    assert fns["lines-v2"]["count"] == 1
    assert fns["words-v3"]["count"] == 1  # upright text: V3 groups as V2
    assert fns["fields"]["count"] == 0
    assert fns["glyphs-v2"]["unknown"] == {}
    assert fns["glyphs-v2"]["errors"] == {}


def test_2d_the_warnings_of_the_readers_are_counted_apart_from_those_of_opening(
    tmp_path, monkeypatch
):
    # QPDF warns of the stray ")" when the text of TextRules.V2 reads the content,
    # not when the file is opened (review of #194).
    folder = corpus(tmp_path, monkeypatch, [Spec("w.pdf", page_file(b"BT ET )"), pages=1)])
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 0
    entry = receipt_of(out)["files"]["w.pdf"]
    assert entry["warnings_at_open"] == 0
    assert entry["warnings"] == 1


def test_2b_the_page_loop_gives_facts_unknown_and_error_in_one_function():
    """One function over three pages: facts on 0, Unknown on 1, PdfactsError on
    2 — the error does not end the function, every unit enters the digest."""
    answers = [
        (b"a", b"b"),
        Unknown(UnknownReason.NOT_READ, "the CMap is not read"),
        None,
    ]

    class Doc:
        page_count = 3

    def call(document, index):
        if index == 2:
            raise pdfacts.LimitExceededError(limit="max_items_per_page", allowed=1, found=2)
        return answers[index]

    facts = general._function_facts(True, Doc(), call)
    assert facts["count"] == 2
    assert facts["unknown"] == {"not-read the CMap is not read": 1}
    assert facts["errors"] == {"LimitExceededError": [2]}
    other = general._function_facts(True, Doc(), lambda d, i: ())
    assert facts["digest"] != other["digest"]  # index and kind enter the digest


def test_2c_the_real_child_report_is_complete(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(PLAIN)
    out = tmp_path / "child.json"
    assert general.child_main(["--file", str(path), "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert general._valid_report(report) is True
    assert report["sha256"] == hashlib.sha256(PLAIN).hexdigest()


# --- expectations, passwords, hashes, page counts ----------------------------


def test_3_expected_errors_pass_and_unexpected_errors_are_findings(tmp_path, monkeypatch):
    folder = corpus(
        tmp_path,
        monkeypatch,
        [
            Spec("damaged-expected.pdf", DAMAGED, expect="DamagedFileError"),
            Spec("locked-expected.pdf", PROTECTED, expect="PasswordRequiredError"),
            Spec("intact-but-expected-error.pdf", PLAIN, expect="DamagedFileError"),
            Spec("wrong-error-expected.pdf", PROTECTED, expect="DamagedFileError"),
            Spec("unexpected-damage.pdf", DAMAGED, expect=""),
        ],
    )
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 1
    receipt = receipt_of(out)
    for name, kind in (
        ("damaged-expected.pdf", "DamagedFileError"),
        ("locked-expected.pdf", "PasswordRequiredError"),
    ):
        entry = receipt["files"][name]
        assert set(entry) == {"error", "open_seconds", "peak_kib"} and entry["error"] == kind
        # The time and the memory of the child are kept for an expected error too.
        assert entry["open_seconds"] >= 0 and entry["peak_kib"] > 0
    for name in (
        "intact-but-expected-error.pdf",
        "wrong-error-expected.pdf",
        "unexpected-damage.pdf",
    ):
        assert name in receipt["errors"] and name not in receipt["files"]
        assert name in receipt["findings"]
    assert "DamagedFileError" in receipt["errors"]["intact-but-expected-error.pdf"]
    assert "PasswordRequiredError" in receipt["errors"]["wrong-error-expected.pdf"]


def test_4_the_password_column_is_given_to_open(tmp_path, monkeypatch):
    folder = corpus(tmp_path, monkeypatch, [Spec("p.pdf", PROTECTED, pages=1, password="u")])
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 0
    assert receipt_of(out)["files"]["p.pdf"]["page_count"] == 1


def test_5_a_wrong_sha_or_wrong_page_count_is_a_finding(tmp_path, monkeypatch):
    folder = corpus(
        tmp_path,
        monkeypatch,
        [
            Spec("sha.pdf", PLAIN, pages=1, listed_sha="0" * 64),
            Spec("pages.pdf", PLAIN, pages=2),
            Spec("missing.pdf", None, pages=1),  # never written to the corpus folder
        ],
    )
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 1
    receipt = receipt_of(out)
    assert receipt["files"] == {}
    assert "SHA-256" in receipt["errors"]["sha.pdf"]
    assert "page count" in receipt["errors"]["pages.pdf"]
    assert "missing" in receipt["errors"]["missing.pdf"]
    assert len(receipt["errors"]) == 3


# --- faults of the child, driven through real subprocesses -------------------

# A stand-in child dispatcher. For the ordinary files it runs the real
# general.child_main; for the files named after their fault it performs the
# fault on a constructed file of that name.
DISPATCH_WRAPPER = r"""
import hashlib, os, sys, time

args = sys.argv[1:]
def opt(name):
    return args[args.index(name) + 1]

target = os.path.basename(opt("--file"))
if target == "crash.pdf":
    sys.stderr.write("STEP widgets\n")
    # What a child writes besides the names of its steps can quote the file.
    sys.stderr.write("STEP paths SECRET-PHRASE-42\n")
    sys.stderr.write("Traceback: SECRET-PHRASE-42\n")
    sys.stderr.flush()
    os._exit(9)
if target == "hang.pdf":
    sys.stderr.write("STEP words-v2\n")
    sys.stderr.flush()
    time.sleep(30)

sys.path.insert(0, %(gates)s)
import general
import pdfacts

if target == "foreign.pdf":
    def explode(data, password=None, rules=None):
        raise ValueError("foreign bug")
    pdfacts.glyphs = explode
if target == "foreign-open.pdf":
    def explode_open(data, password=None, limits=None):
        raise IndexError("wrong index")
    pdfacts.open = explode_open
if target == "empty-report.pdf":
    open(opt("--out"), "w").write("{}")
    os._exit(0)
if target == "half-entry.pdf":
    sha = hashlib.sha256(open(opt("--file"), "rb").read()).hexdigest()
    import json
    open(opt("--out"), "w").write(json.dumps({"entry": {"page_count": 1}, "sha256": sha}))
    os._exit(0)
if target == "broken-json.pdf":
    open(opt("--out"), "w").write("{not json")
    os._exit(0)
if target == "ballast.pdf":
    global _BALLAST
    _BALLAST = bytearray(300 * 1024 * 1024)
    for i in range(0, len(_BALLAST), 4096):
        _BALLAST[i] = 1
    rc = general.child_main(args)
    os._exit(rc)
sys.exit(general.child_main(args))
"""


def use_dispatch(monkeypatch, tmp_path):
    script = tmp_path / "dispatch.py"
    script.write_text(
        DISPATCH_WRAPPER % {"gates": repr(str(ROOT / "bench" / "gates"))}, encoding="utf-8"
    )

    def command(row, path, out, memory):
        return [
            sys.executable,
            "-I",
            str(script),
            "--file",
            str(path),
            "--out",
            str(out),
            "--password",
            row.get("password") or "",
            "--memory",
            str(memory),
        ]

    monkeypatch.setattr(general, "child_command", command)


def test_6_a_child_that_crashes(tmp_path, monkeypatch):
    use_dispatch(monkeypatch, tmp_path)
    folder = corpus(tmp_path, monkeypatch, [Spec("crash.pdf", PLAIN, pages=1)])
    out = tmp_path / "receipt.json"
    assert run(folder, out, "--seconds", "10") == 1
    receipt = receipt_of(out)
    message = receipt["errors"]["crash.pdf"]
    assert "crashed" in message and "widgets" in message  # the last step it named
    assert CONTENT_TEXT not in out.read_text(encoding="utf-8")


def test_7_a_child_that_runs_too_long(tmp_path, monkeypatch):
    use_dispatch(monkeypatch, tmp_path)
    folder = corpus(tmp_path, monkeypatch, [Spec("hang.pdf", PLAIN, pages=1)])
    out = tmp_path / "receipt.json"
    assert run(folder, out, "--seconds", "1", "--seconds-per-page", "0") == 1
    message = receipt_of(out)["errors"]["hang.pdf"]
    assert "time limit" in message and "words-v2" in message


def test_8_an_exception_that_is_no_pdfacts_error(tmp_path, monkeypatch):
    use_dispatch(monkeypatch, tmp_path)
    folder = corpus(
        tmp_path,
        monkeypatch,
        [
            Spec("foreign.pdf", PLAIN, pages=1),
            Spec("foreign-open.pdf", PLAIN, pages=1),
        ],
    )
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 1
    errors = receipt_of(out)["errors"]
    assert "ValueError" in errors["foreign.pdf"] and "no PdfactsError" in errors["foreign.pdf"]
    assert "IndexError" in errors["foreign-open.pdf"]


def test_9_incomplete_and_malformed_reports_are_findings(tmp_path, monkeypatch):
    use_dispatch(monkeypatch, tmp_path)
    folder = corpus(
        tmp_path,
        monkeypatch,
        [
            Spec("empty-report.pdf", PLAIN, pages=1),
            Spec("half-entry.pdf", PLAIN, pages=1),
            Spec("broken-json.pdf", PLAIN, pages=1),
        ],
    )
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 1
    receipt = receipt_of(out)
    assert receipt["files"] == {}
    for name in ("empty-report.pdf", "half-entry.pdf", "broken-json.pdf"):
        assert "incomplete or malformed report" in receipt["errors"][name]


@pytest.mark.skipif(
    sys.platform not in ("darwin",) and not sys.platform.startswith("linux"),
    reason="needs POSIX wait4",
)
def test_10_a_peak_above_memory_after_a_normal_end_is_a_finding(tmp_path, monkeypatch):
    use_dispatch(monkeypatch, tmp_path)
    folder = corpus(tmp_path, monkeypatch, [Spec("ballast.pdf", PLAIN, pages=1)])
    out = tmp_path / "receipt.json"
    assert run(folder, out, "--memory", "180") == 1
    message = receipt_of(out)["errors"]["ballast.pdf"]
    assert "memory limit" in message


def test_11_every_selected_row_gets_one_outcome_and_all_futures_are_collected(
    tmp_path, monkeypatch
):
    use_dispatch(monkeypatch, tmp_path)
    names = ["a-good.pdf", "crash.pdf", "hang.pdf", "foreign.pdf", "empty-report.pdf"]
    # The limit is by the page: only the one that hangs gets a short one.
    specs = [Spec(n, PLAIN, pages=int(n != "hang.pdf")) for n in names]
    folder = corpus(tmp_path, monkeypatch, specs)
    out = tmp_path / "receipt.json"
    assert run(folder, out, "--seconds", "1", "--seconds-per-page", "60") == 1
    receipt = receipt_of(out)
    assert sorted(receipt["files"]) == ["a-good.pdf"]
    assert sorted(receipt["errors"]) == sorted(names[1:])
    assert set(receipt["files"]) | set(receipt["errors"]) == set(names)
    assert not (set(receipt["files"]) & set(receipt["errors"]))


def judged(*, wall: float = 0.1, errors: dict | None = None, spoil=None) -> tuple[str, object]:
    """What judge() says of a complete report of PLAIN whose child took `wall`
    of 2 seconds and whose lines-v1 gave `errors`."""
    functions = {
        name: {"digest": "1" * 64, "count": 0, "unknown": {}, "errors": {}, "seconds": 0.1}
        for name in general.ALL_FUNCTIONS
    }
    functions["lines-v1"]["errors"] = errors or {}
    sha = hashlib.sha256(PLAIN).hexdigest()
    entry = {
        "page_count": 1,
        "warnings_at_open": 0,
        "warnings": 0,
        "open_seconds": 0.1,
        "functions": functions,
    }
    if spoil is not None:
        spoil(entry)
    result = {
        "exit": 0,
        "wall": wall,
        "peak_kib": 10,
        "killed_for_time": False,
        "last_step": "inspect",
        "report": {"entry": entry, "sha256": sha},
    }
    return general.judge({"sha256": sha, "pages": "1", "expect": ""}, result, 2048, 2.0)


@pytest.mark.parametrize(
    "spoil",
    [
        lambda e: e["functions"]["words-v2"].update(digest=""),
        lambda e: e["functions"]["words-v2"].update(count=-1),
        lambda e: e["functions"]["words-v2"].pop("seconds"),
        lambda e: e.pop("open_seconds"),
        lambda e: e.update(extra=CONTENT_TEXT),
        lambda e: e["functions"]["words-v2"].update(unknown={CONTENT_TEXT: 1}),
        lambda e: e["functions"]["words-v2"].update(errors={CONTENT_TEXT: [0]}),
        lambda e: e["functions"]["words-v2"].update(errors={"ValueError": [0]}),
        lambda e: e.update(open_seconds=float("inf")),
        lambda e: e.update(open_seconds=10**400),
    ],
    ids=[
        "blank digest",
        "negative count",
        "no seconds",
        "no open seconds",
        "extra key",
        "text for a reason",
        "text for an error",
        "error of no pdfacts class",
        "endless seconds",
        "seconds beyond a float",
    ],
)
def test_12c_a_report_with_a_malformed_entry_is_a_finding(spoil):
    """Review of #194: nothing the child wrote reaches the receipt unchecked."""
    kind, reason = judged(spoil=spoil)
    assert kind == "finding" and "malformed" in reason
    assert CONTENT_TEXT not in reason


@pytest.mark.parametrize("pdfacts_error", [True, False])
def test_12d_a_whole_file_error_whose_name_is_no_class_name_is_not_quoted(pdfacts_error):
    """Review of #194: the name of the error of a file is checked before it is quoted."""
    sha = hashlib.sha256(PLAIN).hexdigest()
    report = {"error": CONTENT_TEXT, "pdfacts": pdfacts_error, "seconds": 0, "sha256": sha}
    result = {
        "exit": 0,
        "wall": 0.1,
        "peak_kib": 10,
        "killed_for_time": False,
        "last_step": "open",
        "report": report,
    }
    kind, reason = general.judge({"sha256": sha, "pages": "1", "expect": ""}, result, 2048, 2.0)
    assert kind == "finding" and "malformed" in reason
    assert CONTENT_TEXT not in reason


def test_12_a_child_that_ends_after_its_deadline_is_a_finding():
    """It finished by itself, with a valid report."""
    assert judged()[0] == "file"
    kind, reason = judged(wall=5.0)
    assert kind == "finding" and "time limit" in reason


def test_12b_an_engine_error_of_a_page_is_a_finding_and_a_damaged_page_is_not():
    assert judged(errors={"DamagedFileError": [0]})[0] == "file"
    assert judged(errors={"DamagedFileError": [1], "EngineError": [3, 4]}) == (
        "finding",
        "EngineError in lines-v1, first at 3",
    )


def test_13_only_and_empty_selections_are_refused(tmp_path, monkeypatch):
    folder = corpus(tmp_path, monkeypatch, [Spec("a.pdf", PLAIN, pages=1)])
    out = tmp_path / "receipt.json"
    assert run(folder, out, "--only", "99") == 2
    assert not out.exists()
    # A manifest with no rows selects nothing: refused with no receipt.
    empty_manifest = tmp_path / "empty.csv"
    empty_manifest.write_text(",".join(COLUMNS) + "\n", encoding="utf-8")
    assert run(folder, out, "--manifest", str(empty_manifest)) == 2
    assert not out.exists()
