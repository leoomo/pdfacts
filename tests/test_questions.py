"""The blocks of docs/questions.md and the scripts of examples/, run as written.

The file they read is the one of test_readme_examples.py; what they print is
compared with what it was built from.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import pdfacts
from synthetic.builder import build, stream, truncate
from synthetic.encryption import encrypt
from test_readme_examples import DATA, OBJECTS, PAGE, TEXT, TURNED, continued

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = (ROOT / "docs" / "questions.md").read_text(encoding="utf-8")
BLOCKS = re.findall(r"^```python\n(.*?)^```$", QUESTIONS, flags=re.DOTALL | re.MULTILINE)
WORDS = [*TEXT.split(), TURNED]

# A picture alone, a picture with invisible text, and text without a font.
SCAN = build({**OBJECTS, 4: stream(b"q 200 0 0 100 0 0 cm /Im Do Q")}, 1)
LAYER = build({**OBJECTS, 4: stream(b"/Im Do BT 3 Tr /F1 10 Tf 20 60 Td (ab) Tj ET")}, 1)
NO_FONT = build({**OBJECTS, 4: stream(b"BT (ab) Tj ET")}, 1)

RUNS = [
    ("line.text", DATA, f"{TEXT}\n{TURNED}\n"),
    ("the page is not known:", DATA, "".join(f"{word}\n" for word in WORDS)),
    (
        "the page is not known:",
        NO_FONT,
        "the page is not known: invalid-in-file"
        " the content shows text before Tf or gs sets a font\n",
    ),
    # The page is shown turned by 180 degrees: its lower left corner is at the
    # upper right.
    ("geometry.to_display.apply", DATA, f"{float(PAGE[2])} 0.0 1.0\n"),
    ("a password is needed", DATA, "1 None\n"),
    ("a password is needed", encrypt(DATA, user="user", owner="owner"), "a password is needed\n"),
    ("a picture alone", SCAN, "a picture alone\n"),
    ("a picture alone", LAYER, "2 of 2 invisible\n"),
    ("a picture alone", DATA, f"0 of {len(TEXT + TURNED)} invisible\n"),
]


def block_with(line: str) -> str:
    (block,) = [block for block in BLOCKS if line in block]
    return block


def test_every_block_has_its_test():
    assert {block_with(line) for line, _, _ in RUNS} == set(BLOCKS)


@pytest.mark.parametrize(("line", "data", "expected"), RUNS, ids=range(len(RUNS)))
def test_a_block_prints_what_the_file_was_built_from(line, data, expected, capsys):
    continued(block_with(line), data)
    assert capsys.readouterr().out == expected


def test_the_block_on_files_that_do_not_open(capsys):
    cut = truncate(DATA, before=b"xref")
    continued(block_with("a password is needed"), cut)
    assert capsys.readouterr().out.startswith("damaged: ")
    continued(block_with("a password is needed"), encrypt(DATA, user="", owner="owner"))
    assert capsys.readouterr().out.startswith("1 Encryption(")


def test_every_link_leads_somewhere():
    links = re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", QUESTIONS)
    assert links
    assert [link for link in links if not (ROOT / "docs" / link).exists()] == []


EXAMPLE = ROOT / "examples" / "read_untrusted.py"


def example(path: Path, script: Path = EXAMPLE) -> dict:
    done = subprocess.run(
        [sys.executable, script, path], capture_output=True, text=True, check=True, timeout=100
    )
    return json.loads(done.stdout)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (DATA, {"pages": [{"words": WORDS, "unreadable": 0}]}),
        (NO_FONT, {"pages": [{"unknown": "invalid-in-file"}]}),
        (b"no PDF", {"error": "NotPdfError"}),
    ],
    ids=["read", "unknown", "no PDF"],
)
def test_a_file_from_a_stranger(data, expected, tmp_path):
    (tmp_path / "file.pdf").write_bytes(data)
    assert example(tmp_path / "file.pdf") == expected


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("os.kill(os.getpid(), 11)", "ended with status -11"),
        ("print('{'); sys.exit(1)", "ended with status 1"),
        ("time.sleep(60)", "took longer than 3 seconds"),
    ],
)
def test_a_child_that_does_not_end_well_gives_nothing(body, error, tmp_path):
    text = EXAMPLE.read_text(encoding="utf-8").replace("SECONDS = 60", "SECONDS = 3")
    text = text.replace(
        "    limits = pdfacts.Limits(", f"    import os, time; {body}\n    limits = dict("
    )
    (tmp_path / "script.py").write_text(text, encoding="utf-8")
    (tmp_path / "file.pdf").write_bytes(DATA)
    assert example(tmp_path / "file.pdf", tmp_path / "script.py") == {"error": error}


def test_what_the_text_says_of_turned_text():
    """The page of DATA is shown upside down: no text of it is upright."""
    with pdfacts.open(DATA) as document:
        for rules in ("v1", "v2"):
            assert pdfacts.glyphs(document, 0, rules=rules)
            assert pdfacts.words(document, 0, rules=rules) == ()
        assert pdfacts.words(document, 0) == pdfacts.words(document, 0, rules="v1")
