"""Plan whole-form appearance placement from the checked form and page facts."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from pdfacts.annotation.appearances import AppearanceKind, AppearanceStream, appearances
from pdfacts.annotation.model import AnnotationAppearance
from pdfacts.annotation.reader import annotations
from pdfacts.backends.protocols import (
    MAX_EMPTY_EXTENSIONS,
    MAX_VISIBILITY_STEPS,
    STATIC_FORM_EVENTS,
    STATIC_WIDGET_EVENTS,
    ActionPlace,
    ActiveContent,
    AppearanceBinding,
    EmbeddedFile,
    FlatPage,
    FlatPlacement,
    Flattened,
    FlatWidget,
    NavigationAction,
    OffAppearance,
    RemovedTrigger,
    StaticNavigation,
)
from pdfacts.core.document import Document, _open
from pdfacts.core.errors import FlattenFailedError, InputError, PasswordRequiredError
from pdfacts.core.geometry import Matrix, Rect
from pdfacts.core.limits import Limits
from pdfacts.core.refs import AnnotationRef, FieldRef, ObjectRef, PageRef
from pdfacts.core.strings import Name, decode_text_string
from pdfacts.core.values import Unknown
from pdfacts.forms.edit.text import _colour, _numbers
from pdfacts.forms.model import Field, FieldType, Widget
from pdfacts.forms.reader import fields, widgets


@dataclass(frozen=True, slots=True, kw_only=True)
class FlattenForms:
    """Paint a supported AcroForm into a new PDF.

    - `mode`: `"strict"` (the default) uses only existing normal appearances.
      `"compatible"` also permits drawing a missing normal Off state for
      a verified unchecked checkbox. The outline can differ from a viewer's.
      `"static"` uses saved artwork where present and removes
      verified text events, visibility or reset clicks and a supported
      document script without running them. A verified
      local opening view, bookmarks and links can remain in the copy.
      Web links are still clickable. No link is followed.

    Before sharing a static copy, inspect `Edited.static_loss`,
    `Edited.generated_appearances` and `Edited.removed_actions`.
    `Edited.static_loss` counts lost form features and
    lists field triggers, intersecting markers, drawings given a Form
    subtype and screen-only widgets. An empty marker or a verified drawing
    of a single space can gain a subtype without changing the saved bytes.
    A space remains content. Intersecting nonpainting markers keep their
    distinct calls. A plain printable checkbox explicitly set to Off with
    a missing normal Off drawing can receive a gray vector hairline
    on its boundary. Print thickness depends on the device. Each such
    input widget appears in `Edited.generated_appearances`.
    `Edited.static_loss.cmyk_hairlines` lists generated outlines on
    DeviceCMYK transparency pages. Check their line widths and colour
    separations on the intended print path.
    `Edited.static_loss.overprint_widgets` identifies saved checkbox
    outlines with verified overprint settings. Check separations before
    printing. A preview cannot establish the ink on a physical press.
    `Edited.removed_actions` lists widget triggers. A primary click can
    contain multiple hide or show instructions. The copy keeps the
    opening view without resolving their targets or applying any step.
    A removed focus script is listed as Fo. The copy cannot show changes
    that would only have appeared after the widget gained focus.
    Reset clicks report the number of fields excluded from the reset.
    No field is reset. A discarded document script is counted separately.
    Saved artwork can disagree with the field value
    or with what a viewer would show after formatting. A verified blank
    text widget without artwork leaves the page beneath it visible, even
    on supported packed inputs. Static copies lose interactive tooltips
    and field accessibility labels. Local font and encoding defaults
    for editing disappear with the widgets. The copy keeps the resources
    of the saved artwork. Alternate names never supply text.
    See "Static field and page plans" in docs/conventions.md.

    See "Compatible flattening" in docs/conventions.md and inspect
    `Edited.generated_appearances` for the affected input widgets.
    Compatible and static modes can retain a structure-only strikeout
    and its closed popup. They remain outside page annotation lists and
    produce no generation receipt. Static mode reports this hidden
    review information in `StaticLoss.retained_strikeouts`.
    Readers may skip text counted by `StaticLoss.logical_artifacts` even
    though the structure tree includes it in the reading order.
    Assistive readers may also skip paragraphs counted by
    `StaticLoss.detached_layout_paragraphs`. These remain outside that order.
    Check `StaticLoss.retained_embedded_files` before sharing. Recipients
    can access retained attachments. Review their contents separately.

    Use alone in an EditSession, after saving any fills. Every field must
    have visible widgets with verifiable artwork. They must print unless
    static mode can preserve a screen-only text widget in a vector layer.
    Readers that ignore layer print settings may print it. Strict and
    compatible modes allow a plain empty text field on an untagged form
    to have no appearance on any of its widgets. See "Flattening blank
    text fields" in docs/conventions.md.
    The result has no AcroForm or widgets. The input remains interactive.

    Strict and compatible modes require verified widget associations
    on tagged forms. Existing Form elements keep their logical order.
    Static mode accepts either fully linked or independently unlinked
    widgets. Each linked widget keeps its slot, even a verified blank
    that paints nothing. Unlinked widgets get no reading position.
    No mode invents accessibility text.
    See "Flattening tagged forms" in docs/conventions.md.
    This operation does not redact data, prevent editing or establish
    PDF/UA or PDF/A conformance.
    """

    mode: str = "strict"

    def __post_init__(self) -> None:
        if type(self.mode) is not str:
            raise TypeError("mode must be a string")
        if self.mode not in ("strict", "compatible", "static"):
            raise ValueError("mode must be 'strict', 'compatible' or 'static'")


_EVENT_ORDER = tuple(event.decode("ascii") for event in STATIC_WIDGET_EVENTS)
_FIELD_EVENT_ORDER = tuple(event.decode("ascii") for event in STATIC_FORM_EVENTS)


@dataclass(frozen=True, slots=True, kw_only=True)
class RemovedAction:
    """One trigger removed from a static copy. Contains no action payload.

    - `widget`: The indirect widget in the input, before flattening.
    - `event`: `"A"` for a primary click, `"K"` for keystroke, `"F"` for
      format, `"V"` for validation or `"Fo"` for focus.
    - `kind`: `"Hide"` or `"ResetForm"` for a primary click, or `"JavaScript"`
      for a text event.
    - `reset_exclusions`: Number of distinct fields excluded from a reset,
      zero for other events. No field names are reported.
    - `hide`: In instruction order, True for hide and False for show.
      A visibility click has 1 to 32 entries. Other actions have none. These are
      declarations only. No target is looked up or reported.
    """

    widget: AnnotationRef
    event: str
    kind: str
    hide: tuple[bool, ...] = ()
    reset_exclusions: int = 0

    @property
    def hide_count(self) -> int:
        """Number of hide instructions discarded with this trigger."""
        return self.hide.count(True)

    @property
    def show_count(self) -> int:
        """Number of show instructions discarded with this trigger."""
        return self.hide.count(False)

    def __post_init__(self) -> None:
        if not isinstance(self.widget, AnnotationRef):
            raise TypeError("widget must be an AnnotationRef")
        if (
            self.widget.kind != "Widget"
            or type(self.widget.object_number) is not int
            or type(self.widget.generation) is not int
        ):
            raise ValueError("expected an indirect input widget")
        if type(self.hide) is not tuple or any(type(flag) is not bool for flag in self.hide):
            raise TypeError("hide must be a tuple of booleans")
        if type(self.reset_exclusions) is not int:
            raise TypeError("reset_exclusions must be an integer")
        if type(self.kind) is str and self.kind == "ResetForm":
            if (
                type(self.event) is not str
                or self.event != "A"
                or self.hide
                or not 1 <= self.reset_exclusions <= 4096
            ):
                raise ValueError("expected a primary reset with a bounded exclusion list")
            return
        if self.reset_exclusions:
            raise ValueError("unexpected reset exclusions")
        if type(self.event) is str and self.event == "A":
            if (
                type(self.kind) is not str
                or self.kind != "Hide"
                or not 1 <= len(self.hide) <= MAX_VISIBILITY_STEPS
            ):
                raise ValueError("expected a bounded primary visibility action")
        else:
            _event(self.event, self.kind, _EVENT_ORDER)
            if self.hide:
                raise ValueError("unexpected visibility instructions on a field event")


def _event(event: str, kind: str, allowed: tuple[str, ...]) -> None:
    if type(event) is not str or type(kind) is not str:
        raise TypeError("event and kind must be strings")
    if event not in allowed or kind != "JavaScript":
        raise ValueError("expected a supported JavaScript text event")


@dataclass(frozen=True, slots=True, kw_only=True)
class RemovedFieldAction:
    """A trigger on a separate input field that a static copy discards.

    - `field`: Its indirect field owner in the original file.
    - `event`: `"K"` for keystroke, `"F"` for format or `"V"` for validation.
    - `kind`: `"JavaScript"`. No payload or field text is included.
    """

    field: FieldRef
    event: str
    kind: str

    def __post_init__(self) -> None:
        if not isinstance(self.field, FieldRef):
            raise TypeError("field must be a FieldRef")
        if type(self.field.object_number) is not int or type(self.field.generation) is not int:
            raise ValueError("expected an indirect input field")
        _event(self.event, self.kind, _FIELD_EVENT_ORDER)


@dataclass(frozen=True, slots=True, kw_only=True)
class StaticLoss:
    """What a static snapshot removes and which navigation it preserves.

    - `fields`: Number of terminal fields, including their editable values.
    - `widgets`: Number of removed widgets.
    - `blank_widgets`: Verified empty text widgets omitted for lack of artwork.
    - `discarded_widget_dates`: Modification dates lost from saved empty siblings.
    - `alternate_names`: Lost /TU declarations in the live form, including
      tooltips and accessibility labels.
    - `discarded_field_declarations`: Unused text declarations outside the form
      that pointed to independently verified blank widgets.
    - `discarded_field_alternate_names`: Lost /TU labels on those declarations.
      Each accepted unused declaration has one. Neither count includes live fields.
    - `unlinked_widgets`: Widgets on tagged pages without a logical association.
      The copy introduces no reading position for them.
    - `field_actions`: Triggers on separate fields in input object order,
      then keystroke, format and validation. See also `Edited.removed_actions` for widgets.
    - `retained_links`: Number of links left on the pages, including web links.
    - `retained_bookmarks`: Number of entries in the surviving outline tree.
    - `discarded_bookmarks`: Old, unreachable bookmark entries omitted on save.
    - `cmyk_hairlines`: Input checkboxes with generated hairlines on
      DeviceCMYK transparency pages, in page and annotation order.
      Check physical line widths and separations before printing.
    - `overprint_widgets`: Input checkboxes whose saved Off outlines use
      the verified overprint pattern. The copy keeps the local settings
      and ICC profile. Check colour separations before printing.
      Other artwork can also use overprint.
    - `normalized_spaces`: Input widgets whose stored single space keeps
      its drawing and font. The copy adds a Form subtype and drops the
      widget's editing defaults. These are never counted as blanks.
    - `overlapping_markers`: Input text widgets with intersecting, verified
      nonpainting Form calls. Both drawings and their placements survive.
    - `normalized_markers`: Input widgets whose nonpainting text appearance
      received a Form subtype in the copy, in page and annotation order.
      The placement and stored bytes survive. These are separate from
      omitted blank drawings and generated checkbox artwork.
    - `discarded_widget_lists`: Unreferenced copies of complete page widget
      lists omitted on save. The widgets themselves count only once.
    - `discarded_empty_extensions`: Number of direct, empty private dictionaries
      omitted with the form, from 0 to 16. Their names are not reported.
    - `isolated_text_slots`: Preserved parent array positions for isolated
      text spans with no page mark. The copy leaves this structure defect in place.
    - `discarded_document_scripts`: Number of document script entries removed,
      zero or one. The saved view can differ from a viewer after scripts run.
    - `retained_embedded_files`: Zero or one opaque attachment still available
      to recipients. Its contents have not been checked for safety.
    - `retained_strikeouts`: Zero or one structure-only strikeout. Its closed
      popup, contents and author information can remain hidden in the copy.
    - `discarded_parent_entries`: Independent index entries removed outside
      all pages and the logical reading order.
    - `discarded_structure_titles`: Empty title records removed with those entries.
    - `discarded_unlisted_links`: Unlisted links removed with their annotation
      contents and private web actions. No target is visited.
    - `logical_artifacts`: Existing text sequences marked as artifacts on
      the page and included in the reading order. Readers may skip this text.
    - `detached_layout_paragraphs`: Paragraphs with verified layout attributes
      retained outside the logical reading order. Assistive readers may skip
      their text. Zero does not establish that all text is accessible.
    - `unowned_artifacts`: Numbered page decorations preserved at empty
      parent positions. The copy leaves these marks outside the reading order.
    - `screen_only_widgets`: Input text widgets placed in a view-on, print-off
      layer, in page and annotation order. A reader that ignores the layer's
      print settings may print this artwork.
    - `discarded_link_actions`: Retained links that lost a click action
      because the stored address had no scheme. Page and annotation text
      can still contain the address.
    """

    fields: int
    widgets: int
    blank_widgets: int
    alternate_names: int
    unlinked_widgets: int
    field_actions: tuple[RemovedFieldAction, ...]
    retained_links: int = 0
    retained_bookmarks: int = 0
    discarded_bookmarks: int = 0
    normalized_markers: tuple[AnnotationRef, ...] = ()
    discarded_widget_lists: int = 0
    discarded_empty_extensions: int = 0
    isolated_text_slots: int = 0
    screen_only_widgets: tuple[AnnotationRef, ...] = ()
    discarded_field_declarations: int = 0
    discarded_field_alternate_names: int = 0
    discarded_widget_dates: int = 0
    unowned_artifacts: int = 0
    discarded_document_scripts: int = 0
    overlapping_markers: tuple[AnnotationRef, ...] = ()
    normalized_spaces: tuple[AnnotationRef, ...] = ()
    retained_strikeouts: int = 0
    overprint_widgets: tuple[AnnotationRef, ...] = ()
    retained_embedded_files: int = 0
    cmyk_hairlines: tuple[AnnotationRef, ...] = ()
    logical_artifacts: int = 0
    detached_layout_paragraphs: int = 0
    discarded_parent_entries: int = 0
    discarded_structure_titles: int = 0
    discarded_unlisted_links: int = 0
    discarded_link_actions: int = 0

    def __post_init__(self) -> None:
        counts = (
            self.fields,
            self.widgets,
            self.blank_widgets,
            self.alternate_names,
            self.unlinked_widgets,
            self.retained_links,
            self.retained_bookmarks,
            self.discarded_bookmarks,
            self.discarded_widget_lists,
            self.discarded_empty_extensions,
            self.isolated_text_slots,
            self.unowned_artifacts,
            self.logical_artifacts,
            self.detached_layout_paragraphs,
            self.discarded_parent_entries,
            self.discarded_structure_titles,
            self.discarded_unlisted_links,
            self.retained_strikeouts,
            self.retained_embedded_files,
            self.discarded_document_scripts,
            self.discarded_field_declarations,
            self.discarded_field_alternate_names,
            self.discarded_widget_dates,
            self.discarded_link_actions,
        )
        if any(type(n) is not int for n in counts) or type(self.field_actions) is not tuple:
            raise TypeError("expected integer counts and a tuple of field actions")
        if (
            min(counts) < 0
            or not 1 <= self.fields <= self.widgets
            or self.blank_widgets > self.widgets
            or self.discarded_widget_dates
            > min(self.fields, self.blank_widgets, self.widgets - self.blank_widgets)
            or self.discarded_field_declarations != self.discarded_field_alternate_names
            or self.discarded_field_declarations > min(self.fields, self.blank_widgets)
            or (self.discarded_field_declarations and self.unlinked_widgets)
            or self.discarded_parent_entries > 64
            or self.discarded_structure_titles > 4096
            or not (
                int(bool(self.discarded_structure_titles))
                <= self.discarded_parent_entries - self.discarded_unlisted_links
                <= self.discarded_structure_titles
            )
            or self.retained_strikeouts > 1
            or self.retained_embedded_files > 1
            or self.discarded_document_scripts > 1
            or self.discarded_widget_lists > self.widgets
            or self.discarded_empty_extensions > MAX_EMPTY_EXTENSIONS
            or self.unlinked_widgets not in (0, self.widgets)
            or self.alternate_names > self.fields + self.widgets
            or self.discarded_link_actions > self.retained_links
        ):
            raise ValueError("inconsistent static loss counts")
        groups = (
            self.normalized_markers,
            self.screen_only_widgets,
            self.overlapping_markers,
            self.normalized_spaces,
            self.overprint_widgets,
            self.cmyk_hairlines,
        )
        if any(type(group) is not tuple for group in groups):
            raise TypeError("expected tuples of input widgets")
        if len(self.overlapping_markers) == 1:
            raise ValueError("expected intersecting widget pairs")
        if sum(map(len, groups)) > self.widgets - self.blank_widgets:
            raise ValueError("too many listed appearances")
        listed = set()
        slots = set()
        for group in groups:
            position = (-1, -1)
            for ref in group:
                if not isinstance(ref, AnnotationRef):
                    raise TypeError("expected an input widget reference")
                slot = (ref.page_index, ref.annotation_index)
                obj = (ref.object_number, ref.generation)
                if (
                    ref.kind != "Widget"
                    or type(ref.object_number) is not int
                    or type(ref.generation) is not int
                    or slot <= position
                    or slot in slots
                    or obj in listed
                ):
                    raise ValueError(
                        "expected unique indirect widgets in page and annotation order"
                    )
                position = slot
                slots.add(slot)
                listed.add(obj)
        # A screen-only text widget can own an ordinary formatting event.
        marked = {
            _ref(ref)
            for ref in self.normalized_markers + self.overlapping_markers + self.normalized_spaces
        }
        previous = (0, 0, -1)
        owners = set()
        for item in self.field_actions:
            if not isinstance(item, RemovedFieldAction):
                raise TypeError("field_actions holds RemovedFieldAction values")
            owner = _ref(item.field)
            owners.add(owner)
            order = (*owner, _FIELD_EVENT_ORDER.index(item.event))
            if order <= previous or len(owners) > self.fields or owner in marked:
                raise ValueError("expected unique field triggers in input object and event order")
            previous = order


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


def _check_bounds(box: Rect) -> None:
    if (
        min(box.width, box.height) < 0.001
        or max(abs(v) for v in (box.x0, box.y0, box.x1, box.y1)) > 1e6
    ):
        raise FlattenFailedError(detail="unusable widget or appearance bounds")


def _place(rect: Rect, art: AnnotationAppearance | OffAppearance | None) -> FlatPlacement:
    """Map the bounds *after* the Form's own matrix into the annotation rectangle."""
    target = (rect.x0, rect.y0, rect.x1, rect.y1)
    if art is None or isinstance(art, OffAppearance):
        return FlatPlacement(target, None)
    if not isinstance(art.bbox, Rect) or isinstance(art.matrix, Unknown):
        raise FlattenFailedError(detail="invalid appearance box or matrix")
    matrix = art.matrix or Matrix(1, 0, 0, 1, 0, 0)
    try:
        matrix.inverse()
        transformed = matrix.apply_rect(art.bbox)
    except ValueError as exc:
        raise FlattenFailedError(detail="singular or unusable appearance matrix") from exc
    _check_bounds(art.bbox)
    _check_bounds(transformed)
    placement = FlatPlacement(
        target, (transformed.x0, transformed.y0, transformed.x1, transformed.y1)
    )
    sx, sy, tx, ty = placement.fit()
    if not (1e-6 <= min(sx, sy) and max(sx, sy, abs(tx), abs(ty)) <= 1e6):
        raise FlattenFailedError(detail="excessive appearance placement")
    return placement


