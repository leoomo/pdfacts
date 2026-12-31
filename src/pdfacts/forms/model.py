"""Field and Widget: the facts of a form's field and of one widget of it."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

# typing.get_type_hints() looks for the names in the inherited part of Widget's
# constructor here, not in the module of Annotation.
from pdfacts.annotation.model import Annotation, AnnotationAppearance  # noqa: F401
from pdfacts.core.geometry import DeviceColour, Rect, _finite_float  # noqa: F401
from pdfacts.core.refs import AnnotationRef, FieldRef, ObjectRef  # noqa: F401
from pdfacts.core.strings import Name
from pdfacts.core.values import Unknown, _check_str_tuple

__all__ = ["BorderStyle", "ChoiceOption", "DeviceColour", "Field", "FieldType", "Widget"]


class FieldType(StrEnum):
    """What a terminal field is: its `/FT`, and for buttons and choices its
    flags too.

    - `TEXT`: `/Tx`.
    - `CHECKBOX`, `RADIO`, `PUSHBUTTON`: `/Btn`, by the flags Radio and
      Pushbutton.
    - `COMBO_BOX`, `LIST_BOX`: `/Ch`, with and without the flag Combo.
    - `SIGNATURE`: `/Sig`.
    """

    TEXT = "text"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    PUSHBUTTON = "pushbutton"
    COMBO_BOX = "combo-box"
    LIST_BOX = "list-box"
    SIGNATURE = "signature"


@dataclass(frozen=True, slots=True)
class ChoiceOption:
    """One entry of a `/Opt` array.

    - `export`: The text a form exports for it.
    - `display`: The text it is shown with; the same where the entry is one
      string.
    """

    export: str
    display: str

    def __post_init__(self) -> None:
        for name, value in (("export", self.export), ("display", self.display)):
            if type(value) is not str:
                raise TypeError(f"{name} must be a str, not {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class BorderStyle:
    """A widget's border, its `/BS` as written.

    - `width`: The `/W`, 0 or more. None where it is absent.
    - `style`: The `/S`. None where it is absent.
    """

    width: float | None
    style: Name | None

    def __post_init__(self) -> None:
        if self.width is not None:
            width = _finite_float(self.width, "width")
            if width < 0:
                raise ValueError(f"width is a finite number from 0, not {width}")
            object.__setattr__(self, "width", width)
        if self.style is not None and not isinstance(self.style, Name):
            raise TypeError(f"style must be a Name or None, not {type(self.style).__name__}")


@dataclass(frozen=True, slots=True, kw_only=True)
class Field:
    """One terminal field of the form. The type, the flags and the values are
    inherited from the fields above it where its own dictionary has none.

    - `ref`: Which field: its object, or its place in the field tree.
    - `name`: The non-empty partial names joined with `.`. Unknown where one of
      them holds a period; `written_name` has it then.
    - `partial_names`: The `/T` of the field and of those above it, from the top.
    - `type`: What the field is.
    - `field_flags`: The `/Ff` as written, from 0 to 2^32 - 1; 0 where there is
      none.
    - `label`: The `/TU`. None where there is none.
    - `value`, `default_value`: The `/V` and the `/DV`: a string for a text, a
      tuple of strings for a combo box or a list box, a Name for a check box or
      a radio button. None where there is none; unknown, `not-read`, for a
      signature and for a text written as a stream.
    - `options`: The `/Opt` of a combo box or a list box. None where there is
      none, and for other types.
    - `kid_count`: The number of entries in the terminal field's `/Kids`,
      including widgets that appear on no page. None when absent, unknown
      for a non-array, a non-widget entry, a duplicate or an invalid node.
    - `in_form`: Whether the field tree of `/AcroForm /Fields` reaches the field.

    Two unknown refs with the same reason and detail are equal; group widgets
    by `field.ref` only where its `object_number` is an int.
    """

    ref: FieldRef
    name: str | Unknown
    partial_names: tuple[str, ...] | Unknown
    type: FieldType | Unknown
    field_flags: int | Unknown
    label: str | None | Unknown
    value: str | tuple[str, ...] | Name | None | Unknown
    default_value: str | tuple[str, ...] | Name | None | Unknown
    options: tuple[ChoiceOption, ...] | None | Unknown
    in_form: bool | Unknown
    kid_count: int | None | Unknown

    @property
    def written_name(self) -> str | Unknown:
        """The non-empty partial names joined with '.', also where one of
        them holds a period; the Unknown of `partial_names` where that is
        unknown. In a Field pdfacts returns, it equals `name` where `name`
        is known."""
        if isinstance(self.partial_names, Unknown):
            return self.partial_names
        return ".".join(part for part in self.partial_names if part)

    def __post_init__(self) -> None:
        if not isinstance(self.ref, FieldRef):
            raise TypeError(f"ref must be a FieldRef, not {type(self.ref).__name__}")
        if not isinstance(self.type, Unknown):
            object.__setattr__(self, "type", FieldType(self.type))
        _check_str_or_unknown("name", self.name)
        if not isinstance(self.partial_names, Unknown):
            _check_str_tuple("partial_names", self.partial_names)
        if not isinstance(self.field_flags, Unknown):
            _check_flags("field_flags", self.field_flags)
        if not (self.label is None or isinstance(self.label, (str, Unknown))):
            raise TypeError(
                f"label must be a str, None or Unknown, not {type(self.label).__name__}"
            )
        for name in ("value", "default_value"):
            value = getattr(self, name)
            if not _is_a_value(value):
                raise TypeError(
                    f"{name} must be a str, a tuple of str, a Name, None or Unknown, "
                    f"not {type(value).__name__}"
                )
        if not (self.options is None or isinstance(self.options, (tuple, Unknown))):
            raise TypeError(
                f"options must be a tuple, None or Unknown, not {type(self.options).__name__}"
            )
        if isinstance(self.options, tuple):
            for option in self.options:
                if not isinstance(option, ChoiceOption):
                    raise TypeError(f"options holds ChoiceOptions, not {type(option).__name__}")
        if self.kid_count is not None and not isinstance(self.kid_count, Unknown):
            if type(self.kid_count) is not int:
                raise TypeError(
                    "kid_count must be an int, None or Unknown,"
                    f" not {type(self.kid_count).__name__}"
                )
            if self.kid_count < 0:
                raise ValueError("kid_count cannot be negative")
        if not isinstance(self.in_form, (bool, Unknown)):
            raise TypeError(f"in_form must be a bool or Unknown, not {type(self.in_form).__name__}")


@dataclass(frozen=True, slots=True, kw_only=True)
class Widget(Annotation):
    """One widget of a page: an annotation that belongs to a field.

    - `field`: The field it shows a part of. Unknown where the file does not
      link the two both ways.
    - `states`: The names of the appearances its `/AP /N` has, in the order of
      their bytes. None where it has no such dictionary.
    - `state`: The `/AS`, the state the file says is on. None where it is absent.
    - `export_value`: The entry of the field's `/Opt` for this check box or radio
      button. None where the field has no `/Opt`, and for other types.
    - `border_colour`, `background_colour`: The `/BC` and the `/BG` of the `/MK`.
      None where they are absent.
    - `border`: The `/BS`. None where it has neither a width nor a style.
    - `covered_by`: The zero-based places in the page's `/Annots` of the
      annotations after this widget that may paint over it: they intersect
      the widget's rectangle with positive area, they are not Hidden and
      not NoView. PDFium can supply missing artwork, so even entries without
      a saved appearance count. The places are unique and ascending. An empty
      tuple excludes later covering paint. A listed entry need not hide the
      widget, since PDFium can draw widgets again above ordinary annotations.
      Unknown where a rectangle or flag involved is unknown, where the normal
      appearance of an annotation involved is not decided, where an annotation
      involved has the NoZoom or NoRotate flag, where an annotation
      involved is a dictionary that names no `/Subtype` as a name (an
      entry of `/Annots` that is no dictionary paints nothing and does not
      count), or where the engines disagree on this widget or on a widget
      annotation after it — only a widget can be one the engines disagree
      on, for the other annotations come from QPDF alone.
    - `kid_index`: The widget's zero-based place in the `/Kids` of its
      terminal field. None where the widget is its own terminal field (a
      merged field and widget). Unknown wherever `field` is unknown, with
      the same reason, and where the link between the widget and its field
      does not hold ("Fields and widgets").

    Where the engines disagree on the widget, every fact but its place in
    /Annots is unknown, `engines-disagree`, also one the file does not have.
    """

    field: Field | Unknown
    # In ascending order of raw, no two equal.
    states: tuple[Name, ...] | None | Unknown
    state: Name | None | Unknown
    export_value: str | None | Unknown
    covered_by: tuple[int, ...] | Unknown
    kid_index: int | None | Unknown
    border_colour: DeviceColour | None | Unknown
    background_colour: DeviceColour | None | Unknown
    border: BorderStyle | None | Unknown

    def __post_init__(self) -> None:
        Annotation.__post_init__(self)
        if not isinstance(self.field, (Field, Unknown)):
            raise TypeError(f"field must be a Field or Unknown, not {type(self.field).__name__}")
        for name in ("states", "state"):
            value = getattr(self, name)
            if value is None or isinstance(value, Unknown):
                continue
            if not isinstance(value, tuple) and name == "states":
                raise TypeError(
                    f"states must be a tuple, None or Unknown, not {type(value).__name__}"
                )
            if name == "state" and not isinstance(value, Name):
                raise TypeError(
                    f"state must be a Name, None or Unknown, not {type(value).__name__}"
                )
        if not isinstance(self.covered_by, Unknown):
            if type(self.covered_by) is not tuple:
                raise TypeError(
                    f"covered_by must be a tuple or Unknown, not {type(self.covered_by).__name__}"
                )
            previous = None
            for place in self.covered_by:
                if type(place) is not int:
                    raise TypeError(f"covered_by holds places, not {type(place).__name__}")
                if place < 0:
                    raise ValueError("covered_by holds places from 0, not below 0")
                if previous is not None and place <= previous:
                    raise ValueError("covered_by is in ascending order of places, no two equal")
                previous = place
        if self.kid_index is not None and not isinstance(self.kid_index, Unknown):
            if type(self.kid_index) is not int:
                raise TypeError(
                    f"kid_index must be an int, None or Unknown,"
                    f" not {type(self.kid_index).__name__}"
                )
            if self.kid_index < 0:
                raise ValueError("kid_index is a zero-based place, not below 0")
        if not isinstance(self.states, (tuple, Unknown)) and self.states is not None:
            raise TypeError(
                f"states must be a tuple, None or Unknown, not {type(self.states).__name__}"
            )
        if isinstance(self.states, tuple):
            previous = None
            for one in self.states:
                if not isinstance(one, Name):
                    raise TypeError(f"states holds Names, not {type(one).__name__}")
                if previous is not None and one.raw <= previous.raw:
                    raise ValueError("states are in ascending order of raw, no two equal")
                previous = one
        if self.state is not None and not isinstance(self.state, (Name, Unknown)):
            raise TypeError(
                f"state must be a Name, None or Unknown, not {type(self.state).__name__}"
            )
        if not (self.export_value is None or isinstance(self.export_value, (str, Unknown))):
            raise TypeError(
                f"export_value must be a str, None or Unknown, "
                f"not {type(self.export_value).__name__}"
            )
        for name in ("border_colour", "background_colour"):
            value = getattr(self, name)
            if not (value is None or isinstance(value, (DeviceColour, Unknown))):
                raise TypeError(
                    f"{name} must be a DeviceColour, None or Unknown, not {type(value).__name__}"
                )
        if not (self.border is None or isinstance(self.border, (BorderStyle, Unknown))):
            raise TypeError(
                f"border must be a BorderStyle, None or Unknown, not {type(self.border).__name__}"
            )


def _check_str_or_unknown(name: str, value: object) -> None:
    if not isinstance(value, (str, Unknown)):
        raise TypeError(f"{name} must be a str or Unknown, not {type(value).__name__}")


def _check_flags(name: str, value: object) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an int, not {type(value).__name__}")
    if not 0 <= value <= 2**32 - 1:
        raise ValueError(f"{name} is a 32-bit flag field, not {value}")


def _is_a_value(value: object) -> bool:
    if isinstance(value, (str, Name, Unknown)) or value is None:
        return True
    if type(value) is tuple:
        return all(type(part) is str for part in value)
    return False
