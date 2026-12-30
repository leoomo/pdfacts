"""What this version of the library can do.

A capability is True only once it is implemented. Asking for one that is not
raises UnsupportedError: "unsupported" is a different answer from "absent"
and from "unknown" (docs/conventions.md, "Three answers").
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType


class Capability(StrEnum):
    """Something a version of pdfacts can or cannot do; see `capabilities()`.

    - `PAGE_GEOMETRY`: `Page.geometry`.
    - `USER_UNIT`: `PageGeometry.user_unit`.
    - `OBJECT_NUMBERS`: The object numbers in references.
    - `RENDERING`: `Page.render()`.
    - `RECOVERY`: `recover()`.
    - `FORMS`: `fields()` and `widgets()`.
    - `GRAPHICS`: `paths()` and `images()`.
    - `TEXT`: `glyphs()`, `words()` and `lines()`.
    - `INSPECTION`: `inspect()`.
    - `DECRYPTION`: `decrypt()`.
    - `ANNOTATIONS`: `annotations()`.
    - `FONT_POLICY_EMBEDDED_ONLY`: `FontPolicy.EMBEDDED_ONLY`.
    - `FILL_CHECKBOXES`: `Fill` with a boolean in an `EditSession`.
    - `FILL_TEXT`: `Fill` with single-line or multiline plain text in an
      `EditSession`. The field's Multiline flag enables wrapping.
      Explicit standard faces are included. Caller-supplied TrueType
      programs, including opt-in subsets, require the optional fonts extra.
    - `FILL_RADIO`: `Fill` with a radio widget's appearance state `Name`
      in an `EditSession`.
    - `FILL_CHOICES`: `Fill` with existing `ChoiceOption` entries for
      combo boxes and lists, including multiple selections and clearing.
    - `FLATTEN_FORMS`: `FlattenForms` in a separate `EditSession` on a
      supported AcroForm. Strict mode uses saved printable artwork.
      Compatible mode can draw a missing unchecked checkbox appearance.
      Static mode paints saved artwork and reports removed keystroke,
      format and validation actions on supported text fields and
      widgets. Proven blank text
      widgets without artwork add no drawing, including on supported
      packed forms. Static copies lose tooltips and field labels.
    """

    PAGE_GEOMETRY = "page-geometry"
    USER_UNIT = "user-unit"
    OBJECT_NUMBERS = "object-numbers"
    RENDERING = "rendering"
    RECOVERY = "recovery"
    FORMS = "forms"
    GRAPHICS = "graphics"
    TEXT = "text"
    INSPECTION = "inspection"
    DECRYPTION = "decryption"
    ANNOTATIONS = "annotations"
    FONT_POLICY_EMBEDDED_ONLY = "font-policy-embedded-only"
    FILL_CHECKBOXES = "fill-checkboxes"
    FILL_TEXT = "fill-text"
    FILL_RADIO = "fill-radio"
    FILL_CHOICES = "fill-choices"
    FLATTEN_FORMS = "flatten-forms"


# Each entry becomes True in the change that implements it.
_TABLE: Mapping[Capability, bool] = MappingProxyType(
    {
        Capability.PAGE_GEOMETRY: True,
        Capability.USER_UNIT: True,
        Capability.OBJECT_NUMBERS: True,
        Capability.RENDERING: True,
        Capability.RECOVERY: True,
        Capability.FORMS: True,
        Capability.GRAPHICS: True,
        Capability.TEXT: True,
        Capability.INSPECTION: True,
        Capability.DECRYPTION: True,
        Capability.ANNOTATIONS: True,
        Capability.FONT_POLICY_EMBEDDED_ONLY: True,
        Capability.FILL_CHECKBOXES: True,
        Capability.FILL_TEXT: True,
        Capability.FILL_RADIO: True,
        Capability.FILL_CHOICES: True,
        Capability.FLATTEN_FORMS: True,
    }
)


def capabilities() -> Mapping[Capability, bool]:
    """Every capability of this version, and whether it is available. Read-only."""
    return _TABLE


def require(capability: Capability | str) -> None:
    """Raise UnsupportedError when `capability` is not available.

    A name that is not a capability at all raises ValueError.
    """
    # Imported here: the errors module imports this one.
    from pdfacts.core.errors import UnsupportedError

    member = Capability(capability)
    if not _TABLE[member]:
        raise UnsupportedError(capability=member)