def _artwork_error(widget: Widget, reason: str, suffix: str = "") -> FlattenFailedError:
    ref = widget.ref
    return FlattenFailedError(
        detail=f"{reason} at input page {ref.page_index}, annotation {ref.annotation_index}{suffix}"
    )


def _unchecked(widget: Widget, rect: Rect) -> OffAppearance:
    """A local, unrotated frame. Keep the whole stroke inside the Form box."""
    bs, bc, bg = widget.border, widget.border_colour, widget.background_colour
    if (
        isinstance(bs, Unknown)
        or isinstance(bc, Unknown)
        or isinstance(bg, Unknown)
        or (bs and bs.style and bs.style.raw != b"S")
        or (bc and not bc.components)
    ):
        raise _artwork_error(widget, "unsupported unchecked checkbox decoration")
    border = bs.width if bs else None
    stroke = bc.components if bc else None
    fill = bg.components if bg else None
    line = border if border is not None else 1.0
    width, height = round(rect.width, 6), round(rect.height, 6)
    if not 0.001 <= line < min(width, height) / 2:
        raise _artwork_error(widget, "unusable unchecked checkbox border")
    data = b""
    if fill:
        data += b"q " + _colour(fill) + b" 0 0 " + _numbers(width, height) + b" re f Q\n"
    data += b"q " + _colour(stroke or (0.5,), stroke=True) + b" " + _numbers(line) + b" w "
    data += _numbers(line / 2, line / 2, width - line, height - line) + b" re S Q\n"
    return OffAppearance(
        (rect.x0, rect.y0, rect.x1, rect.y1), (width, height), border, stroke, fill, data
    )


