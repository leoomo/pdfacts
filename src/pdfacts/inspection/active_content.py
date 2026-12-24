"""The active content of a file: its actions and the entries that name them,
its XFA and its embedded files (docs/conventions.md, "Inspection").

Each action, each /Next and each /EF is listed once and named by its index,
so that what the file shares is not multiplied, however a caller takes the
values.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from pdfacts.backends import protocols
from pdfacts.core.made import made
from pdfacts.core.refs import ObjectRef, _is_int
from pdfacts.core.strings import Name, decode_name, decode_text_string
from pdfacts.core.values import Unknown, UnknownReason


class ActionPlace(StrEnum):
    """Where an entry names an action to run (ISO 32000-2, 12.6.3).

    - `DOCUMENT`: The catalog's /OpenAction, and the events WC, WS, DS, WP and
      DP of its /AA.
    - `DOCUMENT_JAVASCRIPT`: An entry of the catalog's JavaScript name tree,
      run when the document opens.
    - `PAGE`: The events O and C of a page's /AA.
    - `ANNOTATION`: An annotation's /A, but a Movie annotation's, which is no
      action, and the events E, X, D, U, Fo, Bl, PO, PC, PV and PI of its /AA,
      also where a field no page lists writes them.
    - `FIELD`: The events K, F, V and C of a field's /AA.
    - `OUTLINE_ITEM`: An outline item's /A.
    """

    DOCUMENT = "document"
    DOCUMENT_JAVASCRIPT = "document-javascript"
    PAGE = "page"
    ANNOTATION = "annotation"
    FIELD = "field"
    OUTLINE_ITEM = "outline-item"


@dataclass(frozen=True, slots=True, kw_only=True)
class Action:
    """An action dictionary, or a stream read as its dictionary.

    - `kind`: /S; None where absent; unknown, invalid, where it is no name.
    - `ref`: The object the dictionary is written in: its own, or the one that
      holds it.
    - `next_index`: The actions its /Next names, as an index into
      ActiveContent.sequences; None where /Next names none.
    - `fields`: The /Fields of an action of kind ResetForm or SubmitForm, as
      written: a string for each string, the ObjectRef for each reference.
      None where absent, and for every other kind.
    - `flags`: The /Flags of such an action, an integer; None likewise.
    """

    kind: Name | None | Unknown
    ref: ObjectRef
    next_index: int | None
    fields: tuple[str | ObjectRef, ...] | None | Unknown = None
    flags: int | None | Unknown = None

    def __post_init__(self) -> None:
        if not (self.kind is None or isinstance(self.kind, (Name, Unknown))):
            raise TypeError(f"kind must be a Name, None or Unknown, not {type(self.kind).__name__}")
        _check_ref("ref", self.ref)
        _check_index("next_index", self.next_index, optional=True)
        if not (self.fields is None or isinstance(self.fields, Unknown)) and not (
            isinstance(self.fields, tuple)
            and all(isinstance(entry, (str, ObjectRef)) for entry in self.fields)
        ):
            raise TypeError("fields must be a tuple of str and ObjectRef, None or Unknown")
        if not (self.flags is None or isinstance(self.flags, Unknown) or _is_int(self.flags)):
            raise TypeError(
                f"flags must be an int, None or Unknown, not {type(self.flags).__name__}"
            )


@dataclass(frozen=True, slots=True, kw_only=True)
class ActionTrigger:
    """An entry that names an action to run.

    - `place`: An `ActionPlace`, which says what holds the entry.
    - `owner`: The object the dictionary that holds the entry is written in:
      the catalog, a page, an annotation, a field or an outline item, also
      where its /AA is an object of its own; a node of the name tree; or the
      object that holds it, where it is written in another.
    - `page_index`, `annotation_index`: The first page that lists the
      annotation, and its index in that page's `/Annots`, where the entry is
      an annotation's, or a field's that is an annotation a page lists; the
      page alone for PAGE; None otherwise.
    - `event`: The entry's key as text: "OpenAction", "A", or an event of /AA;
      None for an entry of the name tree, whose key is a string.
    - `action_index`: The action the entry names, as an index into
      ActiveContent.actions.
    """

    place: ActionPlace
    owner: ObjectRef
    page_index: int | None
    annotation_index: int | None
    event: str | None
    action_index: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "place", ActionPlace(self.place))
        _check_ref("owner", self.owner)
        _check_index("page_index", self.page_index, optional=True)
        _check_index("annotation_index", self.annotation_index, optional=True)
        placed = (self.page_index is not None, self.annotation_index is not None)
        allowed = _PLACED[self.place]
        if placed not in allowed:
            raise ValueError(f"an entry of the place {self.place.value} has no such page and index")
        if self.event is None:
            if self.place is not ActionPlace.DOCUMENT_JAVASCRIPT:
                raise ValueError("only an entry of the name tree has no event")
        elif type(self.event) is not str or not self.event:
            raise TypeError(f"event must be a str, not empty, or None, not {self.event!r}")
        elif self.place is ActionPlace.DOCUMENT_JAVASCRIPT:
            raise ValueError("an entry of the name tree has no event")
        elif self.event not in _EVENTS[self.place]:
            raise ValueError(f"{self.event} is no event of the place {self.place.value}")
        _check_index("action_index", self.action_index, optional=False)


# Which of page_index and annotation_index each place gives: a page's entry
# its page; an annotation's both, or neither for a field no page lists; a
# field's both where the field is an annotation a page lists; the others
# neither.
# The keys each place names an action by (ISO 32000-2, 12.6.3, Tables 197 to
# 200; the catalog's /OpenAction, an annotation's and an outline item's /A).
_EVENTS = {
    ActionPlace.DOCUMENT: {"OpenAction", "WC", "WS", "DS", "WP", "DP"},
    ActionPlace.PAGE: {"O", "C"},
    ActionPlace.ANNOTATION: {"A", "E", "X", "D", "U", "Fo", "Bl", "PO", "PC", "PV", "PI"},
    ActionPlace.FIELD: {"K", "F", "V", "C"},
    ActionPlace.OUTLINE_ITEM: {"A"},
}

_PLACED = {
    ActionPlace.DOCUMENT: {(False, False)},
    ActionPlace.DOCUMENT_JAVASCRIPT: {(False, False)},
    ActionPlace.PAGE: {(True, False)},
    ActionPlace.ANNOTATION: {(True, True), (False, False)},
    ActionPlace.FIELD: {(True, True), (False, False)},
    ActionPlace.OUTLINE_ITEM: {(False, False)},
}


@dataclass(frozen=True, slots=True, kw_only=True)
class EmbeddedFile:
    """A file specification whose /EF names its embedded file streams.

    - `specification`: The object the file specification is written in.
    - `streams_index`: The streams its /EF names, as an index into
      ActiveContent.embedded_streams.
    """

    specification: ObjectRef
    streams_index: int

    def __post_init__(self) -> None:
        _check_ref("specification", self.specification)
        _check_index("streams_index", self.streams_index, optional=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class ActiveContent:
    """A file's actions, the entries that name them, its XFA and its embedded files.

    Every index points into its list: Action.next_index and ActionTrigger.action_index
    into `sequences` and `actions`, the entries of `sequences` into
    `actions`, EmbeddedFile.streams_index into `embedded_streams`.

    - `actions`: Every action, each once, in the order docs/conventions.md
      states.
    - `sequences`: The actions each /Next names, in order, as indices into
      `actions`.
    - `triggers`: Every entry that names an action, each once.
    - `xfa`: The streams of /AcroForm's /XFA, in order; None where it has no
      /XFA; unknown, invalid, where /XFA is neither a stream nor an array of
      pairs of a packet's name and its stream.
    - `embedded_files`: The file specifications whose /EF is a dictionary, in
      object order, also where it names no stream.
    - `embedded_streams`: The streams each /EF names, in the order of their
      keys' bytes, each once.
    """

    actions: tuple[Action, ...] | Unknown
    sequences: tuple[tuple[int, ...], ...] | Unknown
    triggers: tuple[ActionTrigger, ...] | Unknown
    xfa: tuple[ObjectRef, ...] | None | Unknown
    embedded_files: tuple[EmbeddedFile, ...]
    embedded_streams: tuple[tuple[ObjectRef, ...], ...]

    def __post_init__(self) -> None:
        listed = (self.actions, self.sequences, self.triggers)
        unknown = [isinstance(value, Unknown) for value in listed]
        if any(unknown) and not all(unknown):
            raise ValueError("actions, sequences and triggers are all Unknown or none")
        if not all(unknown):
            _check_tuple("actions", self.actions, Action)
            _check_tuple("sequences", self.sequences, tuple)
            _check_tuple("triggers", self.triggers, ActionTrigger)
            for action in self.actions:
                _within("an action's next", action.next_index, self.sequences)
            for sequence in self.sequences:
                for index in sequence:
                    _check_index("an index of a sequence", index, optional=False)
                    _within("an index of a sequence", index, self.actions)
            for trigger in self.triggers:
                _within("a trigger's action", trigger.action_index, self.actions)
        if self.xfa is not None and not isinstance(self.xfa, Unknown):
            _check_tuple("xfa", self.xfa, ObjectRef)
        _check_tuple("embedded_files", self.embedded_files, EmbeddedFile)
        _check_tuple("embedded_streams", self.embedded_streams, tuple)
        for streams in self.embedded_streams:
            _check_tuple("a tuple of embedded_streams", streams, ObjectRef)
        for embedded in self.embedded_files:
            _within("an embedded file's streams", embedded.streams_index, self.embedded_streams)


def active_content(found: protocols.ActiveContent) -> ActiveContent:
    """The public values of QPDF's plain data, where QPDF mis-read no object."""
    # One ObjectRef for each object, however many values name it.
    refs: dict[tuple[int, int], ObjectRef] = {}

    def ref_of(objgen: tuple[int, int]) -> ObjectRef:
        if objgen not in refs:
            refs[objgen] = _ref(objgen)
        return refs[objgen]

    if found.actions is None or found.sequences is None or found.triggers is None:
        unknown = Unknown(
            UnknownReason.UNREADABLE,
            "the pages QPDF found are not the objects the file's page tree lists, so "
            "where an action is named to run is not known",
        )
        actions: tuple[Action, ...] | Unknown = unknown
        sequences: tuple[tuple[int, ...], ...] | Unknown = unknown
        triggers: tuple[ActionTrigger, ...] | Unknown = unknown
    else:
        # Each kind decoded once: the backend gives one value for a /S that
        # many actions share (qpdf._read_once).
        kinds: dict[bytes | str | None, Name | None | Unknown] = {}

        def kind_of(written: bytes | str | None) -> Name | None | Unknown:
            if written not in kinds:
                kinds[written] = _kind(written)
            return kinds[written]

        # And each /Fields, by the tuple the backend gives for one array.
        listed: dict[int, tuple[str | ObjectRef, ...] | None | Unknown] = {}

        def fields_of(
            written: tuple[bytes | tuple[int, int], ...] | str | None,
        ) -> tuple[str | ObjectRef, ...] | None | Unknown:
            if id(written) not in listed:
                listed[id(written)] = _fields(written, ref_of)
            return listed[id(written)]

        # Made without the constructor's check, which would go through a
        # /Fields again for every action that shares it.
        actions = tuple(
            made(
                Action,
                kind=kind_of(one.kind),
                ref=ref_of(one.written_in),
                next_index=one.next,
                fields=fields_of(one.fields),
                flags=_flags(one.flags),
            )
            for one in found.actions
        )
        sequences = found.sequences
        triggers = tuple(
            ActionTrigger(
                place=_PLACES[one.place],
                owner=ref_of(one.owner),
                page_index=one.page,
                annotation_index=one.annotation,
                event=None if one.event is None else one.event.decode("ascii"),
                action_index=one.action,
            )
            for one in found.triggers
        )
    return ActiveContent(
        actions=actions,
        sequences=sequences,
        triggers=triggers,
        xfa=_xfa(found.xfa, ref_of),
        embedded_files=tuple(
            EmbeddedFile(specification=ref_of(one.specification), streams_index=one.streams)
            for one in found.embedded_files
        ),
        embedded_streams=tuple(
            tuple(ref_of(one) for one in streams) for streams in found.embedded_streams
        ),
    )


