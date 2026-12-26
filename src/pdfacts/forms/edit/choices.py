"""Resolve a choice against the terminal field's original ordered options."""

from __future__ import annotations

from dataclasses import dataclass

from pdfacts.backends.protocols import ChoiceChange
from pdfacts.core.errors import FillFailedError
from pdfacts.forms.model import ChoiceOption, Field, FieldType

_COMBO = 1 << 17
_MULTI = 1 << 21
_COMMIT = 1 << 26


@dataclass
class Selection:
    """One selection across all widgets, including a common list viewport."""

    original: tuple[int, ...]
    indices: tuple[int, ...]
    multiple: bool
    exports: tuple[str, ...] | None
    labels: tuple[str, ...] | None
    text: str
    top: int | None = None
    shifted: bool = False

    def viewport(self, capacity: int) -> int:
        """Find the smallest top index that keeps the last pick visible everywhere."""
        last = self.indices[-1] if self.indices else 0
        top = max(0, last + 1 - capacity)
        if self.top is None:
            self.top = top
        elif top > self.top:
            self.top = top
            self.shifted = True
        return self.top

    def change(self) -> ChoiceChange:
        return ChoiceChange(self.original, self.indices, self.top, self.multiple)


def selection(field: Field, request: ChoiceOption | tuple[ChoiceOption, ...]) -> Selection:
    combo = field.type is FieldType.COMBO_BOX
    if not combo and field.type is not FieldType.LIST_BOX:
        raise FillFailedError(detail="expected a combo box or list box")
    flags = field.field_flags
    # No editing, sorting, additional values or script execution. Required
    # and CommitOnSelChange govern submission and interaction in a viewer.
    if not isinstance(flags, int) or flags & ~(2 | 4 | _COMMIT | (_COMBO if combo else _MULTI)):
        raise FillFailedError(detail="unsupported or read-only choice flags")
    multiple = bool(flags & _MULTI)
    options = field.options
    if not isinstance(options, tuple) or not 1 <= len(options) <= 4096:
        raise FillFailedError(detail="missing or excessive choice options")
    if sum(len(o.export) + len(o.display) for o in options) > 65536:
        raise FillFailedError(detail="choice strings exceed 65536 characters")
    exports = {o.export: i for i, o in enumerate(options)}
    labels = tuple(o.display for o in options)
    if len(exports) != len(options) or len(set(labels)) != len(options):
        raise FillFailedError(detail="ambiguous choice export or label")
    if any(not s or "\x00" in s or "\ufffd" in s for s in (*exports, *labels)):
        raise FillFailedError(detail="empty or unverifiable choice text")

    def current(value: object) -> tuple[int, ...]:
        if value is None:
            return ()
        if not isinstance(value, tuple) or len(value) > (len(options) if multiple else 1):
            raise FillFailedError(detail="invalid choice value or default")
        positions = tuple(exports.get(v, -1) for v in value)
        if -1 in positions or positions != tuple(sorted(set(positions))):
            raise FillFailedError(detail="unknown or unordered choice value or default")
        return positions

    original = current(field.value)
    current(field.default_value)
    picks = request if isinstance(request, tuple) else (request,)
    if len(picks) > (len(options) if multiple else 1):
        raise FillFailedError(detail="too many selections for this choice field")
    indices = tuple(sorted(exports.get(o.export, -1) for o in picks))
    if len(set(indices)) != len(indices) or any(
        o.export not in exports or o != options[exports[o.export]] for o in picks
    ):
        raise FillFailedError(detail="duplicate or unknown choice option")
    chosen = tuple(options[i].export for i in indices) or None
    if combo:
        text = labels[indices[0]] if indices else ""
    else:
        text = "".join(labels)
    if len(text) > 4096 or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in text):
        raise FillFailedError(detail="unsupported or excessive choice labels")
    if any(not labels[i].strip() for i in indices) or (
        not combo and any(not s.strip() for s in labels)
    ):
        raise FillFailedError(detail="blank choice label")
    return Selection(original, indices, multiple, chosen, None if combo else labels, text)