def _hairline(widget: Widget, rect: Rect) -> OffAppearance:
    """PDFium's plain unchecked outline, in page coordinates after the graphics reset."""
    box = (rect.x0, rect.y0, rect.x1, rect.y1)
    if min(rect.width, rect.height) <= 2 or any(round(v, 6) != v for v in box):
        raise _artwork_error(widget, "unusable unchecked checkbox rectangle")
    size = (round(rect.width, 6), round(rect.height, 6))
    data = b"q 0 w 0.666667 G " + _numbers(rect.x0 or 0, rect.y0 or 0, *size) + b" re S Q\n"
    return OffAppearance(box, size, None, None, None, data)


@dataclass(slots=True)
class _FieldPlan:
    """Evidence from this terminal field's widgets, across all pages."""

    owner: Field
    on_names: set[Name] = field(default_factory=set)
    blank: bool = False
    saved: bool = False
    nonempty: bool = False
    generated: bool = False

    def record(self, widget: FlatWidget, on: Name | None, rows: list[AppearanceStream]) -> None:
        if on is not None:
            self.on_names.add(on)
        if widget.artwork is None:
            self.blank = True
        elif widget.generated is not None:
            self.generated = True
        else:
            self.saved = True
            self.nonempty |= len(rows) != 1 or rows[0].data != b""

    def check(self, static: bool) -> None:
        if not (self.blank or self.saved or self.generated):
            raise FlattenFailedError(detail="field without a page widget")
        owner = self.owner
        if owner.type not in (FieldType.CHECKBOX, FieldType.RADIO):
            return
        if (
            owner.type is FieldType.CHECKBOX
            and len(self.on_names) != 1
            and not self.generated
            and not (static and owner.value is None and owner.default_value is None)
            and (not isinstance(owner.value, Name) or owner.value.raw != b"Off")
        ):
            raise FlattenFailedError(detail="incompatible checkbox states")
        if owner.value is not None and (
            not isinstance(owner.value, Name)
            or owner.value.raw != b"Off"
            and owner.value not in self.on_names
        ):
            raise FlattenFailedError(detail="unmatched button value")


