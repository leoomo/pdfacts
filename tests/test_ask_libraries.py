"""bench/libraries: the judging, the runner and the adapter of pdfacts.

The other libraries are not installed here; their adapters run with ask_libraries.py only.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

LIBRARIES = Path(__file__).resolve().parents[1] / "bench" / "libraries"
sys.path.insert(0, str(LIBRARIES))

import ask_libraries as asking  # noqa: E402
import library_cases as cases  # noqa: E402

CASES = {case.name: case for case in cases.cases()}


@pytest.mark.parametrize(
    ("said", "answer", "judgement"),
    [
        ({"value": 6.0}, 6, "right"),
        ({"value": 6.2}, 6, "wrong"),
        ({"value": True}, 1, "wrong"),
        ({"value": [[1, 2], [3, 4.05]]}, [[1, 2], [3, 4]], "right"),
        ({"value": [[1, 2]]}, [[1, 2], [3, 4]], "wrong"),
        ({"value": ["Hello"]}, ["Hello", "world"], "wrong"),
        ({"value": ["world", "Hello"]}, ["Hello", "world"], "wrong"),
        ({"value": "1"}, 1, "wrong"),
        ({"value": 0}, 6, "wrong"),
        ({"value": None}, "Ada", "absent"),
        ({"value": ""}, "Ada", "absent"),
        ({"value": " \n"}, "Ada", "absent"),
        ({"value": []}, ["Hello"], "absent"),
        ({"refused": "error"}, "Ada", "refused"),
        ({"no interface": True}, "Ada", "no interface"),
        ({"broken": "exit status 1"}, "Ada", "broken"),
    ],
)
def test_an_answer_is_judged_against_the_construction(said, answer, judgement):
    assert asking.judge(said, answer, 0.1) == judgement


@pytest.mark.parametrize("reason", list(cases.Refusal))
def test_where_a_refusal_is_right_it_has_to_give_that_reason(reason):
    judged = {
        said: asking.judge({"refused": said, "why": ""}, reason, 0)
        for said in ("password", "not known", "error")
    }
    assert judged == {
        said: "right" if said == reason else "refused"
        for said in ("password", "not known", "error")
    }
    assert asking.judge({"value": "ABC"}, reason, 0) == "wrong"
    assert asking.judge({"value": reason.value}, reason, 0) == "wrong"
    assert asking.judge({"value": ""}, reason, 0) == "absent"
    assert asking.judge({"no interface": True}, reason, 0) == "no interface"


@pytest.mark.parametrize(
    ("said", "good"),
    [
        ({"value": None}, True),
        ({"refused": "password", "why": ""}, True),
        ({"no interface": True, "note": "why"}, True),
        ({}, False),
        ([], False),
        ({"value": 1, "refused": "error"}, False),
        ({"refused": False}, False),
        ({"no interface": False}, False),
        ({"refused": "not known"}, False),
        ({"refused": "password", "why": None}, False),
        ({"value": 1, "low level": True}, True),
        ({"value": 1, "low level": "no"}, False),
    ],
)
def test_an_answer_holds_one_outcome(said, good):
    assert asking.well_formed(said) is good


def test_every_case_has_a_name_of_its_own_and_builds_the_same_file_again():
    assert len(CASES) == len(cases.cases())
    again = {case.name: case.data for case in cases.cases()}
    # The two encrypted files hold random salts.
    encrypted = {"file-no-password", "file-empty-password"}
    assert {name for name in CASES if again[name] != CASES[name].data} <= encrypted


def test_the_table_marks_a_low_level_answer():
    results = {
        column: {"said": {"value": 1}, "judgement": "right"} for column in list(asking.COLUMNS)[1:]
    }
    first = next(iter(asking.COLUMNS))
    results[first] = {"said": {"value": 1, "low level": True}, "judgement": "right"}
    lines = asking.table({"cases": [{"question": "the question", "results": results}]}).splitlines()
    assert lines[0].count("|") == lines[1].count("|") == lines[2].count("|")
    assert lines[2].startswith("| the question | right* | right | ")


def adapter(tmp_path: Path, body: str, file: str = "case.pdf") -> dict:
    """What an adapter that defines `asked` with `body` says for the case "asked"."""
    (tmp_path / "asking.py").write_bytes((LIBRARIES / "adapters" / "asking.py").read_bytes())
    script = tmp_path / "library_.py"
    script.write_text(
        "from asking import Failed, LowLevel, NeedsPassword, NotKnown, answer\n"
        f"{body}\n"
        "answer({'asked': asked}, {'asked': 'a note'}, (ZeroDivisionError,))\n",
        encoding="utf-8",
    )
    (tmp_path / "case.pdf").write_bytes(b"x")
    ran = subprocess.run(
        [sys.executable, "-E", "-s", str(script), "asked", str(tmp_path / file)],
        capture_output=True,
        text=True,
    )
    if ran.returncode:
        return {"exit status": ran.returncode}
    said = json.loads(ran.stdout.splitlines()[-1])
    assert said.pop("note") == "a note"
    return said


def raising(error: str) -> str:
    return f"def asked(path):\n    raise {error}"


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ("def asked(path): return [1]", {"value": [1]}),
        ("asked = None", {"no interface": True}),
        ("asked = LowLevel(lambda path: 1)", {"value": 1, "low level": True}),
        (raising("NeedsPassword('a')"), {"refused": "password", "why": "NeedsPassword: a"}),
        (raising("NotKnown('a')"), {"refused": "not known", "why": "NotKnown: a"}),
        (raising("Failed('a')"), {"refused": "error", "why": "Failed: a"}),
        (raising("ZeroDivisionError('a')"), {"refused": "error", "why": "ZeroDivisionError: a"}),
    ],
)
def test_an_adapter_answers_in_the_agreed_form(tmp_path, body, said):
    assert adapter(tmp_path, body) == said


@pytest.mark.parametrize(
    "error", ["KeyError", "IndexError", "ValueError", "StopIteration", "TypeError", "OSError"]
)
def test_an_error_the_adapter_did_not_name_is_no_answer(tmp_path, error):
    assert adapter(tmp_path, raising(error)) == {"exit status": 1}


def test_a_file_that_is_not_there_is_no_answer(tmp_path):
    assert adapter(tmp_path, raising("NotKnown"), file="gone.pdf") == {"exit status": 1}


@pytest.fixture
def this_environment(monkeypatch):
    """The adapters run in the environment of the tests."""
    monkeypatch.setattr(asking, "python_of", lambda name: Path(sys.executable))


@pytest.mark.parametrize("name", CASES)
def test_the_adapter_of_pdfacts_has_an_answer_for_every_case(tmp_path, this_environment, name):
    """An adapter that broke is not an answer. ask_libraries.py judges what pdfacts answers;
    the facts themselves have tests of their own."""
    file = tmp_path / "case.pdf"
    file.write_bytes(CASES[name].data)
    assert "broken" not in asking.ask("pdfacts V2", name, file)


def test_an_adapter_that_ends_with_an_error_is_broken(tmp_path, this_environment):
    said = asking.ask("pdfacts V2", "file-no-password", tmp_path / "gone.pdf")
    assert said["broken"].startswith("exit status 1")


def test_the_environment_of_the_caller_does_not_reach_an_adapter(
    tmp_path, this_environment, monkeypatch
):
    """A pdfacts elsewhere on PYTHONPATH would answer in place of the one installed."""
    (tmp_path / "pdfacts.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    file = tmp_path / "case.pdf"
    file.write_bytes(CASES["words-space"].data)
    assert asking.ask("pdfacts V2", "words-space", file)["value"] == ["Hello", "world"]


@pytest.mark.parametrize("rules", ["V1", "V2", "V3"])
def test_a_page_that_cannot_be_read_is_not_an_unknown_letter(tmp_path, this_environment, rules):
    """The font says what its codes are; it is the page that QPDF warns of."""
    file = tmp_path / "case.pdf"
    content = b"BT /F1 10 Tf 50 100 Td (ABC) Tj ET"
    file.write_bytes(cases.page(content, entries=b"/PieceInfo <ZZ>"))
    said = asking.ask(f"pdfacts {rules}", "text-no-unicode", file)
    if rules == "V1":  # read by PDFium alone
        assert said == {"value": "ABC"}
    else:
        assert said["refused"] == "error"


@pytest.mark.parametrize(
    ("case", "function"),
    [
        ("text-no-unicode", "FPDFText_HasUnicodeMapError"),
        ("text-invisible", "FPDFTextObj_GetTextRenderMode"),
    ],
)
def test_a_status_of_failure_is_no_value(tmp_path, case, function):
    """Both functions return -1 where they fail."""
    file = tmp_path / "case.pdf"
    file.write_bytes(CASES[case].data)
    adapters = LIBRARIES / "adapters"
    code = (
        "import runpy, sys, pypdfium2.raw as c\n"
        f"c.{function} = lambda *arguments: -1\n"
        f"sys.path.insert(0, {str(adapters)!r})\n"
        f"sys.argv = ['', {case!r}, {str(file)!r}]\n"
        f"runpy.run_path({str(adapters / 'pypdfium2_.py')!r})\n"
    )
    ran = subprocess.run(
        [sys.executable, "-E", "-s", "-c", code], capture_output=True, text=True, check=True
    )
    said = json.loads(ran.stdout.splitlines()[-1])
    assert said["refused"] == "error" and function in said["why"]
