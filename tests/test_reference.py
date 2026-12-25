"""docs/reference.md is what tools/reference.py writes, and the docstrings it is
written from say what a caller needs (#209)."""

from __future__ import annotations

import ast
import dataclasses
import enum
import importlib.util
import inspect
import re
from pathlib import Path

import pytest

import pdfacts

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("reference", ROOT / "tools" / "reference.py")
reference = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reference)

EXPORTED = [getattr(pdfacts, name) for name in pdfacts.__all__ if name != "__version__"]
FACTS = [kind for kind in EXPORTED if dataclasses.is_dataclass(kind)]


def test_the_file_is_what_the_tool_writes():
    written = reference.FILE.read_text(encoding="utf-8")
    assert written == reference.reference(), "run: uv run python tools/reference.py"


def test_every_exported_name_stands_in_one_section():
    listed = [name for names in reference.SECTIONS.values() for name in names]
    assert sorted(listed) == sorted(pdfacts.__all__)


def test_the_typed_wheel_caller_calls_every_exported_function():
    caller = ROOT / "tests" / "typing" / "caller.py"
    tree = ast.parse(caller.read_text(encoding="utf-8"))
    called = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "pdfacts"
    }
    functions = {name for name in pdfacts.__all__ if inspect.isfunction(getattr(pdfacts, name))}
    missing = functions - called
    assert not missing, f"Add calls to {sorted(missing)} in tests/typing/caller.py"


def test_the_exported_names_are_sorted():
    # #272: a name is found, and a new one placed, without reading the list.
    assert pdfacts.__all__ == sorted(pdfacts.__all__)


def test_the_tool_refuses_a_name_without_a_section(monkeypatch):
    monkeypatch.setattr(pdfacts, "Novel", pdfacts.Point, raising=False)
    monkeypatch.setattr(pdfacts, "__all__", [*pdfacts.__all__, "Novel"])
    with pytest.raises(SystemExit, match="Novel"):
        reference.main(["--check"])


def test_a_class_says_which_fields_are_given_by_name():
    shown = {name: reference._shape(name, getattr(pdfacts, name)) for name in ("Limits", "Point")}
    assert shown["Limits"].splitlines()[1] == "    _: KW_ONLY"
    assert "KW_ONLY" not in shown["Point"]


@pytest.mark.parametrize("kind", FACTS, ids=lambda kind: kind.__name__)
def test_the_docstring_of_a_fact_names_every_field(kind):
    """As `name`, in the list of its class or, for an inherited field, of the class it is from."""
    named: set[str] = set()
    for one in kind.__mro__:
        for line in re.findall(r"^- ((?:`\w+`(?:, )?)+):", inspect.getdoc(one) or "", re.M):
            named.update(re.findall(r"`(\w+)`", line))
    assert {field.name for field in dataclasses.fields(kind)} <= named


@pytest.mark.parametrize("value", EXPORTED, ids=lambda value: value.__name__)
def test_every_name_and_public_member_has_a_docstring_of_its_own(value):
    assert (value.__doc__ or "").strip()
    assert not value.__doc__.startswith(f"{value.__name__}("), "the one dataclass makes up"
    if inspect.isclass(value) and not issubclass(value, enum.Enum):
        for name, member in vars(value).items():
            if name.startswith("_") or not (
                inspect.isfunction(member) or isinstance(member, property)
            ):
                continue
            assert (member.__doc__ or "").strip(), name