class _PageAppearances:
    """One bounded read per widget page, including nonselected streams."""

    _limit = 8 * 1024 * 1024

    def __init__(self, doc: Document, index: int):
        rows = appearances(doc, index, self._limit)
        if isinstance(rows, Unknown):
            raise FlattenFailedError(detail=f"unverifiable appearances at input page {index}")
        self.normal: dict[AnnotationRef, list[AppearanceStream]] = defaultdict(list)
        self.pressed_off: set[AnnotationRef] = set()
        self.rows = rows
        for row in rows:
            if row.kind is AppearanceKind.NORMAL:
                self.normal[row.annotation].append(row)
            elif (
                row.kind is AppearanceKind.DOWN
                and isinstance(row.state, Name)
                and row.state.raw == b"Off"
                and isinstance(row.ref, ObjectRef)
                and isinstance(row.data, bytes)
            ):
                # Diagnostic evidence only. Never offer /D to the selector.
                self.pressed_off.add(row.annotation)

    def check_budget(self, planned: list[FlatWidget]) -> None:
        added = sum(len(w.generated.data) for w in planned if w.generated is not None)
        if not added:
            return
        # The reader charges shared sources once per page. Each generated
        # drawing has its own placement and consumes its own bytes.
        used = {}
        for row in self.rows:
            if not isinstance(row.data, bytes):
                raise FlattenFailedError(detail="unreadable appearance on a page requiring artwork")
            used[row.ref] = len(row.data)
        if sum(used.values()) + added > self._limit:
            raise FlattenFailedError(detail="excessive page appearance bytes")


