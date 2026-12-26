"""Facts that pdfacts computes itself, made without the checks of their
constructors.

A constructor checks every value a caller gives it. For the values pdfacts
computes, the computation already holds what the checks would: the reader
passes floats it computed, in the order the fact states. Only finiteness is
not held by the computation, and `point` and `rect` check it, raising what
the constructors raise; a caller that has already found its floats finite
makes a point with `finite_point`, which does not check again. A caller who
makes a fact goes through the constructor and keeps every check. ROADMAP.md,
M4b.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import fields
from typing import Any

from pdfacts.core.geometry import Point, Quad, Rect


def maker[T](kind: type[T]) -> Callable[..., T]:
    """What made() does, for a kind a page has thousands of: a function that takes
    the value of every field in the order `kind` states them. It writes to the
    slots themselves, for which object.__setattr__ looks by name each time."""
    slots = [kind.__dict__[field.name].__set__ for field in fields(kind)]  # type: ignore[arg-type]
    new = object.__new__

    def make(*values: Any) -> T:
        fact = new(kind)
        for put, value in zip(slots, values, strict=True):
            put(fact, value)
        return fact

    return make


def made[T](kind: type[T], /, **values: Any) -> T:
    """An instance of the frozen fact class `kind` holding `values`, every
    field of it, without its constructor's checks."""
    fact = object.__new__(kind)
    for name, value in values.items():
        object.__setattr__(fact, name, value)
    return fact


def _finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, not {value}")
    return value + 0.0  # turns -0.0 into 0.0, as the constructor does


_new = object.__new__
_put_x, _put_y = (Point.__dict__[name].__set__ for name in ("x", "y"))


def point(x: float, y: float) -> Point:
    """Point(x, y) of two floats pdfacts computed."""
    return finite_point(_finite(x, "x"), _finite(y, "y"))


def finite_point(x: float, y: float) -> Point:
    """Point(x, y) of two floats the caller has found finite, which is not checked again."""
    # As a maker does it, without its loop: a glyph has five points.
    fact = _new(Point)
    _put_x(fact, x + 0.0)  # turns -0.0 into 0.0, as _finite does
    _put_y(fact, y + 0.0)
    return fact


def rect(x0: float, y0: float, x1: float, y1: float) -> Rect:
    """Rect(x0, y0, x1, y1) of four floats pdfacts computed; the corners are
    put in order, as the constructor puts them."""
    x0, y0 = _finite(x0, "x0"), _finite(y0, "y0")
    x1, y1 = _finite(x1, "x1"), _finite(y1, "y1")
    return made(Rect, x0=min(x0, x1), y0=min(y0, y1), x1=max(x0, x1), y1=max(y0, y1))


_put_p1, _put_p2, _put_p3, _put_p4 = (Quad.__dict__[f.name].__set__ for f in fields(Quad))


def quad(p1: Point, p2: Point, p3: Point, p4: Point) -> Quad:
    """Quad of four points pdfacts made, without a loop per glyph."""
    fact = _new(Quad)
    _put_p1(fact, p1)
    _put_p2(fact, p2)
    _put_p3(fact, p3)
    _put_p4(fact, p4)
    return fact
