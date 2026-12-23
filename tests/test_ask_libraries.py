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
        ({"refused": "Error"}, "Ada", "refused"),
        ({"no interface": True}, "Ada", "no interface"),
        ({"broken": "exit status 1"}, "Ada", "broken"),
    ],
)
def test_an_answer_is_judged_against_the_construction(said, answer, judgement):
    assert asking.judge(said, answer, 0.1, known=True) == judgement


@pytest.mark.parametrize(
    ("said", "judgement"),
    [
        ({"refused": "password"}, "right"),
        ({"value": "ABC"}, "wrong"),
        ({"value": ""}, "absent"),
        ({"no interface": True}, "no interface"),
        ({"broken": "exit status 1"}, "broken"),
    ],
)
def test_where_the_file_does_not_say_only_a_refusal_is_right(said, judgement):
    assert asking.judge(said, cases.NOT_KNOWN, 0, known=False) == judgement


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


def adapter(tmp_path: Path, body: str) -> dict:
    """What an adapter with the questions `body` prints for the case "asked"."""
    script = tmp_path / "library_.py"
    script.write_text(f"from asking import LowLevel, NotSaid, answer\n{body}\n", encoding="utf-8")
    ran = subprocess.run(
        [sys.executable, str(script), "asked", "unused.pdf"],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(LIBRARIES / "adapters")},
    )
    if ran.returncode:
        return {"exit status": ran.returncode}
    return json.loads(ran.stdout.splitlines()[-1])


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ("answer({'asked': lambda path: path}, {})", {"value": "unused.pdf"}),
        ("answer({}, {})", {"no interface": True}),
        ("answer({}, {'asked': 'why'})", {"no interface": True, "note": "why"}),
        ("answer({'asked': LowLevel(lambda path: 1)}, {})", {"value": 1, "low level": True}),
        (
            "def ask(path):\n    raise NotSaid('why')\nanswer({'asked': ask}, {})",
            {"refused": "NotSaid: why"},
        ),
        ("answer({'asked': lambda path: path.gone}, {})", {"exit status": 1}),
        ("answer({'asked': lambda path: path()}, {})", {"exit status": 1}),
    ],
)
def test_an_adapter_answers_in_the_agreed_form(tmp_path, body, said):
    assert adapter(tmp_path, body) == said


@pytest.fixture
def this_environment(monkeypatch):
    """The adapters run in the environment of the tests."""
    monkeypatch.setattr(asking, "python_of", lambda name: Path(sys.executable))


@pytest.mark.parametrize("name", CASES)
def test_the_adapter_of_pdfacts_has_an_answer_for_every_case(tmp_path, this_environment, name):
    """An adapter that broke is not an answer. What pdfacts answers is judged by ask_libraries.py; the
    facts themselves have tests of their own."""
    file = tmp_path / "case.pdf"
    file.write_bytes(CASES[name].data)
    assert "broken" not in asking.ask("pdfacts V2", name, file)


def test_an_adapter_that_fails_is_reported_as_broken(tmp_path, this_environment, monkeypatch):
    monkeypatch.setitem(asking.COLUMNS, "gone", ("gone", None))
    assert asking.ask("gone", "words-space", tmp_path / "case.pdf")["broken"].startswith(
        "exit status 2"
    )