def _selected(
    widget: Widget,
    sources: _PageAppearances,
    plan: _FieldPlan,
    *,
    compatible: bool,
    static: bool,
    rect: Rect,
) -> tuple[AnnotationAppearance | OffAppearance | None, Name | None, ObjectRef | None]:
    """Choose artwork, the button's On name and its checkbox stream evidence."""
    normal = sources.normal[widget.ref]
    owner = plan.owner
    art = widget.appearance
    # Absence here is only a candidate. The writer must also prove absence
    # in the original syntax, including every declaration above this field.
    if (
        owner.type is FieldType.TEXT
        and art is None
        and not normal
        and widget.states is None
        and widget.state is None
        and owner.value in (None, "")
        and owner.default_value in (None, "")
    ):
        return None, None, None
    if not isinstance(art, AnnotationAppearance):
        suffix = ""
        # Report only the explicit selection and the known normal keys.
        # An absent dictionary or an unreadable Off stream is a different case.
        if (
            art is None
            and owner.type is FieldType.CHECKBOX
            and isinstance(widget.state, Name)
            and widget.state.raw == b"Off"
            and isinstance(widget.states, tuple)
            and widget.state not in widget.states
            and all(row.state != widget.state for row in normal)
        ):
            if compatible and len(widget.states) == 1 and not 1 <= len(widget.states[0].raw) <= 85:
                raise _artwork_error(widget, "unsupported checkbox on name")
            plain = (
                static
                and owner.field_flags == 0
                and widget.annotation_flags == 4
                and widget.border is None
                and widget.border_colour is None
                and widget.background_colour is None
                and len(widget.states) == 1
                and 1 <= len(widget.states[0].raw) <= 85
            )
            if (
                (compatible or plain)
                and len(widget.states) == len(normal) == 1
                and normal[0].state == widget.states[0]
                and isinstance(normal[0].data, bytes)
                and isinstance(normal[0].ref, ObjectRef)
                and owner.value in (None, widget.state)
                and owner.default_value in (None, widget.state)
                and not owner.field_flags & ~7
                and widget.export_value is None
            ):
                # The sole On state must be a usable Form, never the source of ink.
                row = normal[0]
                _place(rect, AnnotationAppearance(ref=row.ref, bbox=row.bbox, matrix=row.matrix))
                drawing = _hairline(widget, rect) if static else _unchecked(widget, rect)
                return drawing, widget.states[0], row.ref
            suffix = " (checkbox /AS /Off has no matching normal state)"
            if widget.ref in sources.pressed_off:
                suffix += " (the readable pressed Off stream cannot replace normal artwork)"
        raise _artwork_error(widget, "no verified normal appearance", suffix)
    on = None
    if owner.type in (FieldType.CHECKBOX, FieldType.RADIO):
        states = widget.states
        if (
            not isinstance(states, tuple)
            or len(states) != 2
            or not any(s.raw == b"Off" for s in states)
        ):
            raise _artwork_error(widget, "ambiguous button appearances")
        on = next(s for s in states if s.raw != b"Off")
        if not 1 <= len(on.raw) <= 85 or (owner.type is FieldType.RADIO and on in plan.on_names):
            raise _artwork_error(widget, "ambiguous button state")
        wanted = on.raw if owner.value == on else b"Off"
        if not isinstance(widget.state, Name) or widget.state.raw != wanted:
            raise _artwork_error(widget, "inconsistent field and widget states")
    elif widget.state is not None or widget.states is not None:
        raise _artwork_error(widget, "unexpected states for variable text")
    rows = [row for row in normal if row.state == widget.state]
    if (
        len(rows) != 1
        or not isinstance(rows[0].data, bytes)
        or (rows[0].ref, rows[0].bbox, rows[0].matrix) != (art.ref, art.bbox, art.matrix)
    ):
        raise _artwork_error(widget, "unverifiable selected normal appearance")
    # A non-uniform checkbox group needs proof of the On
    # state. Keep this optional until the writer has seen all siblings.
    if owner.type is FieldType.CHECKBOX and len(normal) == 2:
        for row in normal:
            if (
                row.state == on
                and isinstance(row.data, bytes)
                and isinstance(row.ref, ObjectRef)
                and isinstance(row.bbox, Rect)
                and not isinstance(row.matrix, Unknown)
            ):
                return art, on, row.ref
    return art, on, None


def _flag_reason(flags: int | Unknown) -> str:
    if isinstance(flags, Unknown):
        return "unverifiable widget flags"
    if flags & 2:
        return "hidden widget"
    if flags & 128:
        return "locked widget"
    if flags & 512:
        return "content-locked widget"
    return "unsupported widget flags"


