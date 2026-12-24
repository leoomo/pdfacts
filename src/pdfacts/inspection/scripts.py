"""The scripts of a file's JavaScript actions, under a bound the caller gives.

A script is text the file brings: it is decoded and given back, never run,
searched or judged (docs/conventions.md, "Inspection").
"""

from __future__ import annotations

from dataclasses import dataclass

from pdfacts.core.document import Document
from pdfacts.core.refs import ObjectRef, _is_int
from pdfacts.core.strings import decode_text_string
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.inspection.report import inspect

__all__ = ["Script", "scripts"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Script:
    """The script of one action of kind `JavaScript`.

    - `action_index`: the action, as an index into
      `inspect(document).active_content.actions`.
    - `ref`: the object that holds the script; None where it is written in
      the action itself, or absent.
    - `script`: the text. Unknown, `not-read`, where it does not fit the bound
      or has a filter that cannot be held to it; `unreadable` where its data
      is damaged; `invalid-in-file` where the action has none.
    """

    action_index: int
    ref: ObjectRef | None
    script: str | Unknown

    def __post_init__(self) -> None:
        if not _is_int(self.action_index):
            raise TypeError(f"action_index must be an int, not {type(self.action_index).__name__}")
        if self.action_index < 0:
            raise ValueError(f"action_index starts at 0, not {self.action_index}")
        if self.ref is not None and not isinstance(self.ref, ObjectRef):
            raise TypeError(f"ref must be an ObjectRef or None, not {type(self.ref).__name__}")
        if not isinstance(self.script, (str, Unknown)):
            raise TypeError(f"script must be a str or Unknown, not {type(self.script).__name__}")


def scripts(document: Document, *, max_script_bytes: int) -> tuple[Script, ...] | Unknown:
    """The script of each action of kind `JavaScript`, in the order of
    `inspect(document).active_content.actions`; unknown where that is.

    All scripts together take no more than `max_script_bytes` bytes, as they stand
    in the file after decoding. A script several actions share counts once.
    One that does not fit what the scripts before it left is unknown,
    `not-read`; the ones after it are still read where they fit.

    Raises TypeError, ValueError for a negative max_script_bytes, and the errors of
    inspect() (docs/conventions.md, "Errors").
    """
    if not isinstance(document, Document):
        raise TypeError(f"a document of pdfacts, not {type(document).__name__}")
    if not _is_int(max_script_bytes):
        raise TypeError(f"max_script_bytes must be an int, not {type(max_script_bytes).__name__}")
    if max_script_bytes < 0:
        raise ValueError(f"max_script_bytes is at least 0, not {max_script_bytes}")
    content = inspect(document).active_content
    if isinstance(content, Unknown):
        return content
    if isinstance(content.actions, Unknown):
        return content.actions
    with document._access() as access:
        rows = access.action_scripts(max_script_bytes)
    # The text of each object, decoded once.
    texts: dict[tuple[int, int], str | Unknown] = {}
    found: list[Script] = []
    for row in rows:
        text = texts.get(row.written_in) if row.written_in is not None else None
        if text is None:
            text = (
                decode_text_string(row.data)
                if row.data is not None
                else Unknown(UnknownReason(row.reason), row.detail)
            )
            if row.written_in is not None:
                texts[row.written_in] = text
        ref = row.written_in and ObjectRef(
            object_number=row.written_in[0], generation=row.written_in[1]
        )
        found.append(Script(action_index=row.action, ref=ref, script=text))
    document._deadline()
    return tuple(found)
