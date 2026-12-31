"""PageRef: a page's index and, when known, its object in the file."""

from __future__ import annotations

import dataclasses

import pytest

from pdfacts import PageRef, Unknown, UnknownReason

UNKNOWN = Unknown(UnknownReason.ENGINES_DISAGREE, "not the same page")


def test_a_known_reference():
    ref = PageRef(page_index=2, object_number=8, generation=0)
    assert (ref.page_index, ref.object_number, ref.generation) == (2, 8, 0)


def test_an_unknown_object():
    ref = PageRef(page_index=0, object_number=UNKNOWN, generation=UNKNOWN)
    assert ref.object_number is UNKNOWN and ref.generation is UNKNOWN


def test_it_is_given_by_name_and_cannot_be_changed():
    with pytest.raises(TypeError):
        PageRef(0, 4, 0)  # type: ignore[misc]
    ref = PageRef(page_index=0, object_number=4, generation=0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        ref.object_number = 5  # type: ignore[misc]


def test_equal_references_are_equal():
    assert PageRef(page_index=1, object_number=6, generation=0) == PageRef(
        page_index=1, object_number=6, generation=0
    )


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"page_index": -1}, ValueError),
        ({"page_index": True}, TypeError),
        ({"page_index": 1.0}, TypeError),
        ({"object_number": 0}, ValueError),
        ({"object_number": -4}, ValueError),
        ({"object_number": True}, TypeError),
        ({"object_number": "4"}, TypeError),
        ({"object_number": None}, TypeError),
        ({"generation": -1}, ValueError),
        ({"generation": False}, TypeError),
        ({"generation": 0.0}, TypeError),
    ],
    ids=repr,
)
def test_what_is_not_a_reference_is_refused(fields, error):
    values = {"page_index": 0, "object_number": 4, "generation": 0} | fields
    with pytest.raises(error):
        PageRef(**values)


def test_a_subclass_of_str_or_tuple_is_kept_as_the_plain_value():
    # A caller may rebuild a reference from its own types; the reference
    # holds the plain value, so it equals and hashes as the one pdfacts gives.
    from enum import IntEnum, StrEnum

    from pdfacts import AnnotationRef, FieldRef

    class Kind(StrEnum):
        LINK = "Link"

    class Index(IntEnum):
        FIRST = 0
        SECOND = 1

    class Path(tuple):
        pass

    annotation = AnnotationRef(
        page_index=0, annotation_index=0, kind=Kind.LINK, object_number=1, generation=0
    )
    assert type(annotation.kind) is str
    plain = AnnotationRef(
        page_index=0, annotation_index=0, kind="Link", object_number=1, generation=0
    )
    assert annotation == plain and hash(annotation) == hash(plain)
    field = FieldRef(object_number=None, generation=None, path=Path((Index.FIRST, Index.SECOND)))
    assert type(field.path) is tuple and [type(index) for index in field.path] == [int, int]
    assert field == FieldRef(object_number=None, generation=None, path=(0, 1))


class _Int(int):
    __hash__ = None

    def __int__(self):
        return 99

    def __lt__(self, other):
        return False


class _Str(str):
    __hash__ = None

    def __str__(self):
        return "other"


def test_restored_keys():
    import pdfacts as p

    def keys(i, s):
        obj = dict(object_number=i(20), generation=i(0))
        note = p.AnnotationRef(page_index=i(1), annotation_index=i(2), kind=s("Widget"), **obj)
        missing = p.Unknown(UnknownReason.INVALID, s("missing"))
        return [
            p.PageRef(page_index=i(1), **obj),
            note,
            p.FieldRef(path=None, **obj),
            p.ObjectRef(**obj),
            p.GraphicRef(page_index=i(1), drawing_index=i(3), annotation=note),
            p.GlyphRef(page_index=i(1), glyph_index=i(4), rules=p.TextRules.V1),
            missing,
            p.FieldRef(object_number=None, generation=None, path=missing),
        ]

    for restored, plain in zip(keys(_Int, _Str), keys(int, str), strict=True):
        assert restored == plain and hash(restored) == hash(plain)
        assert {restored: 1}[plain] == 1
        for f in dataclasses.fields(restored):
            assert type(getattr(restored, f.name)) is type(getattr(plain, f.name))
    assert Unknown(UnknownReason.INVALID, _Str("missing")) != Unknown(
        UnknownReason.INVALID, "other"
    )
    with pytest.raises(ValueError):
        PageRef(page_index=_Int(-1), object_number=1, generation=0)


@pytest.mark.parametrize("duplicate", [True, False])
def test_restored_checkbox(duplicate):
    import pdfacts as p
    from synthetic.builder import build
    from test_fill_checkboxes import RAW, _check, _objects, _ref

    session = p.EditSession(build(_objects(), 1)).add(p.Fill(_ref(_Int(20), _Int(0)), True))
    if duplicate:
        session.add(p.Fill(_ref(), True))
    _check(session.apply(), RAW, False)
