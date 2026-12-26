"""Plan whole-form appearance placement from the checked form and page facts."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from pdfacts.annotation.appearances import AppearanceKind, AppearanceStream, appearances
from pdfacts.annotation.model import AnnotationAppearance
from pdfacts.annotation.reader import annotations
from pdfacts.backends.protocols import FlatPage, FlatWidget
from pdfacts.core.document import Document, _open
from pdfacts.core.errors import FlattenFailedError, InputError, PasswordRequiredError
from pdfacts.core.geometry import Matrix, Rect
from pdfacts.core.limits import Limits
from pdfacts.core.refs import AnnotationRef, FieldRef, ObjectRef, PageRef
from pdfacts.core.strings import Name
from pdfacts.core.values import Unknown
from pdfacts.forms.model import Field, FieldType, Widget
from pdfacts.forms.reader import fields, widgets


@dataclass(frozen=True, slots=True)
class FlattenForms:
    """Paint a supported AcroForm's existing normal appearances into a new PDF.

    Use alone in an EditSession, after saving any fills. Every field must
    have visible, printable widgets with verifiable artwork. The result has
    no AcroForm or widgets. The input remains interactive.

    On supported tagged forms, existing Form elements keep their logical
    order and refer to marked page content in the copy. Every widget must
    have a verified structure association. No accessibility text is
    inferred. See "Flattening tagged forms" in docs/conventions.md.
    This operation does not redact data, prevent editing or establish
    PDF/UA or PDF/A conformance.
    """


def _ref(obj: ObjectRef | PageRef | AnnotationRef | FieldRef) -> tuple[int, int]:
    if not isinstance(obj.object_number, int) or not isinstance(obj.generation, int):
        raise FlattenFailedError(detail="indirect fields, widgets and pages required")
    return obj.object_number, obj.generation


def _ready(doc: Document) -> None:
    with doc._access() as access:
        if access.security_handler_revision() is not None:
            raise FlattenFailedError(detail="the input is encrypted")
        if access.qpdf_unknown is not None:
            raise FlattenFailedError(detail="unverifiable object identity")


def _clean(doc: Document) -> None:
    if doc.warnings or isinstance(doc.trailer_size, Unknown):
        raise FlattenFailedError(detail="document warnings or unknown trailer size")


def _place(rect: Rect, art: AnnotationAppearance) -> bytes:
    """Map the bounds *after* the Form's own matrix into the annotation rectangle."""
    if not isinstance(art.bbox, Rect) or isinstance(art.matrix, Unknown):
        raise FlattenFailedError(detail="invalid appearance box or matrix")
    matrix = art.matrix or Matrix(1, 0, 0, 1, 0, 0)
    try:
        matrix.inverse()
        transformed = matrix.apply_rect(art.bbox)
    except ValueError as exc:
        raise FlattenFailedError(detail="singular or unusable appearance matrix") from exc
    for box in (rect, art.bbox, transformed):
        if (
            min(box.width, box.height) < 0.001
            or max(abs(v) for v in (box.x0, box.y0, box.x1, box.y1)) > 1e6
        ):
            raise FlattenFailedError(detail="unusable widget or appearance bounds")
    sx, sy = rect.width / transformed.width, rect.height / transformed.height
    tx, ty = rect.x0 - sx * transformed.x0, rect.y0 - sy * transformed.y0
    if not (1e-6 <= min(sx, sy) and max(sx, sy, abs(tx), abs(ty)) <= 1e6):
        raise FlattenFailedError(detail="excessive appearance placement")
    return b" ".join(f"{n:.12f}".rstrip("0").rstrip(".").encode() for n in (sx, 0, 0, sy, tx, ty))


def _selected(
    widget: Widget, normal: list[AppearanceStream], owner: Field, names: set[Name]
) -> AnnotationAppearance:
    art = widget.appearance
    if not isinstance(art, AnnotationAppearance):
        raise FlattenFailedError(detail="no verified normal appearance")
    if owner.type in (FieldType.CHECKBOX, FieldType.RADIO):
        states = widget.states
        if (
            not isinstance(states, tuple)
            or len(states) != 2
            or not any(s.raw == b"Off" for s in states)
        ):
            raise FlattenFailedError(detail="ambiguous button appearances")
        on = next(s for s in states if s.raw != b"Off")
        if not 1 <= len(on.raw) <= 85 or (owner.type is FieldType.RADIO and on in names):
            raise FlattenFailedError(detail="ambiguous button state")
        names.add(on)
        wanted = on.raw if owner.value == on else b"Off"
        if not isinstance(widget.state, Name) or widget.state.raw != wanted:
            raise FlattenFailedError(detail="inconsistent field and widget states")
    elif widget.state is not None or widget.states is not None:
        raise FlattenFailedError(detail="unexpected states for variable text")
    rows = [row for row in normal if row.state == widget.state]
    if (
        len(rows) != 1
        or not isinstance(rows[0].data, bytes)
        or (rows[0].ref, rows[0].bbox, rows[0].matrix) != (art.ref, art.bbox, art.matrix)
    ):
        raise FlattenFailedError(detail="unverifiable selected normal appearance")
    return art


