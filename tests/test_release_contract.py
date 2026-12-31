"""Rule 7. The expectations in release/ are read-only during tests."""

import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import pytest

import pdfacts as p
from pdfacts.text.layout import words_and_lines
from release_contract import differences, surface
from synthetic.builder import build

FIXTURE = Path(__file__).with_name("release")


def original(x: int, y: str = "") -> int | None: ...


def wider(x: int | str, y: str = "", *, extra: int = 2) -> int: ...


def renamed(z: int, y: str = "") -> int: ...


def required(x: int, y: str = "", *, z: int) -> int: ...


def reordered(y: str, x: int) -> int: ...


def positional(x: int, /, y: str = "") -> int: ...


def keyword(*, x: int, y: str = "") -> int: ...


def changed(x: int, y: str = "z") -> int: ...


def narrowed(x: str, y: str = "") -> int: ...


def broader(x: int, y: str = "") -> int | str | None: ...


@pytest.mark.parametrize(
    "after", [renamed, required, reordered, positional, keyword, changed, narrowed, broader]
)
def test_bad_calls(after):
    assert differences(surface({"f": original}), surface({"f": after}))


def test_growth_and_output_only_constructors():
    @dataclass
    class Result:
        a: int

    @dataclass
    class Larger:
        a: int
        b: str

    class Old(Exception):
        detail: str

    class New(Old):
        def __init__(self, x: int): ...

    before = {"f": original, "Fact": Result, "E": Old, "Kinds": Enum("Kinds", {"A": 1})}
    after = {
        "f": wider,
        "Fact": Larger,
        "E": New,
        "Kinds": Enum("Kinds", {"A": 1, "B": 2}),
        "added": wider,
    }
    assert not differences(surface(before), surface(after))
    for key, value in [("Fact", object), ("E", Exception), ("Kinds", Enum("Kinds", {"A": 2}))]:
        assert differences(surface(before), surface({**after, key: value}))
    assert differences(surface(before), surface({}))
    assert differences(surface({"E": New}), surface({"E": Exception}))


def test_reference_identity_growth():
    @dataclass(frozen=True)
    class Plain:
        n: int

    @dataclass(frozen=True)
    class Compatible(Plain):
        extra: int = field(default=0, compare=False)

    @dataclass(frozen=True)
    class Broken(Plain):
        extra: int = 0

    before = surface({"ObjectRef": Plain})
    assert not differences(before, surface({"ObjectRef": Compatible}))
    assert differences(before, surface({"ObjectRef": Broken}))
    stored = p.FieldRef(object_number=42, generation=1, path=None)
    assert {stored: "field"}[p.FieldRef(object_number=42, generation=1, path=None)] == "field"


def test_released_surface():
    frozen = json.loads((FIXTURE / "v0.6.0.json").read_text())
    current = surface({k: getattr(p, k) for k in p.__all__})
    # #667 widened the constructor only. Keep the release file unchanged.
    ceiling = next(r for r in frozen["Fill()"]["parameters"] if r["name"] == "max_auto_size")
    assert ceiling["type"] == ["float", "NoneType"]
    ceiling["type"] = ["Real", "float", "NoneType"]
    errors = differences(frozen, current)
    assert not errors, errors


@pytest.mark.parametrize("rules", [p.TextRules.V1, p.TextRules.V2, p.TextRules.V3])
def test_fixed_glyph_groups(rules):
    glyphs = []
    for i, (x, y) in enumerate([(0, 20), (5, 20), (13, 20), (0, 0)]):
        ref = p.GlyphRef(
            page_index=0, glyph_index=i, rules=p.TextRules.V2 if rules == p.TextRules.V3 else rules
        )
        quad = p.Quad(
            p.Point(x, y - 2), p.Point(x + 5, y - 2), p.Point(x + 5, y + 8), p.Point(x, y + 8)
        )
        glyphs.append(
            p.Glyph(
                ref=ref,
                text="ABCD"[i],
                origin=p.Point(x, y),
                direction=0.0,
                size=10.0,
                quad=quad,
                upright=True,
                render_mode=0,
                hyphen=False,
            )
        )
    words, lines = words_and_lines(0, glyphs, rules)
    assert [w.glyphs for w in words] == [(0, 1), (2,), (3,)]
    assert [line.words for line in lines] == [(0, 1), (2,)]


def test_released_strings_and_errors():
    for mode in ("strict", "compatible", "static"):
        assert p.FlattenForms(mode=mode).mode == mode
    assert p.FlattenForms().mode == "strict"
    p.configure(font_policy="embedded-only")
    prior = json.loads((FIXTURE / "v0.6.0.json").read_text())
    for name, row in prior.items():
        if name.startswith("Capability."):
            p.require(row["enum"])
        if name.startswith("UnknownReason."):
            assert p.Unknown(row["enum"]).reason is p.UnknownReason(row["enum"])
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 20 20] >>",
        },
        1,
    )
    with p.open(data) as doc:
        for reader in (p.glyphs, p.words, p.lines):
            for rules in ("v1", "v2", "v3"):
                assert reader(doc, 0, rules=rules) == ()
        for fmt in ("grey", "rgb"):
            doc.pages[0].render(pixel_format=fmt)
        with pytest.raises(IndexError):
            doc.pages[1]
    with pytest.raises(p.ClosedError):
        p.widgets(doc, 0)
    for raw, kind in [
        (b"", p.EmptyInputError),
        (b"abc", p.NotPdfError),
        (b"%PDF-", p.DamagedFileError),
    ]:
        with pytest.raises(kind):
            p.open(raw)
    with pytest.raises(p.LimitExceededError) as caught:
        p.open(data, limits=p.Limits(max_bytes=1))
    assert (caught.value.limit, caught.value.allowed, caught.value.found) == (
        "max_bytes",
        1,
        len(data),
    )


