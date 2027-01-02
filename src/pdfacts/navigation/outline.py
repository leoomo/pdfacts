"""Bookmarks in pre-order."""

from __future__ import annotations

from dataclasses import dataclass

from pdfacts.core.document import Document
from pdfacts.core.refs import ObjectRef
from pdfacts.core.strings import decode_text_string
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.navigation.links import Destination, LinkAction, target_of


@dataclass(frozen=True, slots=True)
class OutlineItem:
    """One bookmark in the document outline.

    - `index`: Position in pre-order, from zero.
    - `parent`: Index of the parent, or None at top level.
    - `depth`: From zero at top level.
    - `title`: The decoded /Title.
    - `target`: The destination or inert action, or None if absent.
    - `open`: From the sign of /Count, or None for a leaf.
    - `ref`: The item's indirect object.
    """

    index: int
    parent: int | None
    depth: int
    title: str | Unknown
    target: Destination | LinkAction | None | Unknown
    open: bool | None | Unknown
    ref: ObjectRef


def outline(document: Document) -> tuple[OutlineItem, ...] | Unknown:
    """The document's bookmarks in pre-order, including children of closed items."""
    if not isinstance(document, Document):
        raise TypeError("expected a pdfacts document")
    with document._access() as access:
        if access.qpdf_unknown is not None:
            return access.qpdf_unknown
        data = access.bookmark_data()
        if access.lost_a_value():
            return Unknown(UnknownReason.UNREADABLE, "QPDF warns while reading the outline")
        if isinstance(data, str):
            return Unknown(UnknownReason.INVALID, data)
        checks = access.bookmark_checks(
            [b.target is not None and b.target.error is None for b in data]
        )
    if checks is None or tuple(c.parent for c in checks) != tuple(b.parent for b in data):
        return Unknown(UnknownReason.ENGINES_DISAGREE, "different outline structure")
    result = []
    for i, (b, c) in enumerate(zip(data, checks, strict=True)):
        if b.title is None:
            title = Unknown(UnknownReason.INVALID, "missing or invalid /Title")
        else:
            title = decode_text_string(b.title)
            if c.title is not None and title != c.title:
                title = Unknown(UnknownReason.ENGINES_DISAGREE, "different bookmark titles")
        opened = None
        if b.children:
            opened = (
                b.count > 0
                if b.count
                else Unknown(UnknownReason.INVALID, "no nonzero /Count for children")
            )
        target = target_of(b.target, c.target) if b.target is not None else None
        ref = ObjectRef(object_number=b.ref[0], generation=b.ref[1])
        result.append(OutlineItem(i, b.parent, b.depth, title, target, opened, ref))
    return tuple(result)
