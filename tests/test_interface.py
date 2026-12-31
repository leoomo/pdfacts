"""What holds for every name the package exports."""

from __future__ import annotations

import dataclasses
import inspect
import typing

import pytest

import pdfacts
from pdfacts import (
    Annotation,
    AnnotationRef,
    Decryption,
    DeviceColour,
    Edited,
    EngineInfo,
    FieldRef,
    Matrix,
    ObjectRef,
    PageRef,
    Point,
    Recovery,
    Rect,
    Unknown,
    UnknownReason,
)

UNKNOWN = Unknown(UnknownReason.UNREADABLE, "why")
EXPORTED = {name: getattr(pdfacts, name) for name in pdfacts.__all__}
CLASSES = {name: value for name, value in EXPORTED.items() if inspect.isclass(value)}


def functions():
    for name, value in EXPORTED.items():
        if inspect.isfunction(value):
            yield name, value
    for name, value in CLASSES.items():
        for attribute, member in vars(value).items():
            if isinstance(member, property):
                yield f"{name}.{attribute}", member.fget
            elif inspect.isfunction(member):
                yield f"{name}.{attribute}", member
        if dataclasses.is_dataclass(value):
            # Not in vars() where a class takes it from its parent.
            yield f"{name}.__init__", value.__init__


@pytest.mark.parametrize("function", [pytest.param(found, id=name) for name, found in functions()])
def test_the_type_hints_resolve(function):
    typing.get_type_hints(function)


@pytest.mark.parametrize("name", CLASSES)
def test_the_type_hints_of_a_class_resolve(name):
    typing.get_type_hints(CLASSES[name])


ANNOTATION = {
    "ref": AnnotationRef(
        page_index=0, annotation_index=0, kind="Link", object_number=4, generation=0
    ),
    "rect": Rect(0, 0, 1, 1),
    "annotation_flags": 4,
}
WRITTEN = {"data": b"%PDF-1.7", "page_count": 1}
WITH_WARNINGS = WRITTEN | {"warnings": ("a warning",)}
ENGINES = {
    "pdfacts": "1",
    "pypdfium2": "2",
    "pdfium": "3",
    "pdfium_origin": "somebody",
    "pdfium_flags": ("V8",),
    "pikepdf": "4",
    "qpdf": "5",
    "font_policy": None,
}


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        (Annotation, ANNOTATION),
        (Annotation, ANNOTATION | {"contents": "a", "colour": DeviceColour((0.5,))}),
        (Annotation, ANNOTATION | dict.fromkeys(("contents", "colour", "appearance"), UNKNOWN)),
        (Decryption, WRITTEN),
        (Recovery, WITH_WARNINGS),
        (Edited, WITH_WARNINGS | {"warnings": ()}),
        (EngineInfo, ENGINES),
        (EngineInfo, ENGINES | {"font_policy": pdfacts.FontPolicy.EMBEDDED_ONLY}),
    ],
)
def test_a_fact_holds_what_it_was_given(kind, values):
    found = kind(**values)
    assert {name: getattr(found, name) for name in values} == values


@pytest.mark.parametrize(
    ("kind", "values", "wrong", "error"),
    [
        (Annotation, ANNOTATION, {"contents": b"a"}, TypeError),
        (Annotation, ANNOTATION, {"colour": (0.5,)}, TypeError),
        (Annotation, ANNOTATION, {"appearance": "a"}, TypeError),
        *(
            (kind, values, wrong, error)
            for kind, values in (
                (Decryption, WRITTEN),
                (Recovery, WITH_WARNINGS),
                (Edited, WITH_WARNINGS),
            )
            for wrong, error in (
                ({"data": "a"}, TypeError),
                ({"data": b""}, ValueError),
                ({"page_count": True}, TypeError),
                ({"page_count": 1.0}, TypeError),
                ({"page_count": 0}, ValueError),
                ({"page_count": -1}, ValueError),
            )
        ),
        *(
            (kind, WITH_WARNINGS, {"warnings": wrong}, TypeError)
            for kind in (Recovery, Edited)
            for wrong in ("a warning", ["a warning"], (1,), None)
        ),
        (EngineInfo, ENGINES, {"qpdf": 12}, TypeError),
        (EngineInfo, ENGINES, {"pdfium_flags": "V8"}, TypeError),
        (EngineInfo, ENGINES, {"font_policy": "embedded-only"}, TypeError),
    ],
)
def test_a_value_that_cannot_be_a_fact_is_refused(kind, values, wrong, error):
    with pytest.raises(error, match=next(iter(wrong))):
        kind(**values | wrong)


@pytest.mark.parametrize("kind", [PageRef, AnnotationRef, FieldRef, ObjectRef])
def test_every_reference_has_the_same_range_of_generations(kind):
    others = {
        PageRef: {"page_index": 0},
        AnnotationRef: {"page_index": 0, "annotation_index": 0, "kind": "Link"},
        FieldRef: {"path": None},
    }.get(kind, {})
    assert kind(**others, object_number=1, generation=65535).generation == 65535
    with pytest.raises(ValueError, match="65535"):
        kind(**others, object_number=1, generation=65536)


@pytest.mark.parametrize(
    ("method", "wrong"),
    [("apply", (1, 2)), ("apply_rect", Point(1, 2)), ("then", (1, 0, 0, 1, 0, 0))],
)
def test_a_matrix_refuses_an_argument_of_another_type(method, wrong):
    with pytest.raises(TypeError, match=f"not {type(wrong).__name__}"):
        getattr(Matrix(1, 0, 0, 1, 0, 0), method)(wrong)


@pytest.mark.parametrize("matrix", [Matrix(1, 2, 2, 4, 0, 0), Matrix(1e200, 0, 0, 1e200, 0, 0)])
def test_a_matrix_without_an_inverse_says_so(matrix):
    with pytest.raises(ValueError, match="no inverse"):
        matrix.inverse()


def test_a_point_a_matrix_takes_beyond_a_float_is_refused():
    with pytest.raises(ValueError):
        Matrix(1e300, 0, 0, 1, 0, 0).apply(Point(1e300, 0))


def test_exported_frozen_dataclasses_have_slots():
    for name, cls in CLASSES.items():
        if dataclasses.is_dataclass(cls) and cls.__dataclass_params__.frozen:
            assert "__slots__" in vars(cls), name