def test_error_conditions():
    """Changed conditions require review even when the exception names survive."""
    rows = (FIXTURE / "errors.md").read_text().splitlines()
    conventions = (FIXTURE.parents[1] / "docs" / "conventions.md").read_text()
    section = conventions.split("## Errors\n", 1)[1].split("## Damaged files", 1)[0]
    # The two corrected #668 rows are exercised directly below. The released
    # table described only rewrite and decrypt, despite supporting four operations.
    retained = {
        row for row in rows if row.startswith("| `") and not row.startswith("| `EditSession")
    }
    assert not retained.difference(section.splitlines())


def test_session_error_conditions():
    """The pre-1.0 dispatch correction applies even before the prose is published."""
    fill = p.Fill(p.FieldRef(object_number=8, generation=0, path=None), "x")
    flat = p.FlattenForms()
    with pytest.raises(TypeError):
        p.EditSession(b"", None)
    with pytest.raises(TypeError):
        p.EditSession(b"").add(object())
    with pytest.raises(ValueError):
        p.EditSession(b"", password="\0").apply()
    for data, kind in [
        (b"", p.EmptyInputError),
        (b"abc", p.NotPdfError),
        (b"%PDF-", p.FlattenFailedError),
    ]:
        with pytest.raises(kind):
            p.EditSession(data).add(fill).add(flat).apply()
    with pytest.raises(p.LimitExceededError):
        p.EditSession(b"%PDF-").add(fill).add(flat).apply(limits=p.Limits(max_bytes=1))
    with pytest.raises(p.FillFailedError):
        p.EditSession(b"%PDF-").add(p.Decrypt()).add(fill).apply()


def test_error_base_and_attribute_are_separate_promises():
    class Parent(Exception): ...

    class Failure(Parent):
        detail: str

    class Other(Exception):
        detail: str

    class Bare(Parent): ...

    old = surface({"Error": Failure})
    assert differences(old, surface({"Error": Other})) == [("Error", "errors")]
    assert differences(old, surface({"Error": Bare})) == [("Error.detail", "returns")]


def test_member_presence_and_kind():
    class Prior:
        @property
        def size(self) -> int: ...
        def read(self, x: int) -> str: ...

    class Method:
        def size(self) -> int: ...

    problems = differences(surface({"C": Prior}), surface({"C": Method}))
    assert any(k == "C.read" for k, _ in problems)
    assert any(k == "C.size" for k, _ in problems)


def test_required_addition_and_reorder_alone():
    def extra(x: int, y: str = "", *, new: int) -> int | None: ...
    def pair(x: int, y: int) -> None: ...
    def swap(y: int, x: int) -> None: ...
    def appended(x: int, y: int, z: int = 0) -> None: ...

    assert differences(surface({"f": original}), surface({"f": extra}))
    assert differences(surface({"f": pair}), surface({"f": swap}))
    assert not differences(surface({"f": pair}), surface({"f": appended}))


def test_unhandled_inputs_require_review():
    def ambiguous(*values: int) -> None: ...

    with pytest.raises(ValueError, match="review"):
        surface({"f": ambiguous})


def test_constructor_roles_and_type_direction():
    @dataclass
    class Input:
        value: int

    @dataclass
    class Extra:
        value: int
        added: str

    for name in ("Page", "Pages", "Document", "Edited"):
        assert not differences(surface({name: Input}), surface({name: Extra}))
    assert differences(surface({"Fill": Input}), surface({"Fill": Extra}))

    def specific(a: tuple[str, ...]) -> tuple[int | None, ...]: ...
    def general(a: tuple[str | bytes, ...]) -> tuple[int, ...]: ...

    assert not differences(surface({"f": specific}), surface({"f": general}))
    assert set(differences(surface({"f": general}), surface({"f": specific}))) == {
        ("f", "parameters"),
        ("f", "returns"),
    }


def test_removed_default_and_changed_keyword_names():
    def lost(x: int, y: str) -> int | None: ...
    def required(*, first: int, second: int) -> None: ...
    def swapped(*, second: int, first: int) -> None: ...
    def renamed(*, first: int, next_value: int) -> None: ...

    assert differences(surface({"f": original}), surface({"f": lost}))
    assert differences(surface({"f": required}), surface({"f": renamed}))
    assert not differences(surface({"f": required}), surface({"f": swapped}))