_PLACES = {
    protocols.ActionPlace.DOCUMENT: ActionPlace.DOCUMENT,
    protocols.ActionPlace.DOCUMENT_JAVASCRIPT: ActionPlace.DOCUMENT_JAVASCRIPT,
    protocols.ActionPlace.PAGE: ActionPlace.PAGE,
    protocols.ActionPlace.ANNOTATION: ActionPlace.ANNOTATION,
    protocols.ActionPlace.FIELD: ActionPlace.FIELD,
    protocols.ActionPlace.OUTLINE_ITEM: ActionPlace.OUTLINE_ITEM,
}


def _ref(objgen: tuple[int, int]) -> ObjectRef:
    return ObjectRef(object_number=objgen[0], generation=objgen[1])


def _check_ref(name: str, value: object) -> None:
    if not isinstance(value, ObjectRef):
        raise TypeError(f"{name} must be an ObjectRef, not {type(value).__name__}")


def _check_index(name: str, value: object, *, optional: bool) -> None:
    if value is None and optional:
        return
    if not _is_int(value):
        raise TypeError(
            f"{name} must be an int{' or None' if optional else ''}, not {type(value).__name__}"
        )
    if value < 0:
        raise ValueError(f"{name} starts at 0, not {value}")


def _kind(written: bytes | str | None) -> Name | None | Unknown:
    if isinstance(written, str):
        return Unknown(UnknownReason.INVALID, written)
    return None if written is None else decode_name(written)


