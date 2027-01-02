"""Navigation facts in file order."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from pdfacts.annotation.reader import annotations
from pdfacts.backends.protocols import CheckedTarget, NavigationTarget
from pdfacts.core.document import Document
from pdfacts.core.geometry import Point, Quad, Rect
from pdfacts.core.refs import AnnotationRef, ObjectRef
from pdfacts.core.strings import Name, decode_name
from pdfacts.core.values import Unknown, UnknownReason


@dataclass(frozen=True, slots=True)
class DestinationView:
    """How the viewer is asked to show the target page.

    - `kind`: XYZ, Fit, FitH, FitV, FitR, FitB, FitBH or FitBV.
    - `parameters`: In array order, with None for null.
    """

    kind: str
    parameters: tuple[float | None, ...]


@dataclass(frozen=True, slots=True)
class Destination:
    """A destination as written and as resolved.

    - `written`: Explicit array, name or raw string bytes.
    - `page_index`: From zero, or None for no page.
    - `view`: The resolved view in target user space.
    """

    written: tuple[ObjectRef | Name | int | float | None, ...] | Name | bytes
    page_index: int | Unknown | None
    view: DestinationView | Unknown


@dataclass(frozen=True, slots=True)
class LinkAction:
    """An action reported without executing it.

    - `kind`: The action's /S name.
    - `uri`: The string for URI only.
    - `destination`: The destination for GoTo only.
    """

    kind: Name
    uri: str | None | Unknown
    destination: Destination | None | Unknown


@dataclass(frozen=True, slots=True)
class Link:
    """A link annotation.

    - `ref`: Its position and identity.
    - `rect`: The rectangle in page user space.
    - `quads`: /QuadPoints in written order or None if absent.
    - `target`: The destination or inert action.
    """

    ref: AnnotationRef
    rect: Rect | Unknown
    quads: tuple[Quad, ...] | None | Unknown
    target: Destination | LinkAction | Unknown


_MODES = {
    b"XYZ": (1, 3),
    b"Fit": (2, 0),
    b"FitH": (3, 1),
    b"FitV": (4, 1),
    b"FitR": (5, 4),
    b"FitB": (6, 0),
    b"FitBH": (7, 1),
    b"FitBV": (8, 1),
}


def _different(field):
    return Unknown(UnknownReason.ENGINES_DISAGREE, f"QPDF and PDFium disagree on {field}")


def _same(values, other):
    return len(values) == len(other) and all(
        math.isclose(0 if a is None else a, b, rel_tol=1e-6, abs_tol=1e-7)
        for a, b in zip(values, other, strict=True)
    )


def _destination(raw, check):
    explicit = raw.explicit
    if raw.key is not None:
        written = decode_name(raw.key) if raw.name else raw.key
    elif explicit:
        n, g = explicit.page
        written = (
            ObjectRef(object_number=n, generation=g),
            decode_name(explicit.mode),
            *(float(x) if isinstance(x, Decimal) else x for x in explicit.parameters),
        )
    else:
        return Unknown(UnknownReason.INVALID, raw.error or "invalid destination")
    if explicit is None or explicit.index is None:
        error = Unknown(
            UnknownReason.INVALID, raw.error or "destination is not a page of this document"
        )
        return Destination(written, error, error)
    page = explicit.index
    if check and check.page is not None and check.page != page:
        page = _different("destination page")
    mode, count = _MODES.get(explicit.mode, (0, -1))
    params = tuple(None if x is None else float(x) for x in explicit.parameters)
    if len(params) != count or (mode == 5 and None in params):
        view = Unknown(UnknownReason.INVALID, "invalid destination view")
    elif check and check.mode and (mode != check.mode or not _same(params, check.parameters)):
        view = _different("destination view")
    else:
        view = DestinationView(explicit.mode.decode("ascii"), params)
    return Destination(written, page, view)


def target_of(raw: NavigationTarget, check: CheckedTarget | None):
    if raw.action is None:
        return _destination(raw, check)
    uri = destination = None
    if raw.action == b"URI":
        if raw.uri is None:
            uri = Unknown(UnknownReason.INVALID, "missing or invalid /URI")
        elif check and check.uri is not None and check.uri != raw.uri:
            uri = _different("URI")
        elif not raw.uri.isascii():
            uri = Unknown(UnknownReason.INVALID, "non-ASCII /URI")
        else:
            uri = raw.uri.decode("ascii")
    elif raw.action == b"GoTo":
        destination = _destination(raw, check)
    return LinkAction(decode_name(raw.action), uri, destination)


def _quads(points, other):
    if isinstance(points, str):
        return Unknown(UnknownReason.INVALID, points)
    if other is not None and not _same(points or (), other):
        return _different("/QuadPoints")
    if points is None:
        return None
    return tuple(
        Quad(*(Point(points[j], points[j + 1]) for j in range(i, i + 8, 2)))
        for i in range(0, len(points), 8)
    )


def links(document: Document, page_index: int) -> tuple[Link, ...] | Unknown:
    """The page's link annotations in /Annots order. No action is taken."""
    found = annotations(document, page_index)
    if isinstance(found, Unknown):
        return found
    items = [item for item in found if item.ref.kind == "Link"]
    if not items:
        return ()
    positions = [item.ref.annotation_index for item in items]
    with document._access() as access:
        data = access.link_data(page_index, positions)
        if access.lost_a_value():
            return Unknown(UnknownReason.UNREADABLE, "QPDF warns while reading links")
        checks = access.link_checks(
            page_index, [(i, t.error is None) for i, (t, _) in zip(positions, data, strict=True)]
        )
    return tuple(
        Link(item.ref, item.rect, _quads(points, other), target_of(t, check))
        for item, (t, points), (check, other) in zip(items, data, checks, strict=True)
    )
