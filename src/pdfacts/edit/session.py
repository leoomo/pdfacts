"""The edit session (docs/architecture.md, rules 3 and 4; M5b).

A change is expressed as an operation; an edit session collects operations
and applies them in one step, reopening the result and checking every
operation against its expected outcome. recover() and decrypt() stay as
they are (M5a): each is one operation applied alone, and what they do is
expressible here beside them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pdfacts.core.decryption import _decrypted
from pdfacts.core.document import _deadline, _open, _start, classified
from pdfacts.core.errors import (
    DamagedFileError,
    FillFailedError,
    FlattenFailedError,
    OverlayFailedError,
    PageEditFailedError,
    PdfactsError,
)
from pdfacts.core.limits import Limits
from pdfacts.core.recovery import _check_file, _recovered
from pdfacts.core.refs import AnnotationRef
from pdfacts.core.values import _check_str_tuple
from pdfacts.edit.pages import CropPage, RotatePage, geometry_edit
from pdfacts.edit.selection import PageSelectionReport, SelectPages, select_pages
from pdfacts.forms.edit import Fill, filled
from pdfacts.forms.edit.flatten import (
    _EVENT_ORDER,
    FlattenForms,
    RemovedAction,
    RemovedFieldAction,
    StaticLoss,
    flattened,
)
from pdfacts.overlay import PlaceImage, PlaceMark, PlaceText, placed

__all__ = [
    "Decrypt",
    "EditSession",
    "Edited",
    "FlattenForms",
    "RemovedAction",
    "RemovedFieldAction",
    "StaticLoss",
    "Rewrite",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class Edited:
    """A file written by the edit session, checked against its operations.

    - `data`: The written file.
    - `page_count`: Pages in the written file.
    - `warnings`: What QPDF reported while it read and wrote.
    - `generated_appearances`: Input widgets for which flattening drew
      a new checkbox outline, in page and annotation order. Compatible
      mode creates a frame and static mode can draw a device hairline.
      Empty by default. A static copy can also have removed actions.
      These references identify the original widgets, absent from the copy.
    - `removed_actions`: Triggers discarded by static flattening, in input
      page and annotation order, then primary click, keystroke, format,
      validation and focus. A click reports its ordered hide/show instructions
      or the number of fields excluded from a reset.
      Empty by default.
      Review these before sharing the copy. Their order is independent
      of generated artwork. They do not describe the effects of running code.
    - `static_loss`: Counts of discarded form features, triggers owned by
      separate fields and input widgets with normalized drawings,
      intersecting markers or screen-only artwork.
      Present on every static copy, even without events.
      None for all other operations.
    - `carried`: Page map and changes to navigation and forms for SelectPages.
      None for other sessions.
    """

    data: bytes = field(repr=False)
    page_count: int
    warnings: tuple[str, ...]
    generated_appearances: tuple[AnnotationRef, ...] = ()
    removed_actions: tuple[RemovedAction, ...] = ()
    static_loss: StaticLoss | None = None
    carried: PageSelectionReport | None = None

    def __post_init__(self) -> None:
        _check_file(self.data, self.page_count)
        if self.carried is not None:
            if not isinstance(self.carried, PageSelectionReport):
                raise TypeError("expected a PageSelectionReport")
            if sum(i is not None for i in self.carried.page_map) != self.page_count:
                raise ValueError("the page selection does not match the output count")
        _check_str_tuple("warnings", self.warnings)
        if type(self.generated_appearances) is not tuple:
            raise TypeError("generated_appearances must be a tuple")
        previous = (-1, -1)
        seen = set()
        drawn = set()
        for ref in self.generated_appearances:
            if not isinstance(ref, AnnotationRef):
                raise TypeError("generated_appearances holds AnnotationRef values")
            position = (ref.page_index, ref.annotation_index)
            obj = (ref.object_number, ref.generation)
            if (
                ref.kind != "Widget"
                or not isinstance(ref.object_number, int)
                or not isinstance(ref.generation, int)
                or ref.page_index >= self.page_count
                or position <= previous
                or obj in seen
            ):
                raise ValueError(
                    "expected unique indirect input widgets in page and annotation order"
                )
            previous = position
            seen.add(obj)
            drawn.add(position)
        if type(self.removed_actions) is not tuple:
            raise TypeError("removed_actions must be a tuple")
        if self.static_loss is not None and not isinstance(self.static_loss, StaticLoss):
            raise TypeError("static_loss must be a StaticLoss or None")
        if drawn and self.static_loss is None and self.removed_actions:
            raise ValueError("widget triggers with drawings require a static loss receipt")
        # A generated checkbox may have a click at the very same input
        # slot. A text event cannot own that drawing.
        generated = set(self.generated_appearances)
        order = ("A", *_EVENT_ORDER)
        previous = (-1, -1)
        prior = None
        focused = set()
        clicked = set()
        for action in self.removed_actions:
            if not isinstance(action, RemovedAction):
                raise TypeError("removed_actions holds RemovedAction values")
            ref = action.widget
            position = (ref.page_index, ref.annotation_index)
            obj = (ref.object_number, ref.generation)
            if action.event == "A" and self.static_loss is None:
                raise ValueError("a primary click requires a static loss receipt")
            if action.event == "A":
                clicked.add(obj)
            if action.event == "Fo":
                if self.static_loss is None or obj in clicked:
                    raise ValueError("focus requires a blank widget without a click")
                focused.add(obj)
            if self.static_loss and action.reset_exclusions > self.static_loss.fields:
                raise ValueError("more reset exclusions than fields")
            if position == previous and prior is not None:
                if (
                    ref != prior.widget
                    or ref in generated
                    or order.index(prior.event) >= order.index(action.event)
                ):
                    raise ValueError("expected one widget and unique triggers in event order")
            elif (
                ref.page_index >= self.page_count
                or position <= previous
                or (
                    (position in drawn or obj in seen)
                    and not (action.event == "A" and ref in generated)
                )
            ):
                raise ValueError("expected unique input widgets in page and annotation order")
            previous = position
            seen.add(obj)
            prior = action
        if self.static_loss is None:
            return
        loss = self.static_loss
        listed = (
            loss.normalized_markers
            + loss.screen_only_widgets
            + loss.overlapping_markers
            + loss.normalized_spaces
            + loss.overprint_widgets
        )
        if (
            not generated.issuperset(loss.cmyk_hairlines)
            or len(focused) > loss.blank_widgets
            or any((ref.object_number, ref.generation) in focused for ref in listed)
            or len(drawn) + len(listed) + loss.blank_widgets > loss.widgets
            or any(
                ref.page_index >= self.page_count or (ref.page_index, ref.annotation_index) in drawn
                for ref in listed
            )
            or not {(ref.object_number, ref.generation) for ref in listed}.isdisjoint(
                (ref.object_number, ref.generation) for ref in self.generated_appearances
            )
            or any(
                (ref.object_number, ref.generation) in seen
                for ref in loss.overlapping_markers + loss.normalized_spaces
            )
            or len(seen) > loss.widgets
            or any(
                (item.field.object_number, item.field.generation) in seen
                for item in loss.field_actions
            )
        ):
            raise ValueError("inconsistent static action owners")


class EditSession:
    """Operations on one file, applied and checked when apply() is called.

    `Rewrite` is what recover() does and `Decrypt` what decrypt() does: the
    session runs their code. An empty session is one `Rewrite`. A damaged
    file is decrypted only with a `Rewrite` beside the `Decrypt`, which
    rebuilds it first. The order of Rewrite and Decrypt changes nothing.

    Use SelectPages alone.
    Use RotatePage and CropPage together in their own session.
    Use PlaceImage, PlaceMark and PlaceText in their own session, in painting order.

    One or more `Fill` operations set checkboxes, radio groups, plain
    text, combo boxes and list boxes in one verified rewrite of an
    unencrypted, unsigned AcroForm. Keep other operations separate.
    Use `FlattenForms` alone in a new session on the saved bytes to
    paint the selected appearances into ordinary page content.
    """

    def __init__(self, data: bytes, *, password: str | None = None) -> None:
        if not isinstance(data, bytes):
            raise TypeError(f"data must be bytes, not {type(data).__name__}")
        self._data = data
        self._password = password
        self._operations: list[
            Rewrite
            | Decrypt
            | Fill
            | FlattenForms
            | PlaceImage
            | PlaceMark
            | PlaceText
            | RotatePage
            | CropPage
            | SelectPages
        ] = []

    def add(
        self,
        operation: Rewrite
        | Decrypt
        | Fill
        | FlattenForms
        | PlaceImage
        | PlaceMark
        | PlaceText
        | RotatePage
        | CropPage
        | SelectPages,
    ) -> EditSession:
        """One more operation; overlays are painted in the order added."""
        if not isinstance(
            operation,
            (
                Rewrite,
                Decrypt,
                Fill,
                FlattenForms,
                PlaceImage,
                PlaceMark,
                PlaceText,
                RotatePage,
                CropPage,
                SelectPages,
            ),
        ):
            raise TypeError(
                "expected Rewrite, Decrypt, Fill, FlattenForms, PlaceImage, "
                "PlaceMark, PlaceText, RotatePage, CropPage or SelectPages, "
                f"got {type(operation).__name__}"
            )
        self._operations.append(operation)
        return self

    def apply(
        self,
        *,
        limits: Limits | None = None,
    ) -> Edited:
        """The file with every operation applied, checked.

        Raises what recover() raises for a `Rewrite` and what decrypt()
        raises for a `Decrypt`. A file that failed a check is not returned.
        max_bytes holds the input, and deadline_seconds counts from the start
        of apply(). The session stays as it is and can be applied again.

        For `Fill`, raises the errors of opening and reading the form and
        FillFailedError on a conflicting, unsupported or unverifiable change,
        including combining Fill with Rewrite or Decrypt. See
        docs/conventions.md, "Filling checkboxes", "Filling text",
        "Filling multiline text", "Filling radio buttons" and
        "Filling combo boxes and lists".

        For page edits, conflicting operations, encrypted or signed inputs
        and failed verification raise PageEditFailedError.

        For `PlaceImage`, `PlaceMark` and `PlaceText`, mixing with other edits,
        unsupported input or failed verification raises OverlayFailedError.

        For `FlattenForms`, opening, reading and limit errors still apply.
        Identical modes collapse. Raises FlattenFailedError on conflicting
        modes, a mixed session, an unsupported form or
        failed verification. See "Flattening forms" in docs/conventions.md.
        """
        operations = tuple(self._operations) or (Rewrite(),)
        started, clock = _start()
        limits = classified(self._data, self._password, limits)
        deadline = _deadline(limits.deadline_seconds, started, clock)
        if any(isinstance(op, SelectPages) for op in operations):
            op = operations[0]
            if len(operations) != 1 or not isinstance(op, SelectPages):
                raise PageEditFailedError(detail="SelectPages requires its own session")
            data, report = select_pages(self._data, self._password, limits, deadline, op)
            deadline()
            return Edited(data=data, page_count=len(op.page_indices), warnings=(), carried=report)
        changes = tuple(op for op in operations if isinstance(op, (RotatePage, CropPage)))
        if changes:
            if len(changes) != len(operations):
                raise PageEditFailedError(detail="page edits require their own session")
            data, pages = geometry_edit(self._data, self._password, limits, deadline, changes)
            deadline()
            return Edited(data=data, page_count=pages, warnings=())
        overlays = tuple(
            op for op in operations if isinstance(op, (PlaceImage, PlaceMark, PlaceText))
        )
        if overlays:
            if len(overlays) != len(operations):
                raise OverlayFailedError(detail="overlays require their own session")
            data, pages = placed(self._data, self._password, limits, deadline, overlays)
            deadline()
            return Edited(data=data, page_count=pages, warnings=())
        if any(isinstance(op, FlattenForms) for op in operations):
            if not all(isinstance(op, FlattenForms) for op in operations):
                raise FlattenFailedError(detail="FlattenForms requires its own session")
            modes = {op.mode for op in operations if isinstance(op, FlattenForms)}
            if len(modes) != 1:
                raise FlattenFailedError(detail="conflicting FlattenForms modes")
            data, pages, generated, removed, loss = flattened(
                self._data, self._password, limits, deadline, mode=modes.pop()
            )
            deadline()
            return Edited(
                data=data,
                page_count=pages,
                warnings=(),
                generated_appearances=generated,
                removed_actions=removed,
                static_loss=loss,
            )
        fills = tuple(op for op in operations if isinstance(op, Fill))
        if fills:
            if len(fills) != len(operations):
                raise FillFailedError(detail="Fill cannot be combined with Rewrite or Decrypt")
            data, pages = filled(self._data, self._password, limits, deadline, fills)
            deadline()
            return Edited(data=data, page_count=pages, warnings=())
        if not any(isinstance(operation, Decrypt) for operation in operations):
            rewritten = _recovered(self._data, self._password, limits, deadline)
            deadline()
            return Edited(
                data=rewritten.data,
                page_count=rewritten.page_count,
                warnings=rewritten.warnings,
            )
        try:
            source = _open(self._data, self._password, limits, deadline)
        except DamagedFileError:
            if not any(isinstance(operation, Rewrite) for operation in operations):
                raise
        else:
            with source:
                decrypted = _decrypted(source, self._data, self._password, limits, deadline)
            deadline()
            return Edited(data=decrypted.data, page_count=decrypted.page_count, warnings=())
        deadline()
        rebuilt = _recovered(self._data, self._password, limits, deadline)
        try:
            with _open(rebuilt.data, self._password, limits, deadline) as source:
                decrypted = _decrypted(source, rebuilt.data, self._password, limits, deadline)
            deadline()
        except PdfactsError as error:
            if rebuilt.warnings:
                error.add_note(
                    f"QPDF reported while it rebuilt the file: {'; '.join(rebuilt.warnings)}"
                )
            raise
        return Edited(
            data=decrypted.data, page_count=decrypted.page_count, warnings=rebuilt.warnings
        )


@dataclass(frozen=True, slots=True)
class Rewrite:
    """QPDF rebuilds the file and writes it anew (recover()'s operation)."""


@dataclass(frozen=True, slots=True)
class Decrypt:
    """QPDF writes the file anew without its encryption (decrypt()'s operation)."""
