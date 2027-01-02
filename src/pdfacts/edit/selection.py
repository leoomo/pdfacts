"""Plan page selection from the readers, then check those facts on the copy."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from pdfacts.backends.protocols import LabelRange, Selection
from pdfacts.core.document import Document, _open
from pdfacts.core.errors import PageEditFailedError
from pdfacts.core.limits import Limits
from pdfacts.core.refs import AnnotationRef, _is_int
from pdfacts.core.values import Unknown
from pdfacts.edit.pages import _settings, page_errors
from pdfacts.navigation.labels import page_labels
from pdfacts.navigation.links import LinkAction, links, target_of
from pdfacts.navigation.outline import outline


@dataclass(frozen=True, slots=True)
class SelectPages:
    """Keep the specified pages in order in a session of its own.

    - `page_indices`: Nonempty tuple of distinct zero-based input indices.
      A repeated index or an empty tuple raises ValueError.
    """

    page_indices: tuple[int, ...]

    def __post_init__(self) -> None:
        if type(self.page_indices) is not tuple or not all(_is_int(i) for i in self.page_indices):
            raise TypeError("page_indices must be a tuple of integers")
        order = tuple(map(int.__index__, self.page_indices))
        if not order or len(set(order)) != len(order):
            raise ValueError("select at least one page, each at most once")
        object.__setattr__(self, "page_indices", order)


@dataclass(frozen=True, slots=True, kw_only=True)
class PageSelectionReport:
    """Changes to navigation when carrying selected pages to the copy.

    - `page_map`: For each input page its new zero-based index, or None
      if omitted.
    - `removed_links`: Input references of links removed from retained
      pages, in original page and annotation order.
    - `cleared_bookmarks`: Title paths from the top in outline order.
      Only the targets were removed.
    - `removed_destinations`: Removed names as raw bytes in byte order,
      once per distinct name across both destination stores.
    - `removed_open_action`: Whether the opening destination was removed.
    """

    page_map: tuple[int | None, ...]
    removed_links: tuple[AnnotationRef, ...] = ()
    cleared_bookmarks: tuple[tuple[str, ...], ...] = ()
    removed_destinations: tuple[bytes, ...] = ()
    removed_open_action: bool = False

    def __post_init__(self) -> None:
        if type(self.page_map) is not tuple or not all(
            i is None or _is_int(i) for i in self.page_map
        ):
            raise TypeError("expected a tuple of page indices or None")
        indices = sorted(i for i in self.page_map if i is not None)
        if not indices or indices != list(range(len(indices))):
            raise ValueError("the page map must give every output index exactly once")
        if type(self.removed_links) is not tuple:
            raise TypeError("removed_links must be a tuple")
        previous = (-1, -1)
        for ref in self.removed_links:
            if not isinstance(ref, AnnotationRef):
                raise TypeError("expected a link reference")
            if (
                ref.kind != "Link"
                or ref.page_index >= len(self.page_map)
                or self.page_map[ref.page_index] is None
                or (ref.page_index, ref.annotation_index) <= previous
            ):
                raise ValueError("expected links on kept pages in input order")
            previous = (ref.page_index, ref.annotation_index)
        if type(self.cleared_bookmarks) is not tuple or not all(
            type(path) is tuple and path and all(isinstance(s, str) for s in path)
            for path in self.cleared_bookmarks
        ):
            raise TypeError("expected nonempty bookmark title paths")
        if type(self.removed_destinations) is not tuple or not all(
            isinstance(name, bytes) for name in self.removed_destinations
        ):
            raise TypeError("expected raw destination names")
        if tuple(sorted(set(self.removed_destinations))) != self.removed_destinations:
            raise ValueError("expected unique destination names in byte order")
        if type(self.removed_open_action) is not bool:
            raise TypeError("removed_open_action must be a bool")


def _known(value, path):
    if isinstance(value, Unknown):
        raise PageEditFailedError(detail=f"{path}: {value.detail}")
    return value


def _target(target, mapping, path):
    """Compare explicit targets by mapped page, ignoring object renumbering.

    Only a target that actually loses its page gives None. An inert action
    without a local destination still has a kind and stays in the file.
    """
    _known(target, path)
    if isinstance(target, LinkAction):
        if target.destination is None:
            return (target.kind, target.uri)
        kind, dest = target.kind, _known(target.destination, path)
    else:
        kind, dest = None, target
    old = _known(dest.page_index, path)
    if old is None:
        raise PageEditFailedError(detail=f"{path}: destination has no page")
    view = _known(dest.view, path)
    written = dest.written
    if isinstance(written, tuple):
        written = written[1:]
    return None if mapping[old] is None else (kind, written, mapping[old], view)


@dataclass(frozen=True, slots=True)
class _Facts:
    pages: tuple
    links: tuple
    bookmarks: tuple
    names: tuple
    opening: tuple | None
    labels: tuple[str, ...] | None
    ranges: tuple[LabelRange, ...] | None


def _label_runs(doc: Document, order: tuple[int, ...]) -> tuple[LabelRange, ...] | None:
    # Equal strings alone cannot show whether a range was split or
    # renumbered. Assign every input page its range before projecting it.
    with doc._access() as access:
        ranges = access.label_ranges(doc.page_count)
    if ranges is None:
        return None
    if isinstance(ranges, str):
        raise PageEditFailedError(detail=f"/PageLabels: {ranges}")
    owners = []
    for i, entry in enumerate(ranges):
        end = ranges[i + 1].index if i + 1 < len(ranges) else doc.page_count
        owners.extend([entry] * (end - entry.index))
    result = []
    for new, old in enumerate(order):
        entry = owners[old]
        if new and order[new - 1] == old - 1 and old != entry.index:
            continue
        offset = 0 if entry.style is None else old - entry.index
        result.append(replace(entry, index=new, start=entry.start + offset))
    return tuple(result)


def _project(doc: Document, order: tuple[int, ...], deadline: Callable[[], None]):
    mapping: list[int | None] = [None] * doc.page_count
    for new, old in enumerate(order):
        if not 0 <= old < doc.page_count:
            raise PageEditFailedError(detail=f"page index {old} out of range")
        mapping[old] = new
    states = _settings(doc)
    pages = tuple((states[i].media, states[i].crop, states[i].rotation) for i in order)
    removed = []
    page_links = []
    for old, new in enumerate(mapping):
        deadline()
        kept = []
        for link in _known(links(doc, old), f"page {old} /Annots"):
            target = _target(link.target, mapping, str(link.ref))
            if new is not None:
                if target is None:
                    removed.append(link.ref)
                else:
                    kept.append(target)
        page_links.append(tuple(kept))

    paths = []
    cleared = []
    bookmarks = []
    items = []
    for item in _known(outline(doc), "/Outlines"):
        at = f"/Outlines item {item.index}"
        title = _known(item.title, at)
        parent = () if item.parent is None else paths[item.parent]
        paths.append((*parent, title))
        target = None
        if item.target is not None:
            target = _target(item.target, mapping, at)
            if target is None:
                cleared.append(paths[-1])
                bookmarks.append((item.ref.object_number, item.ref.generation))
        items.append((item.parent, title, item.open, target))

    labels = _known(page_labels(doc), "/PageLabels")
    if labels is not None:
        for index, label in enumerate(labels):
            _known(label, f"/PageLabels page {index}")
        labels = tuple(labels[i] for i in order)
    with doc._access() as access:
        catalog = access.catalog_targets()
    lost = []
    names = []
    for key, raw in catalog.destinations:
        target = _target(target_of(raw, None), mapping, "/Dests")
        if target is None:
            lost.append(key)
        else:
            names.append((key, target))
    opening = None
    if catalog.opening is not None:
        opening = _target(target_of(catalog.opening, None), mapping, "/OpenAction")
    report = PageSelectionReport(
        page_map=tuple(mapping),
        removed_links=tuple(removed),
        cleared_bookmarks=tuple(cleared),
        removed_destinations=tuple(lost),
        removed_open_action=catalog.opening is not None and opening is None,
    )
    plan = Selection(
        order,
        tuple((r.page_index, r.annotation_index) for r in removed),
        tuple(bookmarks),
        report.removed_destinations,
        report.removed_open_action,
    )
    facts = _Facts(
        pages,
        tuple(page_links[i] for i in order),
        tuple(items),
        tuple(names),
        opening,
        labels,
        _label_runs(doc, order),
    )
    return report, plan, facts


def select_pages(
    data: bytes,
    password: str | None,
    limits: Limits,
    deadline: Callable[[], None],
    op: SelectPages,
) -> tuple[bytes, PageSelectionReport]:
    with page_errors(), _open(data, password, limits, deadline) as source:
        with source._access() as access:
            if access.security_handler_revision() is not None:
                raise PageEditFailedError(detail="the input is encrypted")
        report, plan, expected = _project(source, op.page_indices, deadline)
        with source._access() as access:
            removed_annotations = access.check_selection_source(plan)
            written = access.write_selection(plan)
            digest = access.page_digest(plan)
    deadline()
    with page_errors(), _open(written, None, limits, deadline) as result:
        if result.page_count != len(op.page_indices):
            raise PageEditFailedError(detail="wrong selected page count")
        with result._access() as access:
            access.check_selection(plan.names, removed_annotations)
            identity = Selection(tuple(range(result.page_count)), (), (), (), False)
            if access.page_digest(identity) != digest:
                raise PageEditFailedError(detail="selected page content or resources changed")
        _, _, actual = _project(result, tuple(range(result.page_count)), deadline)
        if actual.ranges != expected.ranges or actual.labels != expected.labels:
            raise PageEditFailedError(detail="selected page labels or their ranges changed")
        if actual != expected:
            raise PageEditFailedError(detail="selected page geometry or navigation changed")
    return written, report
