"""Plan and verify a form fill. Only the writer touches mutable PDF objects."""

from __future__ import annotations

import hashlib
import numbers
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from pdfacts.annotation.appearances import AppearanceKind, AppearanceStream, appearances
from pdfacts.annotation.model import AnnotationAppearance
from pdfacts.backends.protocols import ButtonChange, EmbeddedFont, TextChange, TextStream
from pdfacts.core.document import Document, _open
from pdfacts.core.errors import FillFailedError, InputError, PasswordRequiredError
from pdfacts.core.geometry import Rect
from pdfacts.core.limits import Limits
from pdfacts.core.refs import AnnotationRef, FieldRef, ObjectRef
from pdfacts.core.strings import Name
from pdfacts.core.values import Unknown
from pdfacts.forms.edit.choices import Selection, selection
from pdfacts.forms.edit.text import appearance
from pdfacts.forms.model import ChoiceOption, Field, FieldType, Widget
from pdfacts.forms.reader import fields, widgets

__all__ = ["Fill"]

_MULTILINE = 1 << 12
_NO_TOGGLE_TO_OFF = 1 << 14
_RADIO = 1 << 15
_RADIOS_IN_UNISON = 1 << 25


@dataclass(frozen=True, slots=True)
class Fill:
    """Set one AcroForm button, plain text field, combo box or list in an EditSession.

    - `field_ref`: The indirect terminal field's reference from fields() on
      the session's input. References are local to those exact bytes.
    - `value`: True checks a checkbox and False clears it. For a radio
      group pass the exact Name from the chosen widget's states. The Off
      name clears a group that allows it. Export strings are separate.
      For a combo box or list, pass a ChoiceOption from field.options.
      A list allowing multiple selections accepts a tuple of options.
      An empty tuple clears a choice field. Labels are drawn and export
      values are saved in option order.
      A string replaces plain text. The empty string clears it. Only a field with
      the effective Multiline flag accepts CR, LF and CRLF and wraps
      automatically. Wrapping affects the appearance only. Unsupported
      fonts, characters or layouts and overflow in any widget raise
      FillFailedError on apply().
    - `font`: For text or choice labels, an explicit Latin face name such as
      "Helvetica" or the bytes of a static TrueType font that you may embed.
      The latter requires pdfacts[fonts]. None keeps the original font
      rules. The choice applies to this edit's appearances only.
    - `subset`: True embeds only the glyphs needed from supplied TrueType
      bytes across this session, including their components. Use only if
      the licence permits subsetting. False keeps full-program embedding.
    - `max_auto_size`: For text and the labels of combo boxes and lists, a
      ceiling for the automatic fit that replaces the default 12 units
      where the effective size is 0, from 4 through 12. None keeps the
      default. The constructor accepts a `numbers.Real`, including `Fraction`.
      The stored float is rounded down to thousandths, and the
      field's /DA keeps size 0: only the new appearance stream carries the
      fitted size, and a positive declared size is used as declared.
      Requests for one field must agree on it, compared after the
      rounding.

    The session sets the field and all its widgets together. Re-read the
    written file for its references. A full rewrite can renumber objects.
    """

    field_ref: FieldRef
    value: bool | str | Name | ChoiceOption | tuple[ChoiceOption, ...]
    font: str | bytes | None = field(default=None, kw_only=True, repr=False)
    subset: bool = field(default=False, kw_only=True)
    max_auto_size: float | None = field(default=None, kw_only=True)

    def __init__(
        self,
        field_ref: FieldRef,
        value: bool | str | Name | ChoiceOption | tuple[ChoiceOption, ...],
        *,
        font: str | bytes | None = None,
        subset: bool = False,
        max_auto_size: numbers.Real | float | None = None,
    ) -> None:
        object.__setattr__(self, "field_ref", field_ref)
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "font", font)
        object.__setattr__(self, "subset", subset)
        if not isinstance(self.field_ref, FieldRef):
            raise TypeError("field_ref must be a FieldRef")
        if type(self.value) not in (bool, str, Name, ChoiceOption, tuple) or (
            isinstance(self.value, tuple) and any(type(o) is not ChoiceOption for o in self.value)
        ):
            raise TypeError("expected a bool, str, Name, ChoiceOption or tuple of ChoiceOptions")
        if self.font is not None and (
            type(self.font) not in (str, bytes) or isinstance(self.value, (bool, Name))
        ):
            raise TypeError("font must be a name or bytes for text or choice labels")
        if type(self.subset) is not bool:
            raise TypeError("subset must be a bool")
        if self.subset and not isinstance(self.font, bytes):
            raise TypeError("subset=True requires TrueType font bytes")
        if max_auto_size is not None and isinstance(value, (bool, Name)):
            raise TypeError("max_auto_size applies to text and choice labels")
        object.__setattr__(self, "max_auto_size", _ceiling(max_auto_size))