def _fields(
    written: tuple[bytes | tuple[int, int], ...] | str | None,
    ref_of: Callable[[tuple[int, int]], ObjectRef],
) -> tuple[str | ObjectRef, ...] | None | Unknown:
    if written is None:
        return None
    if isinstance(written, str):
        return Unknown(UnknownReason.INVALID, written)
    return tuple(
        decode_text_string(item) if isinstance(item, bytes) else ref_of(item) for item in written
    )


def _flags(written: int | str | None) -> int | None | Unknown:
    if written is None:
        return None
    if isinstance(written, str):
        return Unknown(UnknownReason.INVALID, written)
    return written


def _xfa(
    written: tuple[tuple[int, int], ...] | str | None,
    ref_of: Callable[[tuple[int, int]], ObjectRef],
) -> tuple[ObjectRef, ...] | None | Unknown:
    if isinstance(written, str):
        return Unknown(UnknownReason.INVALID, written)
    return None if written is None else tuple(ref_of(one) for one in written)


def _check_tuple(name: str, value: object, kind: type) -> None:
    if not isinstance(value, tuple):
        raise TypeError(f"{name} must be a tuple, not {type(value).__name__}")
    for item in value:
        if not isinstance(item, kind):
            raise TypeError(f"{name} holds {kind.__name__}s, not {type(item).__name__}")


def _within(name: str, index: int | None, listed: tuple) -> None:
    if index is not None and index >= len(listed):
        raise ValueError(f"{name}, {index}, is not an index of a list of {len(listed)}")
