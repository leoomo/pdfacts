"""Points, rectangles, matrices and the geometry of a page.

Facts are stored in user space, the coordinates written in the file. Display
space is the visible page with its rotation applied, origin bottom left, y
upwards, measured in user space units (docs/conventions.md, "Coordinate
spaces"). There is no space with y pointing downwards.

Every coordinate is a finite float; negative zero is stored as zero.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from pdfacts.core.refs import _is_int
from pdfacts.core.values import Unknown

ROTATIONS = (0, 90, 180, 270)


def _is_number(value: object) -> bool:
    # bool is an int in Python; a flag is not a coordinate.
    return isinstance(value, int | float) and not isinstance(value, bool)


def _finite_float(value: float, name: str) -> float:
    """An int or float as a finite float; TypeError or ValueError otherwise."""
    if not _is_number(value):
        raise TypeError(f"{name} must be an int or a float, not {type(value).__name__}")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(f"{name} is too large for a float") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, not {number}")
    return number + 0.0  # turns -0.0 into 0.0


def _check_kind(name: str, value: object, kind: type) -> None:
    if not isinstance(value, kind):
        raise TypeError(f"{name} must be a {kind.__name__}, not {type(value).__name__}")


def _coordinate(value: float, name: str) -> float:
    return _finite_float(value, name)


@dataclass(frozen=True, slots=True)
class Point:
    """A point of user space or of display space.

    - `x`, `y`: The coordinates, finite floats.
    """

    x: float
    y: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", _coordinate(self.x, "x"))
        object.__setattr__(self, "y", _coordinate(self.y, "y"))


@dataclass(frozen=True, slots=True)
class DeviceColour:
    """A colour of the device space: 0, 1, 3 or 4 components, each from 0 to 1.

    - `components`: One for grey, three for red, green and blue, four for cyan,
      magenta, yellow and black; an empty tuple for transparent.
    """

    components: tuple[float, ...]

    def __post_init__(self) -> None:
        if type(self.components) is not tuple:
            raise TypeError(f"components must be a tuple, not {type(self.components).__name__}")
        if len(self.components) not in (0, 1, 3, 4):
            raise ValueError(f"a colour has 0, 1, 3 or 4 components, not {len(self.components)}")
        components = tuple(_finite_float(component, "a component") for component in self.components)
        for component in components:
            if not 0 <= component <= 1:
                raise ValueError(f"a component is between 0 and 1, not {component}")
        object.__setattr__(self, "components", components)


@dataclass(frozen=True, slots=True)
class DisplayColour:
    """A colour as PDFium converts it for display: 8-bit red, green, blue and alpha.

    Not the colour space and components the file writes; PDFium clamps what
    lies outside the range.

    - `red`, `green`, `blue`, `alpha`: From 0 to 255 each; alpha 255 is
      opaque.
    """

    red: int
    green: int
    blue: int
    alpha: int

    def __post_init__(self) -> None:
        for name in ("red", "green", "blue", "alpha"):
            value = getattr(self, name)
            if not _is_int(value):
                raise TypeError(f"{name} must be an int, not {type(value).__name__}")
            if not 0 <= value <= 255:
                raise ValueError(f"{name} is from 0 to 255, not {value}")


@dataclass(frozen=True, slots=True)
class Rect:
    """A rectangle with `x0 <= x1` and `y0 <= y1`; the corners are put in order.

    - `x0`, `y0`: The lower left corner, where y points upwards.
    - `x1`, `y1`: The upper right corner.
    """

    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        x0, y0 = _coordinate(self.x0, "x0"), _coordinate(self.y0, "y0")
        x1, y1 = _coordinate(self.x1, "x1"), _coordinate(self.y1, "y1")
        object.__setattr__(self, "x0", min(x0, x1))
        object.__setattr__(self, "x1", max(x0, x1))
        object.__setattr__(self, "y0", min(y0, y1))
        object.__setattr__(self, "y1", max(y0, y1))

    @property
    def width(self) -> float:
        """x1 - x0."""
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        """y1 - y0."""
        return self.y1 - self.y0


@dataclass(frozen=True, slots=True)
class Quad:
    """Four corners, in the order the fact that holds them states.

    - `p1`, `p2`, `p3`, `p4`: The corners, each a `Point`.
    """

    p1: Point
    p2: Point
    p3: Point
    p4: Point

    def __post_init__(self) -> None:
        for name in ("p1", "p2", "p3", "p4"):
            value = getattr(self, name)
            if not isinstance(value, Point):
                raise TypeError(f"{name} must be a Point, not {type(value).__name__}")

    @property
    def bounds(self) -> Rect:
        """The smallest rectangle that holds the four corners."""
        xs = [p.x for p in (self.p1, self.p2, self.p3, self.p4)]
        ys = [p.y for p in (self.p1, self.p2, self.p3, self.p4)]
        return Rect(min(xs), min(ys), max(xs), max(ys))


@dataclass(frozen=True, slots=True)
class Matrix:
    """A PDF matrix: `x' = a*x + c*y + e`, `y' = b*x + d*y + f`.

    - `a`, `b`, `c`, `d`, `e`, `f`: The six numbers of the matrix, in the
      order a PDF writes them.
    """

    a: float
    b: float
    c: float
    d: float
    e: float
    f: float

    def __post_init__(self) -> None:
        for name in ("a", "b", "c", "d", "e", "f"):
            object.__setattr__(self, name, _coordinate(getattr(self, name), name))

    def apply(self, point: Point) -> Point:
        """Where the matrix takes the point; ValueError where that is beyond a float."""
        _check_kind("point", point, Point)
        return Point(
            self.a * point.x + self.c * point.y + self.e,
            self.b * point.x + self.d * point.y + self.f,
        )

    def apply_rect(self, rect: Rect) -> Rect:
        """The bounding rectangle of the four transformed corners."""
        _check_kind("rect", rect, Rect)
        points = [self.apply(Point(x, y)) for x in (rect.x0, rect.x1) for y in (rect.y0, rect.y1)]
        xs = [p.x for p in points]
        ys = [p.y for p in points]
        return Rect(min(xs), min(ys), max(xs), max(ys))

    def then(self, other: Matrix) -> Matrix:
        """The matrix that applies self first and other second."""
        _check_kind("other", other, Matrix)
        return Matrix(
            other.a * self.a + other.c * self.b,
            other.b * self.a + other.d * self.b,
            other.a * self.c + other.c * self.d,
            other.b * self.c + other.d * self.d,
            other.a * self.e + other.c * self.f + other.e,
            other.b * self.e + other.d * self.f + other.f,
        )

    def inverse(self) -> Matrix:
        """The matrix that undoes this one; ValueError where none can be computed,
        for example where this one puts a page on a line."""
        determinant = self.a * self.d - self.b * self.c
        if determinant == 0 or not math.isfinite(determinant):
            raise ValueError(
                f"{self} has no inverse that can be computed: determinant {determinant}"
            )
        return Matrix(
            self.d / determinant,
            -self.b / determinant,
            -self.c / determinant,
            self.a / determinant,
            (self.c * self.f - self.d * self.e) / determinant,
            (self.b * self.e - self.a * self.f) / determinant,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class PageGeometry:
    """Where a page is visible, how it is turned, and the transforms to show it.

    - `index`: The page's index, from 0.
    - `visible_box`: The media box intersected with the crop box, in user
      space. With no `/MediaBox` on the page or inherited, PDFium takes
      612 by 792, US Letter, before cropping; where QPDF reads that page, it
      warns of the substitution in `Document.warnings`.
    - `rotation`: Clockwise: 0, 90, 180 or 270.
    - `user_unit`: The file's `/UserUnit`, the size of a user space unit in
      1/72 inch; 1.0 where the file does not state it. It does not scale
      display space.
    """

    index: int
    visible_box: Rect
    rotation: int
    user_unit: float | Unknown

    def __post_init__(self) -> None:
        if not isinstance(self.index, int) or isinstance(self.index, bool):
            raise TypeError(f"index must be an int, not {type(self.index).__name__}")
        if self.index < 0:
            raise ValueError(f"a page index starts at 0, not {self.index}")
        if not isinstance(self.visible_box, Rect):
            raise TypeError(f"visible_box must be a Rect, not {type(self.visible_box).__name__}")
        if not isinstance(self.rotation, int) or isinstance(self.rotation, bool):
            raise TypeError(f"rotation must be an int, not {type(self.rotation).__name__}")
        if self.rotation not in ROTATIONS:
            raise ValueError(f"rotation must be one of {ROTATIONS}, not {self.rotation}")
        if not isinstance(self.user_unit, Unknown):
            if not _is_number(self.user_unit):
                raise TypeError(
                    "user_unit must be an int, a float or Unknown, "
                    f"not {type(self.user_unit).__name__}"
                )
            value = _finite_float(self.user_unit, "user_unit")
            if value <= 0:
                raise ValueError(f"user_unit must be greater than 0, not {value}")
            object.__setattr__(self, "user_unit", value)

    @property
    def width(self) -> float:
        """The width of the page as displayed, its rotation applied."""
        box = self.visible_box
        return box.width if self.rotation in (0, 180) else box.height

    @property
    def height(self) -> float:
        """The height of the page as displayed, its rotation applied."""
        box = self.visible_box
        return box.height if self.rotation in (0, 180) else box.width

    @property
    def to_display(self) -> Matrix:
        """User space to display space.

        Built from 0, 1 and -1 and the corners of the visible box, so that it
        carries no rounding from trigonometry.
        """
        x0, y0, x1, y1 = (
            self.visible_box.x0,
            self.visible_box.y0,
            self.visible_box.x1,
            self.visible_box.y1,
        )
        if self.rotation == 0:
            return Matrix(1, 0, 0, 1, -x0, -y0)
        if self.rotation == 90:
            return Matrix(0, -1, 1, 0, -y0, x1)
        if self.rotation == 180:
            return Matrix(-1, 0, 0, -1, x1, y1)
        return Matrix(0, 1, -1, 0, y1, -x0)

    @property
    def to_user(self) -> Matrix:
        """Display space to user space."""
        # The determinant of every matrix above is 1, so the inverse is exact.
        return self.to_display.inverse()
