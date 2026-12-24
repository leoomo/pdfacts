"""Values that pdfacts could not determine.

"Absent", "unknown" and "unsupported" are three different answers
(docs/conventions.md, "Three answers"). Absent is None. Unsupported is the
capability table and UnsupportedError. Unknown is this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class UnknownReason(StrEnum):
    """Why a value is unknown.

    - `ENGINES_DISAGREE`: The two engines describe the object differently.
    - `UNREADABLE`: The value could not be read from the file.
    - `INVALID`: The file contains a value that the PDF specification does not
      allow.
    - `NOT_READ`: A kind of value pdfacts does not read; a later version may.
    """

    ENGINES_DISAGREE = "engines-disagree"
    UNREADABLE = "unreadable"
    INVALID = "invalid-in-file"
    NOT_READ = "not-read"


@dataclass(frozen=True, slots=True)
class Unknown:
    """A value that could not be determined, and why.

    It has no truth value: `if value:` raises TypeError. Test it with
    `isinstance(value, pdfacts.Unknown)`. Two are equal where the reason and the
    detail are.

    - `reason`: An `UnknownReason`, for programs.
    - `detail`: What happened, for people; not to be parsed, and empty where
      there is no more to say.
    """

    reason: UnknownReason
    detail: str = ""

    def __post_init__(self) -> None:
        # UnknownReason(...) accepts a member or its value and rejects anything else.
        object.__setattr__(self, "reason", UnknownReason(self.reason))
        if not isinstance(self.detail, str):
            raise TypeError(f"detail must be a string, not {type(self.detail).__name__}")

    def __bool__(self) -> bool:
        raise TypeError(
            "an unknown value has no truth value; test it with isinstance(value, Unknown)"
        )


def _check_str_tuple(name: str, value: object) -> None:
    if type(value) is not tuple:
        raise TypeError(f"{name} must be a tuple, not {type(value).__name__}")
    for part in value:
        if type(part) is not str:
            raise TypeError(f"{name} holds str, not {type(part).__name__}")