def _ceiling(value: numbers.Real | float | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise TypeError("max_auto_size must be a real number or None")
    if not 4 <= value <= 12:
        raise ValueError("max_auto_size is a ceiling for the automatic fit, from 4 through 12")
    if isinstance(value, numbers.Rational):
        return (value.numerator * 1000 // value.denominator) / 1000
    # Compare against each grid point as represented by a float. Multiplying
    # the input first can erase the difference from an adjacent float.
    index = bisect_right(range(12001), value, lo=4000, key=lambda n: n / 1000)
    return (index - 1) / 1000


def _object(ref: FieldRef | AnnotationRef) -> tuple[int, int]:
    if not isinstance(ref.object_number, int) or not isinstance(ref.generation, int):
        raise FillFailedError(detail="a field and its widgets must be indirect")
    return ref.object_number, ref.generation


def _requests(operations: tuple[Fill, ...]) -> dict[FieldRef, Fill]:
    requested: dict[FieldRef, Fill] = {}
    for op in operations:
        _object(op.field_ref)
        previous = requested.setdefault(op.field_ref, op)
        if previous == op:
            continue
        # A multi-selection is unordered. Keep repetitions for the
        # duplicate-pick check when resolving the field's /Opt.
        if (
            isinstance(previous.value, (tuple, ChoiceOption))
            and isinstance(op.value, (tuple, ChoiceOption))
            and previous.font == op.font
            and previous.subset == op.subset
            and previous.max_auto_size == op.max_auto_size
        ):
            left = previous.value if isinstance(previous.value, tuple) else (previous.value,)
            right = op.value if isinstance(op.value, tuple) else (op.value,)
            if len(left) == len(right) <= 4096 and Counter(left) == Counter(right):
                continue
        raise FillFailedError(
            detail="conflicting values, fonts, subset modes"
            " or automatic-size ceilings for one field"
        )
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


def _positions(found: tuple[Field, ...], requested: dict[FieldRef, Fill]) -> dict[int, Fill]:
    # The input's object numbers identify the targets. Depth-first positions
    # pair them with the corresponding fields in the written file.
    targets = {i: requested[f.ref] for i, f in enumerate(found) if f.ref in requested}
    if len(targets) != len(requested):
        raise FillFailedError(detail="no such terminal field in the input")
    return targets


def _multiline(field: Field) -> bool:
    return isinstance(field.field_flags, int) and bool(field.field_flags & _MULTILINE)


def _check_field(field: Field, names: Counter, value: object) -> None:
    if isinstance(value, (ChoiceOption, tuple)):
        # selection() already checked the kind and flags.
        kind = field.type
    else:
        kind = {bool: FieldType.CHECKBOX, str: FieldType.TEXT, Name: FieldType.RADIO}[type(value)]
    if field.type is not kind or field.in_form is not True:
        raise FillFailedError(detail=f"the field is not a known AcroForm {kind.value}")
    if not isinstance(field.name, str) or not field.name or names[field.name] != 1:
        raise FillFailedError(detail="ambiguous field name")
    if not isinstance(field.field_flags, int) or field.field_flags & 1:
        raise FillFailedError(detail="read-only field or unknown flags")
    if isinstance(value, Name):
        if field.field_flags & _RADIOS_IN_UNISON:
            raise FillFailedError(detail="RadiosInUnison is unsupported")
        if field.field_flags & ~(2 | 4 | _NO_TOGGLE_TO_OFF | _RADIO):
            raise FillFailedError(detail="unsupported radio field flags")
        if value.raw == b"Off" and field.field_flags & _NO_TOGGLE_TO_OFF:
            raise FillFailedError(detail="NoToggleToOff forbids clearing the radio group")
    if kind is FieldType.TEXT:
        # Required, NoExport, DoNotSpellCheck and DoNotScroll are compatible
        # with plain text that fits the widget in full.
        if field.field_flags & ~(2 | 4 | _MULTILINE | 1 << 22 | 1 << 23):
            raise FillFailedError(detail="unsupported text field flags")
        if field.value is not None and not isinstance(field.value, str):
            raise FillFailedError(detail="unverifiable current text value")


def _states(widget: Widget) -> tuple[Name, Name]:
    states = widget.states
    if (
        not isinstance(states, tuple)
        or len(states) != 2
        or not any(s.raw == b"Off" for s in states)
    ):
        raise FillFailedError(detail="a button needs Off and exactly one on state")
    on = next(s for s in states if s.raw != b"Off")
    # widgets() compares /AS with PDFium only through 85 decoded bytes.
    if not 1 <= len(on.raw) <= 85:
        raise FillFailedError(detail="empty or unverifiable button state name")
    return on, next(s for s in states if s.raw == b"Off")


def _check_widget(widget: Widget, page: ObjectRef) -> None:
    if not isinstance(widget.annotation_flags, int) or widget.annotation_flags & (64 | 128):
        raise FillFailedError(detail="read-only or locked widget or unknown flags")
    if not isinstance(widget.rect, Rect) or not widget.rect.width or not widget.rect.height:
        raise FillFailedError(detail="no usable widget rectangle")
    if widget.written_page is not None and widget.written_page != page:
        raise FillFailedError(detail="widget names a different or unknown page")


def _pair(widget: Widget, rows: list[AppearanceStream]) -> tuple:
    """Bind the selected stream to its state within this file, then compare
    both streams across files without using their object numbers.
    """
    if len(rows) != 2 or tuple(row.state for row in rows) != widget.states:
        raise FillFailedError(detail="cannot verify the normal button appearances")
    if rows[0].ref == rows[1].ref:
        raise FillFailedError(detail="both button states name the same appearance")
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
            raise FillFailedError(detail="missing or unreadable button appearance stream")
        if row.matrix is not None:
            try:
                row.matrix.inverse()
            except ValueError as error:
                raise FillFailedError(detail="singular button appearance matrix") from error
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
class _Radio:
    """Bind the on names to widgets in page order, independently of /Kids."""

    choice: Name
    options: set[Name] = field(default_factory=set)
    states: dict[tuple[int, int], bytes] = field(default_factory=dict)

    def select(self, widget: Widget, owner: Field, *, written: bool) -> Name:
        on, off = _states(widget)
        if on in self.options:
            raise FillFailedError(detail="duplicate radio on state")
        self.options.add(on)
        if isinstance(widget.export_value, Unknown):
            raise FillFailedError(detail="unverifiable radio export value")
        if widget.annotation_flags & (1 | 2 | 32):
            raise FillFailedError(detail="hidden radio widget")
        # A missing /V can describe a fresh, entirely unselected group.
        # A selected field needs exactly one matching on state.
        current = on if owner.value == on else off
        if widget.state != current or (written and owner.value != self.choice):
            raise FillFailedError(detail="inconsistent radio field value or widget state")
        want = on if self.choice == on else off
        self.states[_object(widget.ref)] = want.raw
        return want

    def change(self, owner: Field) -> ButtonChange:
        if not self.options:
            raise FillFailedError(detail="the radio group has no widgets on a page")
        for value in (owner.value, owner.default_value, self.choice):
            if value is not None and (
                not isinstance(value, Name) or (value.raw != b"Off" and value not in self.options)
            ):
                raise FillFailedError(detail="unknown radio selection or default")
        return ButtonChange(
            _object(owner.ref), tuple(self.states), self.choice.raw, tuple(self.states.values())
        )


@dataclass
class _Plan:
    # The same representation describes the expected and the written file.
    fields: tuple[Field, ...]
    pages: list[tuple]
    changes: tuple[ButtonChange | TextChange, ...]
    radio_signature: bytes | None
    choice_signature: bytes | None


def _subset_tag(data: bytes, characters: str, used: set[str]) -> str:
    """Reserve six capital letters, avoiding existing and planned PDF subset tags."""
    digest = hashlib.sha256(data)
    digest.update(characters.encode("utf-16-be"))
    start = int.from_bytes(digest.digest()[:8])
    for offset in range(len(used) + 1):
        number = start + offset
        letters = []
        for _ in range(6):
            number, digit = divmod(number, 26)
            letters.append(chr(65 + digit))
        tag = "".join(letters)
        if tag not in used:
            used.add(tag)
            return tag
    raise FillFailedError(detail="no available font subset tag")


def _programs(
    document: Document,
    found: tuple[Field, ...],
    requests: dict[int, Fill],
    choices: dict[int, Selection],
    deadline: Callable[[], None],
) -> dict[bytes, EmbeddedFont]:
    """Assign one CID space per distinct caller program in this batch."""
    needed: dict[bytes, set[str]] = {}
    modes: dict[bytes, bool] = {}
    remaining = 32 * 1024 * 1024
    for i, op in requests.items():
        if not isinstance(op.font, bytes):
            continue
        chars = choices[i].text if i in choices else op.value
        assert isinstance(chars, str)
        if len(op.font) > 16 * 1024 * 1024:
            raise FillFailedError(detail="the font exceeds 16 MiB")
        if modes.setdefault(op.font, op.subset) != op.subset:
            raise FillFailedError(detail="conflicting subset modes for one font")
        if op.font not in needed:
            remaining -= len(op.font)
            if remaining < 0:
                raise FillFailedError(detail="the fonts exceed 32 MiB")
            needed[op.font] = set()
        if len(chars) > 4096:
            raise FillFailedError(detail="text exceeds the 4096-character limit")
        # Hard breaks consume field length and line height, never CIDs.
        if i not in choices and _multiline(found[i]):
            chars = chars.replace("\r", "").replace("\n", "")
        for char in chars:
            if not (
                32 <= ord(char) <= 126
                or 0xA1 <= ord(char) <= 0xFF
                and char != "\xad"
                or 0x3400 <= ord(char) <= 0x4DBF
                or 0x4E00 <= ord(char) <= 0x9FFF
                or char in "，。、！？：（）《》"
            ):
                raise FillFailedError(detail="unsupported character or text layout")
        needed[op.font].update(chars)
        if len(needed[op.font]) > 4096:
            raise FillFailedError(detail="more than 4096 characters for one font")
    programs = {}
    used = set()
    if any(modes.values()):
        with document._access() as access:
            used.update(access.subset_tags())
    output_left = 32 * 1024 * 1024
    for data, chars in needed.items():
        deadline()
        characters = "".join(sorted(chars))
        tag = _subset_tag(data, characters, used) if modes[data] else None
        with document._access() as access:
            programs[data] = access.embedded_font(data, characters, tag)
        deadline()
        output_left -= len(programs[data].program)
        if output_left < 0:
            raise FillFailedError(detail="the resulting fonts exceed 32 MiB")
    return programs


def _plan(
    document: Document,
    found: tuple[Field, ...],
    requests: dict[int, Fill],
    choices: dict[int, Selection],
    programs: dict[bytes, EmbeddedFont],
    *,
    written: bool,
) -> _Plan:
    targets = {i: op.value for i, op in requests.items()}
    names = Counter(f.written_name for f in found)
    for i in targets:
        _check_field(found[i], names, targets[i])
    texts = {
        i: choices[i].text if i in choices else value
        for i, value in targets.items()
        if i in choices or isinstance(value, str)
    }
    styles = {}
    if texts:
        overrides = []
        for i in texts:
            choice = requests[i].font
            overrides.append(programs[choice].name if isinstance(choice, bytes) else choice)
        with document._access() as access:
            resolved = access.text_styles(
                tuple(_object(found[i].ref) for i in texts), tuple(overrides)
            )
        for i, style in zip(texts, resolved, strict=True):
            if i in choices and style.max_length is not None:
                raise FillFailedError(detail="unexpected /MaxLen on a choice field")
            choice = requests[i].font
            if isinstance(choice, bytes):
                style = replace(style, embedded=programs[choice])
            styles[i] = style
    streams: dict[int, list[TextStream]] = defaultdict(list)
    refs: dict[int, list[tuple[int, int]]] = defaultdict(list)
    positions = {f.ref: i for i, f in enumerate(found)}
    expected = list(found)
    boxes = {i: _Target(checked) for i, checked in targets.items() if isinstance(checked, bool)}
    radios = {i: _Radio(name) for i, name in targets.items() if isinstance(name, Name)}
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
        remaining = 8 * 1024 * 1024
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
                    raise FillFailedError(detail="repeated widget in /Annots")
                seen.add(obj)
                if i in texts:
                    multiline = _multiline(field)
                    if multiline or i in choices:
                        document._deadline()
                    stream = appearance(
                        widget,
                        normal[widget.ref],
                        styles[i],
                        texts[i],
                        multiline=multiline,
                        written=written,
                        choice=choices.get(i),
                        ceiling=requests[i].max_auto_size or 12,
                    )
                    remaining -= len(stream.data)
                    if remaining < 0:
                        raise FillFailedError(detail="text appearances exceed 8 MiB on one page")
                    refs[i].append(obj)
                    streams[i].append(stream)
                    pair = (
                        styles[i],
                        stream,
                        widget.border,
                        widget.border_colour,
                        widget.background_colour,
                    )
                    expected[i] = replace(
                        field, value=choices[i].exports if i in choices else texts[i]
                    )
                elif i in radios:
                    state = radios[i].select(widget, field, written=written)
                    pair = _pair(widget, normal[widget.ref])
                    expected[i] = replace(field, value=radios[i].choice)
                else:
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
    radio_changes = tuple(radio.change(found[i]) for i, radio in radios.items())
    signature = None
    if radio_changes:
        with document._access() as access:
            signature = access.radio_signature(radio_changes)
    changes: list[ButtonChange | TextChange] = list(radio_changes)
    for i, box in boxes.items():
        if not box.objects:
            raise FillFailedError(detail="the checkbox has no widgets on a page")
        value = expected[i].value
        assert isinstance(value, Name)
        changes.append(ButtonChange(_object(found[i].ref), tuple(box.objects), value.raw))
    for i, text in texts.items():
        if not refs[i]:
            raise FillFailedError(detail="the text field has no widgets on a page")
        changes.append(
            TextChange(
                _object(found[i].ref),
                tuple(refs[i]),
                text,
                styles[i],
                tuple(streams[i]),
                choices[i].change() if i in choices else None,
            )
        )
    choice_signature = None
    if choices:
        selected = tuple(c for c in changes if isinstance(c, TextChange) and c.choice is not None)
        with document._access() as access:
            choice_signature = access.choice_signature(selected, written=written)
    if document.warnings or isinstance(document.trailer_size, Unknown):
        raise FillFailedError(detail="the file gives warnings or has no usable trailer size")
    return _Plan(tuple(expected), pages, tuple(changes), signature, choice_signature)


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
        choices = {
            i: selection(found[i], op.value)
            for i, op in targets.items()
            if isinstance(op.value, (ChoiceOption, tuple))
        }
        programs = _programs(source, found, targets, choices, deadline)
        plan = _plan(source, found, targets, choices, programs, written=False)
        if any(c.shifted for c in choices.values()):
            # A later, shorter list widget changed the common /TI. We
            # now have the maximum across every page. One more pass
            # suffices even for several lists, before any write.
            del plan
            plan = _plan(source, found, targets, choices, programs, written=False)
        with source._access() as access:
            data = access.write_fields(plan.changes)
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
        checked = _plan(result, after, targets, choices, programs, written=True)
        if checked.pages != plan.pages:
            raise FillFailedError(detail="a page, widget or appearance changed unexpectedly")
        if checked.radio_signature != plan.radio_signature:
            raise FillFailedError(detail="radio options or appearance resources changed")
        if checked.choice_signature != plan.choice_signature:
            raise FillFailedError(detail="choice options, defaults or declarations changed")
        with result._access() as access:
            access.verify_fields(checked.changes)
        return data, result.page_count