def _page(
    doc: Document,
    index: int,
    owners: dict[FieldRef, _FieldPlan],
    seen: set,
    *,
    compatible: bool,
    static: bool,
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
    sources = _PageAppearances(doc, index)
    boxes = []
    candidates: set[int] = set()
    intersecting: set[int] = set()
    for other in others:
        if not isinstance(other.rect, Rect):
            raise FlattenFailedError(detail="unknown neighbouring annotation rectangle")
        boxes.append((other.rect, False, other.ref.annotation_index, False))
    result = []
    for widget in group:
        owner = widget.field
        plan = owners.get(owner.ref) if isinstance(owner, Field) else None
        if plan is None or plan.owner != owner or _ref(widget.ref) in seen:
            raise FlattenFailedError(detail="ambiguous or repeated widget")
        seen.add(_ref(widget.ref))
        flags = widget.annotation_flags
        screen_only = (
            static
            and flags == 0
            and plan.owner.type is FieldType.TEXT
            and isinstance(widget.appearance, AnnotationAppearance)
        )
        if flags not in (4, 4 | 64) and not screen_only:
            if static:
                raise _artwork_error(widget, _flag_reason(flags))
            raise FlattenFailedError(detail="hidden, non-printing or unsupported widget flags")
        if widget.written_page is not None and (
            not isinstance(widget.written_page, ObjectRef)
            or _ref(widget.written_page) != _ref(page.ref)
        ):
            raise FlattenFailedError(detail="widget names another page")
        rect = widget.rect
        if not isinstance(rect, Rect):
            raise FlattenFailedError(detail="unknown widget rectangle")
        _check_bounds(rect)
        art, on, on_stream = _selected(
            widget, sources, plan, compatible=compatible, static=static, rect=rect
        )
        # Keep every box for later painted neighbours. A possible pair
        # of saved markers still needs two complete storage and ink checks.
        blank = art is None
        slot = widget.ref.annotation_index
        if (
            static
            and flags == 4
            and plan.owner.type is FieldType.TEXT
            and _ref(plan.owner.ref) == _ref(widget.ref)
            and plan.owner.value is None
            and plan.owner.default_value is None
            and isinstance(art, AnnotationAppearance)
            and len(rows := sources.normal[widget.ref]) == 1
            and isinstance(rows[0].data, bytes)
            and len(rows[0].data) <= 256
            and rows[0].data.split() == [b"/Tx", b"BMC", b"EMC"]
        ):
            candidates.add(slot)
        # A device hairline straddles the boundary. Reserve a full user
        # unit on every side, including on both sides of a neighbouring pair.
        area = rect
        clearance = static and isinstance(art, OffAppearance)
        if clearance:
            area = Rect(rect.x0 - 1, rect.y0 - 1, rect.x1 + 1, rect.y1 + 1)
            geometry = page.geometry
            visible = geometry.visible_box
            if (
                geometry.rotation
                or geometry.user_unit != 1
                or area.x0 < visible.x0
                or area.y0 < visible.y0
                or area.x1 > visible.x1
                or area.y1 > visible.y1
            ):
                raise _artwork_error(widget, "unsupported page or clearance for checkbox outline")
        for b, earlier_blank, position, reserved in boxes:
            if (
                not (blank and earlier_blank)
                and area.x0 < b.x1
                and b.x0 < area.x1
                and area.y0 < b.y1
                and b.y0 < area.y1
            ):
                if slot in candidates and position in candidates:
                    intersecting.update((slot, position))
                    continue
                reason = "overlapping annotations have ambiguous layering"
                if static:
                    note = " including outline clearance" if clearance or reserved else ""
                    raise _artwork_error(
                        widget, reason, f" (conflict with annotation {position}{note})"
                    )
                raise FlattenFailedError(detail=reason)
        boxes.append((area, blank, widget.ref.annotation_index, clearance))
        try:
            artwork = _ref(art.ref) if isinstance(art, AnnotationAppearance) else art
            placement = _place(rect, art)
        except FlattenFailedError as exc:
            raise _artwork_error(widget, exc.detail) from exc
        item = FlatWidget(
            widget.ref.annotation_index,
            _ref(widget.ref),
            _ref(plan.owner.ref),
            artwork,
            placement,
            on.raw if on is not None and plan.owner.type is FieldType.CHECKBOX else None,
            _ref(on_stream) if on_stream is not None else None,
            screen_only,
        )
        plan.record(item, on, sources.normal[widget.ref])
        result.append(item)
    if intersecting:
        result = [replace(w, overlapping=True) if w.index in intersecting else w for w in result]
    sources.check_budget(result)
    return FlatPage(_ref(page.ref), count, tuple(result))


def _name_spellings(owner: Field) -> set[str]:
    """Identity checks only. Never change what the reader or writer sees."""
    name = owner.name
    parts = owner.partial_names
    if not isinstance(name, str) or not isinstance(parts, tuple) or not parts:
        return set()
    if (
        any(not part.strip() for part in parts)
        or any(not part.isprintable() for part in parts[:-1])
        or name != ".".join(parts)
    ):
        return set()
    if name.isprintable():
        return {name, name.strip()}
    # A nonempty ancestor must not mask a missing terminal after truncation.
    leaf = parts[-1]
    index = next(i for i, c in enumerate(leaf) if not c.isprintable())
    before, control, after = leaf[:index], leaf[index], leaf[index + 1 :]
    prefix = name[: -len(leaf)] + before
    if (
        not before
        or not prefix.strip()
        or not "\x01" <= control <= "\x17"
        or not after.isprintable()
    ):
        return set()
    spaced = prefix + " " + after
    return {name, prefix, prefix.strip(), prefix + after, spaced, spaced.strip()}


def _distinct_names(found: tuple[Field, ...], *, static: bool) -> bool:
    # PDFium can source a value from another field with the same name.
    # It also drops invalid UTF-8 bytes that the reader reports as U+FFFD.
    distinct = set()
    controls = False
    for owner in found:
        name = owner.name
        if not isinstance(name, str) or not name or "\ufffd" in name or name in distinct:
            return False
        distinct.add(name)
        if not name.isprintable():
            if not static:
                return False
            controls = True
    if controls:
        # Only the extension requires the stronger cross-spelling check.
        # A terminal can alias itself, but never a different terminal.
        distinct.clear()
        for owner in found:
            spellings = _name_spellings(owner)
            if not spellings or not distinct.isdisjoint(spellings):
                return False
            distinct.update(spellings)
    return True


def _plan(doc: Document, mode: str) -> tuple[tuple[FlatPage, ...], tuple[Field, ...]]:
    _ready(doc)
    static = mode == "static"
    found = fields(doc)
    if not isinstance(found, tuple) or not found:
        raise FlattenFailedError(detail="no verifiable AcroForm fields")
    owners: dict[FieldRef, _FieldPlan] = {}
    for index, owner in enumerate(found):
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
            if static:
                reason = (
                    f"unsupported {owner.type.value} field"
                    if isinstance(owner.type, FieldType)
                    else "unverifiable field type"
                )
                raise FlattenFailedError(detail=f"{reason} (input field {index})")
            raise FlattenFailedError(detail="unsupported field type or signature")
        if owner.type is FieldType.TEXT and owner.field_flags & (1 << 13 | 1 << 20):
            raise FlattenFailedError(detail="password and file selection fields are unsupported")
        owners[owner.ref] = _FieldPlan(owner)
    seen = set()
    pages = tuple(
        _page(doc, i, owners, seen, compatible=mode == "compatible", static=static)
        for i in range(doc.page_count)
    )
    # Finish page checks first, then resolve constraints across siblings.
    plans = owners.values()
    # Only a byte-empty normal can be considered alongside a missing one.
    # The writer checks both original dictionaries and the complete pair.
    if any(
        plan.blank and (plan.generated or plan.saved and (not static or plan.nonempty))
        for plan in plans
    ):
        raise FlattenFailedError(detail="mixed present and absent text appearances")
    blank = any(plan.blank for plan in plans)
    if (static or blank or any(plan.generated for plan in plans)) and not _distinct_names(
        found, static=static
    ):
        if static:
            raise FlattenFailedError(detail="ambiguous names in static copy")
        reason = "with blank text" if blank else "requiring checkbox artwork"
        raise FlattenFailedError(detail=f"ambiguous names on a form {reason}")
    for plan in plans:
        plan.check(static)
    return pages, found


def _widget_ref(page: int, index: int, ref: tuple[int, int]) -> AnnotationRef:
    return AnnotationRef(
        page_index=page,
        annotation_index=index,
        kind="Widget",
        object_number=ref[0],
        generation=ref[1],
    )


type _Slot = tuple[int, int, tuple[int, int]]


def _action_receipts(
    active: ActiveContent,
    plan: Flattened | StaticNavigation,
    widgets: dict[_Slot, FlatWidget],
    parents: set[tuple[int, int]],
    terminals: tuple[Field, ...] = (),
) -> tuple[tuple[RemovedAction, ...], tuple[RemovedFieldAction, ...]]:
    """Match both ends of each binding. Only navigation may remain on reopen."""
    if isinstance(plan, Flattened):
        evidence = plan.static
        removed = plan.removed
        if evidence is None or removed is None:
            raise FlattenFailedError(detail="missing static copy plan")
        navigation = evidence.navigation
        definitions = plan.action_objects
    else:
        navigation = plan
        evidence = None
        removed = ()
        definitions = frozenset()
    visibility = evidence.visibility if evidence else ()
    resets = evidence.resets if evidence else ()
    document_script = evidence.document_script if evidence else None
    embedded = navigation.embedded
    files = (EmbeddedFile(specification=embedded[0], streams=0),) if embedded else ()
    streams = ((embedded[1],),) if embedded else ()
    if active.embedded_files != files or active.embedded_streams != streams:
        raise FlattenFailedError(detail="unverified static embedded file inventory")
    failure = "unverified static copy actions"
    retained = set(navigation.bindings)
    discarded = set(navigation.discarded_link_actions)
    actions = {(row.action, row.kind) for row in retained}
    actions.update((row.action, row.kind) for row in discarded)
    actions.update((ref, b"GoTo") for ref in navigation.detached)
    if evidence:
        actions.update((ref, b"URI") for ref in evidence.unlisted_actions)
    actions.update((ref, b"JavaScript") for ref in definitions)
    clicks = {(v.page, v.annotation, v.owner): v.steps for v in visibility}
    instructions = {ref for v in visibility for ref, _ in v.steps}
    actions.update((ref, b"Hide") for ref in instructions)
    reset_slots = {(r.page, r.annotation, r.owner): r for r in resets}
    actions.update((r.action, b"ResetForm") for r in resets)
    terminal_names = {_ref(f.ref): f.name for f in terminals} if resets else {}
    if (
        len(reset_slots) != len(resets)
        or not reset_slots.keys().isdisjoint(clicks)
        or len(clicks) != len(visibility)
        or len(instructions) != sum(len(v.steps) for v in visibility)
        or active.misread
        or active.warnings
        or active.actions is None
        or active.triggers is None
        or active.sequences is None
        or active.xfa is not None
        or len(active.actions) != len(actions)
        or {(a.written_in, a.kind) for a in active.actions} != actions
        or any(a.next is not None for a in active.actions if a.kind != b"Hide")
        or len(active.triggers)
        != len(removed)
        + len(retained)
        + len(discarded)
        + len(clicks)
        + len(resets)
        + int(document_script is not None)
    ):
        raise FlattenFailedError(detail=failure)
    found = set()
    sequences = set()
    on_widgets = []
    for trigger in active.triggers:
        if not 0 <= trigger.action < len(active.actions):
            raise FlattenFailedError(detail=failure)
        action = active.actions[trigger.action]
        if trigger.place == ActionPlace.DOCUMENT_JAVASCRIPT:
            if (
                document_script is None
                or document_script != (trigger.owner, action.written_in)
                or trigger.page is not None
                or trigger.annotation is not None
                or trigger.event is not None
                or action.kind != b"JavaScript"
            ):
                raise FlattenFailedError(detail=failure)
            document_script = None
            continue
        if action.kind == b"ResetForm":
            slot = (trigger.page, trigger.annotation, trigger.owner)
            reset = reset_slots.pop(slot, None)
            if (
                trigger.place != ActionPlace.ANNOTATION
                or trigger.event != b"A"
                or slot not in widgets
                or reset is None
                or reset.action != action.written_in
                or type(action.flags) is not int
                or action.flags != 1
                or not reset.exclusions
                or action.fields != tuple(name for name, _ in reset.exclusions)
                or len({ref for _, ref in reset.exclusions}) != len(reset.exclusions)
            ):
                raise FlattenFailedError(detail=failure)
            for raw, ref in reset.exclusions:
                name = decode_text_string(raw)
                if (
                    terminal_names.get(ref) != name
                    or not name.isprintable()
                    or any(not part.strip() for part in name.split("."))
                ):
                    raise FlattenFailedError(detail=failure)
            on_widgets.append(
                RemovedAction(
                    widget=_widget_ref(*slot),
                    event="A",
                    kind="ResetForm",
                    reset_exclusions=len(reset.exclusions),
                )
            )
            continue
        if action.kind == b"Hide":
            slot = (trigger.page, trigger.annotation, trigger.owner)
            steps = clicks.pop(slot, None)
            if (
                trigger.place != ActionPlace.ANNOTATION
                or trigger.event != b"A"
                or slot not in widgets
                or not steps
                or len(steps) > MAX_VISIBILITY_STEPS
            ):
                raise FlattenFailedError(detail=failure)
            for i, (ref, hide) in enumerate(steps):
                if action.written_in != ref or action.kind != b"Hide" or action.hide is not hide:
                    raise FlattenFailedError(detail=failure)
                seq = action.next
                if i + 1 == len(steps):
                    if seq is not None:
                        raise FlattenFailedError(detail=failure)
                    break
                if (
                    type(seq) is not int
                    or not 0 <= seq < len(active.sequences)
                    or seq in sequences
                    or len(active.sequences[seq]) != 1
                ):
                    raise FlattenFailedError(detail=failure)
                sequences.add(seq)
                child = active.sequences[seq][0]
                if type(child) is not int or not 0 <= child < len(active.actions):
                    raise FlattenFailedError(detail=failure)
                action = active.actions[child]
            on_widgets.append(
                RemovedAction(
                    widget=_widget_ref(*slot),
                    event="A",
                    kind="Hide",
                    hide=tuple(flag for _, flag in steps),
                )
            )
            continue
        focus = trigger.place == ActionPlace.ANNOTATION and trigger.event == b"Fo"
        if trigger.place != ActionPlace.FIELD and not focus:
            event = b"OpenAction" if trigger.place == ActionPlace.DOCUMENT else b"A"
            if trigger.event != event or not isinstance(action.kind, bytes):
                raise FlattenFailedError(detail=failure)
            binding = NavigationAction(
                trigger.place,
                trigger.owner,
                trigger.page,
                trigger.annotation,
                action.written_in,
                action.kind,
            )
            if binding in discarded:
                discarded.remove(binding)
                continue
            if binding not in retained:
                raise FlattenFailedError(detail=failure)
            retained.remove(binding)
            continue
        slot = (trigger.page, trigger.annotation, trigger.owner)
        on_parent = trigger.page is None and trigger.annotation is None and trigger.owner in parents
        if focus:
            widget = widgets.get(slot)
            if (
                widget is None
                or widget.owner != trigger.owner
                or widget.artwork is not None
                or widget.screen_only
            ):
                raise FlattenFailedError(detail=failure)
        elif trigger.event not in STATIC_FORM_EVENTS or not (on_parent or slot in widgets):
            raise FlattenFailedError(detail=failure)
        if action.kind != b"JavaScript":
            raise FlattenFailedError(detail=failure)
        found.add(
            RemovedTrigger(
                trigger.page, trigger.annotation, trigger.owner, trigger.event, action.written_in
            )
        )
    if (
        clicks
        or reset_slots
        or document_script is not None
        or len(sequences) != len(active.sequences)
        or retained
        or discarded
        or len(found) != len(removed)
        or found != set(removed)
    ):
        raise FlattenFailedError(detail=failure)
    on_fields = []
    for i, index, ref, event, _ in sorted(
        removed,
        key=lambda r: (
            r.page or 0,
            r.annotation or 0,
            r.owner,
            STATIC_WIDGET_EVENTS.index(r.event),
        ),
    ):
        if i is None or index is None:
            on_fields.append(
                RemovedFieldAction(
                    field=FieldRef(object_number=ref[0], generation=ref[1], path=None),
                    event=event.decode("ascii"),
                    kind="JavaScript",
                )
            )
        else:
            widget = _widget_ref(i, index, ref)
            on_widgets.append(
                RemovedAction(widget=widget, event=event.decode("ascii"), kind="JavaScript")
            )
    on_widgets.sort(key=lambda a: (a.widget.page_index, a.widget.annotation_index))
    return tuple(on_widgets), tuple(on_fields)


def _static_receipts(
    active: ActiveContent,
    pages: tuple[FlatPage, ...],
    terminals: tuple[Field, ...],
    written: Flattened,
) -> tuple[tuple[RemovedAction, ...], StaticLoss]:
    """Bind the writer's receipts to the same checked input placements."""
    evidence = written.static
    if evidence is None:
        raise FlattenFailedError(detail="missing static copy plan")
    isolated = evidence.isolated_text_slots
    if type(isolated) is not int or isolated < 0:
        raise FlattenFailedError(detail="invalid isolated text slot count")
    artifacts = evidence.unowned_artifacts
    if type(artifacts) is not int or artifacts < 0:
        raise FlattenFailedError(detail="invalid unowned artifact count")
    extensions = evidence.discarded_empty_extensions
    if type(extensions) is not int or not 0 <= extensions <= MAX_EMPTY_EXTENSIONS:
        raise FlattenFailedError(detail="invalid static extension count")
    if type(evidence.cmyk_pages) is not tuple or any(
        type(i) is not int for i in evidence.cmyk_pages
    ):
        raise FlattenFailedError(detail="invalid process colour pages")
    cmyk = set(evidence.cmyk_pages)
    hairlines = []
    widgets: dict[_Slot, FlatWidget] = {}
    parents = set()
    blanks = 0
    screen = []
    overlapping = []
    for i, page in enumerate(pages):
        for w in page.widgets:
            slot = (i, w.index, w.widget)
            widgets[slot] = w
            if i in cmyk and w.generated is not None:
                hairlines.append(_widget_ref(*slot))
            if w.owner != w.widget:
                parents.add(w.owner)
            blanks += w.artwork is None
            if w.screen_only:
                screen.append(slot)
            if w.overlapping:
                overlapping.append(_widget_ref(*slot))
    removed, field_actions = _action_receipts(active, written, widgets, parents, terminals)
    if tuple(screen) != evidence.screen_only:
        raise FlattenFailedError(detail="changed screen-only placements")
    normalized = []
    spaces = []
    previous = (-1, -1)
    for item in written.normalized:
        position = (item.page, item.annotation)
        widget = widgets.get((*position, item.widget))
        if position <= previous or widget is None or widget.stream is None:
            raise FlattenFailedError(detail="changed static marker owner")
        previous = position
        target = spaces if item.space else normalized
        target.append(_widget_ref(item.page, item.annotation, item.widget))
    if tuple(dict.fromkeys(w.page_index for w in hairlines)) != evidence.cmyk_pages:
        raise FlattenFailedError(detail="invalid process colour placements")
    overprint = []
    for item in evidence.overprint:
        if not isinstance(item, AppearanceBinding) or item.space is not False:
            raise FlattenFailedError(detail="invalid overprint binding")
        slot = item.page, item.annotation, item.widget
        widget = widgets.get(slot)
        if widget is None or not widget.checkbox_on or widget.stream is None:
            raise FlattenFailedError(detail="changed overprint owner")
        overprint.append(_widget_ref(*slot))
    unused = evidence.discarded_field_declarations
    # _plan requires every terminal field to own at least one widget.
    fields_count = len(terminals)
    if (
        type(unused) is not int
        or not 0 <= unused <= min(blanks, fields_count)
        or (unused and evidence.unlinked)
    ):
        raise FlattenFailedError(detail="invalid unused field count")
    dates = evidence.discarded_widget_dates
    if type(dates) is not int or not 0 <= dates <= min(blanks, fields_count, len(widgets) - blanks):
        raise FlattenFailedError(detail="invalid widget date count")
    try:
        loss = StaticLoss(
            discarded_field_declarations=unused,
            discarded_widget_dates=dates,
            discarded_field_alternate_names=unused,
            normalized_markers=tuple(normalized),
            normalized_spaces=tuple(spaces),
            overprint_widgets=tuple(overprint),
            cmyk_hairlines=tuple(hairlines),
            overlapping_markers=tuple(overlapping),
            fields=fields_count,
            widgets=len(widgets),
            blank_widgets=blanks,
            alternate_names=evidence.alternate_names,
            unlinked_widgets=len(widgets) if evidence.unlinked else 0,
            field_actions=field_actions,
            retained_strikeouts=int(written.retained is not None),
            retained_embedded_files=int(evidence.navigation.embedded is not None),
            retained_links=evidence.navigation.links,
            discarded_link_actions=len(evidence.navigation.discarded_link_actions),
            retained_bookmarks=evidence.navigation.bookmarks,
            discarded_bookmarks=len(evidence.navigation.detached),
            discarded_widget_lists=evidence.discarded_widget_lists,
            discarded_empty_extensions=extensions,
            isolated_text_slots=isolated,
            unowned_artifacts=artifacts,
            logical_artifacts=evidence.logical_artifacts,
            detached_layout_paragraphs=evidence.detached_layout_paragraphs,
            discarded_parent_entries=evidence.discarded_parent_entries,
            discarded_structure_titles=evidence.discarded_structure_titles,
            discarded_unlisted_links=len(evidence.unlisted_actions),
            discarded_document_scripts=int(evidence.document_script is not None),
            screen_only_widgets=tuple(_widget_ref(*slot) for slot in screen),
        )
    except (TypeError, ValueError) as exc:
        raise FlattenFailedError(detail="invalid static loss evidence") from exc
    return removed, loss


def flattened(
    data: bytes,
    password: str | None,
    limits: Limits,
    deadline: Callable[[], None],
    *,
    mode: str,
) -> tuple[bytes, int, tuple[AnnotationRef, ...], tuple[RemovedAction, ...], StaticLoss | None]:
    loss = None
    removed: tuple[RemovedAction, ...] = ()
    with _open(data, password, limits, deadline) as source:
        pages, terminals = _plan(source, mode)
        geometry = tuple(page.geometry for page in source.pages)
        if any(isinstance(page.user_unit, Unknown) for page in geometry):
            raise FlattenFailedError(detail="unknown page unit")
        _clean(source)
        with source._access() as access:
            written = access.write_flattened(pages, mode)
            if mode == "static":
                removed, loss = _static_receipts(access.active_content(), pages, terminals, written)
        drawings = tuple(
            (i, w.index, w.widget, w.generated)
            for i, page in enumerate(pages)
            for w in page.widgets
            if w.generated is not None
        )
        if drawings != tuple(
            (item.page, item.annotation, item.widget, art) for item, art in written.generated
        ):
            raise FlattenFailedError(detail="generated checkbox plan changed")
        generated = tuple(_widget_ref(i, index, ref) for i, index, ref, _ in drawings)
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
            navigation = access.verify_flattened(tuple(refs), written)
            if mode == "static":
                if written.static is None or navigation is None:
                    raise FlattenFailedError(detail="missing static navigation")
                before = written.static.navigation
                if (
                    navigation.detached
                    or (navigation.embedded is None) != (before.embedded is None)
                    or navigation.links != before.links
                    or navigation.bookmarks != before.bookmarks
                    or len(navigation.bindings) != len(before.bindings)
                ):
                    raise FlattenFailedError(detail="changed static navigation")
                _action_receipts(access.active_content(), navigation, {}, set())
        _clean(result)
    return written.data, len(pages), generated, removed, loss
