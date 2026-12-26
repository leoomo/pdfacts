"""Plan and verify a form fill. Only the writer touches mutable PDF objects."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from pdfacts.annotation.appearances import AppearanceKind, AppearanceStream, appearances
from pdfacts.annotation.model import AnnotationAppearance
from pdfacts.backends.protocols import CheckboxChange
from pdfacts.core.document import Document, _open
from pdfacts.core.errors import FillFailedError, InputError, PasswordRequiredError
from pdfacts.core.geometry import Rect
from pdfacts.core.limits import Limits
from pdfacts.core.refs import AnnotationRef, FieldRef, ObjectRef
from pdfacts.core.strings import Name
from pdfacts.core.values import Unknown
from pdfacts.forms.model import Field, FieldType, Widget
from pdfacts.forms.reader import fields, widgets

__all__ = ["Fill"]


@dataclass(frozen=True, slots=True)
class Fill:
    """Check or uncheck one AcroForm checkbox in an EditSession.

    - `field_ref`: The indirect terminal field's reference from fields() on
      the session's input. References are local to those exact bytes.
    - `value`: True for the existing on state, False for Off. Only bool
      is accepted.

    The session sets the field and all its widgets together. Re-read the
    written file for its references. A full rewrite can renumber objects.
    """

    field_ref: FieldRef
    value: bool

    def __post_init__(self) -> None:
        if not isinstance(self.field_ref, FieldRef):
            raise TypeError("field_ref must be a FieldRef")
        if type(self.value) is not bool:
            raise TypeError("a checkbox value must be a bool")


def _object(ref: FieldRef | AnnotationRef) -> tuple[int, int]:
    if not isinstance(ref.object_number, int) or not isinstance(ref.generation, int):
        raise FillFailedError(detail="a checkbox field and its widgets must be indirect")
    return ref.object_number, ref.generation


def _requests(operations: tuple[Fill, ...]) -> dict[FieldRef, bool]:
    requested: dict[FieldRef, bool] = {}
    for op in operations:
        _object(op.field_ref)
        if requested.setdefault(op.field_ref, op.value) != op.value:
            raise FillFailedError(detail="conflicting values for one field")
    return requested


def _fields(document: Document) -> tuple[Field, ...]:
    with document._access() as access:
        if access.security_handler_revision() is not None:
            raise FillFailedError(detail="the input is encrypted")
        if access.qpdf_unknown is not None:
            raise FillFailedError(detail="the engines cannot establish object identity")
    found = fields(document)
    if isinstance(found, Unknown):
        raise FillFailedError(detail="cannot verify the field tree")
    if any(f.type is FieldType.SIGNATURE for f in found):
        raise FillFailedError(detail="a full rewrite cannot preserve a signature")
    if len({f.ref for f in found}) != len(found):
        raise FillFailedError(detail="ambiguous field references")
    return found


def _positions(found: tuple[Field, ...], requested: dict[FieldRef, bool]) -> dict[int, bool]:
    # The input's object numbers identify the targets. Depth-first positions
    # pair them with the corresponding fields in the written file.
    targets = {i: requested[f.ref] for i, f in enumerate(found) if f.ref in requested}
    if len(targets) != len(requested):
        raise FillFailedError(detail="no such terminal field in the input")
    return targets


def _check_field(field: Field, names: Counter) -> None:
    if field.type is not FieldType.CHECKBOX or field.in_form is not True:
        raise FillFailedError(detail="the field is not a known AcroForm checkbox")
    if not isinstance(field.name, str) or not field.name or names[field.name] != 1:
        raise FillFailedError(detail="ambiguous checkbox name")
    if not isinstance(field.field_flags, int) or field.field_flags & 1:
        raise FillFailedError(detail="read-only checkbox or unknown flags")


def _states(widget: Widget) -> tuple[Name, Name]:
    states = widget.states
    if (
        not isinstance(states, tuple)
        or len(states) != 2
        or not any(s.raw == b"Off" for s in states)
    ):
        raise FillFailedError(detail="a checkbox needs Off and exactly one on state")
    on = next(s for s in states if s.raw != b"Off")
    # widgets() compares /AS with PDFium only through 85 decoded bytes.
    if not 1 <= len(on.raw) <= 85:
        raise FillFailedError(detail="empty or unverifiable checkbox state name")
    return on, next(s for s in states if s.raw == b"Off")


def _check_widget(widget: Widget, page: ObjectRef) -> None:
    if not isinstance(widget.annotation_flags, int) or widget.annotation_flags & (64 | 128):
        raise FillFailedError(detail="read-only or locked widget or unknown flags")
    if not isinstance(widget.rect, Rect) or not widget.rect.width or not widget.rect.height:
        raise FillFailedError(detail="no usable checkbox rectangle")
    if widget.written_page is not None and widget.written_page != page:
        raise FillFailedError(detail="checkbox widget names a different or unknown page")


def _pair(widget: Widget, rows: list[AppearanceStream]) -> tuple:
    """Bind the selected stream to its state within this file, then compare
    both streams across files without using their object numbers.
    """
    if len(rows) != 2 or tuple(row.state for row in rows) != widget.states:
        raise FillFailedError(detail="cannot verify the normal checkbox appearances")
    if rows[0].ref == rows[1].ref:
        raise FillFailedError(detail="both checkbox states name the same appearance")
    pair = []
    for row in rows:
        if (
            row.ref is None
            or not isinstance(row.bbox, Rect)
            or not row.bbox.width
            or not row.bbox.height
            or isinstance(row.matrix, Unknown)
            or not isinstance(row.data, bytes)
        ):
            raise FillFailedError(detail="missing or unreadable checkbox appearance stream")
        if row.matrix is not None:
            try:
                row.matrix.inverse()
            except ValueError as error:
                raise FillFailedError(detail="singular checkbox appearance matrix") from error
        if widget.state == row.state and widget.appearance != AnnotationAppearance(
            ref=row.ref, bbox=row.bbox, matrix=row.matrix
        ):
            raise FillFailedError(detail="widget does not select the expected appearance")
        pair.append((row.state, row.bbox, row.matrix, hashlib.sha256(row.data).digest()))
    return tuple(pair)


@dataclass
class _Target:
    """The widgets of a field must agree even when turning them all off."""

    checked: bool
    objects: list[tuple[int, int]] = field(default_factory=list)
    on: Name | None = None
    current: Name | None = None

    def select(self, widget: Widget, owner: Field, *, written: bool) -> Name:
        on, off = _states(widget)
        if self.on is not None and self.on != on:
            raise FillFailedError(detail="incompatible checkbox on states")
        self.on = on
        self.objects.append(_object(widget.ref))
        want = on if self.checked else off
        if written:
            if widget.state != want or owner.value != want:
                raise FillFailedError(detail="the written checkbox value or state is wrong")
        else:
            for value in (owner.value, widget.state):
                if value is None:
                    continue
                if value not in (on, off) or (self.current is not None and value != self.current):
                    raise FillFailedError(detail="ambiguous current checkbox state")
                self.current = value
        return want


@dataclass
class _Plan:
    # The same representation describes the expected and the written file.
    fields: tuple[Field, ...]
    pages: list[tuple]
    changes: tuple[CheckboxChange, ...]


def _plan(
    document: Document, found: tuple[Field, ...], targets: dict[int, bool], *, written: bool
) -> _Plan:
    names = Counter(f.written_name for f in found)
    for i in targets:
        _check_field(found[i], names)
    positions = {f.ref: i for i, f in enumerate(found)}
    expected = list(found)
    boxes = {i: _Target(checked) for i, checked in targets.items()}
    seen = set()
    pages = []
    for index in range(document.page_count):
        page = document.pages[index]
        group = widgets(document, index)
        if isinstance(group, Unknown):
            raise FillFailedError(detail=f"cannot verify widgets on page {index}")
        normal = defaultdict(list)
        if any(isinstance(w.field, Field) and positions.get(w.field.ref) in targets for w in group):
            rows = appearances(document, index, max_bytes=8 * 1024 * 1024)
            if isinstance(rows, Unknown):
                raise FillFailedError(detail=f"cannot verify appearances on page {index}")
            for row in rows:
                if row.kind is AppearanceKind.NORMAL:
                    normal[row.annotation].append(row)
        placed = []
        for widget in group:
            field = widget.field
            if not isinstance(field, Field) or field.ref not in positions:
                raise FillFailedError(detail="cannot link every widget to the field tree")
            i = positions[field.ref]
            if field != found[i]:
                raise FillFailedError(detail="the field and widget readers disagree")
            state = widget.state
            pair = None
            if i in targets:
                _check_widget(
                    widget,
                    ObjectRef(object_number=page.ref.object_number, generation=page.ref.generation),
                )
                obj = _object(widget.ref)
                if obj in seen:
                    raise FillFailedError(detail="repeated checkbox widget in /Annots")
                seen.add(obj)
                state = boxes[i].select(widget, field, written=written)
                pair = _pair(widget, normal[widget.ref])
                expected[i] = replace(field, value=state)
            placed.append(
                (
                    widget.ref.annotation_index,
                    i,
                    widget.rect,
                    widget.annotation_flags,
                    widget.states,
                    state,
                    widget.export_value,
                    pair,
                )
            )
        pages.append((page.geometry, placed))
    changes = []
    for i, box in boxes.items():
        if not box.objects:
            raise FillFailedError(detail="the checkbox has no widgets on a page")
        value = expected[i].value
        assert isinstance(value, Name)
        changes.append(CheckboxChange(_object(found[i].ref), tuple(box.objects), value.raw))
    if document.warnings or isinstance(document.trailer_size, Unknown):
        raise FillFailedError(detail="the file gives warnings or has no usable trailer size")
    return _Plan(tuple(expected), pages, tuple(changes))


def filled(
    data: bytes,
    password: str | None,
    limits: Limits,
    deadline: Callable[[], None],
    operations: tuple[Fill, ...],
) -> tuple[bytes, int]:
    """Plan all changes on one input and verify one independent full rewrite."""
    requested = _requests(operations)
    deadline()
    with _open(data, password, limits, deadline) as source:
        found = _fields(source)
        targets = _positions(found, requested)
        plan = _plan(source, found, targets, written=False)
        with source._access() as access:
            data = access.write_checkboxes(plan.changes)
    deadline()
    try:
        result = _open(data, None, limits, deadline)
    except (InputError, PasswordRequiredError) as error:
        raise FillFailedError(detail="the written form does not open") from error
    with result:
        if result.page_count != len(plan.pages):
            raise FillFailedError(detail="the written form has a different page count")
        after = _fields(result)
        if len(after) != len(plan.fields) or any(
            replace(before, ref=now.ref) != now
            for before, now in zip(plan.fields, after, strict=True)
        ):
            raise FillFailedError(detail="the written fields differ from the requested result")
        checked = _plan(result, after, targets, written=True)
        if checked.pages != plan.pages:
            raise FillFailedError(detail="a page, widget or appearance changed unexpectedly")
        with result._access() as access:
            access.verify_checkboxes(checked.changes)
        return data, result.page_count