def _page(
    doc: Document,
    index: int,
    owners: dict[FieldRef, Field],
    names: dict[FieldRef, set[Name]],
    seen: set,
) -> FlatPage:
    page = doc.pages[index]
    group = widgets(doc, index)
    others = annotations(doc, index)
    if isinstance(group, Unknown) or isinstance(others, Unknown):
        raise FlattenFailedError(detail="unverifiable page annotations")
    count = len(group) + len(others)
    if not group:
        return FlatPage(_ref(page.ref), count, ())
    if count > 1024:
        raise FlattenFailedError(detail="more than 1024 annotations on a widget page")
    all_rows = appearances(doc, index, 8 * 1024 * 1024)
    if isinstance(all_rows, Unknown):
        raise FlattenFailedError(detail="unverifiable appearances")
    normal = defaultdict(list)
    for row in all_rows:
        if row.kind is AppearanceKind.NORMAL:
            normal[row.annotation].append(row)
    boxes = []
    for other in others:
        if not isinstance(other.rect, Rect):
            raise FlattenFailedError(detail="unknown neighbouring annotation rectangle")
        boxes.append(other.rect)
    result = []
    for widget in group:
        owner = widget.field
        if (
            not isinstance(owner, Field)
            or owners.get(owner.ref) != owner
            or _ref(widget.ref) in seen
        ):
            raise FlattenFailedError(detail="ambiguous or repeated widget")
        seen.add(_ref(widget.ref))
        flags = widget.annotation_flags
        if flags not in (4, 4 | 64):
            raise FlattenFailedError(detail="hidden, non-printing or unsupported widget flags")
        if widget.written_page is not None and (
            not isinstance(widget.written_page, ObjectRef)
            or _ref(widget.written_page) != _ref(page.ref)
        ):
            raise FlattenFailedError(detail="widget names another page")
        rect = widget.rect
        if not isinstance(rect, Rect):
            raise FlattenFailedError(detail="unknown widget rectangle")
        if any(
            rect.x0 < b.x1 and b.x0 < rect.x1 and rect.y0 < b.y1 and b.y0 < rect.y1 for b in boxes
        ):
            raise FlattenFailedError(detail="overlapping annotations have ambiguous layering")
        boxes.append(rect)
        art = _selected(widget, normal[widget.ref], owner, names[owner.ref])
        result.append(
            FlatWidget(
                widget.ref.annotation_index,
                _ref(widget.ref),
                _ref(owner.ref),
                _ref(art.ref),
                _place(rect, art),
            )
        )
    return FlatPage(_ref(page.ref), count, tuple(result))


def _plan(doc: Document) -> tuple[FlatPage, ...]:
    _ready(doc)
    found = fields(doc)
    if not isinstance(found, tuple) or not found:
        raise FlattenFailedError(detail="no verifiable AcroForm fields")
    owners = {}
    for owner in found:
        _ref(owner.ref)
        if (
            owner.in_form is not True
            or owner.ref in owners
            or not isinstance(owner.field_flags, int)
            or isinstance(owner.value, Unknown)
        ):
            raise FlattenFailedError(detail="unverifiable field tree or value")
        if owner.type not in (
            FieldType.TEXT,
            FieldType.COMBO_BOX,
            FieldType.LIST_BOX,
            FieldType.RADIO,
            FieldType.CHECKBOX,
        ):
            raise FlattenFailedError(detail="unsupported field type or signature")
        if owner.type is FieldType.TEXT and owner.field_flags & (1 << 13 | 1 << 20):
            raise FlattenFailedError(detail="password and file selection fields are unsupported")
        owners[owner.ref] = owner
    names = defaultdict(set)
    seen = set()
    pages = tuple(_page(doc, i, owners, names, seen) for i in range(doc.page_count))
    for ref, owner in owners.items():
        if ref not in names:
            raise FlattenFailedError(detail="field without a page widget")
        if owner.type in (FieldType.CHECKBOX, FieldType.RADIO):
            if owner.type is FieldType.CHECKBOX and len(names[ref]) != 1:
                raise FlattenFailedError(detail="incompatible checkbox states")
            if owner.value is not None and (
                not isinstance(owner.value, Name)
                or owner.value.raw != b"Off"
                and owner.value not in names[ref]
            ):
                raise FlattenFailedError(detail="unmatched button value")
    return pages


def flattened(
    data: bytes, password: str | None, limits: Limits, deadline: Callable[[], None]
) -> tuple[bytes, int]:
    with _open(data, password, limits, deadline) as source:
        pages = _plan(source)
        geometry = tuple(page.geometry for page in source.pages)
        if any(isinstance(page.user_unit, Unknown) for page in geometry):
            raise FlattenFailedError(detail="unknown page unit")
        _clean(source)
        with source._access() as access:
            written = access.write_flattened(pages)
    deadline()
    try:
        result = _open(written.data, None, limits, deadline)
    except (InputError, PasswordRequiredError) as exc:
        raise FlattenFailedError(detail="flattened file did not reopen") from exc
    with result:
        _ready(result)
        if result.page_count != len(pages) or fields(result) != ():
            raise FlattenFailedError(detail="changed page count or retained form fields")
        refs = []
        for i, page in enumerate(result.pages):
            kept = annotations(result, i)
            if (
                page.geometry != geometry[i]
                or widgets(result, i) != ()
                or not isinstance(kept, tuple)
                or len(kept) != pages[i].annotations - len(pages[i].widgets)
            ):
                raise FlattenFailedError(detail="changed geometry or annotation list")
            refs.append(_ref(page.ref))
        with result._access() as access:
            access.verify_flattened(tuple(refs), written.expected)
        _clean(result)
    return written.data, len(pages)
