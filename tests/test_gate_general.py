"""The general-corpus gate: what one file's reading records, and when the
parent calls it a finding.

The gate (bench/gates/general.py) reads every file in a process of its own
with a time and a memory limit. Files are built with the byte-level builder;
the numbers expected are what was written. The three behaviours the gate
must catch -- a child that crashes, one that runs too long, and an exception
that is no PdfactsError -- are driven through the real parent over a stand-in
child, and the running-too-long case through the real child over a file
whose form draws itself, which the engine does not finish reading.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pdfacts
from pdfacts import Rect, Unknown, UnknownReason

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench" / "gates"))

import general  # noqa: E402

from synthetic.builder import build, stream  # noqa: E402
from synthetic.cases import TEXT_DESCRIPTOR, TEXT_FONT  # noqa: E402
from synthetic.encryption import encrypt  # noqa: E402

# One page of 400 x 300 with the text "hello world" at one text object: two
# words of one line, the numbers taken from how the file is written.
LINK = (
    b"<< /Type /Annot /Subtype /Link /Rect [10 20 110 40] /F 4 /Contents (a note)"
    b" /C [0.5 0.5 0.5] /AP << /N 8 0 R >> >>"
)


def page_file(annots: bytes, objects=None) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: stream(b"BT /F1 10 Tf 100 200 Td (hello world) Tj ET"),
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 3 0 R"
            b" /Resources << /Font << /F1 5 0 R >> >>" + annots,
            5: TEXT_FONT + b" >>",
            6: TEXT_DESCRIPTOR,
            **(objects or {}),
        },
        1,
    )


ANNOTATED = page_file(b" /Annots [7 0 R] >>", {7: LINK, 8: stream(b"q Q")})
PLAIN = page_file(b" >>")
# /MediaBox a name: the engines read the box differently.
BAD_BOX = page_file(b" /MediaBox left >>")
# A crop box with no area: reading the page raises DamagedFileError.
FLAT_BOX = page_file(b" /MediaBox [0 0 400 300] /CropBox [10 10 10 60]")
# A form that draws itself twice: the engine does not finish reading it.
HANGING = build(
    {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        3: stream(b"q /Im0 Do Q"),
        4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 3 0 R"
        b" /Resources << /XObject << /Im0 5 0 R >> >> >>",
        5: stream(
            b"q /Im0 Do Q /Im0 Do Q",
            b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
            b" /Resources << /XObject << /Im0 5 0 R >> >>",
        ),
    },
    1,
)
DAMAGED = b"%PDF-1.7\nnothing"
PROTECTED = encrypt(PLAIN, user="p", owner="o")
FUNCTIONS = general.FUNCTION_ORDER[1:]  # open names no facts of its own


def test_1_the_entry_of_a_file():
    entry = general.read_document(ANNOTATED, None)
    assert entry["page_count"] == 1
    assert entry["warnings"] == 0
    assert entry["open_seconds"] >= 0
    assert set(FUNCTIONS) <= set(entry)
    for name in FUNCTIONS:
        assert re.fullmatch(r"[0-9a-f]{64}", entry[name]), name
        assert entry[f"{name}_seconds"] >= 0
    assert entry["fields_count"] == 0
    assert entry["annotations_count"] == 1
    assert entry["glyphs-v1_count"] == 11  # the two words of one line
    assert entry["words-v1_count"] == 2
    assert entry["words-v3_count"] == 2  # every glyph upright: V3 as V2
    written = json.dumps(entry)
    assert "hello" not in written  # no text of a document


def test_2_a_password_is_given_to_open():
    entry = general.read_document(PROTECTED, "p")
    assert entry["page_count"] == 1


def test_3_a_page_whose_box_the_engines_read_differently():
    entry = general.read_document(BAD_BOX, None)
    # A name is no media box: the value is unknown, by its reason and detail.
    assert entry["geometry_pages_unknown"] == {}
    assert sum(entry["geometry_unknown"].values()) == 1
    assert "engines-disagree" in next(iter(entry["geometry_unknown"]))
    assert entry["pages_unknown"] == [0]  # the page whose user unit is unknown


def test_3b_a_page_that_cannot_be_read():
    """A page whose reading raises stops that page alone: the error is
    counted, the function carries on."""

    class BrokenPages:
        def __len__(self) -> int:
            return 2

        def __getitem__(self, index: int):
            if index == 0:
                raise pdfacts.DamagedFileError(detail="a test damage")
            return SimpleNamespace(
                index=index,
                geometry=SimpleNamespace(
                    index=index, visible_box=Rect(0, 0, 400, 300), rotation=0, user_unit=1.0
                ),
            )

    document = SimpleNamespace(page_count=2, pages=BrokenPages())
    facts = general._page_facts(document, lambda d, i: ())
    assert facts["page_errors"] == {"DamagedFileError": 1}
    assert facts["pages_known"] == 1
    assert general._geometry(document)["page_errors"] == {"DamagedFileError": 1}
    assert general._geometry(document)["pages_known"] == 1


def test_3c_a_page_whose_count_the_engines_differ_on():
    entry = general.read_document(FLAT_BOX, None)
    # A crop box with no area: QPDF finds no page where PDFium finds one.
    reason = "engines-disagree PDFium counts 1 pages, QPDF 0"
    assert entry["paths_pages_unknown"] == {reason: 1}
    assert entry["glyphs-v1_pages_known"] == 1  # PDFium's text is read all the same


def corpus(tmp_path, monkeypatch, files: dict[str, bytes], passwords=None) -> Path:
    """`files` in a folder, and a general.csv that lists them, ids 01, 02, ...;
    `passwords` gives the password column of a file."""
    folder = tmp_path / "corpus"
    folder.mkdir()
    manifest = tmp_path / "general.csv"
    with manifest.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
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
            ]
        )
        for number, (name, data) in enumerate(files.items(), 1):
            (folder / name).write_bytes(data)
            writer.writerow(
                [
                    f"{number:02d}",
                    "test",
                    name,
                    name,
                    str(len(data)),
                    hashlib.sha256(data).hexdigest(),
                    "https://forms.example/" + name,
                    "verified",
                    "2026-12-23",
                    "a test licence",
                    "https://forms.example/licence",
                    (passwords or {}).get(name, ""),
                ]
            )
    monkeypatch.setattr(general, "MANIFEST", manifest)
    return folder


def run(folder: Path, out: Path, *more: str) -> int:
    return general.main(["--commit", "0" * 40, "--out", str(out), "--corpus", str(folder), *more])


def the_receipt(out: Path) -> dict:
    return json.loads(out.read_text(encoding="utf-8"))


def test_5_the_run_of_a_corpus(tmp_path, monkeypatch, capsys):
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": ANNOTATED, "b.pdf": PLAIN})
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 0
    printed = capsys.readouterr().out
    assert "ok a.pdf 1 pages, 0 page facts unknown" in printed
    receipt = the_receipt(out)
    assert receipt["gate"] == "general"
    assert receipt["partial"] is False
    assert receipt["errors"] == {}
    assert receipt["findings"] == {}
    assert sorted(receipt["files"]) == ["a.pdf", "b.pdf"]
    assert receipt["environment"]["engine_info"]["font_policy"] == "embedded-only"
    assert receipt["limits"] == {"seconds": 60.0, "memory_mib": 2048}


def test_6_a_password_error_is_no_finding(tmp_path, monkeypatch):
    """A file protected with a user password and none published:
    PasswordRequiredError is the expected result, recorded, and the run
    still passes."""
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": PROTECTED})
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 0
    receipt = the_receipt(out)
    assert receipt["errors"] == {"a.pdf": "PasswordRequiredError"}
    assert receipt["findings"] == {}


def test_7_a_published_password_is_used(tmp_path, monkeypatch):
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": PROTECTED}, passwords={"a.pdf": "p"})
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 0
    receipt = the_receipt(out)
    assert receipt["errors"] == {}
    assert receipt["files"]["a.pdf"]["page_count"] == 1


def test_8_an_open_refused(tmp_path, monkeypatch):
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": DAMAGED})
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 0
    receipt = the_receipt(out)
    assert receipt["errors"] == {"a.pdf": "DamagedFileError"}


def test_9_a_foreign_exception_is_a_finding(tmp_path, monkeypatch, capfd):
    """A child that raises what is no PdfactsError: the child reports it, and
    the parent records it as a finding."""
    file = tmp_path / "one.pdf"
    file.write_bytes(PLAIN)
    out = tmp_path / "child.json"

    def explode(data, password, **rest):
        raise RuntimeError("something broke")

    monkeypatch.setattr(pdfacts, "glyphs", explode)
    assert general.child_main(["--file", str(file), "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report == {"error": {"type": "RuntimeError", "pdfacts": False}}
    assert "RuntimeError" in capfd.readouterr().err

    script = tmp_path / "foreign.py"
    script.write_text(
        "import json, sys\n"
        "open(sys.argv[1], 'w').write("
        "json.dumps({'error': {'type': 'RuntimeError', 'pdfacts': False}}))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(general, "child_argv", _child_from(str(script)))
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": PLAIN})
    receipt_out = tmp_path / "receipt.json"
    assert run(folder, receipt_out) == 1
    receipt = the_receipt(receipt_out)
    assert receipt["errors"] == {"a.pdf": "RuntimeError"}
    assert receipt["findings"] == {"a.pdf": "not a PdfactsError"}


def _child_from(script: str):
    """A stand-in child: its command replaces the real one."""

    def command(path: Path, password: str, out: Path, memory: int) -> list[str]:
        return [sys.executable, "-I", script, str(out), str(path)]

    return command


CRASHING = "import sys\nsys.exit(9)\n"
HANGING_CHILD = "import time\ntime.sleep(30)\n"


def test_10_a_child_that_crashes(tmp_path, monkeypatch):
    script = tmp_path / "crash.py"
    script.write_text(CRASHING, encoding="utf-8")
    monkeypatch.setattr(general, "child_argv", _child_from(str(script)))
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": PLAIN})
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 1
    receipt = the_receipt(out)
    assert receipt["errors"] == {"a.pdf": "crashed (exit 9)"}
    assert receipt["findings"] == {"a.pdf": "crashed"}


def test_11_a_child_that_runs_too_long(tmp_path, monkeypatch):
    """The real child over the file whose form draws itself: it reads no
    further and is killed at the wall time limit."""
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": HANGING})
    out = tmp_path / "receipt.json"
    assert run(folder, out, "--seconds", "3") == 1
    receipt = the_receipt(out)
    assert receipt["errors"]["a.pdf"].startswith("time limit (")
    assert receipt["findings"] == {"a.pdf": "time limit"}


def test_12_a_child_over_the_memory_limit(tmp_path, monkeypatch):
    """A child whose resident size passes the limit is killed: a finding."""
    script = tmp_path / "grow.py"
    script.write_text(
        "import json, sys, time\n"
        "ballast = bytearray(400 * 1024 * 1024)\n"
        "time.sleep(0.2)\n"
        "open(sys.argv[1], 'w').write(json.dumps({'entry': {'page_count': 1}}))\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(general, "child_argv", _child_from(str(script)))
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": PLAIN})
    out = tmp_path / "receipt.json"
    assert run(folder, out, "--memory", "200") == 1
    receipt = the_receipt(out)
    assert receipt["errors"]["a.pdf"].startswith("memory limit (peak ")
    assert receipt["findings"] == {"a.pdf": "memory limit"}


def test_13_a_child_that_writes_no_report(tmp_path, monkeypatch):
    """The child exited 0 but wrote nothing: no report, a crash."""
    script = tmp_path / "silent.py"
    script.write_text("import sys\n", encoding="utf-8")
    monkeypatch.setattr(general, "child_argv", _child_from(str(script)))
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": PLAIN})
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 1
    assert the_receipt(out)["findings"] == {"a.pdf": "crashed"}


def test_14_only_the_files_named(tmp_path, monkeypatch):
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": PLAIN, "b.pdf": ANNOTATED})
    out = tmp_path / "receipt.json"
    assert run(folder, out, "--only", "02") == 0
    receipt = the_receipt(out)
    assert sorted(receipt["files"]) == ["b.pdf"]
    assert receipt["partial"] is True


def test_15_a_run_refused(tmp_path, monkeypatch):
    folder = corpus(tmp_path, monkeypatch, {"a.pdf": PLAIN}, passwords={"a.pdf": "p"})
    # The file's bytes are not the ones listed: the run is refused.
    (folder / "a.pdf").write_bytes(b"other")
    out = tmp_path / "receipt.json"
    assert run(folder, out) == 2
    assert not out.exists()
    # An id not listed is refused as well.
    assert run(folder, out, "--only", "99") == 2


def test_16_the_digest_tells_facts_apart():
    """Two pages that differ in one value differ in their digests."""
    first = general.read_document(ANNOTATED, None)
    second = general.read_document(PLAIN, None)
    assert first["annotations"] != second["annotations"]
    assert first["glyphs-v2"] == second["glyphs-v2"]

    # A function that raised digests to the empty string.
    def refused():
        raise pdfacts.ClosedError()

    slot: dict = {}
    assert general._timed(slot, "fields", refused) is None
    assert slot["fields"] == ""
    assert slot["fields_error"] == "ClosedError"
    assert slot["fields_seconds"] >= 0
    # An unknown value is digested by its reason and its detail.
    reader = general._Reader()
    reader.put(Unknown(UnknownReason.INVALID, "a"))
    other = general._Reader()
    other.put(Unknown(UnknownReason.INVALID, "b"))
    assert reader.digest.hexdigest() != other.digest.hexdigest()
    assert reader.unknown == {"invalid-in-file a": 1}
