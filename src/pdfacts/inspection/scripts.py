"""The JavaScript scripts of a file's actions, under a byte bound (#191).

A script is untrusted text: it is decoded and returned as written and never
executed, searched or judged.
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
    """One JavaScript action's script as written, and where `/JS` is written.

    `action_index` is the action's index in `inspect(document).active_content.actions`.
    `ref` is the object `/JS` is written in: the stream, an indirect string's
    own object, or None for a string written directly in the action (or where
    `/JS` is absent). `script` is the decoded text string, or `Unknown`:
    `not-read` where the script is longer than `max_bytes` or has a filter or
    predictor pdfacts does not read under a bound; `unreadable` where the
    Flate stream is damaged or truncated or QPDF warns on `/JS`; `invalid-in-file`
    where `/JS` is absent or not a string or stream.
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


def scripts(document: Document, max_bytes: int) -> tuple[Script, ...] | Unknown:
    """The scripts of every action of kind `JavaScript` under `max_bytes`.

    `max_bytes` (an int of at least 0, never a bool) bounds a script's bytes
    before it is decoded as text: no more than `max_bytes` and one byte are
    decoded for a Flate stream. Where the list of `inspect()`'s actions is
    unknown, `scripts()` is unknown with the same reason and detail.
    """
    if not isinstance(document, Document):
        raise TypeError(f"a document of pdfacts, not {type(document).__name__}")
    if not _is_int(max_bytes):
        raise TypeError(f"max_bytes must be an int, not {type(max_bytes).__name__}")
    if max_bytes < 0:
        raise ValueError(f"max_bytes is at least 0, not {max_bytes}")

    report = inspect(document)
    content = report.active_content
    if isinstance(content, Unknown):
        return content
    actions = content.actions
    if isinstance(actions, Unknown):
        return actions

    with document._access() as access:
        if access.qpdf_unknown is not None:
            return access.qpdf_unknown
        rows = access.action_scripts(max_bytes)
    document._deadline()

    found: list[Script] = []
    for action_index, objgen, data, reason, detail in rows:
        ref = (
            ObjectRef(object_number=objgen[0], generation=objgen[1]) if objgen is not None else None
        )
        if reason is not None and detail is not None:
            script: str | Unknown = Unknown(UnknownReason(reason), detail)
        elif reason is None and data is not None:
            script = decode_text_string(data)
        else:
            script = Unknown(UnknownReason.UNREADABLE, "the script was not read")
        found.append(Script(action_index=action_index, ref=ref, script=script))
    return tuple(found)
