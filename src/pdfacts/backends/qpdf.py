"""QPDF backend: object access, rewrite and decryption.

The only module allowed to import pikepdf.
"""

from __future__ import annotations

import bisect
import hashlib
import io
import json
import math
import re
import sys
import unicodedata
import warnings
import zlib
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from itertools import chain
from types import MappingProxyType
from typing import NamedTuple, cast

import pikepdf
from pikepdf.settings import qpdf_limit_errors

from pdfacts.backends import static_xref
from pdfacts.backends.closing import Closable, close_each
from pdfacts.backends.content_text import ALPHAS, TextMachine, TextUnread, TooMany
from pdfacts.backends.fonts import (
    Font,
    FontEntries,
    FontInvalid,
    FontNotRead,
    font_of,
)
from pdfacts.backends.protocols import (
    FONT_BYTES,
    MAX_EMPTY_EXTENSIONS,
    MAX_VISIBILITY_STEPS,
    STATIC_FORM_EVENTS,
    Action,
    ActionPlace,
    ActionScript,
    ActionTrigger,
    ActiveContent,
    AnnotationAppearance,
    AnnotationEntry,
    AnnotationIdentity,
    AppearanceBinding,
    AppearanceStreamRow,
    Bookmark,
    Box,
    ButtonChange,
    CatalogTargets,
    ColoursUsed,
    Components,
    ContentsForm,
    ContentStreamLength,
    ContentText,
    ContentWalk,
    CryptFilterEntry,
    DecryptedBytes,
    DecryptedOtherwise,
    EmbeddedFile,
    EmbeddedFont,
    EncryptionEntries,
    EngineFailure,
    ExactBox,
    ExplicitDestination,
    FailureKind,
    FieldEntry,
    FieldNode,
    FieldTree,
    FileStructure,
    FlatPage,
    Flattened,
    FlatWidget,
    FormCut,
    FormSelection,
    HairlineBinding,
    ImagePlacement,
    KidEntry,
    Kids,
    LabelRange,
    NavigationAction,
    NavigationTarget,
    ObjectCounts,
    OtherAnnotation,
    PageAdditions,
    PageAnnotations,
    PageContents,
    PageImage,
    PageObject,
    PageProof,
    PageRun,
    PageSettings,
    PageTextRun,
    Painted,
    PathOperandFinding,
    QuietAnnotation,
    RecoveredBytes,
    RemovedTrigger,
    SelectedAppearance,
    Selection,
    StateKeys,
    StaticEvidence,
    StaticNavigation,
    StrokeResources,
    TextChange,
    TextStyle,
    WalkedPath,
    WidgetEntry,
    WidgetReset,
    WidgetVisibility,
    Written,
)
from pdfacts.backends.truetype import check_saved_program

# How far from the end QPDF looks for startxref (measured: it finds one that
# starts 1054 bytes before the end, not one that starts 1055 bytes before).
_STARTXREF_SEARCH = 1054
# White space as QPDF reads it around startxref, its offset and the sections
# and objects it looks for: PDF's six characters and the vertical tab
# (measured, review, round 8).
_SPACE = rb"[\x00\t\n\x0b\x0c\r ]"
# The header: %PDF- and a version, as QPDF takes it. Offsets in the file count
# from it, and it may follow other bytes (measured: QPDF and PDFium read such a
# file as written). It is looked for as far as classified() accepts it, one
# byte further than QPDF (review, round 8): where QPDF misses it, QPDF cannot
# read the last revision, and the file is refused or rebuilt.
_HEADER = re.compile(rb"%PDF-[0-9]+\.[0-9]+")
_QPDF_HEADER_WARNING = "stream <input>: can't find PDF header"
# startxref and the white space and comments before its offset, matched once
# and never inside the run of another, so that the file is read once however
# its startxrefs are laid out; possessive, so that a long run costs no memory.
_STARTXREF = re.compile(rb"startxref(?:" + _SPACE + rb"|%[^\r\n]*)++")
# The word startxref wherever it stands, also in the comment that follows
# another one. PDFium looks for it in the last 4096 bytes, QPDF in the last
# 1054 (_STARTXREF_SEARCH); one further from the end neither engine reads
# (measured).
_STARTXREF_WORD = re.compile(rb"startxref")
_STARTXREF_WINDOW = 4096 + len(b"startxref")
# White space and comments between the numbers and the keyword of an object
# header, and a sign on a number, which QPDF reads there (measured, reviews,
# rounds 9 and 11). An object header is looked for from every number, so what
# one gap may hold is bounded, and a crafted run of numbers and comments is
# not read to its end from each: at most eight runs of white space and
# comments, a comment ending at its end of line within 64 bytes. A header
# with more, or a longer comment, is not seen; no writer is known to write
# one.
_HEADER_GAP = rb"(?:" + _SPACE + rb"++|%[^\r\n]{0,64}[\r\n]){1,8}+"
_NUMBER = rb"[+-]?[0-9]+"
# The offset after startxref, in the forms QPDF reads through (measured): white
# space or comments before it, as above, a plus sign on it, a delimiter or the
# end of the file after it. It passes over a startxref without an offset, one
# glued to its offset and one whose offset other characters follow. An offset
# of more digits, leading zeros aside, names nothing in any file.
_OFFSET = re.compile(rb"\+?([0-9]+)(?![^\x00\t\n\x0b\x0c\r ()<>\[\]{}/%])")
_OFFSET_DIGITS = 20
# What the offset after startxref can name: a cross-reference table, or an
# object, which may be a cross-reference stream; QPDF, recovery off, tells
# whether it reads it. White space before it is allowed, more than QPDF reads
# (measured: one blank, not ten), and only the first bytes are looked at, so
# that a crafted file whose offsets all name a long run of white space is not
# read over and over.
_SECTION = re.compile(
    _SPACE + rb"*(?:xref|" + _NUMBER + _HEADER_GAP + _NUMBER + _HEADER_GAP + rb"obj)"
)
_REACH = 64
# Where the data of a stream begins, after its dictionary, and where it ends;
# endstream may follow the data directly (6 corpus files write it after a
# letter). The text of a startxref between the two ends no revision.
_STREAM_BOUNDARY = re.compile(rb">>" + _SPACE + rb"*stream(?=[\r\n])|endstream")
# "N G obj", where an object begins, in the forms QPDF reads.
_OBJECT_HEADER = re.compile(
    rb"(?<![0-9+\-])" + _NUMBER + _HEADER_GAP + _NUMBER + _HEADER_GAP + rb"obj(?![A-Za-z])"
)
# What a revision is written of: objects, a cross-reference table whose first
# numbers follow xref, a trailer whose dictionary follows it, either cut short
# at the end. Words alone, such as obj, stream or trailer in a web page
# appended to a file, are none (reviews, rounds 10 and 11).
_REVISION_PART = re.compile(
    _OBJECT_HEADER.pattern
    + rb"|(?<![A-Za-z])xref(?="
    + _SPACE
    + rb"*+(?:[0-9]|\Z))|(?<![A-Za-z])trailer(?="
    + _SPACE
    + rb"*+(?:<<|\Z))"
)


@dataclass(frozen=True)
class QpdfVersions:
    binding: str
    engine: str


def versions() -> QpdfVersions:
    return QpdfVersions(
        binding=str(pikepdf.__version__),
        engine=str(pikepdf.__libqpdf_version__),
    )


@contextmanager
def _translated() -> Iterator[None]:
    """Every exception from the engine as EngineFailure.

    MemoryError passes unchanged, and so does everything that is not an
    Exception, such as KeyboardInterrupt. Inside, numbers come back as int and
    Decimal whatever conversion mode the caller chose for pikepdf; a caller's
    "explicit" mode would otherwise turn every number into a pikepdf object.
    """
    try:
        with pikepdf.implicit_conversion():
            yield
    except MemoryError:
        raise
    except EngineFailure:
        raise
    # Not a PdfError in pikepdf 10; checked first in case it becomes one.
    except pikepdf.PasswordError as error:
        raise EngineFailure(FailureKind.PASSWORD, str(error)) from error
    except pikepdf.PdfError as error:
        raise EngineFailure(FailureKind.FORMAT, str(error)) from error
    except Exception as error:
        raise EngineFailure(FailureKind.OTHER, str(error)) from error


def _close_expected_only(*closables: object) -> None:
    """Close after a failed open, suppressing only expected engine close failures.

    Priority follows backends/closing.py: close_each tries each closable and
    puts MemoryError and non-Exception interrupts (KeyboardInterrupt) first.
    Only pikepdf.PdfError and EngineFailure are suppressed here, so interrupts,
    MemoryError and programming errors propagate over the failed open."""
    try:
        close_each(*closables)
    except (pikepdf.PdfError, EngineFailure):
        pass


def _opened(
    data: bytes, password: str | None, sources: list[_Input], **options: bool
) -> pikepdf.Pdf:
    """pikepdf.open with the password given only where the file needs one.

    pikepdf warns when a password is given for a file that is not encrypted,
    and quieting it with warnings.catch_warnings would change the warning
    state of the whole process. So the file is opened without a password
    first, and again with it when that fails or the file is encrypted, so
    that a wrong password is refused.

    pikepdf gives QPDF the text as UTF-8. Where that does not open the file
    and the text is not ASCII, QPDF is given the bytes PDFium converts the
    password to (_password_conversions), which count only where the file's
    /R and /V are both of the revisions they are for (_revision_below_5).
    QPDF reads a password up to its first NUL, and pikepdf from 10.18 on
    refuses one that holds a NUL. So converted bytes that hold one where they
    count, in their first 32 below revision 5, are not given: cut there, they
    would open a file whose password is what precedes it, which PDFium
    refuses (measured). From revision 5 on QPDF takes the first 127 bytes of
    a password and PDFium all of them (measured), so no longer password
    counts there (_LONGEST). Every input opened is added to `sources` before QPDF
    opens it and stays on the document's list until closed, so an interrupt at
    any line leaves nothing unclosed after close().
    """
    have = {id(s) for s in sources}
    source: _Input | None = None
    pdf: pikepdf.Pdf | None = None
    try:
        source = _Input(data)
        sources.append(source)
        try:
            pdf = pikepdf.open(source, password="", **options)
        except pikepdf.PasswordError:
            source.close()
            if not password:
                raise
        else:
            if not password or not pdf.is_encrypted:
                return pdf
            pdf.close()
            source.close()

        source = _Input(data)
        sources.append(source)
        try:
            pdf = pikepdf.open(source, password=password, **options)
        except pikepdf.PasswordError as error:
            if password.isascii():
                raise
            refused = error
        else:
            if _kept(pdf, lambda opened: _counts(opened, password.encode("utf-8"))):
                return pdf
            raise pikepdf.PasswordError(_TOO_LONG)

        for converted, below_5 in _password_conversions(password):
            # Below revision 5 a password's first 32 bytes are all that count
            # (ISO 32000-1, 7.6.3.3), so no more are handed over: pikepdf from
            # 10.18 on refuses a password with a NUL anywhere in it. From
            # revision 5 on all of them are, and _fit checks the length.
            handed = converted[:32] if below_5 else converted
            if b"\x00" in handed:
                continue
            source = _Input(data)
            sources.append(source)
            try:
                pdf = pikepdf.open(source, password=handed, **options)
            except pikepdf.PasswordError:
                continue
            if _kept(pdf, _fit(handed, below_5)):
                return pdf
        raise refused
    except BaseException:
        # Close every input or Pdf this call created (close and BytesIO.close
        # are idempotent), then re-raise the original failure unchanged. New
        # inputs also sit in `sources` from before open(), so close() retries.
        items = (
            ([pdf] if pdf is not None else [])
            + ([source] if source is not None else [])
            + [s for s in sources if id(s) not in have]
        )
        _close_expected_only(*items)
        raise


def _fit(converted: bytes, below_5: bool) -> Callable[[pikepdf.Pdf], bool]:
    """Whether converted bytes that opened a file count for it."""
    return lambda pdf: _revision_below_5(pdf) == below_5 and _counts(pdf, converted)


def _kept(pdf: pikepdf.Pdf, counts: Callable[[pikepdf.Pdf], bool]) -> bool:
    """Whether the password that opened `pdf` counts; `pdf` is closed where it
    does not, or where the question raises."""
    try:
        if counts(pdf):
            return True
    except BaseException:
        pdf.close()
        raise
    pdf.close()
    return False


# From revision 5 on, the most bytes of a password QPDF takes: it cuts a longer
# one there, which PDFium takes whole (measured).
_LONGEST = 127
_TOO_LONG = f"the password is longer than the {_LONGEST} bytes QPDF takes at this revision"


def _revision_below_5(pdf: pikepdf.Pdf) -> bool | None:
    """Whether the file's /R and /V are both below 5, or both from 5 on; None
    where they disagree: QPDF reads the password by /V, PDFium by /R
    (measured), and a conversion counts for neither then."""
    revision, version = int(pdf.encryption.R) < 5, int(pdf.encryption.V) < 5
    return revision if revision == version else None


def _counts(pdf: pikepdf.Pdf, given: bytes) -> bool:
    """Whether the password `given`, which opened `pdf`, opens it for PDFium too
    as far as its length tells: below revision 5 any, from it on 127 bytes at
    most."""
    return int(pdf.encryption.R) < 5 or len(given) <= _LONGEST


def _password_conversions(password: str) -> tuple[tuple[bytes, bool], ...]:
    """The bytes PDFium, given the text as UTF-8, also tries where they do not
    open the file, each with whether it is for revisions below 5 (measured):
    there, where a password is bytes, the low byte of each character's code,
    the Latin-1 of a Latin-1 letter; from revision 5 on, where it is UTF-8,
    the UTF-8 bytes read as Latin-1 and written as UTF-8 again. Of an ASCII
    password both are its UTF-8 bytes."""
    low = bytes(ord(character) & 0xFF for character in password)
    again = password.encode("utf-8").decode("latin-1").encode("utf-8")
    return ((low, True), (again, False))


def _check_index(index: int, count: int) -> None:
    if not isinstance(index, int) or isinstance(index, bool):
        raise TypeError(f"a page index is an int, not {type(index).__name__}")
    if not 0 <= index < count:
        raise IndexError(f"page index {index} is outside the {count} pages")


class _Input(io.BytesIO):
    """The bytes of a document.

    QPDF names its input in every warning, and by default that name holds a
    memory address, so the warnings of one file would differ between runs.
    """

    def __repr__(self) -> str:
        return "<input>"


class _WalkScope:
    """Session-local cache of one outer `written_as` walk session.

    Holds the `_RawObjects` (xref table and parsed raw dicts) of the session's
    current clean view, shared across that view's walks and dropped when the
    view is retired. The scope object itself is dropped when the session ends,
    so nothing is cached across calls of `paths()`.
    """

    __slots__ = ("raw_objs",)

    def __init__(self) -> None:
        self.raw_objs = None


class StringScan(NamedTuple):
    """Complete, overlong (the byte length), or indeterminate."""

    complete: bool
    overlong: int | None = None


_COMPLETE = StringScan(True)
_INDETERMINATE = StringScan(False)


class QpdfDocument:
    """A document opened by QPDF with recovery switched off: an ObjectReader, an
    AppearanceReader, a StructureReader and an ActiveContentReader.

    It holds the native handles; no method returns a pikepdf object. Values are
    reported as the file writes them: nothing is normalized, and whether a
    value is unknown is for the core to decide.

    Recovery being off does not keep QPDF from changing the document in
    memory. When it walks the page tree it gives a page without a usable media
    box US letter, turns a page written directly into /Kids into a new object,
    copies a page that is listed twice, drops a kid that is not a dictionary
    and flattens what is left, and may walk from another root; it says so in a
    warning at most. So the document is opened twice. The page list comes
    from the view QPDF walked, the values from a view nothing walks. When the
    pages QPDF found are not, index by index, the objects the file's page tree
    lists, no page has values: its object at an index may not be the file's.
    The structure and the active content are each read from a view of their
    own (structure(), active_content()).
    """

    def __init__(
        self,
        walked: pikepdf.Pdf,
        unwalked: pikepdf.Pdf,
        sources: list[_Input],
        pages: tuple[tuple[int, int], ...],
        pages_as_written: bool,
        objects_as_written: bool,
        cross_reference: int,
        data: bytes,
        password: str | None,
        page_tree: tuple[tuple[int, int], ...],
        prep_plan: tuple[tuple[tuple[int, int], ...], tuple[int, ...]] | None = None,
        initial_warnings: Sequence[str] = (),
        encrypt_objgen: tuple[int, int] | None = None,
        units: tuple[tuple[float | None, bool], ...] | None = (),
    ) -> None:
        # Use open(); this takes documents that are already open.
        self._encrypt_objgen = encrypt_objgen
        self._walked = walked
        self._unwalked = unwalked
        self._sources = sources
        # The page objects as QPDF found them, read once: pikepdf takes time
        # in proportion to the page count for each access to its page list.
        self._pages = pages
        self._pages_as_written = pages_as_written
        # The catalog and page-tree objects reached at open, even when a
        # warning prevents replaying the preparation plan (#316).
        self._page_tree = page_tree
        self._objects_as_written = objects_as_written
        self._tokens_read_otherwise: object = _RULE_A_UNCHECKED
        self._cross_reference = cross_reference
        # Plain data kept so that shared objects convert once (issue #36).
        self._kept = _Kept()
        self._warnings: list[str] = []
        # The same warnings as a set: a damaged file can give tens of thousands.
        self._known_warnings: set[str] = set()
        for message in initial_warnings:
            if message not in self._known_warnings:
                self._warnings.append(message)
                self._known_warnings.add(message)
        # Rule A uses only the warnings recorded at open, in the same
        # order as the initial document warnings. Later reads cannot change it.
        self._open_warnings = tuple(initial_warnings)
        self._bad_pdf_header = _QPDF_HEADER_WARNING in self._open_warnings
        # One fresh prepared view shared by a paths()/images() colour-pairing batch's
        # pattern and appearance steps; its warnings list `said` holds every warning
        # drained from that view, never warnings from another view (#243).
        self._pairing_view: pikepdf.Pdf | None = None
        self._pairing_said: list[str] | None = None
        # File-level preparation replay plan computed once at open (#277), or
        # None to run full `_prepared` on fresh colour views (broken objects).
        self._prep_plan = prep_plan
        # The numbers of the compressed objects, read once (parsed_streams).
        self._compressed_objects: frozenset[int] | None = None
        self._written_names = _WrittenNames(self._written)
        # The fonts the text of the last page read used, whose dictionaries
        # are indirect objects, by those objects: the next page takes them
        # instead of reading them again. Replaced at the end of each page
        # (page_content_text) and dropped at close(), so that the fonts held
        # are those of one page, not those of the document (_PageFonts).
        self._fonts: dict[tuple[int, int], Font] = {}
        # The input, for the views opened after open(): the text's and the
        # quiet ones (_QuietView).
        self._data = data
        self._password = password
        # The view the text of pages is read from, opened at the first read;
        # with all it opened that is not closed yet, each view before its input
        # (_text_view).
        self._text_reader: pikepdf.Pdf | None = None
        self._text_unclosed: list[pikepdf.Pdf | _Input] = []
        # One for the document, opened at the first read, closed with it.
        self._quiet_view = _QuietView(data, password)
        self._colour_view = _QuietView(data, password)
        # A hint to inspect a PDFium page, never a source of facts (#344).
        # Its warnings cannot decide the result or spend later pages' views.
        self._string_checks = _QuietView(data, password)
        self._font_hints = _QuietView(data, password, lambda _: False)
        # One more for the annotations, so that neither spends the views of the
        # other. A name QPDF warns of and keeps is no reason to doubt a value,
        # nor is a relaxed uncompressed duplicate-key warning (#195).
        self._dup_rules_cache: _DupKeyRules | None = None
        self._annotation_view = _QuietView(data, password, self._loses_a_value)
        self._hdr_origin_ready = False
        self._hdr_origin: int | None = None
        # The /UserUnit of every page as open() read it from the walked view
        # (_read_units), None where open() judged that QPDF mis-read an object
        # in the walk or in the units.
        self._units = units
        # For `written_as` walks alone: its QPDF warnings and misread state stay
        # in it, never in the views colours, text or warnings() read. Opened for
        # one clean session (one paths() call) and retired whenever a walk
        # warns, refuses or fails so no resolved object or spent warning is
        # ever reused. Walk results themselves are never kept on the document.
        self._written_view: pikepdf.Pdf | None = None
        self._written_sources: list[_Input] = []
        self._written_session = 0
        self._written_scope: _WalkScope | None = None
        self._written_retired: list = []
        self._closed = False

    @classmethod
    def open(cls, data: bytes, password: str | None) -> QpdfDocument:
        """Open `data`. A damaged file is a FORMAT failure: recovery is off."""
        views: list[pikepdf.Pdf] = []
        sources: list[_Input] = []
        try:
            with _translated():
                for _ in range(2):
                    views.append(
                        _opened(
                            data,
                            password,
                            sources,
                            attempt_recovery=False,
                            inherit_page_attributes=False,
                        )
                    )
                walked, unwalked = views
                # Walked now, so that what QPDF changed is among the warnings
                # from the start.
                pages = tuple(page.obj.objgen for page in walked.pages)
                walk_said, units, units_said = _read_units(walked, pages)
                page_order: list[tuple[int, int]] = []
                as_written, table, objects_as_written = _prepared(unwalked, page_order)
                page_tree = tuple(page_order)
                candidate_plan = None
                if objects_as_written and pages == as_written and as_written is not None:
                    candidate_plan = (
                        page_tree,
                        tuple(
                            dict.fromkeys(
                                entry.obj_stream_number
                                for entry in table.values()
                                if entry.type == 2
                            )
                        ),
                    )
                # Round 2 (#277, review task 212): a damaged object the plan does
                # not list (e.g. /Kids QPDF reads as null) can make open()'s
                # unprepared view warn. Only use a replay plan when that view
                # gave NO warning at all up to and including _prepared (and
                # plan collection itself) — relaxed duplicate keys (#195) also
                # turn it off. Warnings heard at open are handed to the document
                # in this order: the walked view's warnings first, then the
                # unwalked view's.
                unwalked_warnings = [str(m) for m in unwalked.get_warnings()]
                prep_plan = None if unwalked_warnings else candidate_plan
                encrypt_dict = unwalked.trailer.get("/Encrypt")
                encrypt_objgen = (
                    (int(encrypt_dict.objgen[0]), int(encrypt_dict.objgen[1]))
                    if isinstance(encrypt_dict, pikepdf.Dictionary) and encrypt_dict.is_indirect
                    else None
                )
                # A warning that loses a value, by the rules of the walked view
                # (#195), leaves the units unknown; a name with a stray # that
                # QPDF keeps loses nothing.
                walk_rules = _DupKeyRules(walked, data, encrypt_objgen)
                if any(map(walk_rules.loses_a_value, walk_said)) or any(
                    _KEPT_NAME.search(message) is None for message in units_said
                ):
                    units = None
                # The preparation plan depends only on the warnings up to
                # _prepared. Rule A also needs later open-time warnings, for
                # example those raised by resolving /Encrypt.
                rest = [str(m) for m in walked.get_warnings()]
                unwalked_warnings.extend(str(m) for m in unwalked.get_warnings())
                initial_warnings = [*walk_said, *units_said, *rest, *unwalked_warnings]
        except BaseException:
            for view in views:
                # The first exception is the one to report. MemoryError is
                # never swallowed.
                with suppress(EngineFailure), _translated():
                    view.close()
            for source in sources:
                source.close()
            raise
        return cls(
            walked,
            unwalked,
            sources,
            pages,
            pages == as_written,
            objects_as_written,
            len(table),
            data,
            password,
            page_tree=page_tree,
            prep_plan=prep_plan,
            initial_warnings=initial_warnings,
            encrypt_objgen=encrypt_objgen,
            units=units,
        )

    def page_count(self) -> int:
        """The number of pages QPDF found."""
        self._check_open()
        return len(self._pages)

    def trailer_size(self) -> int | None:
        """The /Size of the trailer; None unless it is an integer greater than 0.

        Objects are not counted instead: that is a different number.
        """
        self._check_open()
        with _translated():
            size = self._unwalked.trailer.get("/Size")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            return None
        return int(size)

    def objects_as_written(self) -> bool:
        """Whether each compressed object is named once in its object stream, at its index."""
        self._check_open()
        return self._objects_as_written

    def tokens_read_otherwise(self) -> str | None:
        """Rule A (#220): the detail of why QPDF's values disagree with PDFium's, or
        None. Computed lazily on first call and cached, so read order cannot
        change the answer and `open()` alone does not run it. Checks the raw
        file bytes, cross-reference spans and decoded object streams for
        >256-byte numbers, wrong-generation references and raw vertical tabs
        in or next to names on the way to a page (#316). Checks ONLY the
        warning messages QPDF gave at `open()` (both views' open-time warnings
        frozen on `self._open_warnings`, never `warnings()` at read time) for a
        mis-read trailer, catalog, page-tree node or page writing `/Kids`.
        Both views' open queues were drained at open(), so an interrupt
        anywhere here cannot lose a warning batch on retry."""
        self._check_open()
        if self._tokens_read_otherwise is _RULE_A_UNCHECKED:
            if not self._objects_as_written:
                self._tokens_read_otherwise = None
            else:
                with _translated():
                    detail = _tokens_read_otherwise(
                        self._data,
                        self._unwalked,
                        self._unwalked.get_xref_table(),
                        page_tree=set(self._page_tree),
                        bad_pdf_header=self._bad_pdf_header,
                    )
                    if detail is None:
                        detail = self._open_tree_misread()
                self._tokens_read_otherwise = detail
        return cast(str | None, self._tokens_read_otherwise)

    def _open_tree_misread(self) -> str | None:
        """Rule A (#220 round 12): QPDF mis-read the trailer, the catalog, a
        page-tree node, or a page that writes `/Kids` (with `#xx` escapes
        decoded) in the warnings gathered at `open()` only.

        Why only open's warnings: a warning from a later read would make the
        answer depend on what the caller read first. Why these objects: PDFium
        can then draw another page than QPDF's `PageRef` names. Excluded are
        #195's relaxed duplicate-key warnings and stray-`#` name warnings
        (`_DupKeyRules.loses_a_value`), and `dictionary has duplicated key`.
        """
        rules = self._dup_rules_for(None)
        bad: set[tuple[int, int]] = set()
        trailer_hit = False
        for message in self._open_warnings:
            # `expected endobj` and stray-`#` names QPDF keeps lose nothing
            # (#220 round 13; trailer too for stray-`#`).
            if message.endswith("): expected endobj") or _KEPT_NAME.search(message):
                continue
            if (
                _TRAILER_MISREAD_RE.match(message)
                and "dictionary has duplicated key" not in message
            ):
                trailer_hit = True
            if rules.loses_a_value(message) and "dictionary has duplicated key" not in message:
                for a, b in _WARN_OBJ_AT_RE.findall(message):
                    bad.add((int(a), int(b)))
        if trailer_hit:
            return "QPDF mis-read the trailer"
        if not bad:
            return None
        pdf = self._unwalked
        root = pdf.Root
        root_og = root.objgen if isinstance(root, pikepdf.Dictionary) and root.is_indirect else None
        hits: list[tuple[int, int]] = []
        if root_og is not None and root_og in bad:
            hits.append(root_og)
        data = self._data
        heading = _HEADER.search(data)
        header_origin = heading.start() if heading is not None else 0
        table = pdf.get_xref_table()
        t1_starts = sorted(
            header_origin + int(e.offset)
            for e in table.values()
            if e.type == 1 and e.offset is not None and e.offset > 0
        )
        stack: list[object] = [root.get("/Pages") if isinstance(root, pikepdf.Dictionary) else None]
        seen: set[tuple[int, int]] = set()
        while stack:
            node = stack.pop()
            if not isinstance(node, pikepdf.Dictionary):
                continue
            og = node.objgen if node.is_indirect else None
            if og is not None:
                if og in seen:
                    continue
                seen.add(og)
            kids = node.get("/Kids")
            if isinstance(kids, pikepdf.Array):
                stack.extend(list(kids))
                if og is not None and og in bad:
                    hits.append(og)
            elif og is not None and og in bad:
                entry = table.get(og)
                text: bytes | None = None
                if entry is not None and entry.type == 1 and entry.offset is not None:
                    start = header_origin + int(entry.offset)
                    if 0 <= start < len(data):
                        end_at = data.find(b"endobj", start)
                        pos = bisect.bisect_right(t1_starts, start)
                        next_off = t1_starts[pos] if pos < len(t1_starts) else len(data)
                        ends = [x for x in (end_at, next_off) if x > start]
                        end = min(ends) if ends else len(data)
                        text = data[start:end]
                elif entry is not None and entry.type == 2:
                    parts = _object_stream_parts(pdf, entry.obj_stream_number)
                    if parts is not None:
                        body_b, nums, bounds = parts
                        for i, num in enumerate(nums):
                            if num == og[0] and i < len(bounds):
                                b_start, b_end = bounds[i]
                                if 0 <= b_start <= b_end <= len(body_b):
                                    text = body_b[b_start:b_end]
                                break
                if text is not None:
                    plain = _HEX_ESCAPE_RE.sub(lambda m: bytes([int(m.group(1), 16)]), text)
                    if b"/Kids" in plain:
                        hits.append(og)
        if hits:
            best_hit = min(hits)
            if root_og is not None and best_hit == root_og:
                return "QPDF mis-read the catalog"
            return f"QPDF mis-read object {best_hit[0]} {best_hit[1]} of the page tree"
        return None

    def security_handler_revision(self) -> int | None:
        """/R of the security handler; None where QPDF reads the file as not
        encrypted. QPDF takes /Encrypt from the newest trailer only, so an
        update whose trailer leaves it out hides the encryption from QPDF
        (measured)."""
        self._check_open()
        with _translated():
            if not self._unwalked.is_encrypted:
                return None
            return int(self._unwalked.encryption.R)

    def lost_encryption(self) -> bool:
        """Whether QPDF reads the file as not encrypted and yet it holds an
        encryption dictionary (_lost_encryption): one that no trailer QPDF
        reads names, such as one an update's /Encrypt null hides from both
        engines (measured). Every object is read."""
        self._check_open()
        with _translated():
            return _lost_encryption(self._unwalked)

    def misread(self) -> bool:
        """Whether QPDF has warned that it mis-read an object of the file (issue
        #62's rule), as far as it has read the file."""
        self._check_open()
        with _translated():
            return self._misread()

    def lost_a_value(self) -> bool:
        """misread(), a stray # in a name apart: QPDF keeps such a name as it is
        written, and its bytes say what it is (_name_bytes)."""
        self._check_open()
        return any(self._loses_a_value(message) for message in self.warnings())

    def decrypted_otherwise(self) -> tuple[DecryptedOtherwise, ...]:
        """The objects the document refers to that QPDF and PDFium decrypt
        otherwise (_decrypted_otherwise); only where QPDF reads the file as
        encrypted."""
        self._check_open()
        with _translated():
            return _decrypted_otherwise(self._unwalked)

    def encryption_entries(self) -> EncryptionEntries:
        """The encryption dictionary as written, and QPDF's security handler;
        only where QPDF reads the file as encrypted."""
        self._check_open()
        with _translated():
            return _encryption_entries(self._unwalked)

    def cross_reference_count(self) -> int:
        """The objects QPDF's cross-reference holds, in use or in an object stream.

        QPDF reads any of them that is asked for, whatever the trailer's /Size
        says: a /Size below their number gives a warning only (measured).
        """
        self._check_open()
        return self._cross_reference

    def bookmark_data(self):
        self._check_open()
        with _translated():
            return _bookmarks(self._unwalked.Root, self._pages if self._pages_as_written else ())

    def link_data(self, index, positions):
        with _translated():
            annots = self._unwalked.get_object(self._annotated_page(index)).Annots
            targets = _Targets(self._unwalked.Root, self._pages)
            return tuple((targets.read(annots[i]), _link_points(annots[i])) for i in positions)

    def xmp_packet(self, bound):
        self._check_open()
        with _translated():
            pdf = self._unwalked
            value = pdf.Root.get("/Metadata")
            if value is None:
                return None
            if not isinstance(value, pikepdf.Stream) or value.get("/Subtype") != pikepdf.Name(
                "/XML"
            ):
                return None, "invalid-in-file", "expected an XML metadata stream"
            if pdf.is_encrypted and (
                _metadata_differs(pdf, value)
                or _crypt_filter_named(value)
                or value.get("/Type") == pikepdf.Name("/XRef")
            ):
                return None, "engines-disagree", "engines decrypt metadata differently"
            return _stream_under_bound(value, bound, _Filters(), complete=True)

    def info_entries(self):
        self._check_open()
        with _translated():
            info = self._unwalked.trailer.get("/Info")
            if info is None:
                return None
            if not isinstance(info, pikepdf.Dictionary):
                return "/Info is not a dictionary"
            entries = {}
            for key, value in info.items():
                raw = _key_bytes(key)
                if raw is None:
                    return "invalid /Info key"
                if isinstance(value, pikepdf.String):
                    entries[raw] = ("string", bytes(value))
                elif isinstance(value, pikepdf.Name):
                    entries[raw] = ("name", _name_bytes(value))
                else:
                    entries[raw] = ("other", None)
            return entries

    def label_ranges(self, count):
        self._check_open()
        with _translated():
            return _number_tree(self._unwalked.Root, count)

    def annotation_count(self, index: int) -> int | None:
        """The number of entries of the page's /Annots; None when it is no array."""
        self._check_open()
        objgen = self._annotated_page(index)
        with _translated():
            annots = self._unwalked.get_object(objgen).get("/Annots")
        if annots is None:
            return 0
        if isinstance(annots, pikepdf.Array):
            return len(annots)
        return None

    def annotations(self, index: int) -> PageAnnotations:
        """The entries of the page's /Annots and its widgets, as the file writes them."""
        self._check_open()
        objgen = self._annotated_page(index)
        with _translated():
            annots = self._unwalked.get_object(objgen).get("/Annots")
            if not isinstance(annots, pikepdf.Array):
                return PageAnnotations((), annots is not None, ())
            entries: list[AnnotationEntry] = []
            widgets: list[WidgetEntry] = []
            subtypes: dict = {}
            for position, item in enumerate(annots):
                entry = _annotation_entry(position, item, subtypes)
                if entry.dictionary and (not isinstance(entry.subtype, bytes) or not entry.subtype):
                    flags = _looked_up(item, "/F")
                    if type(flags) is int:
                        entry = replace(entry, unlisted_flags=flags)
                entries.append(entry)
                if entry.subtype != b"Widget":
                    continue
                item_objgen = (
                    None if entry.object_number is None else (entry.object_number, entry.generation)
                )
                kept = self._kept.widgets.get(item_objgen) if item_objgen else None
                if kept is not None:
                    # Listed again, on this page or another: converted once per
                    # document, with its own annotation.
                    widgets.append(replace(kept, annotation=entry))
                    continue
                one = _widget_entry(item, entry, self._kept)
                if item_objgen is not None:
                    self._kept.widgets[item_objgen] = one
                widgets.append(one)
            return PageAnnotations(tuple(entries), False, tuple(widgets))

    def annotations_other(self, index: int) -> tuple[OtherAnnotation, ...]:
        """The page's /Annots entries other than widgets, with their own values:
        /Rect, /F, /Contents and /C as Written, and the appearance QPDF
        selects as for a widget. In /Annots order."""
        self._check_open()
        objgen = self._annotated_page(index)
        with _translated():
            annots = self._unwalked.get_object(objgen).get("/Annots")
            if not isinstance(annots, pikepdf.Array):
                return ()
            resources = _inherited(self._unwalked.get_object(objgen), "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            found: list[OtherAnnotation] = []
            subtypes: dict = {}
            for position, item in enumerate(annots):
                entry = _annotation_entry(position, item, subtypes)
                if (
                    isinstance(entry.subtype, bytes)
                    and entry.subtype != b"Widget"
                    and entry.subtype != b""
                ):
                    # A name of no bytes, such as a bare /, is not a name
                    # the convention lists (issue #201).
                    found.append(
                        _other_annotation(item, entry, top, self._kept, self._compressed())
                    )
            return tuple(found)

    def annotation_quiet(
        self, index: int, position: int, objgen: tuple[int, int] | None, *, page_only: bool
    ) -> QuietAnnotation | str:
        """The values of QuietAnnotation for the entry at `position` of the page's
        /Annots, whose object is `objgen`, None for one written in the array; or
        why it is unreadable. With `page_only` only /P is read, and the others
        are None.

        A step of the annotations' view, which is known by where the annotation
        is written: every listing of it shares the answer.
        """
        self._check_open()
        page = self._annotated_page(index)
        with _translated():
            if objgen is not None:
                place = ("object", objgen)
            else:
                annots = self._unwalked.get_object(page).get("/Annots")
                shared = isinstance(annots, pikepdf.Array) and annots.is_indirect
                place = ("array", annots.objgen, position) if shared else ("page", page, position)
            found = self._annotation_view.read(
                (page_only, *place),
                lambda view: _quiet_annotation(
                    _entry_at(view, place), page_only, self._annotation_view.converted
                ),
            )
        if found is _UNREAD:
            return _ANNOT_QUIET_UNREAD
        if found is _SPENT:
            return _ANNOT_QUIET_SPENT
        return found

    def _annot_header_origin(self) -> int | None:
        """Origin QPDF accepted for `%PDF-` offsets on this file, or None to refuse.

        Opened in one tiny QPDF view of its own (cached once per document) so
        QPDF's open-time `"can't find PDF header"` warning is heard even though
        `_QuietView` discards open warnings. Computed independently of what any
        earlier reader drained from `_unwalked` or `_walked`."""
        self._check_open()
        if self._hdr_origin_ready:
            return self._hdr_origin
        sources: list = []
        view = None
        origin: int | None = None
        try:
            view = _opened(
                self._data,
                self._password,
                sources,
                attempt_recovery=False,
                inherit_page_attributes=False,
            )
            open_warnings = [str(m) for m in view.get_warnings()]
            origin = _pdf_header_offset(self._data, open_warnings)
        except (pikepdf.PasswordError, pikepdf.PdfError):
            origin = None
        finally:
            closables = ([view] if view is not None else []) + list(sources)
            if closables:
                with suppress(pikepdf.PasswordError, pikepdf.PdfError):
                    close_each(*closables)
        self._hdr_origin = origin
        self._hdr_origin_ready = True
        return origin

    def appearance_streams(
        self, index: int, max_bytes: int, check_items: Callable[[int], None]
    ) -> tuple[AppearanceStreamRow, ...] | str:
        """The /AP appearance streams of the page's annotations under one
        `max_bytes` bound, read in a quiet view made for the call and in steps
        that each keep their facts only where their view stayed silent.

        Returns the detail of why the whole call is unreadable (a str) when the
        quiet views of the call run out or an entry cannot be listed: a failed
        reading never gives a partial tuple."""
        self._check_open()
        page_objgen = self._annotated_page(index)
        quiet = _QuietView(self._data, self._password)
        try:
            with _translated():
                planned = _plan_page_segments(
                    quiet, page_objgen, self._data, self._annot_header_origin()
                )
            if isinstance(planned, _ApFailed):
                return planned.detail
            places, holder_plans, total_items, plan_failed = planned
            check_items(total_items)
            if plan_failed:
                with _translated():
                    return _failed_plan_rows(places, holder_plans)
            groups = tuple(
                (replace(holder_plans[canon][0], index=pos), holder_plans[canon][1])
                for pos, _entry_base, canon in places
                if holder_plans[canon][1] is not None
            )
            with _translated():
                return _planned_stream_rows(quiet, groups, max_bytes)
        except _ViewsSpent:
            return _AP_SPENT
        finally:
            quiet.close()
            quiet.forget()

    def field_tree(self) -> FieldTree | None:
        """The document's field tree from /AcroForm /Fields; None without /AcroForm.

        Built once in a view of its own and kept. Any warning QPDF gives while
        that view opens or while the tree is built sets `unreadable` on the
        tree, apart from its kept stray-# name warning, which keeps its own
        convention, a duplicated key #195 relaxes, and, while the view opens, a
        warning of a count it repairs;
        every warning of that view is drained into the document's warnings
        before the view closes, on every exit path.
        """
        self._check_open()
        if self._kept.tree_walked:
            return self._kept.tree
        sources: list[_Input] = []
        view: pikepdf.Pdf | None = None
        try:
            with _translated():
                view = _opened(
                    self._data,
                    self._password,
                    sources,
                    attempt_recovery=False,
                    inherit_page_attributes=False,
                )
                # Opening resolves the catalog, the page tree's root and the
                # object stream each is in;
                # QPDF warns of an object once, so damage met here would be a
                # silent null when the tree reads it (#251 review 206). The
                # message does not say which value was lost: any mis-read
                # while the view opens counts as one of the tree.
                opened: list[str] = []
                self._heard(opened, view)
                rules = self._dup_rules_for(view)
                warned = any(map(rules.loses_a_value, opened))

                def drain() -> None:
                    nonlocal warned
                    said: list[str] = []
                    self._heard(said, view)
                    # A stray-# name is kept by QPDF and answered per value by its
                    # own convention ("Text strings and names"), as loses_a_value
                    # excludes _KEPT_NAME. _heard() leaves out a duplicated key
                    # #195 relaxes. All messages are recorded above.
                    if any(_KEPT_NAME.search(message) is None for message in said):
                        warned = True

                try:
                    # Conversion happens inside _field_tree; drain() in finally
                    # collects every warning raised since the start drain above,
                    # on normal and exceptional exits alike, before close.
                    tree = _field_tree(view, _Kept())
                finally:
                    drain()
                if warned:
                    tree = (
                        replace(tree, unreadable=True)
                        if tree is not None
                        else FieldTree((), (), False, False, True)
                    )
        finally:
            closables = ([] if view is None else [view]) + sources
            if closables:
                with suppress(EngineFailure), _translated():
                    close_each(*closables)
        self._kept.tree = tree
        self._kept.tree_walked = True
        return tree

    def _annotated_page(self, index: int) -> tuple[int, int]:
        """The objgen of page `index`, after the checks page_object() makes."""
        count = self.page_count()
        _check_index(index, count)
        if not self._pages_as_written:
            raise EngineFailure(
                FailureKind.FORMAT,
                "the pages QPDF found are not the objects the file's page tree lists, so "
                "the object QPDF has at a page index may not be the file's",
            )
        return self._pages[index]

    def page_object(self, index: int) -> PageObject:
        """The page's object and what the file writes on it and its ancestors.

        A FORMAT failure when the pages QPDF found are not the objects the
        file's page tree lists: a wrong object number is worse than none
        (docs/conventions.md, "Object identity").
        """
        count = self.page_count()
        _check_index(index, count)
        if not self._pages_as_written:
            raise EngineFailure(
                FailureKind.FORMAT,
                "the pages QPDF found are not the objects the file's page tree lists, so "
                "the object QPDF has at a page index may not be the file's",
            )
        objgen = self._pages[index]
        with _translated():
            page = self._unwalked.get_object(objgen)
            units = self._units
            user_unit, user_unit_invalid = (None, False) if units is None else units[index]
            return PageObject(
                object_number=int(objgen[0]),
                generation=int(objgen[1]),
                media_box=_box(_inherited(page, "/MediaBox")),
                crop_box=_box(_inherited(page, "/CropBox")),
                rotate=_integer(_inherited(page, "/Rotate")),
                user_unit=user_unit,
                user_unit_invalid=user_unit_invalid,
                user_unit_unreadable=units is None,
            )

    def structure(self) -> FileStructure:
        """The file's objects by kind, its encryption and each page's /Contents.

        Read from a view of its own, opened for the call and closed after it,
        QPDF's recovery off as open() reads. QPDF reads an object it cannot
        read as written as null and warns, when it reads the object; reading
        every object in the views the other values come from would change
        those values (issue #62's rule, _misread). So this view's warnings go
        into the structure, not into warnings(). Where QPDF warned that it
        mis-read an object, the counts and the contents are not known. A
        page's /Contents is read from the page object the file's page tree
        lists; where the pages QPDF found are not those objects, no page's is
        known (as page_object()).
        """
        self._check_open()
        with self._own_view() as pdf:
            kinds = Counter(_object_kind(obj) for obj in pdf.objects)
            encryption = _encryption_entries(pdf) if pdf.is_encrypted else None
            pages = None
            if self._pages_as_written:
                read: dict[tuple[int, int], PageContents] = {}
                lengths: dict[tuple[int, int], ContentStreamLength] = {}
                pages = tuple(
                    _page_contents(pdf.get_object(objgen), read, lengths) for objgen in self._pages
                )
            # Taken after the reading, so that they hold what it raised.
            warnings = tuple(str(message) for message in pdf.get_warnings())
            rules = _DupKeyRules(pdf, self._data, self._encrypt_objgen)
            misread = any(not rules.countable(m) for m in warnings)
        if misread:
            return FileStructure(
                misread=True,
                objects=None,
                encryption=encryption,
                pages=None,
                warnings=warnings,
                page_objects=None,
            )
        objects = ObjectCounts(
            objects=sum(kinds.values()),
            streams=kinds["stream"],
            object_streams=kinds["object stream"],
            cross_reference_streams=kinds["cross-reference stream"],
            dictionaries=kinds["dictionary"],
            arrays=kinds["array"],
        )
        return FileStructure(
            misread=False,
            objects=objects,
            encryption=encryption,
            pages=pages,
            warnings=warnings,
            page_objects=None if pages is None else tuple(self._pages),
        )

    def active_content(self) -> ActiveContent:
        """The file's actions and the entries that name them, its XFA and its
        embedded files.

        Read from a view of its own, as structure(), every object read: an
        action is looked for where no entry names it too, in the objects, so
        not in the trailer of a cross-reference table. The entries are those of
        ISO 32000-2, 12.6.3; a page's are read from the page object the file's
        page tree lists, and where the pages QPDF found are not those objects,
        no action is known. Where QPDF warned that it mis-read an object,
        nothing here is.
        """
        self._check_open()
        with self._own_view() as pdf:
            # An action's /S, by the object it is written in where it is one
            # of its own (_read_once), for the scan and the walk.
            kinds: dict[tuple[int, int], object] = {}
            found, files, streams = _scan(pdf, kinds)
            walked = (
                _ActionWalk(pdf, kinds).walked(self._pages, found)
                if self._pages_as_written
                else None
            )
            xfa = _xfa(pdf.Root)
            # Taken after the reading, so that they hold what it raised.
            warnings = tuple(str(message) for message in pdf.get_warnings())
            rules = _DupKeyRules(pdf, self._data, self._encrypt_objgen)
            misread = any(not rules.countable(m) for m in warnings)
        if misread:
            return ActiveContent(
                misread=True,
                actions=None,
                sequences=None,
                triggers=None,
                xfa=None,
                embedded_files=None,
                embedded_streams=None,
                warnings=warnings,
            )
        actions, sequences, triggers = walked if walked is not None else (None, None, None)
        return ActiveContent(
            misread=False,
            actions=actions,
            sequences=sequences,
            triggers=triggers,
            xfa=xfa,
            embedded_files=files,
            embedded_streams=streams,
            warnings=warnings,
        )

    def action_scripts(self, max_bytes: int) -> tuple[ActionScript, ...]:
        """The /JS of each action of kind JavaScript, by its index in
        active_content().actions, all of them together no longer than
        `max_bytes`. One that several actions name is read, held and counted
        once; one that does not fit what the scripts before it left is not
        read, and leaves it to those after it."""
        self._check_open()
        with self._own_view() as pdf:
            kinds: dict[tuple[int, int], object] = {}
            found = _scan(pdf, kinds)[0]
            if not self._pages_as_written:
                return ()
            walk = _ActionWalk(pdf, kinds)
            actions = walk.walked(self._pages, found)[0]
            # What QPDF said of the objects is active_content()'s to judge.
            pdf.get_warnings()
            left = max_bytes
            read: dict[tuple[int, int], ActionScript] = {}
            filters = _Filters()
            rows: list[ActionScript] = []
            for index, action in enumerate(actions):
                if action.kind != b"JavaScript":
                    continue
                with pikepdf.explicit_conversion():
                    # A number too as an object, which knows its reference.
                    value = walk.dictionaries[index].get("/JS")
                at = _objgen(value) if value is not None and value.is_indirect else None
                script = read.get(at) if at is not None else None
                if script is None:
                    data, reason, detail = _script(value, left, filters)
                    if pdf.get_warnings():
                        data, reason, detail = None, "unreadable", _SCRIPT_WARNED
                    script = ActionScript(
                        action=index, written_in=at, data=data, reason=reason, detail=detail
                    )
                    left -= len(data or b"")
                    if at is not None:
                        read[at] = script
                rows.append(replace(script, action=index))
        return tuple(rows)

    @contextmanager
    def _own_view(self) -> Iterator[pikepdf.Pdf]:
        """A view of the file for one call, closed after it, QPDF's recovery
        off as open() reads; its warnings stay its own (structure())."""
        sources: list[_Input] = []
        try:
            with _translated():
                pdf = _opened(
                    self._data,
                    self._password,
                    sources,
                    attempt_recovery=False,
                    inherit_page_attributes=False,
                )
                try:
                    yield pdf
                finally:
                    pdf.close()
        finally:
            for source in sources:
                source.close()

    def check_page_tree(self) -> None:
        with _translated():
            _check_page_tree(self._unwalked.Root.Pages, self._pages)

    def page_settings(self, index: int) -> PageSettings:
        with _translated():
            page = self._unwalked.get_object(self._annotated_page(index))
            turn = _inherited(page, "/Rotate")
            rotation = 0 if turn is None else _integer(turn)
            if rotation is None or rotation % 90:
                raise EngineFailure(FailureKind.FORMAT, f"invalid /Rotate on page {index}")
            media = _edit_box(_inherited(page, "/MediaBox"))
            raw = _inherited(page, "/CropBox")
            crop = _edit_box(raw)
            if media is None or (raw is not None and crop is None):
                raise EngineFailure(FailureKind.FORMAT, f"unreadable page box on page {index}")
            return PageSettings(media, crop, rotation, "/CropBox" in page, "/Rotate" in page)

    def page_digest(self, plan: Selection | None = None) -> bytes:
        """Bind page references to positions across renumbering and selection."""
        with self._own_view() as pdf:
            order = range(len(self._pages)) if plan is None else plan.order
            if plan is not None:
                _project_forms(pdf, plan.forms)
            graph = _SelectionGraph("page")
            graph.seen.update({self._pages[old]: i for i, old in enumerate(order)})
            if plan is not None:
                graph.outline(pdf, self._pages, plan)
            removed = _link_slots(plan.links) if plan is not None else {}
            for old in order:
                page = pdf.get_object(self._pages[old])
                values = pikepdf.Dictionary(page)
                for key in ("/Parent", "/Rotate", "/CropBox", "/MediaBox", "/Resources"):
                    if key in values:
                        del values[key]
                if old in removed:
                    values.Annots = pikepdf.Array(
                        item for i, item in enumerate(page.Annots) if i not in removed[old]
                    )
                graph.add(values)
                graph.add(_inherited(page, "/Resources"))
                if plan is not None:
                    # An absent rotation and an explicit zero look the same
                    # on display but are different written settings.
                    graph.add(_inherited(page, "/Rotate"))
            if plan is not None:
                graph.catalog(pdf.Root, self._pages, plan)
            _page_warnings(pdf)
            return graph.digest.digest()

    def catalog_targets(self) -> CatalogTargets:
        """Resolve unused names too. The navigation readers only visit used names."""
        with self._own_view() as pdf:
            targets = _Targets(pdf.Root, self._pages)
            if error := targets._collect():
                raise EngineFailure(FailureKind.FORMAT, f"/Dests: {error}")
            if None in targets.names:
                raise EngineFailure(FailureKind.FORMAT, "invalid /Dests key")
            names = tuple(
                (key, NavigationTarget(key=key, explicit=value))
                for key, value in sorted(targets.names.items())
            )
            opening = pdf.Root.get("/OpenAction")
            if opening is not None:
                key = "/A" if isinstance(opening, pikepdf.Dictionary) else "/Dest"
                opening = targets.read({key: opening})
            _page_warnings(pdf)
            return CatalogTargets(names, opening)

    def check_selection_source(
        self, plan: Selection, decode: Callable[[bytes], str | None]
    ) -> tuple[frozenset[AnnotationIdentity], FormSelection]:
        # Admission is a property of the original file, independent of
        # which objects the writer retains or the reopened copy exposes.
        with self._own_view() as pdf:
            _check_page_write(pdf)
            removed = _preflight_selection(pdf, self._pages, plan, decode)
            _page_warnings(pdf)
            return removed

    def write_selection(self, plan: Selection) -> bytes:
        with self._own_view() as pdf:
            kept, omitted, blocked, owners, _, _ = _selection_exclusions(pdf, self._pages, plan)
            _select_forms(pdf, plan.forms)
            blocked.update(ref for ref, _, _ in plan.forms.removed)
            _select_page_tree(pdf, self._pages, plan)
            _select_navigation(pdf, self._pages, plan)
            _check_page_references(pdf, kept, omitted | blocked, set(plan.names), owners)
            return _save_pages(pdf)

    def check_selection(
        self,
        removed: tuple[bytes, ...],
        annotations: frozenset[AnnotationIdentity],
        forms: FormSelection,
        decode: Callable[[bytes], str | None],
    ) -> None:
        with self._own_view() as pdf:
            _check_page_references(
                pdf,
                set(self._pages),
                removed_names=set(removed),
                removed_annotations=annotations,
                forms=forms,
                decode=decode,
            )
            _check_page_tree(pdf.Root.Pages, self._pages)
            for i, ref in enumerate(self._pages):
                page = pdf.get_object(ref)
                for key in _INHERITED_KEYS:
                    if key not in page and _inherited(page, key) is not None:
                        raise EngineFailure(FailureKind.FORMAT, f"page {i}: expected a local {key}")
            _selection_labels(pdf.Root, len(self._pages))
            _page_warnings(pdf)

    def write_geometry(self, rotations: dict[int, int], crops: dict[int, ExactBox]) -> bytes:
        with self._own_view() as pdf:
            _check_page_write(pdf)
            _check_page_tree(pdf.Root.Pages, self._pages)
            for index, rotation in rotations.items():
                pdf.get_object(self._pages[index]).Rotate = rotation
            for index, crop in crops.items():
                # Building an array from Decimals rounds them before QPDF
                # writes them. Parse the four finite coordinates together
                # so the PDF reals keep every digit without exponent syntax.
                tokens = [format(value, "f") for value in crop]
                reals = " ".join(t if "." in t else t + ".0" for t in tokens)
                pdf.get_object(self._pages[index]).CropBox = pikepdf.Object.parse(
                    f"[{reals}]".encode("ascii")
                )
            return _save_pages(pdf)

    def image_names(self, pages: set[int]) -> dict[int, set[str]]:
        with self._own_view() as pdf:
            result = {}
            for i in pages:
                resources = _resources_of(pdf.pages[i].obj)[0]
                result[i] = set(_image_resources(resources).keys())
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "cannot establish page image names")
            return result

    def write_pages(self, additions: PageAdditions) -> tuple[bytes, PageProof]:
        """Bracket original streams without modifying shared arrays or streams."""
        with self._own_view() as pdf, pikepdf.Pdf.new() as scratch:
            if pdf.is_encrypted or _lost_encryption(pdf):
                raise EngineFailure(FailureKind.FORMAT, "the input is encrypted")
            form = pdf.Root.get("/AcroForm")
            _check_signatures(pdf, form if isinstance(form, pikepdf.Dictionary) else {})
            compressed = self._compressed()
            raw = _RawObjects(pdf, self._data, compressed)
            raw.precheck_objstm_containers()
            signature = _page_graph(additions)
            bodies = _font_bodies(pdf, _page_faces(additions))
            depths = {}
            font_names = {}
            for index, item in enumerate(pdf.pages):
                page = item.obj
                if index not in additions:
                    _record_page(signature, page, False)
                    continue
                try:
                    depth = _overlay_depth(pdf, page, compressed, raw, scratch)
                except _WALK_REFUSAL_ERRORS as exc:
                    raise EngineFailure(
                        FailureKind.FORMAT, f"uncertain content walk on page {index}: {exc}"
                    ) from exc
                depths[index] = depth
                original = page.get("/Contents")
                parts = (
                    [original]
                    if isinstance(original, pikepdf.Stream)
                    else ([] if original is None else list(original))
                )
                original_resources, owner = _resources_of(page)
                resources = (
                    pikepdf.Dictionary() if original_resources is None else original_resources
                )
                if not isinstance(resources, pikepdf.Dictionary):
                    raise EngineFailure(FailureKind.FORMAT, "invalid page resources")
                resources, names = _page_fonts(resources, additions[index], bodies)
                images = tuple(
                    run.image for run in additions[index] if isinstance(run, ImagePlacement)
                )
                if images:
                    resources = pikepdf.Dictionary(resources)
                    _install_images(pdf, resources, images)
                font_names[index] = MappingProxyType(dict(names))
                operators = _page_commands(additions[index], names)
                # Start with a newline so a trailing comment ends. The current
                # path is not part of the graphics state restored by Q.
                suffix = b"\n" + b"Q\n" * (depth + 1) + b"n\n" + operators
                contents = pikepdf.Array([pdf.make_stream(b"q\n"), *parts, pdf.make_stream(suffix)])
                signature.add(contents)
                signature.add(pikepdf.Dictionary(resources))
                page.Contents = contents
                if owner is not page or resources is not original_resources:
                    page.Resources = pikepdf.Dictionary(resources)
            written = io.BytesIO()
            _write_preserving_streams(pdf, written)
            if notices := pdf.get_warnings() + scratch.get_warnings():
                raise EngineFailure(
                    FailureKind.FORMAT, f"uncertain content walk or save: {notices[0]}"
                )
            return written.getvalue(), PageProof(
                signature.digest.digest(), depths, MappingProxyType(font_names)
            )

    def verify_pages(self, additions: PageAdditions, proof: PageProof) -> None:
        with self._own_view() as pdf:
            signature = _page_graph(additions)
            verified = {}
            if (
                additions.keys() != proof.depths.keys()
                or additions.keys() != proof.font_names.keys()
            ):
                raise EngineFailure(FailureKind.FORMAT, "different overlay pages")
            for index, item in enumerate(pdf.pages):
                page = item.obj
                _record_page(signature, page, index in additions)
                if index in additions:
                    for run in additions[index]:
                        if isinstance(run, ImagePlacement):
                            objects = _image_resources(page.Resources)
                            _verify_image(objects.get(run.image.name), run.image)
                    # Reconstruct the entire suffix from the input depth and
                    # the caller's plan, independent of the writer's digest.
                    names = _verify_page_fonts(
                        page, additions[index], proof.font_names[index], verified
                    )
                    prefix = b"\n" + b"Q\n" * (proof.depths[index] + 1) + b"n\n"
                    parts = page.get("/Contents")
                    if (
                        not isinstance(parts, pikepdf.Array)
                        or len(parts) < 2
                        or not _overlay_stream(parts[0], b"q\n")
                        or not _matches_suffix(parts[-1], prefix, additions[index], names)
                    ):
                        raise EngineFailure(
                            FailureKind.FORMAT,
                            "written paths, text or images differ from the ordered overlay plan",
                        )
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned checking the written pages")
            if signature.digest.digest() != proof.digest:
                raise EngineFailure(
                    FailureKind.FORMAT, "page content or resources changed unexpectedly"
                )

    # FormWriter. A new private view keeps mutations and save-time
    # warnings out of the reader, even if a later check fails.
    incremental_save = False

    def write_flattened(self, pages: tuple[FlatPage, ...], mode: str) -> Flattened:
        with self._own_view() as pdf:
            local_view = isinstance(pdf.Root.get("/OpenAction"), pikepdf.Dictionary)
            static = mode == "static"
            # A static snapshot accounts for the complete interaction graph
            # alongside navigation, including definitions outside the form.
            _check_form_write(pdf, local_view=local_view and not static)
            if not static:
                buttons = _flat_tree(pdf, pages, local_view=local_view)
            screen = tuple(
                (i, w.index, w.widget)
                for i, page in enumerate(pages)
                for w in page.widgets
                if w.screen_only
            )
            _static_check(not screen or static)
            graph = _FlatGraph(tuple(p.page for p in pages), screen)
            tags = None
            if "/StructTreeRoot" in pdf.Root:
                tags = _FlatTags(
                    pdf,
                    graph.positions,
                    mode == "compatible" or static,
                    static=static,
                    discard=static,
                )
                if not static:
                    tags.plan(pages)
                    graph.replacements = tags.replacements
            removed = evidence = snapshot = None
            action_objects = bound = frozenset()
            if static:
                snapshot = _static_plan(pdf, self._data, self._compressed(), pages, tags, graph)
                buttons = snapshot.buttons
                interactions = snapshot.interactions
                removed = tuple(interactions.bindings)
                action_objects = frozenset(interactions.definitions)
                bound = interactions.owners
                closed = tags.closed if tags else None
                if tags is not None and (tags.widgets or closed):
                    tags.plan(pages)
                    graph.replacements.update(tags.replacements)
                evidence = StaticEvidence(
                    snapshot.ownership.labels,
                    tags is not None and tags.unlinked,
                    snapshot.nav.evidence,
                    discarded_widget_lists=len(snapshot.ownership.detached_lists),
                    discarded_parent_entries=len(closed.keys) if closed else 0,
                    discarded_structure_titles=len(closed.titles) if closed else 0,
                    unlisted_actions=tuple(sorted(closed.actions)) if closed else (),
                    discarded_widget_dates=snapshot.ownership.dates,
                    visibility=tuple(interactions.visibility),
                    resets=tuple(interactions.resets),
                    document_script=snapshot.nav.script,
                    screen_only=screen,
                    discarded_empty_extensions=len(snapshot.form_keys - _FORM_KEYS),
                )
            syntax = _FlatContent(pdf, self._data, self._compressed(), tags, snapshot)
            if any(w.generated is not None for page in pages for w in page.widgets):
                syntax.off_containers(pages)
            for field, members, different in buttons:
                syntax.buttons(field, members, different)
            graph.opening(pdf.Root, syntax.raw)
            changes = []
            for page_index, plan in enumerate(pages):
                page = pdf.get_object(plan.page)
                entries = _flat_page(pdf, page, plan, syntax, page_index, bound)
                graph.page(page, entries)
                if plan.widgets:
                    changes.append((page, entries))
            graph.structure(pdf.Root)
            if evidence is not None and tags is not None:
                # Finalize unused declarations only after the normal blank
                # proof and the linked page placement have both completed.
                unused = snapshot.ownership.unused_fields
                _static_check(
                    unused.keys() <= syntax.blank_nodes and unused.keys() <= tags.mcids.keys()
                )
                evidence = replace(
                    evidence,
                    isolated_text_slots=len(tags.isolated),
                    unowned_artifacts=len(tags.unowned_artifacts),
                    logical_artifacts=len(tags.logical_artifacts),
                    detached_layout_paragraphs=len(tags.layout_paragraphs),
                    discarded_field_declarations=len(unused),
                )
            syntax.verify_space_fonts()
            if snapshot is not None:
                evidence = replace(
                    evidence,
                    encoding_uses=snapshot.encodings.verify(graph),
                    overprint=tuple(syntax.overprint),
                    cmyk_pages=tuple(syntax.cmyk_pages),
                )
            _group_check(not syntax.spaced_inks, "unowned spot colour")
            graph.receipts(pdf, evidence, syntax.normalized, syntax.generated, tags)
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned planning flattening")
            # Freeze the expected result before touching the page tree.
            expected = graph.digest.digest()
            for ref, (key, value) in graph.replacements.items():
                if value is None:
                    del pdf.get_object(ref)[key]
                else:
                    pdf.get_object(ref)[key] = value
            for page, (contents, resources, kept) in changes:
                page.Contents = contents
                page.Resources = resources
                if kept is None:
                    del page["/Annots"]
                else:
                    page.Annots = kept
            del pdf.Root["/AcroForm"]
            if screen:
                pdf.Root.OCProperties = graph.optional
            written = io.BytesIO()
            # Keep the saved-copy proof conventional even for a packed input.
            options = {}
            if snapshot is not None and snapshot.storage.packed:
                options["object_stream_mode"] = pikepdf.ObjectStreamMode.disable
            pdf._save(
                written,
                deterministic_id=True,
                fix_metadata_version=False,
                compress_streams=False,
                stream_decode_level=pikepdf.StreamDecodeLevel.none,
                **options,
            )
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned flattening the form")
            return Flattened(
                written.getvalue(),
                expected,
                tuple(syntax.grouped.items()),
                tuple(syntax.generated),
                tags.retained if tags else None,
                removed,
                action_objects,
                evidence,
                tuple(syntax.normalized),
            )

    def verify_flattened(
        self, pages: tuple[tuple[int, int], ...], written: Flattened
    ) -> StaticNavigation | None:
        with self._own_view() as pdf:
            if (
                any(k in pdf.Root for k in ("/AcroForm", "/Perms"))
                or ("/OCProperties" in pdf.Root)
                != bool(written.static and written.static.screen_only)
                or pdf.is_encrypted
                or _lost_encryption(pdf)
            ):
                raise EngineFailure(FailureKind.FORMAT, "unexpected form or document restrictions")
            graph = _FlatGraph(pages, written.static.screen_only if written.static else ())
            groups = dict(written.grouped)
            drawn = {item.page for item, _ in written.generated}
            tags = None
            if "/StructTreeRoot" in pdf.Root:
                # Resolve the written associations from scratch, including
                # the IDs the actual page streams declare after the rewrite.
                tags = _FlatTags(
                    pdf,
                    graph.positions,
                    written.retained is not None,
                    static=written.static is not None,
                )
            _tag_check(
                (tags.retained if tags else None) == written.retained,
                "changed structure-only annotation association",
            )
            snapshot = None
            if written.removed is not None:
                snapshot = _static_plan(pdf, self._data, self._compressed(), None, tags, graph)
                if written.static is not None and written.static.discarded_parent_entries:
                    # Rewriting can renumber objects. An old record left in
                    # the xref would still disclose metadata to a recipient.
                    live = _reachable(pdf.trailer)
                    _closed_check(
                        all(
                            obj.objgen in live
                            for obj in pdf.objects
                            if isinstance(obj, (pikepdf.Array, pikepdf.Dictionary, pikepdf.Stream))
                        )
                    )
            syntax = None
            if tags is not None or groups or drawn or snapshot is not None:
                syntax = _FlatContent(pdf, self._data, self._compressed(), tags, snapshot)
            graph.opening(
                pdf.Root, syntax.raw if syntax else _RawObjects(pdf, self._data, self._compressed())
            )
            for index, ref in enumerate(pages):
                page = pdf.get_object(ref)
                if syntax is not None and (
                    tags is not None
                    or index in groups
                    or index in drawn
                    or index in graph.screen_pages
                ):
                    resources = _resources_of(page)[0]
                    syntax.page(
                        page,
                        resources,
                        saved=groups.get(index),
                        hairlines=snapshot is not None and index in drawn,
                    )
                    contents = page.get("/Contents")
                else:
                    # Preserve the graph-only read order for QPDF diagnostics.
                    contents = page.get("/Contents")
                    resources = _resources_of(page)[0]
                graph.page(page, (contents, resources, page.get("/Annots")))
            if written.static is not None:
                _group_check(
                    not syntax.spaced_inks
                    and tuple(syntax.cmyk_pages) == written.static.cmyk_pages,
                    "changed process colour placements",
                )
                _saved_hairlines(pdf, pages, written.generated)
            else:
                for item, art in written.generated:
                    page = pdf.get_object(pages[item.page])
                    _saved_off(_resources_of(page)[0], item.key, art)
            graph.structure(pdf.Root)
            graph.receipts(pdf, written.static, written.normalized, written.generated, tags)
            if snapshot is not None and written.static.encoding_uses:
                snapshot.encodings.reopen(graph, written.static.encoding_uses)
            for item in written.normalized:
                _static_check(snapshot is not None and 0 <= item.page < len(pages))
                page = pdf.get_object(pages[item.page])
                objects = _resources_of(page)[0].get("/XObject")
                _static_check(isinstance(objects, pikepdf.Dictionary))
                if item.space:
                    syntax.space_stream(objects.get(item.key), typed=True)
                else:
                    syntax.marker_stream(objects.get(item.key), saved=True)
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned reading the flattened pages")
            if graph.digest.digest() != written.expected:
                raise EngineFailure(
                    FailureKind.FORMAT, "flattened page or resources differ from plan"
                )
            if snapshot is not None:
                for item in written.static.overprint:
                    page = pdf.get_object(pages[item.page])
                    objects = _resources_of(page)[0].get("/XObject")
                    _static_check(isinstance(objects, pikepdf.Dictionary))
                    form = objects.get(item.key)
                    _static_check(isinstance(form, pikepdf.Stream))
                    if item.page in groups:
                        _static_check(item.key in groups[item.page])
                    else:
                        # An untagged page without a group need not have
                        # gone through the saved page content walk.
                        syntax.form(form)
                    _static_check(form.objgen in syntax.outlines, "changed overprint binding")
            if any(
                isinstance(obj, pikepdf.Dictionary)
                and (_looked_up(obj, "/Subtype") == pikepdf.Name.Widget or "/FT" in obj)
                for obj in pdf.objects
            ):
                raise EngineFailure(FailureKind.FORMAT, "retained field or widget dictionary")
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned verifying form removal")
            return snapshot.nav.evidence if snapshot is not None else None

    def subset_tags(self, *, overlay: bool = False) -> frozenset[str]:
        tags: set[str] = set()
        with self._own_view() as pdf:
            if overlay:
                form = pdf.Root.get("/AcroForm")
                _check_signatures(
                    pdf, form if isinstance(form, pikepdf.Dictionary) else {}, tags=tags
                )
            else:
                _check_form_write(pdf, tags=tags)
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned reading font subset tags")
        return frozenset(tags)

    def text_styles(
        self, fields: tuple[tuple[int, int], ...], overrides: tuple[str | None, ...]
    ) -> tuple[TextStyle, ...]:
        with self._own_view() as pdf:
            _check_form_write(pdf)
            profiles: dict[tuple[int, int], bytes] = {}
            styles = tuple(
                _text_style(pdf, pdf.get_object(ref), override, profiles)
                for ref, override in zip(fields, overrides, strict=True)
            )
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned reading text field styles")
            return styles

    def radio_signature(self, changes: tuple[ButtonChange, ...]) -> bytes:
        with self._own_view() as pdf:
            _check_form_write(pdf)
            resources = _FormResources("radio")
            for change in changes:
                field, widgets = _field_objects(pdf, change)
                resources.group(field, widgets, change)
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned reading radio resources")
            return resources.digest.digest()

    def choice_signature(self, changes: tuple[TextChange, ...], *, written: bool) -> bytes:
        with self._own_view() as pdf:
            _check_form_write(pdf)
            resources = _FormResources("choice")
            for change in changes:
                field, widgets = _field_objects(pdf, change)
                _choice_declarations(field, widgets, change, resources, written=written)
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned reading choice fields")
            return resources.digest.digest()

    def write_fields(self, changes: tuple[ButtonChange | TextChange, ...]) -> bytes:
        with self._own_view() as pdf:
            _check_form_write(pdf)
            targets = [_field_objects(pdf, change) for change in changes]
            fonts = _batch_fonts(pdf, changes)
            for change, (field, widgets) in zip(changes, targets, strict=True):
                if isinstance(change, TextChange):
                    _write_text(pdf, field, widgets, change, fonts)
                    continue
                # Name(str) would re-encode non-UTF-8 names.
                for obj, key, raw in _button_entries(field, widgets, change):
                    obj[key] = _name_of(b"/" + raw)
            written = io.BytesIO()
            # Keep existing streams encoded as supplied, including the two
            # appearances. Leave XMP alone, as in rewrite_decrypted.
            _write_preserving_streams(pdf, written)
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned while filling the form")
            return written.getvalue()

    def verify_fields(self, changes: tuple[ButtonChange | TextChange, ...]) -> None:
        with self._own_view() as pdf:
            _check_form_write(pdf)
            verified: dict[EmbeddedFont, tuple[int, int]] = {}
            for change in changes:
                field, widgets = _field_objects(pdf, change)
                if isinstance(change, TextChange):
                    _verify_text(field, widgets, change, verified)
                    continue
                # The public field value can be inherited. Require the entry
                # on the actual terminal field and every widget's own /AS.
                for obj, key, raw in _button_entries(field, widgets, change):
                    value = obj.get(key)
                    if not isinstance(value, pikepdf.Name) or _name_bytes(value) != raw:
                        raise EngineFailure(FailureKind.FORMAT, f"wrong written button {key}")
            if pdf.get_warnings():
                raise EngineFailure(FailureKind.FORMAT, "QPDF warned checking the written form")

    def long_text_string(
        self, index: int, *, max_bytes: int | None = None, max_forms: int | None = None
    ) -> StringScan:
        """Check only pages with a verified position in the page tree."""
        if not self._pages_as_written or index >= len(self._pages):
            return _INDETERMINATE

        def scan(view):
            page = view.get_object(self._pages[index])
            resources = _inherited(page, "/Resources")
            context = _Context(resources, ("page",), resources, ("page",))
            joined = _ParsedStreams(self._compressed(), max_bytes=max_bytes, max_forms=max_forms)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    if max_bytes is not None:
                        joined._page_content_bytes(page)
                    return _long_text_string(joined._page_content(page), context, joined)
                except (_CannotCount, _ByteWalkStop):
                    return _INDETERMINATE

        with _translated():
            result = self._string_checks.read((index, max_bytes, max_forms), scan)
            return result if isinstance(result, StringScan) else _INDETERMINATE

    def suspect_font(self, index: int) -> bool:
        """A cheap reason to ask PDFium for *its* page. No stream data here.

        Even a wrong page mapping can at most trigger an unnecessary check
        or miss an opportunity to check. The decision never uses this view.
        """
        if index >= len(self._pages) or len(self._data) > 16 * 1024 * 1024:
            return False

        def suspect(view):
            declarations = _font_declarations(view.get_object(self._pages[index]), hint=True)
            return bool(declarations)

        with _translated():
            return self._font_hints.read(index, suspect) is True

    def text_uses_pattern(self, index: int, used: ColoursUsed) -> bool | None:
        """Whether the content page_content_text read with `used` sets a pattern
        colour, as page_uses_pattern has it; None where that cannot be read.

        The colour spaces are read in the document's view for them, so that a
        broken one costs neither the text nor the alphas."""
        self._check_open()
        if used.pattern is not False:
            return used.pattern
        objgen = self._annotated_page(index)
        with _translated():
            named = _Named(self._colour_view, objgen)
            found = [_is_pattern_space(named, *space) for space in used.spaces]
            if True not in found:
                for form, images in used.contents:
                    key = objgen if form is None else form
                    alike = named.read(
                        ("alike", key),
                        lambda view, at=key, held=images: _read_alike(view, at, held),
                    )
                    if alike is not True:
                        return None
        return True if True in found else None if None in found else False

    def appearances(self, index: int) -> tuple[AnnotationAppearance, ...]:
        """Each entry of the page's /Annots with the normal appearance PDFium would draw.

        () when /Annots is absent or not an array; annotation_count() tells
        the two apart. The appearance is selected as PDFium selects it
        (_selected_appearance). Where QPDF's parser warned that it mis-read an
        object of the file during the selection pass in this fresh view (`said`,
        which also holds the page's pattern-check warnings before it), every
        appearance of the page is undecided and uses_pattern unknown: QPDF's
        view of the annotations is not the file's. Warnings heard in a later
        colour walk of one content or appearance are judged in that content's
        or appearance's own view (page_painted, appearance_painted).

        Read in a fresh prepared view (or this batch's fresh selection view,
        never `_unwalked`), so what earlier readers or earlier calls decoded
        cannot change the answer or spend a warning first (#243). All items of
        `/Annots` and their selections are read before `misread` is judged once
        for the pass, so `/Annots` order never decides which appearances are
        undecided (task-173 review).
        """
        self._check_open()
        objgen = self._annotated_page(index)
        with _translated(), self._steps_view() as (view, said):
            page = view.get_object(objgen)
            annots = page.get("/Annots")
            self._heard(said, view)
            if not isinstance(annots, pikepdf.Array):
                return ()
            items = [annots[pos] for pos in range(len(annots))]
            self._heard(said, view)
            resources = _inherited(page, "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            rows = []
            for position, item in enumerate(items):
                entry = _annotation_entry(position, item)
                if not entry.dictionary:
                    rows.append((entry, None, None, None, None, None))
                    continue
                kept = _Kept()
                rect = item.get("/Rect")
                flags = item.get("/F")
                selected = _selected_appearance(item)
                self._heard(said, view)
                appearance = None
                if isinstance(selected, pikepdf.Stream):
                    appearance = _appearance(selected, top, kept, self._compressed())
                    # Reading it can warn of an object of its own (C1).
                    self._heard(said, view)
                rows.append((entry, rect, flags, selected, appearance, kept))
            misread = any(not self._countable(m, view) for m in said)
            out = []
            for entry, rect, flags, selected, appearance, kept in rows:
                if not entry.dictionary:
                    # QPDF can drop a whole annotation it cannot read; PDFium
                    # still draws it (measured, 2026-10-01), so say why.
                    out.append(
                        AnnotationAppearance(
                            entry,
                            None,
                            None,
                            None,
                            "QPDF warns that it misread an object of the file" if misread else None,
                        )
                    )
                    continue
                if misread and appearance is not None:
                    appearance = SelectedAppearance(
                        object_number=appearance.object_number,
                        generation=appearance.generation,
                        data=appearance.data,
                        bbox=appearance.bbox,
                        matrix=appearance.matrix,
                        uses_pattern=None,
                    )
                undecided = (
                    selected
                    if isinstance(selected, str)
                    else ("QPDF warns that it misread an object of the file" if misread else None)
                )
                out.append(
                    AnnotationAppearance(
                        entry,
                        None if rect is None else _written(rect, 0, kept),
                        None if flags is None else _written(flags, 0, kept),
                        appearance,
                        undecided,
                    )
                )
            return tuple(out)

    def page_uses_pattern(self, index: int) -> bool | None:
        """Whether the page's content, or a form it draws, sets a pattern colour.

        A pattern colour is set by scn or SCN with a name; PDFium gives no
        colour for it that pdfacts can use (issue G2). None where QPDF cannot
        read the content, or a name an operator of it names has no bytes
        (_content_name).

        Read in a fresh prepared view (this batch's fresh view in paths() and
        images(), a fresh view of its own otherwise), never `_unwalked`.
        """
        self._check_open()
        objgen = self._annotated_page(index)
        with _translated(), self._steps_view() as (view, said):
            self._heard(said, view)
            page = view.get_object(objgen)
            resources = _inherited(page, "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            # The joined content lives in the counter's scratch document, which
            # must outlive the parsing.
            counter = _ParsedStreams(self._compressed())
            found = _uses_pattern(lambda: counter._page_content(page), top, self._compressed())
            self._heard(said, view)
            return None if any(not self._countable(m, view) for m in said) else found

    def page_painted(self, index: int, cap: int) -> tuple[Painted, ...] | None:
        """For each path PDFium makes of the page's content, in its order,
        forms where they are drawn: the colour QPDF reads for its fill and its
        stroke (_painted). None where page_uses_pattern is None for the same
        reasons, and where QPDF reads more than `cap` paths.

        Read in a fresh prepared view of its own (_fresh_colour_view), so a
        warning QPDF gives once per view (for example while decoding an
        object stream holding a pattern) is heard on this page's content read
        whatever earlier readers or pages decoded in `_unwalked` (#243).
        """
        self._check_open()
        objgen = self._annotated_page(index)
        said: list[str] = []
        with _translated(), self._fresh_colour_view(said) as view:
            page = view.get_object(objgen)
            resources = _inherited(page, "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            counter = _ParsedStreams(self._compressed())
            self._heard(said, view)
            found = _painted(lambda: counter._page_content(page), top, cap)
            # A warning QPDF gives while it reads the content, about the
            # content or an object, means PDFium may read it otherwise (C1).
            heard = self._heard(said, view)
            scratch = counter._scratch.get_warnings()
            misread = any(not self._countable(m, view) for m in said)
            if heard or scratch:
                return None
            return None if misread else found

    def appearance_painted(self, index: int, position: int, cap: int) -> tuple[Painted, ...] | None:
        """As page_painted(), for the normal appearance PDFium would draw for
        the entry at `position` of the page's /Annots, which starts from the
        default state (measured, C1); None where QPDF selects none.

        Read in a fresh prepared view of its own for this appearance only
        (_fresh_colour_view): warnings of the page's content or of another
        appearance never make this appearance's colours unread (#243 review).
        """
        self._check_open()
        objgen = self._annotated_page(index)
        said: list[str] = []
        with _translated(), self._fresh_colour_view(said) as view:
            page = view.get_object(objgen)
            annots = page.get("/Annots")
            if not isinstance(annots, pikepdf.Array) or not 0 <= position < len(annots):
                return None
            resources = _inherited(page, "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            item = annots[position]
            selected = _selected_appearance(item) if isinstance(item, pikepdf.Dictionary) else None
            if not isinstance(selected, pikepdf.Stream):
                return None
            self._heard(said, view)
            misread = any(not self._countable(m, view) for m in said)
            found = _painted(lambda: selected, top.drawing(selected), cap)
            heard = self._heard(said, view)
            if heard:
                return None
            return None if misread else found

    @contextmanager
    def colour_pairing(self) -> Iterator[None]:
        """One fresh prepared view shared by the pattern and appearance steps
        of one paths()/images() colour-pairing read (#243).

        Content (`page_uses_pattern`) runs first on it and `appearances` next,
        always in that order on a brand-new prepared view, so `appearances` sees
        this batch's page-content warnings in `self._pairing_said` without ever
        depending on what an earlier reader or an earlier call decoded in
        `_unwalked`. The colour-by-colour reads (`page_painted`,
        `appearance_painted`) open further views of their own per content or
        appearance, never this shared one.
        """
        if self._pairing_view is not None:
            yield
            return
        sources: list[_Input] = []
        view: pikepdf.Pdf | None = None
        try:
            view = _opened(
                self._data,
                self._password,
                sources,
                attempt_recovery=False,
                inherit_page_attributes=False,
            )
            self._prepare_colour_view(view)
            said: list[str] = []
            self._heard(said, view)
            self._pairing_view, self._pairing_said = view, said
            yield
        finally:
            self._pairing_view, self._pairing_said = None, None
            closables: list[Closable] = ([view] if view is not None else []) + list(sources)
            if closables:
                with suppress(pikepdf.PasswordError, pikepdf.PdfError):
                    close_each(*closables)

    @contextmanager
    def _steps_view(self) -> Iterator[tuple[pikepdf.Pdf, list[str]]]:
        """(view, warnings list `said`) for pattern and appearance steps."""
        if self._pairing_view is not None and self._pairing_said is not None:
            yield self._pairing_view, self._pairing_said
            return
        said: list[str] = []
        with self._fresh_colour_view(said) as view:
            yield view, said

    @contextmanager
    def _fresh_colour_view(self, said: list[str] | None = None) -> Iterator[pikepdf.Pdf]:
        """One fresh prepared view for one QPDF colour reading of paths()/images().

        Opened from the file's bytes with the password (as for the text view),
        prepared with `_prepared`, and closed on leaving the block. Every reading
        starts from the same unread object caches whatever earlier readers or
        pages decoded in `_unwalked`, so QPDF's warnings given once per view
        (such as an object stream's Flate warning) are heard on every call.
        Warnings of preparation are drained into `said` (when given) and into
        the document's deduplicated warnings before the block runs. Nothing in `_unwalked`
        is read or resolved here; for cleanly prepared files the view is
        prepared by replaying open's file-level plan (#277).
        """
        sources: list[_Input] = []
        view: pikepdf.Pdf | None = None
        try:
            view = _opened(
                self._data,
                self._password,
                sources,
                attempt_recovery=False,
                inherit_page_attributes=False,
            )
            self._prepare_colour_view(view)
            self._heard(said, view)
            yield view
        finally:
            closables: list[Closable] = ([view] if view is not None else []) + list(sources)
            if closables:
                with suppress(pikepdf.PasswordError, pikepdf.PdfError):
                    close_each(*closables)

    def _prepare_colour_view(self, view: pikepdf.Pdf) -> None:
        """Prepare a fresh colour or pairing view (#243, #277).

        For a file whose open-time page-tree and object-stream checks passed,
        open() computed once which indirect page-tree objects and object
        streams QPDF loaded (in load order). Replay exactly those QPDF loads on
        the fresh view instead of repeating the Python page-tree walk, xref
        dict rebuild and object-stream header re-parsing: each fresh view still
        starts with the same QPDF object and stream cache and hears the same
        once-per-view warnings, with no call observing an earlier call.
        A plan is only made when `unwalked` gave no warning at open up to and
        including `_prepared` (its warnings are handed to the document). Files
        with such warnings or failing those checks run full `_prepared`.
        """
        if self._prep_plan is None:
            _prepared(view)
            return
        tree_order, objstm_numbers = self._prep_plan
        for objgen in tree_order:
            view.get_object(objgen)
        for stream_num in objstm_numbers:
            stream = view.get_object(stream_num, 0)
            if isinstance(stream, pikepdf.Stream):
                stream.get("/N")
                stream.get("/First")
                stream.read_bytes()

    def path_operand_fault(self, index: int) -> tuple[PathOperandFinding, ...]:
        """Findings of the path-operand scan on page content and selected appearances.

        Runs in a fresh QPDF view of its own, prepared like the colour views
        (`_prepare_colour_view`, #277); never touches `_unwalked` or any shared view, so
        other facts cannot change. Open/preparation warnings are drained
        before scanning, as in `_text_view`, and never added to
        `self._warnings`, so `Document.warnings` does not gain warnings from
        this scan. Returns findings per scope that found a fault, in a
        deterministic order: page scope first (`appearance_index=None`), then
        each selected normal appearance in `/Annots` order. A colour-operator
        fault is noted without stopping the scope's walk, so a later
        non-colour fault in the same scope is still found (the colour fault is
        reported first, in scan order); only a non-colour fault stops the
        walk. An exception makes the scope `unreadable`. This includes a stop
        at QPDF's parser limit (#311) and an operator hidden from the scan
        in a dictionary or array (#317). Warnings alone are discarded locally
        (#276).
        """
        self._check_open()
        objgen = self._annotated_page(index)
        sources: list[_Input] = []
        view: pikepdf.Pdf | None = None
        scratch: pikepdf.Pdf | None = None
        findings: list[PathOperandFinding] = []
        try:
            try:
                with _translated():
                    view = _opened(
                        self._data,
                        self._password,
                        sources,
                        attempt_recovery=False,
                        inherit_page_attributes=False,
                    )
                    self._prepare_colour_view(view)
                    # Open/preparation warnings, not warnings of the scan itself.
                    view.get_warnings()
                    page = view.get_object(objgen)
                    resources = _inherited(page, "/Resources")
                    top = _Context(resources, ("page",), resources, ("page",))
                    scratch = pikepdf.new()
                    # One 0x80/0xFF-adjusted copy per indirect stream for this
                    # scan call, however often a form is drawn (review 221).
                    copies: dict[tuple[int, int], tuple[pikepdf.Stream, bool, bool]] = {}

                    def page_join() -> pikepdf.Stream:
                        contents = page.get("/Contents")
                        if isinstance(contents, pikepdf.Stream):
                            parts = [contents]
                        elif isinstance(contents, pikepdf.Array):
                            parts = [part for part in contents if isinstance(part, pikepdf.Stream)]
                        else:
                            parts = []
                        data = b" ".join(part.read_bytes() for part in parts)
                        return pikepdf.Stream(scratch, data)

                    def run_scope(app_index: int | None, make_owner, ctx: _Context) -> None:
                        fault_op: str | None = None
                        fault_detail = ""
                        failed = False
                        colour_fault: list[tuple[str, str]] = []
                        try:
                            with warnings.catch_warnings():
                                warnings.simplefilter("ignore")
                                _walk_path_operands(
                                    make_owner(), ctx, 0, (), scratch, copies, colour_fault
                                )
                        except MemoryError:
                            raise
                        except _PathOperandFault as fault:
                            fault_op, fault_detail = fault.op, fault.detail
                        except Exception:
                            failed = True
                        finally:
                            try:
                                view.get_warnings()
                            except Exception:
                                failed = True
                        # A warning alone changes nothing. A stop at a parser
                        # limit raises in _walk_path_operands (#311).
                        if failed:
                            findings.append(
                                PathOperandFinding(
                                    app_index, "unreadable", _PATH_SCAN_UNREAD_DETAIL, None
                                )
                            )
                            return
                        # Any noted colour fault was met before the non-colour
                        # fault that stopped the walk (scan order).
                        if colour_fault:
                            cop, cdetail = colour_fault[0]
                            findings.append(
                                PathOperandFinding(app_index, "invalid-in-file", cdetail, cop)
                            )
                        if fault_op is not None:
                            findings.append(
                                PathOperandFinding(
                                    app_index, "invalid-in-file", fault_detail, fault_op
                                )
                            )

                    run_scope(None, page_join, top)
                    try:
                        annots = page.get("/Annots")
                        n_annots = len(annots) if isinstance(annots, pikepdf.Array) else 0
                    except MemoryError:
                        raise
                    except Exception:
                        findings.append(
                            PathOperandFinding(None, "unreadable", _PATH_SCAN_UNREAD_DETAIL, None)
                        )
                        n_annots = 0
                    for pos in range(n_annots):
                        try:
                            item = annots[pos]
                            selected = (
                                _selected_appearance(item)
                                if isinstance(item, pikepdf.Dictionary)
                                else None
                            )
                        except MemoryError:
                            raise
                        except Exception:
                            findings.append(
                                PathOperandFinding(
                                    pos, "unreadable", _PATH_SCAN_UNREAD_DETAIL, None
                                )
                            )
                            continue
                        if isinstance(selected, pikepdf.Stream):
                            sel_ctx = top.drawing(selected)
                            run_scope(pos, lambda s=selected: s, sel_ctx)
            except MemoryError:
                raise
            except Exception:
                return (PathOperandFinding(None, "unreadable", _PATH_SCAN_UNREAD_DETAIL, None),)
        finally:
            if scratch is not None:
                with suppress(pikepdf.PdfError):
                    scratch.close()
            if view is not None:
                with suppress(pikepdf.PdfError):
                    view.get_warnings()
            closables = ([] if view is None else [view]) + sources
            if closables:
                with suppress(pikepdf.PdfError, pikepdf.PasswordError):
                    close_each(*closables)
        return tuple(findings)

    def page_content_text(self, index: int, cap: int | None) -> ContentText:
        """The codes the page's content shows, as pdfacts reads the content on
        QPDF's tokens (TextRules.V2): forms where they are drawn, down to
        _FORM_DEPTH; the glyphs of a Type 3 font and the appearances of
        annotations are not page content. Unread where QPDF warns while it
        reads the content or an object (the reason "unreadable"), where the
        content writes an operator of text, or a font, as ISO 32000-1 does not
        allow ("invalid-in-file"), and where it uses a font or a part of one
        pdfacts does not read ("not-read"). Stopped beyond `cap` codes. The fonts
        the page used are kept for the next page, and no others (_PageFonts).
        """
        self._check_open()
        try:
            objgen = self._annotated_page(index)
        except EngineFailure as failure:
            if failure.kind is not FailureKind.FORMAT:
                raise
            return ContentText((), False, ("unreadable", failure.detail))
        with _translated():
            self.warnings()
            misread = self._misread()
            view = self._text_view()
            # Taken away while the page is read, and given back only where the
            # read ended with the view as clean as before: a read that is broken
            # off, or that heard a warning QPDF does not repeat, closes it.
            self._text_reader = None
            kept = False
            try:
                answer, kept = self._text_answer(view, objgen, cap, misread)
            finally:
                if kept:
                    self._text_reader = view
                else:
                    self._close_text_view()
            return answer

    def _text_answer(
        self, view: pikepdf.Pdf, objgen: tuple[int, int], cap: int | None, misread: bool
    ) -> tuple[ContentText, bool]:
        """The page's text for page_content_text(), read from `view`, and whether
        the view can be read from again: whether every object it resolved read
        without a warning QPDF gives once."""
        read, said = self._read_page_text(view, objgen, cap)
        if isinstance(read, ContentText):
            return read, not said
        lost = ContentText(
            (), False, ("unreadable", "QPDF warns that it mis-read an object of the file")
        )
        if not said:
            if misread or self._misread():
                return lost, True
            machine, colours = read
            known = ContentText(
                tuple(machine.glyphs), False, None, tuple(machine.shows), colours.used()
            )
            return known, True
        # The first read is not kept while the page is read again. The warnings
        # are counted, not only told apart: what QPDF says once of an object can
        # be in the words it says again of a stream on every read.
        first = Counter(said)
        del read, said
        # QPDF warns of the content and of the streams it decodes each time it
        # reads them, but of an object once, as it first resolves it, and gives
        # what it made of it from then on without a word. The page is read
        # again: what QPDF says again it says on every read. Where it does not
        # say all of it again, the view holds an object it warned of: the view
        # is closed, with the fonts read from it, which may have read clean only
        # because the object was resolved before, and the next page is read from
        # a new view, where the object warns again for any page that resolves
        # it. So a page gives the same answer whichever pages, and readers, came
        # before (#242, #244).
        again, said = self._read_page_text(view, objgen, cap)
        if isinstance(again, ContentText):
            return again, False
        clean = not first - Counter(said)
        # Of what QPDF said once, the page's own warnings decide, not those of
        # pages read before it.
        if not said and not all(self._countable(m, view) for m in first):
            return lost, clean
        content = ContentText((), False, ("unreadable", "QPDF warns while it reads the content"))
        return content, clean

    def _text_view(self) -> pikepdf.Pdf:
        """The view the text of pages is read from: one of its own, so that no
        other reader resolves an object of it first, and a warning QPDF gives
        once of an object is heard by the text that needs the object. Closed
        where the text heard a warning QPDF does not repeat (page_content_text)."""
        if self._text_reader is None:
            # What a broken-off preparation or close left is closed first.
            self._close_text_view()
            before = len(self._text_unclosed)
            view = _opened(
                self._data,
                self._password,
                self._text_unclosed,
                attempt_recovery=False,
                inherit_page_attributes=False,
            )
            self._text_unclosed.insert(before, view)
            _prepared(view)
            # What QPDF says of the file as it opens and is prepared, the view
            # the values come from said too.
            view.get_warnings()
            self._text_reader = view
        return self._text_reader

    def _close_text_view(self) -> None:
        """Close the text's view, and forget the fonts read from it; the next
        page opens another. An engine's error in closing changes no answer; what
        an interrupt kept from being closed stays listed, for the next close."""
        self._text_reader = None
        self._fonts = {}
        if self._text_unclosed:
            with suppress(pikepdf.PasswordError, pikepdf.PdfError):
                close_each(*self._text_unclosed)
            self._text_unclosed = []

    def _read_page_text(
        self, view: pikepdf.Pdf, objgen: tuple[int, int], cap: int | None
    ) -> tuple[ContentText | tuple[TextMachine, _Colours], list[str]]:
        """One read of the page's text from `view` for page_content_text(): the
        answer where the read ends early, or the machine and the colours; and
        what QPDF warned of while the page was read, the read's end too."""
        said: list[str] = []
        try:
            page = view.get_object(objgen)
            resources = _inherited(page, "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            return self._read_text_of(view, page, top, objgen, cap, said), said
        finally:
            self._heard(said, view)

    def _read_text_of(
        self,
        view: pikepdf.Pdf,
        page: pikepdf.Object,
        top: _Context,
        objgen: tuple[int, int],
        cap: int | None,
        said: list[str],
    ) -> ContentText | tuple[TextMachine, _Colours]:
        joined = _ParsedStreams(self._compressed())
        machine = TextMachine(cap)
        fonts = _PageFonts(self._fonts, lambda: self._heard(said, view), view)
        states = _States(self._quiet_view, objgen)
        colours = _Colours(self._compressed())
        try:
            # pikepdf repeats some of QPDF's warnings about the content as
            # Python warnings; QPDF's queue, read below, holds them too.
            # They are kept from the caller.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    _read_text(
                        joined._page_content(page), top, 0, machine, fonts, states, colours, ()
                    )
                except TooMany:
                    return ContentText(tuple(machine.glyphs[:cap]), True, None)
                except TextUnread as unread:
                    return ContentText((), False, (unread.reason, unread.detail))
                except pikepdf.PdfError as error:
                    return ContentText(
                        (),
                        False,
                        ("unreadable", f"QPDF cannot read a stream the text needs: {error}"),
                    )
            self._heard(said, view)
            # Main's unconditional collection: scratch content never holds an
            # eligible file-object duplicate, and a key's printed text can
            # contain an object marker such as `(object 1 0, offset 1)` (round 9).
            said += [str(message) for message in joined._scratch.get_warnings()]
            if fonts.heard and not said:
                said.append("a font was read while QPDF warned")
            return machine, colours
        finally:
            # However the page ended, the document keeps the fonts it used.
            self._fonts = fonts.kept

    def _heard(self, said: list[str] | None = None, view: pikepdf.Pdf | None = None) -> bool:
        """Whether QPDF gave a warning that counts here since the queue of `view`
        (the unwalked one unless given) was last drained; the queue is drained
        into the collected warnings, and counted warnings into `said` where it
        is given. A relaxed object-form duplicate-key warning
        (_DupKeyRules.relaxed) is collected but does not count (#195)."""
        qview = view or self._unwalked
        fresh = [str(message) for message in qview.get_warnings()]
        for message in fresh:
            if message not in self._known_warnings:
                self._warnings.append(message)
                self._known_warnings.add(message)
        rules = self._dup_rules_for(None)
        counted = [message for message in fresh if not rules.relaxed(message)]
        if said is not None:
            said.extend(counted)
        return bool(counted)

    def _misread(self) -> bool:
        """Whether QPDF's parser has warned that it mis-read an object of the file.

        Every warning so far counts, those of the walk in open() too, whether
        or not the caller has asked for them (issues #62 and #201), apart from
        the relaxed duplicate-key warnings of #195 (_DupKeyRules.countable).
        """
        rules = self._dup_rules_for(None)
        return any(not rules.countable(message) for message in self.warnings())

    def _dup_rules_for(self, view: pikepdf.Pdf | None = None) -> _DupKeyRules:
        if view is None or view is self._unwalked:
            if self._dup_rules_cache is None:
                self._dup_rules_cache = _DupKeyRules(
                    self._unwalked, self._data, self._encrypt_objgen
                )
            return self._dup_rules_cache
        return _DupKeyRules(view, self._data, self._encrypt_objgen)

    def _countable(self, message: str, view: pikepdf.Pdf | None = None) -> bool:
        return self._dup_rules_for(view).countable(message)

    def _loses_a_value(self, message: str) -> bool:
        return self._dup_rules_for(None).loses_a_value(message)

    def parsed_streams(self, index: int, check: Callable[[int], bool] | None = None) -> int | None:
        """The content streams PDFium parses for page `index` and its annotations.

        _ParsedStreams counts every drawing of a form down to _FORM_DEPTH,
        each tiling pattern once per page and each soft mask group once per
        fallback resource context. Each reachable Type 3 font counts as 257
        times its largest glyph procedure (_Type3Font). The count includes
        every stream of each annotation's normal appearance.
        None when the count cannot be
        had: a content stream QPDF cannot read, a warning of QPDF's parser
        about an object it mis-read, or an object the two engines read
        differently (measured, 2026-10-01: a stream-object body inside an
        object stream, which QPDF reads as a dictionary and PDFium parses as
        a stream); a name without bytes that an operator of a content stream
        names (_content_name). A FORMAT failure as page_object() gives one,
        or with the reason for refusing a non-name operand of Do or gs.
        """
        objgen = self._annotated_page(index)
        with _translated():
            # Both views' warnings so far, collected and drained, so that the
            # queue read after the count holds only what it raised.
            self.warnings()
            page = self._unwalked.get_object(objgen)
            found = _ParsedStreams(self._compressed()).page(page, self._written_names, check)
            fresh = [str(message) for message in self._unwalked.get_warnings()]
            for message in fresh:
                if message not in self._known_warnings:
                    self._warnings.append(message)
                    self._known_warnings.add(message)
            # QPDF warns of an object it mis-read when it reads it (measured,
            # #83): such a warning can sit in the collected warnings, from what
            # was read before, before this count begins, and one such object
            # read anywhere in the document leaves no page countable — what
            # PDFium makes of the same bytes may be more (measured,
            # 2026-10-01: a name with a #00). So a page counted at first can be
            # refused once another page was read (docs/conventions.md,
            # "Limits"). A relaxed duplicate key can still give a warning
            # without preventing the count (general corpus file 48, #195).
            rules = self._dup_rules_for(None)
            if any(not rules.countable(message) for message in (*fresh, *self._warnings)):
                return None
            if isinstance(found, str):
                raise EngineFailure(
                    FailureKind.FORMAT, f"cannot count page {index} because {found}"
                )
            return found

    def parsed_content(
        self,
        index: int,
        max_forms: int | None,
        max_bytes: int,
        check: Callable[[int], bool] | None = None,
    ) -> ContentWalk:
        """One pre-load walk of page `index` for max_forms (None for none)
        and `max_bytes` of decoded content bytes.

        Uses _ParsedStreams' walk (#266), taking each stream's size before QPDF
        parses it and stopping at the first limit passed (ContentWalk says
        which limit or why a size is undetermined). Same view and warning rules
        as parsed_streams(): FORMAT failures of page_object() as there.
        """
        objgen = self._annotated_page(index)
        walker = _ParsedStreams(self._compressed(), max_forms=max_forms, max_bytes=max_bytes)
        with _translated():
            self.warnings()
            page = self._unwalked.get_object(objgen)
            found = walker.page(page, self._written_names, check)
            fresh = [str(message) for message in self._unwalked.get_warnings()]
            for message in fresh:
                if message not in self._known_warnings:
                    self._warnings.append(message)
                    self._known_warnings.add(message)
            rules = self._dup_rules_for(None)
            if any(not rules.countable(message) for message in (*fresh, *self._warnings)):
                return ContentWalk(detail=_CB_UNCOUNTED)
            if isinstance(found, str):
                return ContentWalk(detail=f"cannot count page {index} because {found}")
            if walker.outcome is not None:
                return walker.outcome
            return ContentWalk(detail=_CB_UNCOUNTED)

    def _written(self) -> set[bytes]:
        """The names the file writes where a key of the counted view can be
        written (_file_names).

        open() has read each object stream on this view already
        (_objects_as_written), and a document whose object streams it could
        not read is not counted.
        """
        with _translated():
            table = self._unwalked.get_xref_table()

        def object_stream(number: int) -> bytes:
            with _translated():
                return self._unwalked.get_object(number, 0).read_bytes()

        # Outside _translated, which would make _CannotCount a failure of QPDF.
        return _file_names(self._data, table, object_stream)

    def _compressed(self) -> frozenset[int]:
        """The numbers of the objects the cross-reference holds in object streams.

        QPDF reads such an object as what its body parses to, PDFium the body
        itself when it looks like a stream object; where the two differ, the
        page cannot be counted (measured, 2026-10-01).
        """
        if self._compressed_objects is None:
            with _translated():
                table = self._unwalked.get_xref_table()
            self._compressed_objects = frozenset(
                number for (number, _generation), entry in table.items() if entry.type == 2
            )
        return self._compressed_objects

    def warnings(self) -> tuple[str, ...]:
        """The warnings QPDF gave so far, for example about a media box it added.

        QPDF hands out each warning once and then forgets it, so they are
        collected here. A warning both views give is kept once. Some messages
        QPDF sends to pikepdf's logger instead, for example about a kid it
        drops; they are not among these.
        """
        self._check_open()
        with _translated():
            walked = [str(message) for message in self._walked.get_warnings()]
            unwalked = [str(message) for message in self._unwalked.get_warnings()]
        for message in (*walked, *unwalked):
            if message not in self._known_warnings:
                self._warnings.append(message)
                self._known_warnings.add(message)
        return tuple(self._warnings)

    def page_path_walk(self, index: int, cap: int) -> tuple[WalkedPath, ...] | None:
        """QPDF's subpath origins for `written_as` from one walk of the page.

        The session's view is reused by the next walk only when this walk
        returned paths without any warning; a refused, warned or failed walk
        retires it. Expected engine/data errors of the optional walk return
        None (`written_as` Unknown), never EngineFailure or EngineError;
        MemoryError and KeyboardInterrupt still go up. Round 8: only when
        the PDF header starts at byte 0; any prefix gives None.
        """
        self._check_open()
        if _HEADER.match(self._data) is None:
            return None
        if self._written_retired:
            # A previous retirement close failed: retry at the next non-session
            # call (session entry already tried one retry), and until it
            # succeeds give Unknown for written_as without opening new views.
            if self._written_scope is None:
                self._try_close_retired()
            if self._written_retired:
                return None
        objgen = self._annotated_page(index)
        with _translated():
            found = None
            try:
                view = self._walk_view()
                compressed = self._compressed()
                found = _page_subpaths_walk(
                    view,
                    objgen,
                    compressed,
                    cap,
                    self._data,
                    raw_objs=self._walk_raw_objects(view, compressed),
                )
            except (MemoryError, KeyboardInterrupt):
                raise
            except _WALK_REFUSAL_ERRORS:
                found = None
        if found is None:
            self._retire_current_written_view()
        return found

    def appearance_path_walk(
        self, index: int, position: int, cap: int
    ) -> tuple[WalkedPath, ...] | None:
        """As page_path_walk(), for the normal appearance at `position`."""
        self._check_open()
        if _HEADER.match(self._data) is None:
            return None
        if self._written_retired:
            # A previous retirement close failed: retry at the next non-session
            # call (session entry already tried one retry), and until it
            # succeeds give Unknown for written_as without opening new views.
            if self._written_scope is None:
                self._try_close_retired()
            if self._written_retired:
                return None
        objgen = self._annotated_page(index)
        with _translated():
            found = None
            try:
                view = self._walk_view()
                compressed = self._compressed()
                found = _appearance_subpaths_walk(
                    view,
                    objgen,
                    position,
                    cap,
                    self._data,
                    compressed=compressed,
                    raw_objs=self._walk_raw_objects(view, compressed),
                )
            except (MemoryError, KeyboardInterrupt):
                raise
            except _WALK_REFUSAL_ERRORS:
                found = None
        if found is None:
            self._retire_current_written_view()
        return found

    @contextmanager
    def written_walk_session(self) -> Iterator[None]:
        """One clean QPDF view shared by the `written_as` walks of one paths().

        Scope is one fresh `_WalkScope` per session (no counter arithmetic, no
        nesting reuse of an earlier scope): entry retires the old view and
        installs its own scope, exit clears `_written_scope` first. An
        interrupt anywhere therefore cannot make a later `paths()` call
        reuse a spent view. Close failures (pikepdf.PdfError or
        EngineFailure) while retiring a previous view leave `_written_retired`
        unchanged and keep this session's walks refusing with Unknown until a
        later retry succeeds; MemoryError and programming errors propagate."""
        self._check_open()
        scope = _WalkScope()
        self._retire_current_written_view()
        self._written_scope = scope
        self._written_session = 1
        try:
            yield
        finally:
            # Clear the scope reference FIRST: even if an interrupt lands between
            # these two lines, _walk_view never sees a live scope afterwards.
            self._written_scope = None
            self._written_session = 0

    def _walk_view(self) -> pikepdf.Pdf:
        if self._written_scope is not None and self._written_view is not None:
            return self._written_view
        return self._fresh_written_view()

    def _walk_raw_objects(self, view: pikepdf.Pdf, compressed: frozenset[int]) -> _RawObjects:
        """Raw xref/dict reader for this live clean view, shared by the walks
        of this session on the same view and never kept past it."""
        scope = self._written_scope
        if scope is not None and scope.raw_objs is not None and scope.raw_objs.view is view:
            return scope.raw_objs
        raw_objs = _RawObjects(view, self._data, compressed)
        if scope is not None:
            scope.raw_objs = raw_objs
        return raw_objs

    def _remember_retired(self, *closables: object) -> None:
        known = {id(c) for c in self._written_retired}
        for c in closables:
            if c is not None and id(c) not in known:
                self._written_retired.append(c)
                known.add(id(c))

    def _try_close_retired(self) -> bool:
        """close_each on retained retired walk views and sources.

        Contains only pikepdf.PdfError and EngineFailure: on such a failure
        `_written_retired` is left exactly as it is (no growth, no rewrite)
        for a retry at the next session or call and at close(), and False is
        returned. MemoryError, KeyboardInterrupt and programming errors such
        as AssertionError, RuntimeError and TypeError propagate unchanged."""
        if not self._written_retired:
            return True
        try:
            close_each(*self._written_retired)
        except (pikepdf.PdfError, EngineFailure):
            return False
        self._written_retired.clear()
        return True

    def _retire_current_written_view(self) -> None:
        """Drop the current walk view from use and close it best-effort, keeping
        it in `_written_retired` until a close_each finishes cleanly."""
        self._remember_retired(self._written_view, *self._written_sources)
        self._written_view = None
        self._written_sources = []
        if self._written_scope is not None:
            self._written_scope.raw_objs = None
        self._try_close_retired()

    def _fresh_written_view(self) -> pikepdf.Pdf:
        """Open a QPDF view that no earlier walk has read.

        `_opened` appends each `_Input` straight into `self._written_sources`,
        so every acquired source is named on `self` from the moment it is
        created. On any exception or interrupt at any line inside `try`, the
        local view and acquired sources are closed (and anything still open
        stays in `_written_retired` and `_written_sources` for close())."""
        if self._written_view is not None or self._written_sources:
            self._retire_current_written_view()
        if self._written_retired:
            raise _CannotCount("a retired walk view has not finished closing")
        if self._written_scope is not None:
            self._written_scope.raw_objs = None
        sources = self._written_sources
        view = None
        try:
            view = _opened(
                self._data,
                self._password,
                sources,
                attempt_recovery=False,
                inherit_page_attributes=False,
            )
            self._written_view = view
        except BaseException:
            self._written_view = None
            self._remember_retired(view, *sources)
            self._try_close_retired()
            self._written_sources = [s for s in sources if not s.closed]
            raise
        return view

    def close(self) -> None:
        """Close the document. A further call does nothing but finish this one."""
        self._closed = True
        try:
            with _translated():
                close_each(
                    self._walked,
                    self._unwalked,
                    self._quiet_view,
                    self._colour_view,
                    self._string_checks,
                    self._font_hints,
                    self._annotation_view,
                    *self._text_unclosed,
                    *self._sources,
                    *([self._written_view] if self._written_view is not None else []),
                    *self._written_sources,
                    *self._written_retired,
                )
            # Only once close_each has finished: an interrupted close() leaves
            # the view and retained items named here for the next close() to pass.
            self._written_view = None
            self._written_retired.clear()
            self._text_unclosed = []
        finally:
            self._text_reader = None
            # What the text's view is made of stays listed until it was closed:
            # a further call closes it, and a view is freed at most once.
            self._fonts.clear()
            self._quiet_view.forget()
            self._colour_view.forget()
            self._string_checks.forget()
            self._font_hints.forget()
            self._annotation_view.forget()
            self._dup_rules_cache = None
            self._pairing_view = None
            self._pairing_said = None
            self._data = b""
            self._password = None
            # An interrupt can come before one was tried: a further call closes it.
            self._sources = [source for source in self._sources if not source.closed]
            self._written_sources = [
                source for source in self._written_sources if not source.closed
            ]

    def _check_open(self) -> None:
        # The backend's own flag: what the engine does with a closed handle
        # is not something to rely on.
        if self._closed:
            raise EngineFailure(FailureKind.OTHER, "closed")


def revision_part_follows(data: bytes) -> bool:
    """Whether part of a revision follows the end of the last whole revision.

    The end is where QPDF reads the file to (_revisions). Part of a revision
    is what _REVISION_PART finds after it, or a startxref that sends the
    engines to another section (_startxref_elsewhere). False when the file
    has no whole revision.
    """
    revisions = _revisions(data)
    ends = [end for end, _ in revisions]
    return _part_follows(data, ends) or _startxref_elsewhere(data, revisions)


def _part_follows(data: bytes, ends: list[int]) -> bool:
    return bool(ends) and _REVISION_PART.search(data, ends[-1]) is not None


def _startxref_elsewhere(data: bytes, revisions: list[tuple[int, int]]) -> bool:
    """Whether the last readable startxref after the last whole revision names another section.

    Both engines read the last startxref whose offset they can read, one in a
    comment too. One glued to its offset is none to them, and one without an
    offset makes PDFium rebuild the file, unless it begins in the last 16
    bytes, where PDFium does not see it (measured, issue #44). Naming the
    section of the last whole revision again, that startxref is harmless;
    naming another, it sends the engines there: to an earlier revision,
    without a word. One that names no section is left to the engines, which
    rebuild the file.
    """
    if not revisions:
        return False
    end, section = revisions[-1]
    heading = _HEADER.search(data, 0, 1024 + len(b"%PDF-9.9"))
    header = heading.start() if heading else 0
    named = _last_section_offset(data, header, end)
    if named is None:
        return False
    theirs = _SECTION.match(data, named, named + _REACH)
    ours = _SECTION.match(data, section, section + _REACH)
    return theirs is not None and theirs.end() != ours.end()


def _last_section_offset(data: bytes, header: int, start: int) -> int | None:
    """Where the last readable startxref from 'start' points inside the file."""
    named = None
    for word in _STARTXREF_WORD.finditer(data, max(start, len(data) - _STARTXREF_WINDOW)):
        found = _STARTXREF.match(data, word.start())
        offset = None if found is None else _readable_offset(data, found.end())
        if offset is not None:
            named = header + offset
    return named if named is not None and named < len(data) else None


def _readable_offset(data: bytes, at: int) -> int | None:
    """The offset QPDF reads after a startxref that ends at `at`, or None."""
    match = _OFFSET.match(data, at)
    if match is None:
        return None
    digits = match.group(1).lstrip(b"0") or b"0"
    return None if len(digits) > _OFFSET_DIGITS else int(digits)


def rewrite_recovered(data: bytes, password: str | None) -> RecoveredBytes:
    """The document QPDF rebuilds from `data`, with recovery on, written anew.

    A FORMAT failure when QPDF cannot rebuild it. /Size is set in the trailer
    before saving, so that QPDF writes the right one: when it could not read
    the damaged file's trailer, it would write one without /Size, and the
    result would be damaged again. Encryption is kept; pikepdf would drop it.
    Object streams are kept as they are and none are generated (issue #13,
    decision 3; without /Size set, QPDF could not open what it generated even
    with recovery on); nothing is linearized. An unencrypted result gets an
    /ID made from its content, not from the time, so that the same input
    gives the same bytes.

    A FORMAT failure also when the rebuilt document is not encrypted and yet
    holds an encryption dictionary: QPDF did not find the trailer that names
    it, and read the encrypted strings and streams as they are.

    QPDF reads the file up to the end of its last whole revision
    (_revision_ends), and what follows is left out. Where part of a revision
    follows, an object, a cross-reference table or a trailer, the last
    revision is unfinished; where QPDF, recovery off, cannot read the last
    revision after another, its startxref leads nowhere. Either is a FORMAT
    failure, since QPDF would read the revision before without a word, or,
    rebuilding the file from its objects, mix the two; it places objects in
    object streams only through a cross-reference stream, which an
    unfinished update lacks. A file without a whole revision is rebuilt from
    its objects.

    The warnings are those QPDF gave while it rebuilt the file, walked its
    pages and wrote it: it reads streams only when it writes them.
    """
    ends = _revision_ends(data)
    last = ends[-1] if ends else None
    if _part_follows(data, ends):
        raise _unfinished()
    if last is not None and _reads_as_written(data[:last], password):
        data = data[:last]
    elif len(ends) > 1:
        raise _unfinished()
    else:
        # No startxref leads QPDF to a whole revision: it has to rebuild the
        # file from its objects, the last of each number counting. A comment
        # longer than its search for startxref keeps it from reading one
        # first, which fails outside its recovery where the offset is too
        # large for it (measured), and from dropping an object that only white
        # space follows to the end ("EOF after endobj"). Comments mean nothing,
        # and QPDF does not write them.
        data += b"%" + b" " * (2 * _STARTXREF_SEARCH)
    sources: list[_Input] = []
    try:
        with _translated():
            pdf = _opened(
                data, password, sources, attempt_recovery=True, inherit_page_attributes=False
            )
            try:
                page_count = len(pdf.pages)
                if _lost_encryption(pdf):
                    raise EngineFailure(
                        FailureKind.FORMAT,
                        "the file is encrypted, and QPDF did not find the trailer that names "
                        "its encryption dictionary",
                    )
                # Any value: QPDF writes the number of objects it writes.
                pdf.trailer["/Size"] = 1
                written = io.BytesIO()
                encrypted = pdf.is_encrypted
                # pikepdf's save() adds a warning about widgets the form does
                # not reach, a form cut off before its /AcroForm; _save is what
                # it calls to write. pikepdf would also write the XMP metadata
                # anew to set the PDF version in it, an empty packet in place
                # of metadata it cannot parse.
                pdf._save(
                    written,
                    encryption=encrypted,
                    deterministic_id=not encrypted,
                    fix_metadata_version=False,
                )
                # Everything QPDF reported since the file was opened.
                reported = tuple(str(message) for message in pdf.get_warnings())
            finally:
                pdf.close()
    finally:
        for source in sources:
            source.close()
    return RecoveredBytes(data=written.getvalue(), page_count=page_count, warnings=reported)


def rewrite_decrypted(data: bytes, password: str | None) -> DecryptedBytes:
    """The encrypted file `data`, as QPDF reads it with recovery off, written
    anew without encryption.

    A PASSWORD failure when a password is needed or wrong, a FORMAT failure
    when QPDF cannot open the file. Object streams are kept as they are and
    none are generated, nothing is linearized, and the XMP metadata is left
    as it is, as rewrite_recovered() writes. The /ID of the result keeps the
    first part of the input's and gets a second made from its content, so
    that the same input gives the same bytes (measured).

    The warnings are those QPDF gave while it read the file and wrote it: it
    decrypts streams only when it writes them.
    """
    sources: list[_Input] = []
    try:
        with _translated():
            pdf = _opened(
                data, password, sources, attempt_recovery=False, inherit_page_attributes=False
            )
            try:
                written = io.BytesIO()
                # As in rewrite_recovered(): _save is what pikepdf's save()
                # calls to write, without its additions.
                pdf._save(
                    written,
                    encryption=False,
                    deterministic_id=True,
                    fix_metadata_version=False,
                )
                reported = tuple(str(message) for message in pdf.get_warnings())
            finally:
                pdf.close()
    finally:
        for source in sources:
            source.close()
    return DecryptedBytes(data=written.getvalue(), warnings=reported)


def _unfinished() -> EngineFailure:
    return EngineFailure(
        FailureKind.FORMAT,
        "its last revision is unfinished, or its startxref leads nowhere: QPDF would read "
        "the revision before without a word or, rebuilding the file from its objects, mix "
        "the two",
    )


def _revision_ends(data: bytes) -> list[int]:
    """Where the offsets after the startxrefs of whole revisions end, in order (_revisions)."""
    return [end for end, _ in _revisions(data)]


def _revisions(data: bytes) -> list[tuple[int, int]]:
    """Each whole revision, in order: where its startxref's offset ends, where its section begins.

    A startxref ends a revision where QPDF reads through it, it lies outside
    the data of a stream (between the dictionary's stream and an endstream
    that follows), and its offset, counted from the header, names a
    cross-reference table or an object after the startxref of the revision
    before: a later revision's section lies nowhere else, and an offset cut
    short, or cut short and followed by other bytes, can name an earlier one.
    The first-page trailer of a linearized file ends no revision
    (_first_page_trailer).
    """
    heading = _HEADER.search(data, 0, 1024 + len(b"%PDF-9.9"))
    header = heading.start() if heading else 0
    first_page = _first_page_trailer(data, header)
    # The stream boundaries around each startxref, read once in file order.
    boundaries = _STREAM_BOUNDARY.finditer(data)
    before = None
    after = next(boundaries, None)
    revisions: list[tuple[int, int]] = []
    previous = None
    for found in _STARTXREF.finditer(data):
        while after is not None and after.start() < found.start():
            before, after = after, next(boundaries, None)
        if found.start() == first_page or (
            before is not None
            and before.group().startswith(b">>")
            and after is not None
            and after.group() == b"endstream"
        ):
            continue
        match = _OFFSET.match(data, found.end())
        if match is None:
            continue
        digits = match.group(1).lstrip(b"0") or b"0"
        if len(digits) > _OFFSET_DIGITS:
            continue
        section = header + int(digits)
        if section >= len(data) or not _SECTION.match(data, section, section + _REACH):
            continue
        if previous is not None and section <= previous:
            continue
        revisions.append((match.end(), section))
        previous = found.start()
    return revisions


def _first_page_trailer(data: bytes, header: int) -> int | None:
    """Where the startxref of a linearized file's first-page trailer begins.

    None where the file is not linearized or has no such trailer. The
    linearization dictionary is the first object, within the first 1024
    bytes (ISO 32000-1, F.2), and the first-page cross-reference section
    follows it (F.3): its startxref is the first, with at most the object of
    a cross-reference stream between. The last startxref of the revision
    names the first-page section, which lies before this one; some files
    have no first-page trailer.
    """
    first = _OBJECT_HEADER.search(data, header, header + 1024)
    if first is None:
        return None
    closing = data.find(b"endobj", first.end(), header + 1024)
    if closing < 0 or b"/Linearized" not in data[first.end() : closing]:
        return None
    found = _STARTXREF.search(data, closing)
    if found is None:
        return None
    between = _OBJECT_HEADER.finditer(data, closing, found.start())
    if next(between, None) is not None and next(between, None) is not None:
        return None
    return found.start()


def _reads_as_written(data: bytes, password: str | None) -> bool:
    """Whether QPDF, recovery off, reads the cross-reference sections of `data`.

    QPDF reads them when it opens a file: from the last startxref through
    each /Prev.
    """
    sources: list[_Input] = []
    try:
        with _translated():
            _opened(
                data, password, sources, attempt_recovery=False, inherit_page_attributes=False
            ).close()
    except EngineFailure as failure:
        if failure.kind is not FailureKind.FORMAT:
            raise
        return False
    finally:
        for source in sources:
            source.close()
    return True


def _opening_obstacle(obj):
    """Keep the original short-circuit order. No action targets or payloads."""
    if "/AA" in obj:
        return "/AA entry"
    if "/JS" in obj:
        return "/JS script indicator"
    if "/JavaScript" in obj:
        return "/JavaScript script indicator"
    if _subtype_is(obj.get("/S"), b"JavaScript"):
        return "/S script indicator"
    return None


def _write_preserving_streams(pdf: pikepdf.Pdf, written: io.BytesIO) -> None:
    pdf._save(
        written,
        deterministic_id=True,
        fix_metadata_version=False,
        compress_streams=False,
        stream_decode_level=pikepdf.StreamDecodeLevel.none,
    )


def _check_form_write(
    pdf: pikepdf.Pdf, *, tags: set[str] | None = None, local_view: bool = False
) -> None:
    """A full rewrite is unsuitable even for a signature outside /Fields.

    Look in direct dictionaries too, including those inside arrays. Each
    indirect object is a root of its own walk, so cycles cost no more.
    """
    if pdf.is_encrypted or _lost_encryption(pdf):
        raise EngineFailure(FailureKind.FORMAT, "the input is encrypted")
    form = pdf.Root.get("/AcroForm")
    if not isinstance(form, pikepdf.Dictionary):
        raise EngineFailure(FailureKind.FORMAT, "no AcroForm dictionary")
    if "/XFA" in form:
        raise EngineFailure(FailureKind.FORMAT, "XFA forms cannot be filled")
    if form.get("/NeedAppearances", False) is not False:
        raise EngineFailure(FailureKind.FORMAT, "the form requests /NeedAppearances")
    _check_signatures(pdf, form, tags=tags, local_view=local_view)


def _check_signatures(pdf, form, *, tags=None, local_view=False):
    """Refuse signatures even outside /Fields, including direct dictionaries."""
    signed = "a full rewrite cannot preserve a signature"
    if "/Perms" in pdf.Root or _integer(form.get("/SigFlags", 0)) != 0:
        raise EngineFailure(FailureKind.FORMAT, signed)
    for root in chain([pdf.trailer], pdf.objects):
        pending = [root]
        while pending:
            obj = pending.pop()
            if isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
                if (
                    "/ByteRange" in obj
                    or _subtype_is(kind := _looked_up(obj, "/Type"), b"Sig")
                    or _subtype_is(kind, b"DocTimeStamp")
                    or _subtype_is(_looked_up(obj, "/FT"), b"Sig")
                ):
                    raise EngineFailure(FailureKind.FORMAT, signed)
                if local_view and (reason := _opening_obstacle(obj)):
                    raise EngineFailure(
                        FailureKind.FORMAT,
                        f"additional action or script with opening view ({reason})",
                    )
                if tags is not None:
                    for key in ("/BaseFont", "/FontName"):
                        name = obj.get(key)
                        if isinstance(name, pikepdf.Name) and re.match(
                            rb"/[A-Z]{6}\+", bytes(name)
                        ):
                            tags.add(bytes(name)[1:7].decode("ascii"))
                obj = obj.values()
            elif not isinstance(obj, pikepdf.Array):
                continue
            pending.extend(
                item
                for item in obj
                if isinstance(item, (pikepdf.Dictionary, pikepdf.Array)) and not item.is_indirect
            )


def _button_entries(field, widgets, change: ButtonChange):
    """Map the page-order plan to /Kids by object identity in this file."""
    yield field, "/V", change.state
    states = change.radio_states
    by_ref = None if states is None else dict(zip(change.widgets, states, strict=True))
    for widget in widgets:
        yield widget, "/AS", change.state if by_ref is None else by_ref[widget.objgen]


class _FormResources:
    """Compare page or appearance graphs across object renumbering.

    The decoded pairs are checked by the form reader. Also cover nested
    resources, stored streams, the /Kids permutation and exact export bytes.
    """

    limit_mib = 8

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.digest = hashlib.sha256()
        self.seen: dict[tuple[int, int], int] = {}
        self.remaining = self.limit_mib * 1024 * 1024
        self.nodes = 65536

    def group(self, field, widgets, change: ButtonChange) -> None:
        positions = {ref: i for i, ref in enumerate(change.widgets)}
        self.add(len(widgets))
        # /Opt is indexed by /Kids even when the pages list them in a
        # different order. Check the original strings before decoding.
        options = None
        for depth in range(33):
            if not isinstance(field, pikepdf.Dictionary):
                raise EngineFailure(FailureKind.FORMAT, "invalid radio field ancestor")
            # Keep declarations where they were, even when moving one
            # would leave the effective value unchanged. Only the terminal
            # /V may change.
            self.add(field.get("/DV"))
            self.add(field.get("/Ff"))
            self.add(field.get("/Opt"))
            if depth:
                self.add(field.get("/V"))
            if options is None:
                options = field.get("/Opt")
            if "/Parent" not in field:
                break
            field = field.Parent
        else:
            raise EngineFailure(FailureKind.FORMAT, "invalid radio field ancestry")
        if options is not None and (
            not isinstance(options, pikepdf.Array)
            or len(options) != len(widgets)
            or not all(isinstance(item, pikepdf.String) for item in options)
        ):
            raise EngineFailure(FailureKind.FORMAT, "invalid radio /Opt")
        self.digest.update(b"W")
        for widget in widgets:
            self.add(positions[widget.objgen])
            self.add(widget.AP)
            self.add(widget.get("/MK"))
            self.add(widget.get("/BS"))

    def _bytes(self, tag: bytes, data: bytes) -> None:
        self.remaining -= len(data)
        if self.remaining < 0:
            raise EngineFailure(
                FailureKind.FORMAT, f"{self.kind} resources exceed {self.limit_mib} MiB"
            )
        self.digest.update(tag + len(data).to_bytes(4))
        self.digest.update(data)

    def _entries(self, obj):
        return obj.items()

    def add(self, obj, depth: int = 0) -> None:
        self.nodes -= 1
        if self.nodes < 0 or depth > 32:
            raise EngineFailure(FailureKind.FORMAT, f"excessive {self.kind} resources")
        if isinstance(obj, pikepdf.Object) and obj.is_indirect:
            # Number shared objects by first occurrence, in sorted key order.
            if obj.objgen in self.seen:
                self.digest.update(b"R" + self.seen[obj.objgen].to_bytes(4))
                return
            self.seen[obj.objgen] = len(self.seen)
            self.digest.update(b"I")
        if isinstance(obj, pikepdf.Stream):
            length = _integer(obj.get("/Length"))
            if length is None or not 0 <= length <= self.remaining or "/F" in obj:
                raise EngineFailure(
                    FailureKind.FORMAT, f"unsupported or excessive {self.kind} stream"
                )
            self._bytes(b"S", obj.read_raw_bytes())
            obj = obj.stream_dict
        if isinstance(obj, pikepdf.Dictionary):
            if len(obj) > self.nodes:
                raise EngineFailure(
                    FailureKind.FORMAT, f"excessive {self.kind} resource dictionary"
                )
            entries = sorted(self._entries(obj))
            self.digest.update(b"D" + len(entries).to_bytes(4))
            for key, value in entries:
                self._bytes(b"K", key.encode("utf-8", "surrogateescape"))
                self.add(value, depth + 1)
        elif isinstance(obj, pikepdf.Array):
            self.digest.update(b"A" + len(obj).to_bytes(4))
            for item in obj:
                self.add(item, depth + 1)
        elif isinstance(obj, pikepdf.Name):
            self._bytes(b"N", bytes(obj))
        elif isinstance(obj, pikepdf.String):
            self._bytes(b"T", bytes(obj))
        elif obj is None or isinstance(obj, (bool, int, Decimal)):
            self._bytes(b"V", str(obj).encode())
        else:
            raise EngineFailure(FailureKind.FORMAT, f"unsupported {self.kind} resource")


def _page_faces(additions: PageAdditions):
    return dict.fromkeys(
        run.font
        for runs in additions.values()
        for run in runs
        if isinstance(run, PageTextRun) and isinstance(run.font, EmbeddedFont)
    )


def _page_graph(additions: PageAdditions) -> _FormResources:
    graph = _FormResources("page")
    # Keep the existing graph budget in addition to the checked font batch.
    graph.remaining += sum(len(face.program) for face in _page_faces(additions))
    for runs in additions.values():
        for run in runs:
            if isinstance(run, ImagePlacement):
                graph.remaining += len(run.image.pixels) + len(run.image.alpha or b"")
    return graph


def _page_fonts(resources, runs: tuple[PageRun, ...], bodies):
    """Allocate local font names without changing either shared dictionary."""
    faces = dict.fromkeys(run.font for run in runs if isinstance(run, PageTextRun))
    if not faces:
        return resources, {}
    resources = pikepdf.Dictionary(resources)
    fonts = resources.get("/Font", pikepdf.Dictionary())
    if not isinstance(fonts, pikepdf.Dictionary):
        raise EngineFailure(FailureKind.FORMAT, "invalid page font resources")
    fonts = pikepdf.Dictionary(fonts)
    resources.Font = fonts
    names = {}
    number = 1
    for face in faces:
        while (key := f"/PdfactsF{number}") in fonts:
            number += 1
        fonts[key] = _text_font(face) if isinstance(face, str) else bodies[face]
        names[face] = key
    return resources, names


def _verify_page_fonts(page, runs, names, verified):
    faces = dict.fromkeys(run.font for run in runs if isinstance(run, PageTextRun))
    if faces.keys() != names.keys() or len(set(names.values())) != len(faces):
        raise EngineFailure(FailureKind.FORMAT, "wrong overlay font count")
    for face, key in names.items():
        body = page.Resources.Font[key]
        if isinstance(face, EmbeddedFont):
            _verify_font_body(body, face, verified)
        elif body != _text_font(face):
            raise EngineFailure(FailureKind.FORMAT, "wrong standard page font")
    return names


def _page_commands(runs, names) -> bytes:
    return b"".join(
        run
        if isinstance(run, bytes)
        else run.operators
        if isinstance(run, ImagePlacement)
        else b"q BT 0 Tc 0 Tw 100 Tz 0 TL 0 Ts 0 Tr "
        + names[run.font].encode("ascii")
        + b" "
        + run.operators
        + b" ET Q\n"
        for run in runs
    )


def _matches_suffix(stream, prefix: bytes, runs, names) -> bool:
    """Consume the saved commands without calling the writer's serializer."""
    if not isinstance(stream, pikepdf.Stream) or set(stream.keys()) != {"/Length"}:
        return False
    data = stream.read_raw_bytes()
    if _integer(stream.Length) != len(data) or not data.startswith(prefix):
        return False
    cursor = len(prefix)
    for run in runs:
        if isinstance(run, bytes):
            parts = (run,)
        elif isinstance(run, ImagePlacement):
            parts = (run.operators,)
        else:
            # Check the retained request as well as the ordered run bytes.
            values = (run.size, *run.colour)
            size, *components = (
                f"{value:.9f}".rstrip("0").rstrip(".").encode() for value in values
            )
            paint = {1: b"g", 3: b"rg", 4: b"k"}[len(components)]
            if not run.operators.startswith(b" ".join((size, b"Tf", *components, paint, b""))):
                return False
            parts = (
                b"q BT 0 Tc 0 Tw 100 Tz 0 TL 0 Ts 0 Tr ",
                names[run.font].encode("ascii"),
                b" ",
                run.operators,
                b" ET Q\n",
            )
        for part in parts:
            if not data.startswith(part, cursor):
                return False
            cursor += len(part)
    return cursor == len(data)


def _overlay_stream(stream, expected: bytes) -> bool:
    return (
        isinstance(stream, pikepdf.Stream)
        and set(stream.keys()) == {"/Length"}
        and _integer(stream.Length) == len(expected)
        and stream.read_raw_bytes() == expected
    )


def _image_resources(resources):
    if resources is None:
        return pikepdf.Dictionary()
    if isinstance(resources, pikepdf.Dictionary):
        objects = resources.get("/XObject", pikepdf.Dictionary())
        if isinstance(objects, pikepdf.Dictionary):
            return objects
    raise EngineFailure(FailureKind.FORMAT, "invalid image resources")


def _image_stream(pdf, image: PageImage, data: bytes, *, mask: bool = False):
    obj = pdf.make_stream(data)
    obj.Type = pikepdf.Name.XObject
    obj.Subtype = pikepdf.Name.Image
    obj.Width = image.width
    obj.Height = image.height
    obj.BitsPerComponent = 8
    obj.ColorSpace = pikepdf.Name.DeviceGray if mask or image.grey else pikepdf.Name.DeviceRGB
    obj.Filter = pikepdf.Name.DCTDecode if image.jpeg else pikepdf.Name.FlateDecode
    return obj


def _install_images(pdf, resources, images: tuple[PageImage, ...]) -> None:
    objects = pikepdf.Dictionary(_image_resources(resources))
    for image in images:
        if image.name in objects:
            raise EngineFailure(FailureKind.FORMAT, "occupied image name")
        obj = _image_stream(pdf, image, image.pixels)
        if image.alpha is not None:
            obj.SMask = _image_stream(pdf, image, image.alpha, mask=True)
        objects[image.name] = obj
    resources.XObject = objects


def _verify_image(obj, image: PageImage, *, mask: bool = False) -> None:
    data = image.alpha if mask else image.pixels
    keys = {
        "/Type",
        "/Subtype",
        "/Width",
        "/Height",
        "/BitsPerComponent",
        "/ColorSpace",
        "/Filter",
        "/Length",
    }
    if not mask and image.alpha is not None:
        keys.add("/SMask")
    if (
        data is None
        or not isinstance(obj, pikepdf.Stream)
        or set(obj.keys()) != keys
        or obj.Type != pikepdf.Name.XObject
        or obj.Subtype != pikepdf.Name.Image
        or obj.Width != image.width
        or obj.Height != image.height
        or obj.BitsPerComponent != 8
        or obj.ColorSpace
        != (pikepdf.Name.DeviceGray if mask or image.grey else pikepdf.Name.DeviceRGB)
        or obj.Filter != (pikepdf.Name.DCTDecode if image.jpeg else pikepdf.Name.FlateDecode)
        or obj.Length != len(data)
        or obj.read_raw_bytes() != data
    ):
        raise EngineFailure(FailureKind.FORMAT, "saved image or soft mask differs from plan")
    if "/SMask" in keys:
        _verify_image(obj.SMask, image, mask=True)


def _record_page(signature: _FormResources, page, placed: bool) -> None:
    signature.add(page.get("/Contents"))
    resources = _resources_of(page)[0]
    if placed:
        if "/Resources" not in page or not isinstance(resources, pikepdf.Dictionary):
            raise EngineFailure(FailureKind.FORMAT, "missing local page resources")
        # A local copy can replace an indirect dictionary. Compare its
        # entries, including the graph of indirect objects below them.
        resources = pikepdf.Dictionary(resources)
    signature.add(resources)


_PATH_ENDS = frozenset("n S s f F f* B B* b b*".split())
_OVERLAY_CONTEXTS = {
    op.encode(): op
    for op in ("q", "Q", "BMC", "BDC", "EMC", "BT", "ET", "BX", "EX", "W", "W*", *_PATH_ENDS)
}


def _overlay_depth(pdf, page, compressed, raw, scratch) -> int:
    """Only top-level saves survive a Do. Treat /Contents as one program."""
    _check_written_contents(raw.dict_at(page.objgen), page, raw)
    owner = _page_content_for_walk(page, compressed, scratch, raw)
    if owner is None:
        raise _CannotCount("unreadable /Contents")
    depth = 0
    # Q cannot close marked content, text objects or compatibility sections.
    scopes: list[str] = []
    closing = {"BMC": "EMC", "BDC": "EMC", "BT": "ET", "BX": "EX"}
    text = False

    # The pending clip belongs to the current path. Q restores the
    # graphics state but the suffix's n would still apply this clip.
    pending_clip = False

    def read(op, operands, count):
        nonlocal depth, text, pending_clip
        if op is None:  # inline data, checked separately below
            return
        if op in ("BMC", "BDC"):
            if (
                count != (1 if op == "BMC" else 2)
                or not isinstance(operands[0], pikepdf.Name)
                or (op == "BDC" and not isinstance(operands[1], (pikepdf.Name, pikepdf.Dictionary)))
                or not _operands_groupable(operands)
            ):
                raise _CannotCount(f"unproved operands for {op}")
            for operand in operands:
                if isinstance(operand, pikepdf.Name) and not _name_bytes(operand):
                    raise _CannotCount(f"invalid name for {op}")
        elif count:
            raise _CannotCount(f"unexpected operands for {op}")
        if op in ("W", "W*"):
            if pending_clip:
                raise _CannotCount("ambiguous repeated clipping instruction")
            pending_clip = True
        elif op in _PATH_ENDS:
            pending_clip = False
        elif op in ("q", "Q"):
            depth += 1 if op == "q" else -1
            if depth < 0:
                raise _CannotCount("Q without a saved graphics state")
        elif op in closing:
            if op == "BT":
                if text:
                    raise _CannotCount("nested BT")
                text = True
            scopes.append(closing[op])
        elif not scopes or scopes.pop() != op:
            raise _CannotCount(f"unmatched {op}")
        elif op == "ET":
            text = False

    spans: list[tuple[int, int, int]] = []
    images = []
    end: list[int] = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        fault = _parse_content(
            owner,
            read,
            _OVERLAY_CONTEXTS,
            strict=True,
            replay_operands=True,
            image=lambda *args: images.append(args),
            inline=spans,
            end_state=end,
            lookups=frozenset({"BDC", "BMC"}),
        )
    if fault:
        raise _CannotCount(fault)
    if caught:
        raise _CannotCount(str(caught[0].message))
    if pending_clip:
        raise _CannotCount("unfinished clipping instruction")
    if scopes:
        raise _CannotCount(f"missing {scopes[-1]} at end of page")
    if end != [0] or len(spans) != len(images):
        raise _CannotCount("unfinished inline image or ID without BI")
    data = owner.read_bytes()
    for (begin, start, length), (header, offset, size) in zip(spans, images, strict=True):
        if (
            header is None
            or len(header) % 2
            or any(item is None for item in header)
            or not all(isinstance(key, pikepdf.Name) and _name_bytes(key) for key in header[::2])
            or offset is None
            or size is None
            or (start, length) != (offset, size)
            or not 0 <= begin < start <= start + length <= len(data)
            or data[begin : begin + 2] != b"BI"
            or data[start + length : start + length + 2] != b"EI"
        ):
            raise _CannotCount("inconsistent inline image header or span")
    if _images_unsure(data, images) or not _read_alike(
        pdf, page.objgen, [(start, length) for _, start, length in spans]
    ):
        raise _CannotCount("ambiguous token or image boundary")
    return depth


def _opening_check(condition, reason=""):
    if not condition:
        detail = "unverified local opening destination"
        raise EngineFailure(FailureKind.FORMAT, f"{detail} ({reason})" if reason else detail)


def _opening_ref(value, obj):
    _opening_check(_destination_ref(value, obj))


def _destination_ref(value, obj):
    return (
        isinstance(value, _RawRef)
        and max(value.n_len, value.g_len) <= 10
        and obj.is_indirect
        and value == obj.objgen
    )


def _destination_array(dest, items, positions, *, opening=False):
    """Page identity, arity and literal coordinates must agree before and after a save."""
    sizes = {b"/Fit": 2, b"/FitV": 3, b"/XYZ": 5}
    if not opening:
        sizes[b"/FitH"] = 3
    check = _opening_check if opening else _nav_check
    check(
        isinstance(items, list)
        and 2 <= len(items) == len(dest) <= 5
        and isinstance(dest[0], pikepdf.Dictionary)
        and dest[0].objgen in positions
        and _name_or_none(dest[0].get("/Type")) == b"Page"
        and isinstance(dest[1], pikepdf.Name)
        and items[1] == bytes(dest[1])
        and (sizes.get(items[1]) == len(items)),
        "unsupported destination array",
    )
    check(_destination_ref(items[0], dest[0]))
    for i in range(2, len(items)):
        # Only literal null means "unchanged". A missing reference can
        # also resolve to None, and must never acquire that meaning.
        value = dest[i]
        if items[i] is None:
            check(value is None)
        else:
            check(
                isinstance(items[i], _RawNumber)
                and items[i].length <= 20
                and _number(value) is not None
                and -1_000_000 <= value <= 1_000_000
                and (i != 4 or value >= 0)
            )


class _FlatGraph(_FormResources):
    """Fingerprint planned and actual page entries, with /P keyed by page index."""

    limit_mib = 64

    def __init__(self, pages, screen):
        super().__init__("flattened page")
        self.screen_pages = {index for index, _, _ in screen}
        self.optional = None
        self.positions = {ref: i for i, ref in enumerate(pages)}
        if len(self.positions) != len(pages):
            raise EngineFailure(FailureKind.FORMAT, "repeated page object")
        self.nodes = 262144
        self.replacements = {}
        self.deferred_outline = False

    def _entries(self, obj):
        # Project the planned structure replacements and single script
        # deletion. Verification always reads the actual dictionaries.
        change = self.replacements.get(obj.objgen)
        if change is None:
            return obj.items()
        key, value = change
        if value is None:
            return ((k, v) for k, v in obj.items() if k != key)
        return ((k, value if k == key else v) for k, v in obj.items())

    def opening(self, root, raw):
        """Validate without following actions. Fingerprint the actual page by index."""
        action = root.get("/OpenAction")
        if action is None:
            # items() includes even null or unresolved entries, unlike keys().
            _opening_check(all(k != "/OpenAction" for k, _ in root.items()))
            return
        if isinstance(action, (pikepdf.Array, pikepdf.Name, pikepdf.String)):
            return  # Existing non-action destinations are outside this exception.
        _opening_check(isinstance(action, pikepdf.Dictionary), "unsupported /OpenAction entry")
        raw.precheck_objstm_containers()
        catalog = raw.dict_at(root.objgen)
        entry = catalog.get(b"/OpenAction")
        if isinstance(entry, tuple):
            _opening_ref(entry, action)
        written = _unwrap_dict(entry, action, raw)
        _opening_check(b"/AA" not in catalog, "catalog /AA entry")
        _opening_check(
            isinstance(written, dict)
            and written.keys() in ({b"/S", b"/D"}, {b"/Type", b"/S", b"/D"})
            and written.keys() == {_pdf_name_key_bytes(k) for k in action.keys()}
            and written.get(b"/Type", b"/Action") == b"/Action"
            and written[b"/S"] == b"/GoTo"
            and _name_or_none(action.get("/S")) == b"GoTo"
            and ("/Type" not in action or _name_or_none(action.Type) == b"Action")
            and isinstance(action.get("/D"), pikepdf.Array),
            "unsupported /OpenAction dictionary",
        )
        dest = action.D
        items = written[b"/D"]
        if isinstance(items, tuple):
            _opening_ref(items, dest)
            items = raw.value_at(items)
        _destination_array(dest, items, self.positions, opening=True)
        self.digest.update(b"Opening")
        self.add(action)

    def receipts(self, pdf, evidence: StaticEvidence | None, markers, generated, tags):
        """Freeze evidence the output alone cannot reconstruct after widget removal."""
        # The feature plan checks each input slot and drawing in page order.
        # Bind each direct stroke's input slot and byte interval or each
        # compatible Form's resource name, even for identical drawings.
        for item, _ in generated:
            if evidence is not None:
                _static_check(isinstance(item, HairlineBinding))
                self._bytes(b"Hairline", str(tuple(item)).encode("ascii"))
                continue
            name = item.key.encode("ascii")
            self.digest.update(b"GeneratedOff" + len(name).to_bytes(4) + name)
        if evidence is None:
            _static_check(not markers)
            return
        # Fixed-size input counts, independent of the resource byte budget.
        # The reader checks the actual navigation and actions separately.
        _static_check(type(evidence.unlinked) is bool)
        self.digest.update(b"StaticLoss" + bytes([evidence.unlinked]))
        for index, count in evidence.encoding_uses:
            self.digest.update(b"Encoding" + index.to_bytes(4) + count.to_bytes(4))
        for click in evidence.visibility:
            self._bytes(b"Click", str(tuple(click)).encode("ascii"))
        if evidence.document_script is not None:
            self._bytes(b"DocumentScript", str(evidence.document_script).encode("ascii"))
        # A retained and a discarded URI may have the same kind. Bind
        # each removal to the precise input edge even if totals agree.
        for binding in evidence.navigation.discarded_link_actions:
            self._bytes(b"DiscardedURI", str(tuple(binding)).encode("ascii"))
        for ref in evidence.unlisted_actions:
            self._bytes(b"UnlistedURI", str(ref).encode("ascii"))
        for reset in evidence.resets:
            self._bytes(b"Reset", str(reset[:4]).encode("ascii"))
            for name, owner in reset.exclusions:
                self._bytes(b"Excluded", name)
                self._bytes(b"Owner", str(owner).encode("ascii"))
        if evidence.screen_only:
            self.digest.update(b"ScreenOnly")
            self.add(self.optional)
            for page, index, ref in evidence.screen_only:
                self._bytes(b"W", str((page, index, ref)).encode("ascii"))
        for count in (
            evidence.alternate_names,
            evidence.discarded_widget_lists,
            evidence.discarded_field_declarations,
            evidence.discarded_widget_dates,
            evidence.discarded_parent_entries,
            evidence.discarded_structure_titles,
        ):
            _static_check(type(count) is int and 0 <= count < 2**32)
            self.digest.update(count.to_bytes(4))
        for entry in evidence.overprint:
            self.digest.update(b"Overprint")
            for value in (entry.page, entry.annotation, *entry.widget, entry.key):
                self._bytes(b"W", str(value).encode("ascii"))
        for entry in markers:
            _static_check(type(entry.space) is bool)
            self.digest.update(b"NormalizedSpace" if entry.space else b"NormalizedMarker")
            for value in (entry.page, entry.annotation, *entry.widget, entry.key):
                self._bytes(b"M", str(value).encode("ascii"))

        # Bind the actual gaps again on reopen. Object numbers may change,
        # but their page positions, parent keys and slots must not.
        for label, count, positions, error in (
            (
                b"IsolatedText",
                evidence.isolated_text_slots,
                tags.isolated if tags else (),
                "changed isolated text slot count",
            ),
            (
                b"UnownedArtifact",
                evidence.unowned_artifacts,
                tags.unowned_artifacts if tags else (),
                "changed unowned artifact count",
            ),
            (
                b"LogicalArtifact",
                evidence.logical_artifacts,
                tags.logical_artifacts if tags else (),
                "changed logical artifact count",
            ),
            (
                b"DetachedLayout",
                evidence.detached_layout_paragraphs,
                tags.layout_paragraphs.values() if tags else (),
                "changed detached layout paragraph count",
            ),
        ):
            _static_check(type(count) is int and count == len(positions), error)
            for position in sorted(positions):
                self.digest.update(label)
                for number in position:
                    self.digest.update(number.to_bytes(4))
        count = evidence.discarded_empty_extensions
        _static_check(type(count) is int and 0 <= count <= MAX_EMPTY_EXTENSIONS)
        self.digest.update(b"EmptyExtensions" + bytes([count]))

        # Retained document entries are independent of what the form lost.
        # Reuse the planned graph so shared resources keep their identities.
        self.add(pdf.trailer.get("/Info"))
        # A page reference in the graph stands for its index. Check its
        # other entries separately, under the same byte and work limits.
        self._remaining_entries(pdf.Root, {"/AcroForm", "/OCProperties"})
        for ref in self.positions:
            self._remaining_entries(pdf.get_object(ref), {"/Annots", "/Contents", "/Resources"})

    def _remaining_entries(self, obj, excluded):
        _static_check(len(obj) <= self.nodes)
        self.digest.update(b"D")
        for key, value in sorted(obj.items()):
            if key not in excluded:
                self._bytes(b"K", _static_key(key))
                self.add(value)
        self.digest.update(b"E")

    def structure(self, catalog):
        if "/StructTreeRoot" in catalog:
            self.digest.update(b"Tagged")
            for key in ("/MarkInfo", "/Lang", "/StructTreeRoot"):
                self.add(catalog.get(key))
            if self.deferred_outline:
                # The planned /K and parent-tree replacements now have
                # stable graph identities. Each /SE must reach that same
                # node on reopening, even among headings on one page.
                self.digest.update(b"TaggedOutline")
                self.add(catalog.Outlines)
        else:
            info = catalog.get("/MarkInfo")
            if isinstance(info, pikepdf.Dictionary) and info.get("/Marked") is True:
                raise EngineFailure(FailureKind.FORMAT, "marked document without a structure tree")

    def add(self, obj, depth: int = 0) -> None:
        if isinstance(obj, pikepdf.Dictionary) and obj.objgen in self.positions:
            self.nodes -= 1
            if self.nodes < 0 or depth > 32:
                raise EngineFailure(FailureKind.FORMAT, "excessive page references")
            self.digest.update(b"P" + self.positions[obj.objgen].to_bytes(4))
            return
        if isinstance(obj, (pikepdf.Stream, pikepdf.Dictionary)) and (
            _looked_up(obj, "/Subtype") == pikepdf.Name.Widget or "/FT" in obj or "/OC" in obj
        ):
            raise EngineFailure(
                FailureKind.FORMAT, "widget, field or optional content in preserved resources"
            )
        super().add(obj, depth)

    def page(self, page, entries) -> None:
        for key in ("/MediaBox", "/CropBox", "/Rotate"):
            self.add(_inherited(page, key))
        for key in ("/UserUnit", "/BleedBox", "/TrimBox", "/ArtBox", "/Group"):
            self.add(page.get(key))
        if "/StructParents" in page:
            self.add(page.StructParents)
        for entry in entries:
            self.add(entry)


def _static_check(ok, detail="unverified static copy declarations"):
    if not ok:
        raise EngineFailure(FailureKind.FORMAT, detail)


def _static_plan(pdf, data, compressed, pages, tags, graph):
    try:
        return _StaticCopy(pdf, data, compressed, pages, tags, graph)
    except (_CannotCount, UnicodeError):
        raise EngineFailure(FailureKind.FORMAT, "unverified static object syntax") from None


def _static_integer(obj, written, key):
    token = written.get(key.encode())
    value = _integer(obj.get(key))
    _static_check(isinstance(token, _RawNumber) and token.length <= 10 and value is not None)
    return value


def _static_numbers(obj, written, key, count):
    tokens = written.get(key.encode())
    values = obj.get(key)
    _static_check(
        isinstance(tokens, list)
        and isinstance(values, pikepdf.Array)
        and len(tokens) == len(values) == count
        and all(isinstance(t, _RawNumber) and t.length <= 10 for t in tokens)
        and all(_integer(v) is not None for v in values)
    )
    return list(values)


def _nav_check(ok, reason=""):
    if not ok:
        detail = "unverified static navigation"
        raise EngineFailure(FailureKind.FORMAT, f"{detail} ({reason})" if reason else detail)


def _nav_ref(obj):
    _nav_check(isinstance(obj, pikepdf.Dictionary) and obj.is_indirect)
    return obj.objgen


def _static_key(key: str) -> bytes:
    raw = _key_bytes(key)
    _static_check(raw is not None, "invalid static dictionary key")
    return b"/" + raw


def _static_keys(obj):
    # Include null and unresolved entries, which keys() alone would hide.
    return {key for key, _ in obj.items()}


def _unit_component(token, value):
    return isinstance(token, _RawNumber) and _number(value) is not None and 0 <= value <= 1


def _web_address(value: bytes) -> bool:
    """Check the stored bytes without resolving or rewriting the target."""
    if len(value) > 4096 or not value.startswith((b"http://", b"https://")):
        return False
    if value.isascii():
        return bool(value.split(b"/", 3)[2]) and all(32 < c < 127 for c in value)

    # Only the host can use UTF-8. Exclude credentials, ports and escapes
    # from that authority and keep every suffix byte printable ASCII.
    match = re.fullmatch(rb"([^/?#]+)(?:[/?#][!-~]*)?", value.split(b"//", 1)[1])
    if not match:
        return False
    try:
        host = match[1].decode("utf-8")
    except UnicodeDecodeError:
        return False
    if not unicodedata.is_normalized("NFC", host):
        return False
    for label in host.split("."):
        if not 1 <= len(label) <= 63 or label.startswith("-") or label.endswith("-"):
            return False
        for char in label:
            if char == "-" or char.isascii() and char.isalnum():
                continue
            if unicodedata.category(char) not in ("Lu", "Ll") or not unicodedata.name(
                char, ""
            ).startswith("LATIN "):
                return False
    return True


def _embedded_string(value):
    return (
        isinstance(value, pikepdf.String)
        and not value.is_indirect
        and 0 < len(bytes(value)) <= 4096
    )


class _EmbeddedBinding(NamedTuple):
    """The four private objects of a single, opaque file in a catalog index."""

    tree: tuple[int, int]
    leaf: tuple[int, int]
    specification: tuple[int, int]
    stream: tuple[int, int]

    @classmethod
    def bind(cls, tree, leaf, spec):
        _nav_check(
            isinstance(spec, pikepdf.Dictionary) and spec.is_indirect, "embedded file index key"
        )
        _nav_check(
            _static_keys(spec) == {"/Type", "/F", "/UF", "/EF"}
            and spec.get("/Type") == pikepdf.Name.Filespec
            and _embedded_string(spec.get("/F"))
            and _embedded_string(spec.get("/UF"))
            and bytes(spec.F) == bytes(spec.UF)
        )
        ef = spec.get("/EF")
        _nav_check(
            isinstance(ef, pikepdf.Dictionary) and not ef.is_indirect and _static_keys(ef) == {"/F"}
        )
        body = ef.get("/F")
        _nav_check(isinstance(body, pikepdf.Stream) and body.is_indirect)
        _nav_check(
            _static_keys(body) - {"/Type"} == {"/Length", "/Filter", "/Subtype", "/DL", "/Params"}
            and body.get("/Type", pikepdf.Name.EmbeddedFile) == pikepdf.Name.EmbeddedFile
        )
        refs = cls(tree.objgen, leaf.objgen, spec.objgen, body.objgen)
        _nav_check(len(set(refs)) == 4)
        return refs

    def verify(self, storage, table, incoming):
        """Check storage only after the active walk has proved exclusive ownership."""
        _nav_check(all(incoming[ref] == 1 for ref in self))
        raw = storage.raw
        stream = storage.pdf.get_object(self.stream)
        slot = table[self.stream]
        _nav_check(slot.type == 1 and slot.offset is not None)
        written, end = _raw_object_after_header(raw.data, slot.offset, *self.stream)
        _nav_check(
            written.get(b"/Type", b"/EmbeddedFile") == b"/EmbeddedFile"
            and written.get(b"/Filter") == b"/FlateDecode"
            and isinstance(written.get(b"/Subtype"), bytes)
            and isinstance(written.get(b"/Params"), dict)
        )
        params = stream.Params
        declared = _static_integer(stream, written, "/DL")
        _nav_check(
            _static_keys(params) == {"/Size", "/CheckSum", "/CreationDate", "/ModDate"}
            and all(
                _embedded_string(params.get(k)) for k in ("/CheckSum", "/CreationDate", "/ModDate")
            )
            and len(bytes(params.CheckSum)) == 16
            and 0 <= declared == _static_integer(params, written[b"/Params"], "/Size")
        )
        # The declared decoded size and checksum are retained metadata only.
        # Locate both delimiters by the *stored* length, never by scanning the payload.
        length = _static_integer(stream, written, "/Length")
        _static_check(
            0 < length <= min(storage.remaining, 8 * 1024 * 1024), "excessive embedded file storage"
        )
        storage.remaining -= length
        self._extent(raw.data, table, slot.offset, end, length, stream)

    @staticmethod
    def _extent(data, table, offset, end, length, stream):
        start = _rawskip(data, end)
        _nav_check(data.startswith((b"stream\n", b"stream\r\n"), start))
        start += 8 if data.startswith(b"stream\r\n", start) else 7
        stop = start + length
        if data.startswith(b"\r\n", stop):
            stop += 2
        elif data.startswith((b"\r", b"\n"), stop):
            stop += 1
        _nav_check(
            stop + 9 < len(data)
            and data.startswith(b"endstream", stop)
            and data[stop + 9] in _RAW_WS
        )
        finish = _rawskip(data, stop + 9)
        _nav_check(
            finish + 6 < len(data)
            and data.startswith(b"endobj", finish)
            and _raw_boundary(data[finish + 6])
            and not any(e.type == 1 and offset < e.offset < finish + 6 for e in table.values())
            and data[start : start + length] == stream.read_raw_bytes()
        )


class _StaticNavigation:
    """Bind the saved navigation to pages and reject unaccounted incoming edges.

    Validate destinations against both the resolved page tree and the written
    slots. The graph digest covers the surviving content across renumbering.
    The active content reader independently checks trigger locations, which
    change when preceding widgets disappear.
    """

    def __init__(self, pdf, graph, saved, tags):
        self.pages = graph.positions
        root = pdf.Root
        self.has_uri_base = "/URI" in _static_keys(root)
        self.catalog = root.objgen
        self.saved = saved
        self.destinations = set()
        self.appearances = []
        self.leaves = {}
        self.embedded = None
        self.pairs_left = 4096
        self.links = set()
        self.items = {}  # Outline item to depth, including closed children.
        self.tags = tags
        self.structured = False
        self.owners = set()
        self.actions = {}
        self.expected = Counter()
        self.detached = set()
        self.bindings = []
        # Scheme-less link addresses the copy discards: bindings whose click
        # action is removed with the link annotation kept. Input side only.
        self.discarded = []
        self.opening_ref = None
        if "/OpenAction" in root:
            self._action(root, ActionPlace.DOCUMENT)
            self.opening_ref = root.OpenAction.objgen
        _nav_check("/Dests" not in root)
        self.script = None
        self.script_index = None
        if "/Names" in root:
            self._indexes(root.Names)
            if self.script is not None:
                graph.replacements[self.script_index] = ("/JavaScript", None)
        if "/Outlines" in root:
            outlines = root.Outlines
            top = _nav_ref(outlines)
            self.expected[top] += 1
            _nav_check(
                _static_keys(outlines) <= {"/Type", "/Count", "/First", "/Last"}
                and outlines.get("/Type") == pikepdf.Name.Outlines
            )
            self._children(outlines, 0, False)
            if not saved:
                self._obsolete(pdf, top)
        if self.embedded is None:
            self.digest(graph, root)
        remaining = 131072
        for ref, index in self.pages.items():
            annots = pdf.get_object(ref).get("/Annots")
            if annots is None:
                continue
            _nav_check(isinstance(annots, pikepdf.Array) and len(annots) <= min(remaining, 4096))
            remaining -= len(annots)
            for slot, obj in enumerate(annots):
                _nav_check(isinstance(obj, pikepdf.Dictionary))
                if not saved and obj.get("/Subtype") == pikepdf.Name.Widget:
                    continue
                link = _nav_ref(obj)
                _static_check(
                    obj.get("/Subtype") == pikepdf.Name.Link, "other annotations in static copy"
                )
                _nav_check(
                    link not in self.links
                    and ("/P" not in obj or _nav_ref(obj.P) == ref)
                    and obj.get("/Type", pikepdf.Name.Annot) == pikepdf.Name.Annot
                    and _static_keys(obj)
                    <= {
                        "/Type",
                        "/Subtype",
                        "/Rect",
                        "/P",
                        "/StructParent",
                        "/F",
                        "/A",
                        "/Dest",
                        "/Border",
                        "/C",
                        "/H",
                        "/BS",
                        "/Contents",
                        "/QuadPoints",
                    }
                )
                self.links.add(link)
                tagged = "/StructParent" in obj
                _nav_check(not tagged or tags is not None)
                self.expected[link] = 1 + int(tagged)
                # A Link without either entry remains an inert annotation.
                if _static_keys(obj) & {"/A", "/Dest"}:
                    self._target(obj, ActionPlace.ANNOTATION, index, slot)
        for binding in self.discarded:
            graph.replacements[binding.owner] = ("/A", None)
        if tags is not None and "/IDTree" in tags.tree:
            self._structure_ids(pdf)
        self.evidence = StaticNavigation(
            tuple(self.bindings),
            frozenset(self.detached),
            len(self.links),
            len(self.items) - len(self.detached),
            (self.embedded.specification, self.embedded.stream) if self.embedded else None,
            tuple(self.discarded),
        )

    def digest(self, graph, root):
        graph.digest.update(b"Navigation")
        for key in ("/Names", "/Outlines", "/PageMode", "/PageLayout", "/ViewerPreferences"):
            if key == "/Outlines" and self.structured:
                # Following the structure before planning would visit
                # widget objects that will be replaced by marked content.
                graph.deferred_outline = True
            else:
                graph.add(root.get(key))

    def _pairs(self, leaf, kind):
        """One private leaf per namespace. Charge every pair to the same budget."""
        ref = _nav_ref(leaf)
        _nav_check(ref not in self.expected and _static_keys(leaf) == {"/Names"})
        self.expected[ref] = 1
        self.leaves[ref] = kind
        pairs = leaf.get("/Names")
        _nav_check(
            isinstance(pairs, pikepdf.Array)
            and not pairs.is_indirect
            and 0 < len(pairs) <= 2 * self.pairs_left
            and len(pairs) % 2 == 0
        )
        self.pairs_left -= len(pairs) // 2
        last = b""
        for i in range(0, len(pairs), 2):
            key = pairs[i]
            _nav_check(isinstance(key, pikepdf.String) and not key.is_indirect)
            value = bytes(key)
            _nav_check(last < value and len(value) <= 4096)
            last = value
            yield value, pairs[i + 1]

    def _indexes(self, tree):
        self.expected[_nav_ref(tree)] = 1
        kinds = _static_keys(tree)
        # Report only fixed categories. A declared key, even a null entry,
        # does not establish a valid leaf or the presence of a payload.
        _nav_check(kinds, "empty catalog name dictionary")
        if "/EmbeddedFiles" in kinds:
            _nav_check(
                kinds <= {"/EmbeddedFiles", "/Dests"}
                and isinstance(tree.get("/EmbeddedFiles"), pikepdf.Dictionary),
                "embedded file index key",
            )
        elif kinds & {"/IDS", "/URLS"}:
            _nav_check(False, "web capture index key")
        elif "/JavaScript" in kinds:
            _nav_check(
                not self.saved and kinds == {"/AP", "/JavaScript"},
                "unsupported script index combination",
            )
            self.script_index = tree.objgen
        else:
            _nav_check(kinds <= {"/Dests", "/AP"}, "unsupported catalog name collection")
        for kind in sorted(kinds):
            for key, target in self._pairs(tree.get(kind), kind):
                if kind == "/Dests":
                    self.destinations.add(key)
                elif kind == "/EmbeddedFiles":
                    _nav_check(self.embedded is None)
                    self.embedded = _EmbeddedBinding.bind(tree, tree.EmbeddedFiles, target)
                    for ref in (self.embedded.specification, self.embedded.stream):
                        _nav_check(ref not in self.expected)
                        self.expected[ref] = 1
                elif kind == "/JavaScript":
                    _nav_check(self.script is None)
                    self.script = (tree.JavaScript.objgen, _nav_ref(target))
                else:
                    _nav_check(
                        isinstance(target, pikepdf.Stream)
                        and target.is_indirect
                        and target.objgen not in self.expected
                    )
                    self.expected[target.objgen] = 1
                    self.appearances.append(target.objgen)

    def _structure_ids(self, pdf):
        """Bind the leaf to precisely the identified elements in reading order."""
        live = self.tags.elements - self.tags.detached.keys()
        identified = {ref for ref in live if "/ID" in pdf.get_object(ref)}
        bookmarks = Counter()
        for ref in self.items:
            element = pdf.get_object(ref).get("/SE")
            if element is not None:
                bookmarks[element.objgen] += 1
        for key, element in self._pairs(self.tags.tree.IDTree, "/IDTree"):
            ref = _nav_ref(element)
            _nav_check(ref in identified and ref not in self.expected)
            identified.remove(ref)
            label = element.get("/ID")
            _nav_check(
                isinstance(label, pikepdf.String) and not label.is_indirect and bytes(label) == key
            )
            # One parent /K and one index slot. Each verified child adds
            # either a /P backlink or a parent-tree slot. Substituting an
            # MCR for an OBJR preserves that count.
            kids = element.get("/K")
            count = len(kids) if isinstance(kids, pikepdf.Array) else int(kids is not None)
            self.expected[ref] = 2 + count + bookmarks[ref]
        _nav_check(not identified)

    def _obsolete(self, pdf, top):
        # Find complete older lists at live parents before walking any of
        # them. A component cannot acquire an owner from another stale list.
        live = frozenset(self.items)
        groups = {}
        for obj in pdf.objects:
            if not isinstance(obj, pikepdf.Dictionary) or obj.objgen in live:
                continue
            parent = _looked_up(obj, "/Parent")
            if isinstance(parent, pikepdf.Dictionary) and (
                parent.objgen == top or parent.objgen in live
            ):
                groups.setdefault(parent.objgen, []).append(obj)
        for parent, candidates in groups.items():
            if parent == top and all(
                not _static_keys(obj) & {"/Prev", "/Next"} for obj in candidates
            ):
                # Previously supported separate old top-level subtrees.
                for item in candidates:
                    self._item(item, top, 1, True)
                continue
            heads = [obj for obj in candidates if "/Prev" not in _static_keys(obj)]
            depth = self.items.get(parent, 0)
            if heads:
                _nav_check(len(heads) == 1 and "/First" in pdf.get_object(parent))
                self._siblings(heads[0], parent, depth, True)
            else:
                # The live walk proved reciprocal links. Each old run
                # starts after a live item and must end immediately before
                # that item's current successor. Never join old runs.
                for item in candidates:
                    left = item.get("/Prev")
                    prev = _nav_ref(left)
                    if prev in live:
                        _nav_check(_nav_ref(left.get("/Parent")) == parent)
                        stop = _nav_ref(left.get("/Next"))
                        _nav_check(stop in live)
                        self._siblings(item, parent, depth, True, prev=prev, stop=stop)
            _nav_check(all(obj.objgen in self.items for obj in candidates))

    def _children(self, parent, depth, detached):
        keys = _static_keys(parent)
        count = _integer(parent.get("/Count")) if "/Count" in keys else 0
        _nav_check(count is not None and depth <= 24)
        if "/First" not in keys:
            _nav_check("/Last" not in keys and count == 0)
            return 0
        first = parent.get("/First")
        last = _nav_ref(parent.get("/Last"))
        self.expected[_nav_ref(first)] += 1
        self.expected[last] += 1
        end, visible = self._siblings(first, parent.objgen, depth, detached)
        _nav_check(end == last and abs(count) == visible and (depth or count >= 0))
        return visible if count > 0 else 0

    def _siblings(self, item, parent, depth, detached, *, prev=None, stop=None):
        visible = 0
        while True:
            ref = _nav_ref(item)
            if prev is None:
                _nav_check("/Prev" not in _static_keys(item))
            else:
                _nav_check(_nav_ref(item.get("/Prev")) == prev)
                self.expected[prev] += 1
            visible += self._item(item, parent, depth + 1, detached)
            if "/Next" not in _static_keys(item):
                _nav_check(stop is None)
                return ref, visible
            prev, item = ref, item.get("/Next")
            following = _nav_ref(item)
            self.expected[following] += 1
            if following == stop:
                return ref, visible

    def _item(self, item, parent, depth, detached):
        ref = _nav_ref(item)
        _nav_check(
            ref not in self.items
            and len(self.items) < 4096
            and _nav_ref(item.get("/Parent")) == parent
            and isinstance(item.get("/Title"), pikepdf.String)
            and _static_keys(item)
            <= {
                "/Parent",
                "/Title",
                "/A",
                "/Dest",
                "/First",
                "/Last",
                "/Count",
                "/Prev",
                "/Next",
                "/C",
                "/F",
                "/SE",
            }
        )
        if "/SE" in item:
            element = _nav_ref(item.SE)
            dest = item.get("/Dest")
            _nav_check(
                not detached
                and self.tags is not None
                and element in self.tags.elements
                and element not in self.tags.detached
                and isinstance(dest, pikepdf.Array)
                and len(dest) >= 2
                and _nav_ref(item.SE.get("/Pg")) == _nav_ref(dest[0])
            )
            self.structured = True
        self.items[ref] = depth
        self.expected.setdefault(ref, 0)
        self.expected[parent] += 1
        self._target(item, ActionPlace.OUTLINE_ITEM, detached=detached)
        return 1 + self._children(item, depth, detached)

    def _target(self, obj, place, page=None, slot=None, detached=False):
        _nav_check(("/A" in obj) != ("/Dest" in obj))
        if "/A" in obj:
            self._action(obj, place, page, slot, detached)
        else:
            _nav_check(not detached)

    def _action(self, obj, place, page=None, slot=None, detached=False):
        action = obj.get("/OpenAction" if place == ActionPlace.DOCUMENT else "/A")
        ref = _nav_ref(action)
        _nav_check(
            ref not in self.actions
            and action.get("/Type", pikepdf.Name.Action) == pikepdf.Name.Action
        )
        kind = _name_or_none(action.get("/S"))
        keys = _static_keys(action)
        discard = False
        if kind == b"GoTo":
            _nav_check(keys <= {"/Type", "/S", "/D"} and "/D" in action)
        else:
            _nav_check(
                place == ActionPlace.ANNOTATION
                and kind == b"URI"
                and keys <= {"/Type", "/S", "/URI", "/IsMap"}
                and action.get("/IsMap", False) is False
                and isinstance(action.get("/URI"), pikepdf.String)
                and not action.URI.is_indirect
            )
            address = bytes(action.URI)
            if not _web_address(address):
                location = "copy" if self.saved else "input"
                _nav_check(
                    not self.saved
                    and not self.has_uri_base
                    and keys == {"/S", "/URI"}
                    and 0 < len(address) <= 4096
                    and b":" not in address,
                    f"link address at {location} page {page}, annotation {slot}",
                )
                discard = True
        if place != ActionPlace.DOCUMENT:
            self.owners.add(obj.objgen)
        self.actions[ref] = kind
        self.expected[ref] = 1
        if detached:
            self.detached.add(ref)
        else:
            bindings = self.discarded if discard else self.bindings
            bindings.append(NavigationAction(place, obj.objgen, page, slot, ref, kind))

    def _destination(self, dest, written, *, named=True):
        if named and isinstance(dest, pikepdf.String):
            _nav_check(
                written is _RAW_OTHER and not dest.is_indirect and bytes(dest) in self.destinations
            )
            return
        _nav_check(isinstance(dest, pikepdf.Array))
        _destination_array(dest, written, self.pages)

    def dictionary(self, written, obj, entries):
        ref = obj.objgen
        if b"/EmbeddedFiles" in written or b"/EF" in written:
            _nav_check(self.embedded is not None)
            if b"/EmbeddedFiles" in written:
                _nav_check(
                    ref == self.embedded.tree
                    and _strict_ref_pair(written[b"/EmbeddedFiles"]) == self.embedded.leaf
                )
            if b"/EF" in written:
                _nav_check(
                    ref == self.embedded.specification
                    and written.get(b"/Type") == b"/Filespec"
                    and isinstance(written[b"/EF"], dict)
                    and _strict_ref_pair(written[b"/EF"].get(b"/F")) == self.embedded.stream
                )
        if self.embedded is not None:
            if ref == self.catalog:
                _nav_check(_strict_ref_pair(written.get(b"/Names")) == self.embedded.tree)
            if entries.get(b"/Type") == pikepdf.Name.Filespec:
                _nav_check(ref == self.embedded.specification)
            if entries.get(b"/Type") == pikepdf.Name.EmbeddedFile:
                _nav_check(ref == self.embedded.stream)
            _nav_check(b"/RF" not in written)
        if b"/IDTree" in written:
            _nav_check(
                self.tags is not None
                and ref == self.tags.tree.objgen
                and self.leaves.get(_strict_ref_pair(written[b"/IDTree"])) == "/IDTree"
            )
        if b"/Names" in written:
            if ref in self.leaves:
                pairs = written[b"/Names"]
                _nav_check(isinstance(pairs, list) and len(pairs) == len(obj.Names))
                for i in range(1, len(pairs), 2):
                    _nav_check(pairs[i - 1] is _RAW_OTHER)
                    if self.leaves[ref] == "/Dests":
                        self._destination(obj.Names[i], pairs[i], named=False)
                    else:
                        _nav_check(_strict_ref_pair(pairs[i]) == obj.Names[i].objgen)
            else:
                _nav_check(ref == self.catalog and self.leaves)
        if ref in self.items:
            if b"/SE" in written:
                _nav_check(_strict_ref_pair(written[b"/SE"]) == _nav_ref(obj.get("/SE")))
            if b"/F" in written:
                _nav_check(_static_integer(obj, written, "/F") in range(4))
            if b"/C" in written:
                colour = written[b"/C"]
                _nav_check(
                    isinstance(colour, list)
                    and len(colour) == 3
                    and isinstance(obj.get("/C"), pikepdf.Array)
                    and len(obj.C) == 3
                    and all(_unit_component(colour[i], obj.C[i]) for i in range(3))
                )
        if b"/Next" in written:
            # The interaction walk must account for every Hide definition,
            # including any with no live predecessor.
            _nav_check(ref in self.items or written.get(b"/S") == b"/Hide")
        if b"/Dest" in written:
            _nav_check(ref in self.items or ref in self.links)
            self._destination(obj.get("/Dest"), written[b"/Dest"])
        if ref not in self.actions:
            return False
        _nav_check(written.get(b"/S") == b"/" + self.actions[ref])
        if self.actions[ref] == b"GoTo" and ref != self.opening_ref:
            self._destination(obj.D, written[b"/D"])
        return True


_STATIC_TEXT_ROLES = tuple(b"/P /Span /Sect /H /H1 /H2 /H3 /H4 /H5 /H6".split())
# Neither PDF 1.7 nor PDF 2.0 structure types may serve as a custom
# layout role. Numbered headings also include levels above six.
_STANDARD_STRUCTURE_TYPES = frozenset(
    b"""/Document /DocumentFragment /Part /Art /Sect /Div /Aside /BlockQuote
    /Caption /TOC /TOCI /Index /NonStruct /Private /Title /P /H /Sub
    /L /LI /Lbl /LBody /Table /TR /TH /TD /THead /TBody /TFoot
    /Span /Quote /Note /FENote /Reference /BibEntry /Code /Link /Annot
    /Em /Strong /Ruby /RB /RT /RP /Warichu /WT /WP /Figure /Formula /Form
    /Artifact""".split()
)
_FORM_KEYS = frozenset({"/Fields", "/DR", "/DA", "/Q", "/SigFlags", "/NeedAppearances"})


def _static_form_keys(form, written):
    """The object walk has already matched items(), including hidden nulls.

    Check the visible keys too. Neither a missing object nor a null may
    turn an unknown declaration into an empty dictionary.
    """
    error = "unsupported static form declarations"
    keys = frozenset(form.keys())
    _static_check(written.keys() == {_static_key(k) for k in keys}, error)
    private = keys - _FORM_KEYS
    _static_check(len(private) <= MAX_EMPTY_EXTENSIONS, error)
    for key in private:
        value = form[key]
        _static_check(
            re.fullmatch(r"/[A-Z]{4}_[a-zA-Z0-9]{1,32}", key)
            and written[key.encode("ascii")] == {}
            and isinstance(value, pikepdf.Dictionary)
            and not value.is_indirect
            and not _static_keys(value),
            error,
        )
    return keys


class _StaticInteractions:
    """Collect removal evidence in the existing raw walk, in either discovery order.

    Owners include explicit empty /AA dictionaries. Bindings count written
    slots. Definitions include unused actions. Only the complete incoming
    counts can establish which definitions are private to the form.
    """

    _keys = frozenset(b"/" + event for event in STATIC_FORM_EVENTS)

    def __init__(self):
        self.owners = set()
        self.bindings = []
        self.definitions = set()
        self.stream_actions = set()
        self.clicks = {}
        self.instructions = {}
        self.visibility = []
        self.reset_lists = {}
        self.resets = []
        self.empty_merged = False

    def primary(self, widget, slot, written):
        ref = _strict_ref_pair(written)
        _static_check(ref == widget.A.objgen)
        self.clicks[widget.objgen] = (*slot, ref)

    def _instruction(self, walk, written, obj):
        error = "unverified widget visibility instruction"
        _static_check(
            not walk.saved
            and isinstance(obj, pikepdf.Dictionary)
            and obj.is_indirect
            and written.keys() <= {b"/Type", b"/S", b"/T", b"/H", b"/Next"}
            and written.get(b"/Type", b"/Action") == b"/Action"
            and written.get(b"/T") is _RAW_OTHER
            and isinstance(obj.get("/T"), pikepdf.String)
            and not obj.T.is_indirect,
            error,
        )
        # The target is opaque. It contributes no field or widget edge.
        size = len(bytes(obj.T))
        _static_check(0 < size <= min(4096, walk.storage.remaining), error)
        walk.storage.remaining -= size
        hide = True
        if b"/H" in written:
            hide = obj.get("/H")
            _static_check(written[b"/H"] is _RAW_OTHER and type(hide) is bool, error)
        following = _strict_ref_pair(written[b"/Next"]) if b"/Next" in written else None
        self.instructions[obj.objgen] = (hide, following)

    def _reset(self, walk, written, obj):
        error = "unverified reset exclusion list"
        tokens = written.get(b"/Fields")
        names = obj.get("/Fields")
        _static_check(
            not walk.saved
            and isinstance(obj, pikepdf.Dictionary)
            and obj.is_indirect
            and written.keys() <= {b"/S", b"/Type", b"/Fields", b"/Flags"}
            and written.get(b"/Type", b"/Action") == b"/Action"
            and _static_integer(obj, written, "/Flags") == 1
            and isinstance(tokens, list)
            and isinstance(names, pikepdf.Array)
            and not names.is_indirect
            and 0 < len(tokens) == len(names) <= len(walk.ownership.terminals),
            error,
        )
        exclusions = []
        for token, name in zip(tokens, names, strict=True):
            _static_check(
                token is _RAW_OTHER and isinstance(name, pikepdf.String) and not name.is_indirect,
                error,
            )
            data = bytes(name)
            _static_check(0 < len(data) <= min(4096, walk.storage.remaining), error)
            walk.storage.remaining -= len(data)
            exclusions.append(data)
        _static_check(len(set(exclusions)) == len(exclusions), error)
        self.reset_lists[obj.objgen] = exclusions

    def _clicks(self, walk):
        incoming = walk.incoming
        if self.reset_lists or walk.nav.script is not None:
            _static_check(not self.instructions, "mixed primary widget interactions")
        targets = walk.ownership.reset_names(walk.storage) if self.reset_lists else {}
        _static_check(not self.empty_merged or targets, "unsupported static field events")

        # Consume each definition exactly once, in trigger order rather
        # than storage order. Even an unlisted referrer counts as sharing.
        error = "unowned, shared or cyclic widget visibility instruction"
        for owner, (page, index, ref) in self.clicks.items():
            if ref in self.reset_lists:
                names = self.reset_lists.pop(ref)
                _static_check(
                    incoming[ref] == 1
                    and owner in walk.ownership.terminals
                    and owner not in self.owners
                    and all(name in targets for name in names),
                    "unowned reset or unresolved field name",
                )
                exclusions = tuple((name, targets[name]) for name in names)
                self.resets.append(WidgetReset(page, index, owner, ref, exclusions))
                continue
            steps = []
            while ref is not None:
                _static_check(
                    ref in self.instructions
                    and incoming[ref] == 1
                    and len(steps) < MAX_VISIBILITY_STEPS,
                    error,
                )
                hide, following = self.instructions.pop(ref)
                steps.append((ref, hide))
                ref = following
            self.visibility.append(WidgetVisibility(page, index, owner, tuple(steps)))
        _static_check(not self.instructions, error)
        self.visibility.sort()
        _static_check(not self.reset_lists, "unowned reset action")
        self.resets.sort()

    def events(self, obj, aa, page, index, *, separate_widget, merged_blank):
        # A separate widget may explicitly have no bindings while its
        # terminal field has events. Do not copy the parent's events down.
        ref = obj.objgen
        _static_check(
            isinstance(aa, dict)
            and (
                aa.keys() <= self._keys
                or (
                    merged_blank
                    and _integer(obj.get("/F")) == 4
                    and aa.keys() <= self._keys | {b"/Fo"}
                )
            )
            and isinstance(obj.AA, pikepdf.Dictionary)
            and not obj.AA.is_indirect
            and (aa or separate_widget and "/AA" in obj.Parent or merged_blank),
            "unsupported static field events",
        )
        if not aa and merged_blank:
            self.empty_merged = True
        self.owners.add(ref)
        for name, value in aa.items():
            self.bindings.append(
                RemovedTrigger(page, index, ref, name[1:], _strict_ref_pair(value))
            )

    def dictionary(self, walk, written, obj, entries):
        if written.get(b"/S") == b"/ResetForm":
            self._reset(walk, written, obj)
            return
        if written.get(b"/S") == b"/Hide":
            self._instruction(walk, written, obj)
            return
        if (
            b"/JS" in written
            or _subtype_is(entries.get(b"/Type"), b"Action")
            or _name_or_none(entries.get(b"/S")) in _ACTION_KINDS
            or isinstance(entries.get(b"/S"), pikepdf.String)
        ):
            _static_check(
                not walk.saved
                and isinstance(obj, pikepdf.Dictionary)
                and obj.is_indirect
                and written.keys() <= {b"/S", b"/JS", b"/Type"}
                and written.get(b"/Type", b"/Action") == b"/Action"
                and written.get(b"/S") == b"/JavaScript"
                and b"/JS" in written,
                "unsupported static action definition",
            )
            ref = obj.objgen
            self._payload(walk, ref, written[b"/JS"], obj.get("/JS"))
            self.definitions.add(ref)

    def _payload(self, walk, ref, token, value):
        """Check storage only. Never interpret, execute or return the script."""
        error = "unsupported static action definition"
        if isinstance(value, pikepdf.String):
            _static_check(token is _RAW_OTHER and not value.is_indirect, error)
            return
        _static_check(
            isinstance(value, pikepdf.Stream)
            and value.is_indirect
            and _strict_ref_pair(token) == value.objgen,
            error,
        )
        # The complete graph walk must find exactly one reference to
        # this stream. The definition must in turn have one live trigger.
        walk.ownership.exclusive(value)
        self.stream_actions.add(ref)
        written = walk.storage.raw.dict_at(value.objgen)
        _static_check(
            written.keys() <= {b"/Length", b"/Filter"}
            and (
                b"/Filter" not in written
                or written[b"/Filter"] in (b"/FlateDecode", [b"/FlateDecode"])
            ),
            error,
        )
        limit = min(8 * 1024 * 1024, walk.storage.remaining)
        _static_check(0 < _static_integer(value, written, "/Length") <= limit, error)
        _check_decode_refs(value, walk.storage.raw)
        data, _, _ = _stream_under_bound(value, limit, _Filters(), complete=True)
        _static_check(data, error)
        walk.storage.remaining -= len(data)

    def verify(self, walk):
        self._clicks(walk)
        incoming = walk.incoming
        uses = Counter(row.action for row in self.bindings)
        if walk.nav.script is not None:
            _, action = walk.nav.script
            _static_check(
                action in self.definitions
                and action not in self.stream_actions
                and action not in uses
                and incoming[action] == 1,
                "unverified document script",
            )
            uses[action] = 1
        _static_check(
            uses.keys() <= self.definitions
            and all(uses[r] == 1 for r in self.stream_actions)
            and all(uses[row.action] == 1 for row in self.bindings if row.event == b"Fo")
            and all(incoming[r] == uses[r] for r in self.definitions)
            and len({(row.action, row.event) for row in self.bindings})
            == len(uses) - int(walk.nav.script is not None),
            "shared or unverified static action",
        )


_FIELD_ACTION = "unsupported form field or action (field /A entry)"


class _StaticOwnership:
    """Match the live field tree to page slots before checking the full reference counts.

    Keep unused page lists separate. Their members cannot supply a missing
    field, annotation slot or parent link. Only the complete active object
    walk can establish that a candidate list has no owner of its own.
    """

    def __init__(self, pdf, tags):
        self.pdf = pdf
        self.linked = set(tags.widgets) if tags is not None else set()
        self.form_elements = (
            {elem.objgen for elem, _, _ in tags.widgets.values()} if self.linked else set()
        )
        self.widgets = {}
        self.terminals = set()
        self.blanks = set()
        self.empty_siblings = set()
        self.space_owners = set()
        self.dates = 0
        self.off_paths = {}
        self.fields = {}
        self.labels = 0
        self.containers = set()
        self.widget_lists = set()
        self.detached_lists = {}
        self.unused_fields = {}
        self.expected = {}
        self.visited = set()

    def page(self, index, page):
        members = []
        for widget in page.widgets:
            ref = widget.widget
            members.append(ref)
            self.widgets[ref] = (index, widget.index, page.page)
            self.terminals.add(widget.owner)
            if widget.artwork is None:
                self.blanks.add(ref)
            self._unused_state(widget)
        if members and len(members) == page.annotations:
            self.widget_lists.add(tuple(members))

    def _unused_state(self, widget):
        if widget.generated is not None:
            # Only the single unused On key. The button walk must match
            # every written and resolved map, including the other views.
            on = widget.checkbox_on
            _static_check(on and 1 <= len(on) <= 85)
            self.off_paths[widget.widget] = (b"/AP", _STATIC_STATES, _StaticStateKey(on))
            return
        # The placement reader has already selected /Off and required two
        # named normal states. Only the unused key may have escaped spaces
        # or opaque bytes. Never use a display string to match those bytes.
        obj = self.pdf.get_object(widget.widget)
        if obj.get("/AS") != pikepdf.Name.Off or widget.stream is None:
            return
        ap = obj.get("/AP")
        if not isinstance(ap, pikepdf.Dictionary) or ap.is_indirect:
            return
        normal = ap.get("/N")
        if not isinstance(normal, pikepdf.Dictionary) or normal.is_indirect or len(normal) != 2:
            return
        error = "unverified static button state name"
        for key, value in normal.items():
            name = _key_bytes(key)
            _static_check(name is not None, error)
            if not name.isascii():
                _static_check(
                    1 <= len(name) <= 85
                    and _static_keys(ap) <= {"/N", "/D", "/R"}
                    and isinstance(normal.get("/Off"), pikepdf.Stream)
                    and normal.Off.objgen == widget.stream,
                    error,
                )
                for _, states in ap.items():
                    _static_check(
                        isinstance(states, pikepdf.Dictionary)
                        and not states.is_indirect
                        and len(states) == 2
                        and {_key_bytes(k) for k, _ in states.items()} == {b"Off", name}
                        and all(isinstance(v, pikepdf.Stream) for _, v in states.items())
                        and len({v.objgen for _, v in states.items()}) == 2,
                        error,
                    )
                name = _StaticStateKey(name)
            elif not (b" " in name and 1 <= len(name) <= 85 and isinstance(value, pikepdf.Stream)):
                continue
            self.off_paths[widget.widget] = (b"/AP", _STATIC_STATES, name)

    def register(self, node, parent):
        """One forward edge, one backlink per child, one page slot per widget."""
        ref = node.objgen
        _static_check(ref not in self.expected, "repeated static field or widget")
        # Classify /A by the live owner before visiting definitions in storage
        # order. A widget cannot use the structure element's attribute slot.
        if "/A" in node:
            if ref not in self.widgets:
                raise EngineFailure(FailureKind.FORMAT, _FIELD_ACTION)
            action = node.A
            if not (
                isinstance(action, pikepdf.Dictionary)
                and action.is_indirect
                and (
                    action.get("/S") == pikepdf.Name.Hide
                    or action.get("/S") == pikepdf.Name.ResetForm
                    and "/Fields" in action
                )
            ):
                page, index, _ = self.widgets[ref]
                raise EngineFailure(
                    FailureKind.FORMAT,
                    "unsupported static widget action "
                    f"(/A entry at input page {page}, annotation {index})",
                )
        kids = _looked_up(node, "/Kids")
        _static_check(kids is None or isinstance(kids, pikepdf.Array))
        if kids is not None:
            self.exclusive(kids)
        self.expected[ref] = (
            1
            + (len(kids) if kids is not None else 0)
            + int(ref in self.widgets)
            + int(ref in self.linked)
        )
        ft, flags, length, aligned = (
            self.fields[parent]
            if parent is not None
            else (None, 0, None, "/Q" in self.pdf.Root.AcroForm)
        )
        if ft is not None and "/FT" in node:
            _static_check(node.FT == ft, "conflicting static field types")
        self.fields[ref] = (
            node.get("/FT", ft),
            node.get("/Ff", flags),
            node.get("/MaxLen", length),
            # A widget's local alignment cannot establish its own default.
            aligned or (ref not in self.widgets and "/Q" in node),
        )

    def reset_names(self, storage):
        """Use only the already verified live tree. Strings are not object edges."""
        names = {}
        error = "ambiguous reset field identity"
        for ref in self.terminals:
            node = self.pdf.get_object(ref)
            parts = []
            size = 0
            while True:
                storage.charge()
                part = node.get("/T")
                _static_check(isinstance(part, pikepdf.String) and not part.is_indirect, error)
                data = bytes(part)
                size += len(data) + bool(parts)
                _static_check(
                    data and b"." not in data and size <= min(4096, storage.remaining), error
                )
                parts.append(data)
                if "/Parent" not in node:
                    break
                node = node.Parent
            storage.remaining -= size
            name = b".".join(reversed(parts))
            _static_check(name not in names, error)
            names[name] = ref
        return names

    def text_placements(self, owner, members):
        """Recognize a candidate only from the actual placements, before the raw walk."""
        absent = members.keys() & self.blanks
        if not absent:
            value = owner.get("/V")
            if (
                owner.get("/FT") == pikepdf.Name.Tx
                and isinstance(value, pikepdf.String)
                and bytes(value) == b" "
                and any(
                    w.stream is not None and "/Subtype" not in self.pdf.get_object(w.stream)
                    for w in members.values()
                )
            ):
                _static_check(
                    not value.is_indirect
                    and not _static_keys(owner) & {"/DV", "/Parent", "/AA"}
                    and _integer(owner.get("/Ff", 0)) == 0
                    and all(w.stream is not None and not w.screen_only for w in members.values()),
                    "ambiguous saved space owner",
                )
                self.space_owners.add(owner.objgen)
            return
        if len(absent) == len(members):
            return
        _static_check(
            len(members) == len(owner.Kids) == 2
            and owner.get("/FT") == pikepdf.Name.Tx
            and "/Parent" not in owner
            and not self.fields[owner.objgen][3]
            and len({self.widgets[ref][0] for ref in members}) == 2
            and all(
                isinstance(child, pikepdf.Dictionary)
                and _integer(child.get("/F")) == 4
                and not any(k in child for k in ("/BS", "/Border", "/Q", "/A", "/AA"))
                for child in owner.Kids
            )
            and all(item.generated is None and not item.screen_only for item in members.values()),
            "mixed present and absent text appearances",
        )
        self.empty_siblings.update(members.keys() - absent)

    def exclusive(self, obj):
        if obj.is_indirect:
            _static_check(obj.objgen not in self.containers, "shared static container")
            self.containers.add(obj.objgen)

    def array(self, written, obj):
        # The raw walk already checked each slot against the resolved
        # reference. Ignore live containers and partial or mixed lists.
        if (
            self.widget_lists
            and obj.is_indirect
            and obj.objgen not in self.containers
            and all(isinstance(part, _RawRef) for part in written)
        ):
            members = tuple(written)
            if members in self.widget_lists:
                _static_check(members not in self.detached_lists, "duplicate static widget list")
                self.detached_lists[members] = obj.objgen

    def unused_field(self, written, obj):
        # The raw walk visits all members as usual. This is a provisional
        # edge only, until every current incoming reference has been counted.
        error = "unaccounted field or action in static copy"
        children = written.get(b"/Kids")
        _static_check(
            isinstance(obj, pikepdf.Dictionary)
            and obj.is_indirect
            and written.keys() == {b"/FT", b"/Ff", b"/T", b"/TU", b"/DA", b"/Kids"}
            and written[b"/FT"] == b"/Tx"
            and isinstance(children, list)
            and len(children) == 1
            and isinstance(children[0], _RawRef)
            and all(
                isinstance(obj.get(k), pikepdf.String)
                and not obj[k].is_indirect
                and 0 < len(bytes(obj[k])) <= 1024
                for k in ("/T", "/TU", "/DA")
            ),
            error,
        )
        target = _strict_ref_pair(children[0])
        _static_check(
            target in self.blanks
            and target in self.linked
            and target in self.terminals
            and target not in self.unused_fields,
            error,
        )
        # The live field walk separately proves root membership, the page
        # slot and literal flags. Never inherit from this edge.
        widget = self.pdf.get_object(target)
        _static_check(
            _static_keys(widget)
            <= {
                "/Type",
                "/Subtype",
                "/F",
                "/P",
                "/Rect",
                "/MK",
                "/StructParent",
                "/FT",
                "/T",
                "/TU",
                "/Ff",
                "/DA",
            }
            and widget.get("/FT") == pikepdf.Name.Tx
            and _integer(widget.get("/F")) == 4
            and _integer(widget.get("/Ff")) == _static_integer(obj, written, "/Ff")
            and isinstance(widget.get("/DA"), pikepdf.String)
            and not widget.DA.is_indirect
            and bytes(widget.DA) == bytes(obj.DA)
            and (
                "/MK" not in widget
                or isinstance(widget.MK, pikepdf.Dictionary)
                and not widget.MK.is_indirect
                and not _static_keys(widget.MK)
            ),
            error,
        )
        self.unused_fields[target] = obj.objgen

    def verify(self, incoming):
        detached = {w for members in self.detached_lists for w in members}
        _static_check(
            detached.isdisjoint(self.unused_fields)
            and all(not incoming[r] for r in self.unused_fields.values()),
            "unverified unused field ownership",
        )
        detached.update(self.unused_fields)
        _static_check(
            all(not incoming[r] for r in self.detached_lists.values())
            and self.visited == self.expected.keys()
            and all(incoming[r] == count + int(r in detached) for r, count in self.expected.items())
            and all(incoming[r] == 1 for r in self.containers),
            "unverified static field ownership",
        )


class _StaticStorage:
    """Reconstruct revisions and present only current definitions to the form walk.

    Historical values, active values and xref rows consume the same work
    budget. Containers, action payloads and page artwork share a byte limit.
    """

    def __init__(self, pdf, data, compressed, tags, page_refs, table):
        self.pdf = pdf
        self.raw = _RawObjects(pdf, data, compressed, table=table)
        self.tags = tags
        self.roles = None
        # A spaced colourant is provisional until a checked resource consumes
        # its unique incoming edge. Never cache it as an ordinary raw array.
        self.spaced_inks = {}
        self.page_refs = page_refs
        self.work = 131072
        self.members = set()
        self.remaining = 32 * 1024 * 1024
        self.packed = (
            bool(compressed)
            or any(entry.type == 2 for entry in table.values())
            or pdf.trailer.get("/Type") == pikepdf.Name.XRef
        )
        self.infrastructure = set()
        self.extensions = {}
        _static_check(len(table) <= 4096, "more than 4096 xref entries in static copy")

    def charge(self, count=1, *, depth=0):
        self.work -= count
        _static_check(self.work >= 0 and depth <= 32, "excessive static object graph")

    def walk(self, table, off_paths, visit, incoming):
        strike = self.tags.strike if self.tags is not None else None
        for ref, slot in self._definitions(table):
            # A structure-only note requires strict spelling throughout the
            # active graph. Never grant a role or unused state exception here.
            role = self.role(ref) if strike is None else None
            if role and self.tags is not None and self.tags.layout_roles:
                if role == "map":
                    role = "layout-map"
                elif ref in self.tags.layout_ancestors:
                    role = "layout-element"
            path = off_paths.get(ref, ()) if strike is None else ()
            obj = self.pdf.get_object(ref)
            if (
                strike is None
                and not role
                and not path
                and isinstance(obj, pikepdf.Array)
                and len(obj) == 4
                and obj[0] == pikepdf.Name.Separation
                and isinstance(obj[1], pikepdf.Name)
                and b" " in bytes(obj[1])
                and obj[2] == pikepdf.Name.DeviceCMYK
            ):
                role = "separation"
            if slot is None:
                value = self.raw.value_at(ref, role=role, off_path=path)
            else:
                value = self.raw.packed_member(ref, slot, role=role, off_path=path)
            if role == "separation":
                self.spaced_inks[ref] = value
            if strike is not None:
                strike._visit(self.tags, value, obj)
            visit(value, obj)
            if self.tags is not None and self.tags.closed:
                self.tags.closed.written(ref, value, obj)
        if self.packed:
            # The active xref dictionary *is* the trailer. Its references
            # were counted in the indirect-object walk above.
            self._check_extensions(incoming)
        else:
            _static_check(all(e.type in (0, 1) for e in table.values()))
            self._trailer(incoming)

    def _check_extensions(self, incoming):
        """Check all container edges, including components outside the catalog."""
        counts = Counter(self.extensions.values())
        _static_check(
            all(incoming[r] == counts[r] for r in self.infrastructure),
            "shared static object or cross-reference stream",
        )
        # Peel sources with no incoming edge. Each reference was charged by
        # the active walk and can be removed once, even on converging paths.
        ready = [ref for ref in self.extensions if not counts[ref]]
        while ready:
            parent = self.extensions.pop(ready.pop())
            counts[parent] -= 1
            if not counts[parent] and parent in self.extensions:
                ready.append(parent)
        _static_check(not self.extensions, "invalid static object stream extension")

    def _definitions(self, table):
        if self.packed:
            yield from self._packed(table)
        for ref, entry in table.items():
            if entry.type == 1:
                yield ref, None

    def role(self, ref):
        if ref == self.roles:
            return "map"
        if self.tags is not None and self.tags.closed and ref in self.tags.closed.titles:
            return "closed-title"
        if self.tags is not None and ref in self.tags.elements:
            return "element"
        return None

    def _packed(self, table):
        """Reconstruct the table from oldest to newest before using any slot.

        Each revision must name its predecessor. The first can have a
        second, forward section covering precisely its lower range.
        """
        _static_check(all(g == 0 and e.type in (1, 2) for (_, g), e in table.items()))
        offsets = {e.offset: r for r, e in table.items() if e.type == 1}
        packed = {n for (n, _), e in table.items() if e.type == 2}
        _static_check(packed == self.raw.compressed and len(offsets) + len(packed) == len(table))
        revisions = _revisions(self.raw.data)
        _static_check(
            1 <= len(revisions) <= 16 and self.raw.data.startswith(b"%PDF-"),
            "unverified static revision chain",
        )
        size = _integer(self.pdf.trailer.get("/Size"))
        _static_check(size in range(1, 4097) and self.pdf.trailer.get("/Type") == pikepdf.Name.XRef)
        history = static_xref.History(size)
        self.split_streams = ()
        for index, (end, offset) in enumerate(revisions):
            limit, prev, rows = self._revision(
                offsets, offset, end, initial=index == 0, latest=index + 1 == len(revisions)
            )
            history.add(limit, prev, rows, offset=offset, end=end, retire=self._retire)
        _static_check(len(history.active) == size and all(0 < n < size for n, _ in table))
        self._match_rows(table, history.active)
        for n, (start, end) in history.containers.items():
            ref = (n, 0)
            _static_check(
                ref in table and table[ref].type == 1 and start <= table[ref].offset < end
            )
            yield from self._members(ref, table, history)
        _static_check(not history.slots and self.members == packed)

    def _retire(self, number, offset):
        obj, _ = _raw_object_after_header(
            self.raw.data, offset, number, 0, role=self._old_role(number)
        )
        self._superseded(number, obj)

    def _revision(self, offsets, offset, end, *, initial, latest):
        """Only a forward link within the first save can supply missing rows."""
        primary = offsets.get(offset)
        limit, prev, rows, identity = self._section(primary, latest=latest)
        if not initial or prev is None:
            return limit, prev, rows

        _static_check(offset < prev < end)
        secondary = offsets.get(prev)
        lower, link, prefix, other = self._section(secondary, latest=False, supplemental=True)
        _static_check(link is None and lower == min(rows) and len(prefix) == lower)
        other_root, _, other_pair = other
        if other_root is not None:
            _static_check(identity == other)
        else:
            # Compare both IDs to this primary, even when a later save
            # has changed the second ID. Each stream must index itself.
            root, info, pair = identity
            _static_check(
                info is not None
                and pair is not None
                and all(pair)
                and pair == other_pair
                and rows.get(primary[0]) == (1, offset, 0)
                and prefix.get(secondary[0]) == (1, prev, 0)
                and all(container in rows for kind, container, _ in rows.values() if kind == 2)
            )
            # A later save must not supply a missing initial object.
            for n, _ in (root, info):
                section = prefix if n < lower else rows
                _static_check(n in section and section[n][0] != 0)
            self.split_streams = (primary[0], secondary[0])
        rows.update(prefix)
        return limit, link, rows

    @staticmethod
    def _match_rows(table, active):
        """Check effective free, regular and compressed rows against QPDF."""
        for n, (kind, value, slot) in active.items():
            entry = table.get((n, 0))
            if kind == 0:
                _static_check(entry is None)
            else:
                _static_check(entry is not None and kind == entry.type)
                if kind == 1:
                    _static_check(value == entry.offset)
                else:
                    _static_check(
                        value == entry.obj_stream_number and slot == entry.obj_stream_index
                    )

    def _old_role(self, number):
        # No old role map or action can grant a name exception.
        return "old-element" if self.role((number, 0)) == "element" else None

    def _superseded(self, number, obj):
        """Old values have no live edges. Never ignore protection markers."""
        name = obj.get(b"/S") if isinstance(obj, dict) else None
        if isinstance(name, bytes) and (b" " in name or not name.isascii()):
            # Only the current element is authoritative. Its raw /S and
            # mapping are independently checked in _dictionary. An old
            # parent need not survive and must never be followed.
            ref = (number, 0)
            live = self.pdf.get_object(ref)
            page = _strict_ref_pair(obj.get(b"/Pg"))
            parent = _strict_ref_pair(obj.get(b"/P"))
            _static_check(
                obj.keys() <= {b"/Type", b"/S", b"/P", b"/Pg", b"/K", b"/A", b"/C"}
                and obj.get(b"/Type", b"/StructElem") == b"/StructElem"
                and obj.get(b"/K") is not None
                and parent[0] > 0
                and parent[1] == 0
                and parent != ref
                and page in self.page_refs
                and isinstance(live.get("/Pg"), pikepdf.Dictionary)
                and live.Pg.objgen == page
                and isinstance(live.get("/S"), pikepdf.Name)
                and bytes(live.S) == name,
                "unverified historical structure role",
            )
        pending = [obj]
        while pending:
            value = pending.pop()
            self.charge()
            if isinstance(value, dict):
                _static_check(
                    not value.keys() & {b"/ByteRange", b"/Perms", b"/Encrypt", b"/SigFlags"}
                    and all(isinstance(value.get(key, b""), bytes) for key in (b"/FT", b"/Type"))
                    and value.get(b"/FT") != b"/Sig"
                    and value.get(b"/Type") not in (b"/Sig", b"/DocTimeStamp", b"/ObjStm", b"/XRef")
                )
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
            elif isinstance(value, tuple):
                # The live graph checks incoming edges separately.
                _static_check(value[0] not in self.split_streams)

    def _container(self, ref, kind, keys):
        _static_check(ref is not None and ref not in self.infrastructure)
        self.infrastructure.add(ref)
        written = self.raw.dict_at(ref)
        stream = self.pdf.get_object(ref)
        _static_check(
            isinstance(stream, pikepdf.Stream)
            and stream.objgen == ref
            and written.get(b"/Type") == kind
            and written.keys() <= keys | {b"/Type", b"/Length", b"/Filter"}
            and written.keys() == {_pdf_name_key_bytes(k) for k in stream.keys()}
        )
        _check_decode_refs(stream, self.raw)
        _static_check(b"/Filter" not in written or written[b"/Filter"] == b"/FlateDecode")
        length = _static_integer(stream, written, "/Length")
        _static_check(0 < length <= 8 * 1024 * 1024, "excessive static container size")
        body = stream.read_raw_bytes()
        _static_check(len(body) == length)
        bound = min(8 * 1024 * 1024, self.remaining)
        if b"/Filter" in written:
            # Bound the intermediate rows too, before undoing PNG Up.
            decoder = zlib.decompressobj()
            try:
                body = decoder.decompress(body, bound + 1)
            except zlib.error:
                raise EngineFailure(FailureKind.FORMAT, "invalid static container data") from None
            _static_check(
                decoder.eof and not decoder.unused_data,
                "invalid or excessive static container data",
            )
        _static_check(0 < len(body) <= bound, "excessive static container data")
        self.remaining -= len(body)
        return written, stream, body

    def _section(self, ref, *, latest, supplemental=False):
        written, xref, rows = self._container(
            ref,
            b"/XRef",
            {
                b"/Size",
                b"/Root",
                b"/Info",
                b"/ID",
                b"/W",
                b"/Index",
                b"/DecodeParms",
                b"/Prev",
            },
        )
        trailer = self.pdf.trailer
        limit = _static_integer(xref, written, "/Size")
        _static_check(1 <= limit <= 4096)
        identity = self._identity(xref, written, latest, supplemental)
        previous = _static_integer(xref, written, "/Prev") if b"/Prev" in written else None
        ranges = [0, limit]
        if b"/Index" in written:
            index = written[b"/Index"]
            _static_check(
                isinstance(index, list) and 2 <= len(index) <= 2 * limit and len(index) % 2 == 0
            )
            ranges = _static_numbers(xref, written, "/Index", len(index))
        numbers = static_xref.row_numbers(limit, ranges)
        count = len(numbers)
        self.charge(count)
        t, a, b = _static_numbers(xref, written, "/W", 3)
        _static_check(t == 1 and 1 <= a <= 4 and 0 <= b <= 2)
        width = t + a + b
        if b"/DecodeParms" in written:
            params = written[b"/DecodeParms"]
            _static_check(
                b"/Filter" in written
                and isinstance(params, dict)
                and params.keys() == {b"/Columns", b"/Predictor"}
                and _static_integer(xref.DecodeParms, params, "/Predictor") == 12
                and _static_integer(xref.DecodeParms, params, "/Columns") == width
            )
            rows = static_xref.undo_up(rows, count, width)
        if latest:
            _static_check(
                set(trailer.keys()) == set(xref.keys())
                and all(
                    trailer[k] == xref[k] for k in xref.keys() if k not in ("/Root", "/Info", "/ID")
                )
            )
        _static_check(len(rows) == count * width and rows == xref.read_bytes())
        return limit, previous, static_xref.parse_rows(rows, numbers, limit, a, b), identity

    def _identity(self, xref, written, latest, supplemental):
        """A split revision has one identity. Later saves may update metadata
        and the second identifier but must keep the original file identifier.
        """
        trailer = self.pdf.trailer
        if supplemental and written.keys().isdisjoint({b"/Root", b"/Info"}):
            root = None
            _static_check(b"/ID" in written)
        else:
            root = _strict_ref_pair(written.get(b"/Root"))
            _static_check(root == self.pdf.Root.objgen)
            _static_check((b"/Info" in written) == ("/Info" in trailer))
        _static_check((b"/ID" in written) == ("/ID" in trailer))
        info = identifier = None
        if b"/Info" in written:
            info = _strict_ref_pair(written[b"/Info"])
            _static_check(
                isinstance(trailer.get("/Info"), pikepdf.Dictionary)
                and isinstance(xref.get("/Info"), pikepdf.Dictionary)
                and info == xref.Info.objgen
            )
            if info != trailer.Info.objgen:
                # A new /Info object can replace an older metadata dictionary.
                # Its reference is still charged by the normal graph walk.
                _static_check(
                    not latest
                    and all(
                        (key == "/Trapped" and isinstance(value, pikepdf.Name))
                        or (
                            key
                            in {
                                "/Title",
                                "/Author",
                                "/Subject",
                                "/Keywords",
                                "/Creator",
                                "/Producer",
                                "/CreationDate",
                                "/ModDate",
                            }
                            and isinstance(value, pikepdf.String)
                            and not value.is_indirect
                        )
                        for key, value in xref.Info.items()
                    )
                )
        if b"/ID" in written:
            _static_check(
                written[b"/ID"] == [_RAW_OTHER, _RAW_OTHER]
                and all(
                    isinstance(pair, pikepdf.Array)
                    and len(pair) == 2
                    and all(isinstance(v, pikepdf.String) and not v.is_indirect for v in pair)
                    for pair in (xref.ID, trailer.ID)
                )
                and xref.ID[0] == trailer.ID[0]
                and (not latest or xref.ID == trailer.ID)
            )
            identifier = tuple(bytes(v) for v in xref.ID)
        return root, info, identifier

    def _members(self, ref, table, history):
        containers = history.containers
        written, stream, body = self._container(ref, b"/ObjStm", {b"/N", b"/First", b"/Extends"})
        if b"/Extends" in written:
            parent = _strict_ref_pair(written[b"/Extends"])
            _static_check(
                parent[1] == 0
                and parent[0] in containers
                and parent in table
                and table[parent].type == 1
                and (
                    table[parent].offset < table[ref].offset
                    or containers[parent[0]] == containers[ref[0]]
                )
                and isinstance(stream.get("/Extends"), pikepdf.Stream)
                and stream.Extends.objgen == parent,
                "invalid static object stream extension",
            )
            # Match these edges against the independent dictionary walk.
            self.extensions[ref] = parent
        count = _static_integer(stream, written, "/N")
        first = _static_integer(stream, written, "/First")
        _static_check(1 <= count <= 4096 and 0 < first < len(body) and body == stream.read_bytes())
        # No gaps, overlapping values or header tokens extending into a slot.
        parts = body[:first].split(maxsplit=2 * count)
        _static_check(
            len(parts) == 2 * count
            and all(x.isdigit() and len(x) <= 10 for x in parts)
            and body[first - 1] in _RAW_WS
            and b"\x0b" not in body[:first]
        )
        starts = [first + int(x) for x in parts[1::2]] + [len(body)]
        _static_check(starts[0] == first)
        for i, number in enumerate(parts[::2]):
            n = int(number)
            entry = table.get((n, 0))
            _static_check(
                history.slots.pop((ref[0], i), None) == n
                and entry is not None
                and entry.type == 2
                and starts[i] < starts[i + 1] <= len(body),
                "unverified static object stream membership",
            )
            if i + 1 < count:
                # The slice alone must not manufacture a token boundary.
                end = starts[i + 1]
                _static_check(_raw_boundary(body[end - 1]) or _raw_boundary(body[end]))
            slot = body[starts[i] : starts[i + 1]]
            if entry.obj_stream_number != ref[0] or entry.obj_stream_index != i:
                old, end = _rawvalue(slot, 0, 0, role=self._old_role(n))
                _static_check(not isinstance(old, tuple) and not slot[end:].strip(b"\0\t\n\f\r "))
                self._superseded(n, old)
                continue
            _static_check(n not in self.members)
            self.members.add(n)
            yield (n, 0), slot

    def _trailer(self, incoming):
        # A conventional trailer isn't an indirect object. Limit its slots
        # and count any extra paths to a field, container or action.
        trailer = self.pdf.trailer
        _static_check(
            {k for k, _ in trailer.items()} <= {"/Root", "/Info", "/ID", "/Size", "/Prev"}
        )
        for key, value in trailer.items():
            if key == "/ID":
                _static_check(
                    isinstance(value, pikepdf.Array)
                    and not value.is_indirect
                    and len(value) == 2
                    and all(isinstance(v, pikepdf.String) and not v.is_indirect for v in value)
                )
            elif key in ("/Root", "/Info"):
                _static_check(isinstance(value, pikepdf.Dictionary) and value.is_indirect)
                incoming[value.objgen] += 1
            else:
                _static_check(_integer(value) is not None)


def _screen_properties(pdf):
    """One view-only group. Protect individual calls, never the shared artwork."""
    name = pikepdf.Name
    group = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=name.OCG,
            Name=pikepdf.String("Screen only"),
            Usage=pikepdf.Dictionary(
                View=pikepdf.Dictionary(ViewState=name.ON),
                Print=pikepdf.Dictionary(PrintState=name.OFF),
            ),
        )
    )
    settings = pikepdf.Dictionary(
        BaseState=name.ON,
        Order=[group],
        AS=[
            pikepdf.Dictionary(Event=event, Category=[event], OCGs=[group])
            for event in (name.View, name.Print)
        ],
    )
    return pikepdf.Dictionary(OCGs=[group], D=settings)


class _StaticEncodings:
    """Bind discarded defaults to their owners without rebinding a saved resource.

    The storage walk counts every reference. Count the permitted map entries
    separately, then add a font's own edge just once, however often it is used.
    Only distinct tables need this additional proof.
    """

    def __init__(self, pdf, storage, incoming):
        self.pdf = pdf
        self.storage = storage
        self.incoming = incoming
        self.checked = set()
        self.pairs = set()
        self.tables = {}
        self.maps = Counter()
        self.fonts = Counter()
        self.retained = Counter()

    def bindings(self, resources, *, retained=False):
        # The form-wide defaults supply possible incoming edges only. They
        # can never complete a widget's map or select its drawing font.
        if not isinstance(resources, dict):
            return
        for key, counts in ((b"/Encoding", self.maps), (b"/Font", self.fonts)):
            group = resources.get(key)
            if isinstance(group, dict) and len(group) <= 16:
                for ref in group.values():
                    if isinstance(ref, _RawRef):
                        counts[ref] += 1
                        if retained:
                            self.retained[ref] += 1

    def _differences(self, ref):
        detail = "unsupported widget editing resources"
        obj = self.pdf.get_object(ref)
        _static_check(
            isinstance(obj, pikepdf.Dictionary)
            and obj.objgen == ref
            and _static_keys(obj) == {"/Type", "/Differences"}
            and obj.get("/Type") == pikepdf.Name.Encoding,
            detail,
        )
        diff = obj.get("/Differences")
        _static_check(
            isinstance(diff, pikepdf.Array) and not diff.is_indirect and 1 < len(diff) <= 512,
            detail,
        )
        code = None
        for index, part in enumerate(diff):
            if isinstance(part, pikepdf.Name):
                _static_check(code is not None and code <= 255, detail)
                code += 1
            else:
                code = _integer(part)
                _static_check(
                    code is not None
                    and 0 <= code <= 255
                    and (index == 0 or isinstance(diff[index - 1], pikepdf.Name)),
                    detail,
                )
        _static_check(isinstance(diff[-1], pikepdf.Name), detail)
        return diff

    def _font(self, ref):
        detail = "unsupported widget editing resources"
        font = self.pdf.get_object(ref)
        _static_check(
            isinstance(font, pikepdf.Dictionary)
            and font.objgen == ref
            and len(font) <= 5
            and (keys := _static_keys(font))
            <= {"/Type", "/Subtype", "/BaseFont", "/Name", "/Encoding"}
            and font.get("/Type") == pikepdf.Name.Font
            and font.get("/Subtype") == pikepdf.Name.Type1
            and isinstance(font.get("/BaseFont"), pikepdf.Name)
            and ("/Name" not in keys or isinstance(font.get("/Name"), pikepdf.Name)),
            detail,
        )
        return font

    def defaults(self, written):
        """Check editing resources independently of the appearance's own resources."""
        detail = "unsupported widget editing resources"
        _static_check(
            isinstance(written, dict)
            and 0 < len(written) <= 2
            and written.keys() <= {b"/Font", b"/Encoding"}
            and all(isinstance(group, dict) and 0 < len(group) <= 16 for group in written.values()),
            detail,
        )
        self.bindings(written)
        table = written.get(b"/Encoding", {})
        encodings = {_strict_ref_pair(v) for v in table.values()}
        for ref in encodings - self.checked:
            self._differences(ref)
            self.checked.add(ref)
        targets = set()
        for raw in written.get(b"/Font", {}).values():
            font = self._font(_strict_ref_pair(raw))
            encoding = font.get("/Encoding")
            if "/Encoding" not in _static_keys(font) or isinstance(encoding, pikepdf.Name):
                continue
            _static_check(isinstance(encoding, pikepdf.Dictionary) and encoding.is_indirect, detail)
            targets.add(encoding.objgen)
        if targets - encodings:
            # There is no key on a font's dictionary reference. Never pick
            # among alternative bindings or pair one entry with two targets.
            _static_check(len(table) == len(targets) == 1, detail)
            self.pairs.add((next(iter(targets)), next(iter(encodings))))

    def sibling(self, resources, defaults):
        if resources != defaults:
            if (
                not isinstance(defaults, dict)
                or resources.keys() != defaults.keys()
                or resources.get(b"/Font") != defaults.get(b"/Font")
                or not isinstance(group := resources.get(b"/Encoding"), dict)
                or group.keys() != defaults[b"/Encoding"].keys()
            ):
                return False
            for key, raw in group.items():
                other = defaults[b"/Encoding"][key]
                if raw != other:
                    if not isinstance(raw, _RawRef):
                        return False
                    self._compare(raw, other)
        self.bindings(resources, retained=True)
        return True

    def _table(self, ref):
        # After the complete raw walk, including packed definitions. A
        # resolved integer can mask an indirect reference. Check every slot.
        detail = "unverified static encoding table"
        diff = self._differences(ref)
        written = self.storage.raw.dict_at(ref)
        _static_check(
            written.get(b"/Type") == b"/Encoding"
            and isinstance(items := written.get(b"/Differences"), list)
            and len(items) == len(diff),
            detail,
        )
        self.storage.charge(len(items))
        result = []
        next_code = 0
        for token, value in zip(items, diff, strict=True):
            if isinstance(token, bytes):
                _static_check(1 < len(token) <= 128 and bytes(value) == token, detail)
                result.append(token)
                next_code += 1
            else:
                code = _integer(value)
                _static_check(
                    isinstance(token, _RawNumber)
                    and token.length <= 10
                    and code is not None
                    and code >= next_code,
                    detail,
                )
                next_code = code
                result.append(code)
        return tuple(result)

    def _compare(self, left, right):
        for ref in (left, right):
            if ref not in self.tables:
                self.tables[ref] = self._table(ref)
        self.storage.charge(len(self.tables[left]))
        _static_check(self.tables[left] == self.tables[right], "different static encoding tables")

    def check_defaults(self):
        # Wait for the active definitions, including later object streams.
        for pair in self.pairs:
            self._compare(*pair)

    def verify(self, graph):
        if not self.tables:
            return ()
        detail = "unverified static encoding ownership"
        checked = set(self.tables)
        for ref, uses in self.fonts.items():
            obj = self.pdf.get_object(ref)
            if not isinstance(obj, pikepdf.Dictionary):
                continue
            encoding = obj.get("/Encoding")
            if not isinstance(encoding, pikepdf.Dictionary) or encoding.objgen not in self.tables:
                continue
            self._font(ref)
            raw = self.storage.raw.dict_at(ref)
            _static_check(
                raw.get(b"/Type") == b"/Font"
                and raw.get(b"/Subtype") == b"/Type1"
                and raw.get(b"/Encoding") == encoding.objgen
                and self.incoming[ref] == uses,
                detail,
            )
            checked.add(ref)
            self.maps[encoding.objgen] += 1
            if self.retained[ref]:
                self.retained[encoding.objgen] += 1
        for ref in self.tables:
            _static_check(self.incoming[ref] == self.maps[ref] > 0, detail)
        # The graph binds keys, contents and sharing. Also bind actual
        # incoming counts, including edges from outside the retained graph.
        uses = []
        for ref in checked:
            count = self.retained[ref]
            _static_check((ref in graph.seen) == bool(count), detail)
            if count:
                uses.append((graph.seen[ref], count))
        return tuple(sorted(uses))

    def reopen(self, graph, uses):
        refs = {index: ref for ref, index in graph.seen.items()}
        for index, count in uses:
            ref = refs.get(index)
            _static_check(ref is not None and self.incoming[ref] == count, "changed encoding owner")
            if self.storage.raw.dict_at(ref).get(b"/Type") == b"/Encoding":
                self._table(ref)
            else:
                self._font(ref)


def _check_direct_value(original, obj, depth, check, key_bytes):
    """Match one non-reference token and return dictionary entries by written key.

    Callers charge each visit and handle references before this check. They
    visit children in written order. Only the static walk restores non-UTF-8
    keys for comparison with slot-specific raw spellings.
    """
    if depth and isinstance(obj, pikepdf.Object):
        check(not obj.is_indirect)
    if isinstance(original, list):
        check(isinstance(obj, pikepdf.Array) and len(original) == len(obj))
    elif isinstance(original, dict):
        check(isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)))
        entries = {key_bytes(k): v for k, v in obj.items()}
        check(entries.keys() == original.keys())
        return entries
    elif isinstance(original, bytes):
        check(isinstance(obj, pikepdf.Name) and bytes(obj) == original)
    elif isinstance(original, _RawNumber):
        check(original.length <= 32 and _number(obj) is not None)
    elif original is None:
        check(obj is None)
    else:
        check(isinstance(obj, (bool, pikepdf.String)))
    return None


class _StaticCopy:
    """Prove field ownership, discarded bindings and retained navigation together.

    The page plan supplies input positions. The common field traversal
    supplies actual owners, inherited declarations and expected edge counts.
    Check them against the active xref, including unlisted objects.

    Visit direct values once per object. Count every incoming reference, even
    outside the field tree and page resources. An action left over from an older
    edit may have zero incoming references. It must still be a plain definition,
    and even these definitions must be gone on the second read.
    """

    def __init__(self, pdf, data, compressed, pages, tags, graph):
        self.pdf = pdf
        self.saved = pages is None
        self.screen_pages = graph.screen_pages
        self.layer = None
        if self.screen_pages:
            _static_check(
                pdf.pdf_version in {"1.5", "1.6", "1.7", "2.0"}, "screen layer requires PDF 1.5"
            )
            if self.saved:
                graph.optional = pdf.Root.OCProperties
                groups = (
                    graph.optional.get("/OCGs")
                    if isinstance(graph.optional, pikepdf.Dictionary)
                    else None
                )
                _static_check(
                    isinstance(groups, pikepdf.Array)
                    and len(groups) == 1
                    and isinstance(groups[0], pikepdf.Dictionary)
                    and groups[0].is_indirect,
                    "invalid screen layer",
                )
                self.layer = groups[0]
        self.ownership = _StaticOwnership(pdf, tags)
        self.interactions = _StaticInteractions()
        self.incoming = Counter()
        self.tags = tags
        self.form_count = 0
        self.form_keys = None
        self.page_refs = graph.positions
        table = pdf.get_xref_table()
        self.storage = _StaticStorage(pdf, data, compressed, tags, self.page_refs, table)
        self.encodings = _StaticEncodings(pdf, self.storage, self.incoming)
        self._retained(graph)
        if not self.saved:
            form = pdf.Root.AcroForm
            _static_check(
                len(form) <= len(_FORM_KEYS) + MAX_EMPTY_EXTENSIONS
                and isinstance(form.get("/Fields"), pikepdf.Array),
                "unsupported static form declarations",
            )
            self.ownership.exclusive(form)
            self.ownership.exclusive(form.Fields)
            for i, page in enumerate(pages):
                annots = pdf.get_object(page.page).get("/Annots")
                if annots is not None:
                    self.ownership.exclusive(annots)
                self.ownership.page(i, page)
            self.buttons = _flat_tree(
                pdf, pages, local_view=self.nav.opening_ref is not None, static=self.ownership
            )
        self.storage.walk(table, self.ownership.off_paths, self._visit, self.incoming)
        # Only now are all incoming edges known, including references from
        # objects outside the catalog. Keep the live ownership counts intact.
        _static_check(
            self.form_count == int(not self.saved) and (self.form_keys is None) == self.saved,
            "unverified static field ownership",
        )
        self.ownership.verify(self.incoming)
        _nav_check(all(self.incoming[r] == count for r, count in self.nav.expected.items()))
        if self.nav.embedded:
            self.nav.embedded.verify(self.storage, table, self.incoming)
            self.nav.digest(graph, pdf.Root)
        if tags is not None:
            if tags.closed:
                tags.closed.verify(self.incoming)
            _tag_check(
                all(self.incoming[r] == n for r, n in tags.detached.items()),
                "shared detached page mark",
            )
            if tags.layout_paragraphs:
                # Include the route through the structure root. Its only
                # owners are the catalog and its immediate children's backlinks.
                kids = tags.tree.K
                _tag_check(
                    self.incoming[tags.tree.objgen]
                    == 1 + (len(kids) if isinstance(kids, pikepdf.Array) else 1)
                    and all(self.incoming[r] == 1 for r in tags.parent_containers),
                    "shared detached layout parent index",
                )
        self.interactions.verify(self)
        self.encodings.check_defaults()
        if self.screen_pages:
            if self.saved:
                # The group list, order, two usage applications and one
                # private property binding per page are the only owners.
                _static_check(
                    self.incoming[self.layer.objgen] == 4 + len(self.screen_pages),
                    "shared screen layer",
                )
            else:
                graph.optional = _screen_properties(pdf)
                self.layer = graph.optional.OCGs[0]

    def _retained(self, graph):
        self.nav = _StaticNavigation(self.pdf, graph, self.saved, self.tags)
        if self.tags is not None:
            roles = self.tags.tree.get("/RoleMap")
            if roles is not None:
                _static_check(
                    len(roles) <= 4096
                    and all(
                        isinstance(v, pikepdf.Name)
                        and v != pikepdf.Name.Form
                        and (not self.tags.layout_roles or bytes(v) not in self.tags.layout_roles)
                        for v in roles.values()
                    ),
                    "ambiguous static structure roles",
                )
                if roles.is_indirect:
                    self.storage.roles = roles.objgen
                    self.ownership.exclusive(roles)

    def _visit(self, original, obj, depth=0):
        self.storage.charge(depth=depth)
        if isinstance(original, tuple):
            ref = _strict_ref_pair(original)
            self.incoming[ref] += 1
            if isinstance(obj, pikepdf.Object):
                _static_check(obj.is_indirect and obj.objgen == ref)
            else:
                # The engine returns indirect numbers as Python scalars.
                # A packed target may be in a later container. Its own
                # slot visit checks the raw token without a second decode.
                _static_check(
                    _number(obj) is not None
                    and (
                        ref[1] == 0
                        if ref[0] in self.storage.raw.compressed
                        else isinstance(self.storage.raw.value_at(ref), _RawNumber)
                    )
                    and obj == self.pdf.get_object(ref)
                )
            return
        entries = _check_direct_value(original, obj, depth, _static_check, _static_key)
        if isinstance(original, list):
            for part, value in zip(original, obj, strict=True):
                self._visit(part, value, depth + 1)
            if depth == 0:
                self.ownership.array(original, obj)
        elif entries is not None:
            # Use the values from this visit for resolved checks. The written
            # tokens still distinguish references from literal names.
            self._dictionary(original, obj, entries)
            for key, part in original.items():
                self._visit(part, entries[key], depth + 1)

    def _dictionary(self, written, obj, entries):
        ref = obj.objgen
        catalog = ref == self.nav.catalog
        if self.tags is not None:
            if self.tags.closed and (
                ref in self.tags.closed.annotations or ref in self.tags.closed.actions
            ):
                # Exact closed shapes only. The caller still visits all direct
                # children, counts their edges and verifies the raw slots.
                return
            if ref in self.tags.parts:
                self.tags.part_children(written, obj)
            if self.tags.layout_paragraphs:
                self.tags.check_layout_tokens(ref, written)
                if ref == self.tags.tree.objgen:
                    _tag_check(
                        b"/Namespaces" not in written
                        and not (
                            self.tags.layout_roles and written.keys() & {b"/NS", b"/RoleMapNS"}
                        ),
                        "namespaced detached layout",
                    )
            if ref in self.tags.artifacts:
                _tag_check(
                    isinstance(written.get(b"/K"), _RawNumber)
                    and written.get(b"/S") == b"/Artifact"
                    and _strict_ref_pair(written.get(b"/Pg")) == obj.Pg.objgen,
                    "invalid detached artifact owner",
                )
            if ref == self.storage.roles or (
                ref == self.tags.tree.objgen and self.storage.roles is None
            ):
                roles = written if ref == self.storage.roles else written.get(b"/RoleMap")
                if self.tags.layout_paragraphs:
                    _tag_check(
                        (ref == self.tags.tree.objgen and b"/RoleMap" not in written)
                        or isinstance(roles, dict)
                        and not roles.keys() & {b"/P", b"/Span", b"/Sect"},
                        "ambiguous detached layout roles",
                    )
                self.tags.artifact_roles_unmapped = (
                    ref == self.tags.tree.objgen and b"/RoleMap" not in written
                ) or (isinstance(roles, dict) and not roles.keys() & {b"/Part", b"/Artifact"})
                self.tags.artifact_mapping = (
                    isinstance(roles, dict)
                    and roles.get(b"/Artifact") == b"/P"
                    and not roles.keys() & {b"/P", b"/Span", b"/Sect"}
                )
                _tag_check(
                    not self.tags.artifacts or self.tags.artifact_mapping,
                    "invalid detached artifact mapping",
                )
        if ref == self.storage.roles:
            # The map may be packed before or after its elements. Compare
            # every required binding with a direct name in the active table.
            _tag_check(
                all(written.get(k) == v for k, v in self.tags.layout_roles.items()),
                "unverified detached layout mapping",
            )
            # The raw table includes unused keys and distinguishes an
            # indirect target from a literal name. Keep the mapping one hop.
            for key, target in written.items():
                if b" " in key:
                    _static_check(
                        target in _STATIC_TEXT_ROLES and target not in written,
                        "unverified static text role mapping",
                    )
        if self.storage.role(ref) == "element":
            name = written.get(b"/S")
            _static_check(
                isinstance(name, bytes)
                and (name != b"/Form" or self.saved or ref in self.ownership.form_elements)
                and (
                    (name.isascii() and b" " not in name)
                    or self.storage.roles is not None
                    and name.decode("utf-8") in self.tags.tree.RoleMap
                ),
                "unverified static structure role",
            )
            if ref in self.tags.detached and b"/C" in written:
                # The tree walk proved this class resolves to a Layout dictionary.
                layout = self.tags.tree.ClassMap[str(obj.C)]
                self._attributes(layout)
                self.tags.check_single_span(written, obj, layout)
        navigation_action = self.nav.dictionary(written, obj, entries)
        if b"/A" in written and ref not in self.nav.owners and ref not in self.ownership.widgets:
            _static_check(
                self.storage.role(ref) == "element", "unverified static structure attribute"
            )
            self._attributes(obj.get("/A"), element=obj, written=written[b"/A"])
        _static_check(
            not written.keys()
            & {
                b"/XFA",
                b"/CO",
                b"/AF",
                b"/Perms",
                b"/ByteRange",
            }
            and (b"/JavaScript" not in written or ref == self.nav.script_index)
            and (
                b"/StructParents" not in written
                or self.tags is not None
                and ref in self.tags.page_keys
            )
            and (
                not written.keys() & {b"/StructTreeRoot", b"/MarkInfo"}
                or catalog
                and self.tags is not None
            )
            and (
                b"/StructParent" not in written
                or ref in self.ownership.linked
                or self.tags is not None
                and (
                    ref in self.nav.links
                    or self.tags.strike is not None
                    and ref == self.tags.strike.mark.objgen
                )
            )
            and (
                b"/OCProperties" not in written or catalog and self.saved and self.layer is not None
            )
            and (b"/OpenAction" not in written or catalog and self.nav.opening_ref is not None)
            and (b"/Outlines" not in written or catalog and "/Outlines" in obj),
            "unsupported interaction or structure in static copy",
        )
        if _name_or_none(entries.get(b"/Type")) in (b"ObjStm", b"XRef"):
            _static_check(ref in self.storage.infrastructure, "unverified static container")
        if self.screen_pages:
            _static_check(
                b"/OC" not in written
                and (
                    entries.get(b"/Type") not in (pikepdf.Name.OCG, pikepdf.Name.OCMD)
                    or self.saved
                    and ref == self.layer.objgen
                ),
                "unexpected optional content",
            )
        self.form_count += int(b"/AcroForm" in written)
        if b"/Fields" in written and written.get(b"/S") != b"/ResetForm":
            # The catalog has one form with one field array. Inspect its
            # original slot here, including when either object is packed.
            _static_check(
                not self.saved and self.form_keys is None and ref == self.pdf.Root.AcroForm.objgen,
                "unverified static field ownership",
            )
            self.form_keys = _static_form_keys(obj, written)
            self.encodings.bindings(written.get(b"/DR"))
        if b"/Annots" in written:
            _static_check(
                ref in self.page_refs and isinstance(entries.get(b"/Annots"), pikepdf.Array),
                "unaccounted annotation list in static copy",
            )
        if ref in self.ownership.fields:
            self._field(written, obj)
        elif not self.saved and b"/FT" in written:
            self.ownership.unused_field(written, obj)
        else:
            _static_check(
                not written.keys() & {b"/AA", b"/FT"}
                and not _subtype_is(entries.get(b"/Subtype"), b"Widget"),
                "unaccounted field or action in static copy",
            )
        if not navigation_action:
            self.interactions.dictionary(self, written, obj, entries)

    @staticmethod
    def _layout(attr, keys):
        # Only the structure owner gives these entries layout semantics.
        # The object walk and graph digest cover their complete stored values.
        for key in keys:
            if key in {
                "/O",
                "/LineHeight",
                "/BBox",
                "/Placement",
                "/TextAlign",
                "/StartIndent",
                "/SpaceBefore",
                "/SpaceAfter",
                "/TextDecorationType",
            }:
                continue
            value = attr.get(key)
            if key == "/WritingMode":
                if _name_or_none(value) not in (b"LrTb", b"RlTb", b"TbRl"):
                    return False
            elif key in ("/TextIndent", "/EndIndent", "/BaselineShift"):
                if _number(value) is None:
                    return False
            elif key in ("/Width", "/Height", "/TextDecorationThickness"):
                if (size := _number(value)) is None or size < 0:
                    return False
            elif key == "/TextDecorationColor":
                if not (
                    isinstance(value, pikepdf.Array)
                    and len(value) == 3
                    and all((v := _number(c)) is not None and 0 <= v <= 1 for c in value)
                ):
                    return False
            else:
                return False
        return True

    def _data_cell(self, cell):
        # The logical walk has checked child membership and every /P backlink.
        # Neither the structure root nor a remapped role can supply a table role.
        roles = self.tags.tree.get("/RoleMap", {})

        def matches(node, *names):
            return (
                node.objgen in self.tags.elements
                and node.S in names
                and not node.S.is_indirect
                and str(node.S) not in roles
            )

        name = pikepdf.Name
        if not matches(cell, name.TD) or not matches(cell.P, name.TR):
            return False
        parent = cell.P.P
        if matches(parent, name.THead, name.TBody, name.TFoot):
            parent = parent.P
        return matches(parent, name.Table)

    def _table_attribute(self, attr, keys, element, written):
        if keys == {"/O", "/Summary"}:
            return isinstance(attr.get("/Summary"), pikepdf.String)
        if not keys <= {"/O", "/Scope", "/RowSpan", "/ColSpan"}:
            return False
        if not all(0 < (_integer(attr.get(k, 1)) or 0) <= 4096 for k in ("/RowSpan", "/ColSpan")):
            return False
        if "/Scope" in keys:
            return attr.get("/Scope") in (pikepdf.Name.Row, pikepdf.Name.Column, pikepdf.Name.Both)
        # Only a single direct dictionary may omit the header scope. Inspect
        # the tokens too, since an indirect number resolves to a Python int.
        return (
            len(keys) > 1
            and isinstance(written, dict)
            and written.get(b"/O") == b"/Table"
            and all(
                isinstance(token, _RawNumber) and token.length <= 10
                for key, token in written.items()
                if key != b"/O"
            )
            and self._data_cell(element)
        )

    def _attributes(self, attributes, *, element=None, written=None):
        # Structure attributes use /A as well, but have no action semantics.
        if isinstance(attributes, pikepdf.Array):
            _static_check(0 < len(attributes) <= 16 and not attributes.is_indirect)
        else:
            attributes = (attributes,)
        for attr in attributes:
            _static_check(
                isinstance(attr, pikepdf.Dictionary), "unverified static structure attribute"
            )
            keys = _static_keys(attr)
            _static_check(
                attr.get("/O") == pikepdf.Name.Layout
                and self._layout(attr, keys)
                or attr.get("/O") == pikepdf.Name.Table
                and self._table_attribute(attr, keys, element, written),
                "unverified static structure attribute",
            )

    def _field(self, written, obj):
        ref = obj.objgen
        members = self.ownership
        members.visited.add(ref)
        widget = ref in members.widgets
        terminal = ref in members.terminals
        ft, flags, length, aligned = members.fields[ref]
        kind = _name_or_none(ft)
        allowed = {b"/Parent", b"/Ff", b"/FT", b"/V"}
        if widget:
            page, index, page_ref = members.widgets[ref]
            allowed |= _OFF_WIDGET | {b"/Border", b"/AA"}
            if b"/A" in written:
                _static_check("/A" in obj, "unverified primary widget action")
                self.interactions.primary(obj, (page, index), written[b"/A"])
                allowed.add(b"/A")
            if kind == b"Tx" and b"/DR" in written:
                self.encodings.defaults(written[b"/DR"])
                allowed.add(b"/DR")
            if ref in members.linked:
                allowed.add(b"/StructParent")
            if ref in members.empty_siblings:
                _static_check(kind == b"Tx" and not terminal)
                for key in ("/DA", "/TU"):
                    if key in obj:
                        _static_check(
                            isinstance(obj[key], pikepdf.String)
                            and isinstance(obj.Parent.get(key), pikepdf.String)
                            and bytes(obj[key]) == bytes(obj.Parent[key])
                        )
                if b"/M" in written:
                    stamp = obj.get("/M")
                    _static_check(
                        written[b"/M"] is _RAW_OTHER
                        and isinstance(stamp, pikepdf.String)
                        and not stamp.is_indirect
                        and re.fullmatch(rb"D:[0-9]{14}", bytes(stamp)),
                        "invalid empty widget modification date",
                    )
                    allowed.add(b"/M")
                    members.dates += 1
            if kind == b"Btn" and written.get(b"/H") in (b"/N", b"/I", b"/O", b"/P", b"/T"):
                allowed.add(b"/H")
            _static_check(
                written.get(b"/Type", b"/Annot") == b"/Annot"
                and written.get(b"/Subtype") == b"/Widget"
                and (b"/P" not in written or _strict_ref_pair(written[b"/P"]) == page_ref)
            )
        else:
            page = index = None
            allowed.add(b"/Kids")
            if b"/F" in written:
                # A field cannot supply annotation flags to a widget.
                # Accept only redundant print declarations. Every child's
                # literal /F is also checked in its own dictionary.
                _static_check(
                    _integer(obj.get("/F")) == 4
                    and all(
                        child.objgen in members.widgets and _integer(child.get("/F")) == 4
                        for child in obj.Kids
                    ),
                    "unverified static parent print flag",
                )
                allowed.add(b"/F")
        if terminal or not widget:
            allowed |= _OFF_FIELD | {b"/Q", b"/MaxLen"}
            _static_check(isinstance(obj.get("/T"), pikepdf.String), "missing static field name")
        elif kind == b"Tx" and written.keys() & {b"/FT", b"/Ff", b"/Q"}:
            # Only a separate text widget. Both dictionaries go through the
            # literal type and flag checks below, in either discovery order.
            parent = obj.Parent
            _static_check(
                _name_or_none(parent.get("/FT")) == b"Tx"
                and (
                    b"/Ff" not in written or _integer(obj.get("/Ff")) == _integer(parent.get("/Ff"))
                )
                and (
                    b"/Q" not in written
                    or isinstance(written[b"/Q"], _RawNumber)
                    and written[b"/Q"].length <= 10
                    and not aligned
                    and (
                        _integer(obj.get("/Q")) == 0
                        or _integer(obj.get("/Q")) == 1
                        and ref in members.blanks
                        and len(parent.Kids) == 1
                        and b"/BS" not in written
                    )
                ),
                "inconsistent text widget declarations",
            )
            allowed.add(b"/Q")
        if terminal:
            allowed.add(b"/AA")
        if kind in (b"Btn", b"Ch") and terminal:
            allowed.add(b"/Opt")
        if kind == b"Ch" and terminal:
            allowed |= {b"/I", b"/TI"}
        _static_check(
            isinstance(obj, pikepdf.Dictionary)
            and written.keys() <= allowed
            and written.keys() == {_pdf_name_key_bytes(k) for k in obj.keys()}
            and all(
                isinstance(written[k], _RawNumber) and written[k].length <= 10
                for k in (b"/F", b"/Ff", b"/MaxLen")
                if k in written
            )
            and (b"/FT" not in written or isinstance(written[b"/FT"], bytes)),
            "unsupported static field or widget declarations",
        )
        if b"/TU" in written:
            _static_check(
                isinstance(obj.TU, pikepdf.String) and not obj.TU.is_indirect,
                "invalid static alternate name",
            )
            # Group labels count once, even with multiple descendants.
            # Refuse before writing if the loss receipt cannot hold them.
            members.labels += 1
            _static_check(
                members.labels <= len(members.terminals) + len(members.widgets),
                "too many static alternate names",
            )
        flags = _integer(flags)
        mask = {
            None: 7,
            b"Tx": _BLANK_FLAGS | 1 << 24,
            b"Btn": 7 | 1 << 14 | 1 << 15 | 1 << 25,
            b"Ch": 7 | 1 << 17 | 1 << 18 | 1 << 19 | 1 << 21 | 1 << 22 | 1 << 26,
        }.get(kind)
        _static_check(
            mask is not None
            and flags is not None
            and not flags & ~mask
            and (kind is not None or not widget and not terminal),
            "unsupported static field flags",
        )
        if kind == b"Tx" and flags & (1 << 24) and (terminal or widget):
            _static_check(
                not flags & (1 << 12) and 1 <= (_integer(length) or 0) <= 65535,
                "unbounded static comb",
            )
        for key in ("/V", "/DV"):
            if key not in obj:
                continue
            value = obj[key]
            if kind in (b"Tx", b"Ch") and isinstance(value, pikepdf.String):
                if value.is_indirect:
                    # A private reset default belongs only to its terminal.
                    # Its own current value rules out omission and blank markers.
                    # The normal drawing is still checked for every sibling.
                    current = obj.get("/V")
                    _static_check(
                        key == "/DV"
                        and terminal
                        and _strict_ref_pair(written[b"/DV"]) == value.objgen
                        and written.get(b"/V") is _RAW_OTHER
                        and isinstance(current, pikepdf.String)
                        and not current.is_indirect
                        and bytes(current)
                        and bytes(value),
                        "invalid static field value",
                    )
                    members.exclusive(value)
                continue
            _static_check(
                kind == b"Btn"
                and isinstance(value, pikepdf.Name)
                or kind == b"Ch"
                and isinstance(value, pikepdf.Array)
                and not value.is_indirect
                and len(value) <= 4096
                and all(isinstance(item, pikepdf.String) for item in value),
                "invalid static field value",
            )
        if ref in members.blanks:
            _static_check(
                kind == b"Tx" and b"/AP" not in written and b"/AS" not in written,
                "expected blank text without appearance or state",
            )
        if b"/AA" in written:
            _static_check(kind == b"Tx", "unsupported static field events")
            self.interactions.events(
                obj,
                written[b"/AA"],
                page,
                index,
                separate_widget=widget and not terminal,
                merged_blank=widget and terminal and ref in members.blanks and "/A" not in obj,
            )


def _flat_tree(pdf, pages: tuple[FlatPage, ...], *, local_view: bool, static=None):
    """Consume the exact set of page widgets once from the original field tree."""
    form = pdf.Root.AcroForm
    if "/OCProperties" in pdf.Root or "/CO" in form:
        raise EngineFailure(FailureKind.FORMAT, "optional content or calculation order")
    names = pdf.Root.get("/Names", pikepdf.Dictionary())
    actions = "unsupported document actions"
    if "/AA" in pdf.Root:
        raise EngineFailure(FailureKind.FORMAT, f"{actions} (catalog /AA entry)")
    if local_view and "/A" in form:
        raise EngineFailure(FailureKind.FORMAT, f"{actions} (form /A entry)")
    if not isinstance(names, pikepdf.Dictionary):
        raise EngineFailure(FailureKind.FORMAT, actions)
    if "/JavaScript" in names and static is None:
        raise EngineFailure(FailureKind.FORMAT, f"{actions} (script indicator in /Names)")
    by_owner = {}
    for plan in pages:
        for widget in plan.widgets:
            by_owner.setdefault(widget.owner, {})[widget.widget] = widget
    seen = set()
    buttons = []

    def visit(node, parent, depth):
        if (
            depth > 32
            or not isinstance(node, pikepdf.Dictionary)
            or not node.is_indirect
            or node.objgen in seen
        ):
            raise EngineFailure(FailureKind.FORMAT, "unsupported form field or action")
        if "/AA" in node and static is None:
            raise EngineFailure(
                FailureKind.FORMAT, "unsupported form field or action (field /AA entry)"
            )
        if local_view and static is None and "/A" in node:
            raise EngineFailure(FailureKind.FORMAT, _FIELD_ACTION)
        seen.add(node.objgen)
        above = _looked_up(node, "/Parent")
        if above is not None and not isinstance(above, pikepdf.Dictionary):
            raise EngineFailure(FailureKind.FORMAT, "invalid field parent")
        if (above.objgen if above is not None else None) != parent:
            raise EngineFailure(FailureKind.FORMAT, "inconsistent field parent")
        if static is not None:
            static.register(node, parent)
        members = by_owner.pop(node.objgen, None)
        wanted = set(members) if members is not None else None
        kids = _looked_up(node, "/Kids")
        if kids is None:
            if wanted != {node.objgen} or node.get("/Subtype") != pikepdf.Name.Widget:
                raise EngineFailure(FailureKind.FORMAT, "field without its page widget")
            if members[node.objgen].generated is not None:
                buttons.append((node, members, False))
            return
        if not isinstance(kids, pikepdf.Array) or not len(kids) or "/Subtype" in node:
            raise EngineFailure(FailureKind.FORMAT, "unsupported field children")
        if static is not None and members:
            static.text_placements(node, members)
        repeated = False
        for child in kids:
            if wanted is None:
                visit(child, node.objgen, depth + 1)
            elif (
                not isinstance(child, pikepdf.Dictionary)
                or child.objgen not in wanted
                or child.get("/Subtype") != pikepdf.Name.Widget
                or not isinstance(child.get("/Parent"), pikepdf.Dictionary)
                or child.Parent.objgen != node.objgen
                or any(k in child for k in ("/Kids", "/T", "/DV", "/Opt", "/TI", "/I"))
            ):
                raise EngineFailure(FailureKind.FORMAT, "inconsistent field widget ownership")
            else:
                if any(k in child for k in ("/FT", "/Ff", "/V")):
                    kind = _name_or_none(node.get("/FT"))
                    if kind == b"Btn":
                        repeated = True
                    elif (
                        static is None
                        or kind != b"Tx"
                        or ("/V" in child and child.objgen not in static.empty_siblings)
                    ):
                        raise EngineFailure(
                            FailureKind.FORMAT, "inconsistent field widget ownership"
                        )
                    # Static text declarations are matched in the raw field walk.
                if static is not None:
                    static.register(child, node.objgen)
                wanted.remove(child.objgen)
        if wanted:
            raise EngineFailure(FailureKind.FORMAT, "incomplete field /Kids")
        if members:
            different = len({w.checkbox_on for w in members.values()}) > 1
            if repeated or different or any(w.generated is not None for w in members.values()):
                buttons.append((node, members, different))

    if not isinstance(form.get("/Fields"), pikepdf.Array):
        raise EngineFailure(FailureKind.FORMAT, "missing field tree")
    for root in form.Fields:
        visit(root, None, 0)
    if by_owner:
        raise EngineFailure(FailureKind.FORMAT, "widget missing from field tree")
    return buttons


def _tag_check(condition, detail):
    if not condition:
        raise EngineFailure(FailureKind.FORMAT, detail)


def _tag_key(value):
    key = _integer(value)
    _tag_check(key is not None and 0 <= key < 2**31, "invalid structure key or MCID")
    return key


def _strike_check(ok):
    _tag_check(ok, "unverified structure-only strikeout")


def _strike_dict(obj, required, optional=()):
    """Keys including any nulls QPDF's lookup would otherwise skip."""
    _strike_check(isinstance(obj, pikepdf.Dictionary))
    keys = set(obj.keys())
    _strike_check(set(required) <= keys <= set(required).union(optional))
    _strike_check(keys == {key for key, _ in obj.items()})


def _strike_vector(obj, length):
    _strike_check(isinstance(obj, pikepdf.Array) and not obj.is_indirect and len(obj) == length)
    values = _numbers_of(obj)
    _strike_check(values is not None and all(abs(v) <= 1e6 for v in values))
    return values


def _strike_rect(obj):
    rect = _strike_vector(obj, 4)
    _strike_check(min(rect[2] - rect[0], rect[3] - rect[1]) >= 0.001)
    return rect


class _StructureStrike:
    """One closed, unlisted annotation pair. Check again on the saved graph."""

    def __init__(self, tags, key, elem):
        self.owner = elem.objgen
        _strike_dict(elem, {"/S", "/K", "/Pg", "/P"}, {"/Type"})
        _strike_check(
            elem.is_indirect
            and isinstance(elem.Pg, pikepdf.Dictionary)
            and elem.Pg.objgen in tags.page_keys
            and isinstance(elem.P, pikepdf.Dictionary)
            and ("/Pg" not in elem.P or elem.P.Pg.objgen == elem.Pg.objgen)
            and isinstance(elem.K, pikepdf.Array)
            and not elem.K.is_indirect
            and len(elem.K) == 2
        )
        objr, mcid = elem.K
        _strike_dict(objr, {"/Type", "/Obj"})
        _strike_check(
            not objr.is_indirect
            and objr.Type == pikepdf.Name.OBJR
            and tags.owners.get((elem.Pg.objgen, _tag_key(mcid))) == elem.objgen
            and all(
                k != "/Annot" for k, _ in tags.tree.get("/RoleMap", pikepdf.Dictionary()).items()
            )
        )
        # Keep the original row even when plan() builds the extended page array.
        self.row = tags.entries[tags.page_keys[elem.Pg.objgen]]
        _strike_check(self.row.is_indirect)
        self.mark = a = objr.Obj
        strings = {"/CreationDate", "/M", "/NM", "/T", "/Subj", "/Contents"}
        _strike_dict(
            a,
            {
                "/Type",
                "/Subtype",
                "/F",
                "/Rect",
                "/C",
                "/QuadPoints",
                "/AP",
                "/Popup",
                "/StructParent",
            },
            strings,
        )
        _strike_check(
            a.is_indirect
            and a.objgen not in tags.objects
            and a.Type == pikepdf.Name.Annot
            and a.Subtype == pikepdf.Name.StrikeOut
            and _integer(a.F) == 4
            and _tag_key(a.StructParent) == key
            and all(
                isinstance(a[k], pikepdf.String) and not a[k].is_indirect for k in strings if k in a
            )
        )
        self.rect = x0, y0, x1, y1 = _strike_rect(a.Rect)
        left, top, right, top2, left2, bottom, right2, bottom2 = _strike_vector(a.QuadPoints, 8)
        _strike_check(
            (left, top, right, bottom) == (left2, top2, right2, bottom2)
            and x0 <= left < right <= x1
            and y0 <= bottom < top <= y1
            and all(0 <= c <= 1 for c in _strike_vector(a.C, 3))
        )
        pop = a.Popup
        _strike_dict(pop, {"/Type", "/Subtype", "/F", "/Rect", "/Parent", "/Open"})
        _strike_check(
            pop.is_indirect
            and pop.Type == pikepdf.Name.Annot
            and pop.Subtype == pikepdf.Name.Popup
            and _integer(pop.F) == 28
            and pop.Open is False
            and isinstance(pop.Parent, pikepdf.Dictionary)
            and pop.Parent.objgen == a.objgen
        )
        _strike_rect(pop.Rect)
        _strike_dict(a.AP, {"/N"})
        _strike_check(not a.AP.is_indirect and isinstance(a.AP.N, pikepdf.Stream))
        # References in the current xref, including unlisted objects. The
        # element occurs in logical /K, annotation /Nums and one MCID slot.
        # At this point only the structure root and number tree have
        # been visited. No other owner may retain a stale number tree.
        self.incoming = {ref: 1 for ref in tags.seen if ref != tags.tree.objgen}
        self.incoming.update(
            {
                elem.objgen: 3,
                self.row.objgen: 1,
                a.objgen: 2,
                pop.objgen: 1,
                a.AP.N.objgen: 1,
            }
        )
        self.annotation_keys = {ref: info[1] for ref, info in tags.objects.items()}
        self.annotation_keys[a.objgen] = key

    def _visit(self, tags, original, obj, depth=0):
        """One pass over direct values. Count references without following cycles."""
        tags._spend(1)
        _strike_check(depth <= 32)
        if isinstance(original, tuple):
            ref = _strict_ref_pair(original)
            _strike_check(isinstance(obj, pikepdf.Object) and obj.objgen == ref)
            if ref in self.incoming:
                self.incoming[ref] -= 1
            return
        entries = _check_direct_value(original, obj, depth, _strike_check, _pdf_name_key_bytes)
        if isinstance(original, list):
            for part, value in zip(original, obj, strict=True):
                self._visit(tags, part, value, depth + 1)
        elif entries is not None:
            if obj.objgen in tags.page_keys and b"/Annots" in original:
                # Check every page, including pages without widgets. Even a
                # closed popup cannot be retained as a page annotation here.
                annots = entries[b"/Annots"]
                _strike_check(isinstance(annots, pikepdf.Array))
                tags._spend(len(annots))
                pair = (self.mark.objgen, self.mark.Popup.objgen)
                _strike_check(all(item.objgen not in pair for item in annots))
            if obj.objgen == self.owner:
                mcid = original[b"/K"][1]
                _strike_check(isinstance(mcid, _RawNumber) and mcid.length <= 10)
            if obj.objgen in (self.mark.objgen, self.mark.Popup.objgen):
                flags = original[b"/F"]
                _strike_check(isinstance(flags, _RawNumber) and flags.length <= 10)
            # Layout attributes in a logical element are not action dictionaries.
            if b"/A" in original:
                attr = original[b"/A"]
                _strike_check(
                    obj.objgen in tags.seen
                    and b"/S" in original
                    and isinstance(attr, dict)
                    and attr.get(b"/O") == b"/Layout"
                    and attr.keys() <= {b"/O", b"/BBox", b"/Placement", b"/LineHeight"}
                )
            _strike_check(
                not original.keys() & {b"/AA", b"/JS", b"/JavaScript", b"/OpenAction"}
                and not _subtype_is(entries.get(b"/Type"), b"Action")
                and not isinstance(entries.get(b"/S"), pikepdf.String)
                and _name_or_none(entries.get(b"/S")) not in _ACTION_KINDS
            )
            if _subtype_is(entries.get(b"/Subtype"), b"Widget"):
                _strike_check(obj.objgen in self.annotation_keys)
            for key, part in original.items():
                value = entries[key]
                if key in (b"/StructParent", b"/StructParents"):
                    _strike_check(isinstance(part, _RawNumber) and part.length <= 10)
                    owners = self.annotation_keys if key == b"/StructParent" else tags.page_keys
                    _strike_check(_tag_key(value) == owners.get(obj.objgen))
                self._visit(tags, part, value, depth + 1)

    def _trailer(self, tags, obj, depth=0):
        tags._spend(1)
        _strike_check(depth <= 32)
        if isinstance(obj, pikepdf.Object) and obj.is_indirect:
            _strike_check(obj.objgen not in self.incoming)
        elif isinstance(obj, pikepdf.Dictionary):
            for key, value in obj.items():
                _strike_check(key not in ("/A", "/AA", "/JS", "/JavaScript", "/OpenAction", "/S"))
                self._trailer(tags, value, depth + 1)
        elif isinstance(obj, pikepdf.Array):
            for value in obj:
                self._trailer(tags, value, depth + 1)

    def _compatible_objects(self, syntax):
        pdf = syntax.pdf
        table = pdf.get_xref_table()
        _tag_check(len(table) <= 4096, "excessive structure-only annotation graph")
        # Charge each compressed container once. Visit its entries together
        # to stay within the raw reader's one-container cache.
        containers = {e.obj_stream_number for e in table.values() if e.type == 2}
        for number in containers:
            stream = pdf.get_object((number, 0))
            _strike_check(
                isinstance(stream, pikepdf.Stream)
                and _integer(stream.get("/N")) in range(1, 4097)
                and _integer(stream.get("/Length")) in range(1, 8 * 1024 * 1024 + 1)
            )
            data, _, _ = _stream_under_bound(
                stream, min(8 * 1024 * 1024, syntax.remaining), syntax.filters
            )
            _tag_check(data is not None, "unsupported or excessive strikeout object stream")
            syntax.remaining -= len(data)
        syntax.raw.precheck_objstm_containers()
        for ref, entry in sorted(
            table.items(), key=lambda item: item[1].obj_stream_number if item[1].type == 2 else -1
        ):
            if entry.type:
                self._visit(syntax.tags, syntax.raw.value_at(ref), pdf.get_object(ref))

    def verify(self, syntax):
        # Static storage already visited each active definition and charged
        # its containers. Both modes finish with the same independent checks.
        if not syntax.static:
            self._compatible_objects(syntax)
        pdf = syntax.pdf
        # A traditional trailer is outside the indirect-object walk.
        _strike_check(
            set(pdf.trailer.keys())
            <= {
                "/Size",
                "/Root",
                "/Info",
                "/ID",
                "/Prev",
                "/XRefStm",
                "/Type",
                "/W",
                "/Length",
                "/Index",
                "/Filter",
                "/DecodeParms",
            }
        )
        self._trailer(syntax.tags, pdf.trailer)
        _strike_check(not any(self.incoming.values()))
        self._appearance(syntax)

    def _appearance(self, syntax):
        stream = self.mark.AP.N
        _strike_dict(
            stream.stream_dict,
            {"/Type", "/Subtype", "/FormType", "/BBox", "/Matrix", "/Resources", "/Length"},
            {"/Filter"},
        )
        x0, y0, x1, y1 = self.rect
        _strike_check(
            stream.Type == pikepdf.Name.XObject
            and stream.Subtype == pikepdf.Name.Form
            and _integer(stream.FormType) == 1
            and _strike_rect(stream.BBox) == self.rect
            and _strike_vector(stream.Matrix, 6) == (1, 0, 0, 1, -x0, -y0)
            and _integer(stream.Length) is not None
            and 0 < stream.Length <= 8 * 1024 * 1024
            and ("/Filter" not in stream or stream.Filter == pikepdf.Name.FlateDecode)
        )
        res = stream.Resources
        _strike_dict(res, set(), {"/ProcSet"})
        _strike_check(not res.is_indirect)
        if "/ProcSet" in res:
            _strike_check(
                isinstance(res.ProcSet, pikepdf.Array)
                and not res.ProcSet.is_indirect
                and list(res.ProcSet) == [pikepdf.Name.PDF]
            )
        # Preserve a self-contained single line only. It must not depend
        # on any resource that becomes available when the widgets are placed.
        data = syntax.read(stream)
        _strike_check(len(data) <= 1024)
        parts = data.split()
        _strike_check(
            len(parts) == 13
            and [parts[i] for i in (3, 5, 8, 11, 12)] == [b"RG", b"w", b"m", b"l", b"S"]
        )
        nums = [parts[i] for i in (0, 1, 2, 4, 6, 7, 9, 10)]
        _strike_check(
            all(
                len(v) <= 32 and re.fullmatch(rb"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", v)
                for v in nums
            )
        )
        red, green, blue, width, left, y, right, last = map(float, nums)
        _strike_check(
            (red, green, blue) == _numbers_of(self.mark.C)
            and 0 < width <= y1 - y0
            and x0 <= left < right <= x1
            and y0 <= y == last <= y1
        )
        syntax.check(data, res, form=stream)


def _closed_check(ok):
    _tag_check(ok, "unverified closed parent record")


def _closed_dict(obj, keys, *, indirect=True):
    _closed_check(
        isinstance(obj, pikepdf.Dictionary)
        and obj.is_indirect == indirect
        and _static_keys(obj) == set(obj.keys()) == set(keys.split())
    )


def _closed_key(token, value):
    _closed_check(
        isinstance(token, _RawNumber)
        and type(value) is int
        and 0 <= value < 2**31
        and token.unsigned == value
        and token.length == len(str(value))
    )


class _ClosedParents:
    """Prove exclusive subtrees of otherwise unclaimed number-tree values.

    Each member has one required incoming edge at a checked position.
    Matching every written reference and counting all active definitions
    then rules out any other route, including through a dormant object.
    """

    def __init__(self, tags, keys):
        self.keys = keys
        self.members = set()
        self.titles = set()
        self.annotations = set()
        self.actions = set()
        self.containers = tags.parent_containers
        _closed_check(tags.tree.ParentTree.is_indirect and len(keys) <= 64)
        for key in keys:
            elem = tags.entries[key]
            if isinstance(elem, pikepdf.Array):
                self._titles(tags, elem)
            else:
                self._link(tags, elem, key)

    def _own(self, obj):
        _closed_check(
            isinstance(obj, (pikepdf.Dictionary, pikepdf.Array))
            and obj.is_indirect
            and obj.objgen not in self.members
            and obj.objgen not in self.containers
        )
        self.members.add(obj.objgen)

    def _titles(self, tags, row):
        self._own(row)
        _closed_check(0 < len(row) <= 4096)
        tags._spend(len(row))
        start = len(self.titles)
        for item in row:
            if item is None:
                continue
            self._own(item)
            _closed_dict(item, "/S /T")
            # A title is empty. The role spelling supplies no logical claim.
            _closed_check(
                isinstance(item.get("/S"), pikepdf.Name)
                and not item.S.is_indirect
                and not any(c in b"#%/()<>[]{}" for c in bytes(item.S)[1:])
                and bytes(item.S)[1:] not in _ACTION_KINDS
                and bytes(item.S) not in (b"/Form", b"/Annot", b"/Link", b"/Artifact")
                and isinstance(item.get("/T"), pikepdf.String)
                and not item.T.is_indirect
                and not bytes(item.T)
            )
            self.titles.add(item.objgen)
        _closed_check(start < len(self.titles) <= 4096)

    def _link(self, tags, elem, key):
        self._own(elem)
        _closed_dict(elem, "/S /K /Lang")
        _closed_check(elem.S == pikepdf.Name.Link and "/Link" not in tags.tree.get("/RoleMap", {}))
        _closed_dict(elem.K, "/Type /Obj", indirect=False)
        _closed_check(elem.K.Type == pikepdf.Name.OBJR)
        annot = elem.K.Obj
        self._own(annot)
        _closed_dict(
            annot, "/Type /Subtype /StructParent /A /H /Border /BS /QuadPoints /Rect /Contents"
        )
        _closed_dict(annot.BS, "/Type /W /S", indirect=False)
        _closed_check(
            annot.Type == pikepdf.Name.Annot
            and annot.Subtype == pikepdf.Name.Link
            and _tag_key(annot.StructParent) == key
            and annot.H == pikepdf.Name.N
            and annot.BS.Type == pikepdf.Name.Border
            and annot.BS.S == pikepdf.Name.S
            and _integer(annot.BS.W) == 0
            and isinstance(annot.Border, pikepdf.Array)
            and len(annot.Border) == 3
            and all(_integer(v) == 0 for v in annot.Border)
        )
        self.annotations.add(annot.objgen)
        action = annot.A
        self._own(action)
        _closed_dict(action, "/S /IsMap /URI")
        for value in (elem.Lang, annot.Contents, action.URI):
            _closed_check(
                isinstance(value, pikepdf.String)
                and not value.is_indirect
                and len(bytes(value)) <= 4096
            )
        _closed_check(
            action.S == pikepdf.Name.URI
            and action.IsMap is False
            and _web_address(bytes(action.URI))
        )
        self.actions.add(action.objgen)

    def written(self, ref, raw, obj):
        # The paired walk checks all names, direct types, reference positions
        # and array lengths. Additionally check exact index numbers and require
        # direct arrays so a shared carrier cannot supply a second owner.
        if ref in self.containers and not isinstance(obj, pikepdf.Array):
            _closed_check(isinstance(raw, dict))
            if b"/Nums" in raw:
                nums = raw[b"/Nums"]
                _closed_check(isinstance(nums, list) and len(nums) == len(obj.Nums))
                for i in range(0, len(nums), 2):
                    _closed_key(nums[i], obj.Nums[i])
                    _closed_check(
                        isinstance(nums[i + 1], tuple)
                        or (obj.Nums[i] not in self.keys and isinstance(nums[i + 1], list))
                    )
            else:
                _closed_check(isinstance(raw.get(b"/Kids"), list))
            if b"/Limits" in raw:
                bounds = raw[b"/Limits"]
                _closed_check(isinstance(bounds, list) and len(bounds) == 2 and "/Limits" in obj)
                for token, value in zip(bounds, obj.Limits, strict=True):
                    _closed_key(token, value)
        if isinstance(raw, dict):
            for key in (b"/StructParent", b"/StructParents", b"/ParentTreeNextKey"):
                if key in raw:
                    _closed_key(raw[key], obj.get(key.decode()))
        if ref in self.annotations:
            _closed_check(isinstance(raw[b"/BS"], dict))
            _closed_key(raw[b"/BS"][b"/W"], obj.BS.W)
            for key, size in ((b"/Rect", 4), (b"/QuadPoints", 8), (b"/Border", 3)):
                vector = raw[key]
                _closed_check(
                    isinstance(vector, list)
                    and len(vector) == size
                    and all(isinstance(t, _RawNumber) and t.length <= 32 for t in vector)
                )
        elif ref in self.actions:
            _closed_check(raw[b"/IsMap"] is _RAW_OTHER)
        elif ref in self.members and isinstance(obj, pikepdf.Array):
            _closed_check(
                isinstance(raw, list) and all(t is None or isinstance(t, tuple) for t in raw)
            )

    def verify(self, incoming):
        _closed_check(all(incoming[ref] == 1 for ref in self.members | self.containers))


class _FlatTags:
    """Bind the two directions of each structural link before assigning any IDs.

    Each used page slot needs one child in /K. Only a proven isolated
    text slot in a static copy can lack its physical mark.
    A static copy can preserve a detached owner outside the reading
    order after checking its entire subtree separately. Annotation
    keys bind exactly one /OBJR to a page annotation or the separately
    proven structure-only pair in compatible or static mode.
    """

    def __init__(self, pdf, pages, allow_strike, *, static=False, discard=False):
        self.pdf = pdf
        self.static = static
        self.detached = {}
        self.detached_marks = {}
        self.layout_paragraphs = {}
        self.layout_roles = {}
        self.layout_ancestors = set()
        self.layout_spans = set()
        self.layout_attributes = set()
        self.artifacts = set()
        self.artifact_mapping = False
        self.unowned_artifacts = set()
        self.logical_artifacts = set()
        self.artifact_roles_unmapped = False
        self.parts = {}
        self.part_marks = {}
        self.parent_containers = set()
        self.original_lengths = {}
        self.positions = pages
        self.single_spans = {}
        self.isolated = set()
        self.tree = tree = pdf.Root.StructTreeRoot
        info = pdf.Root.get("/MarkInfo")
        _tag_check(
            isinstance(tree, pikepdf.Dictionary)
            and tree.is_indirect
            and tree.get("/Type") == pikepdf.Name.StructTreeRoot
            and isinstance(info, pikepdf.Dictionary)
            and info.get("/Marked") is True
            and info.get("/Suspects", False) is False
            and "/K" in tree,
            "unverified tagged document",
        )
        roles = tree.get("/RoleMap", pikepdf.Dictionary())
        _tag_check(
            isinstance(roles, pikepdf.Dictionary) and "/Form" not in roles,
            "ambiguous Form structure role",
        )
        self.remaining = 131072
        self.retained = None
        self.strike = None
        self.seen = {tree.objgen}
        self.elements = set()
        self.entries = {}
        _, last = self._numbers(tree.get("/ParentTree"), 0)
        if "/ParentTreeNextKey" in tree:
            _tag_check(_tag_key(tree.ParentTreeNextKey) > last, "invalid next parent key")

        self.page_keys = {}
        self.marked = {}
        self.owners = {}
        self.objects = {}
        self.widgets = {}
        self.mcids = {}
        self.replacements = {}
        claimed = set()
        for ref in pages:
            self._spend(1)
            page = pdf.get_object(ref)
            key = _tag_key(page.get("/StructParents"))
            row = self.entries.get(key)
            _tag_check(
                "/StructParent" not in page
                and key not in claimed
                and isinstance(row, pikepdf.Array),
                "missing or shared page structure key",
            )
            claimed.add(key)
            self.page_keys[ref] = key
            self.marked[ref] = set()
            self.original_lengths[ref] = len(row)
            if row.is_indirect:
                self.parent_containers.add(row.objgen)
            self._spend(len(row))
            for mcid, elem in enumerate(row):
                if elem is not None:
                    _tag_check(
                        isinstance(elem, pikepdf.Dictionary) and elem.is_indirect,
                        "invalid page parent array",
                    )
                    self.owners[ref, mcid] = elem.objgen
                    self.marked[ref].add(mcid)
            annots = page.get("/Annots", pikepdf.Array())
            _tag_check(isinstance(annots, pikepdf.Array), "invalid tagged annotations")
            self._spend(len(annots))
            for index, obj in enumerate(annots):
                _tag_check(isinstance(obj, pikepdf.Dictionary), "invalid tagged annotation")
                if "/StructParent" not in obj:
                    if obj.get("/Subtype") == pikepdf.Name.Widget and not static:
                        raise EngineFailure(
                            FailureKind.FORMAT,
                            f"unlinked tagged widget at page {pages[ref]}, annotation {index}",
                        )
                    continue
                key = _tag_key(obj.StructParent)
                elem = self.entries.get(key)
                _tag_check(
                    obj.is_indirect
                    and obj.objgen not in self.objects
                    and key not in claimed
                    and isinstance(elem, pikepdf.Dictionary)
                    and elem.is_indirect
                    and (
                        "/P" not in obj
                        or isinstance(obj.P, pikepdf.Dictionary)
                        and obj.P.objgen == ref
                    )
                    and "/StructParents" not in obj,
                    "invalid annotation structure key",
                )
                claimed.add(key)
                self.objects[obj.objgen] = (ref, key, elem.objgen, index)
        self.closed = None
        if discard and len(claimed) != len(self.entries):
            keys = [k for k in self.entries if k not in claimed]
            if all(
                isinstance(self.entries[k], pikepdf.Array)
                or isinstance(self.entries[k], pikepdf.Dictionary)
                and self.entries[k].get("/S") == pikepdf.Name.Link
                for k in keys
            ):
                self.closed = _ClosedParents(self, keys)
        if self.closed is None and len(claimed) != len(self.entries):
            # The number tree was already checked in increasing key order.
            key = next(k for k in self.entries if k not in claimed)
            elem = self.entries[key]
            _tag_check(
                allow_strike
                and len(self.entries) == len(claimed) + 1
                and isinstance(elem, pikepdf.Dictionary)
                and elem.get("/S") == pikepdf.Name.Annot,
                f"unclaimed structure parent entry at parent key {key}",
            )
            self.strike = _StructureStrike(self, key, elem)
            page = elem.Pg.objgen
            self.retained = (key, pages[page], elem.K[1])
            # The normal logical walk must consume this reference and the
            # original MCID under the very same element. Never add a page entry.
            self.objects[self.strike.mark.objgen] = (page, key, elem.objgen, None)
        self._walk(tree, ())
        self.unlinked = static and not self.widgets
        if static and self.owners and "/Figure" not in roles:
            self._detached_marks(roles)
        # Leftovers retain page and slot order even when /K visits them
        # out of order. Report a physical slot, never a presumed owner.
        missing = "missing structure child or object reference"
        if self.owners:
            ref, mcid = next(iter(self.owners))
            raise EngineFailure(
                FailureKind.FORMAT,
                f"{missing} (missing logical child at page {pages[ref]}, MCID {mcid}, "
                f"parent key {self.page_keys[ref]})",
            )
        if self.objects:
            ref, key, _, index = next(iter(self.objects.values()))
            raise EngineFailure(
                FailureKind.FORMAT,
                f"{missing} (unmatched annotation /OBJR at page {pages[ref]}, "
                f"annotation {index}, parent key {key})",
            )

    def _detached_marks(self, roles):
        # The parent array can point into a separate tree. Start at its
        # root and account for every child without adding a logical slot.
        error = "unverified detached page mark"
        for page, mcid in list(self.owners):
            ref = self.owners.get((page, mcid))
            if ref is None:
                continue  # Another slot in an already checked subtree.
            obj = self.pdf.get_object(ref)
            tag = obj.get("/S")
            if tag not in (pikepdf.Name.Figure, pikepdf.Name.Artifact):
                depth = 0
                while "/P" in obj:
                    self._spend(1)
                    obj = obj.P
                    depth += 1
                    _tag_check(
                        depth <= 24
                        and isinstance(obj, pikepdf.Dictionary)
                        and obj.is_indirect
                        and obj.objgen not in self.seen,
                        error,
                    )
                self._text_branch(obj, roles, page, None, 0)
                _tag_check((page, mcid) not in self.owners, error)
                continue
            _tag_check(
                ref not in self.seen
                and _integer(obj.get("/K")) == mcid
                and isinstance(obj.get("/Pg"), pikepdf.Dictionary)
                and obj.Pg.objgen == page,
                error,
            )
            if tag == pikepdf.Name.Artifact:
                # The producer's role mapping stays in the file. It cannot
                # turn an artifact into a logical paragraph or a text mark.
                _tag_check(
                    _static_keys(obj) == {"/S", "/Pg", "/K"}
                    and roles.get("/Artifact") == pikepdf.Name.P
                    and not any(k in roles for k in ("/P", "/Span", "/Sect")),
                    error,
                )
                self.artifacts.add(ref)
            else:
                _tag_check(
                    _static_keys(obj) == {"/S", "/Pg", "/K", "/Alt", "/ActualText", "/A"}
                    and all(isinstance(obj.get(k), pikepdf.String) for k in ("/Alt", "/ActualText"))
                    and isinstance(obj.get("/A"), pikepdf.Dictionary)
                    and obj.A.get("/O") == pikepdf.Name.Layout,
                    error,
                )
            self.seen.add(ref)
            self.elements.add(ref)
            self.detached[ref] = 1
            self.detached_marks.setdefault(page, {})[mcid] = (tag,)
            del self.owners[page, mcid]

    def _text_branch(self, obj, roles, page, parent, depth):
        error = "unverified detached page mark"
        ref = obj.objgen
        _tag_check(depth <= 24 and obj.is_indirect and ref not in self.seen, error)
        self.seen.add(ref)
        self.elements.add(ref)
        keys = _static_keys(obj)
        _tag_check(
            keys <= {"/S", "/K", "/P", "/Pg", "/C", "/Type", "/A"}
            and isinstance(obj.get("/S"), pikepdf.Name)
            and obj.get("/Type", pikepdf.Name.StructElem) == pikepdf.Name.StructElem
            and (
                ("/P" not in keys)
                if parent is None
                else (isinstance(obj.get("/P"), pikepdf.Dictionary) and obj.P.objgen == parent)
            ),
            error,
        )
        role = roles.get(str(obj.S), obj.S)
        _tag_check(
            isinstance(role, pikepdf.Name)
            and obj.S
            not in (
                pikepdf.Name.Link,
                pikepdf.Name.Form,
                pikepdf.Name.Figure,
                pikepdf.Name.Artifact,
                pikepdf.Name.Annot,
            )
            and role in (pikepdf.Name.Sect, pikepdf.Name.P, pikepdf.Name.Span)
            and not any(k in roles for k in ("/P", "/Span", "/Sect")),
            error,
        )
        if "/C" in keys:
            classes = self.tree.get("/ClassMap")
            _tag_check(
                isinstance(obj.get("/C"), pikepdf.Name)
                and isinstance(classes, pikepdf.Dictionary)
                and isinstance(classes.get(str(obj.C)), pikepdf.Dictionary)
                and len(classes[str(obj.C)]) <= 16
                and classes[str(obj.C)].get("/O") == pikepdf.Name.Layout,
                error,
            )
        child = obj.get("/K")
        kids = child if isinstance(child, pikepdf.Array) else (child,)
        self._spend(1 + len(kids))
        _tag_check(
            len(kids) and not (isinstance(child, pikepdf.Array) and child.is_indirect), error
        )
        # One incoming /K from the parent, if present. Each child
        # contributes one backlink or one independent page-array slot.
        self.detached[ref] = int(parent is not None) + len(kids)
        if "/A" in keys:
            self._paragraph_layout(obj, keys, child, page, role, roles)
        if "/Pg" not in keys:
            _tag_check(role != pikepdf.Name.Span, error)
            for kid in kids:
                _tag_check(isinstance(kid, pikepdf.Dictionary), error)
                self._text_branch(kid, roles, page, ref, depth + 1)
            return
        _tag_check(
            role != pikepdf.Name.Sect
            and isinstance(obj.get("/Pg"), pikepdf.Dictionary)
            and obj.Pg.objgen == page,
            error,
        )
        tags = (
            (pikepdf.Name.P, pikepdf.Name.Span) if role == pikepdf.Name.Span else (pikepdf.Name.P,)
        )
        for kid in kids:
            mcid = _tag_key(kid)
            _tag_check(self.owners.pop((page, mcid), None) == ref, error)
            self.detached_marks.setdefault(page, {})[mcid] = tags

    def _spend(self, count):
        self.remaining -= count
        _tag_check(self.remaining >= 0, "excessive tagged structure")

    def _layout_bindings(self, node, roles):
        # The branch walk reached this paragraph through checked backlinks.
        # Bind the custom names on that path once, even with shared ancestors.
        error = "unverified detached layout mapping"
        _tag_check(roles.is_indirect, error)
        while node.objgen not in self.layout_ancestors:
            self._spend(1)
            self.layout_ancestors.add(node.objgen)
            name = node.S
            _tag_check(not name.is_indirect, error)
            if name not in (pikepdf.Name.P, pikepdf.Name.Sect):
                key = bytes(name)
                target = roles.get(str(name))
                _tag_check(
                    1 < len(key) <= 128
                    and key == _static_key(str(name))
                    and key not in _STANDARD_STRUCTURE_TYPES
                    and not re.fullmatch(rb"/H[0-9]+", key)
                    and isinstance(target, pikepdf.Name)
                    and not target.is_indirect
                    and target in (pikepdf.Name.P, pikepdf.Name.Sect),
                    error,
                )
                self.layout_roles[key] = bytes(target)
            if "/P" not in node:
                break
            node = node.P

    def _paragraph_layout(self, obj, keys, child, page, role, roles):
        # The existing branch walk proves every backlink, child, page and
        # physical mark. The child must still be a literal page span.
        attr = obj.get("/A")
        _tag_check(
            role == pikepdf.Name.P
            and keys == set(obj.keys())
            and not keys & {"/C", "/Pg"}
            and isinstance(child, pikepdf.Dictionary)
            and child.is_indirect
            and child.get("/S") == pikepdf.Name.Span
            and _static_keys(child) == set(child.keys())
            and type(child.get("/K")) is int
            and isinstance(attr, pikepdf.Dictionary)
            and attr.is_indirect
            and attr.objgen not in self.seen
            and len(attr) == 3
            and _static_keys(attr) == {"/O", "/LineHeight", "/TextAlign"}
            and attr.get("/O") == pikepdf.Name.Layout
            and (_number(attr.get("/LineHeight")) or 0) > 0
            and _name_or_none(attr.get("/TextAlign")) in (b"Start", b"End", b"Center", b"Justify"),
            "unverified detached paragraph layout",
        )
        if obj.S != pikepdf.Name.P:
            self._layout_bindings(obj, roles)
        self._spend(1)
        self.seen.add(attr.objgen)
        self.layout_attributes.add(attr.objgen)
        self.detached[attr.objgen] = 1
        self.layout_spans.add(child.objgen)
        self.layout_paragraphs[obj.objgen] = self.positions[page], self.page_keys[page], child.K

    def check_layout_tokens(self, ref, written):
        # The storage walk matches raw keys and reference pairs to resolved
        # values. In particular, indirect numbers can resolve as Python scalars.
        error = "invalid detached layout declaration"
        if ref in self.layout_paragraphs:
            name = written.get(b"/S")
            _tag_check(
                isinstance(name, bytes)
                and (name == b"/P" or self.layout_roles.get(name) == b"/P")
                and isinstance(written.get(b"/A"), tuple)
                and isinstance(written.get(b"/K"), tuple),
                error,
            )
        elif ref in self.layout_spans:
            token = written.get(b"/K")
            _tag_check(
                written.get(b"/S") == b"/Span"
                and isinstance(token, _RawNumber)
                and token.length <= 10
                and (b"/C" not in written or isinstance(written[b"/C"], bytes)),
                error,
            )
        elif ref in self.layout_attributes:
            _tag_check(
                written.keys() == {b"/O", b"/LineHeight", b"/TextAlign"}
                and written[b"/O"] == b"/Layout"
                and isinstance(written[b"/LineHeight"], _RawNumber)
                and isinstance(written[b"/TextAlign"], bytes),
                error,
            )

    def check_single_span(self, written, obj, layout):
        # The detached walk already proved the unremapped role, page
        # backlink and single owner. Require a literal child even when
        # the engine would resolve an indirect number to the same value.
        if (
            obj.S == pikepdf.Name.Span
            and "/P" not in obj
            and isinstance(written.get(b"/K"), _RawNumber)
            and _static_keys(layout) <= {"/O", "/LineHeight", "/TextDecorationType"}
            and ("/LineHeight" not in layout or _number(layout.LineHeight) is not None)
            and (
                "/TextDecorationType" not in layout
                or _name_or_none(layout.TextDecorationType)
                in (b"None", b"Underline", b"Overline", b"LineThrough")
            )
        ):
            self.single_spans.setdefault(obj.Pg.objgen, set()).add(obj.K)

    def part_children(self, written, elem):
        """Keep only literal integer children already matched to live row slots."""
        # QPDF resolves an indirect integer to the same scalar. Check its
        # actual token during the bounded storage walk, including packed /K.
        if written.get(b"/S") != b"/Part" or b"/NS" in written:
            return
        path, lineage = self.parts[elem.objgen]
        tokens = written.get(b"/K")
        kids = elem.K
        if isinstance(tokens, list):
            _tag_check(
                isinstance(kids, pikepdf.Array) and len(kids) == len(tokens),
                "inconsistent Part children",
            )
        else:
            tokens, kids = (tokens,), (kids,)
        for slot, token in enumerate(tokens):
            if isinstance(token, _RawNumber) and token.length <= 10:
                mcid = kids[slot]
                if type(mcid) is int:
                    self.part_marks[elem.Pg.objgen, mcid] = path, slot, lineage

    def _logical_artifact(self, page, mcid, incoming):
        error = "unverified logical artifact"
        match = self.part_marks.get((page, mcid))
        _tag_check(self.artifact_roles_unmapped and match is not None, error)
        path, slot, lineage = match
        self._spend(len(lineage))
        if not self.logical_artifacts:
            _tag_check(
                "/Namespaces" not in _static_keys(self.tree)
                and all(incoming[r] == 1 for r in self.parent_containers),
                error,
            )
        _tag_check(
            all(
                incoming[ref] == count and (array is None or incoming[array] == 1)
                for ref, count, array in lineage
            ),
            error,
        )
        self.logical_artifacts.add(
            (self.positions[page], self.page_keys[page], mcid, len(path), *path, slot)
        )

    def record_mark(self, page, tag, operand, props, marked, incoming):
        """Return true only for a live artifact that must contain a text show."""
        mcid = _tag_key(props.MCID)
        error = "unexpected or repeated marked content ID"
        _tag_check(page is not None and mcid not in marked, error)
        marked.add(mcid)
        detached = self.detached_marks.get(page, ())
        _tag_check(mcid not in detached or tag in detached[mcid], error)
        if tag != pikepdf.Name.Artifact:
            _tag_check(mcid in self.marked[page], error)
            return False
        _tag_check(
            isinstance(operand, pikepdf.Dictionary) and _static_keys(props) == {"/MCID"}, error
        )
        if mcid in self.marked[page]:
            if mcid in detached:
                return False
            _tag_check(self.static, error)
            self._logical_artifact(page, mcid, incoming)
            return True

        # The storage walk paired every row entry with its original token.
        # An indirect reference resolving to None fails that walk. Inside
        # the original length, only a literal null is absent from marked.
        _tag_check(
            self.static and self.artifact_mapping and mcid < self.original_lengths[page],
            error,
        )
        if not self.unowned_artifacts:
            _tag_check(
                all(incoming[r] == 1 for r in self.parent_containers),
                "shared artifact parent index",
            )
        self.unowned_artifacts.add((self.positions[page], self.page_keys[page], mcid))
        return False

    def verify_marks(self, page, marked):
        missing = self.marked[page] - marked
        _tag_check(
            missing.issubset(self.single_spans.get(page, ())),
            "missing marked page content",
        )
        for mcid in missing:
            self.isolated.add((self.positions[page], self.page_keys[page], mcid))

    def _numbers(self, node, depth):
        """Check sorted disjoint ranges, including every child's actual endpoints."""
        self._spend(1)
        _tag_check(
            depth <= 16
            and isinstance(node, pikepdf.Dictionary)
            and node.objgen not in self.seen
            and (depth == 0 or node.is_indirect)
            and len(node) <= 2
            and (("/Nums" in node) != ("/Kids" in node))
            and set(node.keys()) <= {"/Nums", "/Kids", "/Limits"},
            "unsupported or repeated parent number tree node",
        )
        if node.is_indirect:
            self.seen.add(node.objgen)
        values = node.Nums if "/Nums" in node else node.Kids
        _tag_check(isinstance(values, pikepdf.Array) and len(values) > 0, "empty parent tree node")
        self._spend(len(values))
        for container in (node, values):
            if container.is_indirect:
                self.parent_containers.add(container.objgen)
        first = None
        last = -1
        if "/Nums" in node:
            _tag_check(len(values) % 2 == 0, "odd parent tree entries")
            for i in range(0, len(values), 2):
                key = _tag_key(values[i])
                _tag_check(key > last and key not in self.entries, "unordered parent tree keys")
                self.entries[key] = values[i + 1]
                if first is None:
                    first = key
                last = key
        else:
            for child in values:
                lo, hi = self._numbers(child, depth + 1)
                _tag_check(lo > last, "overlapping parent tree ranges")
                if first is None:
                    first = lo
                last = hi
        if depth or "/Limits" in node:
            bounds = node.get("/Limits")
            _tag_check(
                isinstance(bounds, pikepdf.Array)
                and len(bounds) == 2
                and [_tag_key(x) for x in bounds] == [first, last],
                "inconsistent parent tree limits",
            )
        return first, last

    def _walk(self, elem, path, lineage=()):
        _tag_check(len(path) <= 24, "excessive structure element depth")
        if "/K" not in elem:
            return
        kids = elem.K if isinstance(elem.K, pikepdf.Array) else (elem.K,)
        self._spend(len(kids))
        if self.static:
            # One parent edge (catalog for the root), plus a backlink
            # or parent-tree entry for each child, including widget slots.
            array = kids.objgen if isinstance(kids, pikepdf.Array) and kids.is_indirect else None
            lineage = (*lineage, (elem.objgen, 1 + len(kids), array))
            if path and elem.S == pikepdf.Name.Part and "/Pg" in elem:
                self.parts[elem.objgen] = path, lineage
        for slot, kid in enumerate(kids):
            if isinstance(kid, pikepdf.Dictionary) and "/S" in kid:
                parent = kid.get("/P")
                _tag_check(
                    kid.is_indirect
                    and kid.objgen not in self.seen
                    and isinstance(kid.S, pikepdf.Name)
                    and ("/Type" not in kid or kid.get("/Type") == pikepdf.Name.StructElem)
                    and isinstance(parent, pikepdf.Dictionary)
                    and parent.objgen == elem.objgen,
                    "ambiguous structure parent or repeated element",
                )
                self.seen.add(kid.objgen)
                self.elements.add(kid.objgen)
                if "/Pg" in kid:
                    _tag_check(
                        isinstance(kid.Pg, pikepdf.Dictionary) and kid.Pg.objgen in self.page_keys,
                        "unknown structure page",
                    )
                self._walk(kid, (*path, slot), lineage)
            else:
                _tag_check(bool(path), "invalid child of structure root")
                self._content_item(elem, kid, len(kids), slot)

    def _content_item(self, elem, kid, count, slot):
        page = _looked_up(elem, "/Pg")
        if isinstance(kid, pikepdf.Dictionary) and "/Pg" in kid:
            _tag_check(
                isinstance(kid.Pg, pikepdf.Dictionary)
                and (
                    page is None
                    or kid.Pg.objgen == page.objgen
                    # Table 324 gives a page MCR its own page for this
                    # child only. OBJRs still require matching pages.
                    or (
                        self.static
                        and kid.get("/Type") == pikepdf.Name.MCR
                        and _static_keys(kid) == {"/Type", "/Pg", "/MCID"}
                    )
                ),
                "conflicting structure pages",
            )
            page = kid.Pg
        _tag_check(page is not None and page.objgen in self.page_keys, "missing structure page")
        if isinstance(kid, pikepdf.Dictionary) and kid.get("/Type") == pikepdf.Name.OBJR:
            target = kid.get("/Obj")
            _tag_check(
                isinstance(target, pikepdf.Dictionary)
                and target.is_indirect
                and "/MCID" not in kid,
                "invalid structural object reference",
            )
            match = self.objects.pop(target.objgen, None)
            _tag_check(
                match is not None and (match[0], match[2]) == (page.objgen, elem.objgen),
                "dangling, repeated or misdirected object reference",
            )
            if target.get("/Subtype") == pikepdf.Name.Widget:
                _tag_check(
                    elem.S == pikepdf.Name.Form
                    and (count == 1 or self.static and not elem.K.is_indirect)
                    and "/NS" not in elem
                    and len(kid) <= 3
                    and set(kid.keys()) <= {"/Type", "/Pg", "/Obj"}
                    and (not self.static or _static_keys(kid) <= {"/Type", "/Pg", "/Obj"}),
                    "unsupported widget structure association",
                )
                self.widgets[target.objgen] = (elem, match[1], slot)
            return
        if isinstance(kid, pikepdf.Dictionary):
            _tag_check(
                kid.get("/Type") == pikepdf.Name.MCR
                and "/Obj" not in kid
                and "/Stm" not in kid
                and "/StmOwn" not in kid,
                "unsupported marked content reference",
            )
            kid = kid.get("/MCID")
        owner = self.owners.pop((page.objgen, _tag_key(kid)), None)
        _tag_check(owner == elem.objgen, "missing, repeated or misdirected marked content")

    def plan(self, pages):
        """Keep all original page slots and assign one new slot per call in paint order."""
        for plan in pages:
            if not plan.widgets:
                continue
            key = self.page_keys[plan.page]
            page = self.pdf.get_object(plan.page)
            row = pikepdf.Array(list(self.entries[key]))
            self._spend(len(plan.widgets))
            for w in plan.widgets:
                _tag_check(
                    self.static or w.artwork is not None,
                    "no painting for a tagged text widget",
                )
                link = self.widgets.pop(w.widget, None)
                _tag_check(link is not None, "missing tagged widget association")
                elem, old, slot = link
                del self.entries[old]
                mcid = len(row)
                self.mcids[w.widget] = mcid
                row.append(elem)
                ref = pikepdf.Dictionary(Type=pikepdf.Name.MCR, Pg=page, MCID=mcid)
                # Paint order assigns MCIDs. Only the original logical slot
                # tells us where to put the reference. Copy each array once,
                # leaving the input intact until the plan is fingerprinted.
                if isinstance(elem.K, pikepdf.Array):
                    if elem.objgen not in self.replacements:
                        self.replacements[elem.objgen] = ("/K", pikepdf.Array(list(elem.K)))
                    self.replacements[elem.objgen][1][slot] = ref
                else:
                    self.replacements[elem.objgen] = ("/K", ref)
            self.entries[key] = self.pdf.make_indirect(row)
        _tag_check(not self.widgets, "unplanned tagged widget")
        if self.closed:
            for key in self.closed.keys:
                del self.entries[key]
        # No new number-tree key is needed. Retain the high water mark and
        # every surviving key, including those for unrelated annotations.
        _tag_check(len(self.entries) <= 2048, "excessive remaining parent tree")
        nums = pikepdf.Array()
        for key, value in self.entries.items():
            nums.append(key)
            nums.append(value)
        self.replacements[self.tree.objgen] = (
            "/ParentTree",
            self.pdf.make_indirect(pikepdf.Dictionary(Nums=nums)),
        )


_BLANK_FIELD = {"/FT", "/T", "/Ff", "/V", "/DV", "/DA", "/Q", "/MaxLen", "/Parent"}
_BLANK_WIDGET = {"/Type", "/Subtype", "/F", "/Rect", "/P", "/MK", "/Parent"}
# Common flags, Multiline, DoNotSpellCheck and DoNotScroll.
_BLANK_FLAGS = 7 | 1 << 12 | 1 << 22 | 1 << 23


def _blank_keys(node, written, allowed):
    # QPDF's resolved view alone hides nulls and dangling references. The
    # exact key set also excludes /AP, /AS, decoration, actions, rich text,
    # labels and extensions we cannot transfer to empty page content.
    keys = set(node.keys())
    if (
        not keys <= allowed
        or not isinstance(written, dict)
        or written.keys() != {key.encode("ascii") for key in keys}
    ):
        raise EngineFailure(FailureKind.FORMAT, "unverified blank text declarations")
    _blank_defaults(node, keys)


def _empty_text_values(node):
    return all(
        key not in node or isinstance(node[key], pikepdf.String) and not bytes(node[key])
        for key in ("/V", "/DV")
    )


def _blank_defaults(node, keys):
    if "/DA" in keys:
        _text_declaration(node.DA)
    if _integer(node.get("/Q", 0)) not in (0, 1, 2):
        raise EngineFailure(FailureKind.FORMAT, "invalid blank text alignment")


def _repeated_button_entries(field, parent, child, written):
    """Direct names and integers only, with no inherited or defaulted copies."""
    for key in (b"/FT", b"/V"):
        if key in written:
            value = _name_or_none(child.get(key.decode()))
            if (
                not value
                or len(value) > 85
                or value != _name_or_none(field.get(key.decode()))
                or written[key] != b"/" + value
                or parent.get(key) != written[key]
            ):
                return False
    if b"/Ff" not in written:
        return True
    flags = _integer(child.get("/Ff"))
    return (
        flags is not None
        and flags == _integer(field.get("/Ff"))
        and all(
            isinstance(d.get(b"/Ff"), _RawNumber) and d[b"/Ff"].length <= 10
            for d in (parent, written)
        )
    )


_OFF_FIELD = {b"/FT", b"/Ff", b"/T", b"/TU", b"/V", b"/DV", b"/DA"}
_OFF_WIDGET = {
    b"/Type",
    b"/Subtype",
    b"/F",
    b"/Rect",
    b"/P",
    b"/AP",
    b"/AS",
    b"/MK",
    b"/BS",
    b"/StructParent",
    b"/DA",
    b"/TU",
}


def _off_check(ok, detail="unverified unchecked checkbox declarations"):
    if not ok:
        raise EngineFailure(FailureKind.FORMAT, detail)


def _off_keys(obj, written, allowed, *, clicks=()):
    _off_check(isinstance(written, dict))
    if obj.objgen in clicks:
        allowed = allowed | {b"/A"}
    for action in (b"/A", b"/AA"):
        if action in written and not (action == b"/A" and obj.objgen in clicks):
            raise EngineFailure(FailureKind.FORMAT, f"unsupported action ({action.decode()} entry)")
    _off_check(written.keys() <= allowed)
    _off_check(written.keys() == {_pdf_name_key_bytes(k) for k in obj.keys()})
    for key in ("/T", "/TU", "/DA"):
        if key in obj:
            _off_check(isinstance(obj[key], pikepdf.String) and written[key.encode()] is _RAW_OTHER)


def _off_array(raw, written, values):
    if isinstance(written, tuple):
        _off_check(_strict_ref_pair(written) == values.objgen)
        written = raw.value_at(written)
    _off_check(isinstance(written, list) and len(written) == len(values))
    return written


def _off_numbers(written, values, expected):
    _off_check(
        isinstance(written, list)
        and len(written) == len(expected)
        and all(isinstance(n, _RawNumber) and n.length <= 32 for n in written)
        and _numbers_of(values) == expected
    )


def _off_decoration(child, written, raw, art):
    """Reconcile the drawing plan with the written /Rect, /MK and /BS."""
    _off_numbers(written.get(b"/Rect"), child.get("/Rect"), art.rect)
    if "/MK" in child:
        mk = child.MK
        _off_check(isinstance(mk, pikepdf.Dictionary))
        entries = _unwrap_dict(written[b"/MK"], mk, raw)
        _off_keys(mk, entries, {b"/R", b"/CA", b"/BC", b"/BG"})
        if "/R" in mk:
            _off_check(isinstance(entries[b"/R"], _RawNumber) and _integer(mk.R) == 0)
        if "/CA" in mk:
            _off_check(entries[b"/CA"] is _RAW_OTHER and isinstance(mk.CA, pikepdf.String))
        for key, value in (("/BC", art.stroke), ("/BG", art.fill)):
            _off_check((key in mk) == (value is not None))
            if value is not None:
                _off_numbers(entries[key.encode()], mk[key], value)
    else:
        _off_check(art.stroke is None and art.fill is None)
    if "/BS" in child:
        bs = child.BS
        _off_check(isinstance(bs, pikepdf.Dictionary))
        entries = _unwrap_dict(written[b"/BS"], bs, raw)
        _off_keys(bs, entries, {b"/Type", b"/W", b"/S"})
        _off_check(
            entries.get(b"/Type", b"/Border") == b"/Border" and entries.get(b"/S", b"/S") == b"/S"
        )
        if "/W" in bs:
            n = entries[b"/W"]
            _off_check(
                isinstance(n, _RawNumber)
                and n.length <= 32
                and art.border is not None
                and _number(bs.W) == art.border
            )
        else:
            _off_check(art.border is None)
    else:
        _off_check(art.border is None)


def _saved_hairlines(pdf, pages, generated):
    """Read each already bounded placement suffix once, at the planned intervals."""
    failure = "generated checkbox outline differs from plan"
    previous = -1
    for item, art in generated:
        _off_check(
            isinstance(item, HairlineBinding)
            and 0 <= item.page < len(pages)
            and previous <= item.page
            and type(item.start) is int
            and type(item.end) is int,
            failure,
        )
        if item.page != previous:
            previous = item.page
            contents = pdf.get_object(pages[item.page]).get("/Contents")
            _off_check(isinstance(contents, pikepdf.Array) and len(contents) >= 2, failure)
            suffix = contents[-1]
            _off_check(isinstance(suffix, pikepdf.Stream) and "/Filter" not in suffix, failure)
            length = _integer(suffix.get("/Length"))
            _off_check(length is not None and 0 < length <= 8 * 1024 * 1024, failure)
            data = suffix.read_raw_bytes()
            _off_check(len(data) == length and data.startswith(b"\nn Q\n"), failure)
            end = len(b"\nn Q\n")
        _off_check(
            end <= item.start < item.end <= len(data)
            and item.end - item.start == len(art.data)
            and data[item.start : item.end] == art.data,
            failure,
        )
        end = item.end


def _saved_off(resources, key, art):
    """Check the actual saved binding against the independent feature plan."""
    objects = resources.get("/XObject")
    stream = objects.get(key) if isinstance(objects, pikepdf.Dictionary) else None
    _off_check(
        isinstance(stream, pikepdf.Stream)
        and set(stream.keys()) == {"/Type", "/Subtype", "/Resources", "/BBox", "/Length"}
        and stream.Type == pikepdf.Name.XObject
        and stream.Subtype == pikepdf.Name.Form
        and _numbers_of(stream.BBox) == (0, 0, *art.size)
        and isinstance(stream.Resources, pikepdf.Dictionary)
        and not len(stream.Resources)
        and _integer(stream.Length) == len(art.data)
        and stream.read_raw_bytes() == art.data,
        "generated checkbox artwork differs from plan",
    )


def _group_check(ok, detail="unverified page transparency group"):
    if not ok:
        raise EngineFailure(FailureKind.FORMAT, detail)


def _group_keys(obj, written, allowed):
    """Only the agreed keys. Resolved dictionaries can hide broken entries."""
    _group_check(isinstance(written, dict) and len(written) <= len(allowed))
    _group_check(
        written.keys() <= allowed and written.keys() == {_pdf_name_key_bytes(k) for k in obj.keys()}
    )


def _group_dict(obj, entry, raw):
    _group_check(isinstance(obj, pikepdf.Dictionary))
    if isinstance(entry, tuple):
        _group_check(_strict_ref_pair(entry) == obj.objgen)
    else:
        _group_check(not obj.is_indirect)
    written = _unwrap_dict(entry, obj, raw)
    _group_check(isinstance(written, dict))
    return written


def _group_ink(key):
    ink = _pdf_name_key_bytes(key)
    _group_check(
        2 <= len(ink) <= 86
        and ink
        not in (
            b"/DeviceRGB",
            b"/DeviceGray",
            b"/DeviceCMYK",
            b"/Pattern",
            b"/RGB",
            b"/G",
            b"/CMYK",
        )
    )
    return ink


def _rgb_header(data):
    """A bounded RGB display profile envelope, without interpreting the transforms."""
    _group_check(
        data is not None
        and len(data) >= 132
        and int.from_bytes(data[:4]) == len(data)
        and data[8] in (2, 4)
        and data[12:24] == b"mntrRGB XYZ "
        and data[36:40] == b"acsp"
    )
    count = int.from_bytes(data[128:132])
    end = 132 + 12 * count
    _group_check(0 < count <= 256 and end <= len(data))
    tags = set()
    for pos in range(132, end, 12):
        tag = data[pos : pos + 4]
        start = int.from_bytes(data[pos + 4 : pos + 8])
        size = int.from_bytes(data[pos + 8 : pos + 12])
        _group_check(
            tag not in tags
            and start % 4 == 0
            and start >= end
            and size >= 8
            and start + size <= len(data)
        )
        tags.add(tag)
    _group_check({b"wtpt", b"rXYZ", b"gXYZ", b"bXYZ", b"rTRC", b"gTRC", b"bTRC"} <= tags)


_OVERPRINT = "unsupported grouped artwork overprint"
_INK_NUMBER = rb"-?(?:[0-9]{1,8}|[0-9]{0,8}\.[0-9]{1,12})"
_INK_NAME = rb"/[A-Za-z0-9_.-]{1,85}"
_OUTLINE = re.compile(
    rb"(?P<ink>" + _INK_NAME + rb") cs 1 1 1 scn (?P<base>" + _INK_NAME + rb") gs "
    rb"(?P<rect>" + b" ".join([_INK_NUMBER] * 4) + rb") re f "
    rb"(?P=ink) CS 0 0 0 SCN (?P<width>" + _INK_NUMBER + rb") w "
    rb"(?P<miter>" + _INK_NUMBER + rb") M 0 j 0 J \[\] ?0 d "
    rb"(?P<edge>" + _INK_NAME + rb") gs (?P=rect) re S"
)


def _outline(data, stream):
    """Match both path finishes before the usual checked operator walk."""
    if len(data) > 2048 or b"[]" not in data:
        return None
    drawing = _OUTLINE.fullmatch(b" ".join(data.split()))
    if not drawing or tuple(stream.get("/Matrix", (1, 0, 0, 1, 0, 0))) != (1, 0, 0, 1, 0, 0):
        return None
    # Bounded decimal tokens represent exact positions. The caller's
    # decimal context must never round a protruding edge into the box.
    x, y, w, h = map(Fraction, drawing["rect"].decode("ascii").split())
    left, bottom, right, top = stream.BBox
    # The centreline is inside the ordered box. Keep the original clip,
    # including any part of the outer half of the stroke that it trims.
    if (
        0 < Decimal(drawing["width"].decode()) < min(w, h)
        and Decimal(drawing["miter"].decode()) >= 1
        and min(left, right) < x < x + w < max(left, right)
        and min(bottom, top) < y < y + h < max(bottom, top)
    ):
        return drawing.group("ink", "base", "edge")
    return None


class _GroupPaint:
    """Track selected and set fill/stroke colours, including saves and restores."""

    def __init__(self, ink, states, outline=None, *, components=3):
        self.outline = outline
        self.components = components
        self.ink = ink
        self.states = states
        # ICC artwork must select the matching profile explicitly.
        # A device placement starts after the page's enclosing Q. Both
        # channels are then initial DeviceGray black, without overrides.
        initial = True if ink is None else None
        self.stack = [[initial, initial]]
        self.painted = False

    def read(self, op, values):
        current = self.stack[-1]
        if op == "q":
            self.stack.append(current.copy())
        elif op == "Q":
            _group_check(len(self.stack) > 1)
            self.stack.pop()
        elif op in ("g", "G"):
            _group_check(self.ink is None and _numbers(values, 1) and values[0] in (0, 1))
            current[op == "G"] = True
        elif op in ("cs", "CS"):
            _group_check(bytes(values[0]) == self.ink)
            current[op == "CS"] = False
        elif op in ("scn", "SCN", "sc", "SC"):
            index = op.isupper()
            _group_check(
                self.ink is not None
                and current[index] is not None
                and (self.components != 1 or op in ("scn", "SCN"))
                and _numbers(values, self.components)
                and all(0 <= v <= 1 for v in values)
            )
            current[index] = True
        elif op in ("S", "s", "f", "f*", "B", "B*", "b", "b*"):
            if op not in ("S", "s"):
                _group_check(current[0])
            if op not in ("f", "f*"):
                _group_check(current[1])
            self.painted = True
        elif op == "gs":
            _group_check(
                len(values) == 1
                and isinstance(values[0], pikepdf.Name)
                and bytes(values[0]) in self.states
            )
        elif op in ("w", "M", "J", "j"):
            _group_check(_numbers(values, 1))
            if op in ("J", "j"):
                _group_check(_integer(values[0]) in (0, 1, 2))
            else:
                _group_check(values[0] >= (1 if op == "M" else 0))
        elif op == "d":
            _group_check(
                len(values) == 2
                and isinstance(values[0], pikepdf.Array)
                and not len(values[0])
                and _number(values[1]) == 0
            )
        elif op == "h":
            _group_check(not values)
        elif op == "TL" and self.components == 1:
            # Text painting is excluded. Zero leading cannot mark the page.
            _group_check(_numbers(values, 1) and values[0] == 0)
        elif op in ("BMC", "EMC"):
            _group_check(self.ink is not None and self.components != 1)
        else:
            _group_check(op in ("m", "l", "c", "v", "y", "re", "cm"))


class _SavedText:
    """Check one saved text run sequence in the existing graphics walk."""

    def __init__(self, box, name, first, last, *, space=False):
        self.box = box
        self.name = name
        self.first = first
        self.last = last
        self.ops = []
        self.space = space
        self.size = None
        self.clip = box if space else None
        self.x = self.y = 0

    @staticmethod
    def bounded(data):
        return all(
            end - start <= 12
            for kind, start, end in _syntax_tokens(data, 0, len(data))
            if kind == 1
        )

    def read(self, op, values):
        if op == "re":
            _group_check(_numbers(values, 4))
            x, y, w, h = values
            left, bottom, right, top = self.box
            _group_check(left <= x < x + w <= right and bottom <= y < y + h <= top)
            self.clip = x, y, x + w, y + h
        elif op == "g":
            _group_check(_numbers(values, 1) and values[0] == (0 if self.ops else 1))
        elif op == "BMC":
            _group_check(len(values) == 1 and values[0] == pikepdf.Name.Tx)
        elif op == "Tf":
            _group_check(
                len(values) == 2
                and isinstance(values[0], pikepdf.Name)
                and bytes(values[0]) == self.name
                and _numbers(values[1:], 1)
                and 0 < values[1] <= 10000
            )
            self.size = values[1]
        elif op == "Td":
            _group_check(self.clip is not None and _numbers(values, 2))
            self.x += values[0]
            self.y += values[1]
            left, bottom, right, top = self.clip
            _group_check(left <= self.x < right and bottom <= self.y < top)
        elif op == "Tj":
            _group_check(len(values) == 1 and isinstance(values[0], pikepdf.String))
            run = bytes(values[0])
            _group_check(run and all(self.first <= code <= self.last for code in run))
            if self.space:
                _static_check(run == b" ", "saved space differs from field value")
        else:
            _group_check(not values and op in ("f", "q", "W", "n", "BT", "ET", "Q", "EMC"))
        self.ops.append(op)

    @property
    def painted(self):
        if self.space:
            return (
                re.fullmatch(
                    r"BMC (?:BT Tf g (?:g )?Td Tj ET|q re W n BT Tf g Td Tj ET Q) EMC",
                    " ".join(self.ops),
                )
                is not None
            )
        # The optional white fill stays even when the show contains only spaces.
        return (
            re.fullmatch(
                r"(?:g re f )?BMC q re W n (?:g )?BT Tf g (?:Td Tj )+ET Q EMC",
                " ".join(self.ops),
            )
            is not None
        )


def _text_marker(data):
    return (
        len(data) <= 256
        and re.fullmatch(rb"[ \t\n\r]*/Tx[ \t\n\r]+BMC[ \t\n\r]+EMC[ \t\n\r]*", data) is not None
    )


class _FlatContent:
    """Check that isolation is possible and resource calls resolve locally."""

    def __init__(self, pdf, data, compressed, tags, snapshot=None):
        self.pdf = pdf
        self.tags = tags
        self.raw = snapshot.storage.raw if snapshot else _RawObjects(pdf, data, compressed)
        self.remaining = snapshot.storage.remaining if snapshot else 32 * 1024 * 1024
        self.static_blanks = snapshot.ownership.blanks if snapshot else set()
        self.empty_siblings = snapshot.ownership.empty_siblings if snapshot else set()
        self.encodings = snapshot.encodings if snapshot else None
        self.form_keys = snapshot.form_keys if snapshot else None
        self.static_off_paths = snapshot.ownership.off_paths if snapshot else {}
        self.clicks = snapshot.interactions.clicks if snapshot else {}
        self.static = snapshot is not None
        self.layer = snapshot.layer if snapshot else None
        self.saved_screen = (
            {ref for ref, i in snapshot.page_refs.items() if i in snapshot.screen_pages}
            if snapshot and snapshot.saved
            else set()
        )
        self.markers = set()
        self.empty_streams = set()
        self.rgb_text = set()
        self.outlines = set()
        self.overprint = []
        self.cmyk_pages = []
        self.page_refs = snapshot.page_refs if snapshot else {}
        self.spaced_inks = snapshot.storage.spaced_inks if snapshot else {}
        self.saved_fonts = {}
        self.space_owners = snapshot.ownership.space_owners if snapshot else set()
        self.space_fonts = {}
        self.font_uses = Counter()
        self.fields = snapshot.ownership.fields if snapshot else {}
        self.normalized = []
        self.incoming = snapshot.incoming if snapshot else None
        self.filters = _Filters()
        self.heights = {}
        self.active = set()
        self.work = 250000
        self.blank_nodes = set()
        self.grouped = {}
        self.generated = []
        self.profiles = set()
        if tags is not None and tags.strike is not None:
            tags.strike.verify(self)
        elif snapshot is None or not snapshot.storage.packed:
            self.raw.precheck_objstm_containers()
        if snapshot is not None:
            for ref in snapshot.nav.appearances:
                self._named_form(pdf.get_object(ref))

    def _named_form(self, stream):
        """Retain a self-contained definition without ever selecting or placing it."""
        written = self.raw.dict_at(stream.objgen)
        allowed = {
            b"/Type",
            b"/Subtype",
            b"/FormType",
            b"/BBox",
            b"/Matrix",
            b"/Resources",
            b"/Length",
            b"/Filter",
        }
        resources = written.get(b"/Resources")
        _nav_check(
            written.keys() <= allowed
            and written.get(b"/Subtype") == b"/Form"
            and written.get(b"/Type", b"/XObject") == b"/XObject"
            and (b"/FormType" not in written or _static_integer(stream, written, "/FormType") == 1)
            and 0 <= _static_integer(stream, written, "/Length") <= 8 * 1024 * 1024
            and written.get(b"/Filter", b"/FlateDecode") in (b"/FlateDecode", [b"/FlateDecode"])
            and isinstance(resources, dict)
            and resources.keys() <= {b"/ExtGState", b"/ProcSet"}
            and resources.get(b"/ProcSet", [b"/PDF"]) == [b"/PDF"],
            "named appearance",
        )
        for key, size in ((b"/BBox", 4), (b"/Matrix", 6)):
            if key == b"/Matrix" and key not in written:
                continue
            numbers = written.get(key)
            _nav_check(
                isinstance(numbers, list)
                and len(numbers) == size
                and all(isinstance(v, _RawNumber) for v in numbers)
            )
        x0, y0, x1, y1 = stream.BBox
        a, b, c, d, _, _ = stream.get("/Matrix", (1, 0, 0, 1, 0, 0))
        _nav_check(x0 < x1 and y0 < y1 and a * d != b * c)
        # Inspect unused bindings as well. The shared content checker
        # resolves actual gs operands and charges the existing Form budgets.
        states = resources.get(b"/ExtGState", {})
        _nav_check(isinstance(states, dict) and len(states) <= 64)
        for name, entries in states.items():
            _nav_check(
                name.isascii()
                and 1 <= len(name) - 1 <= 85
                and isinstance(entries, dict)
                and entries.keys() <= {b"/Type", b"/BM", b"/AIS", b"/CA", b"/ca"}
                and entries.get(b"/Type", b"/ExtGState") == b"/ExtGState"
                and entries.get(b"/BM", b"/Normal") == b"/Normal"
            )
            state = stream.Resources.ExtGState[name.decode("ascii")]
            _nav_check(b"/AIS" not in entries or state.get("/AIS") is False)
            for key in ("/CA", "/ca"):
                if key.encode() in entries:
                    _nav_check(_unit_component(entries[key.encode()], state.get(key)))
        self.form(stream)

    def _profile_stream(self, space, entry):
        if isinstance(entry, tuple):
            _group_check(
                isinstance(space, pikepdf.Array) and _strict_ref_pair(entry) == space.objgen
            )
            entry = self.raw.value_at(entry)
        else:
            _group_check(isinstance(space, pikepdf.Array) and not space.is_indirect)
        _group_check(
            isinstance(space, pikepdf.Array)
            and isinstance(entry, list)
            and len(space) == len(entry) == 2
            and entry[0] == b"/ICCBased"
            and _name_or_none(space[0]) == b"ICCBased"
            and isinstance(space[1], pikepdf.Stream)
            and _strict_ref_pair(entry[1]) == space[1].objgen
        )
        return space[1]

    def _profile(self, space, entry):
        profile = self._profile_stream(space, entry)
        if profile.objgen not in self.profiles:
            written = self.raw.dict_at(profile.objgen)
            _group_keys(profile, written, {b"/Length", b"/Filter", b"/N"})
            _group_check(
                _integer(profile.get("/N")) == 3
                and isinstance(written.get(b"/N"), _RawNumber)
                and written[b"/N"].length <= 10
                and isinstance(written.get(b"/Length"), _RawNumber)
                and written[b"/Length"].length <= 10
                and 0 < (_integer(profile.get("/Length")) or 0) <= 1024 * 1024
            )
            _check_decode_refs(profile, self.raw)
            data, _, _ = _stream_under_bound(
                profile, min(self.remaining, 1024 * 1024), self.filters
            )
            _rgb_header(data)
            self.remaining -= len(data)
            self.profiles.add(profile.objgen)
        return profile.objgen

    def _group(self, obj, written):
        group = obj.get("/Group")
        raw = _group_dict(group, written.get(b"/Group"), self.raw)
        _group_keys(group, raw, {b"/S", b"/CS", b"/Type", b"/K", b"/I"})
        _group_check(
            raw.get(b"/S") == b"/Transparency"
            and _name_or_none(group.get("/S")) == b"Transparency"
            and raw.get(b"/Type", b"/Group") == b"/Group"
            and ("/Type" not in group or _name_or_none(group.Type) == b"Group")
            and all(
                group.get(k, False) is False and raw.get(k.encode(), _RAW_OTHER) is _RAW_OTHER
                for k in ("/I", "/K")
            )
        )
        if self.static and raw.get(b"/CS") in (b"/DeviceRGB", b"/DeviceCMYK"):
            _group_check(_name_or_none(group.get("/CS")) == raw[b"/CS"][1:])
            return raw[b"/CS"]
        return self._profile(group.get("/CS"), raw.get(b"/CS"))

    def _space_encoding(self, obj, entry):
        """MacRoman space must keep its original code and positive advance."""
        error = "unverified saved space encoding"
        raw = _group_dict(obj, entry, self.raw)
        _static_check(
            obj.is_indirect
            and self.incoming[obj.objgen] == 1
            and raw.keys() == {b"/Type", b"/BaseEncoding", b"/Differences"}
            and raw[b"/Type"] == b"/Encoding"
            and raw[b"/BaseEncoding"] == b"/MacRomanEncoding"
            and isinstance(items := raw[b"/Differences"], list)
            and 2 <= len(items) <= 512,
            error,
        )
        diff = obj.get("/Differences")
        _static_check(isinstance(diff, pikepdf.Array) and len(diff) == len(items), error)
        last = -1
        code = None
        for i, (token, part) in enumerate(zip(items, diff, strict=True)):
            if isinstance(token, _RawNumber):
                _static_check(
                    (not i or isinstance(items[i - 1], bytes))
                    and token.length <= 3
                    and _integer(part) is not None
                    and last < part <= 255,
                    error,
                )
                code = part
            else:
                _static_check(
                    isinstance(token, bytes)
                    and isinstance(part, pikepdf.Name)
                    and 1 < len(token) <= 86
                    and token == bytes(part)
                    and code is not None
                    and code != 32
                    and code <= 255,
                    error,
                )
                last = code
                code = None if last == 255 else last + 1
        _static_check(isinstance(items[-1], bytes), error)

    def _saved_font(self, font, ref, name, *, space=False):
        _group_check(
            isinstance(font, pikepdf.Dictionary)
            and font.is_indirect
            and _strict_ref_pair(ref) == font.objgen
            and isinstance(font.get("/Name"), pikepdf.Name)
            and bytes(font.Name) == name
        )
        cache_key = font.objgen, space
        if cache_key in self.saved_fonts:
            return self.saved_fonts[cache_key]
        raw = self.raw.dict_at(font.objgen)
        _group_keys(
            font,
            raw,
            {
                b"/Type",
                b"/Subtype",
                b"/Name",
                b"/BaseFont",
                b"/Encoding",
                b"/FirstChar",
                b"/LastChar",
                b"/Widths",
                b"/FontDescriptor",
            },
        )
        first = _static_integer(font, raw, "/FirstChar")
        last = _static_integer(font, raw, "/LastChar")
        _group_check(
            raw.get(b"/Type") == b"/Font"
            and raw.get(b"/Subtype") == b"/TrueType"
            and raw.get(b"/Name") == name
            and (space or raw.get(b"/Encoding") == b"/WinAnsiEncoding")
            and isinstance(font.get("/BaseFont"), pikepdf.Name)
            and isinstance(raw.get(b"/BaseFont"), bytes)
            and 0 <= first <= last <= 255
        )
        widths = _static_numbers(font, raw, "/Widths", last - first + 1)
        _group_check(all(0 <= w <= 10000 for w in widths))
        if space:
            _static_check(first <= 32 <= last and widths[32 - first] > 0)
            self._space_encoding(font.get("/Encoding"), raw.get(b"/Encoding"))
        desc = font.get("/FontDescriptor")
        dr = _group_dict(desc, raw.get(b"/FontDescriptor"), self.raw)
        _group_keys(
            desc,
            dr,
            {
                b"/Type",
                b"/FontName",
                b"/FontFamily",
                b"/FontStretch",
                b"/FontWeight",
                b"/Flags",
                b"/FontBBox",
                b"/ItalicAngle",
                b"/Ascent",
                b"/Descent",
                b"/CapHeight",
                b"/XHeight",
                b"/StemV",
                b"/FontFile2",
            },
        )
        flags = _static_integer(desc, dr, "/Flags")
        left, bottom, right, top = _static_numbers(desc, dr, "/FontBBox", 4)
        for key in ("/Ascent", "/Descent", "/CapHeight", "/ItalicAngle", "/StemV"):
            _static_integer(desc, dr, key)
        _group_check(
            desc.is_indirect
            and self.incoming[desc.objgen] == 1
            and dr.get(b"/Type") == b"/FontDescriptor"
            and dr.get(b"/FontName") == raw[b"/BaseFont"]
            and 0 <= flags <= 0x7FFFFFFF
            and flags & 36 == 32
            and left < right
            and bottom < top
        )
        program = desc.get("/FontFile2")
        _group_check(
            isinstance(program, pikepdf.Stream)
            and _strict_ref_pair(dr.get(b"/FontFile2")) == program.objgen
            and self.incoming[program.objgen] == 1
        )
        pr = self.raw.dict_at(program.objgen)
        _group_keys(program, pr, {b"/Length", b"/Length1", b"/Filter"})
        size = _static_integer(program, pr, "/Length1")
        _group_check(
            0 < size <= min(FONT_BYTES, self.remaining)
            and 0 < _static_integer(program, pr, "/Length") <= FONT_BYTES
        )
        _check_decode_refs(program, self.raw)
        data, _, _ = _stream_under_bound(program, size, self.filters, complete=True)
        _group_check(data is not None and len(data) == size)
        self.remaining -= size
        check_saved_program(data, allow_legacy=space)
        self.saved_fonts[cache_key] = first, last
        return first, last

    def _rgb_paint(self, stream, written, res):
        if b"/Font" not in res:
            _group_keys(stream.Resources, res, {b"/ProcSet"})
            _group_check(res.get(b"/ProcSet", [b"/PDF"]) == [b"/PDF"])
            return _GroupPaint(None, set())
        _group_keys(stream.Resources, res, {b"/ProcSet", b"/Font"})
        return self._text_paint(stream, written, res)

    def _text_paint(self, stream, written, res, *, space=False):
        fonts = res.get(b"/Font")
        _group_check(
            self.static
            and self.incoming[stream.objgen] == 1
            and isinstance(written[b"/Resources"], dict)
            and (
                res.get(b"/ProcSet") == [b"/PDF", b"/Text"]
                or space
                and res.get(b"/ProcSet") == [b"/PDF"]
            )
            and isinstance(fonts, dict)
            and len(fonts) == 1
            and list(stream.get("/Matrix", [1, 0, 0, 1, 0, 0])) == [1, 0, 0, 1, 0, 0]
        )
        ((name, ref),) = fonts.items()
        _group_check(re.fullmatch(rb"/[a-zA-Z0-9._+-]{1,85}", name))
        bindings = stream.Resources.get("/Font")
        _group_check(isinstance(bindings, pikepdf.Dictionary) and not bindings.is_indirect)
        _group_keys(bindings, fonts, {name})
        font = bindings.get(name.decode("ascii"))
        first, last = self._saved_font(font, ref, name, space=space)
        if not space:
            self.rgb_text.add(stream.objgen)
        return _SavedText(tuple(stream.BBox), name, first, last, space=space)

    def _paint_state(self, obj, entry):
        raw = _group_dict(obj, entry, self.raw)
        keys = {
            b"/Type",
            b"/BM",
            b"/SMask",
            b"/OP",
            b"/op",
            b"/OPM",
            b"/CA",
            b"/ca",
            b"/SA",
            b"/AIS",
        }
        _group_keys(obj, raw, keys)
        for key, value in (("/Type", b"ExtGState"), ("/BM", b"Normal"), ("/SMask", b"None")):
            if key in obj:
                _group_check(raw[key.encode()] == b"/" + value and _name_or_none(obj[key]) == value)
        for key in ("/OP", "/op", "/AIS", "/SA"):
            if key in obj:
                _group_check(raw[key.encode()] is _RAW_OTHER and isinstance(obj[key], bool))
                if key == "/AIS":
                    _group_check(not obj[key], "unsupported grouped alpha source")
                elif key != "/SA" and obj[key]:
                    _group_check(self.static, _OVERPRINT)
        for key in ("/CA", "/ca", "/OPM"):
            if key in obj:
                token = raw[key.encode()]
                _group_check(isinstance(token, _RawNumber) and token.length <= 10)
                _group_check(
                    _integer(obj[key]) in (0, 1) if key == "/OPM" else _number(obj[key]) == 1
                )

        # Enabled states require the complete explicit opaque declaration
        # and a corresponding, fully specified state for the white fill.
        if raw.keys() == keys and obj.SA:
            return obj.OP, obj.op, obj.OPM
        return None

    def _spot(self, space, entry):
        """One private Separation with a direct linear four-channel tint transform."""
        _group_check(
            isinstance(space, pikepdf.Array)
            and space.is_indirect
            and len(space) == 4
            and _strict_ref_pair(entry) == space.objgen
            and self.incoming[space.objgen] == 1
        )
        raw = self.spaced_inks.pop(space.objgen, None)
        if raw is None:
            raw = self.raw.value_at(space.objgen)
        _group_check(
            isinstance(raw, list)
            and len(raw) == 4
            and raw[0] == b"/Separation"
            and raw[2] == b"/DeviceCMYK"
            and isinstance(raw[1], bytes)
            and 2 <= len(raw[1]) <= 128
            and raw[1] not in (b"/All", b"/None")
            and isinstance(raw[3], dict)
        )
        # The static walk already matched all direct names and bounded numbers.
        fn = space[3]
        keys = {b"/FunctionType", b"/Domain", b"/Range", b"/C0", b"/C1", b"/N"}
        _group_check(
            raw[3].keys() == keys
            and isinstance(raw[3][b"/FunctionType"], _RawNumber)
            and _integer(fn.FunctionType) == 2
            and isinstance(raw[3][b"/N"], _RawNumber)
            and fn.N == 1
        )
        for key, size in (("/Domain", 2), ("/Range", 8), ("/C0", 4), ("/C1", 4)):
            tokens = raw[3][key.encode()]
            _group_check(
                isinstance(tokens, list)
                and len(tokens) == size
                and all(isinstance(t, _RawNumber) for t in tokens)
                and all(0 <= v <= 1 for v in fn[key])
            )
        _group_check(tuple(fn.Domain) == (0, 1) and tuple(fn.Range) == (0, 1) * 4)

    def _paint(self, resources, written, profile):
        raw = _group_dict(resources, written.get(b"/Resources"), self.raw)
        _group_keys(resources, raw, {b"/ColorSpace", b"/ExtGState"})
        spaces = resources.get("/ColorSpace")
        colors = _group_dict(spaces, raw.get(b"/ColorSpace"), self.raw)
        _group_check(len(colors) == len(spaces) == 1)
        key, space = next(iter(spaces.items()))
        ink = _group_ink(key)
        process = profile == b"/DeviceCMYK"
        if process:
            _group_check(not resources.is_indirect and not spaces.is_indirect)
            self._spot(space, colors.get(ink))
        elif profile is not None:
            _group_check(self._profile(space, colors.get(ink)) == profile)
        else:
            # Outside groups identify the ICCBased declaration and retain
            # its bytes without imposing a new profile decode on the page.
            local = self._profile_stream(space, colors.get(ink))
            _group_check(_integer(local.get("/N")) == 3)
        names = {}
        enabled = False
        if "/ExtGState" in resources:
            states = resources.ExtGState
            entries = _group_dict(states, raw[b"/ExtGState"], self.raw)
            _group_check(len(entries) == len(states) <= 16)
            for key, obj in states.items():
                name = _pdf_name_key_bytes(key)
                _group_check(2 <= len(name) <= 86)
                names[name] = self._paint_state(obj, entries.get(name))
                enabled |= obj.get("/OP") is True or obj.get("/op") is True
        if process:
            _group_check(not enabled, _OVERPRINT)
            return _GroupPaint(ink, names, components=1)
        outline = None
        if enabled:
            _group_check(
                len(names) == 2 and set(names.values()) == {(False, False, 1), (True, True, 0)},
                _OVERPRINT,
            )
            by_state = {state: name for name, state in names.items()}
            outline = ink, by_state[False, False, 1], by_state[True, True, 0]
        return _GroupPaint(ink, names, outline)

    def buttons(self, field, members, different):
        """Check written declarations only after exact page/tree membership."""
        if any(w.generated is not None for w in members.values()):
            self.unchecked(field, members, different)
            return
        failure = "inconsistent field widget ownership"
        parent = self.raw.dict_at(field.objgen)
        kids = parent.get(b"/Kids")
        if isinstance(kids, tuple) and kids == field.Kids.objgen:
            kids = self.raw.value_at(kids)
        if (
            parent.get(b"/FT") != b"/Btn"
            or _name_or_none(field.get("/FT")) != b"Btn"
            or kids != [child.objgen for child in field.Kids]
        ):
            raise EngineFailure(FailureKind.FORMAT, failure)
        off = parent.get(b"/V") == b"/Off" and _name_or_none(field.get("/V")) == b"Off"
        # With no value or default anywhere, every sibling must still
        # explicitly select its own verified normal Off stream below.
        absent = (
            self.static and different and not (parent.keys() & {b"/Parent", b"/V", b"/DV", b"/Opt"})
        )
        if different and (
            not (off or absent) or len({w.checkbox_on for w in members.values()}) != len(members)
        ):
            raise EngineFailure(FailureKind.FORMAT, "incompatible checkbox states")
        for child in field.Kids:
            self.work -= 1
            member = members[child.objgen]
            on = member.checkbox_on
            path = (b"/AP", b"/N", on) if off and on and b" " in on else ()
            written = self.raw.value_at(
                child.objgen, off_path=self.static_off_paths.get(child.objgen, path)
            )
            if (
                self.work < 0
                or not isinstance(written, dict)
                or written.get(b"/Parent") != field.objgen
                or written.get(b"/Subtype") != b"/Widget"
                or written.keys() & {b"/Kids", b"/T", b"/DV", b"/Opt", b"/TI", b"/I"}
            ):
                raise EngineFailure(FailureKind.FORMAT, failure)
            for key in ("/A", "/AA"):
                if key.encode() in written and not (key == "/A" and child.objgen in self.clicks):
                    raise EngineFailure(FailureKind.FORMAT, f"{failure} (widget {key} entry)")
            if not _repeated_button_entries(field, parent, child, written):
                raise EngineFailure(FailureKind.FORMAT, failure)
            if different:
                self._off(child, written, member)

    def off_containers(self, pages):
        """Check written membership once, including indirect arrays and hidden entries."""
        root = self.pdf.Root
        form = root.AcroForm
        catalog = self.raw.dict_at(root.objgen)
        written = _unwrap_dict(catalog.get(b"/AcroForm"), form, self.raw)
        _off_keys(form, written, {k.encode() for k in self.form_keys or _FORM_KEYS})
        roots = _off_array(self.raw, written.get(b"/Fields"), form.Fields)
        _off_check([_strict_ref_pair(r) for r in roots] == [f.objgen for f in form.Fields])
        owners = {w.owner for p in pages for w in p.widgets if w.generated is not None}
        _off_check(owners <= set(roots))
        for plan in pages:
            affected = [w for w in plan.widgets if w.owner in owners]
            if not affected:
                continue
            page = self.pdf.get_object(plan.page)
            annots = _off_array(self.raw, self.raw.dict_at(plan.page).get(b"/Annots"), page.Annots)
            _off_check(all(_strict_ref_pair(annots[w.index]) == w.widget for w in affected))

    def unchecked(self, field, members, different):
        """A top-level button and every sibling must independently agree on Off."""
        if different:
            _off_check(
                len({w.checkbox_on for w in members.values()}) == len(members),
                "incompatible checkbox states",
            )
        merged = field.objgen in members
        if merged:
            on = members[field.objgen].checkbox_on
            path = self.static_off_paths.get(field.objgen, (b"/AP", b"/N", on))
            parent = self.raw.value_at(field.objgen, off_path=path)
            _off_keys(field, parent, _OFF_FIELD | _OFF_WIDGET, clicks=self.clicks)
            children = (field,)
        else:
            parent = self.raw.dict_at(field.objgen)
            _off_keys(field, parent, _OFF_FIELD | {b"/Kids"})
            children = field.Kids
            kids = _off_array(self.raw, parent.get(b"/Kids"), children)
            _off_check([_strict_ref_pair(k) for k in kids] == [child.objgen for child in children])
        _off_check(
            parent.get(b"/FT") == b"/Btn"
            and _name_or_none(field.get("/FT")) == b"Btn"
            and b"/T" in parent
        )
        if b"/Ff" in parent:
            n = parent[b"/Ff"]
            _off_check(
                isinstance(n, _RawNumber) and n.length <= 10 and _integer(field.Ff) in range(8)
            )
        for key in ("/V", "/DV"):
            if key in field:
                _off_check(parent[key.encode()] == b"/Off" and _name_or_none(field[key]) == b"Off")
        for child in children:
            self.work -= 1
            _off_check(self.work >= 0)
            member = members[child.objgen]
            written = parent
            if not merged:
                path = self.static_off_paths.get(child.objgen, (b"/AP", b"/N", member.checkbox_on))
                written = self.raw.value_at(child.objgen, off_path=path)
                _off_keys(
                    child,
                    written,
                    _OFF_WIDGET | {b"/Parent", b"/FT", b"/Ff", b"/V"},
                    clicks=self.clicks,
                )
                _off_check(
                    _strict_ref_pair(written.get(b"/Parent")) == field.objgen
                    and _repeated_button_entries(field, parent, child, written)
                )
            _off_check(
                written.get(b"/Subtype") == b"/Widget"
                and written.get(b"/Type", b"/Annot") == b"/Annot"
                and isinstance(written.get(b"/F"), _RawNumber)
                and _integer(child.F) in (4, 68)
            )
            if "/P" in child:
                _off_check(_strict_ref_pair(written[b"/P"]) == child.P.objgen)
            if member.generated is not None:
                _off_decoration(child, written, self.raw, member.generated)
                if self.static:
                    # The float view alone can hide a finer decimal in the input.
                    _off_check(
                        b"/BS" not in written
                        and _integer(child.F) == 4
                        and _integer(field.get("/Ff", 0)) == 0
                        and tuple(child.Rect)
                        == tuple(Decimal(str(v)) for v in member.generated.rect)
                        and isinstance(written.get(b"/AP"), dict)
                        and isinstance(written[b"/AP"].get(b"/N"), dict)
                    )
            self._off(child, written, member)

    def _other_bindings(self, ap, raw_ap, on):
        _off_keys(ap, raw_ap, {b"/N", b"/D", b"/R"})
        # A hidden null or dangling reference is damage. Check only
        # bindings here. No alternate drawing supplies the normal state.
        for key in ("/D", "/R"):
            if key not in ap:
                continue
            entry, obj = raw_ap[key.encode()], ap[key]
            if self.static:
                _off_check(
                    isinstance(entry, dict)
                    and 1 <= len(entry) <= 2
                    and entry.keys() <= {b"/Off", b"/" + on}
                    and isinstance(obj, pikepdf.Dictionary)
                    and len({v.objgen for _, v in obj.items() if isinstance(v, pikepdf.Stream)})
                    == len(entry)
                )
            if isinstance(obj, pikepdf.Stream):
                _off_check(_strict_ref_pair(entry) == obj.objgen)
                continue
            _off_check(isinstance(obj, pikepdf.Dictionary))
            entries = _unwrap_dict(entry, obj, self.raw)
            _off_check(isinstance(entries, dict) and len(entries) == len(obj))
            self.work -= len(entries)
            _off_check(self.work >= 0)
            for name, stream in obj.items():
                raw_key = _static_key(name) if self.static else _pdf_name_key_bytes(name)
                _off_check(
                    isinstance(stream, pikepdf.Stream)
                    and _strict_ref_pair(entries.get(raw_key)) == stream.objgen
                )

    def _off(self, child, written, member, *, bindings_only=False):
        failure = "incompatible checkbox states"
        ap = child.get("/AP")
        if not isinstance(ap, pikepdf.Dictionary) or not isinstance(
            ap.get("/N"), pikepdf.Dictionary
        ):
            raise EngineFailure(FailureKind.FORMAT, failure)
        raw_ap = _unwrap_dict(written.get(b"/AP"), ap, self.raw)
        states = (
            _unwrap_dict(raw_ap.get(b"/N"), ap.N, self.raw) if isinstance(raw_ap, dict) else None
        )
        expected = {b"/" + (member.checkbox_on or b""): member.on_stream}
        if member.generated is None:
            expected[b"/Off"] = member.stream
        else:
            self._other_bindings(ap, raw_ap, member.checkbox_on)
        if (
            written.get(b"/AS") != b"/Off"
            or _name_or_none(child.get("/AS")) != b"Off"
            or not member.checkbox_on
            or member.on_stream is None
            or member.on_stream == member.stream
            or states != expected
            or len(ap.N) != len(expected)
        ):
            raise EngineFailure(FailureKind.FORMAT, failure)
        for key, stream in ap.N.items():
            raw_key = _static_key(key) if self.static else _pdf_name_key_bytes(key)
            if not isinstance(stream, pikepdf.Stream) or states.get(raw_key) != stream.objgen:
                raise EngineFailure(FailureKind.FORMAT, failure)
            if member.generated is not None:
                _off_check(_strict_ref_pair(states[raw_key]) == stream.objgen)
                _off_keys(
                    stream,
                    self.raw.dict_at(stream.objgen),
                    {
                        b"/Type",
                        b"/Subtype",
                        b"/FormType",
                        b"/BBox",
                        b"/Matrix",
                        b"/Resources",
                        b"/Length",
                        b"/Filter",
                        b"/DecodeParms",
                    },
                )
            if not bindings_only:
                # The selected stream is also checked against the page plan.
                self.form(stream)

    def draw_off(self, art):
        self.remaining -= len(art.data)
        _off_check(self.remaining >= 0, "excessive generated checkbox content")
        if self.static:
            self.check(art.data, None)
            return None
        form = self.pdf.make_stream(art.data)
        form.Type = pikepdf.Name.XObject
        form.Subtype = pikepdf.Name.Form
        form.Resources = pikepdf.Dictionary()
        form.BBox = pikepdf.Array([0, 0, *art.size])
        self.check(art.data, form.Resources, form=form)
        return form

    def _colorless(self, widget, written):
        """Both explicit colors must be empty. Neither width nor style proves absence of ink."""
        failure = "unverified colorless text decoration"

        def private(key):
            value = widget.get(key)
            entry = written.get(key.encode())
            # The complete static walk counted raw edges, even from unused
            # objects, and matched every reference to its resolved target.
            _static_check(
                isinstance(value, pikepdf.Dictionary)
                and (
                    isinstance(entry, dict)
                    and not value.is_indirect
                    or isinstance(entry, tuple)
                    and _strict_ref_pair(entry) == value.objgen
                    and self.incoming[value.objgen] == 1
                ),
                failure,
            )
            entries = _unwrap_dict(entry, value, self.raw)
            _static_check(
                isinstance(entries, dict)
                and entries.keys() == {_static_key(k) for k in value.keys()},
                failure,
            )
            return entries

        bs = private("/BS")
        mk = private("/MK")
        _static_check(
            bs.keys() == {b"/S", b"/W"}
            and bs[b"/S"] == b"/S"
            and widget.BS.S == pikepdf.Name.S
            and 1 <= _static_integer(widget.BS, bs, "/W") <= 4
            and mk == {b"/BC": [], b"/BG": []}
            and all(
                isinstance(color, pikepdf.Array) and not color.is_indirect and not len(color)
                for color in (widget.MK.BC, widget.MK.BG)
            ),
            failure,
        )

    def blank_text(self, widget, owner, *, marker_slot=None, grouped_screen=False):
        """Check the original dictionaries, even values shadowed by a nearer field.

        _flat_tree already checked the complete, bounded, indirect parent
        chain. Shared ancestors need checking only once.
        """
        marker = marker_slot is not None
        if marker:
            # The field walk resolved the type before planning any artwork.
            # Check shadowed values below, once per original declaration.
            _static_check(
                self.fields[widget.objgen][0] == pikepdf.Name.Tx,
                "expected a text field for a static marker",
            )
        if not self.blank_nodes:
            root = self.pdf.Root
            form = root.AcroForm
            if self.form_keys is None:
                catalog = self.raw.dict_at(root.objgen)
                written = _unwrap_dict(catalog.get(b"/AcroForm"), form, self.raw)
                _blank_keys(form, written, _FORM_KEYS)
            else:
                _blank_defaults(form, self.form_keys)
            if "/DR" in form and not isinstance(form.DR, pikepdf.Dictionary):
                raise EngineFailure(FailureKind.FORMAT, "invalid default resources")
        node = widget
        while node.objgen not in self.blank_nodes:
            self.work -= 1
            if self.work < 0:
                raise EngineFailure(FailureKind.FORMAT, "excessive blank text declarations")
            written = self.raw.dict_at(node.objgen)
            if node is widget:
                if (b"/AP" in written) != marker or written.get(b"/Type", b"/Annot") != b"/Annot":
                    detail = (
                        "expected a widget with a text marker"
                        if marker
                        else "expected a widget without /AP"
                    )
                    raise EngineFailure(FailureKind.FORMAT, detail)
                keys = _BLANK_WIDGET | _BLANK_FIELD if node.objgen == owner else _BLANK_WIDGET
            else:
                keys = _BLANK_FIELD | {"/Kids"}
            static = marker or widget.objgen in self.static_blanks
            if static:
                if node is widget:
                    # The static field walk checked separate widgets against
                    # their owners. Still apply every blank restriction here.
                    keys = keys | {"/DR", "/FT", "/Ff", "/Q"}
                    if widget.objgen in self.clicks:
                        keys |= {"/A"}
                    if marker:
                        keys = keys | {"/AP"}
                    if widget.objgen in self.empty_siblings:
                        keys |= {"/V", "/M"}
                # The static plan already checked event ownership,
                # redundant print flags, labels and effective comb length.
                keys = keys | {"/TU", "/AA", "/DA", "/F"}
                if node is widget and self.tags is not None and widget.objgen in self.tags.mcids:
                    keys = keys | {"/StructParent"}
            colorless = (
                static and node is widget and (not marker or grouped_screen) and b"/BS" in written
            )
            _blank_keys(node, written, keys | {"/BS"} if colorless else keys)
            if colorless:
                self._colorless(node, written)
            elif "/MK" in node and (
                not isinstance(node.MK, pikepdf.Dictionary)
                or len(node.MK)
                or _unwrap_dict(written[b"/MK"], node.MK, self.raw) != {}
            ):
                raise EngineFailure(FailureKind.FORMAT, "decorated blank text widget")
            flags = _integer(node.get("/Ff", 0))
            if (
                written.get(b"/FT", b"/Tx") != b"/Tx"
                or flags is None
                or flags & ~(_BLANK_FLAGS | (1 << 24 if static else 0))
                or (_integer(node.get("/MaxLen", 1)) or 0) <= 0
                or ("/T" in node and not isinstance(node.T, pikepdf.String))
                or not _empty_text_values(node)
            ):
                detail = "unverified empty text or default"
                if marker_slot is not None:
                    page, index = marker_slot
                    detail += f" for marker at input page {page}, annotation {index}"
                raise EngineFailure(FailureKind.FORMAT, detail)
            self.blank_nodes.add(node.objgen)
            if "/Parent" not in node:
                break
            node = node.Parent

    def page(self, page, resources, *, placing=False, saved=None, hairlines=False):
        # A null nearer the page stops PDFium's lookup. QPDF skips
        # it, so copying the latter's inherited dictionary could reveal
        # a drawing the original page never made.
        written = self.raw.dict_at(page.objgen)
        profile = None
        if saved is not None or (placing and (b"/Group" in written or "/Group" in page)):
            profile = self._group(page, written)
        _check_written_contents(written, page, self.raw)
        raw_res = _raw_top(page, resources, self.raw, reject_null=True).raw_res
        if profile == b"/DeviceCMYK":
            _group_check(
                hairlines and not saved and isinstance(written.get(b"/Resources"), dict),
                "unverified process colour placements",
            )
            self.cmyk_pages.append(self.page_refs[page.objgen])
        if hairlines and b"/ColorSpace" in raw_res:
            spaces = resources.get("/ColorSpace")
            _off_check(isinstance(spaces, pikepdf.Dictionary))
            entries = _unwrap_dict(raw_res[b"/ColorSpace"], spaces, self.raw)
            _off_check(
                isinstance(entries, dict)
                and not entries.keys() & {b"/DefaultGray", b"/DefaultRGB", b"/DefaultCMYK"},
                "unsupported colour space defaults",
            )
            if profile == b"/DeviceCMYK":
                _group_check(not spaces.is_indirect and len(entries) == len(spaces) <= 64)
                for key, space in spaces.items():
                    self._spot(space, entries.get(_group_ink(key)))
        group, xobjects = _raw_group(raw_res, resources, self.raw)
        if profile == b"/DeviceCMYK" and group is not None:
            _group_check(isinstance(raw_res[b"/XObject"], dict))
        if group is not None:
            if not isinstance(group, dict) or not isinstance(xobjects, pikepdf.Dictionary):
                raise EngineFailure(FailureKind.FORMAT, "invalid XObject resources")
            for key, obj in xobjects.items():
                if (
                    not isinstance(obj, pikepdf.Stream)
                    or group.get(_pdf_name_key_bytes(key)) != obj.objgen
                ):
                    raise EngineFailure(FailureKind.FORMAT, "unverified XObject binding")
        contents = page.get("/Contents")
        if contents is None:
            streams = ()
        elif isinstance(contents, pikepdf.Array):
            streams = contents
        else:
            streams = (contents,)
        if len(streams) > 4096:
            raise EngineFailure(FailureKind.FORMAT, "too many page streams")
        # PDFium puts a space between streams. A comment without a final
        # newline can swallow the beginning of the next stream.
        data = b" ".join(self.read(s) for s in streams)
        if len(data) > 8 * 1024 * 1024:
            raise EngineFailure(FailureKind.FORMAT, "excessive page content")
        self.check(
            data,
            resources,
            page_ref=page.objgen,
            raw_res=raw_res,
            page_profile=profile,
            saved=saved,
        )
        return streams, profile

    def read(self, stream, *, marker=False, text=False):
        if not isinstance(stream, pikepdf.Stream):
            raise EngineFailure(FailureKind.FORMAT, "invalid content stream")
        _check_decode_refs(stream, self.raw)
        limit = 256 if marker else 65536 if text else 8 * 1024 * 1024
        data, _, _ = _stream_under_bound(
            stream, min(limit, self.remaining), self.filters, complete=marker or text
        )
        if data is None or any(
            byte in data and _outside_strings(data, byte) for byte in (0x0B, 0x80, 0xFF)
        ):
            raise EngineFailure(FailureKind.FORMAT, "unsupported or excessive content stream")
        self.remaining -= len(data)
        return data

    def form(self, stream, *, appearance=None, page_group=None, screen_marker=False) -> int:
        if stream.objgen in self.active or len(self.active) >= 16:
            raise EngineFailure(FailureKind.FORMAT, "cyclic or excessive Form nesting")
        # Only a direct page call can use the page group permission.
        # Descendants and placements have their own cache entries.
        cache_key = (stream.objgen, appearance, page_group, screen_marker)
        if cache_key in self.heights:
            height = self.heights[cache_key]
            if len(self.active) + height > 16:
                raise EngineFailure(FailureKind.FORMAT, "excessive shared Form nesting")
            return height
        grouped = page_group is not None and b"/Group" in self.raw.dict_at(stream.objgen)
        empty = grouped and page_group != b"/DeviceCMYK"
        if (
            stream.get("/Subtype") != pikepdf.Name.Form
            or _integer(stream.get("/FormType", 1)) != 1
            or stream.get("/Type", pikepdf.Name.XObject) != pikepdf.Name.XObject
            or any(k in stream for k in ("/OC", "/Ref", "/StructParent", "/StructParents", "/OPI"))
            or ("/Group" in stream and not grouped)
            or not isinstance(stream.get("/BBox"), pikepdf.Array)
            or not _numbers(stream.BBox, 4)
            or (
                "/Matrix" in stream
                and (not isinstance(stream.Matrix, pikepdf.Array) or not _numbers(stream.Matrix, 6))
            )
        ):
            raise EngineFailure(FailureKind.FORMAT, "unsupported Form XObject")
        paint = None
        marker = False
        resources = stream.get("/Resources")
        if grouped or appearance is not None:
            written = self.raw.dict_at(stream.objgen)
            allowed = {
                b"/Type",
                b"/Subtype",
                b"/FormType",
                b"/BBox",
                b"/Matrix",
                b"/Resources",
                b"/Filter",
                b"/Length",
            }
            if grouped:
                _group_check(page_group != b"/DeviceRGB")
                allowed.add(b"/Group")
                _group_check(self._group(stream, written) == page_group)
                if page_group == b"/DeviceCMYK":
                    # Original page artwork only. Require a local, opaque
                    # spot path. No placement can reuse this permission.
                    _group_check(not self.active and self.incoming[stream.objgen] == 1)
                    paint = self._paint(resources, written, page_group)
                else:
                    res = _group_dict(resources, written.get(b"/Resources"), self.raw)
                    _group_check(not res and not len(resources))
            elif appearance == b"/DeviceRGB":
                res = _group_dict(resources, written.get(b"/Resources"), self.raw)
                paint = self._rgb_paint(stream, written, res)
            elif self.static and isinstance(resources, pikepdf.Dictionary) and not len(resources):
                _group_check(not _group_dict(resources, written.get(b"/Resources"), self.raw))
                marker = True
            elif (
                self.static
                and isinstance(appearance, tuple)
                and written.get(b"/Resources") == {b"/ProcSet": [b"/PDF"]}
            ):
                # Reuse the exclusive marker proof on input and on reopen.
                # Its complete program cannot paint or invoke a child Form.
                self.marker_stream(stream, saved=True, form_type=True)
                self.markers.add(stream.objgen)
                return 1
            else:
                paint = self._paint(resources, written, appearance)
            _group_keys(stream, written, allowed)
            if screen_marker:
                _group_check(0 < _static_integer(stream, written, "/Length") <= 4096)
            _group_check(
                written.get(b"/Subtype") == b"/Form"
                and written.get(b"/Type", b"/XObject") == b"/XObject"
            )
            for key in (b"/BBox", b"/Matrix"):
                if key in written:
                    _group_check(
                        isinstance(written[key], list)
                        and all(isinstance(v, _RawNumber) and v.length <= 32 for v in written[key])
                    )
        self.active.add(stream.objgen)
        data = self.read(stream, marker=screen_marker, text=isinstance(paint, _SavedText))
        if isinstance(paint, _GroupPaint) and paint.outline is not None:
            _group_check(_outline(data, stream) == paint.outline, _OVERPRINT)
            self.outlines.add(stream.objgen)
        elif self.static and appearance is None and (shape := _outline(data, stream)):
            # An optional classification only. Unrelated ungrouped artwork
            # still goes through the full ordinary content walk below.
            with suppress(EngineFailure):
                local = self._paint(resources, self.raw.dict_at(stream.objgen), None)
                if local.outline == shape:
                    self.outlines.add(stream.objgen)
        if self.static and _text_marker(data):
            self.empty_streams.add(stream.objgen)
        if isinstance(paint, _SavedText):
            _group_check(paint.bounded(data))
        elif appearance == b"/DeviceRGB" and stream.objgen in self.empty_streams:
            marker = True
            paint = None
        if screen_marker:
            _group_check(marker, "unsupported screen-only group artwork")
        if marker:
            _group_check(stream.objgen in self.empty_streams)
            self.markers.add(stream.objgen)
        height = 1 + self.check(data, resources, form=stream, paint=paint, empty=empty)
        self.active.remove(stream.objgen)
        self.heights[cache_key] = height
        return height

    def _text_envelope(self, stream, typed, *, form_type, failure):
        """Check storage before reading a private marker or a single space."""
        _static_check(
            isinstance(stream, pikepdf.Stream) and self.incoming[stream.objgen] == 1, failure
        )
        written = self.raw.dict_at(stream.objgen)
        allowed = {b"/BBox", b"/Matrix", b"/Length", b"/Filter", b"/Resources", b"/Type"}
        if form_type:
            allowed.add(b"/FormType")
            if b"/FormType" in written:
                _static_check(_static_integer(stream, written, "/FormType") == 1, failure)
        if typed:
            allowed.add(b"/Subtype")
            _static_check(written.get(b"/Subtype") == b"/Form", failure)
        _static_check(
            written.keys() <= allowed
            and written.get(b"/Type", b"/XObject") == b"/XObject"
            and written.get(b"/Filter", b"/FlateDecode") in (b"/FlateDecode", [b"/FlateDecode"])
            and 0 < _static_integer(stream, written, "/Length") <= 4096,
            failure,
        )
        for key, count in ((b"/BBox", 4), (b"/Matrix", 6)):
            if key == b"/Matrix" and key not in written:
                continue
            nums = written.get(key)
            _static_check(
                isinstance(nums, list)
                and len(nums) == count
                and all(isinstance(v, _RawNumber) and v.length <= 32 for v in nums)
                and _numbers(stream[key.decode()], count),
                failure,
            )
        return written

    def space_stream(self, stream, *, typed):
        error = "unverified saved space drawing"
        written = self._text_envelope(stream, typed, form_type=typed, failure=error)
        res = written.get(b"/Resources")
        _static_check(
            isinstance(res, dict)
            and isinstance(stream.get("/Resources"), pikepdf.Dictionary)
            and not stream.Resources.is_indirect,
            error,
        )
        _group_keys(stream.Resources, res, {b"/Font", b"/ProcSet"})
        paint = self._text_paint(stream, written, res, space=True)
        data = self.read(stream, marker=True)
        _static_check(paint.bounded(data), error)
        self.check(data, stream.Resources, form=stream, paint=paint)
        return paint

    def space_widget(self, widget, stream, typed):
        """Keep the saved paint binding separate from removable editing defaults."""
        error = "ambiguous saved space resources or value"
        owner = widget.Parent
        _static_check(
            _integer(widget.get("/F")) == 4
            and not _static_keys(widget) & {"/V", "/DV", "/A", "/AA", "/AS", "/Border", "/BS"}
            and (
                "/MK" not in widget
                or isinstance(widget.MK, pikepdf.Dictionary)
                and not _static_keys(widget.MK)
            )
            and (typed or "/DR" in widget),
            error,
        )
        paint = self.space_stream(stream, typed=typed)
        key = paint.name.decode("ascii")
        font = stream.Resources.Font[key]
        for node in (owner, widget):
            _, face, size, colour = _text_declaration(node.get("/DA"))
            _static_check(
                not node.DA.is_indirect
                and face == key
                and colour == (0.0,)
                and (size == paint.size or node is owner and size == 0),
                error,
            )
        local = widget.get("/DR", pikepdf.Dictionary()).get("/Font", pikepdf.Dictionary())
        defaults = self.pdf.Root.AcroForm.get("/DR")
        _static_check(
            key not in _static_keys(local)
            and isinstance(defaults, pikepdf.Dictionary)
            and isinstance(defaults.get("/Font"), pikepdf.Dictionary)
            and isinstance(defaults.Font.get(key), pikepdf.Dictionary)
            and defaults.Font[key].objgen == font.objgen
            and self.space_fonts.setdefault(owner.objgen, font.objgen) == font.objgen,
            error,
        )
        self.font_uses[font.objgen] += 1

    def verify_space_fonts(self):
        # One global editing binding, one per selection and any verified
        # unused bindings on private markers. Include dormant incoming edges.
        for ref in set(self.space_fonts.values()):
            _static_check(
                self.incoming[ref] == 1 + self.font_uses[ref],
                "unaccounted saved space font references",
            )

    def marker_stream(self, stream, *, saved, form_type=False):
        """One exclusive, bounded marker. Its unused resources survive intact."""
        failure = "unverified static text marker"
        written = self._text_envelope(stream, saved, form_type=form_type, failure=failure)
        resources = written.get(b"/Resources")
        _static_check(
            isinstance(resources, dict)
            and resources.keys() <= {b"/Font", b"/ProcSet"}
            and resources.get(b"/ProcSet", [b"/PDF"]) == [b"/PDF"],
            failure,
        )
        fonts = resources.get(b"/Font", {})
        _static_check(isinstance(fonts, dict) and len(fonts) <= 16, failure)
        for binding in fonts.values():
            ref = _strict_ref_pair(binding)
            font = self.pdf.get_object(ref)
            _static_check(
                isinstance(font, pikepdf.Dictionary)
                and font.get("/Type") == pikepdf.Name.Font
                and _name_or_none(font.get("/Subtype")) in (b"Type1", b"TrueType"),
                failure,
            )
            self.font_uses[ref] += 1
        data = self.read(stream, marker=True)
        _static_check(_text_marker(data), failure)
        self.check(data, stream.Resources, form=stream)
        if not saved:
            self.encodings.bindings(resources, retained=True)

    def _single_normal(self, annot, stream):
        """One direct normal binding, with no alternate artwork or state table."""
        ap = self.raw.dict_at(annot.objgen).get(b"/AP")
        return (
            isinstance(ap, dict)
            and ap.keys() == {b"/N"}
            and _strict_ref_pair(ap[b"/N"]) == stream.objgen
        )

    def appearance(self, annot, placement, profile, page_index):
        """Resolve a saved Form, compatible frame, direct stroke or verified omission."""
        if placement.generated is not None:
            _off_check(
                profile is None or self.static and profile == b"/DeviceCMYK",
                "generated checkbox on a transparency group page",
            )
            return self.draw_off(placement.generated), False
        if placement.artwork is None:
            self.blank_text(annot, placement.owner)
            return None, False
        _group_check(profile != b"/DeviceCMYK", "saved artwork on a process colour page")
        stream = _selected_appearance(annot)
        if not isinstance(stream, pikepdf.Stream) or stream.objgen != placement.stream:
            raise EngineFailure(
                FailureKind.FORMAT,
                f"unverified selected normal stream at input page {page_index}, "
                f"annotation {placement.index}",
            )
        slot = page_index, placement.index
        if placement.owner in self.space_owners:
            _static_check(
                self.static and profile is None and self._single_normal(annot, stream),
                "ambiguous saved space binding",
            )
            typed = b"/Subtype" in self.raw.dict_at(stream.objgen)
            try:
                self.space_widget(annot, stream, typed)
            except EngineFailure as exc:
                if exc.detail != "unverified page transparency group":
                    raise
                raise EngineFailure(FailureKind.FORMAT, "unverified saved space drawing") from exc
            return stream, not typed
        if placement.overlapping:
            written = self.raw.dict_at(annot.objgen)
            _static_check(
                self.static
                and profile is None
                and placement.owner == annot.objgen
                and written.get(b"/FT") == b"/Tx"
                and _static_integer(annot, written, "/F") == 4
                and not written.keys() & {b"/A", b"/AA", b"/V", b"/DV", b"/Parent", b"/AS"}
                and self._single_normal(annot, stream),
                "unverified overlapping text markers",
            )
            self.blank_text(annot, placement.owner, marker_slot=slot)
            self.marker_stream(stream, saved=True, form_type=True)
            return stream, False
        if self.static and b"/Subtype" not in self.raw.dict_at(stream.objgen):
            # A marker is still a placement. Never omit its logical position
            # or reinterpret arbitrary untyped content as a drawing.
            _static_check(
                annot.objgen not in self.empty_siblings
                and profile is None
                and self._single_normal(annot, stream),
                "ambiguous static marker binding",
            )
            self.blank_text(annot, placement.owner, marker_slot=slot)
            self.marker_stream(stream, saved=False)
            return stream, True
        if annot.objgen in self.empty_siblings:
            # A zero-byte Form keeps its original call. A whitespace program,
            # alternate view or shared stream is not evidence of this case.
            written = self.raw.dict_at(stream.objgen)
            _static_check(
                profile is None
                and self._single_normal(annot, stream)
                and self.incoming[stream.objgen] == 1
                and written.keys() <= {b"/Type", b"/Subtype", b"/BBox", b"/Resources", b"/Length"}
                and written.get(b"/Subtype") == b"/Form"
                and isinstance(resources := written.get(b"/Resources"), dict)
                and (
                    not resources
                    or self.encodings.sibling(resources, self.raw.dict_at(annot.objgen).get(b"/DR"))
                )
                and _static_integer(stream, written, "/Length") == 0
                and stream.read_raw_bytes() == b"",
                "unverified empty sibling appearance",
            )
            self.form(stream)
            self.blank_text(annot, placement.owner, marker_slot=slot)
            return stream, False
        grouped_screen = placement.screen_only and profile is not None
        self.form(stream, appearance=profile, screen_marker=grouped_screen)
        if stream.objgen in self.rgb_text:
            ft, flags, _, _ = self.fields[placement.owner]
            _group_check(
                (ft == pikepdf.Name.Tx or ft == pikepdf.Name.Ch and flags & (1 << 17))
                and self._single_normal(annot, stream)
            )
        icc_marker = (
            isinstance(profile, tuple) and stream.objgen in self.markers and bool(stream.Resources)
        )
        if grouped_screen or icc_marker:
            # Check this widget even if a shared marker was already parsed.
            _static_check(
                self.static and self._single_normal(annot, stream),
                "ambiguous grouped screen marker" if grouped_screen else "ambiguous ICC marker",
            )
            self.blank_text(annot, placement.owner, marker_slot=slot, grouped_screen=grouped_screen)
        elif self.static and (
            "/DR" in annot or profile == b"/DeviceRGB" and stream.objgen in self.markers
        ):
            _static_check(
                stream.objgen in self.empty_streams
                and isinstance(annot.get("/AP"), pikepdf.Dictionary)
                and _static_keys(annot.AP) == {"/N"},
                "editing resources on an unverified appearance",
            )
            self.blank_text(annot, placement.owner, marker_slot=slot)
        elif stream.objgen in self.markers:
            self.group_marker_owner(annot)
        return stream, False

    def overprint_owner(self, annot, widget, grouped):
        # A cached stream can appear at several different input slots.
        # Prove the selected Off binding at each one, including its type.
        try:
            ft, flags, _, _ = self.fields[widget.owner]
            _group_check(
                ft == pikepdf.Name.Btn
                and not flags & ((1 << 15) | (1 << 16))
                and widget.checkbox_on
                and widget.stream is not None,
                _OVERPRINT,
            )
            written = self.raw.value_at(
                annot.objgen, off_path=self.static_off_paths.get(annot.objgen, ())
            )
            # The normal placement just checked this drawing. Disclosure
            # never asks to parse an unused On program.
            self._off(annot, written, widget, bindings_only=True)
        except EngineFailure:
            if grouped:
                raise
            return False
        return True

    def placement(self, annot, widget, profile, page_index):
        """Check the selected object before copying it or freezing the page graph."""
        stream, normalize = self.appearance(annot, widget, profile, page_index)
        failure = "resolved artwork differs from the widget plan"
        if widget.artwork is None or (self.static and widget.generated is not None):
            _static_check(stream is None and not normalize, failure)
            return None, False
        _static_check(isinstance(stream, pikepdf.Stream), failure)
        if widget.generated is not None:
            _static_check(not normalize, failure)
            return stream, False
        _static_check(
            stream.objgen == widget.stream
            and normalize == (self.static and "/Subtype" not in stream),
            failure,
        )
        if not normalize:
            return stream, False
        # The checked marker must be private, but the object number must
        # still match the original selection until that copy is made.
        body = stream.read_raw_bytes()
        _static_check(len(body) == stream.Length)
        copy = self.pdf.make_stream(body)
        for key, value in stream.items():
            if key != "/Length":
                copy[key] = value
        copy.Subtype = pikepdf.Name.Form
        return copy, True

    def group_marker_owner(self, annot):
        # Validate each use even when a shared stream was already parsed.
        text = False
        for _ in range(33):
            if "/FT" in annot:
                _group_check(annot.FT == pikepdf.Name.Tx)
                text = True
            _group_check(_empty_text_values(annot))
            if "/Parent" not in annot:
                _group_check(text)
                return
            annot = annot.Parent
        _group_check(False)

    def preserved(self, annot):
        """A new page name must not satisfy a missing call in another annotation."""
        ap = annot.get("/AP", pikepdf.Dictionary())
        if not isinstance(ap, pikepdf.Dictionary) or len(ap) > 3:
            raise EngineFailure(FailureKind.FORMAT, "invalid annotation appearances")
        for value in ap.values():
            states = value.values() if isinstance(value, pikepdf.Dictionary) else (value,)
            for stream in states:
                self.work -= 1
                if self.work < 0 or not isinstance(stream, pikepdf.Stream):
                    raise EngineFailure(FailureKind.FORMAT, "unverified annotation appearance")
                self.form(stream)

    def check(
        self,
        data,
        resources,
        *,
        page_ref=None,
        raw_res=None,
        form=None,
        page_profile=None,
        saved=None,
        paint=None,
        empty=False,
    ) -> int:
        if resources is None:
            resources = pikepdf.Dictionary()
        if not isinstance(resources, pikepdf.Dictionary):
            raise EngineFailure(FailureKind.FORMAT, "invalid resource dictionary")
        spaces = resources.get("/ColorSpace", pikepdf.Dictionary())
        if not isinstance(spaces, pikepdf.Dictionary) or any(
            k in spaces for k in ("/DefaultGray", "/DefaultRGB", "/DefaultCMYK")
        ):
            raise EngineFailure(FailureKind.FORMAT, "unsupported colour space defaults")
        # A marked span can start inside a saved graphics state and
        # continue after its Q. It has no graphics state of its own.
        balance = {"q": 0, "BT": 0, "BMC": 0}
        fonts = [False]
        nested = []
        marked = set()
        states = None
        checked_states = set()
        compatibility = None
        shadings = None
        checked_shadings = set()
        # Only the planned resource names are placements on the saved
        # page. The graph digest also checks their exact calls and bytes.
        placements = {name.encode() for name in saved or ()}
        nonpainting = iter(("TL", "q", "BMC", "EMC", "Q"))
        # None outside a conflicting sequence. Inside, require a text
        # show before its own EMC, without borrowing from a nested mark.
        artifact_text = None

        def read(op, values, count):
            nonlocal states, compatibility, shadings, artifact_text
            self.work -= 1
            if (
                self.work < 0
                or op not in _OPERATORS
                or op in ("BI", "ID", "EI", "DP", "d0", "d1")
                or (compatibility is not None and op != compatibility)
                or count != len(values)
                or not _well_formed(op, values, count)
            ):
                raise EngineFailure(FailureKind.FORMAT, "unsupported graphics content")
            if artifact_text is not None:
                if op == "EMC":
                    _tag_check(artifact_text, "logical artifact without text")
                    artifact_text = None
                else:
                    _tag_check(
                        op in _TEXT_OPERATORS and op not in ("Do", "cm", "q", "Q"),
                        "non-text logical artifact",
                    )
                    if op == "TJ" and count == 1 and isinstance(values[0], pikepdf.Array):
                        self.work -= len(values[0])
                        _tag_check(self.work >= 0, "excessive artifact text")
                    try:
                        args = _operands(op, values, count)
                    except TextUnread:
                        raise EngineFailure(FailureKind.FORMAT, "invalid artifact text") from None
                    if op == "TJ":
                        artifact_text |= any(isinstance(v, bytes) and v for v in args[0])
                    elif op in ("Tj", "'", '"'):
                        artifact_text |= bool(args[-1])
            if empty:
                _group_check(op == next(nonpainting, None) and (op != "TL" or _numbers(values, 1)))
            if paint is not None:
                paint.read(op, values)
            # Never skip operators in a compatibility section. The one
            # permitted call still goes through the normal resource checks.
            if op == "BX":
                if count or form is not None or balance["BT"] or sum(balance.values()) >= 64:
                    raise EngineFailure(FailureKind.FORMAT, "unsupported compatibility section")
                compatibility = "sh"
                return
            if op == "EX":
                if count or compatibility != "EX":
                    raise EngineFailure(FailureKind.FORMAT, "unbalanced compatibility section")
                compatibility = None
                return
            screen = False
            if op == "BDC":
                props = values[1] if count == 2 else None
                if isinstance(props, pikepdf.Name):
                    named = resources.get("/Properties")
                    props = named.get(props) if isinstance(named, pikepdf.Dictionary) else None
                    screen = (
                        page_ref in self.saved_screen
                        and values[0] == pikepdf.Name.OC
                        and values[1] == pikepdf.Name.PdfactsScreen
                        and isinstance(props, pikepdf.Dictionary)
                        and props.objgen == self.layer.objgen
                    )
                if (
                    not isinstance(props, pikepdf.Dictionary)
                    or "/OC" in props
                    or not screen
                    and _looked_up(props, "/Type") in (pikepdf.Name.OCG, pikepdf.Name.OCMD)
                ):
                    raise EngineFailure(FailureKind.FORMAT, "unsupported marked content")
                if self.tags is not None and "/MCID" in props:
                    if self.tags.record_mark(
                        page_ref, values[0], values[1], props, marked, self.incoming
                    ):
                        artifact_text = False
                op = "BMC"
                count = 1
            if op in ("q", "BT", "BMC"):
                if (
                    sum(balance.values()) >= 64
                    or (
                        op == "BMC"
                        and (
                            count != 1
                            or not isinstance(values[0], pikepdf.Name)
                            or (not screen and bytes(values[0]) == b"/OC")
                        )
                    )
                    or (op == "BT" and (count or balance["BT"]))
                ):
                    raise EngineFailure(FailureKind.FORMAT, "unsupported graphics scope")
                balance[op] += 1
                if op == "q":
                    fonts.append(fonts[-1])
            elif op in ("Q", "ET", "EMC"):
                start = {"Q": "q", "ET": "BT", "EMC": "BMC"}[op]
                if count or balance[start] == 0:
                    raise EngineFailure(FailureKind.FORMAT, "unbalanced graphics scope")
                balance[start] -= 1
                if op == "Q":
                    fonts.pop()
            elif op in ("Tj", "TJ", "'", '"') and (not balance["BT"] or not fonts[-1]):
                raise EngineFailure(FailureKind.FORMAT, "text without a local font selection")
            elif op == "cm" and (count != 6 or not _numbers(values, 6)):
                raise EngineFailure(FailureKind.FORMAT, "invalid graphics transform")
            elif op in ("Do", "gs", "Tf", "cs", "CS", "sh", "scn", "SCN"):
                if (op in ("gs", "sh") and count != 1) or (
                    op == "Tf" and (count != 2 or not _numbers(values[1:], 1))
                ):
                    raise EngineFailure(FailureKind.FORMAT, "invalid resource operands")
                if op in ("SCN", "scn") and not isinstance(values[-1], pikepdf.Name):
                    return
                name = values[-1] if op in ("SCN", "scn") else values[0] if values else None
                if not isinstance(name, pikepdf.Name) or _name_bytes(name) is None:
                    raise EngineFailure(FailureKind.FORMAT, "invalid resource operand")
                if op in ("cs", "CS") and bytes(name) in (
                    b"/DeviceGray",
                    b"/DeviceRGB",
                    b"/DeviceCMYK",
                    b"/Pattern",
                ):
                    return
                category = {
                    "Do": "/XObject",
                    "gs": "/ExtGState",
                    "Tf": "/Font",
                    "cs": "/ColorSpace",
                    "CS": "/ColorSpace",
                    "sh": "/Shading",
                    "scn": "/Pattern",
                    "SCN": "/Pattern",
                }[op]
                group = resources.get(category)
                obj = group.get(name) if isinstance(group, pikepdf.Dictionary) else None
                if obj is None or category == "/Pattern":
                    raise EngineFailure(
                        FailureKind.FORMAT, "missing or unsupported resource binding"
                    )
                if op == "sh" and compatibility == "sh":
                    if bytes(name) not in checked_shadings:
                        if shadings is None and isinstance(raw_res, dict):
                            shadings = _unwrap_dict(raw_res.get(b"/Shading"), group, self.raw)
                        if (
                            not isinstance(shadings, dict)
                            or not 1 <= len(bytes(name)) - 1 <= 85
                            or not self._axial_shading(obj, shadings.get(bytes(name)))
                        ):
                            raise EngineFailure(FailureKind.FORMAT, "unverified shading binding")
                        checked_shadings.add(bytes(name))
                    compatibility = "EX"
                elif op == "Do":
                    if not isinstance(obj, pikepdf.Stream) or "/OC" in obj:
                        raise EngineFailure(FailureKind.FORMAT, "invalid XObject")
                    if obj.get("/Subtype") != pikepdf.Name.Image:
                        selected = bytes(name) in placements
                        if selected:
                            placements.remove(bytes(name))
                        if page_profile is not None and "/Group" in obj:
                            _group_check(not balance["BT"] and not selected)
                        nested.append((obj, selected))
                elif op == "Tf":
                    if not isinstance(obj, pikepdf.Dictionary) or obj.get("/Subtype") not in (
                        pikepdf.Name.Type0,
                        pikepdf.Name.Type1,
                        pikepdf.Name.MMType1,
                        pikepdf.Name.TrueType,
                    ):
                        raise EngineFailure(FailureKind.FORMAT, "unsupported font selection")
                    fonts[-1] = True
                elif op == "gs" and bytes(name) not in checked_states:
                    if states is None:
                        written = raw_res
                        if form is not None:
                            ref = self.raw.dict_at(form.objgen).get(b"/Resources")
                            written = _unwrap_dict(ref, resources, self.raw)
                        if isinstance(written, dict):
                            states = _unwrap_dict(written.get(b"/ExtGState"), group, self.raw)
                    if not isinstance(states, dict) or not self._graphics_state(
                        obj, states.get(bytes(name))
                    ):
                        raise EngineFailure(FailureKind.FORMAT, "unsupported graphics state")
                    checked_states.add(bytes(name))

        end = []
        long = []
        images = []
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            fault = _parse_content(
                self.pdf.make_stream(data),
                read,
                end_state=end,
                inline=images,
                long_flag=long,
                lookups=_PARSE_LOOKUPS | _PATTERN_LOOKUPS | {"sh", "BDC"},
            )
        if (
            fault
            or caught
            or compatibility
            or any(balance.values())
            or images
            or any(end)
            or any(long)
        ):
            raise EngineFailure(FailureKind.FORMAT, "cannot isolate existing graphics")
        if self.tags is not None and page_ref is not None:
            self.tags.verify_marks(page_ref, marked)
        _group_check(
            not placements
            and (paint is None or paint.painted)
            and (not empty or next(nonpainting, None) is None)
        )
        return max(
            (
                self.form(child, appearance=page_profile)
                if selected
                else self.form(child, page_group=page_profile)
                for child, selected in nested
            ),
            default=0,
        )

    def _axial_shading(self, obj, entry):
        """Verify the binding and resource kind. Preserve the shading verbatim."""
        if not isinstance(obj, pikepdf.Dictionary):
            return False
        written = _unwrap_dict(entry, obj, self.raw)
        if (
            not isinstance(written, dict)
            or written.keys() != {_pdf_name_key_bytes(key) for key in obj.keys()}
            or b"/OC" in written
            or _integer(obj.get("/ShadingType")) != 2
            or not isinstance(obj.get("/Coords"), pikepdf.Array)
            or not _numbers(obj.Coords, 4)
            or (
                "/Extend" in obj
                and (
                    not isinstance(obj.Extend, pikepdf.Array)
                    or len(obj.Extend) != 2
                    or not all(isinstance(v, bool) for v in obj.Extend)
                )
            )
        ):
            return False
        space = obj.get("/ColorSpace")
        function = obj.get("/Function")
        if not (
            _name_or_none(space) == b"DeviceRGB"
            or (
                isinstance(space, pikepdf.Array)
                and len(space) == 2
                and _name_or_none(space[0]) == b"ICCBased"
                and isinstance(space[1], pikepdf.Stream)
                and _integer(space[1].get("/N")) == 3
            )
        ) or not (
            isinstance(function, pikepdf.Dictionary)
            and isinstance(function.get("/Domain"), pikepdf.Array)
            and _numbers(function.Domain, 2)
        ):
            return False
        kind = _integer(function.get("/FunctionType"))
        if kind == 2:
            return _number(function.get("/N")) is not None and all(
                isinstance(function.get(k), pikepdf.Array) and _numbers(function[k], 3)
                for k in ("/C0", "/C1")
            )
        parts = function.get("/Functions")
        return (
            kind == 3
            and isinstance(parts, pikepdf.Array)
            and 1 <= len(parts) <= 64
            and isinstance(function.get("/Bounds"), pikepdf.Array)
            and _numbers(function.Bounds, len(parts) - 1)
            and isinstance(function.get("/Encode"), pikepdf.Array)
            and _numbers(function.Encode, 2 * len(parts))
            and all(
                isinstance(f, pikepdf.Stream) and _integer(f.get("/FunctionType")) == 0
                for f in parts
            )
        )

    def _graphics_state(self, obj, entry):
        if not isinstance(obj, pikepdf.Dictionary):
            return False
        written = _unwrap_dict(entry, obj, self.raw)
        if not isinstance(written, dict):
            return False
        # QPDF hides nulls and dangling references. PDFium dispatches on
        # four bytes (#271), so check the original keys including aliases.
        if any(k != b"/SMask" and k.startswith((b"/SMas", b"/Font")) for k in written):
            return False
        if b"/SMask" not in written:
            return "/SMask" not in obj and (self.tags is None or len(written) <= 64)
        return (
            len(written) <= 64
            and written.keys() == {_pdf_name_key_bytes(key) for key in obj.keys()}
            and written.get(b"/Type", b"/ExtGState") == b"/ExtGState"
            and written[b"/SMask"] == b"/None"
            and isinstance(obj.get("/SMask"), pikepdf.Name)
            and obj.SMask == pikepdf.Name("/None")
        )


def _placement_operands(annot, stream, widget: FlatWidget) -> bytes:
    """Match both rectangles in this view before encoding any page operands."""
    failure = "appearance placement differs from the widget plan"
    plan = widget.placement
    rect = _box(annot.get("/Rect"))
    if rect is None:
        raise EngineFailure(FailureKind.FORMAT, failure)
    x, y, r, t = rect
    _static_check(plan.target == (min(x, r), min(y, t), max(x, r), max(y, t)), failure)
    if stream is None:
        _static_check(plan.source is None, failure)
        return b""
    if widget.generated is not None:
        _static_check(plan.source is None and plan.target == widget.generated.rect, failure)
        operands = (1, 0, 0, 1, *plan.target[:2])
        digits = 6
    else:
        # Use the Form's own axes, including reflections and shears. A
        # shared Form still has a separate target at each annotation slot.
        box = _box(stream.get("/BBox"))
        matrix = _numbers_of(stream.Matrix) if "/Matrix" in stream else (1, 0, 0, 1, 0, 0)
        if box is None or matrix is None or len(matrix) != 6:
            raise EngineFailure(FailureKind.FORMAT, failure)
        a, b, c, d, e, f = matrix
        corners = [(u, v) for u in box[::2] for v in box[1::2]]
        xs = [a * u + c * v + e for u, v in corners]
        ys = [b * u + d * v + f for u, v in corners]
        _static_check(plan.source == (min(xs), min(ys), max(xs), max(ys)), failure)
        sx, sy, tx, ty = plan.fit()
        operands = (sx, 0, 0, sy, tx, ty)
        digits = 12
    return b" ".join(f"{n:.{digits}f}".rstrip("0").rstrip(".").encode() for n in operands)


def _flat_page(pdf, page, plan: FlatPage, syntax: _FlatContent, page_index: int, bound):
    """Plan a separate resources dictionary and annotation list for this page."""
    contents = page.get("/Contents")
    resources = _resources_of(page)[0]
    annots = page.get("/Annots")
    if "/AA" in page:
        raise EngineFailure(
            FailureKind.FORMAT, f"unsupported page actions (/AA entry at input page {page_index})"
        )
    if annots is not None and (
        not isinstance(annots, pikepdf.Array) or len(annots) != plan.annotations
    ):
        raise EngineFailure(FailureKind.FORMAT, "inconsistent page annotations")
    if not plan.widgets:
        if syntax.tags is not None:
            syntax.page(page, resources)
        return contents, resources, annots
    if (
        not isinstance(resources, pikepdf.Dictionary)
        or not isinstance(annots, pikepdf.Array)
        or (syntax.tags is None and "/StructParents" in page)
    ):
        raise EngineFailure(FailureKind.FORMAT, "unverifiable page resources or layering")
    hairlines = syntax.static and any(w.generated is not None for w in plan.widgets)
    streams, profile = syntax.page(page, resources, placing=True, hairlines=hairlines)
    placed = []
    xobjects = resources.get("/XObject", pikepdf.Dictionary())
    if not isinstance(xobjects, pikepdf.Dictionary):
        raise EngineFailure(FailureKind.FORMAT, "invalid XObject resources")
    # Neither the top level nor /XObject may be edited in place. Each
    # can be inherited or shared with a page or another appearance.
    updated = pikepdf.Dictionary(dict(resources.items()))
    added = pikepdf.Dictionary(dict(xobjects.items()))
    updated.XObject = added
    if any(w.screen_only for w in plan.widgets):
        props = resources.get("/Properties", pikepdf.Dictionary())
        _static_check(
            syntax.layer is not None
            and isinstance(props, pikepdf.Dictionary)
            and "/PdfactsScreen" not in _static_keys(props)
            and ("/Properties" in resources or "/Properties" not in _static_keys(resources)),
            "unsupported screen layer resources",
        )
        updated.Properties = pikepdf.Dictionary(dict(props.items()))
        updated.Properties.PdfactsScreen = syntax.layer
    kept = pikepdf.Array()
    commands = bytearray(b"\nn Q\n")
    number = 0
    at = {w.index: w for w in plan.widgets}
    for index, annot in enumerate(annots):
        if not isinstance(annot, pikepdf.Dictionary) or not isinstance(
            annot.get("/Subtype"), pikepdf.Name
        ):
            raise EngineFailure(FailureKind.FORMAT, "unidentified annotation")
        if index not in at:
            if annot.Subtype == pikepdf.Name.Widget:
                raise EngineFailure(FailureKind.FORMAT, "unplanned widget")
            syntax.preserved(annot)
            kept.append(annot)
            continue
        placement = at.pop(index)
        mk = annot.get("/MK", pikepdf.Dictionary())
        unsupported = "unsupported widget action, rotation or visibility"
        if (
            annot.objgen != placement.widget
            or annot.Subtype != pikepdf.Name.Widget
            or not isinstance(mk, pikepdf.Dictionary)
            or _integer(mk.get("/R", 0)) != 0
        ):
            raise EngineFailure(FailureKind.FORMAT, unsupported)
        for key in ("/A", "/AA"):
            if key in annot and annot.objgen not in (bound if key == "/AA" else syntax.clicks):
                raise EngineFailure(
                    FailureKind.FORMAT,
                    f"{unsupported} ({key} entry at input page {page_index}, annotation {index})",
                )
        if any(k in annot for k in ("/OC", "/CA", "/ca", "/BM")) or (
            syntax.tags is None and "/StructParent" in annot
        ):
            raise EngineFailure(FailureKind.FORMAT, unsupported)
        marked = syntax.tags is not None and not syntax.tags.unlinked
        if marked:
            mcid = syntax.tags.mcids[placement.widget]
            commands.extend(b"/Form << /MCID %d >> BDC\n" % mcid)
        stream, normalized = syntax.placement(annot, placement, profile, page_index)
        if placement.screen_only:
            _static_check(
                stream is not None
                and not normalized
                and placement.stream is not None
                and _integer(annot.get("/F", 0)) == 0,
                "unsupported screen-only appearance",
            )
            commands.extend(b"/OC /PdfactsScreen BDC\n")
        operands = _placement_operands(annot, stream, placement)
        if stream is None:
            if placement.generated is not None:
                drawing = placement.generated
                _off_check(syntax.static and placement.placement.target == drawing.rect)
                start = len(commands)
                commands.extend(drawing.data)
                binding = HairlineBinding(page_index, index, placement.widget, start, len(commands))
                syntax.generated.append((binding, drawing))
            if marked:
                # Both direct strokes and verified blanks keep the logical slot.
                commands.extend(b"EMC\n")
            continue
        while (key := f"/PdfactsW{number}") in added:
            number += 1
        if profile is not None:
            placed.append(key)
        if stream.objgen in syntax.outlines and syntax.overprint_owner(
            annot, placement, profile is not None
        ):
            syntax.overprint.append(AppearanceBinding(page_index, index, placement.widget, key))
        if placement.generated is not None or normalized:
            binding = AppearanceBinding(
                page_index, index, placement.widget, key, placement.owner in syntax.space_owners
            )
            if normalized:
                syntax.normalized.append(binding)
            else:
                syntax.generated.append((binding, placement.generated))
        added[key] = stream
        commands.extend(b"q " + operands + b" cm " + key.encode() + b" Do Q\n")
        if placement.screen_only:
            commands.extend(b"EMC\n")
        if marked:
            commands.extend(b"EMC\n")
        number += 1
    if at:
        raise EngineFailure(FailureKind.FORMAT, "missing page widgets")
    if profile is not None:
        syntax.grouped[page_index] = tuple(placed)
    wrapped = pikepdf.Array([pdf.make_stream(b"q\n"), *streams, pdf.make_stream(bytes(commands))])
    return wrapped, updated, kept if len(kept) else None


def _field_objects(pdf: pikepdf.Pdf, change: ButtonChange | TextChange):
    """The reader found the page widgets through /Annots. Require that
    list to cover exactly the widget objects of this field, also after save.
    """
    field = pdf.get_object(change.field)
    if not isinstance(field, pikepdf.Dictionary):
        raise EngineFailure(FailureKind.FORMAT, "no such form field")
    kids = field.get("/Kids")
    if kids is None:
        widgets = [field]
    elif isinstance(kids, pikepdf.Array):
        widgets = list(kids)
    else:
        raise EngineFailure(FailureKind.FORMAT, "invalid field /Kids")
    for widget in widgets:
        if (
            not isinstance(widget, pikepdf.Dictionary)
            or widget.get("/Subtype") != pikepdf.Name.Widget
        ):
            raise EngineFailure(FailureKind.FORMAT, "invalid form widget")
        if kids is not None:
            parent = widget.get("/Parent")
            if not isinstance(parent, pikepdf.Dictionary) or parent.objgen != change.field:
                raise EngineFailure(FailureKind.FORMAT, "the widget belongs to another field")
            if any(key in widget for key in ("/V", "/FT", "/Ff", "/T", "/Kids")):
                raise EngineFailure(FailureKind.FORMAT, "a separate widget has field entries")
        if isinstance(change, TextChange):
            if (
                change.choice is not None
                and kids is not None
                and any(k in widget for k in ("/Opt", "/DV", "/I", "/TI"))
            ):
                raise EngineFailure(FailureKind.FORMAT, "a separate widget has choice entries")
            _check_text_widget(
                widget, separate=kids is not None, stroke=widget.objgen in change.style.strokes
            )
            continue
        if (
            change.radio_states is not None
            and kids is not None
            and ("/Opt" in widget or "/DV" in widget)
        ):
            raise EngineFailure(FailureKind.FORMAT, "a radio widget has field defaults")
        ap = widget.get("/AP")
        normal = ap.get("/N") if isinstance(ap, pikepdf.Dictionary) else None
        if not isinstance(normal, pikepdf.Dictionary) or len(normal) != 2:
            raise EngineFailure(FailureKind.FORMAT, "no button appearance pair")
        for appearance in normal.values():
            if (
                not isinstance(appearance, pikepdf.Stream)
                or appearance.get("/Subtype") != pikepdf.Name.Form
            ):
                raise EngineFailure(FailureKind.FORMAT, "a button appearance is no form stream")
            if (
                change.radio_states is not None
                and "/Resources" in appearance
                and not isinstance(appearance.Resources, pikepdf.Dictionary)
            ):
                raise EngineFailure(FailureKind.FORMAT, "invalid radio appearance resources")
    if sorted(w.objgen for w in widgets) != sorted(change.widgets):
        raise EngineFailure(FailureKind.FORMAT, "field widgets differ between /Kids and /Annots")
    return field, widgets


def _text_declaration(da):
    if not isinstance(da, pikepdf.String) or len(bytes(da)) > 1024:
        raise EngineFailure(FailureKind.FORMAT, "missing or excessive default appearance")
    # Only a single selection of font and device colour. In particular no
    # spacing, invisible text, scaling, transformations or graphics state.
    declaration = bytes(da)
    parts = re.split(rb"[\0\t\n\f\r ]+", declaration.strip(b"\0\t\n\f\r "))
    if len(parts) >= 3 and parts[-1] == b"Tf":
        parts = parts[-3:] + parts[:-3]
    bad = "unsupported text default appearance"
    if (
        len(parts) < 3
        or parts[2] != b"Tf"
        or not re.fullmatch(rb"/[a-zA-Z0-9_.,+-]+", parts[0])
        or (len(parts) != 3 and {b"g": 1, b"rg": 3, b"k": 4}.get(parts[-1]) != len(parts) - 4)
    ):
        raise EngineFailure(FailureKind.FORMAT, bad)
    numbers = [parts[1], *parts[3:-1]]
    if any(not re.fullmatch(rb"\+?(?:\d+(?:\.\d*)?|\.\d+)", n) for n in numbers):
        raise EngineFailure(FailureKind.FORMAT, bad)
    size, *components = map(float, numbers)
    if size > 10000 or any(c > 1 for c in components):
        raise EngineFailure(FailureKind.FORMAT, bad)
    return declaration, parts[0].decode("ascii"), size, tuple(components or [0.0])


def _text_style(
    pdf: pikepdf.Pdf,
    field: pikepdf.Dictionary,
    override: str | None,
    profiles: dict[tuple[int, int], bytes],
) -> TextStyle:
    form = pdf.Root.AcroForm
    entries = {}
    parent = field
    for _ in range(128):
        if not isinstance(parent, pikepdf.Dictionary):
            raise EngineFailure(FailureKind.FORMAT, "invalid text field ancestor")
        if "/RV" in parent or "/DS" in parent:
            raise EngineFailure(FailureKind.FORMAT, "rich text field entries")
        for key in ("/DA", "/Q", "/MaxLen"):
            if key in parent:
                entries.setdefault(key, parent[key])
        if "/Parent" not in parent:
            break
        parent = parent.Parent
    else:
        raise EngineFailure(FailureKind.FORMAT, "text field ancestry exceeds 128 levels")
    length = _integer(entries.get("/MaxLen"))
    if "/MaxLen" in entries and (length is None or length <= 0):
        raise EngineFailure(FailureKind.FORMAT, "invalid /MaxLen")
    alignment = _integer(entries.get("/Q", form.get("/Q", 0)))
    if alignment not in (0, 1, 2):
        raise EngineFailure(FailureKind.FORMAT, "invalid text alignment")
    da = entries.get("/DA", form.get("/DA"))
    declaration, face, size, colour = _text_declaration(da)
    if override is not None:
        # Only the face changes. The value in /DA and the shared /DR stay
        # untouched, even when the declared font has no usable program.
        strokes = {}
        for widget in field.get("/Kids", [field]):
            stroke = _stroke_resources(widget, profiles)
            if stroke is not None:
                strokes[widget.objgen] = stroke
        return TextStyle(
            declaration,
            override,
            size,
            colour,
            alignment,
            length,
            strokes=MappingProxyType(strokes),
        )
    resources = form.get("/DR")
    fonts = resources.get("/Font") if isinstance(resources, pikepdf.Dictionary) else None
    font = fonts.get(face) if isinstance(fonts, pikepdf.Dictionary) else None
    if not isinstance(font, pikepdf.Dictionary):
        raise EngineFailure(FailureKind.FORMAT, "missing default font resource")
    descriptor = font.get("/FontDescriptor")
    if (
        font.get("/Subtype") != pikepdf.Name.Type1
        or font.get("/Type", pikepdf.Name.Font) != pikepdf.Name.Font
        or not isinstance(font.get("/BaseFont"), pikepdf.Name)
        or "/Widths" in font
        or (
            descriptor is not None
            and (
                not isinstance(descriptor, pikepdf.Dictionary)
                or descriptor.get("/FontName", font.BaseFont) != font.BaseFont
                or any(key in descriptor for key in ("/FontFile", "/FontFile2", "/FontFile3"))
            )
        )
    ):
        raise EngineFailure(FailureKind.FORMAT, "unsupported text font or custom metrics")
    return TextStyle(declaration, str(font.BaseFont)[1:], size, colour, alignment, length)


def _stroke_resources(widget, profiles: dict[tuple[int, int], bytes]) -> StrokeResources | None:
    """A single named ICC stroke and an opaque graphics state. Never
    reinterpret a profile as device RGB or inherit a text rendering effect.
    """
    normal = widget.get("/AP", {}).get("/N")
    if not isinstance(normal, pikepdf.Stream):
        return None
    resources = normal.get("/Resources", {})
    if "/ColorSpace" not in resources:
        return None
    bad = "unsupported text border resources"
    spaces = resources.ColorSpace
    states = resources.get("/ExtGState")
    if (
        set(resources.keys()) - {"/ColorSpace", "/ExtGState", "/Font"}
        or not isinstance(spaces, pikepdf.Dictionary)
        or len(spaces) != 1
        or not isinstance(states, pikepdf.Dictionary)
        or len(states) != 1
    ):
        raise EngineFailure(FailureKind.FORMAT, bad)
    ((space, colour),) = spaces.items()
    ((state, settings),) = states.items()
    if (
        not all(re.fullmatch(r"/[A-Za-z0-9._-]{1,63}", name) for name in (space, state))
        or not isinstance(colour, pikepdf.Array)
        or len(colour) != 2
        or colour[0] != pikepdf.Name.ICCBased
        or not isinstance(colour[1], pikepdf.Stream)
        or set(colour[1].keys()) - {"/Length", "/N", "/Filter"}
        or _integer(colour[1].get("/N")) != 3
        or not 0 < (_integer(colour[1].get("/Length")) or 0) <= 65536
        or not isinstance(settings, pikepdf.Dictionary)
    ):
        raise EngineFailure(FailureKind.FORMAT, bad)
    allowed = {
        "/Type": pikepdf.Name.ExtGState,
        "/BM": pikepdf.Name.Normal,
        "/SMask": pikepdf.Name("/None"),
        "/CA": 1,
        "/ca": 1,
        "/AIS": False,
        "/OP": False,
        "/op": False,
    }
    for key, value in settings.items():
        if key == "/SA" and isinstance(value, bool):
            continue
        if key == "/OPM" and _integer(value) in (0, 1):
            continue
        if (
            key not in allowed
            or value != allowed[key]
            or isinstance(value, bool) != isinstance(allowed[key], bool)
            or isinstance(value, pikepdf.Name) != isinstance(allowed[key], pikepdf.Name)
        ):
            raise EngineFailure(FailureKind.FORMAT, bad)
    ref = colour[1].objgen
    if ref not in profiles:
        if len(profiles) >= 128:
            raise EngineFailure(FailureKind.FORMAT, "more than 128 border profiles")
        profile, _, _ = _stream_under_bound(colour[1], 65536, _Filters())
        if not profile:
            raise EngineFailure(FailureKind.FORMAT, bad)
        profiles[ref] = hashlib.sha256(profile).digest()
    return StrokeResources(
        space,
        state,
        profiles[ref],
        tuple(sorted((k, str(v)) for k, v in settings.items())),
    )


def _check_text_widget(widget: pikepdf.Dictionary, *, separate: bool, stroke: bool) -> None:
    if separate and any(k in widget for k in ("/DA", "/Q", "/MaxLen", "/RV", "/DS")):
        raise EngineFailure(FailureKind.FORMAT, "ambiguous widget text settings")
    mk = widget.get("/MK", {})
    if ("/MK" in widget and not isinstance(mk, pikepdf.Dictionary)) or _integer(
        mk.get("/R", 0)
    ) != 0:
        raise EngineFailure(FailureKind.FORMAT, "invalid or rotated text widget")
    ap = widget.get("/AP")
    if ap is not None and (not isinstance(ap, pikepdf.Dictionary) or set(ap.keys()) - {"/N"}):
        raise EngineFailure(FailureKind.FORMAT, "unsupported text appearances")
    if ap is not None and "/N" in ap:
        normal = ap.N
        if (
            not isinstance(normal, pikepdf.Stream)
            or normal.get("/Subtype") != pikepdf.Name.Form
            or normal.get("/Type", pikepdf.Name.XObject) != pikepdf.Name.XObject
            or set(normal.keys())
            - {
                "/Type",
                "/Subtype",
                "/FormType",
                "/BBox",
                "/Matrix",
                "/Resources",
                "/Length",
                "/Filter",
                "/DecodeParms",
            }
            or _integer(normal.get("/FormType", 1)) != 1
        ):
            raise EngineFailure(FailureKind.FORMAT, "unsupported normal text appearance")
        # A default colour-space override could change the appearance of
        # plain device-colour path art when moved into a fresh Form.
        resources = normal.get("/Resources")
        if resources is not None and (
            not isinstance(resources, pikepdf.Dictionary)
            or ("/ColorSpace" in resources and not stroke)
        ):
            raise EngineFailure(FailureKind.FORMAT, "unsupported text appearance resources")
    elif "/Border" in widget or set(mk.keys()) - {"/R", "/BG", "/BC"}:
        raise EngineFailure(FailureKind.FORMAT, "unsupported text decoration")


def _text_value(value: str) -> bytes:
    return b"\xfe\xff" + value.encode("utf-16-be")


def _unicode_map(font: EmbeddedFont) -> bytes:
    """One BMP code point per CID. PDF limits a bfchar group to 100 entries."""
    lines = [
        b"/CIDInit /ProcSet findresource begin",
        b"12 dict begin begincmap",
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        b"/CMapName /Adobe-Identity-UCS def /CMapType 2 def",
        b"1 begincodespacerange <0000> <FFFF> endcodespacerange",
    ]
    for start in range(0, len(font.characters), 100):
        chars = font.characters[start : start + 100]
        lines.append(b"%d beginbfchar" % len(chars))
        lines.extend(b"<%04X> <%04X>" % (i, ord(c)) for i, c in enumerate(chars, start + 1))
        lines.append(b"endbfchar")
    lines.append(b"endcmap CMapName currentdict /CMap defineresource pop end end\n")
    return b"\n".join(lines)


def _glyph_map(font: EmbeddedFont) -> bytes:
    return b"\0\0" + b"".join(gid.to_bytes(2) for gid in font.glyph_ids)


def _font_entries_for_write(font: EmbeddedFont):
    """The three dictionaries without their indirect links."""
    name = pikepdf.Name("/" + font.name)
    descriptor = pikepdf.Dictionary(
        Type=pikepdf.Name.FontDescriptor,
        FontName=name,
        FontBBox=list(font.bbox),
        Flags=4 | (64 if font.italic_angle else 0),
        ItalicAngle=Decimal(str(font.italic_angle)),
        Ascent=font.ascent,
        Descent=font.descent,
        CapHeight=font.cap_height,
        FontWeight=font.weight,
        StemV=0,
    )
    descendant = pikepdf.Dictionary(
        Type=pikepdf.Name.Font,
        Subtype=pikepdf.Name.CIDFontType2,
        BaseFont=name,
        CIDSystemInfo=pikepdf.Dictionary(Registry="Adobe", Ordering="Identity", Supplement=0),
        W=[1, list(font.widths)],
    )
    body = pikepdf.Dictionary(
        Type=pikepdf.Name.Font,
        Subtype=pikepdf.Name.Type0,
        BaseFont=name,
        Encoding=pikepdf.Name("/Identity-H"),
    )
    return descriptor, descendant, body


def _program_stream(stream, size: int) -> bool:
    return (
        isinstance(stream, pikepdf.Stream)
        and set(stream.keys()) == {"/Length", "/Length1"}
        and _integer(stream.Length) == size
        and _integer(stream.Length1) == size
    )


def _batch_fonts(pdf, changes):
    """Share a Type 0 font in this save. Earlier edits may still reference
    a matching program through a different CID mapping. Only share the
    unfiltered bytes there, never another edit's character codes.
    """
    # Program bytes alone identify a stream, never the character map or
    # font dictionary. Preserve field order for deterministic allocation.
    faces = dict.fromkeys(
        c.style.embedded
        for c in changes
        if isinstance(c, TextChange) and c.has_glyphs and c.style.embedded is not None
    )
    return _font_bodies(pdf, faces)


def _font_bodies(pdf, faces):
    if not faces:
        return {}
    needed = {font.program for font in faces}
    programs = {}
    sizes = {len(data) for data in needed}
    remaining = 32 * 1024 * 1024
    seen = set()
    for obj in pdf.objects:
        if not isinstance(obj, pikepdf.Dictionary) or "/FontFile2" not in obj:
            continue
        stream = obj.FontFile2
        if not isinstance(stream, pikepdf.Stream) or stream.objgen in seen:
            continue
        seen.add(stream.objgen)
        size = _integer(stream.get("/Length"))
        if size not in sizes or not _program_stream(stream, size):
            continue
        if size > remaining:
            raise EngineFailure(FailureKind.FORMAT, "font reuse check exceeds 32 MiB")
        remaining -= size
        data = stream.read_raw_bytes()
        if data in needed:
            programs[data] = stream
            if len(programs) == len(needed):
                break

    bodies = {}
    for font in faces:
        program = font.program
        descriptor, descendant, body = _font_entries_for_write(font)
        source = programs.get(program)
        if source is None:
            source = pdf.make_stream(program)
            source.Length1 = len(program)
            programs[program] = source
        descriptor.FontFile2 = source
        descendant.FontDescriptor = pdf.make_indirect(descriptor)
        descendant.CIDToGIDMap = pdf.make_stream(_glyph_map(font))
        body.DescendantFonts = [pdf.make_indirect(descendant)]
        body.ToUnicode = pdf.make_stream(_unicode_map(font))
        bodies[font] = pdf.make_indirect(body)
    return bodies


def _verify_embedded(resources, font: EmbeddedFont, verified) -> None:
    """Verify every link, all metrics and the exact streams, without decoding filters."""
    bad = "wrong embedded text appearance resources"
    if (
        not isinstance(resources, pikepdf.Dictionary)
        or set(resources.keys()) != {"/Font"}
        or not isinstance(resources.Font, pikepdf.Dictionary)
        or set(resources.Font.keys()) != {"/Body"}
    ):
        raise EngineFailure(FailureKind.FORMAT, bad)
    _verify_font_body(resources.Font.Body, font, verified)


def _verify_font_body(body, font: EmbeddedFont, verified) -> None:
    bad = "wrong embedded text appearance resources"
    if not isinstance(body, pikepdf.Dictionary) or not body.is_indirect:
        raise EngineFailure(FailureKind.FORMAT, bad)
    if font in verified:
        if verified[font] != body.objgen:
            raise EngineFailure(FailureKind.FORMAT, bad)
        return
    if (
        not isinstance(body.get("/DescendantFonts"), pikepdf.Array)
        or len(body.DescendantFonts) != 1
    ):
        raise EngineFailure(FailureKind.FORMAT, bad)
    child = body.DescendantFonts[0]
    expected_descriptor, expected_child, expected_body = _font_entries_for_write(font)
    for actual, expected, links in (
        (body, expected_body, {"/DescendantFonts", "/ToUnicode"}),
        (child, expected_child, {"/CIDToGIDMap", "/FontDescriptor"}),
        (child.FontDescriptor, expected_descriptor, {"/FontFile2"}),
    ):
        if (
            not isinstance(actual, pikepdf.Dictionary)
            or not actual.is_indirect
            or set(actual.keys()) != set(expected.keys()) | links
            or any(actual[key] != value for key, value in expected.items())
        ):
            raise EngineFailure(FailureKind.FORMAT, bad)
    for stream, expected_data in (
        (body.ToUnicode, _unicode_map(font)),
        (child.CIDToGIDMap, _glyph_map(font)),
    ):
        if (
            not isinstance(stream, pikepdf.Stream)
            or set(stream.keys()) != {"/Length"}
            or _integer(stream.Length) != len(expected_data)
            or stream.read_raw_bytes() != expected_data
        ):
            raise EngineFailure(FailureKind.FORMAT, bad)
    program = child.FontDescriptor.FontFile2
    if not _program_stream(program, len(font.program)) or program.read_raw_bytes() != font.program:
        raise EngineFailure(FailureKind.FORMAT, bad)
    verified[font] = body.objgen


def _text_font(face: str) -> pikepdf.Dictionary:
    # A private standard font at a known encoding. Never reinterpret the
    # original font's character codes, or change resources used elsewhere.
    return pikepdf.Dictionary(
        Type=pikepdf.Name.Font,
        Subtype=pikepdf.Name.Type1,
        Encoding=pikepdf.Name.WinAnsiEncoding,
        BaseFont=pikepdf.Name("/" + face),
    )


def _choice_exports(field, indices: tuple[int, ...]) -> list[bytes]:
    # Copy the original export bytes, even for an option whose label has
    # a different encoding. The field reader checked the /Opt grammar.
    result = []
    for i in indices:
        item = field.Opt[i]
        result.append(bytes(item[0] if isinstance(item, pikepdf.Array) else item))
    return result


def _choice_declarations(
    field, widgets, change: TextChange, resources: _FormResources, *, written: bool
) -> None:
    choice = change.choice
    assert choice is not None
    options = field.get("/Opt")
    if not isinstance(options, pikepdf.Array):
        raise EngineFailure(FailureKind.FORMAT, "missing terminal choice options")
    resources.add(options)
    positions = {ref: i for i, ref in enumerate(change.widgets)}
    resources.add(len(widgets))
    for widget in widgets:
        resources.add(positions[widget.objgen])
    node = field
    for depth in range(33):
        if not isinstance(node, pikepdf.Dictionary):
            raise EngineFailure(FailureKind.FORMAT, "invalid choice field ancestor")
        if depth:
            if any(k in node for k in ("/Opt", "/I", "/TI")):
                raise EngineFailure(FailureKind.FORMAT, "conflicting ancestor choice entries")
            if not choice.indices and "/V" in node:
                raise EngineFailure(FailureKind.FORMAT, "clearing would inherit another /V")
            resources.add(node.get("/V"))
        for key in ("/V", "/DV"):
            if isinstance(node.get(key), pikepdf.Array) and not choice.multiple:
                raise EngineFailure(FailureKind.FORMAT, "array value in a single choice field")
        resources.add(node.get("/DV"))
        resources.add(node.get("/Ff"))
        if "/Parent" not in node:
            break
        node = node.Parent
    else:
        raise EngineFailure(FailureKind.FORMAT, "invalid choice ancestry")
    resources.digest.update(b"E")
    indices = choice.indices if written else choice.original
    supplied = field.get("/I")
    if (written and bool(indices) != (supplied is not None)) or (
        supplied is not None
        and (
            not isinstance(supplied, pikepdf.Array)
            or len(supplied) != len(indices)
            or any(_integer(v) != i for v, i in zip(supplied, indices, strict=True))
        )
    ):
        raise EngineFailure(FailureKind.FORMAT, "inconsistent choice indices /I")
    if "/TI" in field or written:
        top = _integer(field.get("/TI"))
        if choice.top is None:
            if "/TI" in field:
                raise EngineFailure(FailureKind.FORMAT, "combo box with /TI")
        elif top is None or not 0 <= top < len(options) or (written and top != choice.top):
            raise EngineFailure(FailureKind.FORMAT, "invalid choice top row /TI")


def _write_text(pdf, field, widgets, change: TextChange, fonts) -> None:
    choice = change.choice
    if choice is None:
        field["/V"] = pikepdf.String(_text_value(change.value))
    else:
        values = [pikepdf.String(v) for v in _choice_exports(field, choice.indices)]
        if values:
            field["/V"] = values[0] if len(values) == 1 else pikepdf.Array(values)
            field["/I"] = pikepdf.Array(choice.indices)
        else:
            for key in ("/V", "/I"):
                if key in field:
                    del field[key]
        if choice.top is not None:
            field["/TI"] = choice.top
    font = change.style.embedded
    if font is None:
        body = _text_font(change.style.font)
    elif change.has_glyphs:
        body = fonts[font]
    else:
        body = None
    by_ref = dict(zip(change.widgets, change.streams, strict=True))
    for widget in widgets:
        appearance = by_ref[widget.objgen]
        normal = pdf.make_stream(appearance.data)
        normal.Type = pikepdf.Name.XObject
        normal.Subtype = pikepdf.Name.Form
        normal.BBox = [0, 0, Decimal(str(appearance.width)), Decimal(str(appearance.height))]
        normal.Resources = (
            pikepdf.Dictionary(Font=pikepdf.Dictionary(Body=body))
            if body is not None
            else pikepdf.Dictionary()
        )
        if appearance.stroke is not None:
            old = widget.AP.N.Resources
            normal.Resources.ColorSpace = old.ColorSpace
            normal.Resources.ExtGState = old.ExtGState
        # The old dictionary or its stream can be shared by unrelated fields.
        widget["/AP"] = pikepdf.Dictionary(N=normal)


def _verify_text(field, widgets, change: TextChange, verified) -> None:
    value = field.get("/V")
    if change.choice is None:
        if not isinstance(value, pikepdf.String) or bytes(value) != _text_value(change.value):
            raise EngineFailure(FailureKind.FORMAT, "wrong terminal text value")
    else:
        wanted = _choice_exports(field, change.choice.indices)
        if not wanted:
            valid = "/V" not in field
        elif len(wanted) == 1:
            valid = isinstance(value, pikepdf.String) and bytes(value) == wanted[0]
        else:
            valid = (
                isinstance(value, pikepdf.Array)
                and len(value) == len(wanted)
                and all(
                    isinstance(v, pikepdf.String) and bytes(v) == raw
                    for v, raw in zip(value, wanted, strict=True)
                )
            )
        if not valid:
            raise EngineFailure(FailureKind.FORMAT, "wrong terminal choice export")
    for widget in widgets:
        normal = widget.AP.N
        font = change.style.embedded
        resources = normal.get("/Resources")
        if widget.objgen in change.style.strokes:
            # Already compared by widget position in TextStream.
            resources = pikepdf.Dictionary(
                {k: v for k, v in resources.items() if k not in ("/ColorSpace", "/ExtGState")}
            )
        if font is not None and change.has_glyphs:
            _verify_embedded(resources, font, verified)
            continue
        expected = (
            pikepdf.Dictionary(Font=pikepdf.Dictionary(Body=_text_font(change.style.font)))
            if font is None
            else pikepdf.Dictionary()
        )
        if resources != expected:
            raise EngineFailure(FailureKind.FORMAT, "wrong written text appearance resources")


def _lost_encryption(pdf: pikepdf.Pdf) -> bool:
    """Whether a document QPDF reads as unencrypted holds an encryption dictionary.

    One that the catalog does not reach: only a trailer names an encryption
    dictionary, and one the document uses, such as the seed values of a
    signature field, is none.
    """
    if pdf.is_encrypted:
        return False
    found = {obj.objgen for obj in pdf.objects if _encryption_dictionary(obj)}
    return bool(found - _reachable(pdf.Root))


def _decrypted_otherwise(pdf: pikepdf.Pdf) -> tuple[DecryptedOtherwise, ...]:
    """Each object reached from the catalog and /Info, what QPDF writes, that
    QPDF and PDFium decrypt otherwise (measured), in the order reached, each
    object once:

    - a stream whose /Filter names /Crypt and whose /DecodeParms give a
      /Name: QPDF decrypts it with the filter named, /Identity leaving it as
      written, where PDFium decrypts it as any stream; without /Name, QPDF too
      decrypts it as any stream;
    - a stream /Type /XRef: QPDF leaves it as written, PDFium decrypts it; a
      cross-reference stream of the file is found through startxref, and
      nothing refers to it;
    - a dictionary whose /Contents is a string, an array or a dictionary,
      that PDFium takes for a signature, its /Type or, without /Type, its /FT
      the name /Sig or a string that decrypts to Sig, and QPDF does not, which
      takes only the name /Type /Sig with /ByteRange: PDFium leaves its
      /Contents as written, QPDF decrypts it;
    - under /EncryptMetadata false, the catalog's /Metadata, a string, an
      array, a dictionary or a stream, unless /V is 4 or more and it is a
      stream /Type /Metadata with /Subtype /XML: PDFium leaves it as written,
      QPDF decrypts it, and below /V 4 it ignores /EncryptMetadata;
    - a string in an object the trailer holds directly, a direct /Info for
      one: it has no object number to decrypt it by, and QPDF leaves it as
      written where PDFium decrypts it. Such an object is no signature to
      either engine.

    Every object reached is read.
    """
    found: list[DecryptedOtherwise] = []
    seen: set[tuple[int, int]] = set()
    sig = pikepdf.Name("/Sig")
    stack: list[tuple[object, tuple[int, int] | None]] = [
        (pdf.trailer.get("/Info"), None),
        (pdf.Root, None),
    ]
    while stack:
        node, holder = stack.pop()
        if not isinstance(node, pikepdf.Dictionary | pikepdf.Array | pikepdf.Stream):
            continue
        if node.is_indirect:
            objgen = (int(node.objgen[0]), int(node.objgen[1]))
            if objgen in seen:
                continue
            seen.add(objgen)
            holder = objgen
        if isinstance(node, pikepdf.Stream):
            if _crypt_filter_named(node):
                found.append(DecryptedOtherwise(objgen=holder, kind="crypt filter"))
            if node.get("/Type") == pikepdf.Name("/XRef"):
                found.append(DecryptedOtherwise(objgen=holder, kind="cross-reference"))
        if holder is None and any(isinstance(value, pikepdf.String) for value in _values(node)):
            found.append(DecryptedOtherwise(objgen=None, kind="trailer"))
        elif isinstance(node, pikepdf.Dictionary) and not isinstance(node, pikepdf.Stream):
            kind = node.get("/Type") if "/Type" in node else node.get("/FT")
            by_pdfium = kind == sig or isinstance(kind, pikepdf.String) and bytes(kind) == b"Sig"
            by_qpdf = node.get("/Type") == sig and "/ByteRange" in node
            contents = node.get("/Contents")
            holds = isinstance(contents, pikepdf.String | pikepdf.Array | pikepdf.Dictionary)
            if by_pdfium and not by_qpdf and holds:
                found.append(DecryptedOtherwise(objgen=holder, kind="signature"))
        stack.extend((value, holder) for value in reversed(_values(node)))
    metadata = pdf.Root.get("/Metadata")
    if _metadata_differs(pdf, metadata):
        # A direct one is named by the catalog that holds it.
        holder = metadata if metadata.is_indirect else pdf.Root
        objgen = (int(holder.objgen[0]), int(holder.objgen[1])) if holder.is_indirect else None
        found.append(DecryptedOtherwise(objgen=objgen, kind="metadata"))
    return tuple(found)


def _metadata_differs(pdf, metadata):
    encryption = pdf.trailer.get("/Encrypt")
    version = encryption.get("/V") if isinstance(encryption, pikepdf.Dictionary) else None
    return (
        isinstance(encryption, pikepdf.Dictionary)
        and encryption.get("/EncryptMetadata") is False
        and isinstance(
            metadata, pikepdf.String | pikepdf.Array | pikepdf.Dictionary | pikepdf.Stream
        )
        and not (
            isinstance(version, int)
            and version >= 4
            and isinstance(metadata, pikepdf.Stream)
            and metadata.get("/Type") == pikepdf.Name("/Metadata")
            and metadata.get("/Subtype") == pikepdf.Name("/XML")
        )
    )


def _crypt_filter_named(stream: pikepdf.Stream) -> bool:
    """Whether /Filter names /Crypt and some /DecodeParms, a dictionary or one
    in an array, gives a /Name."""
    filters = stream.get("/Filter")
    names = list(filters) if isinstance(filters, pikepdf.Array) else [filters]
    if pikepdf.Name("/Crypt") not in names:
        return False
    parameters = stream.get("/DecodeParms")
    found = list(parameters) if isinstance(parameters, pikepdf.Array) else [parameters]
    return any(isinstance(one, pikepdf.Dictionary) and "/Name" in one for one in found)


def _values(node: pikepdf.Object) -> list[object]:
    return list(node) if isinstance(node, pikepdf.Array) else list(node.values())


def _reachable(root: pikepdf.Object) -> set[tuple[int, int]]:
    """The indirect objects reached from `root` through dictionaries and arrays."""
    seen: set[tuple[int, int]] = set()
    stack: list[object] = [root]
    while stack:
        node = stack.pop()
        if not isinstance(node, pikepdf.Dictionary | pikepdf.Array | pikepdf.Stream):
            continue
        if node.is_indirect:
            if node.objgen in seen:
                continue
            seen.add(node.objgen)
        stack.extend(node if isinstance(node, pikepdf.Array) else node.values())
    return seen


def _encryption_dictionary(obj: object) -> bool:
    """A security handler's name in /Filter, and what only encryption holds.

    /O and /U of the standard handler, /Recipients of the public-key one,
    crypt filters (/CF, /StmF, /StrF) from version 4 on, or else /V for the
    algorithm. A signature dictionary also names a handler in /Filter and may
    have /V; it has /ByteRange and /Contents, which encryption never has.
    """
    if not isinstance(obj, pikepdf.Dictionary) or not isinstance(
        _looked_up(obj, "/Filter"), pikepdf.Name
    ):
        return False
    if "/ByteRange" in obj or "/Contents" in obj:
        return False
    return ("/O" in obj and "/U" in obj) or any(
        key in obj for key in ("/Recipients", "/CF", "/StmF", "/StrF", "/V")
    )


_ObjStmParts = tuple[bytes, list[int], list[tuple[int, int]]]


def _prepared(
    view: pikepdf.Pdf,
    order_out: list[tuple[int, int]] | None = None,
) -> tuple[
    tuple[tuple[int, int] | None, ...] | None, Mapping[tuple[int, int], pikepdf.XrefEntry], bool
]:
    """What open() reads of the view the values come from: the page objects as
    the file lists them, the cross-reference, and whether the compressed objects
    are as written. Reading them resolves the page tree and the object streams
    in an order of its own, and what QPDF makes of an object can depend on what
    it resolved before: a stream whose /N is in another object stream reads
    only once that one is read (measured, QPDF 12.4.4). So a view the text is
    read from is prepared the same way (QpdfDocument._text_view). `order_out`,
    when given, collects the indirect page-tree objects in resolution order."""
    if order_out is None:
        as_written = _page_objects_as_written(view)
    else:
        as_written = _page_objects_as_written(view, order_out=order_out)
    table = view.get_xref_table()
    return as_written, table, _objects_as_written(view, table)


def _page_objects_as_written(
    pdf: pikepdf.Pdf, *, order_out: list[tuple[int, int]] | None = None
) -> tuple[tuple[int, int] | None, ...] | None:
    """The page objects in the order the file's page tree lists them.

    Read without QPDF's walk. A node with a /Kids array is a node of the tree,
    any other dictionary a page. A kid that is not a dictionary is None; a
    page written directly into /Kids has the objgen (0, 0), which QPDF never
    lists, since it makes such a page an object of its own. None for the whole
    tree when an object is reached twice, by a loop or by a page listed twice:
    QPDF refuses a loop in the tree it walks, but it may walk another tree
    than the one the catalog names. When `order_out` is given, the indirect
    objects this walk resolves — the catalog's root Pages owner (`/Root`),
    the `/Pages` nodes, indirect `/Kids` arrays and indirect kids — are
    appended to it in first-resolution order (#277), so open() records the
    fresh-view preparation order during its one page-tree pass rather than
    walking the tree a second time.
    """
    pages: list[tuple[int, int] | None] = []
    seen: set[tuple[int, int]] = set()
    root = pdf.Root
    stack: list[object] = [root.get("/Pages")]
    recorded: set[tuple[int, int]] = set()

    def note(obj: object) -> None:
        if isinstance(obj, pikepdf.Object) and obj.is_indirect:
            og = obj.objgen
            if og not in recorded and og[0] != 0 and order_out is not None:
                recorded.add(og)
                order_out.append(og)

    if order_out is not None:
        note(root)
    while stack:
        node = stack.pop()
        if not isinstance(node, pikepdf.Dictionary):
            if order_out is not None:
                note(node)
            pages.append(None)
            continue
        if node.is_indirect:
            if node.objgen in seen:
                return None
            seen.add(node.objgen)
        if order_out is not None:
            note(node)
        # Not get(): it costs about 36 µs where the key is absent, as on
        # every page (measured, #308).
        kids = node["/Kids"] if "/Kids" in node else None
        if isinstance(kids, pikepdf.Array):
            items = list(kids)
            if order_out is not None:
                note(kids)
                for item in items:
                    note(item)
            stack.extend(reversed(items))
        else:
            pages.append(node.objgen)
    return tuple(pages)


def _objects_as_written(
    pdf: pikepdf.Pdf,
    table: Mapping[tuple[int, int], pikepdf.XrefEntry],
) -> bool:
    """Whether each compressed object is named once in its object stream, at its index.

    `table` is the view's cross-reference, as pikepdf gives it.

    The cross-reference gives a compressed object as an object stream and an
    index. QPDF finds the object by the number in the stream's header and
    keeps the last of two with one number; PDFium takes what sits at the
    index. Both read the same only when the header names the object at that
    index and names no number twice. One object stream is decoded at a time
    and only its header's number list is kept, so bodies never accumulate.
    """
    headers: dict[int, list[int]] = {}
    for (number, _), entry in table.items():
        if entry.type != 2:
            continue
        stream_number = entry.obj_stream_number
        header = headers.get(stream_number)
        if header is None:
            parts = _object_stream_parts(pdf, stream_number)
            numbers = None if parts is None else parts[1]
            parts = None  # release the decoded body reference immediately
            if numbers is None or 0 in numbers or len(set(numbers)) != len(numbers):
                return False
            header = numbers
            headers[stream_number] = header
        index = entry.obj_stream_index
        if not 0 <= index < len(header) or header[index] != number:
            return False
    return True


def _object_stream_parts(pdf: pikepdf.Pdf, number: int) -> _ObjStmParts | None:
    """One decoded object stream's body, its header's object numbers, and the
    byte span (start, end) of each header slot in the body; None where unread.

    None when the object `(number, 0)` is not a stream, its /N or /First is
    not an integer from 0, /First lies past the end of the body, reading its
    data raises, or the bytes before /First are not exactly 2 * N tokens of
    ASCII digits separated by PDF white space, or an offset cannot be read
    as an int, or any header offset lies at or past the end of the body or is
    not strictly increasing in header order (so no offset is repeated or
    decreasing). Spans run from /First plus each slot's offset to the next
    header offset, or to the end of the body, never past it and never into a
    neighbouring object; bounds are never clamped.
    """
    try:
        stream = pdf.get_object(number, 0)
        if not isinstance(stream, pikepdf.Stream):
            return None
        count = stream.get("/N")
        first = stream.get("/First")
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or count < 0
            or isinstance(first, bool)
            or not isinstance(first, int)
            or first < 0
        ):
            return None
        body = stream.read_bytes()
    except (pikepdf.PdfError, ValueError):
        return None
    if first > len(body):
        return None
    head = body[:first]
    tokens = re.split(rb"[\x00\t\n\x0c\r ]+", head.strip(b"\x00\t\n\x0c\r "))
    if len(tokens) != 2 * count:
        return None
    try:
        values = [int(token) for token in tokens if token.isdigit()]
    except ValueError:
        return None
    if len(values) != 2 * count:
        return None
    numbers = values[::2]
    offsets = values[1::2]
    body_size = len(body) - first
    if any(off < 0 or off >= body_size for off in offsets):
        return None
    if any(prev >= cur for prev, cur in zip(offsets, offsets[1:], strict=False)):
        return None
    bounds: list[tuple[int, int]] = []
    for i, off in enumerate(offsets):
        next_off = offsets[i + 1] if i + 1 < len(offsets) else body_size
        bounds.append((first + off, first + next_off))
    return body, numbers, bounds


# --- Numbers and references as PDFium reads them (#220, rule A) ----------------

# Lexical conventions of ISO 32000-1, 7.2 (Table 1 and delimiter characters):
# the six white-space bytes, comments from '%' to CR or LF, and the ten delimiter
# characters. Written from the specification, not from any engine's source.
_SY_WS_BYTES = rb"\x00\x09\x0a\x0c\x0d\x20"
_SY_WS_COMMENT_RE = re.compile(rb"(?:[\x00\x09\x0a\x0c\x0d\x20]++|%[^\r\n]*+)*+")
_SY_NAME_RE = re.compile(rb"/[^" + _SY_WS_BYTES + rb"()<>\[\]{}/%]*")
_SY_TOKEN_CHARS_RE = re.compile(rb"[^" + _SY_WS_BYTES + rb"()<>\[\]{}/%]+")
_SY_NUM_RE = re.compile(rb"[0-9+\-.]+")
_SY_INT_RE = re.compile(rb"[+-]?[0-9]+")
_SY_STR_SPECIAL_RE = re.compile(rb"[()\\]")
_SY_WS_OR_COMMENT = rb"(?:[\x00\x09\x0a\x0c\x0d\x20]++|%[^\r\n]*+)*+"
_SY_WS_OR_COMMENT_1 = rb"(?:[\x00\x09\x0a\x0c\x0d\x20]++|%[^\r\n]*+)+"
_SY_OBJ_HEADER_RE = re.compile(
    _SY_WS_OR_COMMENT
    + rb"([0-9]+)"
    + _SY_WS_OR_COMMENT_1
    + rb"([0-9]+)"
    + _SY_WS_OR_COMMENT_1
    + rb"obj(?=[\x00\x09\x0a\x0c\x0d\x20()<>\[\]{}/%]|$)"
)
_TRAILER_MISREAD_RE = re.compile(r"stream <input> \(trailer, offset [0-9]+\): ")
_WARN_OBJ_AT_RE = re.compile(r"\(object ([0-9]+) ([0-9]+), offset [0-9]+\)")
_HEX_ESCAPE_RE = re.compile(rb"#([0-9A-Fa-f]{2})")
_RULE_A_UNCHECKED = object()
# Raw number-run scan (#220 round 9): a single linear C pass for any run of
# PDF number characters ('0'-'9', '+', '-', '.') longer than PDFium's 256 bytes.
# Lookbehind (#220 round 11) anchors each match at the run's first character.
_RAW_LONG_RUN_RE = re.compile(rb"(?<![0-9+\-.])[0-9+\-.]{257,}")

# Single-line hex strings excused from the raw run scan (#220 round 10): a `<`
# not preceded by `<`, then only hex digits, space, tab, form feed or NUL (no CR
# or LF anywhere), then `>`. Interior holds no `<` or `>`, so matched spans are
# disjoint and non-overlapping; possessive inner quantifier keeps finditer linear.
_HEX_LINE_SPAN_RE = re.compile(rb"(?<!<)<[0-9A-Fa-f \t\f\x00]*+>")


# Test for runs before tokenizing. Translate only one bounded window at a
# time, overlapping by one less than the shortest run we are looking for.
_NUMBER_BYTES = bytes(c in b"0123456789+-." for c in range(256))
_OBJECT_RUN = b"\x01" * 257
_CONTENT_RUN = b"\x01" * 256


def _has_number_run(data: bytes, start: int, end: int, run: bytes) -> bool:
    for pos in range(start, end - len(run) + 1, 65536):
        stop = min(end, pos + 65536 + len(run) - 1)
        if run in data[pos:stop].translate(_NUMBER_BYTES):
            return True
    return False


def _first_unexcused_long_run(data: bytes) -> int | None:
    """Byte length of the first >256-byte number-character run not wholly inside
    a single-line hex span, or None. One merged two-pointer pass stepping through
    the two `finditer` iterators directly (no `list()` of spans, constant extra
    memory): the span cursor only advances forward and no span is ever rescanned
    per run."""
    if not _has_number_run(data, 0, len(data), _OBJECT_RUN):
        return None
    spans = _HEX_LINE_SPAN_RE.finditer(data)
    span = next(spans, None)
    for run in _RAW_LONG_RUN_RE.finditer(data):
        rs, re_ = run.start(), run.end()
        while span is not None and span.end() <= rs:
            span = next(spans, None)
        if span is not None and span.start() <= rs and re_ <= span.end():
            continue
        return re_ - rs
    return None


def _syntax_tokens(data: bytes, start: int, end: int):
    """Yield (kind, s, e) tokens of PDF syntax in data[start:end].

    kind 1 is a number token (made of digits and '+', '-', '.'), kind 2 is a
    word or operator keyword, kind 0 is one non-word item (a name, a literal or
    hex string, an array or dictionary delimiter, braces). White space and
    comments yield nothing. A kind-0 token separates two numbers for the
    caller, so `11 (x) 1 R` is never read as `11 1 R` while `11 1 R` is three
    tokens. Nothing larger than a token position pair is kept; strings are
    skipped in C with `find`/`search` and never decoded or copied.
    """
    pos = start
    while pos < end:
        pos = _SY_WS_COMMENT_RE.match(data, pos, end).end()
        if pos >= end:
            break
        byte = data[pos]
        if byte == 0x2F:  # '/' name: from '/' to white space or delimiter
            m = _SY_NAME_RE.match(data, pos, end)
            npos = m.end() if m is not None else pos + 1
            yield (0, pos, npos)
            pos = npos
            continue
        if byte == 0x28:  # '(' literal string, nested parentheses and escapes
            level = 1
            p = pos + 1
            while p < end and level > 0:
                m = _SY_STR_SPECIAL_RE.search(data, p, end)
                if m is None:
                    p = end
                    break
                sp = m.start()
                if data[sp] == 0x5C:  # '\\' escapes the byte after it
                    p = sp + 2
                    continue
                level += 1 if data[sp] == 0x28 else -1
                p = sp + 1
            yield (0, pos, p)
            pos = p
            continue
        if byte == 0x3C:  # '<' hex string or '<<' dict open
            if pos + 1 < end and data[pos + 1] == 0x3C:
                yield (0, pos, pos + 2)
                pos += 2
            else:
                close = data.find(b">", pos + 1, end)
                npos = end if close < 0 else close + 1
                yield (0, pos, npos)
                pos = npos
            continue
        if byte == 0x3E:  # '>' single or '>>'
            npos = pos + 2 if (pos + 1 < end and data[pos + 1] == 0x3E) else pos + 1
            yield (0, pos, npos)
            pos = npos
            continue
        m = _SY_TOKEN_CHARS_RE.match(data, pos, end)
        if m is None:
            # A delimiter other than '(' '<' '>' ('[', ']', '{', '}', ')').
            yield (0, pos, pos + 1)
            pos += 1
            continue
        npos = m.end()
        kind = 1 if _SY_NUM_RE.fullmatch(data, pos, npos) is not None else 2
        yield (kind, pos, npos)
        pos = npos


def _int_token_value(data: bytes, span: tuple) -> int | None:
    """The integer value of a number token span `(kind, s, e)` if written as an
    integer token (optional '+' or '-' and ASCII digits alone, <= 500 bytes);
    None for reals or other spellings. Bounded before slicing so a huge token
    never copies or converts."""
    s, e = span[1], span[2]
    if e - s > 500:
        return None
    text = data[s:e]
    if _SY_INT_RE.fullmatch(text) is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _long_finding(onum: int, ogen: int, nbytes: int) -> str:
    return f"object {onum} {ogen} writes a number of {nbytes} bytes, of which PDFium reads 256"


def _ref_finding(
    buf: bytes,
    prev2: tuple | None,
    prev1: tuple | None,
    onum: int,
    ogen: int,
    gens_by_num: Mapping[int, set[int]],
) -> str | None:
    """Rule A reference detail when prev2, prev1, R are two integer tokens and
    `R` (signs and leading zeros accepted by _int_token_value), and the
    cross-reference holds `num` at other generations and not `gen`."""
    if prev2 is None or prev1 is None or prev2[0] != 1 or prev1[0] != 1:
        return None
    num = _int_token_value(buf, prev2)
    gen = _int_token_value(buf, prev1)
    if num is None or gen is None:
        return None
    gens = gens_by_num.get(num)
    if gens is None or gen in gens:
        return None
    gens_text = ", ".join(str(g) for g in sorted(gens))
    return (
        f"object {onum} {ogen} refers to {num} {gen} R, "
        f"and the cross-reference gives "
        f"object {num} with generation {gens_text}: "
        f"QPDF reads null, PDFium object {num}"
    )


def _keep_earlier(
    best: tuple[tuple[int, int], str] | None,
    key: tuple[int, int],
    detail: str,
) -> tuple[tuple[int, int], str]:
    """Keep only the single earliest finding by object (number, generation)."""
    if best is None or key < best[0]:
        return (key, detail)
    return best


def _span_tokens(data: bytes, start: int, end: int):
    """Yield (kind, s, e) PDF syntax tokens strictly inside data[start:end].

    Same lexical rules as `_syntax_tokens` (ISO 32000-1, 7.2 and 7.3), with one
    addition: kind `-1` marks an unclosed literal or hex string that reaches
    `end` without its closing delimiter, so a span caller never mistakes text
    swallowed by an unclosed string for clean syntax. Nothing is copied out
    of `data`.
    """
    pos = start
    while pos < end:
        pos = _SY_WS_COMMENT_RE.match(data, pos, end).end()
        if pos >= end:
            break
        byte = data[pos]
        if byte == 0x2F:  # '/'
            m = _SY_NAME_RE.match(data, pos, end)
            npos = m.end() if m is not None else pos + 1
            yield (0, pos, npos)
            pos = npos
            continue
        if byte == 0x28:  # '('
            level = 1
            p = pos + 1
            while p < end and level > 0:
                m = _SY_STR_SPECIAL_RE.search(data, p, end)
                if m is None:
                    p = end
                    break
                sp = m.start()
                if data[sp] == 0x5C:  # '\\'
                    p = min(end, sp + 2)
                    continue
                level += 1 if data[sp] == 0x28 else -1
                p = sp + 1
            if level > 0:
                yield (-1, pos, end)
                return
            yield (0, pos, p)
            pos = p
            continue
        if byte == 0x3C:  # '<'
            if pos + 1 < end and data[pos + 1] == 0x3C:
                yield (0, pos, pos + 2)
                pos += 2
            else:
                close = data.find(b">", pos + 1, end)
                if close < 0:
                    yield (-1, pos, end)
                    return
                yield (0, pos, close + 1)
                pos = close + 1
            continue
        if byte == 0x3E:  # '>'
            npos = pos + 2 if (pos + 1 < end and data[pos + 1] == 0x3E) else pos + 1
            yield (0, pos, npos)
            pos = npos
            continue
        m = _SY_TOKEN_CHARS_RE.match(data, pos, end)
        if m is None:
            yield (0, pos, pos + 1)
            pos += 1
            continue
        npos = m.end()
        kind = 1 if _SY_NUM_RE.fullmatch(data, pos, npos) is not None else 2
        yield (kind, pos, npos)
        pos = npos


def _uncertain_detail(onum: int, ogen: int, cause: str) -> str:
    return f"object {onum} {ogen} cannot be checked for numbers and generations: {cause}"


# An integer and the R keyword need white space between them (a comment
# ends in CR or LF). When every known number has generation zero, only
# references spelled differently from the usual " 0 R" need inspection.
# Include the leading space so a generation such as 10 still matches.
_OTHER_REF = re.compile(rb"R(?<! 0 R)(?<=[" + _SY_WS_BYTES + rb"]R)")


def _check_syntax_span(
    buf: bytes,
    start: int,
    end: int,
    onum: int,
    ogen: int,
    gens_by_num: Mapping[int, set[int]],
    *,
    stop_at_keyword: bool,
    all_have_zero: bool,
) -> str | None:
    """Rule A finding in one bounded object span, or None where clean.

    With `stop_at_keyword` (an uncompressed object), tokenizes the object's
    syntax after its `obj` header until `stream` or `endobj` inside `[start, end)`
    and never enters stream data, looking only for a reference `n g R` whose
    generation the cross-reference does not give for that number (and, for a
    compressed slot, a number token longer than 256 bytes). Bracket nesting,
    unclosed strings and a missing `endobj` are not findings of their own
    (#220 round 12): PDFium's page choice turns on those only in the trailer,
    catalog or page tree, which the open-warning check judges instead.
    """
    if all_have_zero and _OTHER_REF.search(buf, start, end) is None:
        if end - start <= 256 or not _has_number_run(buf, start, end, _OBJECT_RUN):
            return None
    prev2 = prev1 = None
    for kind, s, e in _span_tokens(buf, start, end):
        if kind == -1:
            # Unclosed string or hex string: tokens up to it were still
            # checked; stop here rather than refuse a harmless damage (#220).
            break
        if kind == 1:
            if e - s > 256:
                return _long_finding(onum, ogen, e - s)
        elif kind == 2:
            if e - s == 1 and buf[s] == 0x52:  # 'R'
                detail = _ref_finding(buf, prev2, prev1, onum, ogen, gens_by_num)
                if detail is not None:
                    return detail
            elif stop_at_keyword and e - s == 6 and buf[s:e] in (b"stream", b"endobj"):
                break
        prev2, prev1 = prev1, (kind, s, e)
    return None


def _split_tree_name(data: bytes, start: int, end: int) -> bool:
    """A raw vertical tab within a name or just before its slash (#316).

    QPDF splits at the byte, PDFium keeps it. The syntax scanner keeps it
    too, so /Count followed by 0x0B and 1 is one name. A #0B escape has no
    such effect. Look only inside the dictionary or array, skipping comments,
    strings and any stream data following the dictionary.
    """
    if data.find(b"\x0b", start, end) < 0:
        return False
    depth = 0
    for kind, s, e in _span_tokens(data, start, end):
        if kind == 2 and e - s == 6 and data[s:e] in (b"stream", b"endobj"):
            break
        if kind != 0:
            continue
        if data[s] == 0x2F:  # '/'
            if (s > start and data[s - 1] == 0x0B) or data.find(b"\x0b", s, e) >= 0:
                return True
        elif data[s] == 0x5B or data.startswith(b"<<", s, e):  # '[' or '<<'
            depth += 1
        elif data[s] == 0x5D or data.startswith(b">>", s, e):  # ']' or '>>'
            depth -= 1
            if depth == 0:
                break
    return False


def _split_trailer_name(data: bytes, header: int) -> bool:
    """Check the active trailer, including a cross-reference stream whose
    own object need not appear in the table. Follow startxref from the
    header rather than looking for 'trailer' in arbitrary stream data."""
    section = _last_section_offset(data, header, 0)
    if section is None or not _SECTION.match(data, section, section + _REACH):
        return False
    # The first dictionary is the trailer after a classic table, or the
    # stream dictionary after the indirect object header.
    return _split_tree_name(data, section, len(data))


def _tokens_read_otherwise(
    data: bytes,
    pdf: pikepdf.Pdf,
    table: Mapping[tuple[int, int], pikepdf.XrefEntry],
    *,
    page_tree: set[tuple[int, int]],
    bad_pdf_header: bool = False,
) -> str | None:
    """Rule A (#220, lazy) file-span and number checks: the detail of a finding, or
    None. Refuses when its raw bytes hold a run of number characters of more
    than 256 bytes outside a single-line hex string (`0`-`9`, `+`, `-` or `.`,
    in comments, literal strings and stream data included; single-line hex
    spans stepped through one `finditer` iterator and merged with run matches
    in one forward pass without materializing spans — over-refusal outside hex
    strings accepted), or an object the latest cross-reference names as in use
    writes a reference `n g R` whose number the cross-reference holds at another
    generation and not `g`, or an in-use object's span lacks a matching `n g obj`
    header at its cross-reference offset, or an object stream cannot be decoded
    cleanly or has a header token over 256 bytes. Type-1 entries at offset 0 are
    skipped (both engines read them as null, round 12). Compressed slots are
    also checked for >256-byte numbers (hidden inside compressed data); strings,
    hex strings, names and comments are skipped by the tokenizer, and bracket or
    string-closing damage is judged by open-time mis-read warnings on the
    trailer, catalog and page tree. In these objects alone also check the
    spelling of names for raw 0x0B (#316), using the same decoded slots."""
    raw_run_len = _first_unexcused_long_run(data)
    if raw_run_len is not None:
        run_len = raw_run_len
        return (
            f"the file holds a run of {run_len} number characters, "
            "more than 256, which PDFium may read cut short"
        )
    # Origin start checked at <= 1023 separately from the version spelling
    # (full _HEADER match over data, no endpos cut); rejected when QPDF warns.
    heading = _HEADER.search(data)
    if heading is None or heading.start() > 1023 or bad_pdf_header:
        held = sorted(k for k, e in table.items() if e.type in (1, 2) and k[0] != 0)
        onum, ogen = held[0] if held else (0, 0)
        return _uncertain_detail(
            onum,
            ogen,
            "PDF header origin is past byte 1023 or QPDF cannot find the PDF header",
        )
    header = heading.start()
    n_file = len(data)
    gens_by_num: dict[int, set[int]] = {}
    type1_starts: list[int] = []
    uncompressed: list[tuple[int, int, int]] = []
    by_stm: dict[int, list[tuple[int, int, int]]] = {}
    for (number, gen), entry in table.items():
        if entry.type in (1, 2) and number != 0:
            gens_by_num.setdefault(number, set()).add(gen)
        if entry.type == 1:
            # Offset 0 is exempt from span checking (#220 round 12: both
            # engines read such an object as null).
            if entry.offset == 0:
                continue
            start = header + entry.offset
            type1_starts.append(start)
            if number != 0:
                uncompressed.append((number, gen, start))
        elif entry.type == 2:
            stm_num = entry.obj_stream_number
            idx = entry.obj_stream_index
            if stm_num is not None and idx is not None:
                by_stm.setdefault(stm_num, []).append((number, gen, idx))

    ordered_starts = sorted(set(type1_starts))
    next_start = {
        s: ordered_starts[i + 1] if i + 1 < len(ordered_starts) else n_file
        for i, s in enumerate(ordered_starts)
    }

    best: tuple[tuple[int, int], str] | None = None
    split_name: str | None = None

    def note(key: tuple[int, int], detail: str) -> None:
        nonlocal best
        best = _keep_earlier(best, key, detail)

    all_have_zero = all(0 in gens for gens in gens_by_num.values())

    def check_object(
        buf: bytes, start: int, end: int, number: int, gen: int, *, stop_at_keyword: bool
    ) -> None:
        nonlocal split_name
        detail = _check_syntax_span(
            buf,
            start,
            end,
            number,
            gen,
            gens_by_num,
            stop_at_keyword=stop_at_keyword,
            all_have_zero=all_have_zero,
        )
        if detail is not None:
            note((number, gen), detail)
        elif split_name is None and (number, gen) in page_tree:
            if _split_tree_name(buf, start, end):
                split_name = f"object {number} {gen} of the catalog or page tree"

    # Group entries by start so the header regex is matched once per distinct
    # offset (#220 round 11: thousands of entries at one offset never rescan
    # the whitespace/comments before the header once per entry). Only the entry
    # whose object number and generation equal the header's can match, so at
    # most one object is checked per distinct offset as well.
    by_start: dict[int, list[tuple[int, int]]] = {}
    for onum, ogen, start in uncompressed:
        by_start.setdefault(start, []).append((onum, ogen))
    header_at_start: dict[int, tuple[re.Match[bytes] | None, int | None, int | None]] = {}
    for start in sorted(by_start):
        span_end = min(next_start[start], n_file)
        m = _SY_OBJ_HEADER_RE.match(data, start, span_end) if 0 <= start < n_file else None
        hn: int | None = None
        hg: int | None = None
        if m is not None and len(m.group(1)) <= 20 and len(m.group(2)) <= 20:
            hn, hg = int(m.group(1)), int(m.group(2))
        else:
            m = None
        header_at_start[start] = (m, hn, hg)

    for start in sorted(by_start):
        span_end = min(next_start[start], n_file)
        m, hn, hg = header_at_start[start]
        for onum, ogen in by_start[start]:
            if m is None or hn != onum or hg != ogen:
                note(
                    (onum, ogen),
                    _uncertain_detail(
                        onum, ogen, "no matching n g obj header at its cross-reference offset"
                    ),
                )
                continue
            check_object(data, m.end(), span_end, onum, ogen, stop_at_keyword=True)

    for stm_num in sorted(by_stm):
        slots = sorted(by_stm[stm_num])
        parts = _object_stream_parts(pdf, stm_num)
        if parts is None:
            onum, ogen, _ = slots[0]
            note(
                (onum, ogen),
                _uncertain_detail(onum, ogen, f"object stream {stm_num} 0 could not be decoded"),
            )
            continue
        body, _numbers, bounds = parts
        # Header token over 256 bytes (#220 round 11; PDFium reads at most 256).
        # Checked here with the 2-arg _object_stream_parts signature unchanged.
        stream_obj = pdf.get_object(stm_num, 0)
        first_b = stream_obj.get("/First") if isinstance(stream_obj, pikepdf.Stream) else None
        if isinstance(first_b, int) and 0 <= first_b <= len(body):
            head_tokens = re.split(rb"[\x00\t\n\x0c\r ]+", body[:first_b].strip(b"\x00\t\n\x0c\r "))
            long_tok = next((len(t) for t in head_tokens if len(t) > 256), None)
        else:
            long_tok = None
        if long_tok is not None:
            onum, ogen, _ = slots[0]
            note(
                (onum, ogen),
                f"object stream {stm_num} 0 header token of {long_tok} bytes "
                "is longer than 256 bytes, of which PDFium reads 256",
            )
            continue
        for onum, ogen, idx in slots:
            if not 0 <= idx < len(bounds):
                note(
                    (onum, ogen),
                    _uncertain_detail(onum, ogen, "span outside its decoded object stream"),
                )
                continue
            start, finish = bounds[idx]
            if not (0 <= start <= finish <= len(body)):
                note(
                    (onum, ogen),
                    _uncertain_detail(onum, ogen, "span outside its decoded object stream"),
                )
                continue
            check_object(body, start, finish, onum, ogen, stop_at_keyword=False)
        # Release this decoded body before the next stream is decoded.
        parts = None
        body = None
    if best is not None:
        return best[1]
    if split_name is None and _split_trailer_name(data, header):
        split_name = "the trailer"
    if split_name is not None:
        return (
            f"in {split_name}, QPDF treats a raw 0x0B in or next to a name as white space "
            "and PDFium does not, so they may select different pages"
        )
    return None


# --- widgets and their fields, as written ---------------------------------------

# The field keys a FieldEntry holds, as PDF names.
_FIELD_KEYS = ("/T", "/TU", "/FT", "/Ff", "/V", "/DV", "/Opt")
# The keys a WidgetEntry reads from the widget itself, as PDF names.
_WIDGET_KEYS = ("/Rect", "/F", "/AS")
# The keys it takes from /MK and /BS, as pairs of the PDF name and the bytes key.
_MK_KEYS = (("/BC", b"MK/BC"), ("/BG", b"MK/BG"))
_BS_KEYS = (("/W", b"BS/W"), ("/S", b"BS/S"))


class _Kept:
    """Plain data kept per document so that a shared object converts once.

    A value, a parent or a /Kids array named by thousands of dictionaries is
    converted once per document, not once per dictionary that names it. The
    stores are keyed by object number and generation, the states and the
    entries of /MK and /BS one store per role, so that one object can play two
    (issue #36, decision 7). Nothing is dropped before close().
    """

    def __init__(self) -> None:
        self.written: dict[tuple[int, int, int], Written] = {}
        self.fields: dict[tuple[int, int], FieldEntry] = {}
        self.kids: dict[tuple[int, int], Kids] = {}
        self.direct_kids: dict[tuple[int, int], Kids] = {}
        self.n_states: dict[tuple[int, int], StateKeys] = {}
        self.ap_n_states: dict[tuple[int, int], StateKeys] = {}
        self.mk: dict[tuple[int, int], dict[bytes, Written]] = {}
        self.bs: dict[tuple[int, int], dict[bytes, Written]] = {}
        self.widgets: dict[tuple[int, int], WidgetEntry] = {}
        # The normal appearances, without their content (_quiet_annotation).
        self.appearances: dict[tuple[int, int], SelectedAppearance] = {}
        self.tree: FieldTree | None = None
        self.tree_walked = False
        # For a per-call _QuietView: the filters of its open view, and subtype names.
        self.filters: _Filters | None = None
        self.ap_subtypes: dict = {}


def _written(value: object, depth: int, kept: _Kept) -> Written:
    """A value as the file writes it; an indirect one is converted once per depth."""
    if isinstance(value, pikepdf.Object) and value.is_indirect:
        key = (*value.objgen, depth)
        if key in kept.written:
            return kept.written[key]
        written = _converted(value, depth, kept)
        kept.written[key] = written
        return written
    return _converted(value, depth, kept)


def _converted(value: object, depth: int, kept: _Kept) -> Written:
    if value is None:
        return Written("null", None)
    if isinstance(value, bool):
        return Written("boolean", value)
    if isinstance(value, int):
        return Written("integer", value)
    if isinstance(value, Decimal):
        number = float(value)
        return Written("real", number) if math.isfinite(number) else Written("other", None)
    if isinstance(value, pikepdf.String):
        return Written("string", bytes(value))
    if isinstance(value, pikepdf.Name):
        data = _name_bytes(value)
        return Written("name", data) if data is not None else Written("invalid name", None)
    if isinstance(value, pikepdf.Array):
        if depth >= 2:
            return Written("other", None)
        return Written("array", tuple(_written(item, depth + 1, kept) for item in value))
    if isinstance(value, pikepdf.Stream):
        return Written("stream", None)
    if isinstance(value, pikepdf.Dictionary):
        return Written("dictionary", None)
    return Written("other", None)


# A name without bytes (_name_bytes), in the reasons given for it.
_STRAY_NAME = "a name with a # not followed by two hexadecimal digits"


def _content_name(name: pikepdf.Name) -> pikepdf.Name:
    """A name an operator of a content stream takes, checked to have bytes.

    A name without bytes (_name_bytes: QPDF holds a NUL in place of the #,
    PDFium reads it otherwise) is not taken: _CannotCount, since what the
    engines make of the stream may then differ, as of an object QPDF mis-reads
    (issue #62's rule). QPDF's warning about it names the content stream and an
    offset, not an object in the form that rule looks for (measured), so that
    rule does not see it by itself.
    """
    if _name_bytes(name) is None:
        raise _CannotCount(f"{_STRAY_NAME} in a content stream")
    return name


def _name_bytes(name: pikepdf.Name) -> bytes | None:
    """The bytes of a name, without its slash, #xx resolved.

    None where the name writes a # not followed by two hexadecimal digits,
    which ISO 32000-2 (7.3.5) does not allow: QPDF holds such a # as a NUL,
    resolves what follows it, and warns; PDFium reads the two characters
    after it as hexadecimal digits, one that is none as 0, and keeps a #
    among the last two characters (measured), so the name has no bytes. A
    name holds no NUL otherwise: QPDF refuses #00. unparse() writes the NUL
    back as a #, which can then read as an escape, as in #4#31.
    """
    data = bytes(name)
    return None if b"\x00" in data else data[1:]


def _key_bytes(key: str) -> bytes | None:
    """The bytes of a key of /AP /N, without its slash.

    None where the key writes a # not followed by two hexadecimal digits
    (_name_bytes), which pikepdf gives as a NUL (measured): a name holds no
    NUL otherwise, since QPDF refuses one.
    """
    if "\x00" in key:
        return None
    return key.encode("utf-8", "surrogateescape")[1:]


def _field_entry(dictionary: pikepdf.Dictionary, kept: _Kept) -> FieldEntry:
    """A field dictionary's own entries; an indirect one is converted once."""
    if dictionary.is_indirect and dictionary.objgen in kept.fields:
        return kept.fields[dictionary.objgen]
    entries: dict[bytes, Written] = {}
    for key in _FIELD_KEYS:
        value = _looked_up(dictionary, key)
        if value is not None:
            entries[key.encode("ascii")[1:]] = _written(value, 0, kept)
    objgen = dictionary.objgen if dictionary.is_indirect else None
    kids = _looked_up(dictionary, "/Kids")
    entry = FieldEntry(
        object_number=objgen[0] if objgen else None,
        generation=objgen[1] if objgen else None,
        entries=MappingProxyType(entries),
        kids=isinstance(kids, pikepdf.Array),
        kids_invalid=kids is not None and not isinstance(kids, pikepdf.Array),
        subtype_widget=_looked_up(dictionary, "/Subtype") == pikepdf.Name("/Widget"),
    )
    if dictionary.is_indirect:
        kept.fields[dictionary.objgen] = entry
    return entry


def _kids(array: pikepdf.Array) -> Kids:
    """The entries of one /Kids array, with the positions of its widgets."""
    entries: list[KidEntry] = []
    positions: dict[tuple[int, int], list[int]] = {}
    widgets = 0
    all_widgets = True
    for item in array:
        dictionary = isinstance(item, pikepdf.Dictionary)
        objgen = item.objgen if dictionary and item.is_indirect else None
        widget = dictionary and item.get("/Subtype") == pikepdf.Name("/Widget")
        entries.append(
            KidEntry(objgen[0] if objgen else None, objgen[1] if objgen else None, widget)
        )
        if widget:
            if objgen is not None:
                positions.setdefault(objgen, []).append(widgets)
            widgets += 1
        else:
            all_widgets = False
    return Kids(
        tuple(entries),
        MappingProxyType({key: tuple(value) for key, value in positions.items()}),
        all_widgets,
        any(len(places) > 1 for places in positions.values()),
    )


def _parent_kids(dictionary: pikepdf.Dictionary, kept: _Kept) -> Kids | None:
    """The /Kids of the widget's own /Parent; the array is read once per document."""
    parent = _looked_up(dictionary, "/Parent")
    if not (isinstance(parent, pikepdf.Dictionary) and parent.is_indirect):
        return None
    return _field_kids(parent, kept)


def _field_kids(parent: pikepdf.Dictionary, kept: _Kept) -> Kids | None:
    kids_value = _looked_up(parent, "/Kids")
    if not isinstance(kids_value, pikepdf.Array):
        return None
    if kids_value.is_indirect:
        store, key = kept.kids, kids_value.objgen
    else:
        # A direct array is kept by the indirect parent that holds it, so that
        # parents sharing one array share one Kids.
        if not parent.is_indirect:
            return _kids(kids_value)
        store, key = kept.direct_kids, parent.objgen
    if key not in store:
        store[key] = _kids(kids_value)
    return store[key]


def _taken(source: pikepdf.Dictionary, names, kept: _Kept) -> dict[bytes, Written]:
    taken = {}
    for pdf_key, bytes_key in names:
        value = _looked_up(source, pdf_key)
        if value is not None:
            taken[bytes_key] = _written(value, 0, kept)
    return taken


def _sub_entries(
    source: pikepdf.Dictionary, names, store: dict, kept: _Kept
) -> dict[bytes, Written]:
    """Entries taken from /MK or /BS; an indirect one is converted once per role."""
    if source.is_indirect:
        if source.objgen in store:
            return dict(store[source.objgen])
        taken = _taken(source, names, kept)
        store[source.objgen] = taken
        return dict(taken)
    return _taken(source, names, kept)


def _states(n: pikepdf.Dictionary, ap: pikepdf.Dictionary, kept: _Kept) -> StateKeys:
    """The keys of an /N dictionary in QPDF's order; converted once per role."""
    if n.is_indirect:
        store, key = kept.n_states, n.objgen
    elif ap.is_indirect:
        store, key = kept.ap_n_states, ap.objgen
    else:
        return StateKeys(_key_bytes(key) for key in n)
    if key not in store:
        store[key] = StateKeys(_key_bytes(key) for key in n)
    return store[key]


def _widget_entry(
    dictionary: pikepdf.Dictionary, annotation: AnnotationEntry, kept: _Kept
) -> WidgetEntry:
    """One widget of a page, its own entries and the chain of dictionaries above it."""
    entries: dict[bytes, Written] = {}
    for key in _WIDGET_KEYS:
        value = _looked_up(dictionary, key)
        if value is not None:
            entries[key.encode("ascii")[1:]] = _written(value, 0, kept)
    mk = _looked_up(dictionary, "/MK")
    mk_invalid = mk is not None and not isinstance(mk, pikepdf.Dictionary)
    if not mk_invalid and mk is not None:
        entries.update(_sub_entries(mk, _MK_KEYS, kept.mk, kept))
    bs = _looked_up(dictionary, "/BS")
    bs_invalid = bs is not None and not isinstance(bs, pikepdf.Dictionary)
    if not bs_invalid and bs is not None:
        entries.update(_sub_entries(bs, _BS_KEYS, kept.bs, kept))
    ap = _looked_up(dictionary, "/AP")
    states: StateKeys | None = None
    states_invalid = False
    if ap is not None:
        if not isinstance(ap, pikepdf.Dictionary):
            states_invalid = True
        else:
            n = _looked_up(ap, "/N")
            if isinstance(n, pikepdf.Dictionary):
                states = _states(n, ap, kept)
            elif n is not None and not isinstance(n, pikepdf.Stream):
                states_invalid = True
    chain: list[FieldEntry] = [_field_entry(dictionary, kept)]
    seen = {dictionary.objgen} if dictionary.is_indirect else set()
    current = dictionary
    chain_loops = chain_cut = parent_invalid = False
    while True:
        parent = _looked_up(current, "/Parent")
        if parent is None:
            break
        if not isinstance(parent, pikepdf.Dictionary):
            parent_invalid = True
            break
        if len(chain) >= 33:
            chain_cut = True
            break
        if parent.is_indirect and parent.objgen in seen:
            chain_loops = True
            break
        chain.append(_field_entry(parent, kept))
        if parent.is_indirect:
            seen.add(parent.objgen)
        current = parent
    return WidgetEntry(
        annotation=annotation,
        entries=MappingProxyType(entries),
        states=states,
        states_invalid=states_invalid,
        mk_invalid=mk_invalid,
        bs_invalid=bs_invalid,
        chain=tuple(chain),
        chain_loops=chain_loops,
        chain_cut=chain_cut,
        parent_invalid=parent_invalid,
        parent_kids=_parent_kids(dictionary, kept),
        own_kids=_field_kids(dictionary, kept) if chain[0].kids else None,
    )


class _TreeWalk:
    """The state of one walk of the field tree, and its identity rules."""

    def __init__(self, kept: _Kept) -> None:
        self.kept = kept
        self.entries: list[FieldEntry] = []
        self.dictionaries: list[object] = []
        self.kids: list[tuple[int | None, ...] | None] = []
        self.parents: list[int | None] = []
        self.matches: list[bool] = []
        self.reached: list[bool] = []
        # A node's identity: an objgen for an indirect one, otherwise what
        # holds it and its position there.
        self.index_of: dict[object, int] = {}
        self.arrays_done: dict[tuple[int, int], tuple[int | None, ...]] = {}
        self.arrays_active: set[tuple[int, int]] = set()
        self.array_nodes: dict[tuple[int, int], list[int]] = {}
        self.array_marked: set[tuple[int, int]] = set()
        self.active_nodes: set[int] = set()
        self.kids_loop = False
        # Nodes whose /Kids is an array still being walked: their kids are that
        # array's, filled in when its walk ends.
        self.array_waiting: dict[tuple[int, int], list[int]] = {}
        self.cut = False


def _tree_entry(
    entry: object, key: object, parent: int | None, level: int, walk: _TreeWalk
) -> int | None:
    """One entry of /Fields or of a /Kids array: its node's index, or None.

    Called once per entry, so that a test can count the steps of a walk.
    """
    if not isinstance(entry, pikepdf.Dictionary):
        return None
    if entry.is_indirect:
        key = entry.objgen
    if key in walk.index_of:
        index = walk.index_of[key]
        if index in walk.active_nodes:
            walk.kids_loop = True
        walk.reached[index] = True
        return index
    index = len(walk.entries)
    walk.index_of[key] = index
    walk.entries.append(_field_entry(entry, walk.kept))
    walk.dictionaries.append(entry)
    walk.kids.append(None)
    walk.parents.append(parent)
    walk.matches.append(_parent_matches(entry, parent, walk))
    walk.reached.append(False)
    kids_value = _looked_up(entry, "/Kids")
    if isinstance(kids_value, pikepdf.Array):
        if level >= 32:
            walk.cut = True
        else:
            walk.active_nodes.add(index)
            walk.kids[index] = _walk_kids(kids_value, key, index, level, walk)
            walk.active_nodes.remove(index)
    else:
        walk.kids[index] = ()
    return index


def _parent_matches(entry: pikepdf.Dictionary, parent: int | None, walk: _TreeWalk) -> bool:
    """Whether the node's /Parent is the dictionary of the node it was reached through."""
    named = _looked_up(entry, "/Parent")
    if parent is None:
        return named is None
    if not (isinstance(named, pikepdf.Dictionary) and named.is_indirect):
        return False
    above = walk.dictionaries[parent]
    return above.is_indirect and above.objgen == named.objgen


def _walk_kids(
    array: pikepdf.Array, node_key: object, node_index: int, level: int, walk: _TreeWalk
) -> tuple[int | None, ...]:
    """The node indices of a /Kids array's entries; an indirect one is walked once."""
    if not array.is_indirect:
        return _kids_entries(array, (node_key, "direct kids"), node_index, level, walk)
    key = array.objgen
    if key in walk.arrays_done:
        if key not in walk.array_marked:
            walk.array_marked.add(key)
            for held in walk.array_nodes[key]:
                walk.reached[held] = True
        return walk.arrays_done[key]
    if key in walk.arrays_active:
        walk.kids_loop = True
        # A loop through the array: it is not walked again. The node gets its
        # kids when the walk of the array ends, and they count as met again.
        walk.array_waiting.setdefault(key, []).append(node_index)
        return ()
    walk.arrays_active.add(key)
    try:
        kids = _kids_entries(array, key, node_index, level, walk)
    finally:
        walk.arrays_active.discard(key)
    walk.arrays_done[key] = kids
    walk.array_nodes[key] = [index for index in kids if index is not None]
    waiting = walk.array_waiting.pop(key, [])
    for node in waiting:
        walk.kids[node] = kids
    if waiting:
        walk.array_marked.add(key)
        for held in walk.array_nodes[key]:
            walk.reached[held] = True
    return kids


def _kids_entries(
    array: pikepdf.Array, holder_key: object, parent_index: int, level: int, walk: _TreeWalk
) -> tuple[int | None, ...]:
    kids = []
    for position, item in enumerate(array):
        kids.append(_tree_entry(item, (holder_key, position), parent_index, level + 1, walk))
    return tuple(kids)


def _field_tree(pdf: pikepdf.Pdf, kept: _Kept) -> FieldTree | None:
    """The field tree from /AcroForm /Fields, each node once, depth first."""
    acroform = pdf.Root.get("/AcroForm")
    if acroform is None:
        return None
    if not isinstance(acroform, pikepdf.Dictionary):
        return FieldTree((), (), True, False)
    fields = acroform.get("/Fields")
    if not isinstance(fields, pikepdf.Array):
        return FieldTree((), (), True, False)
    walk = _TreeWalk(kept)
    holder = fields.objgen if fields.is_indirect else "fields"
    roots = []
    invalid = False
    for position, item in enumerate(fields):
        if not isinstance(item, pikepdf.Dictionary):
            invalid = True
        roots.append(_tree_entry(item, (holder, position), None, 0, walk))
    nodes = tuple(
        FieldNode(entry, kids, parent, matches, reached)
        for entry, kids, parent, matches, reached in zip(
            walk.entries, walk.kids, walk.parents, walk.matches, walk.reached, strict=True
        )
    )
    return FieldTree(nodes, tuple(roots), invalid, walk.cut, kids_loop=walk.kids_loop)


def _inherited(page: pikepdf.Dictionary, key: str) -> object:
    """The value of an inheritable key on the page or its nearest ancestor."""
    return _inherited_from(page, key)[0]


def _inherited_from(page: pikepdf.Dictionary, key: str) -> tuple[object, pikepdf.Dictionary]:
    """The value of an inheritable key, and the page or ancestor it is on; None
    and the page where there is none.

    The chain of /Parent is followed as far as it goes, and never twice
    through the same object. The first value found counts, also when it is
    not usable, as in PDFium. pikepdf does not show a key whose value is
    null, so an explicit null counts as absent, as ISO 32000 says; PDFium
    stops at it instead, so #11's cross-check sees such a page as a
    disagreement.
    """
    node: object = page
    seen: set[tuple[int, int]] = set()
    while isinstance(node, pikepdf.Dictionary):
        value = node.get(key)
        if value is not None:
            return value, node
        if node.is_indirect:
            if node.objgen in seen:
                break
            seen.add(node.objgen)
        node = node.get("/Parent")
    return None, page


# PDFium parses a form XObject drawn at a nesting depth of 1 to 40 below the
# content that draws it, and gives one drawn deeper as a form without objects.
# An appearance starts its own 40 levels (measured, issue G1). A tiling
# pattern, a soft mask group and a Type 3 glyph do not continue the levels of
# where they are used (measured); they are counted from depth 0 as well, which
# can only count more.
_FORM_DEPTH = 40


# A warning of QPDF's parser about one object: "(object 12 0, offset 345)".
# Unless relaxed by #195 below, such a warning leaves the page uncountable.
# PDFium may read more (measured, 2026-10-01: a name with a #00, an integer
# beyond 64 bits, a wrong or missing /Length, a broken hex string). The
# page-tree repairs of the walked view name no offset, the recoveries of a
# content stream name no object, and a stream cut short gives no such warning,
# so those warnings alone do not prevent counting.
_MISREAD = re.compile(r"\(object \d+ \d+, offset \d+\)")
_KEPT_NAME = re.compile(r"\): name with stray # will not work with PDF >= 1\.2$")
# Relaxed duplicate-key warnings (#195; maintainer consent of 2026-12-23, recorded
# in #195). Each regex matches the whole warning string with fullmatch: nothing
# before the input prefix and nothing after the fixed sentence is allowed, so an
# extra text or another warning in the same string is not relaxed.
_DUP_KEY_OBJECT = re.compile(
    r"stream <input> \(object (\d+) (\d+), offset (\d+)\): "
    r"dictionary has duplicated key /(.*); last occurrence overrides earlier ones",
    re.DOTALL,
)
# The four keys of /Encrypt's own object that may be considered by the duplicate-key
# relaxation (task-176 decision: the set is exactly these four; /O, /U, /V, /StmF,
# /StrF and /CFM never relax on /Encrypt, even for integer values). The value
# allowlist below applies on top: with integer-only duplicated values /R, /P and
# /Length relax while /Filter (whose values are names) keeps counting.
_ENCRYPT_LAST_KEYS = frozenset({"R", "P", "Length", "Filter"})

# Raw lexical scanning for duplicate entries in written bytes (review 1-2, 5):
# names stop on every byte QPDF or PDFium takes for white space, 0x80 and 0xFF
# included, and on delimiters, so no byte PDFium splits a name on is inside a key.
_RAW_WS = frozenset(b"\x00\t\n\x0c\r ")
_RAW_NAME_STOP = frozenset(b"\x00\t\n\x0b\x0c\r \x80\xff()<>[]{}/%")
_RAW_HEX = frozenset(b"0123456789abcdefABCDEF")


def _skip_raw_ws(data: bytes, i: int, end: int) -> int:
    while i < end:
        b = data[i]
        if b in _RAW_WS:
            i += 1
        elif b == 0x25:  # %
            i += 1
            while i < end and data[i] not in (0x0D, 0x0A):
                i += 1
        else:
            break
    return i


def _literal_end(data: bytes, i: int, end: int) -> int | None:
    """End after the `)` closing a literal string at `data[i] == '('`, None if open."""
    depth = 1
    i += 1
    while i < end and depth:
        b = data[i]
        if b == 0x5C:  # backslash: escapes the next byte
            i += 2
            continue
        if b == 0x28:
            depth += 1
        elif b == 0x29:
            depth -= 1
        i += 1
    return i if depth == 0 and i <= end else None


# PDFium 161.0.8216.0 token buffer (branch chromium/8216, read-only, BSD-3-Clause):
# core/fpdfapi/parser/cpdf_syntax_parser.h:131 has word_buffer_ of 257 bytes and
# Narrowest duplicated-value allowlist (#195 round-8 decision): relax only
# uncompressed objects of a file whose PDF header starts at byte 0 (the shape
# the corpus duplicate, /Length of image streams in general 48, needs).
# Both duplicated values must be plain decimal integers with an optional `-`
# and at most 7 digits (no `+`, no real, not part of an `N G R` reference).
# Names, booleans, null, arrays and dictionaries as duplicated values are not
# relaxed. The duplicated key itself is a non-empty plain name of 1..84 raw
# bytes after `/` (bytes 0x21..0x7E, no `#`), and the object's value span has
# bracket/dictionary nesting depth <= 32 (PDFium stops parsing nested
# dictionaries before 128 levels and misreads 64 levels). Objects in object
# streams and dictionaries in content streams never relax.
_DUP_VALUE_NAME_RAW_MAX = 84
_DUP_VALUE_INT_DIGITS_MAX = 7
_DUP_VALUE_DEPTH_MAX = 32
_INT_TOKEN_RE = re.compile(rb"[+-]?[0-9]+")


def _decode_raw_name(raw: bytes) -> bytes | None:
    """Bytes of a PDF name token body after `#xx` decoding, None if any `#` is
    not followed by exactly two hex digits (stray #)."""
    decoded = bytearray()
    k = 0
    n = len(raw)
    while k < n:
        c = raw[k]
        if c == 0x23:  # #
            h = raw[k + 1 : k + 3]
            if len(h) != 2 or any(ch not in _RAW_HEX for ch in h):
                return None
            decoded.append(int(h, 16))
            k += 3
        else:
            decoded.append(c)
            k += 1
    return bytes(decoded)


def _safe_dup_name(body: bytes) -> bool:
    """Non-empty name body (after `/`) within the key rule: 1 to 84 raw bytes,
    each byte in 0x21..0x7E and none `#` (so raw bytes are the decoded name)."""
    return 1 <= len(body) <= _DUP_VALUE_NAME_RAW_MAX and all(
        0x21 <= b <= 0x7E and b != 0x23 for b in body
    )


def _value_at(data: bytes, i: int, end: int, depth: int = 0) -> tuple[int, bool] | None:
    """After skipping white space, `(end, plain_int)` of one PDF value at `i`.

    `plain_int` is True only when the value itself is one plain integer token
    with an optional `-` and at most 7 ASCII digits (no `+`, no real, not an
    `N G R` reference even with signed numbers). Names, booleans, null,
    strings, arrays, dictionaries and every other token give False while
    their whole well-formed byte span is still scanned so enclosing pairs
    stay aligned. Values nested deeper than `_DUP_VALUE_DEPTH_MAX` give None.
    None also where no well-formed value span ends before `end`."""
    i = _skip_raw_ws(data, i, end)
    if i >= end or depth > _DUP_VALUE_DEPTH_MAX:
        return None
    b = data[i]
    if b == 0x2F:  # / name: never a duplicated value in this allowlist
        j = i + 1
        while j < end and data[j] not in _RAW_NAME_STOP:
            j += 1
        return (j, False)
    if b == 0x28:  # ( literal string
        e = _literal_end(data, i, end)
        return None if e is None else (e, False)
    if b == 0x3C:  # < hex string or << dictionary
        if i + 1 < end and data[i + 1] == 0x3C:
            pos = i + 2
            while True:
                pos = _skip_raw_ws(data, pos, end)
                if pos >= end:
                    return None
                if data[pos : pos + 2] == b">>":
                    return (pos + 2, False)
                if data[pos] != 0x2F:
                    return None
                ke = pos + 1
                while ke < end and data[ke] not in _RAW_NAME_STOP:
                    ke += 1
                res = _value_at(data, ke, end, depth + 1)
                if res is None:
                    return None
                pos = res[0]
        e = data.find(b">", i + 1, end)
        return None if e == -1 else (e + 1, False)  # hex string
    if b == 0x5B:  # [ array
        pos = i + 1
        while True:
            pos = _skip_raw_ws(data, pos, end)
            if pos >= end:
                return None
            if data[pos] == 0x5D:
                return (pos + 1, False)
            res = _value_at(data, pos, end, depth + 1)
            if res is None:
                return None
            pos = res[0]
    if b in (0x29, 0x3E, 0x5D):  # stray closer
        return None
    j = i
    while j < end and data[j] not in _RAW_NAME_STOP:
        j += 1
    if j == i:
        return None
    tok = data[i:j]
    if _INT_TOKEN_RE.fullmatch(tok):
        # N G R with any signed/unsigned integer spelling is a reference, not int.
        p2 = _skip_raw_ws(data, j, end)
        j2 = p2
        while j2 < end and data[j2] not in _RAW_NAME_STOP:
            j2 += 1
        tok2 = data[p2:j2]
        if _INT_TOKEN_RE.fullmatch(tok2):
            p3 = _skip_raw_ws(data, j2, end)
            if (
                p3 < end
                and data[p3] == 0x52  # R
                and (p3 + 1 == end or data[p3 + 1] in _RAW_NAME_STOP)
            ):
                return (p3 + 1, False)
        digits = tok[1:] if tok.startswith(b"-") else tok
        ok = not tok.startswith(b"+") and len(digits) <= _DUP_VALUE_INT_DIGITS_MAX
        return (j, ok)
    return (j, False)


def _max_value_nesting_depth(data: bytes, s: int, e: int) -> int | None:
    """Maximum depth of `<<`/`[` nesting inside `[s, e)` (0 for a flat span,
    1 for one outer dictionary/array), skipping `%` comments, `(..)` strings
    and `<..>` hex strings; None where nesting or strings are unbalanced or
    the span does not end back at depth 0."""
    depth = max_d = 0
    i = s
    while i < e:
        b = data[i]
        if b == 0x25:  # %
            while i < e and data[i] not in (0x0D, 0x0A):
                i += 1
            continue
        if b == 0x28:  # (
            le = _literal_end(data, i, e)
            if le is None or le > e:
                return None
            i = le
            continue
        if b == 0x3C:  # < or <<
            if i + 1 < e and data[i + 1] == 0x3C:
                depth += 1
                if depth > max_d:
                    max_d = depth
                i += 2
                continue
            gt = data.find(b">", i + 1, e)
            if gt == -1:
                return None
            i = gt + 1
            continue
        if b == 0x3E and i + 1 < e and data[i + 1] == 0x3E:  # >>
            depth -= 1
            if depth < 0:
                return None
            i += 2
            continue
        if b == 0x5B:  # [
            depth += 1
            if depth > max_d:
                max_d = depth
        elif b == 0x5D:  # ]
            depth -= 1
            if depth < 0:
                return None
        i += 1
    return max_d if depth == 0 else None


def _dict_pairs(data: bytes, s: int, e: int) -> list[tuple[bytes, bytes | None, bool]] | None:
    """Top-level `(raw key body, decoded key, safe_direct)` of the dictionary
    entries in `[s, e)` (inside `<<` and `>>`), None where the dictionary's
    pairs cannot be scanned structurally. Per-pair allowlist checks are made
    in `_pairs_ok` so unrelated keys never misalign the scan."""
    pos = _skip_raw_ws(data, s, e)
    pairs: list[tuple[bytes, bytes | None, bool]] = []
    while pos < e:
        if data[pos] != 0x2F:
            return None
        ks = pos + 1
        ke = ks
        while ke < e and data[ke] not in _RAW_NAME_STOP:
            ke += 1
        raw_key = data[ks:ke]
        decoded = _decode_raw_name(raw_key)
        res = _value_at(data, ke, e, 0)
        if res is None:
            return None
        v_end, simple = res
        pairs.append((raw_key, decoded, simple))
        pos = _skip_raw_ws(data, v_end, e)
    return pairs


def _dict_end_at(data: bytes, i: int, end: int) -> int | None:
    """End after `>>` of the outer dictionary starting at `<<` at `data[i]`."""
    if data[i : i + 2] != b"<<":
        return None
    depth = 0
    while i < end:
        b = data[i]
        if b == 0x25:  # %
            i += 1
            while i < end and data[i] not in (0x0D, 0x0A):
                i += 1
            continue
        if b == 0x28:  # (
            e = _literal_end(data, i, end)
            if e is None:
                return None
            i = e
            continue
        if b == 0x3C and i + 1 < end and data[i + 1] == 0x3C:  # <<
            depth += 1
            i += 2
            continue
        if b == 0x3C:  # hex string
            e = data.find(b">", i + 1, end)
            if e == -1:
                return None
            i = e + 1
            continue
        if b == 0x3E and i + 1 < end and data[i + 1] == 0x3E:  # >>
            depth -= 1
            i += 2
            if depth == 0:
                return i
            continue
        i += 1
    return None


def _obj_header_end_at(data: bytes, offset: int, objnum: int, gen: int) -> int | None:
    """End of `<num> <gen> obj` only at exact byte `offset`, with PDF white space
    and `%` comments as separators; None on any mismatch. Never searches ahead
    of `offset` (round 8 condition (b))."""
    end = len(data)
    p = offset
    if p < 0 or p >= end:
        return None
    while p < end and 0x30 <= data[p] <= 0x39:
        p += 1
    if p - offset < 1 or p - offset > 20 or int(data[offset:p]) != objnum:
        return None
    q = _skip_raw_ws(data, p, end)
    if q == p or q >= end:
        return None
    g0 = q
    while q < end and 0x30 <= data[q] <= 0x39:
        q += 1
    if q - g0 < 1 or q - g0 > 20 or int(data[g0:q]) != gen:
        return None
    q2 = _skip_raw_ws(data, q, end)
    if q2 == q or data[q2 : q2 + 3] != b"obj":
        return None
    after = q2 + 3
    if after < end and data[after] not in _RAW_NAME_STOP:
        return None
    return after


class _DupKeyRules:
    """Which QPDF duplicate-key warnings relax for one QPDF view of a file (#195).

    Round 8 narrows relaxation to uncompressed objects at header byte 0:
    (a) the PDF header starts at byte 0 (any prefix keeps main's refusal);
    (b) the object is a type-1 entry of the latest xref table and its exact
        `N G obj` header stands at its xref offset (no search), with the
        warned dictionary inside the value span `_value_at` verifies there;
    (c) no object-stream entries (type 2) relax; (d) no content-stream warning
        relaxes. Integer-only values, the non-empty 1..84 plain key rule,
        nesting depth at most 32 and the four `/Encrypt` keys are kept.
    """

    def __init__(
        self,
        pdf: pikepdf.Pdf,
        data: bytes,
        encrypt_objgen: tuple[int, int] | None,
    ) -> None:
        self._pdf = pdf
        self._data = data
        self._encrypt_objgen = encrypt_objgen
        self._header_at_zero = _HEADER.match(data) is not None
        self._xref = None
        self._obj_cache: dict[str, bool] = {}
        # Each object's verified value span, and each dictionary's pairs by
        # decoded key, found once: an object that writes many keys twice gives
        # one warning per key, and parsing it again for each was quadratic
        # (#295).
        self._spans: dict[tuple[int, int], tuple[int, int] | None] = {}
        self._dicts: dict[tuple[int, int], dict[bytes | None, list[tuple[bytes, bool]]] | None] = {}

    def countable(self, message: str) -> bool:
        """Not a mis-read of an object: not an (object N G, offset O) warning at
        all, or a relaxed object-form duplicate-key warning."""
        if _MISREAD.search(message) is None:
            return True
        return self.relaxed(message)

    def loses_a_value(self, message: str) -> bool:
        return not self.countable(message) and _KEPT_NAME.search(message) is None

    def relaxed(self, message: str) -> bool:
        """Whether this warning is a relaxed object-form duplicate-key warning.
        Content-form warnings are never relaxed."""
        mo = _DUP_KEY_OBJECT.fullmatch(message)
        if mo is None:
            return False
        found = self._obj_cache.get(message)
        if found is None:
            found = self._object_ok(mo, message)
            self._obj_cache[message] = found
        return found

    def _xref_table(self):
        if self._xref is None:
            self._xref = self._pdf.get_xref_table()
        return self._xref

    def _object_ok(self, mo: re.Match[str], message: str) -> bool:
        objnum, gen, o = int(mo.group(1)), int(mo.group(2)), int(mo.group(3))
        key_text = mo.group(4)
        in_encrypt = self._encrypt_objgen is not None and (objnum, gen) == self._encrypt_objgen
        if in_encrypt and key_text not in _ENCRYPT_LAST_KEYS:
            return False
        if not self._header_at_zero:
            return False
        if (objnum, gen) not in self._spans:
            self._spans[(objnum, gen)] = self._value_span(objnum, gen)
        span = self._spans[(objnum, gen)]
        if span is None:
            return False
        vs, vend = span
        raw = self._data
        # QPDF's offset for a dictionary-key warning is the byte just after
        # that dictionary's opening `<<`: check `<<` there, find its `>>`, and
        # require that span to lie inside the verified value span.
        dstart = o - 2
        if dstart < vs or dstart >= len(raw) or raw[dstart:o] != b"<<":
            return False
        # By the span too: offsets that point into another object can give two
        # spans around one dictionary.
        if (dstart, vend) not in self._dicts:
            self._dicts[(dstart, vend)] = self._keys_of(dstart, vend)
        keys = self._dicts[(dstart, vend)]
        if keys is None:
            return False
        return self._pairs_ok(keys, key_text)

    def _value_span(self, objnum: int, gen: int) -> tuple[int, int] | None:
        """Where the value of object `objnum gen` lies, verified: the
        object's exact header at its xref offset, a well-formed value with
        nesting depth <= 32. None where any condition fails."""
        entry = self._xref_table().get((objnum, gen))
        if entry is None or entry.type != 1 or entry.offset is None:
            return None
        raw = self._data
        body_start = _obj_header_end_at(raw, int(entry.offset), objnum, gen)
        if body_start is None:
            return None
        # The whole object's value span from `body_start` must be well-formed
        # with bracket/dictionary nesting depth <= 32; for a stream dictionary
        # _value_at ends at its `>>` before opaque stream bytes.
        vs = _skip_raw_ws(raw, body_start, len(raw))
        vres = _value_at(raw, vs, len(raw))
        if vres is None:
            return None
        vend = vres[0]
        obj_d = _max_value_nesting_depth(raw, vs, vend)
        if obj_d is None or obj_d > _DUP_VALUE_DEPTH_MAX:
            return None
        return vs, vend

    def _keys_of(
        self, dstart: int, vend: int
    ) -> dict[bytes | None, list[tuple[bytes, bool]]] | None:
        """The pairs of the keys the dictionary at `dstart` writes more than
        once, by decoded key, each as (raw key, plain integer value); None
        where it does not close inside `vend` or does not parse. A key written
        once is never relaxed (_pairs_ok), so it is not kept."""
        raw = self._data
        dend = _dict_end_at(raw, dstart, len(raw))
        if dend is None or dend > vend:
            return None
        pairs = _dict_pairs(raw, dstart + 2, dend - 2)
        if pairs is None:
            return None
        keys: dict[bytes | None, list[tuple[bytes, bool]]] = {}
        for raw_k, dec, simple in pairs:
            keys.setdefault(dec, []).append((raw_k, simple))
        return {dec: found for dec, found in keys.items() if len(found) > 1}

    def _pairs_ok(
        self,
        keys: dict[bytes | None, list[tuple[bytes, bool]]],
        key_text: str,
    ) -> bool:
        """Condition 3 (task-176 rule): the duplicated key is non-empty and
        meets the 1..84 plain name rule, and every duplicated occurrence's
        value is a plain integer of at most 7 digits with an optional `-`
        (`simple` in `_value_at` holds only for those integers)."""
        if "\ufffd" in key_text:
            # QPDF's string replaced non-UTF-8 name bytes; cannot match bytes exactly.
            return False
        try:
            want = key_text.encode("utf-8")
        except UnicodeEncodeError:
            return False
        matching = keys.get(want, [])
        if len(matching) < 2:
            return False
        first_raw = matching[0][0]
        if not _safe_dup_name(first_raw):
            return False
        for raw_k, simple in matching:
            if raw_k != first_raw or not simple:
                return False
        return True


class _CannotCount(Exception):
    """Raised where the two engines read an object differently, or an operator
    of a content stream takes a name without bytes (_content_name), so
    counting ends."""


# Expected engine/data failures of the optional `written_as` walk, contained to a
# refusal (`written_as` Unknown); programming errors and interrupts are not.
_WALK_REFUSAL_ERRORS = (
    pikepdf.PdfError,
    pikepdf.PasswordError,
    EngineFailure,
    _CannotCount,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    ArithmeticError,
)


def _looked_up(dictionary: pikepdf.Dictionary | pikepdf.Stream, key: str) -> object:
    """Look up a key in a dictionary or stream, where an absent key,
    a null and a missing object all give None.

    Testing membership first avoids the cost of pikepdf's `get()` on
    absent keys (#315). It resolves the value on the same lookup, so
    QPDF's warnings keep their order. On an array `in` would test elements.
    """
    return dictionary[key] if key in dictionary else None


def _dict_of(value: object):
    """The value read as a dictionary: a dictionary, or a stream, as PDFium reads one.

    PDFium reads a stream's dictionary wherever a dictionary is expected
    (measured, 2026-10-01: a form's /Resources, an /XObject group); None for
    anything else.
    """
    if isinstance(value, (pikepdf.Dictionary, pikepdf.Stream)):
        return value
    return None


def _font_declarations(page, *, hint: bool) -> list[tuple[pikepdf.Stream, bool]] | None:
    """Program streams and whether the font contradicts /FontFile2 (#344).

    Include unused fonts as possible alternative declarations, also in forms,
    graphics states and composite fonts. An incomplete list cannot establish
    unambiguous use. Bound even a cyclic walk by the number of entries read.
    For a hint alone, skip ordinary descriptors and stop at the first suspect.
    """
    pending = [_inherited(page, "/Resources")]
    seen: set[tuple[int, int]] = set()
    fonts = []
    left = 512
    while pending:
        resources = _dict_of(pending.pop())
        if resources is None:
            continue
        if resources.is_indirect:
            if resources.objgen in seen:
                continue
            seen.add(resources.objgen)
        for key in ("/Font", "/ExtGState", "/XObject"):
            group = _dict_of(resources.get(key))
            if group is None:
                continue
            left -= len(group)
            if left < 0:
                return None
            for value in group.values():
                item = _dict_of(value)
                if item is None:
                    continue
                if key == "/XObject":
                    if _subtype_is(item.get("/Subtype"), b"Form"):
                        pending.append(item.get("/Resources"))
                    continue
                if key == "/ExtGState":
                    entry = item.get("/Font")
                    if not isinstance(entry, pikepdf.Array) or not len(entry):
                        continue
                    item = _dict_of(entry[0])
                    if item is None:
                        continue
                fonts.append(item)
                children = item.get("/DescendantFonts")
                if isinstance(children, pikepdf.Array):
                    left -= len(children)
                    if left < 0:
                        return None
                    fonts.extend(children)

    declarations = []
    for font in fonts:
        if _dict_of(font) is None:
            continue
        subtype = font.get("/Subtype")
        contrary = (
            subtype is not None
            and not _subtype_is(subtype, b"TrueType")
            and not _subtype_is(subtype, b"CIDFontType2")
        )
        if hint and not contrary:
            continue
        desc = _dict_of(font.get("/FontDescriptor"))
        if desc is None:
            continue
        if hint:
            program = desc.get("/FontFile2")
            if isinstance(program, pikepdf.Stream):
                return [(program, True)]
            continue
        for key in ("/FontFile", "/FontFile2", "/FontFile3"):
            program = desc.get(key)
            if isinstance(program, pikepdf.Stream):
                declarations.append((program, contrary and key == "/FontFile2"))
    return declarations


def contradictory_font(page_copy: bytes, used: set[bytes]) -> bool:
    """Confirm a contradiction on PDFium's single-page export alone (#344).

    Require exact program bytes, not a resource name, a font name or even a
    stream number. A second declaration can use a separate compressed copy.
    A warning or an unreadable alternative leaves the question open.
    """
    with _translated(), pikepdf.open(io.BytesIO(page_copy), attempt_recovery=False) as pdf:
        if len(pdf.pages) != 1:
            return False
        declarations = _font_declarations(pdf.pages[0].obj, hint=False)
        if not declarations or not any(bad for _, bad in declarations):
            return False
        suspect, other = set(), set()
        filters = _Filters()
        raw_left = left = FONT_BYTES
        for stream, bad in declarations:
            size = _integer(stream.get("/Length"))
            if size is None or not 0 <= size <= raw_left:
                return False
            raw_left -= size
            program, _, _ = _stream_under_bound(stream, left, filters)
            if program is None:
                return False
            left -= len(program)
            if program in used:
                (suspect if bad else other).add(program)
        return bool(suspect - other) and not pdf.get_warnings()


def _subtype_is(value: object, name: bytes) -> bool:
    """Whether /Subtype names `name`, as PDFium reads it: a name or a string.

    A name's bytes carry their slash; a string's do not. PDFium was measured
    with `(Form)` only; the string with the slash is accepted too, which can
    only count more, never less.
    """
    if isinstance(value, pikepdf.Name):
        return bytes(value) == b"/" + name
    return isinstance(value, pikepdf.String) and bytes(value) in (name, b"/" + name)


def _read_otherwise(value: object, compressed: frozenset[int]) -> None:
    """Refuse to count a compressed dictionary that PDFium reads as a stream.

    An object stream entry holds what parses as an object; where its body is a
    dictionary followed by the keyword `stream`, QPDF reads the dictionary and
    PDFium the stream (measured, 2026-10-01). Such a dictionary sits where a
    stream is required — a form, a pattern, a soft mask group, a glyph
    procedure, an appearance — and what PDFium would parse from its bytes
    cannot be counted.
    """
    if isinstance(value, pikepdf.Dictionary) and value.is_indirect:
        if value.objgen[0] in compressed:
            raise _CannotCount("an object stream holds what PDFium reads as a stream")


class _Context:
    """Where a stream's names are looked up, as PDFium looks them up.

    `resources` are the stream's own /Resources, or those it takes when it has
    none; `fallback` is where PDFium looks when `resources` lack the kind of
    name asked for (/XObject, /Font, ...): the page's, or none. Each carries a
    key that names it, for the counts kept per context.
    """

    __slots__ = (
        "resources",
        "key",
        "fallback",
        "fallback_key",
        "owner",
        "fallback_owner",
        "_lookups",
    )

    def __init__(
        self,
        resources,
        key,
        fallback,
        fallback_key,
        owner: tuple | None = None,
        fallback_owner: tuple | None = None,
    ) -> None:
        self.resources = resources
        self.key = key
        self.fallback = fallback
        self.fallback_key = fallback_key
        # What each of the two resources is in the file (_owner): the object
        # that holds it, and the path inside that object; None where unknown.
        self.owner = owner
        self.fallback_owner = fallback_owner
        # The names looked up here, so that a stream that repeats one does not
        # have it looked up each time; no more than _KEPT_NAMES of them.
        self._lookups: dict[tuple[str, bytes], tuple[object, tuple | None]] = {}

    def drawing(self, stream: pikepdf.Stream) -> _Context:
        """The context of a form drawn here: its own /Resources, else these."""
        own = _dict_of(stream.get("/Resources"))
        if own is not None:
            return _Context(
                own,
                ("own", stream.objgen),
                self.fallback,
                self.fallback_key,
                _owner(own, ("obj", stream.objgen, "/Resources")),
                self.fallback_owner,
            )
        return self

    def lookup(
        self, kind: str, name: pikepdf.Name, raw: bytes | None = None
    ) -> tuple[object, tuple | None]:
        """The object `name` stands for, and the key of the resources it is
        in. `raw` is `bytes(name)` where the caller has it."""
        cache_key = (kind, bytes(name) if raw is None else raw)
        try:
            return self._lookups[cache_key]
        except KeyError:
            pass
        found, holder = self._lookup(kind, name)
        if len(self._lookups) < _KEPT_NAMES:
            self._lookups[cache_key] = (found, holder)
        return found, holder

    def _lookup(self, kind: str, name: pikepdf.Name) -> tuple[object, tuple | None]:
        resources = _dict_of(self.resources)
        group = resources.get(kind) if resources is not None else None
        dictionary = _dict_of(group)
        if dictionary is not None:
            return dictionary.get(name), self.key
        if self.fallback is not None and self.fallback_key != self.key:
            fallback = _dict_of(self.fallback)
            group = fallback.get(kind) if fallback is not None else None
            dictionary = _dict_of(group)
            if dictionary is not None:
                return dictionary.get(name), self.fallback_key
        return None, None


def _owner(value: object, holder: tuple | None) -> tuple | None:
    """What `value` is in the file, the same however it is reached: its object
    where it has one; else `holder`, the object that holds it written in place
    and the path inside that object, or None where that is unknown (#266)."""
    if isinstance(value, pikepdf.Object) and value.is_indirect:
        return ("obj", value.objgen)
    return holder


def _within(holder: tuple | None, *path: object) -> tuple | None:
    """The path `path` further inside what `holder` names."""
    return None if holder is None else (*holder, *path)


# The context of a stream with no resources and no fallback: a tiling pattern
# (_ParsedStreams._content), and a glyph procedure that looks up no name.
_ALONE = _Context(None, ("none",), None, None)

# White space for both engines: QPDF takes 0x0B for it too, PDFium 0x80 and 0xFF.
_BLANK = rb"[\x00\t\n\x0c\r ]"
# Possessive runs keep the check linear even for long rows of % characters.
_CONTENT_END = re.compile(rb"(?:" + _BLANK + rb"++|%[^\r\n]*+)*+")
_CONTENT_CUT = "QPDF reached a parser limit before the end of the content"

_OPERATOR = pikepdf.ObjectType.operator
_INLINE_IMAGE = pikepdf.ObjectType.inlineimage
_ARRAY = pikepdf.ObjectType.array
_DICTIONARY = pikepdf.ObjectType.dictionary
_NAME = pikepdf.ObjectType.name_
# No operator a content reader looks at takes more than six operands (cm, Tm,
# c), so one with more than the parser keeps is known to have too many (#212).
_MAX_OPERANDS = 7
# How many names a context keeps the objects of.
_KEPT_NAMES = 4096
# The operators after which PDFium parses another content stream, and Tf,
# whose name is only checked (_ParsedStreams._read).
_PARSE_OPS_MAP = {b"Do": "Do", b"gs": "gs", b"scn": "scn", b"SCN": "SCN", b"Tf": "Tf"}
# The operators that may set a pattern colour.
_PATTERN_OPS_MAP = {b"Do": "Do", b"scn": "scn", b"SCN": "SCN", b"cs": "cs", b"CS": "CS"}
# The most bytes of a name's syntax, its slash among them, that PDFium keeps
# of an operand: it cuts a longer one and looks up what is left (measured,
# PDFium 161.0.8216.0, #291). The count and the pattern check look up the name
# of each operator they take; the text, those of Do, gs and Tf, while the
# colours of glyphs refuse any name of a colour space or an XObject of more
# than 84 bytes (_whole_name's bound, which every longer written name passes).
_PDFIUM_NAME = 255
_PARSE_LOOKUPS = frozenset(_PARSE_OPS_MAP.values())
_PATTERN_LOOKUPS = frozenset(_PATTERN_OPS_MAP.values())
_TEXT_LOOKUPS = frozenset({"Do", "gs", "Tf"})
_LONG_NAME = (
    "a name an operator looks up in the resources is written with more than"
    f" the {_PDFIUM_NAME - 1} bytes after its slash that PDFium keeps"
)


# Where a dictionary or an array written as an operand of content ends for
# PDFium (core/fpdfapi/page/cpdf_streamparser.cpp, chromium/8216,
# ReadNextObject and GetNextWord; #297). PDFium gives up a dictionary at the
# first word that is not a name where a key belongs, or that does not begin a
# value it reads (an operator, or a closing bracket), and ends an array at the
# ] of an array inside it, whose [ it reads as nothing; then it reads on as
# content. QPDF takes the words up to the dictionary's >>, or the array's own
# ], into it, or, where none follows, the rest of the stream, which it reads as
# one null.
_HIDDEN_BY_OPERAND = "QPDF takes into an operand of the content what PDFium reads as content"
_PDFIUM_SPACE = frozenset(b"\x00\t\n\x0c\r \x80\xff")
_PDFIUM_DELIMITERS = frozenset(b"()<>[]{}/%")
_PDFIUM_NUMERIC = frozenset(b"0123456789+-.")
# CPDF_SyntaxParser::kParserMaxRecursionDepth.
_PDFIUM_DEPTH = 64


class _PdfiumWords:
    """PDFium's words of content from `pos` to `end`, read as it reads an
    operand: `word` is the last word read, empty at the end."""

    __slots__ = ("data", "pos", "end", "word")

    def __init__(self, data: bytes, pos: int, end: int) -> None:
        self.data, self.pos, self.end, self.word = data, pos, end, b""

    def next(self) -> bool:
        """The next word into `word`; whether it is a number."""
        data, pos, end = self.data, self.pos, self.end
        while True:
            while pos < end and data[pos] in _PDFIUM_SPACE:
                pos += 1
            if pos < end and data[pos] == 0x25:
                while pos < end and data[pos] not in b"\r\n":
                    pos += 1
                continue
            break
        if pos >= end:
            self.pos, self.word = pos, b""
            return True
        start = pos
        pos += 1
        ch = data[start]
        if ch in _PDFIUM_DELIMITERS:
            if ch == 0x2F:
                while (
                    pos < end
                    and data[pos] not in _PDFIUM_SPACE
                    and (data[pos] not in _PDFIUM_DELIMITERS)
                ):
                    pos += 1
            elif ch in b"<>" and pos < end and data[pos] == ch:
                pos += 1
            self.pos, self.word = pos, data[start:pos]
            return False
        while pos < end and data[pos] not in _PDFIUM_SPACE and data[pos] not in _PDFIUM_DELIMITERS:
            pos += 1
        self.pos, self.word = pos, data[start:pos]
        return all(byte in _PDFIUM_NUMERIC for byte in self.word)

    def skip_string(self) -> None:
        """Past a string whose ( was the last word, as PDFium's ReadString."""
        data, pos, end, level = self.data, self.pos, self.end, 0
        while pos < end:
            ch = data[pos]
            pos += 1
            if ch == 0x5C:
                pos += 1
            elif ch == 0x28:
                level += 1
            elif ch == 0x29:
                if not level:
                    break
                level -= 1
        self.pos = min(pos, end)

    def skip_hex(self) -> None:
        """Past a hexadecimal string whose < was the last word."""
        found = self.data.find(b">", self.pos, self.end)
        self.pos = self.end if found < 0 else found + 1

    def object(self, nested_array: bool, in_array: bool, level: int) -> bool:
        """Whether PDFium reads an object here (ReadNextObject)."""
        is_number = self.next()
        word = self.word
        if not word or level > _PDFIUM_DEPTH:
            return False
        if is_number:
            return True
        if word == b"<<":
            while True:
                self.next()
                if self.word == b">>":
                    return True
                if not self.word.startswith(b"/"):
                    return False
                if not self.object(True, in_array, level + 1):
                    return False
        if word == b"[":
            if not nested_array and in_array:
                return False
            while True:
                if self.object(nested_array, True, level + 1):
                    continue
                if not self.word or self.word == b"]":
                    return True
        if word.startswith(b"/"):
            return True
        if word == b"(":
            self.skip_string()
            return True
        if word == b"<":
            self.skip_hex()
            return True
        return word in (b"true", b"false", b"null")


def _operand_hides(data: bytes, offset: int, length: int) -> bool:
    """Whether the dictionary or array QPDF reads at `offset` for `length`
    bytes holds an operator that PDFium, having ended the object before it,
    reads as content (CPDF_StreamContentParser::Parse, ParseNextElement).
    Operands alone change nothing it looks up: the >> or ] that ends the
    object for QPDF is a null operand for PDFium, the last before the next
    operator."""
    end = offset + length
    words = _PdfiumWords(data, offset, end)
    words.object(False, False, 0)
    while True:
        before = words.pos
        is_number = words.next()
        word = words.word
        if not word:
            return False
        if word[0] in _PDFIUM_DELIMITERS and word[0] != 0x2F:
            words.pos = before
            words.object(False, False, 0)
        elif not (is_number or word[0] == 0x2F or word in (b"true", b"false", b"null")):
            return True


def _may_hold_objects(unparsed: bytes) -> bool:
    """Whether an array QPDF writes as `unparsed` may hold an array or a
    dictionary: a [ after its own, or a <<. A string holding one is read
    again for nothing."""
    return unparsed.find(b"[", 1) != -1 or b"<<" in unparsed


class _ContentParser(pikepdf.StreamParser):
    """The one parser of content streams (#212): it gives the reader one
    operator after another and keeps none, so that memory does not grow with
    the length of a stream.

    `read(op, operands, count)` is called for each operator: its name, the last
    _MAX_OPERANDS of its operands, and how many it has; an earlier operand that
    holds an operator takes the place of the first of them, so that the reader
    meets it. For an inline image it is called once, with None for the name,
    and with where its data begins in the content and how long it is.

    `ops_map` names the operators the reader wants, None for all. The others
    are passed over with their operands, those in the header of an inline image
    are like any, and an image is not reported: where the engines may take a BI
    otherwise, what follows it is still seen. With `strict` the others are
    looked at too, for an operand that holds an operator, and a header is
    passed over.

    Where an operator of `lookups` takes a name written longer than PDFium
    keeps (_PDFIUM_NAME), the reading stops with the fault _LONG_NAME: PDFium
    looks up the name cut short, QPDF the whole one (#291).

    `fault` says what is wrong with the content: such an operand, an operator
    that is not UTF-8, or an EI before the ID of its BI. With `source`, it is
    also _HIDDEN_BY_OPERAND where QPDF takes into an operand dictionary or
    array, or into the null it reads for one that is not closed, what PDFium
    reads as content (_operand_hides), and the reading stops there. The text
    reader has its own checks for warnings and operands that hold operators.

    `image(header, offset, length)`, where given, is called for each inline
    image QPDF reads when `ops_map` passes over BI: the operands between BI
    and ID, and where QPDF's data of the image begins and how long it is;
    with None for both where the stream ends after ID before QPDF finds an
    image. The operands of a BI that no ID follows are operands as any.

    Once `read` returns true or raises it is not called again; QPDF reads on,
    so that its warnings are those of the whole stream, and `raised` holds
    what was raised. Operands that no operator follows at the end of the
    stream give the UserWarning pikepdf's own reader gives.
    """

    __slots__ = (
        "_read",
        "last_span",
        "_source",
        "_data",
        "_ops_map",
        "_strict",
        "_headers",
        "_operands",
        "_count",
        "_broken",
        "_has_operands",
        "_inline",
        "_bi_offset",
        "_inline_list",
        "_syntax_bytes",
        "long_number",
        "_stopped",
        "_image",
        "_header",
        "_after_id",
        "_long",
        "_lookups",
        "end",
        "fault",
        "raised",
    )

    def __init__(
        self,
        read,
        ops_map=None,
        *,
        strict: bool = False,
        image=None,
        inline: list | None = None,
        syntax_bytes: bytes | None = None,
        lookups: frozenset[str] = frozenset(),
        source=None,
    ) -> None:
        super().__init__()
        self.last_span = None
        self._read = read
        self._image = image
        # The operands since a BI, while no other operator has come; and
        # whether an ID has ended them, so that an image is awaited.
        self._header: list | None = None
        self._after_id = False
        self._syntax_bytes = syntax_bytes
        # What gives the bytes of the content, read once and only where an
        # operand may be a dictionary or array PDFium ends earlier.
        self._source = source
        self._data: bytes | None = None
        self._ops_map = ops_map
        self._lookups = lookups
        self._strict = strict
        self._headers = ops_map is None or strict
        self._operands: list = []
        self._count = 0
        # Whether the first of the operands kept is known to hold an operator.
        self._broken = False
        # Whether an item has come since the last operator.
        self._has_operands = False
        # 0 outside an inline image; 1 in its header after BI; 2 after ID,
        # waiting for the image itself; 3 after the image, waiting for EI.
        self._inline = 0
        self._bi_offset = 0
        self._inline_list = inline
        self.long_number = False
        self._stopped = False
        # Whether a name written longer than PDFium keeps has come since the
        # last operator.
        self._long = False
        self.end = 0
        self.fault: str | None = None
        self.raised: Exception | None = None

    def handle_object(self, item, offset, length) -> None:
        # Keep the end of the last item even after the reader stopped.
        self.end = offset + length
        # QPDF delivers native objects and Python scalars. Reuse the type
        # code for all checks on this token, including aggregate operands.
        kind = item._type_code if type(item) is pikepdf.Object else None
        is_operator = kind == _OPERATOR
        # Numbers keep their whole byte count here (`length` is the token's
        # length); inline image data items are pikepdf Objects, not int/Decimal.
        if length > 255 and isinstance(item, (int, Decimal)) and not isinstance(item, bool):
            self.long_number = True
        elif (
            length > 255
            and self._syntax_bytes is not None
            and not self.long_number
            and self._inline in (0, 1)
            and kind in (_ARRAY, _DICTIONARY)
        ):
            # Aggregate operands (a TJ array, or an array or dictionary in an
            # inline image header after BI and before ID): QPDF hands one
            # aggregate to handle_object, so check number token spans in the
            # original decoded stream bytes between `offset` and `offset +
            # length`. Image data (_inline 2 and 3) is never checked.
            end_pos = offset + length
            if (
                0 <= offset
                and end_pos <= len(self._syntax_bytes)
                and _has_number_run(self._syntax_bytes, offset, end_pos, _CONTENT_RUN)
            ):
                for t_kind, ts, te in _syntax_tokens(self._syntax_bytes, offset, end_pos):
                    if t_kind == 1 and te - ts > 255:
                        self.long_number = True
                        break
        self._has_operands = not is_operator
        if self._stopped:
            return
        if is_operator:
            op = bytes(item)
            if self._image is not None:
                if self._after_id:
                    # QPDF reads an image right after ID, or the stream ends.
                    self._give_image(None, None)
                if op == b"ID" and self._header is not None:
                    self._after_id = True
                    if len(self._header) % 2:
                        # The header owes the last key its value: PDFium takes
                        # this ID for it and begins no image, QPDF begins one
                        # (the review of #266, task 219).
                        self._give_image(None, None)
                elif op == b"ID":
                    # QPDF begins an image at any ID, PDFium only after BI's
                    # header: where they end it is not known (the review of
                    # #266, round 8b).
                    self._give_image(None, None)
                else:
                    self._header = [] if op == b"BI" else None
            if self._inline:
                if self._inline == 1:
                    if op == b"EI":
                        self.fault = "an inline image's EI before its ID and image data"
                        self._inline = 0
                    elif op == b"ID":
                        self._inline = 2
                elif self._inline == 3 and op == b"EI":
                    self._inline = 0
                return
            operands, count = self._operands, self._count
            if count:
                self._operands, self._count, self._broken = [], 0, False
            long, self._long = self._long, False
            if op == b"BI" and self._headers:
                self._bi_offset = offset
                self._inline = 1
                return
            name = None if self._ops_map is None else self._ops_map.get(op)
            if name is None and self._headers:
                try:
                    name = op.decode()
                except UnicodeDecodeError:
                    self.fault = "an operator that is not UTF-8"
                    return
                if self._strict:
                    if count and not _operands_groupable(operands):
                        self.fault = "an operand that holds an operator"
                    return
            if name is not None:
                if long and name in self._lookups:
                    self.fault = _LONG_NAME
                    self._stopped = True
                    return
                self._give(name, operands, count)
            return
        if self._image is not None:
            if self._after_id:
                if kind == _INLINE_IMAGE:
                    self._give_image(offset, length)
            elif self._header is not None:
                # PDFium keeps the first bytes of a longer word only
                # (_PDFIUM_WORD); None leaves the size uncertain.
                self._header.append(item if length is None or length <= _PDFIUM_WORD else None)
        if self._inline:
            if self._inline == 2 and kind == _INLINE_IMAGE:
                self._inline = 3
                if self._inline_list is not None:
                    self._inline_list.append((self._bi_offset, offset, length))
                self._give(None, [offset, length], 2)
            return
        if (
            length > 4
            and self._source is not None
            and (
                item is None
                # Every dictionary: what QPDF holds cannot tell where PDFium
                # gives it up, for a later key written twice replaces the
                # value it gives it up at (the review of #297, task 236).
                or kind == _DICTIONARY
                # An array that may hold an array or a dictionary.
                or (kind == _ARRAY and _may_hold_objects(item.unparse()))
            )
        ):
            if self._data is None:
                self._data = self._source()
            data = self._data
            if data[offset : offset + 1] == b"[" or data[offset : offset + 2] == b"<<":
                hides = _operand_hides(data, offset, length)
            else:
                hides = False
            if hides:
                self.fault = _HIDDEN_BY_OPERAND
                self._stopped = True
                return
        if self.last_span is not None:
            self.last_span[:] = [offset, offset + length]
        self._count += 1
        if length > _PDFIUM_NAME and kind == _NAME:
            self._long = True
        operands = self._operands
        operands.append(item)
        if len(operands) > _MAX_OPERANDS:
            if not self._broken and not _operands_groupable(operands[:1]):
                self._broken = True
            del operands[1 if self._broken else 0]

    def _give(self, name: str | None, operands: list, count: int) -> None:
        try:
            if self._read(name, operands, count):
                self._stopped = True
        except MemoryError:
            raise
        except Exception as error:
            self._stopped = True
            self.raised = error

    def _give_image(self, offset: int | None, length: int | None) -> None:
        header, self._header, self._after_id = self._header, None, False
        if self._stopped:
            return
        try:
            self._image(header, offset, length)
        except MemoryError:
            raise
        except Exception as error:
            self._stopped = True
            self.raised = error

    def handle_eof(self) -> None:
        if self._after_id:
            self._give_image(None, None)
        if self._has_operands:
            warnings.warn("Unexpected end of stream", stacklevel=2)


def _parse_content(
    owner,
    read,
    ops_map=None,
    *,
    last_span: list[int] | None = None,
    strict: bool = False,
    replay_operands: bool = False,
    image=None,
    inline: list | None = None,
    end_state: list[int] | None = None,
    long_flag: list[bool] | None = None,
    lookups: frozenset[str] = frozenset(),
) -> str | None:
    """With `last_span`, retain the last operand’s source bounds for `read`.
    Read `owner` to its end with _ContentParser, then raise what `read`
    or `image` raised, if either did. A failure of the read itself comes first. Gives
    the parser's `fault`. With `inline` given, each inline image is also added
    to it as (offset of its BI token, offset of its data, length of data).
    With `end_state` given, the parser's inline-image state at EOF (0 outside
    one; 1 to 3 inside its header, after ID, after its data) is appended to
    it. With `long_flag` given, appends whether a number of more than 255
    bytes was seen anywhere in the stream, inside aggregate operands such
    as TJ arrays included (#220, rule B). `lookups` names
    operators whose long written names #291 treats as mis-lookups.
    Non-strict readers replay dictionary and array operands (#297).
    The strict path scan requests the same check with `replay_operands`
    (#317). The strict text reader keeps its own rules."""
    syntax_bytes = None
    if long_flag is not None:
        try:
            syntax_bytes = owner.read_bytes()
        except (pikepdf.PdfError, ValueError):
            syntax_bytes = None
    parser = _ContentParser(
        read,
        ops_map,
        strict=strict,
        image=image,
        inline=inline,
        syntax_bytes=syntax_bytes,
        lookups=lookups,
        source=owner.read_bytes if not strict or replay_operands else None,
    )
    # Private, for pikepdf's public way, Page.parse_contents, gives nothing
    # for a stream that is neither a page's nor a form, as the joined content of
    # a page or a Type 3 procedure is. pikepdf is pinned exactly, and a test
    # guards this.
    parser.last_span = last_span
    raised = None
    before = qpdf_limit_errors()
    try:
        pikepdf.Object._parse_stream(owner, parser)
        if end_state is not None:
            end_state.append(parser._inline)
        if long_flag is not None:
            long_flag.append(parser.long_number)
        raised = parser.raised
        if raised is not None:
            raise raised
    finally:
        # An exception holds the frames it went through, which would hold it in
        # turn, and all that was read, until Python looks for cycles.
        parser.raised = None
        parser._syntax_bytes = None
        del raised
    # QPDF still calls handle_eof at its error limit (#311). The counter is
    # process-wide, so a change alone may belong to another stream. Check the
    # tail only then, without draining the owner's warnings or changing limits.
    # An unread tail alone can also be an inline image missing its EI.
    if qpdf_limit_errors() != before:
        if _CONTENT_END.fullmatch(owner.read_bytes(), parser.end) is None:
            parser.fault = _CONTENT_CUT
    return parser.fault


class _Type3Font:
    """A Type 3 font a page can reach, and what loading its glyphs makes
    PDFium parse, at most.

    Which font is selected where, and which codes are shown with it, is not
    looked at (#266): PDFium takes a font's name from operands and keys that
    QPDF can read otherwise, in more ways than a count can follow. So each
    code of the font counts, 256, and one parse more, which PDFium was
    measured to make where it loads all of them (CPDF_Font::CheckFontMetrics,
    core/fpdfapi/font/cpdf_font.cpp, chromium/8216, lines 199-237); each as
    the font's largest glyph procedure. A procedure that may parse another
    stream makes the page uncountable (_PARSES_MORE), so one that is counted
    parses itself only, wherever the font is selected. PDFium loads a code
    once for the font and keeps it (CPDF_Type3Font::LoadChar,
    core/fpdfapi/font/cpdf_type3font.cpp, lines 104-107 and 147-148), so the
    font counts once for the page.
    """

    __slots__ = ("font", "largest")

    def __init__(self, font: pikepdf.Dictionary) -> None:
        self.font = font
        # The largest count of one of its procedures.
        self.largest = 0

    def count(self) -> int:
        """Each code as the largest procedure."""
        return _TYPE3_CODES * self.largest


# Every code of a Type 3 font, and the parse more PDFium was measured to make
# where it loads all of them (#266).
_TYPE3_CODES = 256 + 1
# What a glyph procedure holds where it may make PDFium parse another stream,
# looked for in its bytes as they are, not as operators: Tf and gs select a
# font, Do draws a form, sh a shading and scn or SCN a pattern, however the
# operator is written next to what PDFium reads as white space, and in a
# string or a comment too, where the page is refused all the same (#266).
_PARSES_MORE = re.compile(rb"Tf|gs|Do|sh|scn|SCN")
# The bytes PDFium reads as white space and QPDF as part of a token, a name
# or an operator (kPDFCharTypes, core/fpdfapi/parser/fpdf_parser_utility.cpp,
# chromium/8216, line 28). The count reads them as spaces, as PDFium does: a
# name ends at one, and an operator is told after one (#266). In a string or
# a comment that changes nothing the count looks at.
_PDFIUM_WHITE = re.compile(rb"[\x80\xff]")
_AS_SPACES = bytes.maketrans(b"\x80\xff", b"  ")
# The bytes PDFium reads as white space (kPDFCharTypes, as above).
_PDFIUM_SPACES = b"\x00\t\n\x0c\r \x80\xff"
# How many bytes of a word PDFium's content parser keeps; it drops the rest
# (CPDF_StreamParser, kMaxWordLength, chromium/8216; _whole_name).
_PDFIUM_WORD = 255
# The keys of an inline image's header PDFium reads abbreviated, by their full
# names (kInlineKeyAbbr, core/fpdfapi/page/cpdf_streamcontentparser.cpp,
# chromium/8216, lines 189-193), and the colour spaces PDFium takes by name
# with their components (lines 704-714, ComponentCount).
_INLINE_KEYS = {
    "/BPC": "/BitsPerComponent", "/CS": "/ColorSpace", "/D": "/Decode",
    "/DP": "/DecodeParms", "/F": "/Filter", "/H": "/Height", "/IM": "/ImageMask",
    "/I": "/Interpolate", "/W": "/Width",
}  # fmt: skip
_INLINE_COMPONENTS = {
    "/G": 1, "/DeviceGray": 1, "/RGB": 3, "/DeviceRGB": 3, "/CMYK": 4, "/DeviceCMYK": 4,
}  # fmt: skip
_IMAGE_END = (
    "an inline image may end elsewhere for PDFium than for QPDF, where the"
    " resources hold a stream that is counted"
)
# A name as QPDF reads it: up to a byte that ends a name for QPDF (measured,
# QPDF 12.4.4: white space with \x00 and \x0b, and the delimiters); # and two
# hex digits are their byte, and a # without them a zero byte (measured,
# with the warning "name with stray #").
_ANY_NAME = re.compile(rb"/([^\x00\t\n\x0b\x0c\r %()/<>\[\]{}]*)")
_NAME_ESCAPE = re.compile(rb"#([0-9A-Fa-f]{2})?")
# What _object_names looks at in an object as the file writes it.
_OBJECT_TOKEN = re.compile(rb"\(|%|<<|>>|<|\[|\]|endobj|/[^\x00\t\n\x0b\x0c\r %()/<>\[\]{}]*")
_STRING_STOP = re.compile(rb"[()\\]")
_LINE_END = re.compile(rb"[\r\n]")
_HEX_END = re.compile(rb">")
_WHITE_NAME = (
    "a name in a dictionary the count reads holds 0x80 or 0xFF, which PDFium"
    " reads as white space and QPDF as part of the name"
)


def _inline_size(header: list | None) -> int | None:
    """How many bytes of data PDFium takes for an unfiltered inline image
    whose header holds `header`; None where the image has a filter or its
    size is not certain.

    ReadInlineStream (core/fpdfapi/page/cpdf_streamparser.cpp, chromium/8216,
    lines 156-249): with no /ColorSpace, 1 bit and 1 component whatever the
    header says; else the components of the colour space and /BPC; the rows
    of /Width rounded up to bytes, times /Height. A header that writes a key
    twice, a colour space taken from the resources or written as an array,
    a value that is not an integer from 0, and an entry written with more
    bytes than PDFium keeps of a word (None, _PDFIUM_WORD) leave the size
    uncertain.
    """
    if header is None or len(header) % 2 or any(item is None for item in header):
        return None
    entries = {}
    for key, value in zip(header[::2], header[1::2], strict=True):
        if not isinstance(key, pikepdf.Name):
            return None
        full = _INLINE_KEYS.get(str(key), str(key))
        if full in entries:
            return None
        entries[full] = value
    if "/Filter" in entries:
        return None
    bits, components = 1, 1
    if "/ColorSpace" in entries:
        space = entries["/ColorSpace"]
        if not isinstance(space, pikepdf.Name) or str(space) not in _INLINE_COMPONENTS:
            return None
        bits, components = entries.get("/BitsPerComponent"), _INLINE_COMPONENTS[str(space)]
    numbers = (entries.get("/Width"), entries.get("/Height"), bits)
    if not all(type(number) is int and number >= 0 for number in numbers):
        return None
    width, height, _ = numbers
    row = bits * components * width + 7
    size = row // 8 * height
    return size if row < 2**32 and size < 2**32 else None


def _images_unsure(data: bytes, images: list[tuple[list | None, int | None, int | None]]) -> bool:
    """Whether an inline image may end elsewhere for PDFium than where QPDF
    ended it. `data` are the stream's bytes as written; each image is its
    header, and where QPDF's data of it begins and how long it is, both None
    where QPDF found no image after ID. QPDF's EI follows the data.

    Where PDFium's size of an image is known (_inline_size), QPDF's data must
    hold it and then only white space, so that both read the same EI.
    Otherwise PDFium decodes the image, or sizes it by a colour space, to
    find where its data ends, and then takes the next EI: QPDF's data must
    not hold the bytes EI, where PDFium may end before QPDF, and each EI
    after it must be one that ends an image for QPDF, where PDFium may end
    after QPDF; ending at a later image's EI, PDFium parses less than QPDF
    and then the same (the review of #266).
    """
    ends = {offset + length for _, offset, length in images if offset is not None}
    tail = None
    for header, offset, length in images:
        if offset is None or length is None:
            return True
        image = data[offset : offset + length]
        size = _inline_size(header)
        if size is not None:
            if length < size or image[size:].translate(None, _PDFIUM_SPACES):
                return True
        elif b"EI" in image:
            return True
        elif tail is None:
            tail = offset + length
    if tail is not None:
        for found in re.finditer(rb"EI", data[tail:]):
            if tail + found.start() not in ends:
                return True
    return False


# How many names other than the key itself that PDFium takes as /Font or
# /SMask by their first four bytes a file may write; each is looked up in
# each state. The corpora write at most 8 for /Font and none for /SMask.
_KEPT_KEYS = 32
_MANY_KEYS = (
    f"the file writes more than {_KEPT_KEYS} names PDFium takes as /Font, or as /SMask,"
    " other than the key itself"
)

# A non-name operand of Do or gs is refused where PDFium could parse what the
# resources hold for that operator (#271). PDFium takes the operand with
# GetString: a string gives its bytes and a boolean its word; other operands
# give the empty name. Refusing all non-name operands where forms or mask
# groups stand is an over-refusal that can only refuse more, never undercount.
_UNNAMED_DO = "Do has no name operand and /XObject contains a form"
_UNNAMED_GS = "gs has no name operand and a state in /ExtGState has a mask group"


class _UnnamedOperand(_CannotCount):
    """A deliberate refusal whose reason the caller can use (#271)."""


class _WrittenNames:
    """The keys a file writes that the count looks up, for the pages of one
    document (QpdfDocument._written_names): those holding 0x80 or 0xFF, and
    those PDFium takes as /Font or /SMask by their first four bytes.

    PDFium ends a name at 0x80 or 0xFF, QPDF does not: /Subtype /Type3\xff
    is a Type 3 font for PDFium and none for QPDF, and /Fx\xff a key that
    PDFium reads as /Fx. QPDF gives the name decoded, so a byte written #FF
    is refused alike (the review of #266). PDFium tells a key of an
    /ExtGState by its first four bytes (ProcessExtGS,
    core/fpdfapi/page/cpdf_allstates.cpp, chromium/8216, lines 81
    and 110).

    The keys of a dictionary are not listed, which makes QPDF resolve every
    value and so read objects the page does not otherwise read, whose
    warnings would refuse every page (#62). The names are taken once from
    what the file writes (_file_names), and each is looked up with `in`,
    which resolves the value of that key only (measured, QPDF 12.4.4).
    """

    __slots__ = ("_names", "_white", "_font", "_mask", "_clean", "_failed")

    def __init__(self, names: Callable[[], Iterable[bytes]]) -> None:
        self._names = names
        self._white: frozenset[str] | None = None
        self._font: tuple[str, ...] = ()
        self._mask: tuple[str, ...] = ()
        self._clean: set[tuple[int, int]] = set()
        self._failed: str | None = None

    def _load(self) -> frozenset[str]:
        """The keys holding 0x80 or 0xFF, the others found with them;
        _CannotCount for every page where the names cannot be taken."""
        if self._failed is not None:
            raise _CannotCount(self._failed)
        if self._white is None:
            white, font, mask = set(), set(), set()
            try:
                names = self._names()
            except _CannotCount as error:
                self._failed = str(error)
                raise
            for written in names:
                name = _qpdf_name(written) if b"#" in written else written
                if _PDFIUM_WHITE.search(name) is not None:
                    white.add(_pikepdf_key(name))
                if name[:4] == b"Font":
                    font.add(_pikepdf_key(name))
                elif name[:4] == b"SMas":
                    mask.add(_pikepdf_key(name))
            self._font, self._mask = tuple(sorted(font)), tuple(sorted(mask))
            self._white = frozenset(white)
        return self._white

    def font_keys(self) -> tuple[str, ...]:
        """The keys PDFium takes as an /ExtGState's /Font, /Font among them."""
        self._load()
        if sum(key != "/Font" for key in self._font) > _KEPT_KEYS:
            raise _CannotCount(_MANY_KEYS)
        return self._font

    def mask_keys(self) -> tuple[str, ...]:
        """The keys PDFium takes as an /ExtGState's /SMask, /SMask among them."""
        self._load()
        if sum(key != "/SMask" for key in self._mask) > _KEPT_KEYS:
            raise _CannotCount(_MANY_KEYS)
        return self._mask

    def refuse(self, value: object) -> None:
        """Refuse to count where `value`, a dictionary or a stream's, has a
        key that holds 0x80 or 0xFF, or a /Subtype or /Type that does."""
        white = self._load()
        if not white:
            # No name the file writes, key or value, holds either byte.
            return
        dictionary = _dict_of(value)
        if dictionary is None:
            return
        indirect = dictionary.is_indirect
        if indirect and dictionary.objgen in self._clean:
            return
        for name in ("/Subtype", "/Type"):
            item = dictionary.get(name)
            if isinstance(item, pikepdf.Name) and _white_in(str(item)):
                raise _CannotCount(_WHITE_NAME)
        if any(key in dictionary for key in white):
            raise _CannotCount(_WHITE_NAME)
        if indirect:
            self._clean.add(dictionary.objgen)


def _qpdf_name(written: bytes) -> bytes:
    """A name as written, without the slash, as QPDF decodes it (_NAME_ESCAPE)."""
    return _NAME_ESCAPE.sub(
        lambda m: bytes([int(m.group(1), 16)]) if m.group(1) else b"\x00", written
    )


def _pikepdf_key(name: bytes) -> str:
    """A decoded name as pikepdf gives it as a key."""
    return "/" + name.decode("utf-8", "surrogateescape")


# How many times the bytes of a file the scan for written names may read, in
# all; objects that do not close make it read on into the next (_file_names).
_SCANS = 4
_OVERLAPPING = (
    f"the objects of the file overlap or do not close so that their names would be read"
    f" more than {_SCANS} times"
)


def _file_names(
    data: bytes, table: Mapping[tuple[int, int], pikepdf.XrefEntry], object_stream
) -> set[bytes]:
    """The names a file writes where a key of a dictionary QPDF reads can be
    written, without the slash: in each object the cross-reference `table`
    places in `data`, from its offset, which counts from the header as
    QPDF's does, to where it closes (_object_names, which reads no stream's
    data), and in each object stream it names, whose data
    `object_stream(number)` gives. Names that are no key are among them.

    An object is read to where it closes, not to the next offset, which may
    lie inside it, in a string of a dictionary (the review of #266, round
    8b). An object that does not close reads on; where the objects would
    read more than _SCANS times the bytes of the file, _CannotCount, as the
    names cannot be taken in time.
    """
    heading = _HEADER.search(data, 0, 1024 + len(b"%PDF-9.9"))
    header = heading.start() if heading else 0
    offsets = sorted({entry.offset for entry in table.values() if entry.type == 1 and entry.offset})
    budget = _SCANS * len(data)
    found: set[bytes] = set()
    for offset in offsets:
        start = header + offset
        names, stop = _object_names(data, start, min(len(data), start + budget))
        budget -= stop - start
        if budget <= 0 and stop < len(data):
            raise _CannotCount(_OVERLAPPING)
        found.update(names)
    numbers = sorted({entry.obj_stream_number for entry in table.values() if entry.type == 2})
    for number in numbers:
        found.update(_ANY_NAME.findall(object_stream(number)))
    return found


def _object_names(data: bytes, start: int, end: int) -> tuple[list[bytes], int]:
    """The names, without the slash, that the object written at `start` in
    `data` writes before `end`: outside its strings and comments, up to where
    its dictionary or array closes, and so not in the data of a stream, whose
    bytes would give names no dictionary holds. An object that does not
    close before `end` gives every name up to it, which can only give more.
    Also where the reading stopped.

    Strings nest their parentheses and a backslash escapes the next byte; a
    comment runs to the end of its line; a hex string ends at its >; as QPDF
    reads them (ISO 32000-1, 7.2 and 7.3)."""
    names: list[bytes] = []
    depth = 0
    at = start
    while at < end:
        found = _OBJECT_TOKEN.search(data, at, end)
        if found is None:
            break
        token = found.group()
        at = found.end()
        if token == b"(":
            nesting = 1
            while nesting and at < end:
                stop = _STRING_STOP.search(data, at, end)
                if stop is None:
                    at = end
                    break
                at = stop.end()
                byte = data[stop.start()]
                if byte == 0x5C:
                    at += 1
                else:
                    nesting += 1 if byte == 0x28 else -1
        elif token == b"%" or token == b"<":
            stop = (_LINE_END if token == b"%" else _HEX_END).search(data, at, end)
            at = stop.end() if stop is not None else end
        elif token in (b"<<", b"["):
            depth += 1
        elif token in (b">>", b"]"):
            depth -= 1
            if depth == 0:
                break
        elif token == b"endobj":
            if depth <= 0:
                break
        else:
            names.append(token[1:])
    return names, min(at, end)


def _white_in(name: str) -> bool:
    """Whether the bytes of `name`, as pikepdf gives it, hold 0x80 or 0xFF."""
    return _PDFIUM_WHITE.search(name.encode("utf-8", "surrogateescape")) is not None


def _holds_countable(resources: object, written: _WrittenNames) -> bool:
    """Whether `resources` hold anything a stream that uses them can make PDFium
    parse: a form, a Type 3 font, the group of a soft mask or a tiling pattern,
    under any key (#266). The members of a group are taken with values(), as
    _normal_appearances takes them; a state's entries only under the keys
    PDFium takes as /SMask or /Font that the file writes (`written`), not
    listed, which would resolve every value."""
    resources = _dict_of(resources)
    if resources is None:
        return False
    group = _dict_of(resources.get("/XObject"))
    for value in group.values() if group is not None else ():
        drawn = _dict_of(value)
        if drawn is not None and _subtype_is(drawn.get("/Subtype"), b"Form"):
            return True
    group = _dict_of(resources.get("/Font"))
    for value in group.values() if group is not None else ():
        font = _dict_of(value)
        if font is not None and _subtype_is(font.get("/Subtype"), b"Type3"):
            return True
    group = _dict_of(resources.get("/Pattern"))
    for value in group.values() if group is not None else ():
        pattern = _dict_of(value)
        if pattern is not None and pattern.get("/PatternType") == 1:
            return True
    group = _dict_of(resources.get("/ExtGState"))
    for value in group.values() if group is not None else ():
        state = _dict_of(value)
        if state is None:
            continue
        for key in written.mask_keys():
            mask = _dict_of(state[key]) if key in state else None
            if mask is not None and mask.get("/G") is not None:
                return True
        for key in written.font_keys():
            entry = state[key] if key in state else None
            for item in entry if isinstance(entry, pikepdf.Array) else ():
                font = _dict_of(item)
                if font is not None and _subtype_is(font.get("/Subtype"), b"Type3"):
                    return True
    return False


# Path operators checked for operand type and count by paths() (#276): fixed
# arities with `n` a number, `i` a whole number (integer or whole-valued real)
# and `/` a name, and the variable
# forms `d`, `sc`, `SC`, `scn` and `SCN` below. `Do` takes one name; a valid `Do`
# is also walked into its form.
_PATH_FIXED_OPERANDS: dict[str, str] = {
    "w": "n",
    "J": "i",
    "j": "i",
    "M": "n",
    "g": "n",
    "G": "n",
    "rg": "nnn",
    "RG": "nnn",
    "k": "nnnn",
    "K": "nnnn",
    "cs": "/",
    "CS": "/",
    "m": "nn",
    "l": "nn",
    "c": "nnnnnn",
    "v": "nnnn",
    "y": "nnnn",
    "re": "nnnn",
    "cm": "nnnnnn",
    "Do": "/",
    "h": "",
    "q": "",
    "Q": "",
    "S": "",
    "s": "",
    "f": "",
    "F": "",
    "f*": "",
    "B": "",
    "B*": "",
    "b": "",
    "b*": "",
    "n": "",
}
_PATH_OPERANDS_OPS = frozenset((*_PATH_FIXED_OPERANDS, "d", "sc", "SC", "scn", "SCN"))
_PATH_OPS_MAP = {op.encode("ascii"): op for op in _PATH_OPERANDS_OPS}
# Colour-setting operators exempted on a scope that sets a pattern colour
# (same set as `_PATH_COLOUR_OPS` in graphics/reader.py; a test guards equality).
_PATH_COLOUR_OPS = frozenset(("g", "G", "rg", "RG", "k", "K", "cs", "CS", "sc", "SC", "scn", "SCN"))

# Bytes rewritten in the scan's copy of a stream (review 221 point 3 and
# review 230 byte 0x0B): PDFium reads 0x80 and 0xFF as white space where QPDF
# reads them as part of a word, and QPDF reads 0x0B as white space where PDFium
# does not. Each is replaced without changing lengths: 0x80 and 0xFF by space
# (as PDFium reads them), 0x0B by 0x01, which is white space for neither, so
# QPDF does not split tokens at 0x0B either. #266 replaces 0x80 and 0xFF in
# the same way (`_as_pdfium_reads`); whichever of the two merges second joins
# them and keeps the 0x0B -> 0x01 replacement.
_SCAN_REWRITE_BYTES = re.compile(rb"[\x80\xff\x0b]")
_SCAN_REWRITE_MAP = bytes.maketrans(b"\x80\xff\x0b", b"  \x01")

# Detail of paths()'s Unknown(unreadable) when the operand scan itself raises
# an exception and cannot check a scope (#276 point 4, exceptions only).
_PATH_SCAN_UNREAD_DETAIL = "QPDF cannot read the content to check path operands"


class _PathNameUnknown(Exception):
    """Internal stop of a scope's scan: a Do name on the copy cannot be mapped
    to one PDFium name (#307). Caught as a scope exception like any other in
    the scan, which gives whole-page Unknown(unreadable)."""


def _pdfium_stream_for(
    owner: pikepdf.Stream,
    scratch: pikepdf.Pdf,
    copies: dict[tuple[int, int], tuple[pikepdf.Stream, bool, bool]],
) -> tuple[pikepdf.Stream, bool, bool]:
    """`(stream for the scan, vtab_active, ambiguous_01)` for `owner`, computed
    once per indirect stream of the scan's view and kept for the scan call.

    `vtab_active` is whether the decoded bytes hold raw 0x0B (so the copy
    rewrote raw 0x0B to 0x01); `ambiguous_01` is whether they also hold a byte
    0x01 or the escape `#01`, either of which also yields 0x01 in a QPDF name
    on the copy (#307). Direct streams (the joined page content) are not cached."""
    if not owner.is_indirect:
        return _copy_with_flags(owner, scratch)
    key = owner.objgen
    found = copies.get(key)
    if found is None:
        found = _copy_with_flags(owner, scratch)
        copies[key] = found
    return found


def _copy_with_flags(
    owner: pikepdf.Stream, scratch: pikepdf.Pdf
) -> tuple[pikepdf.Stream, bool, bool]:
    """Return the stream and the flags needed to recover a Do name (#307).

    On a copy, replace 0x80 and 0xFF with spaces and 0x0B with 0x01.
    Keep the original stream when none of these bytes occurs.
    """
    data = owner.read_bytes()
    stream = (
        owner
        if _SCAN_REWRITE_BYTES.search(data) is None
        else pikepdf.Stream(scratch, data.translate(_SCAN_REWRITE_MAP))
    )
    return stream, b"\x0b" in data, (b"\x01" in data or b"#01" in data)


def _path_num(value: object) -> bool:
    return isinstance(value, (int, Decimal)) and not isinstance(value, bool)


def _path_num_list(values) -> bool:
    return all(_path_num(v) for v in values)


def _path_operands_ok(op: str, operands: list, count: int) -> bool:
    """Whether `op` has the type and count of operands ISO 32000-1 allows.

    Type and count only (#276): no value ranges and no `w >= 0` check. `scn` and
    `SCN` take any number of numeric components followed by at most one name
    (DeviceN can have more than four); `d` takes any length of numeric array.
    `J` and `j` take one whole number: an integer or a whole-valued real such
    as `1.0` (PDFium renders `0.0`/`1.0`/`2.0` on `J` and `j` like `0`/`1`/`2`,
    substituting nothing; measured on PDFium 161.0.8216.0).
    """
    if op == "d":
        return (
            count == 2
            and len(operands) == 2
            and isinstance(operands[0], pikepdf.Array)
            and _path_num_list(operands[0])
            and _path_num(operands[1])
        )
    if op in ("sc", "SC"):
        return 1 <= count <= 4 and len(operands) == count and _path_num_list(operands)
    if op in ("scn", "SCN"):
        named = bool(operands) and isinstance(operands[-1], pikepdf.Name)
        numbers = operands[:-1] if named else operands
        if not _path_num_list(numbers):
            return False
        kept = len(numbers) + (1 if named else 0)
        # _ContentParser keeps the last _MAX_OPERANDS operands; count matches
        # kept only when all operands fit in that window.
        if len(operands) < _MAX_OPERANDS:
            return count == kept
        return count >= kept
    kinds = _PATH_FIXED_OPERANDS[op]
    if count != len(kinds) or len(operands) != count:
        return False
    for kind, item in zip(kinds, operands, strict=True):
        if kind == "n":
            if not _path_num(item):
                return False
        elif kind == "i":
            if isinstance(item, bool):
                return False
            if isinstance(item, int):
                continue
            if not (
                isinstance(item, Decimal) and item.is_finite() and item == item.to_integral_value()
            ):
                return False
        elif not isinstance(item, pikepdf.Name):
            return False
    return True


class _PathOperandFault(Exception):
    def __init__(self, op: str, detail: str) -> None:
        super().__init__(detail)
        self.op = op
        self.detail = detail


def _walk_path_operands(
    owner: pikepdf.Stream,
    context: _Context,
    depth: int,
    entered: tuple,
    scratch: pikepdf.Pdf,
    copies: dict[tuple[int, int], tuple[pikepdf.Stream, bool, bool]],
    colour_fault: list[tuple[str, str]],
) -> None:
    """Walk `owner` (and forms drawn by `Do` within depth < _FORM_DEPTH).

    A fault in a colour operator records the scope's first colour fault in
    `colour_fault` and the walk goes on; a fault in a non-colour operator
    raises `_PathOperandFault` and stops the walk of this scope (review 221:
    an exempt colour fault must not hide a later non-colour fault). Inline
    images and operators outside the list are skipped. Any other exception
    from reading or walking propagates to the caller (#276 point 4: an
    exception in the scan means the scope cannot be checked)."""
    parsed_owner, vtab_active, ambiguous_01 = _pdfium_stream_for(owner, scratch, copies)

    def read(op: str | None, operands: list, count: int) -> None:
        if op is None:
            return
        if op in _PATH_OPERANDS_OPS and not _path_operands_ok(op, operands, count):
            detail = f"{op} with operands ISO 32000-1 does not allow"
            if op in _PATH_COLOUR_OPS:
                if not colour_fault:
                    colour_fault.append((op, detail))
                return
            raise _PathOperandFault(op, detail)
        if op == "Do":
            # Operands passed _path_operands_ok: exactly one Name.
            name = operands[0]
            if vtab_active and b"\x01" in (raw_name := bytes(name)):
                # A 0x01 in the copy's name can be a raw 0x0B of the stream or
                # a real 0x01 (raw or `#01`). Map back only when unambiguous
                # (#307); otherwise cannot tell and refuse via scan exception.
                if ambiguous_01:
                    raise _PathNameUnknown("Do name byte 0x01 on the copy is ambiguous")
                # Rebuild a PDF name from bytes. A dictionary key converted
                # to Python text need not round-trip through UTF-8.
                restored = raw_name.replace(b"\x01", b"\x0b")
                name = _name_of(restored)
                if bytes(name) != restored:
                    raise _PathNameUnknown("Do name bytes cannot be restored")
            drawn, _ = context.lookup("/XObject", name)
            if isinstance(drawn, pikepdf.Stream) and _subtype_is(drawn.get("/Subtype"), b"Form"):
                key = drawn.objgen if drawn.is_indirect else None
                if depth < _FORM_DEPTH and (key is None or key not in entered):
                    inner = context.drawing(drawn)
                    next_entered = (*entered, key) if key is not None else entered
                    _walk_path_operands(
                        drawn, inner, depth + 1, next_entered, scratch, copies, colour_fault
                    )

    # Other parser faults do not by themselves invalidate path operands (#276).
    fault = _parse_content(parsed_owner, read, _PATH_OPS_MAP, strict=True, replay_operands=True)
    if fault in (_CONTENT_CUT, _HIDDEN_BY_OPERAND):
        raise _CannotCount(fault)


class _ByteWalkStop(Exception):
    """Internal stop of a byte-budget walk; `outcome` is the ContentWalk to report."""

    def __init__(self, outcome: ContentWalk) -> None:
        super().__init__(outcome.exceeded or outcome.detail)
        self.outcome = outcome


class _SizeUndetermined(Exception):
    """A stream's decoded byte size cannot be determined; `.detail` says why."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class _ParsedStreams:
    """What parsing a page makes PDFium parse, counted without parsing it.

    Measured with PDFium 153.0.7999.0 (issue G1): a form is parsed each time it
    is drawn; a tiling pattern and a soft mask group once, when first used,
    however often they are used; an annotation's normal appearance once per
    annotation, also when two annotations share it (every stream of /N is
    counted here, whichever one PDFium selects: an upper bound). Names are
    looked up as PDFium looks them up (_Context), and a stream is counted once
    per depth and per context.

    A Type 3 font counts for each font the page can reach (_Type3Font): those
    of the /Font of every resources a stream counted here uses, and those an
    array of any /ExtGState there refers to.

    The bytes PDFium reads as white space and QPDF does not are read as
    spaces (_PDFIUM_WHITE).

    The count defers shared resources until after the page content, so
    drawing order does not affect it (#266). For a soft mask group, distinct
    fallback resources can lead to different forms. Each such context counts
    separately.

    With `max_bytes` given (#213), the same walk also sums decoded content
    bytes: the page's `/Contents` stream parts together (not the joining
    spaces), each form each time it is drawn down to _FORM_DEPTH, tiling
    patterns and soft mask groups under their `_defer` once-keys, 257 times
    the largest glyph procedure's decoded bytes per Type 3 font the page
    reaches, and each stream of each annotation's normal appearance per
    annotation. Each stream's size is
    taken before QPDF parses it, Flate in pieces that are dropped, stopping at
    the first stream where `max_bytes` (or `max_forms` when also given) is passed.
    """

    def __init__(
        self,
        compressed: frozenset[int],
        *,
        max_forms: int | None = None,
        max_bytes: int | None = None,
    ) -> None:
        # Where the parts of a page's /Contents are joined, apart from the
        # document, which a count must not change.
        self._scratch = pikepdf.new()
        self._compressed = compressed
        self._instructions: dict[
            tuple[int, int],
            tuple[dict[tuple[str, bytes], tuple[pikepdf.Name, int]], frozenset[str], bool],
        ] = {}
        # The count of a stream at a depth in a context.
        self._counted: dict[tuple, int] = {}
        # Deduplicate deferred work per page, including the fallback
        # resource context in the key for a soft mask group (_defer).
        self._once: set = set()
        self._pending: list[Callable[[], int]] = []
        self._fonts: dict[object, _Type3Font] = {}
        # Whether the resources of each context hold anything counted
        # (_reaches_countable), by their owner or key.
        self._countable: dict[object, bool] = {}
        # The names holding 0x80 or 0xFF that the file writes, set by page().
        self._written = _WrittenNames(tuple)
        self._max_forms = max_forms
        self._max_bytes = max_bytes
        self._bytes_used = 0
        self._forms_used = 0
        # Exact own decoded size per indirect stream whose size fit when sized.
        self._sizes: dict[tuple[int, int], int] = {}
        # (form count, repeat bytes) of one visit's subtree per _stream key.
        self._subtrees: dict[tuple, tuple[int, int]] = {}
        self._last_stream_bytes = 0
        self._last_inner_bytes = 0
        self.outcome: ContentWalk | None = None

    def page(
        self,
        page: pikepdf.Dictionary,
        written: _WrittenNames,
        check: Callable[[int], bool] | None = None,
    ) -> int | str | None:
        """The count, the reason for refusing a non-name operand, or None.

        A stream QPDF decodes only in part, with a warning, is counted as far
        as it decodes: PDFium draws the same part (measured, issue G1).
        `written` are the names holding 0x80 or 0xFF that the file writes.
        """
        self._written = written
        written, node = _inherited_from(page, "/Resources")
        resources = _dict_of(written)
        holder = ("obj", node.objgen, "/Resources") if node.is_indirect else None
        owner = _owner(resources, holder)
        top = _Context(resources, ("page",), resources, ("page",), owner, owner)
        try:
            self._tree_names(page)
            if self._max_bytes is not None:
                # Size every page content part before joining or parsing them.
                self._page_content_bytes(page)
            total = self._content(self._page_content(page), None, top, 0)
            annots = page.get("/Annots")
            # Index only after the length check. Iteration can materialize
            # every array member before yielding the first one.
            size = len(annots) if isinstance(annots, pikepdf.Array) else 0
            for position in range(size):
                if check is not None and position % 128 == 0 and not check(size):
                    return None
                annot = annots[position]
                self._names(annot)
                ap = _dict_of(annot.get("/AP")) if isinstance(annot, pikepdf.Dictionary) else None
                self._names(ap)
                self._names(ap.get("/N") if ap is not None else None)
                for appearance in _normal_appearances(annot, self._compressed):
                    self._names(appearance)
                    total += self._stream(appearance, top.drawing(appearance), 0)
            # What is parsed once for the page; counting one can defer more.
            while self._pending:
                total += self._pending.pop()()
            if self._max_bytes is None:
                total += sum(font.count() for font in self._fonts.values())
            else:
                # Glyph procedure bytes (257 x largest procedure bytes per font)
                # were spent in _procedures; only their form count is added here.
                for font in self._fonts.values():
                    count = font.count()
                    total += count
                    self._add_forms(count)
                self.outcome = ContentWalk(forms=total, content_bytes=self._bytes_used)
        except MemoryError:
            raise
        except _ByteWalkStop as stop:
            self.outcome = stop.outcome
            return None
        except _UnnamedOperand as refusal:
            # Let the caller collect and check QPDF's warnings first.
            return str(refusal)
        except Exception:
            # pikepdf raises PdfError for a filter it does not know, TypeError
            # for an operator inside an array or a dictionary (measured, issue
            # G1), _CannotCount where the engines read an object differently,
            # and any exception where a warning filter makes one of its
            # warnings an error; none of them leaves a count.
            if self._max_bytes is not None:
                self.outcome = ContentWalk(detail=_CB_UNCOUNTED)
            return None
        finally:
            # Each waiting count holds this counter and QPDF's objects; none
            # outlives the page, whatever ended it, an interrupt among them.
            self._pending.clear()
            self._fonts.clear()
            self._subtrees.clear()
            self._sizes.clear()
        return total

    def _page_content(self, page: pikepdf.Dictionary) -> pikepdf.Stream:
        """The page's /Contents as one stream, parts joined as PDFium joins them."""
        contents = page.get("/Contents")
        if isinstance(contents, pikepdf.Stream):
            return contents
        # A part QPDF reads as a dictionary and PDFium as a stream (C1).
        _read_otherwise(contents, self._compressed)
        parts = []
        for part in contents if isinstance(contents, pikepdf.Array) else ():
            _read_otherwise(part, self._compressed)
            if isinstance(part, pikepdf.Stream):
                parts.append(part)
        # PDFium joins them with a space: a comment at the end of one part
        # runs on into the next (measured, C1).
        return pikepdf.Stream(self._scratch, b" ".join(part.read_bytes() for part in parts))

    def _content(self, owner, key, context: _Context, depth: int) -> int:
        """What parsing `owner` at `depth` makes PDFium parse besides it.

        In byte-budget mode also records `self._last_inner_bytes`, the sum of
        subtree bytes of its direct `Do` forms (once-only deferred items are
        not part of it)."""
        self._reach(context)
        found, unnamed, unsure = self._read(owner, key)
        if unnamed:
            self._refuse_unnamed(unnamed, context)
        if unsure and self._reaches_countable(context):
            raise _CannotCount(_IMAGE_END)
        total = 0
        inner_bytes = 0
        for (operator, _), (name, times) in found.items():
            if operator == "Do":
                drawn, _ = context.lookup("/XObject", name)
                self._names(drawn)
                if isinstance(drawn, pikepdf.Stream) and _subtype_is(
                    drawn.get("/Subtype"), b"Form"
                ):
                    target = context.drawing(drawn)
                    if self._max_bytes is None:
                        total += times * self._stream(drawn, target, depth + 1)
                    else:
                        # Each draw is visited in turn so the walk stops on the
                        # exact draw that first passes a limit.
                        for _ in range(times):
                            total += self._budget_stream(drawn, target, depth + 1)
                            inner_bytes += self._last_stream_bytes
                elif isinstance(drawn, pikepdf.Dictionary) and _subtype_is(
                    drawn.get("/Subtype"), b"Form"
                ):
                    _read_otherwise(drawn, self._compressed)
            elif operator == "gs":
                state, _ = context.lookup("/ExtGState", name)
                state = _dict_of(state)
                # PDFium takes an /ExtGState key as /SMask by its first four
                # bytes `SMas` (ProcessExtGS, cpdf_allstates.cpp), so look up
                # every mask key the file writes (`mask_keys`), by key alone
                # and never listing the state's entries (#271). Each group
                # stream found is deferred once for the page (#266's rule).
                for mkey in self._written.mask_keys() if state is not None else ():
                    if mkey not in state:
                        continue
                    mask = _dict_of(state[mkey])
                    self._names(mask)
                    group = mask.get("/G") if mask is not None else None
                    self._names(group)
                    if isinstance(group, pikepdf.Stream):
                        # Its own /Resources, else the page's (measured, issue G1);
                        # parsed with no font, when the page is rendered
                        # (CPDF_RenderStatus::LoadSMask,
                        # core/fpdfapi/render/cpdf_renderstatus.cpp, lines 1451-1452).
                        page = _Context(
                            context.fallback,
                            context.fallback_key,
                            context.fallback,
                            context.fallback_key,
                            context.fallback_owner,
                            context.fallback_owner,
                        )
                        # Its names fall back on the page's resources, or a
                        # glyph's: counted once for each (the review of #266).
                        self._defer(
                            ("mask", group.objgen, context.fallback_key),
                            lambda group=group, page=page: self._stream(
                                group, page.drawing(group), 0
                            ),
                        )
                    else:
                        _read_otherwise(group, self._compressed)
            else:  # scn, SCN
                pattern, _ = context.lookup("/Pattern", name)
                self._names(pattern)
                if isinstance(pattern, pikepdf.Stream) and pattern.get("/PatternType") == 1:
                    # Its own /Resources or none, and no fallback (measured);
                    # parsed when the page is rendered (CPDF_TilingPattern::Load,
                    # core/fpdfapi/page/cpdf_tilingpattern.cpp, lines 52-56).
                    alone = _ALONE
                    self._defer(
                        ("pattern", pattern.objgen),
                        lambda pattern=pattern, alone=alone: self._stream(
                            pattern, alone.drawing(pattern), 0
                        ),
                    )
                elif isinstance(pattern, pikepdf.Dictionary) and pattern.get("/PatternType") == 1:
                    _read_otherwise(pattern, self._compressed)
        self._last_inner_bytes = inner_bytes if self._max_bytes is not None else 0
        return total

    def _read(
        self, owner, key
    ) -> tuple[dict[tuple[str, bytes], tuple[pikepdf.Name, int]], frozenset[str], bool]:
        """The operators of `owner` that make PDFium parse more, each with the
        name it takes and how often it takes it; the `Do`/`gs` operators among
        them whose operand at the name's place is not a name (or is missing);
        and whether an inline image of it may end elsewhere for PDFium
        (_images_unsure). A stream is read once, in however many contexts it
        is drawn."""
        if key is not None and key in self._instructions:
            return self._instructions[key]
        found: dict[tuple[str, bytes], tuple[pikepdf.Name, int]] = {}
        unnamed: set[str] = set()
        data = owner.read_bytes()
        images: list[tuple[list | None, int | None, int | None]] = []

        def image(header: list | None, offset, length) -> None:
            images.append((header, offset, length))

        def read(op: str | None, operands: list, count: int) -> None:
            if op is None:
                return
            if not _operands_groupable(operands):
                raise _CannotCount("an operator inside an operand")
            # PDFium takes operands counted from the operator: the name is the
            # last operand of Do, gs and scn, the one before the size of Tf.
            at = 2 if op == "Tf" else 1
            if count < at or not isinstance(operands[-at], pikepdf.Name):
                if op in ("Do", "gs"):
                    unnamed.add(op)
                return
            name = _content_name(operands[-at])
            if op == "Tf":
                # A Type 3 font counts where the page can reach it (_reach);
                # the name of Tf is only checked to have bytes.
                return
            place = (op, bytes(name))
            first, times = found.get(place, (name, 0))
            found[place] = (first, times + 1)

        # The inline images are judged by the bytes as written; the
        # translation keeps their offsets.
        if fault := _parse_content(
            self._as_pdfium_reads(owner, data),
            read,
            _PARSE_OPS_MAP,
            image=image,
            lookups=_PARSE_LOOKUPS,
        ):
            raise _CannotCount(fault)
        unsure = _images_unsure(data, images)
        answer = (found, frozenset(unnamed), unsure)
        if key is not None:
            self._instructions[key] = answer
        return answer

    def _refuse_unnamed(self, unnamed: frozenset[str], context: _Context) -> None:
        """Refuse to count where an operator in `unnamed` (a `Do` or `gs` whose
        operand is not a name) may make PDFium parse what resources hold.

        PDFium takes the operand of `Do` and `gs` with GetString: a string
        gives its bytes (looked up whole, not cut like a name token) and a
        boolean its word (`true` or `false`); other operands give the empty
        name (measured with PDFium 161.0.8216.0 rendering, 2026-12-25). Both
        nameless and string/boolean operands are refused where resources
        hold what PDFium would parse: a form for `Do` (in `/XObject` of the
        stream's or fallback resources), a mask group for `gs` (under any
        key `mask_keys` gives in a state of `/ExtGState`). Entries of a
        state are looked up by key, never listed (#62). `Tf` needs no such
        refusal: Type 3 fonts are already counted where reachable (_reach).
        """
        res_dicts = [
            res for res in (context.resources, context.fallback) if _dict_of(res) is not None
        ]
        if "Do" in unnamed:
            for res in res_dicts:
                group = _dict_of(res.get("/XObject"))
                for value in group.values() if group is not None else ():
                    drawn = _dict_of(value)
                    if drawn is not None and _subtype_is(drawn.get("/Subtype"), b"Form"):
                        raise _UnnamedOperand(_UNNAMED_DO)
        if "gs" in unnamed:
            keys = self._written.mask_keys()
            for res in res_dicts:
                states = _dict_of(res.get("/ExtGState"))
                for value in states.values() if states is not None else ():
                    state = _dict_of(value)
                    if state is None:
                        continue
                    for mkey in keys:
                        if mkey not in state:
                            continue
                        mask = _dict_of(state[mkey])
                        if mask is not None and mask.get("/G") is not None:
                            raise _UnnamedOperand(_UNNAMED_GS)

    def _as_pdfium_reads(self, owner, data: bytes) -> pikepdf.Stream:
        """`owner`, or, where its decoded bytes `data` hold 0x80 or 0xFF, a
        stream of those bytes with each of them a space (_PDFIUM_WHITE), apart
        from the document."""
        if _PDFIUM_WHITE.search(data) is None:
            return owner
        return pikepdf.Stream(self._scratch, data.translate(_AS_SPACES))

    def _tree_names(self, page: pikepdf.Dictionary) -> None:
        """_names for the page and each ancestor its /Parent leads to, which
        it may inherit /Resources from."""
        node: object = page
        while isinstance(node, pikepdf.Dictionary):
            if node.is_indirect and not self._first(("tree", node.objgen)):
                break
            self._names(node)
            node = node.get("/Parent")

    def _names(self, value: object) -> None:
        """Refuse a name of `value` that holds 0x80 or 0xFF (_WrittenNames)."""
        self._written.refuse(value)

    def _reaches_countable(self, context: _Context) -> bool:
        """Whether the resources of `context`, or those it falls back on, hold
        anything that is counted (_holds_countable)."""
        for resources, owner, where in (
            (context.resources, context.owner, context.key),
            (context.fallback, context.fallback_owner, context.fallback_key),
        ):
            name = owner if owner is not None else where
            found = self._countable.get(name)
            if found is None:
                found = self._countable[name] = _holds_countable(resources, self._written)
            if found:
                return True
        return False

    def _reach(self, context: _Context) -> None:
        """Take each Type 3 font a stream in `context` can reach, whether or
        not it is selected: in the /Font of its resources and of those it
        falls back on, and in the array of any /ExtGState there under a key
        PDFium takes as /Font, whether or not a gs names it. Each is
        resolved, so that QPDF warns of one it mis-reads (issue #62's rule).
        The members of a group are taken with items(): a key that is no UTF-8
        comes with surrogate escapes, which get() refuses (measured, issue
        G1). A state's entries are not listed, which would resolve every
        value: only the keys PDFium takes as /Font that the file writes are
        looked up (_WrittenNames)."""
        for resources, owner, where in (
            (context.resources, context.owner, context.key),
            (context.fallback, context.fallback_owner, context.fallback_key),
        ):
            resources = _dict_of(resources)
            if resources is None or not self._first(("reach", owner or where)):
                continue
            self._names(resources)
            for kind in ("/XObject", "/Pattern"):
                self._names(resources.get(kind))
            written = resources.get("/Font")
            fonts = _dict_of(written)
            self._names(fonts)
            within = _owner(written, _within(owner, "/Font"))
            for name, value in fonts.items() if fonts is not None else ():
                self._reached(value, _within(within, name))
            written = resources.get("/ExtGState")
            states = _dict_of(written)
            self._names(states)
            within = _owner(written, _within(owner, "/ExtGState"))
            for name, value in states.items() if states is not None else ():
                state = _dict_of(value)
                self._names(state)
                at = _owner(value, _within(within, name))
                for entry in self._written.font_keys() if state is not None else ():
                    if entry not in state:
                        continue
                    item = state[entry]
                    array = _owner(item, _within(at, entry))
                    for index, font in enumerate(item if isinstance(item, pikepdf.Array) else ()):
                        self._reached(font, _within(array, index))

    def _reached(self, value: object, holder: tuple | None) -> None:
        """Count `value` where it is a Type 3 font, once for the page.

        A font written in place is known by `holder`, the object that holds it
        and the path inside that object, not by the way it was reached, which a
        cycle of resources makes endless (the review of #266); where that is
        unknown, the page is uncountable."""
        font = _dict_of(value)
        self._names(font)
        if font is None or not _subtype_is(font.get("/Subtype"), b"Type3"):
            return
        key = _owner(font, holder)
        if key is None:
            raise _CannotCount("a Type 3 font written in place in an object that is not known")
        if key not in self._fonts:
            record = self._fonts[key] = _Type3Font(font)
            self._defer(("glyphs", key), lambda: self._procedures(record))

    def _procedures(self, record: _Type3Font) -> int:
        """Read the font's glyph procedures: the largest count of one, counted
        with the font, after the content (_Type3Font.count). One that may make
        PDFium parse another stream (_PARSES_MORE) makes the page uncountable;
        the others parse themselves only, so they are read with no resources."""
        procs = _dict_of(record.font.get("/CharProcs"))
        self._names(procs)
        largest_bytes = 0
        for proc in procs.values() if procs is not None else ():
            if isinstance(proc, pikepdf.Stream):
                if self._max_bytes is not None:
                    # Size each procedure before decoding it for _PARSES_MORE
                    # (bounded by what is left: a larger one passes the budget
                    # multiplied by 257 too). Spend only below: 257 times the
                    # largest procedure's bytes per font (#213 amended decision).
                    proc_bytes = self._own_bytes(proc)
                if _PARSES_MORE.search(proc.read_bytes()):
                    raise _CannotCount(
                        "a glyph procedure of a Type 3 font may make PDFium parse another stream"
                    )
                record.largest = max(record.largest, self._plain_stream(proc, _ALONE, 0))
                if self._max_bytes is not None:
                    largest_bytes = max(largest_bytes, proc_bytes)
            else:
                _read_otherwise(proc, self._compressed)
        if self._max_bytes is not None:
            self._spend(_TYPE3_CODES * largest_bytes)
        return 0

    def _first(self, key) -> bool:
        """Whether `key` is met for the first time on the page."""
        if key in self._once:
            return False
        self._once.add(key)
        return True

    def _defer(self, key, count: Callable[[], int]) -> None:
        """Count `count()` once for the page, after the content, where `key` is new.

        Not in the subtotal of the stream that meets it first: that is
        multiplied by the times the stream is drawn, and which stream meets it
        first depends on the order of the drawing (#266).
        """
        if self._first(key):
            self._pending.append(count)

    def _stream(self, stream: pikepdf.Stream, context: _Context, depth: int) -> int:
        """1 for the stream, and what parsing it at `depth` in `context` makes PDFium parse."""
        if self._max_bytes is not None:
            return self._budget_stream(stream, context, depth)
        return self._plain_stream(stream, context, depth)

    def _plain_stream(self, stream: pikepdf.Stream, context: _Context, depth: int) -> int:
        """The form count of one stream visit (#266), without byte budgeting."""
        if depth > _FORM_DEPTH:
            return 1
        key = (stream.objgen, depth, context.key, context.fallback_key)
        counted = self._counted.get(key)
        if counted is None:
            # A stream that draws itself does so one level deeper, under
            # another key, so the recursion ends at _FORM_DEPTH.
            counted = 1 + self._content(stream, stream.objgen, context, depth)
            self._counted[key] = counted
        return counted

    def _budget_stream(self, stream: pikepdf.Stream, context: _Context, depth: int) -> int:
        """One visit to a stream in byte-budget mode: spends its subtree bytes
        and charges its forms, returning the form count of the visit.

        A cache miss spends its own bytes before walking (and so before
        parsing) its forms; a cache hit spends the cached subtree bytes without
        walking again, so a form drawn many times is inflated and sized once.
        """
        if depth > _FORM_DEPTH:
            # Drawn deeper than _FORM_DEPTH: counted once and not parsed (#266),
            # so its bytes are not counted.
            self._add_forms(1)
            self._last_stream_bytes = 0
            return 1
        key = (stream.objgen, depth, context.key, context.fallback_key)
        known = self._subtrees.get(key)
        if known is not None:
            count, sub_bytes = known
            self._add_forms(count)
            self._spend(sub_bytes)
            self._last_stream_bytes = sub_bytes
            return count
        self._add_forms(1)
        size = self._own_bytes(stream)
        self._spend(size)
        inner = self._content(stream, stream.objgen, context, depth)
        sub_bytes = size + self._last_inner_bytes
        count = 1 + inner
        self._subtrees[key] = (count, sub_bytes)
        self._last_stream_bytes = sub_bytes
        return count

    def _page_content_bytes(self, page: pikepdf.Dictionary) -> None:
        """Spend the decoded bytes of each stream part of /Contents, summing them
        (the spaces PDFium puts between parts belong to no stream)."""
        contents = page.get("/Contents")
        if isinstance(contents, pikepdf.Stream):
            self._spend(self._own_bytes(contents))
        elif isinstance(contents, pikepdf.Array):
            for part in contents:
                if isinstance(part, pikepdf.Stream):
                    self._spend(self._own_bytes(part))

    def _own_bytes(self, stream: pikepdf.Stream) -> int:
        """Exact decoded size of `stream` fitting the budget left; raises
        _ByteWalkStop (exceeded or undetermined detail) otherwise."""
        assert self._max_bytes is not None
        objgen = stream.objgen if stream.is_indirect else None
        if objgen is not None and objgen in self._sizes:
            return self._sizes[objgen]
        remaining = self._max_bytes - self._bytes_used
        try:
            size = _content_bytes_of(stream, remaining)
        except _SizeUndetermined as err:
            raise _ByteWalkStop(ContentWalk(detail=err.detail)) from None
        if size > remaining:
            raise _ByteWalkStop(
                ContentWalk(exceeded="max_content_bytes_per_page", found=self._max_bytes + 1)
            )
        if objgen is not None:
            self._sizes[objgen] = size
        return size

    def _spend(self, amount: int) -> None:
        assert self._max_bytes is not None
        if amount > self._max_bytes - self._bytes_used:
            raise _ByteWalkStop(
                ContentWalk(exceeded="max_content_bytes_per_page", found=self._max_bytes + 1)
            )
        self._bytes_used += amount

    def _add_forms(self, count: int) -> None:
        self._forms_used += count
        if self._max_forms is not None and self._forms_used > self._max_forms:
            raise _ByteWalkStop(
                ContentWalk(
                    exceeded="max_forms_per_page",
                    found=self._forms_used,
                    forms=self._forms_used,
                )
            )


# The operators of text and of the graphics state the text depends on, with
# the operands each takes: "n" a number, "i" an integer, "s" a string, "a" an
# array of strings and numbers, "/" a name (ISO 32000-1, 8.4.4, 9.3, 9.4).
_TEXT_OPERATORS = {
    "q": "", "Q": "", "cm": "nnnnnn", "BT": "", "ET": "",
    "Tc": "n", "Tw": "n", "Tz": "n", "TL": "n", "Tr": "i", "Ts": "n", "Tf": "/n",
    "Td": "nn", "TD": "nn", "Tm": "nnnnnn", "T*": "", "Tj": "s", "'": "s", '"': "nns",
    "TJ": "a", "Do": "/",
}  # fmt: skip

# A gs whose state pdfacts cannot read (#165): the (reason, detail) of the
# Unknown each of the two alphas and the soft mask becomes, until a later gs
# sets them or Q restores them. It makes the page's text unknown only where the
# state may set a font, or sets one wrongly, and text is shown before another
# operator sets one (#193).
_GS_OPERANDS = ("invalid-in-file", "the gs of the content does not take one name")
_GS_MISSING = (
    "invalid-in-file",
    "the gs names no dictionary of graphics state the resources hold",
)
_GS_FONT = (
    "invalid-in-file",
    "the /Font of the graphics state is not an array of a reference to a font and a size",
)
_BASE_FONT = ("invalid-in-file", "the font's /BaseFont is not a name")
_BASE_FONT_NAME = ("unreadable", f"the font's /BaseFont is {_STRAY_NAME}")
_GS_CA = ("invalid-in-file", "the /ca of the graphics state is not a number from 0 to 1")
_GS_CA_STROKE = ("invalid-in-file", "the /CA of the graphics state is not a number from 0 to 1")
# What a state gives, for the fill, the stroke and the mask together, where
# the view it is read in warns, and where the document's views are spent.
_STATE_UNREAD = ("unreadable", "QPDF warns while a state of graphics state is read")
_STATE_SPENT = (
    "unreadable",
    "the state was not read: the document has opened the views it allows"
    " for the reads beside the text",
)
_GROUP_UNREAD = ("unreadable", "QPDF warns while the /Group of the form is read")
_GROUP_SPENT = (
    "unreadable",
    "the /Group was not read: the document has opened the views"
    " it allows for the reads beside the text",
)
# Why the values annotation_quiet reads are unreadable, and why a /P is
# invalid-in-file.
_ANNOT_QUIET_UNREAD = "QPDF warns while the entries of the annotation are read"
_ANNOT_QUIET_SPENT = (
    "the entries of the annotation were not read: the document has opened"
    " the views it allows for the annotations"
)
_ANNOT_P_DETAIL = "the /P of the annotation is not a reference to a dictionary"

# What _QuietView.read gives for a step that failed, and for one that was not
# begun because the views are spent: never a value of a fact.
_UNREAD = object()
_SPENT = object()

# What a name stands for whose state is written in the /ExtGState dictionary.
_IN_PLACE = object()


class _QuietView:
    """A view of the file for the facts read beside the text: one for the
    states of graphics state and a form's /Group, one for the colour spaces,
    and one for values of the annotations.

    Reading an object can make QPDF warn, and a warning in the view the text
    is read from makes the page's text unknown (page_content_text). So these
    objects are read in a view of their own, in steps: read(key, function)
    gives what `function(view)` gives, plain values and no object of pikepdf's.

    QPDF warns of an object once, when it resolves it, and gives what it made
    of the object from then on without a word. So a view that has warned is
    closed, and the next step opens another, at most BOUND in a document.
    What a step gave is kept for the document, a failure too, so that every
    page and rule set gets the same answer.

    An error of the engine is a failure of the step. Any other exception
    closes the view, is raised as it is, and leaves the step to be tried
    again."""

    BOUND = 8

    def __init__(
        self,
        data: bytes,
        password: str | None,
        counts: Callable[[str], bool] = lambda text: True,
    ) -> None:
        self._data = data
        self._password = password
        # Whether a warning is one, by its text.
        self._counts = counts
        # Plain data converted from the view that is open, for its steps to share.
        self.converted = _Kept()
        # The view the next step reads: one whose last step ended without a
        # warning, never one a step is reading. And all that was opened and is
        # not closed yet, each view before its input: what an interrupt kept
        # from being closed is closed with the next one.
        self._view: pikepdf.Pdf | None = None
        self._unclosed: list[pikepdf.Pdf | _Input] = []
        self._kept: dict[object, object] = {}
        self.openings = 0
        self.warned_steps = 0

    def read(self, key, function, *, warned_apart: bool = False):
        """What the step `key` gives: _UNREAD where it fails or QPDF warns,
        _SPENT where it needs a view more than BOUND. With `warned_apart`
        the function drains the warnings itself and gives a pair: what is
        kept, and whether there were any."""
        if key in self._kept:
            return self._kept[key]
        if self._view is None and self.openings >= self.BOUND:
            return _SPENT
        try:
            # Taken away until the step has ended: whatever breaks it off, no
            # later step reads a view whose warnings are spent.
            view, self._view = self._view, None
            if view is None:
                view = self._open()
            value = function(view)
            if warned_apart:
                value, warned = value
            elif warned := any(self._counts(str(text)) for text in view.get_warnings()):
                value = _UNREAD
        except (pikepdf.PasswordError, pikepdf.PdfError):
            value, warned = _UNREAD, True
        except BaseException:
            with suppress(Exception):
                self.close()
            raise
        if warned:
            self.warned_steps += 1
            self.close()
        self._kept[key] = value
        if not warned:
            self._view = view
        return value

    def _open(self) -> pikepdf.Pdf:
        self.openings += 1
        self.converted = _Kept()
        before = len(self._unclosed)
        view = _opened(
            self._data,
            self._password,
            self._unclosed,
            attempt_recovery=False,
            inherit_page_attributes=False,
        )
        self._unclosed.insert(before, view)
        # What QPDF says of the file as it opens is no step's.
        view.get_warnings()
        return view

    def close(self) -> None:
        """Close the view, if one is open; the next step opens another. An
        engine's error in closing changes no answer. After an interrupt the
        next call closes what this one did not."""
        self._view = None
        with suppress(pikepdf.PasswordError, pikepdf.PdfError):
            close_each(*self._unclosed)
        self._unclosed = []

    def forget(self) -> None:
        """Let go of the bytes, the password and what was read."""
        self._data = b""
        self._password = None
        self._kept = {}
        self.converted = _Kept()


class _StateFont(NamedTuple):
    """The /Font of a state: the font's object number and generation, and the size."""

    objgen: tuple[int, int]
    size: float


class _Named:
    """Where the names of one kind of resource lead, looked up in a _QuietView."""

    def __init__(self, quiet: _QuietView, page: tuple[int, int]) -> None:
        self._quiet = quiet
        self._page = page

    def find(self, kind: str, name: bytes, places: tuple[tuple, tuple]):
        """Where the object is that `name` stands for in the resources' `kind`:
        a key, and the function that gets it from a view. None where the name
        stands for no object, _UNREAD or _SPENT. `places` are the keys of the
        contexts the name is looked up in, in the order of _Context.lookup."""
        quiet = self._quiet
        for place in places:
            objgen = self._page if place == ("page",) else place[1]
            holder = quiet.read(
                ("holder", kind, objgen), lambda view, o=objgen: _holder(view, o, kind)
            )
            if holder is not None:
                break
        if holder in (None, _UNREAD, _SPENT):
            return holder
        names = quiet.read(
            ("names", holder), lambda view: _names_in(view, holder), warned_apart=True
        )
        if names not in (_UNREAD, _SPENT) and names[1]:
            # One of them is broken: which, a view that has not warned tells.
            named = names[0]
            names = quiet.read(
                ("sound", holder), lambda view: _sound(view, holder, named), warned_apart=True
            )
        if names in (_UNREAD, _SPENT):
            return names
        # What a name that is not among them stands for: False is None here.
        found = names[0].get(name, names[1] or None)
        if found in (None, _UNREAD):
            return found
        if found is _IN_PLACE:
            return (holder, name), lambda view: _held(view, holder).get(_name_of(name))
        return (found,), lambda view: view.get_object(found)

    def read(self, key, function):
        return self._quiet.read(key, function)


class _States(_Named):
    """What the gs of a page's content set, and which of its forms are
    transparency groups (#165, #193), read in the document's _QuietView."""

    def set_by(
        self, operands, count: int, context: _Context
    ) -> tuple[tuple, _StateFont | tuple[str, str] | None]:
        """What a gs with `count` operands sets, `operands` the last of them.
        First, for the fill and for the stroke a Decimal, for the soft mask True
        or False. Second, the font. Each is None for what the gs leaves as it
        is, and a (reason, detail) for what is unknown."""
        # A gs that names no state sets no font either: nothing is there that
        # could hold one. A state that is not read, or one of the names where
        # there should be one operand, may hold one; so may a name the parser
        # did not keep.
        if count != 1 or not isinstance(operands[0], pikepdf.Name):
            named = count > len(operands) or any(
                isinstance(operand, pikepdf.Name) for operand in operands
            )
            return (_GS_OPERANDS,) * 3, _GS_OPERANDS if named else None
        places = (context.key, context.fallback_key)
        found = self.find("/ExtGState", bytes(operands[0]), places)
        if found is None:
            return (_GS_MISSING,) * 3, None
        if found is not _UNREAD and found is not _SPENT:
            key, state = found
            # The object alone first, so that a broken one costs one view.
            whole = self._quiet.read(
                ("whole", *key), lambda view: isinstance(state(view), pikepdf.Dictionary)
            )
            found = whole if whole is _UNREAD or whole is _SPENT else found
        if found is _UNREAD or found is _SPENT:
            unknown = _STATE_UNREAD if found is _UNREAD else _STATE_SPENT
            return (unknown,) * 3, unknown
        # Two steps, so that a warning about a soft mask costs no font. The
        # font first: the other step may close the view.
        font = self._quiet.read(("font", *key), lambda view: _state_font(state(view)))
        sets = self._quiet.read(("state", *key), lambda view: _state_sets(state(view)))
        if font is _UNREAD or font is _SPENT:
            font = _STATE_UNREAD if font is _UNREAD else _STATE_SPENT
        if sets is _UNREAD or sets is _SPENT:
            return (_STATE_UNREAD if sets is _UNREAD else _STATE_SPENT,) * 3, font
        return sets or (_GS_MISSING,) * 3, font

    def group(self, form: tuple[int, int]) -> bool | tuple[str, str]:
        """Whether the form is a transparency group, or the (reason, detail)
        of what is unknown for it."""
        found = self._quiet.read(("group", form), lambda view: _is_group(view, form))
        if found is _UNREAD:
            return _GROUP_UNREAD
        return _GROUP_SPENT if found is _SPENT else found


# Where a dictionary is for a view opened later (a resource dictionary such as
# /ExtGState or /ColorSpace, or a container a reader reaches by keys and array
# indices): the object it lies in, and the keys or indices leading to it.
type _Holder = tuple[tuple[int, int], tuple[str | int, ...]]


def _holder(view: pikepdf.Pdf, objgen: tuple[int, int], kind: str) -> _Holder | None:
    """The dictionary `kind` in the resources of the page or form `objgen`; None
    where it has none. Pages that share one are given the same."""
    resources, node = _resources_of(view.get_object(objgen))
    keys: tuple[str, ...] = ("/Resources", kind)
    if node.is_indirect:
        objgen = node.objgen
    if _dict_of(resources) is None:
        return None
    if resources.is_indirect:
        objgen, keys = resources.objgen, keys[1:]
    states = resources.get(kind)
    if _dict_of(states) is None:
        return None
    return (states.objgen, ()) if states.is_indirect else (objgen, keys)


def _resources_of(node):
    """The /Resources of a page, which it may inherit, or of a form, and the
    object they are on."""
    if isinstance(node, pikepdf.Stream):
        return node.get("/Resources"), node
    return _inherited_from(node, "/Resources")


def _held(view: pikepdf.Pdf, holder: _Holder):
    objgen, keys = holder
    held: object = view.get_object(objgen)
    for key in keys:
        if isinstance(key, int):
            held = held[key] if isinstance(held, pikepdf.Array) and 0 <= key < len(held) else None
        elif isinstance(held, (pikepdf.Dictionary, pikepdf.Stream)):
            held = _resources_of(held)[0] if key == "/Resources" else held.get(key)
        else:
            return None
        if held is None:
            return None
    return held.stream_dict if isinstance(held, pikepdf.Stream) else held


def _names_in(view: pikepdf.Pdf, holder: _Holder) -> tuple[object, bool]:
    """What the names of a dictionary of the resources stand for, the number of
    an object, _IN_PLACE or None for null, with whether QPDF warned, and that
    once more, for _QuietView. Listing them resolves every object."""
    named: dict[bytes, object] = {}
    # A number too as an object, which knows its reference.
    with pikepdf.explicit_conversion():
        for name, value in _held(view, holder).items():
            if value is not None:
                value = value.objgen if value.is_indirect else _IN_PLACE
            named[name.encode("utf-8", "surrogateescape")] = value
    heard = bool(view.get_warnings())
    return (named, heard), heard


def _sound(view: pikepdf.Pdf, holder: _Holder, named: dict[bytes, object]) -> tuple[object, bool]:
    """`named` with _UNREAD for the objects QPDF warns of, and with what any
    other name stands for: None, or _UNREAD where QPDF made null of an object
    it warned of. All are resolved in one view, so that the broken objects of a
    dictionary cost no more views, however many they are; those that share an
    object stream with a broken object are found out one by one."""
    holding = _held(view, holder)
    if view.get_warnings():
        return _UNREAD, True
    # Those that are null first: QPDF warns of an object once, and an object
    # beside it in its object stream would take the warning.
    for name, place in named.items():
        if place is None:
            holding.get(_name_of(name))
    lost = bool(view.get_warnings())
    broken: dict[object, bool] = {None: lost, _IN_PLACE: False}
    for place in named.values():
        if place not in broken:
            # Asked for its kind, an object is resolved.
            isinstance(view.get_object(place), pikepdf.Dictionary)
            broken[place] = bool(view.get_warnings())
    found = {name: _UNREAD if broken[place] else place for name, place in named.items()}
    return (found, _UNREAD if lost else None), any(broken.values())


def _name_of(raw: bytes) -> pikepdf.Name:
    """The name of these bytes, the slash the first of them."""
    escaped = raw[1:].hex("#").encode()
    return pikepdf.Object.parse(b"/#" + escaped if escaped else b"/")


def _state_sets(found: object) -> tuple | None:
    """The alphas and the soft mask a state dictionary sets, as _States.set_by
    gives them; None where it is no dictionary."""
    if not isinstance(found, pikepdf.Dictionary):
        return None
    mask = found.get("/SMask")
    if mask is not None:
        mask = not (isinstance(mask, pikepdf.Name) and bytes(mask) == b"/None")
    return _alpha(found.get("/ca"), _GS_CA), _alpha(found.get("/CA"), _GS_CA_STROKE), mask


def _state_font(found: object) -> _StateFont | tuple[str, str] | None:
    """The /Font of a state dictionary (Table 58): an array of a reference to
    a font dictionary, and the size. None where there is none."""
    entry = found.get("/Font") if isinstance(found, pikepdf.Dictionary) else None
    if entry is None:
        return None
    if isinstance(entry, pikepdf.Array) and len(entry) == 2:
        font, size = entry[0], _number(entry[1])
        if isinstance(font, pikepdf.Dictionary) and font.is_indirect and size is not None:
            return _StateFont(font.objgen, size)
    return _GS_FONT


def _alpha(value: object, invalid: tuple[str, str]) -> Decimal | tuple[str, str] | None:
    """A /ca or a /CA; `invalid` for anything but a number that is written as
    one from 0 to 1, None where the key is absent."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | Decimal) or not 0 <= value <= 1:
        return invalid
    return ALPHAS.create_decimal(value)


def _is_group(view: pikepdf.Pdf, form: tuple[int, int]) -> bool:
    """Whether /Group is a dictionary whose /S is /Transparency."""
    group = view.get_object(form).get("/Group")
    if not isinstance(group, pikepdf.Dictionary):
        return False
    kind = group.get("/S")
    return isinstance(kind, pikepdf.Name) and bytes(kind) == b"/Transparency"


def _operands(op: str, operands, count: int | None = None) -> list:
    """The operands of `op` as plain values: floats, ints, bytes, names, and
    for TJ a list of bytes and floats; TextUnread where they are not what
    ISO 32000-1 has the operator take. `count` is how many operands the
    operator had where the parser kept only some of them (all of them when
    the count is small)."""
    kinds = _TEXT_OPERATORS[op]
    total = len(operands) if count is None else count
    if total == 0 and not kinds:
        return []
    values: list = []
    if total == len(kinds):
        for kind, operand in zip(kinds, operands, strict=True):
            if kind == "n":
                value = _number(operand)
            elif kind == "i":
                value = (
                    operand if isinstance(operand, int) and not isinstance(operand, bool) else None
                )
            elif kind == "s":
                value = bytes(operand) if isinstance(operand, pikepdf.String) else None
            elif kind == "/":
                value = (
                    operand if isinstance(operand, pikepdf.Name) and _name_bytes(operand) else None
                )
            else:
                value = _shown_items(operand)
            if value is None:
                break
            values.append(value)
        else:
            return values
    raise TextUnread("invalid-in-file", f"{op} with operands ISO 32000-1 does not allow")


def _shown_items(operand: object) -> list | None:
    """The strings and numbers of a TJ array; None for anything else."""
    if not isinstance(operand, pikepdf.Array):
        return None
    items: list = []
    for item in operand:
        if isinstance(item, pikepdf.String):
            items.append(bytes(item))
        else:
            number = _number(item)
            if number is None:
                return None
            items.append(number)
    return items


# The operators _Colours reads: those that may set a pattern colour.
_COLOUR_OPERATORS = frozenset(("cs", "CS", "scn", "SCN"))
# The operators _read_text's callback is called for; the others end in the
# parser, one that is not UTF-8 as its fault.
_TEXT_OPS_MAP = {k.encode("ascii"): k for k in (*_TEXT_OPERATORS, "gs", *_COLOUR_OPERATORS)}


def _shown_size(data: bytes, start: int, end: int) -> int:
    """PDFium retains raw CR and LF separately. A backslash continuation
    contributes nothing, and an escape or up to three octal digits one byte.
    Parentheses inside the outer pair count like ordinary string data."""
    if data[start] == 60:
        return (sum(c in b"0123456789abcdefABCDEF" for c in data[start + 1 : end - 1]) + 1) // 2
    pos = start + 1
    size = 0
    while pos < end - 1:
        ch = data[pos]
        pos += 1
        if ch == 92:
            ch = data[pos]
            pos += 1
            if ch in b"\r\n":
                if ch == 13 and data[pos : pos + 1] == b"\n":
                    pos += 1
                continue
            if ch in b"01234567":
                for _ in range(2):
                    if pos >= end - 1 or data[pos] not in b"01234567":
                        break
                    pos += 1
        size += 1
    return size


def _long_text_string(owner, context: _Context, joined: _ParsedStreams) -> StringScan:
    """Visit forms breadth first, once per resource context."""
    pending = [(owner, context, 0)]
    seen = set()
    length = None
    span = []
    ops = {op: _TEXT_OPS_MAP[op] for op in (b"Tj", b"TJ", b"'", b'"', b"Do")}

    def read(op, operands, count):
        nonlocal length
        if op is None or length is not None:
            return
        if not operands or not _operands_groupable(operands):
            raise _CannotCount("unresolved text or form operand")
        last = operands[-1]
        if op == "Do":
            if depth >= _FORM_DEPTH or not isinstance(last, pikepdf.Name):
                raise _CannotCount("unresolved Do")
            name = _content_name(last)
            start, end = span
            if end - start > _PDFIUM_NAME:
                # PDFium cuts the written token before decoding #xx (#291).
                raw = data[start : start + _PDFIUM_NAME]
                if not raw.startswith(b"/") or re.search(rb"#(?![0-9A-Fa-f]{2})", raw):
                    raise _CannotCount("ambiguous truncated form name")
                name = _content_name(_name_of(b"/" + _qpdf_name(raw[1:])))
            form, _ = current.lookup("/XObject", name)
            _read_otherwise(form, joined._compressed)
            if isinstance(form, pikepdf.Stream) and _subtype_is(form.get("/Subtype"), b"Form"):
                inner = current.drawing(form)
                key = (form.objgen, inner.key)
                if key not in seen:
                    if joined._max_bytes is not None:
                        joined._add_forms(1)
                        joined._spend(joined._own_bytes(form))
                    seen.add(key)
                    pending.append((form, inner, depth + 1))
            return
        start, end = span
        if end - start <= 32767:
            return
        for _, left, right in _syntax_tokens(data, start, end):
            if right - left > 32767 and data[left] in b"(<":
                size = _shown_size(data, left, right)
                if size > 32767:
                    length = size
                    return

    for step in pending:
        stream, current, depth = step
        data = stream.read_bytes()
        # Even a parser stopping early cannot hide a long string here.
        if len(data) <= 32767 and b"Do" not in data:
            continue
        images = []
        ending = []
        fault = _parse_content(
            joined._as_pdfium_reads(stream, data),
            read,
            ops,
            last_span=span,
            image=lambda *args, target=images: target.append(args),
            end_state=ending,
        )
        if fault or ending != [0] or _images_unsure(data, images):
            return _INDETERMINATE
        if length is not None:
            return StringScan(False, length)
    return _COMPLETE


def _read_text(
    owner: pikepdf.Stream,
    context: _Context,
    depth: int,
    machine: TextMachine,
    fonts: _PageFonts,
    states: _States,
    colours: _Colours,
    entered: tuple,
) -> None:
    """Feed `machine` the text of `owner`, forms where they are drawn."""
    images: list[tuple[int, int]] = []

    def read(op: str | None, operands: list, count: int) -> None:
        if op is None:
            images.append((operands[0], operands[1]))
            return
        if op == "gs":
            # Outside the strict rule of the text operators: the alphas are
            # never worth the text of the page (issue #165). Read in the
            # view of their own; here only a font the state sets.
            if not _operands_groupable(operands):
                raise TextUnread("invalid-in-file", "an operand that holds an operator")
            sets, font = states.set_by(operands, count, context)
            machine.extgstate(*sets)
            if isinstance(font, _StateFont):
                # Read where text is shown with it, for no text may be.
                objgen = font.objgen
                machine.font(lambda at=objgen: _font_of_state(at, fonts), font.size)
            elif font is not None:
                machine.font_unknown(font)
            return
        if op in _COLOUR_OPERATORS:
            if not _operands_groupable(operands):
                raise TextUnread("invalid-in-file", "an operand that holds an operator")
            colours.set_by(op, operands, context)
            return
        if op == "q" and count == 0:
            machine.save()
            return
        if op == "Q" and count == 0:
            machine.restore()
            return
        values = _operands(op, operands, count)
        if op == "cm":
            machine.concat(tuple(values))
        elif op == "BT":
            machine.begin()
        elif op == "Tc":
            machine.char_spacing(values[0])
        elif op == "Tw":
            machine.word_spacing(values[0])
        elif op == "Tz":
            machine.horizontal_scaling(values[0])
        elif op == "TL":
            machine.leading(values[0])
        elif op == "Tr":
            machine.render_mode(values[0])
        elif op == "Ts":
            machine.rise(values[0])
        elif op == "Tf":
            machine.font(_font(values[0], context, fonts), values[1])
        elif op in ("Td", "TD"):
            if op == "TD":
                machine.leading(-values[1])
            machine.move(values[0], values[1])
        elif op == "Tm":
            machine.set_matrix(tuple(values))
        elif op == "T*":
            machine.next_line()
        elif op == "Tj":
            machine.show(values[0])
        elif op == "'":
            machine.next_line()
            machine.show(values[0])
        elif op == '"':
            machine.word_spacing(values[0])
            machine.char_spacing(values[1])
            machine.next_line()
            machine.show(values[2])
        elif op == "TJ":
            machine.show(*values[0])
        elif op == "Do":
            _draw_form(values[0], context, depth, machine, fonts, states, colours, entered)

    long_numbers: list[bool] = []
    fault = _parse_content(
        owner, read, _TEXT_OPS_MAP, strict=True, long_flag=long_numbers, lookups=_TEXT_LOOKUPS
    )
    if fault:
        # A name written longer than PDFium keeps is allowed by ISO 32000-1;
        # the text is unknown because PDFium looks up another name.
        reason = "unreadable" if fault in (_LONG_NAME, _CONTENT_CUT) else "invalid-in-file"
        raise TextUnread(reason, fault)
    if long_numbers and long_numbers[0]:
        raise TextUnread(
            "unreadable",
            "the content writes a number of more than 255 bytes, of which PDFium reads 255",
        )
    colours.read_in(entered[-1] if entered else None, images)


def _draw_form(
    name: pikepdf.Name,
    context: _Context,
    depth: int,
    machine: TextMachine,
    fonts: _PageFonts,
    states: _States,
    colours: _Colours,
    entered: tuple,
) -> None:
    """Do: a form's text, where it is drawn; any other XObject has none."""
    drawn, _ = context.lookup("/XObject", name)
    colours.drawn_by(name, drawn)
    if not (isinstance(drawn, pikepdf.Stream) and _subtype_is(drawn.get("/Subtype"), b"Form")):
        return
    if drawn.objgen in entered:
        raise TextUnread("invalid-in-file", "a form draws itself")
    if depth >= _FORM_DEPTH:
        raise TextUnread("unreadable", f"a form lies deeper than {_FORM_DEPTH} levels")
    matrix = drawn.get("/Matrix")
    if matrix is None:
        values = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    elif isinstance(matrix, pikepdf.Array) and len(matrix) == 6:
        values = [_number(item) for item in matrix]
    else:
        values = [None]
    if any(value is None for value in values):
        raise TextUnread("invalid-in-file", "a form whose /Matrix is not six numbers")
    # Whether the form is a transparency group matters only where the
    # alphas are not as they start; the /Group is read in the view of the
    # alphas, never here.
    group = not machine.alphas_initial() and states.group(drawn.objgen)
    machine.begin_form(tuple(values), group)
    inner = context.drawing(drawn)
    entered = (*entered, drawn.objgen)
    _read_text(drawn, inner, depth + 1, machine, fonts, states, colours, entered)
    machine.end_form()


class _PageFonts:
    """The fonts the text of one page uses, and whether QPDF warned while the
    page's text was read.

    A font whose dictionary is an indirect object, read while QPDF gave no
    warning, is clean. The clean fonts the page uses are `kept`: those it
    reads, and those it finds in `shared`, which holds the fonts the page
    before it used. The document keeps `kept` in place of `shared` when the
    page ends, so a font is read once for as long as consecutive pages use
    it, and the fonts held are those of one page.

    A direct dictionary is read once for the page, by the resources that hold
    it, and kept in `own`; so is an indirect one that was read while QPDF
    warned. A page is unreadable where QPDF warns while its text is read
    (page_content_text), so such a font is not passed to the next page:
    every page that uses it reads it again, once, and is as unreadable as
    it was when each page read its fonts. `heard` is whether QPDF warned
    between the start of the page's read and the end of the last font read;
    a warning after that is asked for when the page ends.
    """

    __slots__ = ("shared", "kept", "own", "heard", "listen", "view")

    def __init__(
        self,
        shared: dict[tuple[int, int], Font],
        listen: Callable[[], bool],
        view: pikepdf.Pdf,
    ) -> None:
        self.shared = shared
        self.kept: dict[tuple[int, int], Font] = {}
        self.own: dict[tuple, Font] = {}
        self.heard = False
        # Whether QPDF warned since it was last asked; the warnings are
        # collected (QpdfDocument._heard).
        self.listen = listen
        # The view the page's text is read from.
        self.view = view


def _font(name: pikepdf.Name, context: _Context, fonts: _PageFonts) -> Font:
    """The font Tf names. An indirect font read clean is read once while
    consecutive pages use it; a direct one, and one read while QPDF warned,
    once for each page."""
    found, holder = context.lookup("/Font", name)
    dictionary = _dict_of(found)
    if dictionary is None:
        raise TextUnread("invalid-in-file", "Tf names a font the resources do not hold")
    return _read_font(dictionary, (holder, bytes(name)), fonts)


def _font_of_state(objgen: tuple[int, int], fonts: _PageFonts) -> Font:
    """The font a gs sets: the one Tf sets where a name stands for its object."""
    dictionary = _dict_of(fonts.view.get_object(objgen))
    if dictionary is None:
        raise TextUnread(*_GS_FONT)
    return _read_font(dictionary, None, fonts)


def _read_font(dictionary: pikepdf.Dictionary, place: tuple | None, fonts: _PageFonts) -> Font:
    """The font of a dictionary, read once; `place` tells a direct one from others."""
    indirect = dictionary.is_indirect
    # The key of an indirect dictionary is its object number and generation,
    # two ints; that of a direct one is the key of the resources that hold it
    # and its name. The two kinds do not meet.
    key = dictionary.objgen if indirect else place
    if key in fonts.kept:
        return fonts.kept[key]
    if key in fonts.shared:
        fonts.kept[key] = fonts.shared[key]
        return fonts.kept[key]
    if key in fonts.own:
        return fonts.own[key]
    # What QPDF said until now is the page's, not this font's.
    fonts.heard |= fonts.listen()
    try:
        font = font_of(_font_entries(dictionary))
    except FontNotRead as error:
        raise TextUnread("not-read", str(error)) from None
    except FontInvalid as error:
        raise TextUnread("invalid-in-file", str(error)) from None
    warned = fonts.listen()
    fonts.heard |= warned
    if indirect and not warned:
        fonts.kept[key] = font
    else:
        fonts.own[key] = font
    return font


def _name_or_none(value: object) -> bytes | None:
    return _name_bytes(value) if isinstance(value, pikepdf.Name) else None


def _numbers_of(value: object) -> tuple[float, ...] | None:
    """An array of numbers as floats; None for anything else."""
    if not isinstance(value, pikepdf.Array):
        return None
    numbers = tuple(_number(item) for item in value)
    return None if any(n is None for n in numbers) else numbers  # type: ignore[return-value]


def _font_entries(font: pikepdf.Dictionary) -> FontEntries:
    """The entries of a font dictionary the text of TextRules.V2 reads."""
    entries: dict = {"subtype": _name_or_none(font.get("/Subtype"))}
    base_font = font.get("/BaseFont")
    entries["base_font"] = entries["name"] = _name_or_none(base_font)
    if base_font is not None and entries["name"] is None:
        entries["name"] = _BASE_FONT_NAME if isinstance(base_font, pikepdf.Name) else _BASE_FONT
    invalid: str | None = None

    def wrong(entry: str) -> None:
        nonlocal invalid
        invalid = invalid or f"a font whose {entry} ISO 32000-1 does not allow"

    descriptor_owner = font
    if entries["subtype"] == b"Type0":
        descendants = font.get("/DescendantFonts")
        if not isinstance(descendants, pikepdf.Array) or len(descendants) != 1:
            wrong("/DescendantFonts")
            descendant = None
        else:
            descendant = _dict_of(descendants[0])
            if descendant is None:
                wrong("/DescendantFonts")
        if descendant is not None:
            descriptor_owner = descendant
            entries["descendant"] = _name_or_none(descendant.get("/Subtype"))
            dw = descendant.get("/DW")
            if dw is not None:
                entries["default_width"] = _number(dw)
                if entries["default_width"] is None:
                    wrong("/DW")
            runs = _cid_widths(descendant.get("/W"))
            if runs is None:
                wrong("/W")
            else:
                entries["cid_widths"] = runs
    encoding = font.get("/Encoding")
    if isinstance(encoding, pikepdf.Name):
        entries["encoding"] = _name_or_none(encoding)
    elif isinstance(encoding, pikepdf.Dictionary):
        entries["encoding_dictionary"] = True
        base = encoding.get("/BaseEncoding")
        if base is not None:
            entries["base_encoding"] = _name_or_none(base)
            if entries["base_encoding"] is None:
                wrong("/BaseEncoding")
        differences = _differences(encoding.get("/Differences"))
        if differences is None:
            wrong("/Differences")
        else:
            entries["differences"] = differences
    elif encoding is not None:
        wrong("/Encoding")
    for key, entry in (("first_char", "/FirstChar"), ("last_char", "/LastChar")):
        value = font.get(entry)
        if value is not None:
            if isinstance(value, int) and not isinstance(value, bool):
                entries[key] = value
            else:
                wrong(entry)
    widths = font.get("/Widths")
    if widths is not None:
        entries["widths"] = _numbers_of(widths)
        if entries["widths"] is None:
            wrong("/Widths")
    if entries["subtype"] == b"Type3":
        entries["font_matrix"] = _numbers_of(font.get("/FontMatrix"))
        entries["font_box"] = _numbers_of(font.get("/FontBBox"))
    descriptor = _dict_of(descriptor_owner.get("/FontDescriptor"))
    if descriptor is not None:
        flags = descriptor.get("/Flags")
        if flags is not None:
            if isinstance(flags, int) and not isinstance(flags, bool):
                entries["flags"] = flags
            else:
                wrong("/Flags")
        for key, entry in (
            ("missing_width", "/MissingWidth"),
            ("ascent", "/Ascent"),
            ("descent", "/Descent"),
        ):
            value = descriptor.get(entry)
            if value is not None:
                entries[key] = _number(value)
                if entries[key] is None:
                    wrong(entry)
        entries["descriptor_box"] = _numbers_of(descriptor.get("/FontBBox"))
        entries["embedded"] = any(
            descriptor.get(key) is not None for key in ("/FontFile", "/FontFile2", "/FontFile3")
        )
        program = descriptor.get("/FontFile")
        if isinstance(program, pikepdf.Stream):
            data = program.read_bytes()
            clear = program.get("/Length1")
            if isinstance(clear, int) and not isinstance(clear, bool) and 0 < clear <= len(data):
                data = data[:clear]
            entries["type1_program"] = data
    to_unicode = font.get("/ToUnicode")
    if isinstance(to_unicode, pikepdf.Stream):
        entries["to_unicode"] = to_unicode.read_bytes()
    return FontEntries(**entries, invalid=invalid)


def _differences(value: object) -> tuple[tuple[int, bytes], ...] | None:
    """/Differences as (code, glyph name); () where absent, None where it is
    not an array of integers and names that starts with an integer."""
    if value is None:
        return ()
    if not isinstance(value, pikepdf.Array):
        return None
    out: list[tuple[int, bytes]] = []
    code: int | None = None
    for item in value:
        if isinstance(item, int) and not isinstance(item, bool):
            code = item
        elif isinstance(item, pikepdf.Name) and code is not None:
            name = _name_bytes(item)
            if name is None:
                return None
            out.append((code, name))
            code += 1
        else:
            return None
    return tuple(out)


def _cid_widths(value: object) -> tuple[tuple[int, int, float], ...] | None:
    """/W as runs (first, last, width); () where absent, None where it is not
    written as ISO 32000-1, 9.7.4.3, has it."""
    if value is None:
        return ()
    if not isinstance(value, pikepdf.Array):
        return None
    items = list(value)
    out: list[tuple[int, int, float]] = []
    i = 0
    while i < len(items):
        first = items[i]
        if not isinstance(first, int) or isinstance(first, bool) or i + 1 >= len(items):
            return None
        following = items[i + 1]
        if isinstance(following, pikepdf.Array):
            numbers = _numbers_of(following)
            if numbers is None:
                return None
            out.extend((first + k, first + k, width) for k, width in enumerate(numbers))
            i += 2
        else:
            if i + 2 >= len(items) or not isinstance(following, int) or isinstance(following, bool):
                return None
            width = _number(items[i + 2])
            if width is None:
                return None
            out.append((first, following, width))
            i += 3
    return tuple(out)


def _normal_appearances(annot: object, compressed: frozenset[int]) -> list[pikepdf.Stream]:
    """Every stream PDFium may take as the annotation's normal appearance.

    /AP /N, or each stream of it when it is a dictionary: PDFium selects by
    /AS, else by the field's /V, else /Off (measured, issue G1), and counting
    them all spares copying that choice. /AP written as a stream is read by
    its dictionary, as PDFium reads it (measured, 2026-10-01). A compressed
    dictionary among the states is what PDFium reads as a stream (measured,
    2026-10-01) and makes the page uncountable.
    """
    if not isinstance(annot, pikepdf.Dictionary):
        return []
    ap = _dict_of(annot.get("/AP"))
    normal = ap.get("/N") if ap is not None else None
    if isinstance(normal, pikepdf.Stream):
        return [normal]
    if isinstance(normal, pikepdf.Dictionary):
        _read_otherwise(normal, compressed)
        # values(), not get() with each key: a key that is no UTF-8 comes with
        # surrogate escapes, and get() refuses it (measured, issue G1).
        states = [state for state in normal.values() if isinstance(state, pikepdf.Stream)]
        for state in normal.values():
            _read_otherwise(state, compressed)
        return states
    return []


def _subtype_name_entry(value: object) -> bytes | str | None:
    return _name_entry(value, "/Subtype")


def _annotation_entry(position: int, item: object, subtypes: dict | None = None) -> AnnotationEntry:
    """The entry at `position` of a page's /Annots, as the file writes it.

    With `subtypes`, an indirect /Subtype is read once per object in `subtypes`.
    """
    dictionary = isinstance(item, pikepdf.Dictionary)
    objgen = item.objgen if dictionary and item.is_indirect else None
    subtype = item.get("/Subtype") if dictionary else None
    if subtypes is not None and subtype is not None:
        sub_entry = _read_once(subtype, subtypes, _subtype_name_entry)
    else:
        sub_entry = _name_entry(subtype, "/Subtype")
    return AnnotationEntry(
        position,
        objgen[0] if objgen else None,
        objgen[1] if objgen else None,
        dictionary,
        sub_entry,
    )


def _selected_appearance(annot: pikepdf.Dictionary) -> pikepdf.Stream | str | None:
    """The normal appearance PDFium draws for an annotation (measured, issue G2).

    /AP /N when it is a stream. When it is a dictionary of states: the state
    /AS names, and none when /N has no stream by that name; where /AS says
    nothing, the state the annotation's /V names, else its /Parent's /V, and
    /Off when that names no state of /N. None when PDFium draws none; a str
    where QPDF cannot tell which one PDFium draws, saying why.
    """
    ap = _dict_of(_looked_up(annot, "/AP"))
    normal = ap.get("/N") if ap is not None else None
    if isinstance(normal, pikepdf.Stream):
        return normal
    if not isinstance(normal, pikepdf.Dictionary):
        return None
    # items(), not get() with a key: a key that is no UTF-8 comes with surrogate
    # escapes, and get() refuses it.
    states = {_key_bytes(key): value for key, value in normal.items()}
    if None in states:
        # PDFium reads such a key otherwise, and may select it (_name_bytes).
        return f"a key of /AP /N is {_STRAY_NAME}"
    wanted = _state_text(annot.get("/AS"), "/AS")
    if not wanted:
        wanted = _state_text(annot.get("/V"), "/V")
        if not wanted:
            parent = _dict_of(annot.get("/Parent"))
            if parent is not None:
                wanted = _state_text(parent.get("/V"), "the /V of its /Parent")
        if isinstance(wanted, bytes):
            # An empty name is no choice: PDFium falls back past it (measured,
            # issue G2), so a state named / is not selected by an empty /V.
            wanted = wanted if wanted and wanted in states else b"Off"
    if isinstance(wanted, str):
        return wanted
    chosen = states.get(wanted)
    return chosen if isinstance(chosen, pikepdf.Stream) else None


def _entry_at(view: pikepdf.Pdf, place: tuple) -> object:
    """The entry of an /Annots that annotation_quiet places."""
    if place[0] == "object":
        return view.get_object(place[1])
    kind, objgen, position = place
    holder = view.get_object(objgen)
    return (holder if kind == "array" else holder.get("/Annots"))[position]


def _quiet_annotation(item: object, page_only: bool, kept: _Kept) -> QuietAnnotation | object:
    """The values of annotation_quiet; _UNREAD where the entry is no dictionary."""
    if not isinstance(item, pikepdf.Dictionary):
        return _UNREAD
    page = _looked_up(item, "/P")
    if page is not None:
        named = isinstance(page, pikepdf.Dictionary) and page.is_indirect
        page = page.objgen if named else _ANNOT_P_DETAIL
    if page_only:
        return None, None, None, page

    def written(owner: pikepdf.Object, key: str) -> Written | None:
        value = _looked_up(owner, key)
        return None if value is None else _written(value, 0, kept)

    appearance = _selected_appearance(item)
    if isinstance(appearance, pikepdf.Stream):
        stream, objgen = appearance, appearance.objgen
        if objgen not in kept.appearances:
            kept.appearances[objgen] = SelectedAppearance(
                object_number=objgen[0],
                generation=objgen[1],
                data=None,
                bbox=written(stream, "/BBox"),
                matrix=written(stream, "/Matrix"),
                uses_pattern=None,
            )
        appearance = kept.appearances[objgen]
    return written(item, "/Contents"), written(item, "/C"), appearance, page


def _other_annotation(
    item: pikepdf.Dictionary,
    entry: AnnotationEntry,
    page: _Context,
    kept: _Kept,
    compressed: frozenset[int],
) -> OtherAnnotation:
    """One non-widget annotation's own values, as the file writes them."""
    entries: dict[bytes, Written] = {}
    for key in ("/Rect", "/F", "/Contents", "/C"):
        value = _looked_up(item, key)
        if value is not None:
            entries[key.encode("ascii")[1:]] = _written(value, 0, kept)
    values = entries
    selected = _selected_appearance(item)
    appearance: SelectedAppearance | str | None
    if isinstance(selected, pikepdf.Stream):
        appearance = _appearance(selected, page, kept, compressed)
    else:
        appearance = selected
    # Coverage needs to distinguish an unmatched explicit state from
    # missing artwork. Preserve the selected stream for annotations().
    ap = _dict_of(_looked_up(item, "/AP"))
    invalid_state = False
    if ap is not None and isinstance(_looked_up(ap, "/N"), pikepdf.Dictionary):
        state = _looked_up(item, "/AS")
        invalid_state = state is not None and (
            not isinstance(state, pikepdf.Name) or (selected is None and _name_bytes(state) != b"")
        )
    return OtherAnnotation(
        annotation=entry, entries=values, appearance=appearance, invalid_state=invalid_state
    )


def _state_text(value: object, where: str) -> bytes | str:
    """What PDFium reads as the name of a state: b"" where it reads nothing.

    The bytes of a name or a string, true or false. A str where QPDF cannot
    tell: a name without bytes (_name_bytes), and any number. PDFium names the
    state by the number as it reads it: of an integer the first 256 bytes,
    zeros in front among them, and beyond 32 bits by whether a sign is written
    (measured on PDFium 161.0.8216.0, #199). QPDF gives the value alone.
    """
    if isinstance(value, pikepdf.Name):
        data = _name_bytes(value)
        return data if data is not None else f"{where} is {_STRAY_NAME}"
    if isinstance(value, pikepdf.String):
        return bytes(value)
    if isinstance(value, bool):
        return b"true" if value else b"false"
    if isinstance(value, int | Decimal):
        return f"{where} is a number, which PDFium reads by its spelling to name a state"
    return b""


def _appearance(
    stream: pikepdf.Stream, page: _Context, kept: _Kept, compressed: frozenset[int]
) -> SelectedAppearance:
    try:
        data: bytes | None = stream.read_bytes()
    except pikepdf.PdfError:
        data = None
    objgen = stream.objgen if stream.is_indirect else None
    bbox = stream.get("/BBox")
    matrix = stream.get("/Matrix")
    return SelectedAppearance(
        object_number=None if objgen is None else int(objgen[0]),
        generation=None if objgen is None else int(objgen[1]),
        data=data,
        bbox=None if bbox is None else _written(bbox, 0, kept),
        matrix=None if matrix is None else _written(matrix, 0, kept),
        uses_pattern=_uses_pattern(lambda: stream, page.drawing(stream), compressed),
    )


def _uses_pattern(owner, context: _Context, compressed: frozenset[int]) -> bool | None:
    """Whether the content `owner()` gives, or a form it draws, sets a pattern colour.

    None where QPDF cannot read one of them, or a name an operator of one
    names has no bytes (_content_name).
    """
    try:
        return _pattern_in(owner(), context, 0, {}, compressed)
    except MemoryError:
        raise
    except Exception:
        # As in _ParsedStreams.page: PdfError for a filter pikepdf does not
        # know, TypeError for an operator inside an array or a dictionary, and
        # any exception a warning filter makes of pikepdf's warnings.
        return None


# The default colour space PDFium uses in place of a device colour space that
# cs/CS selects, where the resources give one (measured, C1); not for g, rg
# or k.
_DEFAULTS = {
    b"/DeviceGray": "/DefaultGray",
    b"/DeviceRGB": "/DefaultRGB",
    b"/DeviceCMYK": "/DefaultCMYK",
}


def _colour_space(name: pikepdf.Name, context: _Context, raw: bytes | None = None):
    """The colour space the resources give for `name`, None for none: for a
    device colour space, the default colour space given in its place."""
    raw = bytes(name) if raw is None else raw
    if raw in _DEFAULTS:
        name = pikepdf.Name(_DEFAULTS[raw])
        raw = bytes(name)
    space, _ = context.lookup("/ColorSpace", name, raw)
    return space


def _pattern_space(name: pikepdf.Name, context: _Context) -> bool:
    """Whether cs/CS with `name` selects a Pattern colour space (measured, G2).

    The name /Pattern, or a name whose /ColorSpace resource is /Pattern or an
    array that starts with /Pattern, or a device colour space whose default
    colour space is one (C1): PDFium makes up a colour for a fill in such a
    space even where no pattern is ever set (the review of the G2 draft,
    2026-10-01).
    """
    raw = bytes(name)
    if raw == b"/Pattern":
        return True
    return _pattern_family(_colour_space(name, context, raw))


def _pattern_family(space: object) -> bool:
    """Whether a colour space is a Pattern colour space, as _pattern_space has it."""
    if isinstance(space, pikepdf.Name):
        return bytes(space) == b"/Pattern"
    if not isinstance(space, pikepdf.Array) or len(space) == 0:
        return False
    family = space[0]
    if isinstance(family, pikepdf.Name):
        return bytes(family) == b"/Pattern"
    # PDFium takes the string (Pattern) for the family where a base follows
    # (measured in review, C1).
    return isinstance(family, pikepdf.String) and bytes(family) == b"Pattern" and len(space) > 1


def _pattern_in(
    owner, context: _Context, depth: int, seen: dict[tuple, bool], compressed: frozenset[int]
) -> bool:
    """Whether `owner` sets a pattern colour, or a form it draws does, down to 40 levels.

    Names are looked up as PDFium looks them up (_Context); a form is read once
    for each level and context it is drawn in, as _ParsedStreams counts it.
    """
    found = False

    def read(op: str | None, operands: list, count: int) -> bool:
        nonlocal found
        if op is None:
            return False
        if not _operands_groupable(operands):
            raise _CannotCount("an operator inside an array or dictionary operand")
        name = operands[-1] if operands else None
        if not isinstance(name, pikepdf.Name):
            return False
        name = _content_name(name)
        if op in ("scn", "SCN"):
            found = True
            return True
        if op in ("cs", "CS") and _pattern_space(name, context):
            found = True
            return True
        drawn, _ = context.lookup("/XObject", name)
        if isinstance(drawn, pikepdf.Dictionary) and _subtype_is(drawn.get("/Subtype"), b"Form"):
            # A form QPDF reads as a dictionary and PDFium as a stream (C1).
            _read_otherwise(drawn, compressed)
        if (
            isinstance(drawn, pikepdf.Stream)
            and _subtype_is(drawn.get("/Subtype"), b"Form")
            and depth < _FORM_DEPTH
        ):
            inner = context.drawing(drawn)
            key = (drawn.objgen, depth + 1, inner.key, inner.fallback_key)
            if key not in seen:
                seen[key] = _pattern_in(drawn, inner, depth + 1, seen, compressed)
            if seen[key]:
                found = True
                return True
        return False

    if fault := _parse_content(owner, read, _PATTERN_OPS_MAP, lookups=_PATTERN_LOOKUPS):
        raise _CannotCount(fault)
    return found


class _Colours:
    """The pattern colours and the colour spaces the content of a page sets,
    collected while its text is read (ContentText.colours). Where PDFium may
    read something of the content otherwise, the colours it gives need not be
    those of the text QPDF reads, however many texts both find."""

    def __init__(self, compressed: frozenset[int]) -> None:
        self._compressed = compressed
        self._pattern: bool | None = False
        # The keys alone count: a set would be read in another order by another
        # process, and the view the spaces are read in has a limit.
        self._spaces: dict[tuple[bytes, tuple, tuple], None] = {}
        self._contents: dict[tuple[int, int] | None, tuple[tuple[int, int], ...]] = {}

    def doubted(self) -> None:
        """PDFium may read the content otherwise."""
        self._pattern = self._pattern or None

    def read_in(self, form: tuple[int, int] | None, images: list[tuple[int, int]]) -> None:
        """The content of `form`, or of the page, was read, with `images`."""
        if form not in self._contents:
            self._contents[form] = tuple(images)

    def set_by(self, op: str, operands, context: _Context) -> None:
        """scn, SCN, cs or CS, as _pattern_in reads them."""
        name = operands[-1] if len(operands) else None
        if self._pattern or not isinstance(name, pikepdf.Name):
            return
        if op in ("scn", "SCN") or bytes(name) == b"/Pattern":
            self._pattern = True
        elif self._read_whole(name):
            self._spaces[bytes(name), context.key, context.fallback_key] = None

    def drawn_by(self, name: pikepdf.Name, drawn: object) -> None:
        """Do: `drawn` is what QPDF finds for `name`."""
        if not self._read_whole(name):
            return
        form = isinstance(drawn, pikepdf.Dictionary | pikepdf.Stream) and _subtype_is(
            drawn.get("/Subtype"), b"Form"
        )
        if isinstance(drawn, pikepdf.Stream):
            alike = form == _drawn_form(drawn)
        elif isinstance(drawn, pikepdf.Dictionary):
            alike = not (form and drawn.is_indirect and drawn.objgen[0] in self._compressed)
        else:
            # The engines may look for the name in different resources.
            alike = False
        if not alike:
            self.doubted()

    def _read_whole(self, name: pikepdf.Name) -> bool:
        """Whether PDFium reads all of `name` (_whole_name)."""
        try:
            _whole_name(name)
        except _CannotCount:
            self.doubted()
            return False
        return True

    def used(self) -> ColoursUsed:
        return ColoursUsed(self._pattern, tuple(self._spaces), tuple(self._contents.items()))


# Words for PDFium that each hold a byte no operator has, and no delimiter.
_NO_OPERATOR = re.compile(
    rb"(?:[\x00\t\n\x0c\r \x80\xff]*+[!-$&'*+,\-.0-;=?-Z\\^-z|~]*+"
    rb"[\x01-\x08\x0b\x0e-\x1f\x7f\x81-\xfe][^\x00\t\n\x0c\r \x80\xff()<>\[\]{}/%]*+)*+"
    rb"[\x00\t\n\x0c\r \x80\xff]*+"
)
# What makes the engines split a content differently, outside its strings and
# comments; or an inline image that _split_alike was not told of.
_ODD = rb"[\x0b\x80\xff]|(?<![^\x00\t\n\x0c\r ()<>\[\]{}%])BI(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])"
_ODDS = re.compile(_ODD)
# What lies between: a comment, a dictionary's mark, a hex string, the start of
# a string.
_BETWEEN = re.compile(rb"%[^\r\n]*+|<<|<[^>]*+|(\()|(" + _ODD + rb")")
_IN_STRING = re.compile(rb"(?:[^()\\]++|\\.)*+([()]?)", re.DOTALL)
# The header of an inline image whose size alone says how long its data is.
_IMAGE_ENTRY = (
    rb"/([A-Za-z]++)(?:%b++(true|false|[0-9]{1,9})(?=[/\x00\t\n\x0c\r ])|%b*+\[[01 ]*+\])"
    % (_BLANK, _BLANK)
)
_IMAGE_ENTRIES = re.compile(_IMAGE_ENTRY)
# Six entries at most: no key may come twice.
_IMAGE_HEADER = re.compile(rb"BI(?:%b*+%b){1,6}+%b++ID%b" % (_BLANK, _IMAGE_ENTRY, _BLANK, _BLANK))
_IMAGE_KEYS = {b"W": b"W", b"Width": b"W", b"H": b"H", b"Height": b"H"}
_IMAGE_KEYS |= {b"IM": b"IM", b"ImageMask": b"IM", b"D": b"D", b"Decode": b"D"}
_IMAGE_KEYS |= {b"BPC": b"BPC", b"BitsPerComponent": b"BPC"}
_IMAGE_KEYS |= {b"I": b"I", b"Interpolate": b"I"}


def _split_alike(data: bytes, images: Sequence[tuple[int, int]]) -> bool:
    """Whether both engines find the same tokens in a content: no byte they take
    differently lies outside its strings and comments, and both end each inline
    image where QPDF does, `images` holding where the data of each begins and
    how long it is."""
    if not images and not _ODDS.search(data):
        return True
    at = 0
    for start, length in images:
        begin = data.rfind(b"BI", at, start)
        if (
            begin < 0
            or not _tokens_alike(data, at, begin)
            or not _ends_alike(data, begin, start, start + length)
        ):
            return False
        at = start + length
    return _tokens_alike(data, at, len(data))


def _tokens_alike(data: bytes, at: int, end: int) -> bool:
    """_split_alike, for a part of a content without an inline image."""
    while found := _BETWEEN.search(data, at, end):
        if found[2]:
            return False
        at = found.end()
        depth = 1 if found[1] else 0
        while depth:
            inside = _IN_STRING.match(data, at, end)
            at = inside.end()
            if not inside[1]:
                return True
            depth += 1 if inside[1] == b"(" else -1
    return True


def _ends_alike(data: bytes, begin: int, start: int, end: int) -> bool:
    """Whether PDFium ends the inline image whose BI is at `begin` and whose
    data lies from `start` to `end` there too.

    QPDF looks for an EI that content seems to follow. PDFium takes as many
    bytes as the size of the image needs, or as its filter reads, and passes
    over all up to an EI; without a colour space it takes one bit for a pixel
    (measured). So the header may have nothing but a size and what does not
    change it, each spelled as usual, and the size has to need what QPDF found.
    """
    if not _IMAGE_HEADER.fullmatch(data, begin, start):
        return False
    entries: dict[bytes, bytes] = {}
    for key, value in _IMAGE_ENTRIES.findall(data, begin, start):
        name = _IMAGE_KEYS.get(key)
        if name is None or name in entries:
            return False
        entries[name] = value
    width, height = entries.get(b"W", b""), entries.get(b"H", b"")
    if not (width.isdigit() and height.isdigit()):
        return False
    needed = (int(width) + 7) // 8 * int(height)
    return 0 < needed <= end - start and not data[start + needed : end].strip(b"\x00\t\n\x0c\r ")


def _read_alike(
    view: pikepdf.Pdf, objgen: tuple[int, int], images: Sequence[tuple[int, int]]
) -> bool:
    """_split_alike, for the content of a page or of a form."""
    owner = view.get_object(objgen)
    streams = owner if isinstance(owner, pikepdf.Stream) else owner.get("/Contents")
    if not isinstance(streams, pikepdf.Array):
        streams = [streams]
    parts: list[bytes] = []
    begun = False
    for one in streams:
        if isinstance(one, pikepdf.Stream):
            part = one.read_bytes()
            # Where nothing comes out of a filter, PDFium reads what went in
            # (measured). That is nothing for it either where no word of it can be
            # an operator and none stands before, whose operands it could take.
            raw = b"" if part else one.read_raw_bytes()
            if raw and (begun or not _NO_OPERATOR.fullmatch(raw)):
                return False
            begun = begun or bool(part.strip(b"\x00\t\n\x0c\r "))
            parts.append(part)
    # As _page_content joins them.
    return _split_alike(b" ".join(parts), images)


def _is_pattern_space(named: _Named, name: bytes, *places: tuple) -> bool | None:
    """_pattern_space, for a name the text's content sets; None where it
    cannot be read."""
    if name in _DEFAULTS:
        name = _DEFAULTS[name].encode()
    found = named.find("/ColorSpace", name, places)
    if found is None:
        return False
    if found is not _UNREAD and found is not _SPENT:
        key, space = found
        found = named.read(("pattern", *key), lambda view: _pattern_family(space(view)))
    return found if isinstance(found, bool) else None


# The painting operators after which PDFium makes a path object, where the
# path has a segment drawn from a current point: the fill mode PDFium gives
# the path (FPDF_FILLMODE_*: 0 none, 1 even-odd, 2 nonzero) and whether it
# strokes. `n` makes none, nor does a line or curve without a current point;
# a move alone, with or without `h`, makes one or none by the caps and the
# operator (measured, C1).
_PAINTING = {
    "S": (0, True),
    "s": (0, True),
    "f": (2, False),
    "F": (2, False),
    "f*": (1, False),
    "B": (2, True),
    "B*": (1, True),
    "b": (2, True),
    "b*": (1, True),
}
# The segments that need a current point; `re` is a segment of its own.
_SEGMENTS = frozenset(("l", "c", "v", "y"))
# The operators of ISO 32000-1 (Annex A). QPDF takes a token it reads as no
# number for an operator, where PDFium may read a number: `1..5`, `--1`.
_OPERATORS = frozenset(
    (
        *"b B b* B* BDC BI BMC BT BX c cm CS cs d d0 d1 Do DP EI EMC ET EX f F f*".split(),
        *"G g gs h i ID j J K k l m M MP n q Q re RG rg ri s S SC sc SCN scn sh".split(),
        *"T* Tc Td TD Tf Tj TJ TL Tm Tr Ts Tw Tz v w W W* y ' \"".split(),
    )
)


def _outside_strings(data: bytes, byte: int) -> bool:
    """Whether byte `byte` (0 to 255) occurs outside a string in `data` (PDF
    syntax): literal strings with nested parentheses and backslash escapes,
    or hex strings between `<` and `>`. A `%` comment runs to CR or LF and
    hides nothing: a parenthesis in it opens no string and `byte` in it counts
    as outside. One pass in linear time and constant space; an unclosed
    string runs to the end."""
    n = len(data)
    i = 0
    depth = 0
    in_hex = False
    while i < n:
        b = data[i]
        if depth:
            if b == 0x5C:  # backslash escape: the next byte is inside too
                i += 2
                continue
            if b == 0x28:  # (
                depth += 1
            elif b == 0x29:  # )
                depth -= 1
            i += 1
            continue
        if in_hex:
            if b == 0x3E:  # >
                in_hex = False
            i += 1
            continue
        if b == byte:
            return True
        if b == 0x25:  # % comment to CR or LF; `byte` inside it is outside a string
            i += 1
            while i < n and data[i] not in (0x0D, 0x0A):
                if data[i] == byte:
                    return True
                i += 1
            continue
        if b == 0x28:  # (
            depth = 1
        elif b == 0x3C:  # <
            if i + 1 < n and data[i + 1] == 0x3C:
                i += 2
                continue
            in_hex = True
        i += 1
    return False


def _painted(
    owner: Callable[[], pikepdf.Stream], context: _Context, cap: int
) -> tuple[Painted, ...] | None:
    """For each path PDFium makes of the content `owner()` gives, in drawing
    order, forms where they are drawn: the colour of its fill, and of its
    stroke, as QPDF reads the operator that set it, None for a side whose
    colour QPDF does not read so; how its painting operator paints it, and
    its first point.

    QPDF reads the components that g or rg set, and G or RG for the stroke,
    as the content writes them, and black where the content sets none; k,
    cs, sc, scn and their stroke counterparts leave the side's colour unread.
    q and Q save and restore it, a Q without q is ignored; a form starts from
    the colour where it is drawn, and what it sets ends with it. None where
    QPDF cannot read the content, as for _uses_pattern; where `scn` sets a
    pattern of another kind (_known_pattern), or a Pattern colour space with
    a base is selected; where QPDF reads an
    operator ISO 32000-1 does not know, or one with operands PDFium does not
    take so, or the content or a form it draws holds a byte 0x0B outside a string
    token or an inline image, which the engines read otherwise; where a painting operator
    ends a move alone, or a name may be longer than PDFium reads; and where
    QPDF reads more than `cap` paths.
    """
    try:
        out: list[Painted] = []
        _paint(owner(), context, 0, (_BLACK, _BLACK), out, {}, cap)
    except MemoryError:
        raise
    except Exception:
        # As _uses_pattern; _CannotCount for what the engines read otherwise
        # and for too many paths.
        return None
    return tuple(out)


# The black where the content sets no colour: a grey of 0.
_BLACK = (0.0,)
# The colour a form is read from, once for all the states it is drawn in: no
# components, which no operator writes. It stands for the fill's and the
# stroke's where the form is drawn (_drawn_from).
_ENTERED: Components = ()
# The operators that set a colour of their own, with the number of numbers
# they take: whether each sets the fill.
_GREY_RGB = {"g": (1, True), "G": (1, False), "rg": (3, True), "RG": (3, False)}
# The number of numbers each operator takes; the operators that take none.
_COUNTS = {"m": 2, "l": 2, "c": 6, "v": 4, "y": 4, "re": 4, "g": 1, "G": 1, "rg": 3, "RG": 3}
_COUNTS |= {"k": 4, "K": 4}
_BARE = frozenset(("q", "Q", "n", *_PAINTING))


_CS_OPS = frozenset(("cs", "CS", "Do"))
_SC_OPS = frozenset(("sc", "SC"))
_SCN_OPS = frozenset(("scn", "SCN"))


def _numbers(operands, count: int) -> bool:
    """Whether `operands` are `count` numbers."""
    if len(operands) != count:
        return False
    for o in operands:
        if type(o) is int:
            continue
        if isinstance(o, bool) or not isinstance(o, (int, Decimal)):
            return False
    return True


def _operands_groupable(operands) -> bool:
    """Whether no operator lies in `operands`: in [1 0 R], QPDF takes the R for
    one. Without recursion, for arrays lie in one another as deep as QPDF reads."""
    if not operands:
        return True
    it = iter(operands)
    stack: list = []
    while True:
        descended = False
        for value in it:
            if not isinstance(value, pikepdf.Object):
                continue
            kind = value._type_code
            if kind == pikepdf.ObjectType.array or kind == pikepdf.ObjectType.dictionary:
                stack.append(it)
                it = (
                    iter(value)
                    if kind == pikepdf.ObjectType.array
                    else iter(value.as_dict().values())
                )
                descended = True
                break
            if kind in (_OPERATOR, pikepdf.ObjectType.stream):
                return False
        if not descended:
            if not stack:
                return True
            it = stack.pop()


def _well_formed(op: str, operands, count: int | None = None) -> bool:
    """Whether `operands` are what PDFium takes for `op`, among the operators
    _paint reads: elsewhere it can read the content otherwise than QPDF
    (measured in review, C1). True for the other operators. `count` is how
    many operands `op` has where `operands` holds only some (_ContentParser).
    Operators outside _COUNTS, _BARE, _CS_OPS, _SC_OPS and _SCN_OPS need only
    the broken-operand check (_operands_groupable)."""
    total = len(operands) if count is None else count
    arity = _COUNTS.get(op)
    if arity is not None:
        return total == arity and _numbers(operands, total)
    if op in _BARE:
        return total == 0
    if op in _CS_OPS:
        return total == 1 and isinstance(operands[0], pikepdf.Name)
    if op in _SC_OPS:
        return 1 <= total <= 4 and _numbers(operands, total)
    if op in _SCN_OPS:
        named = bool(operands) and isinstance(operands[-1], pikepdf.Name)
        numbers = operands[:-1] if named else operands
        return (
            (named or bool(numbers))
            and len(numbers) <= 4
            and (not numbers or _numbers(numbers, len(numbers)))
        )
    return _operands_groupable(operands)


def _pattern_base(name: pikepdf.Name, context: _Context) -> bool:
    """Whether the Pattern colour space `name` selects has a base, in which
    PDFium reports a pattern's colour through the base (measured in review,
    C1)."""
    space = _colour_space(name, context)
    return isinstance(space, pikepdf.Array) and len(space) > 1


def _known_pattern(name: pikepdf.Name, operands, context: _Context) -> None:
    """Refuse the pattern `name` unless PDFium reports a grey of 191 or white
    for it: a coloured tiling pattern or a shading pattern, without
    components (measured, C1). _CannotCount for any other, an uncoloured
    pattern, components, or a name that names none, where PDFium reports
    other colours."""
    pattern, _ = context.lookup("/Pattern", name)
    if len(operands) == 1 and isinstance(pattern, (pikepdf.Dictionary, pikepdf.Stream)):
        kind = pattern.get("/PatternType")
        if kind == 1 and isinstance(pattern, pikepdf.Stream) and pattern.get("/PaintType") == 1:
            return
        if kind == 2:
            return
    raise _CannotCount("a pattern whose colour PDFium reports otherwise")


# Token boundaries for `BI` as an operator outside strings (never inside `/BI`).
_VT_WS = frozenset(b"\x00\t\n\x0b\x0c\r \x80\xff")
_VT_DELIMS = frozenset(b"()<>[]{}/%")
_VT_BI_BEFORE = _VT_WS | frozenset(b"()<>[]{}%")
_VT_BI_AFTER = _VT_WS | _VT_DELIMS
_CR_OR_LF = re.compile(rb"[\r\n]")


def _vtab_outside_string(owner: pikepdf.Stream) -> bool:
    """Whether `owner` holds a raw 0x0B byte outside every string token's span.

    One lexical pass over the decoded bytes with O(1) extra memory (no list of
    spans): literal strings `(...)` (nested parentheses and escapes) and hex
    strings `<...>` cover their raw bytes, while white space, operators, names
    and `%` comments are outside them. A `BI` operator outside strings refuses:
    strings in an inline image header never relax a `0x0B`, and an unfinished
    `BI` (no ID/EI) keeps colours unknown (#195 review 3); complete inline
    images already refuse in _paint. Streams that cannot be tokenized cleanly
    answer True (nothing relaxed on unread bytes). Only runs when a raw 0x0B
    byte is present at all.
    """
    data = owner.read_bytes()
    if b"\x0b" not in data:
        return False
    n = len(data)
    i = 0
    while i < n:
        b = data[i]
        if b == 0x0B:
            return True
        if b == 0x28:  # (
            e = _literal_end(data, i, n)
            if e is None:
                return True
            i = e
            continue
        if b == 0x3C:  # < hex string, or << dictionary open
            if i + 1 < n and data[i + 1] == 0x3C:
                i += 2
                continue
            e = data.find(b">", i + 1)
            if e == -1:
                return True
            i = e + 1
            continue
        if b == 0x25:  # % comment: a 0x0B in a comment is outside strings
            m = _CR_OR_LF.search(data, i + 1)
            e = m.start() if m is not None else n
            if data.find(b"\x0b", i, e) != -1:
                return True
            i = e
            continue
        if (
            b == 0x42  # B
            and i + 1 < n
            and data[i + 1] == 0x49  # I
            and (i == 0 or data[i - 1] in _VT_BI_BEFORE)
            and (i + 2 == n or data[i + 2] in _VT_BI_AFTER)
        ):
            return True
        i += 1
    return False


def _paint(
    owner: pikepdf.Stream,
    context: _Context,
    depth: int,
    state: tuple[Components | None, Components | None],
    out: list[Painted],
    seen: dict[tuple, tuple[Painted, ...]],
    cap: int,
) -> None:
    """Add to `out` the paths of `owner`, drawn from `state`, the colours QPDF
    reads for the fill and the stroke, and those of the forms it draws down
    to 40 levels, each form read once for each level and context it is drawn
    in, from _ENTERED. _CannotCount where the engines
    may read the content otherwise, where a pattern of another kind than
    _known_pattern takes is set, and once `out` holds more than `cap` paths."""
    # Each stream (page's joined content, each form as drawn) is checked on its
    # own string token spans: 0x0B inside a string is relaxed, outside it stays (#195).
    if _vtab_outside_string(owner):
        raise _CannotCount(
            "a byte 0x0B outside a string token, which QPDF takes for white space and PDFium not"
        )
    fill, stroke = state
    saved: list[tuple[Components | None, Components | None]] = []
    # The current point's move, and the path's first point once it has a
    # segment.
    point: tuple[float, float] | None = None
    first: tuple[float, float] | None = None

    def read(op: str | None, operands: list, count: int) -> None:
        nonlocal fill, stroke, point, first
        if op is None:
            raise _CannotCount("an inline image, which the engines may end at different places")
        if op not in _OPERATORS:
            raise _CannotCount(f"{op}, which QPDF takes for an operator and PDFium may not")
        if op in ("BI", "ID", "EI"):
            raise _CannotCount("an inline image, which the engines may end at different places")
        if not _well_formed(op, operands, count):
            raise _CannotCount(f"{op} with operands PDFium may read otherwise")
        if op == "m":
            point = (float(operands[0]), float(operands[1]))
        elif op == "re":
            point = (float(operands[0]), float(operands[1]))
            first = first or point
        elif op in _SEGMENTS:
            first = first or point
        elif op in _PAINTING:
            if first is not None:
                fill_mode, strokes = _PAINTING[op]
                out.append(
                    Painted(
                        fill if fill_mode else None,
                        stroke if strokes else None,
                        fill_mode,
                        strokes,
                        first,
                    )
                )
                if len(out) > cap:
                    raise _CannotCount("QPDF reads more paths than PDFium makes")
            elif point is not None:
                raise _CannotCount("a move alone, of which PDFium may make a path")
            point = first = None
        elif op == "n":
            point = first = None
        elif op == "q":
            saved.append((fill, stroke))
        elif op == "Q":
            if saved:
                fill, stroke = saved.pop()
        elif op in _GREY_RGB:
            _, sets_fill = _GREY_RGB[op]
            colour = tuple(float(o) for o in operands)
            if sets_fill:
                fill = colour
            else:
                stroke = colour
        elif op in ("k", "cs", "sc", "scn", "K", "CS", "SC", "SCN"):
            name = operands[-1] if isinstance(operands[-1], pikepdf.Name) else None
            if name is not None:
                name = _whole_name(name)
            if op in ("cs", "CS") and _pattern_space(name, context):
                if _pattern_base(name, context):
                    raise _CannotCount("a Pattern colour space with a base")
            if op in ("scn", "SCN") and name is not None:
                _known_pattern(name, operands, context)
            if op.islower():
                fill = None
            else:
                stroke = None
        elif op == "Do":
            drawn, _ = context.lookup("/XObject", _whole_name(operands[0]))
            if isinstance(drawn, pikepdf.Stream) and _drawn_form(drawn) and depth < _FORM_DEPTH:
                inner = context.drawing(drawn)
                key = (drawn.objgen, depth + 1, inner.key, inner.fallback_key)
                if key not in seen:
                    part: list[Painted] = []
                    entry = (_ENTERED, _ENTERED)
                    _paint(drawn, inner, depth + 1, entry, part, seen, cap)
                    seen[key] = tuple(part)
                out.extend(_drawn_from(path, fill, stroke) for path in seen[key])
                if len(out) > cap:
                    raise _CannotCount("QPDF reads more paths than PDFium makes")

    if fault := _parse_content(owner, read):
        raise _CannotCount(fault)


# How many subpaths of one path (painted or discarded) the walk's temporary
# list holds before the walk refuses; `out` is held to `cap` as before.
_MAX_WALK_SUBPATHS = 20_000


def _once(factory: Callable[[], object]) -> Callable[[], _RawCtx]:
    """Memoize `factory` for one stream's walk: the first `Do` computes the
    raw resource context once, and a stream with no `Do` never computes it."""
    box: list = []

    def get() -> _RawCtx:
        if not box:
            box.append(factory())
        return box[0]

    return get


def _walk_subpaths(
    owner: Callable[[], pikepdf.Stream],
    context: _Context,
    cap: int,
    raw_objs: _RawObjects | None = None,
    rctx: _RawCtx | Callable[[], _RawCtx] | None = None,
) -> tuple[WalkedPath, ...] | None:
    """What one walk of `owner()` gives for `written_as` alone, on its own view:
    each path's painting, first point and subpath origins, or None where the
    walk refuses. Looks up no colour of a pattern and keeps nothing on `self`."""
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            out: list[WalkedPath] = []
            _paint_subpaths(owner(), context, 0, out, {}, cap, raw_objs=raw_objs, rctx=rctx)
        if caught:
            return None
    except MemoryError:
        raise
    except _WALK_REFUSAL_ERRORS:
        return None
    return tuple(out)


def _outside_strings_outside_images(raw: bytes, images: list[tuple[int, int, int]]) -> bool:
    """_outside_strings(raw, 0x0B), not looking inside inline image data spans."""
    at = 0
    for _, start, length in images:
        if _outside_strings(raw[at:start], 0x0B):
            return True
        at = start + length
    return _outside_strings(raw[at:], 0x0B)


# Resource identity from the file's raw bytes (#169 review): QPDF resolves a
# reference to a missing generation inside its dictionaries to a placeholder
# (an empty non-indirect dict for /Resources, a dropped entry for an XObject
# name) and _Context then falls back to the page's names. PDFium follows the
# reference by object number. So along each `Do` the walk checks that every
# reference from a context's /Resources through /XObject to the entry itself
# resolved to the very (number, generation) the file writes, read here from
# raw file bytes that QPDF's object model never resolved or rewrote.

_RAW_WS = frozenset(b"\x00\t\n\x0c\r ")
_RAW_DELIMS = frozenset(b"()<>[]{}/%")
_RAW_OTHER = object()


class _RawNumber:
    """A numeric token in raw syntax whose byte length is `length` (sign and
    decimal point included), kept so /Filter and /DecodeParms can refuse long
    numeric tokens (#169 round 8) instead of trusting a truncated reading."""

    __slots__ = ("length", "unsigned")

    def __init__(self, length: int, unsigned: int | None = None) -> None:
        self.length = length
        self.unsigned = unsigned


class _RawRef(tuple):
    """A `(number, generation)` reference tuple from `_rawvalue` carrying each
    numeric token's byte length (`n_len`, `g_len`). A plain tuple to every
    `isinstance(..., tuple)` or equality consumer; lengths are for round 9's
    raw `/Contents` token checks."""

    def __new__(cls, number: int, generation: int, n_len: int, g_len: int):
        item = super().__new__(cls, (number, generation))
        item.n_len = n_len
        item.g_len = g_len
        return item


# One regex for white space and comments together: skips a run of either in
# C, with no per-byte Python loop.
_RAW_SKIP_RE = re.compile(rb"(?:[\x00\t\n\x0c\r ]+|%[^\r\n]*)*")
_RAW_TOKEN_RE = re.compile(rb"[^\x00\t\n\x0c\r ()<>\[\]{}/%]+")
_RAW_NAME_RE = re.compile(rb"[^\x00\t\n\x0c\r ()<>\[\]{}/%]+")
_RAW_HASH_RE = re.compile(rb"#([0-9A-Fa-f]{2})")
_RAW_BAD_NAME_BYTE_RE = re.compile(rb"[^\x21-\x7e]")
_RAW_DIGITS_RE = re.compile(rb"\d+")


def _raw_boundary(byte: int) -> bool:
    return byte in _RAW_WS or byte in _RAW_DELIMS


def _rawskip(buf: bytes, pos: int) -> int:
    return _RAW_SKIP_RE.match(buf, pos).end()


class _StaticStateKey(bytes):
    """The unused key of an independently checked set of direct button maps."""


def _rawname(
    buf: bytes, pos: int, *, off_key: bytes | None = None, role: str | None = None
) -> tuple[bytes, int]:
    """A PDF name with its leading slash, '#XX' decoded to the byte it spells
    (so it equals bytes(pikepdf.Name) for the same name).

    Refuses a name holding any byte outside printable ASCII 0x21..0x7E once
    '#XX' escapes are decoded, whether that byte was written literally or as an
    escape (round 5 rule (1)), except at verified positions. The unused
    button key in the explicit Off check may contain escaped spaces. The exact unused key in a
    verified static state map can also have high bytes. It never selects artwork.
    Static structure role names have a separate, exact UTF-8 comparison.
    A registered Separation operand uses the same escape checks with a
    further printable ASCII restriction and an exclusive resource owner."""
    m = _RAW_NAME_RE.match(buf, pos + 1)
    body = m.group() if m is not None else b""
    end = m.end() if m is not None else pos + 1
    # Count the original spelling, including escapes of ordinary ASCII.
    if role in ("layout-map", "layout-name") and end - pos - 1 > 254:
        raise _CannotCount("excessive layout role spelling")
    if b"#" in body:
        # Only well-formed '#XX' pairs decode (PDF 1.7 7.2.2); a stray '#' stays.
        out = bytearray()
        last = 0
        for hm in _RAW_HASH_RE.finditer(body):
            start = hm.start()
            if start < last:
                continue
            out += body[last:start]
            out.append(int(hm.group(1), 16))
            last = hm.end()
        out += body[last:]
        body = bytes(out)
    if role and (not body.isascii() or b" " in body) and len(body) <= 127:
        try:
            label = body.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            # Preserve significant spaces, including consecutive ones.
            # The array reader restricts colourants further after decoding.
            if (b" " in body or role == "old-name") and (
                end - pos - 1 > 254
                or not label.strip(" ")
                or "\ufffd" in label
                or re.search(rb"#(?![0-9A-Fa-f]{2})", buf[pos + 1 : end])
            ):
                raise _CannotCount("unverified escaped text role")
            if label.isprintable():
                return b"/" + body, end
    if (
        isinstance(off_key, _StaticStateKey)
        and off_key == body
        and end - pos - 1 <= 254
        and 1 <= len(body) <= 85
        and all(c >= 32 and c != 127 for c in body)
    ):
        return b"/" + body, end
    if _RAW_BAD_NAME_BYTE_RE.search(body) is not None and not (
        off_key == body and all(32 <= c <= 126 for c in body)
    ):
        raise _CannotCount("a byte outside 0x21..0x7E in a name of the raw syntax")
    return b"/" + body, end


def _rawint_token(buf: bytes, pos: int) -> tuple[int | None, int]:
    """An unsigned decimal integer token (object numbers, generations and
    object-stream offsets are unsigned); (None, pos) where none starts here."""
    m = _RAW_DIGITS_RE.match(buf, pos)
    if m is None or m.end() - pos > 40:
        return None, pos
    return int(m.group()), m.end()


def _rawnum_end(buf: bytes, pos: int) -> int:
    """The end of one token starting at `pos`: always past `pos` (the caller
    checked `pos` is neither white space nor a delimiter)."""
    m = _RAW_TOKEN_RE.match(buf, pos)
    return m.end() if m is not None else pos + 1


def _uint_text(text: bytes) -> bool:
    return 0 < len(text) <= 40 and text.isdigit()


def _strict_uint(buf: bytes, pos: int, end: int | None = None) -> tuple[int, int]:
    """One strict unsigned integer token (object numbers, generations and
    object-stream offsets) starting at or after `pos` and before `end` (`len(buf)`
    by default): ASCII digits of 1 to 10 bytes on a token boundary, else
    `_CannotCount`. Returns `(value, position after digits)`. One reader shared
    by object-stream header pairs and raw `/Contents` checks (#169 round 9)."""
    limit = len(buf) if end is None else end
    pos = _rawskip(buf, pos)
    if pos >= limit:
        raise _CannotCount("an integer token is past its bound")
    m = _RAW_DIGITS_RE.match(buf, pos, limit)
    if m is None:
        raise _CannotCount("expected an ASCII unsigned integer token")
    e = m.end()
    if e - pos > 10:
        raise _CannotCount("a numeric token is longer than 10 bytes")
    if e < len(buf) and not _raw_boundary(buf[e]):
        raise _CannotCount("a numeric token is not on a token boundary")
    return int(m.group()), e


# Only used to compare one unused button key in the static graph.
_STATIC_STATES = frozenset((b"/N", b"/D", b"/R"))
type _OffPath = tuple[bytes | frozenset[bytes], ...]


def _rawvalue(
    buf: bytes, pos: int, depth: int, *, off_path: _OffPath = (), role: str | None = None
) -> tuple[object, int]:
    """One value from raw PDF syntax and the position after it. Values come
    back in a small alphabet: a reference as a (number, generation) tuple
    (_RawRef carrying token lengths), a name as
    bytes with its slash, a dictionary as a dict keyed by those name bytes, an
    array as a list of its element values, null as None, and scalar other
    values (strings and booleans) as _RAW_OTHER, and numbers that are not a
    reference as _RawNumber with their token byte length. Bounded in depth
    and entries."""
    if depth > 64:
        raise _CannotCount("a resource dictionary nests more than 64 deep")
    pos = _rawskip(buf, pos)
    n = len(buf)
    if pos >= n:
        raise _CannotCount("raw dictionary bytes end inside a value")
    byte = buf[pos]
    if byte == 0x2F:  # '/'
        name, end = _rawname(
            buf, pos, role=role if role in ("name", "old-name", "layout-name") else None
        )
        return name, end
    if byte == 0x3C:  # '<' or '<<'
        if buf[pos : pos + 2] == b"<<":
            out: dict[bytes, object] = {}
            p = pos + 2
            while True:
                p = _rawskip(buf, p)
                if p + 1 < n and buf[p] == 0x3E and buf[p + 1] == 0x3E:
                    return out, p + 2
                if p >= n or buf[p] != 0x2F:
                    raise _CannotCount("raw dictionary entry does not start with a name")
                key, p = _rawname(
                    buf,
                    p,
                    off_key=off_path[0]
                    if len(off_path) == 1 and isinstance(off_path[0], bytes)
                    else None,
                    role=role if role in ("map", "layout-map") else None,
                )
                if key in out:
                    raise _CannotCount("duplicate key in a raw dictionary")
                path = ()
                if len(off_path) > 1:
                    step = off_path[0]
                    if key in step if isinstance(step, frozenset) else key == step:
                        path = off_path[1:]
                child_role = None
                if role == "closed-title":
                    start = _rawskip(buf, p)
                    if key == b"/T" and buf[start : start + 2] != b"()":
                        raise _CannotCount("unverified private title")
                    if key == b"/S":
                        label = _RAW_NAME_RE.match(buf, start + 1)
                        if (
                            label is None
                            or not 1 <= len(label.group()) <= 254
                            or not re.fullmatch(
                                rb"(?:[a-zA-Z0-9_-]|#[0-9a-fA-F]{2}){1,127}", label.group()
                            )
                        ):
                            raise _CannotCount("unverified private name")
                        child_role = "old-name"
                if key == b"/S":
                    if role == "element":
                        child_role = "name"
                    elif role == "old-element":
                        child_role = "old-name"
                    elif role == "layout-element":
                        child_role = "layout-name"
                value, p = _rawvalue(buf, p, depth + 1, off_path=path, role=child_role)
                out[key] = value
                if len(out) > 4096:
                    raise _CannotCount("raw dictionary has more than 4096 entries")
        end = buf.find(b">", pos + 1)
        if end < 0:
            raise _CannotCount("unclosed hex string in raw dictionary")
        return _RAW_OTHER, end + 1
    if byte == 0x28:  # literal string '('
        level = 1
        p = pos + 1
        while p < n and level:
            c = buf[p]
            if c == 0x5C:  # '\' escapes the byte after it
                p += 2
                continue
            if c == 0x28:
                level += 1
            elif c == 0x29:
                level -= 1
            p += 1
        if level:
            raise _CannotCount("unclosed literal string in raw dictionary")
        return _RAW_OTHER, p
    if byte == 0x5B:  # array '['
        items: list[object] = []
        p = pos + 1
        while True:
            p = _rawskip(buf, p)
            if p >= n:
                raise _CannotCount("unclosed array in raw dictionary")
            b = buf[p]
            if b == 0x5D:  # ']'
                return items, p + 1
            if b in (0x29, 0x3E, 0x7B, 0x7D):  # unmatched delimiters
                raise _CannotCount("unexpected delimiter in raw array")
            # Only the second operand of the registered outer array.
            # Nested values, alternate space and tint function stay strict.
            if role == "separation" and items == [b"/Separation"] and b == 0x2F:
                value, p = _rawname(buf, p, role="name")
                if not value.isascii():
                    raise _CannotCount("invalid spot colour name")
            else:
                value, p = _rawvalue(buf, p, depth + 1)
            items.append(value)
            if len(items) > 4096:
                raise _CannotCount("raw array has more than 4096 entries")
    if byte in (0x2B, 0x2D, 0x2E) or 0x30 <= byte <= 0x39:
        end1 = _rawnum_end(buf, pos)
        text1 = buf[pos:end1]
        if _uint_text(text1):
            first = int(text1)
            q = _rawskip(buf, end1)
            if q < n and 0x30 <= buf[q] <= 0x39:
                end2 = _rawnum_end(buf, q)
                text2 = buf[q:end2]
                if _uint_text(text2):
                    r = _rawskip(buf, end2)
                    if (
                        r < n
                        and buf[r] == 0x52  # 'R'
                        and (r + 1 == n or _raw_boundary(buf[r + 1]))
                    ):
                        return _RawRef(first, int(text2), end1 - pos, end2 - q), r + 1
        return _RawNumber(
            end1 - pos, int(text1) if len(text1) <= 10 and text1.isdigit() else None
        ), end1
    p = pos
    while p < n and not _raw_boundary(buf[p]):
        p += 1
    if p == pos:
        raise _CannotCount("an unexpected delimiter in raw dictionary bytes")
    return (None if buf[pos:p] == b"null" else _RAW_OTHER), p


def _raw_object_after_header(
    buf: bytes,
    offset: int,
    num: int,
    gen: int,
    *,
    off_path: _OffPath = (),
    role: str | None = None,
) -> tuple[object, int]:
    p = _rawskip(buf, offset)
    onum, p = _rawint_token(buf, p)
    p = _rawskip(buf, p)
    ogen, p = _rawint_token(buf, p)
    p = _rawskip(buf, p)
    n = len(buf)
    if (
        onum != num
        or ogen != gen
        or buf[p : p + 3] != b"obj"
        or (p + 3 < n and not _raw_boundary(buf[p + 3]))
    ):
        raise _CannotCount("xref offset does not begin the object the reference names")
    return _rawvalue(buf, p + 3, 0, off_path=off_path, role=role)


class _RawObjects:
    """Raw unparsed dictionaries of the objects of a `written_as` walk.

    Lives for one clean walk view (shared by a session's walks on that clean
    view, else one top-level walk). Static storage supplies the table it
    already read from this view for the original bytes. Other readers get
    the table on first need. This reader also holds the file's bytes, up to
    4096 raw values and one object stream's decompressed bytes at a time. Nothing
    is kept on QpdfDocument and QPDF's resolved objects are never unparse()'d
    to learn what the file wrote.
    """

    __slots__ = (
        "view",
        "data",
        "compressed",
        "_table",
        "_dicts",
        "_objstm",
        "_objstm_prechecked",
    )

    def __init__(
        self,
        view: pikepdf.Pdf,
        data: bytes,
        compressed: frozenset[int],
        *,
        table: Mapping[tuple[int, int], pikepdf.XrefEntry] | None = None,
    ) -> None:
        self.view = view
        self.data = data
        self.compressed = compressed
        self._table = table
        self._dicts: dict[tuple[int, int], dict] = {}
        # (object stream number, decompressed bytes, /First, numbers, offsets)
        self._objstm: tuple[int, bytes, int, list[int], list[int]] | None = None
        self._objstm_prechecked = False

    def dict_at(self, objgen: tuple[int, int]) -> dict:
        value = self.value_at(objgen)
        if not isinstance(value, dict):
            raise _CannotCount(
                "a resource or page reference does not hold a dictionary in raw bytes"
            )
        return value

    def value_at(
        self, objgen: tuple[int, int], *, off_path: _OffPath = (), role: str | None = None
    ) -> object:
        """The raw parsed value of an object (dictionary, array or scalar), so
        indirect `/Contents` array bodies can be checked before QPDF resolves
        their members (#169 round 9). Cached per clean view like `dict_at`."""
        # Special state keys and structure roles must never enter or
        # consult the cache for the general raw syntax checks.
        if not off_path and role is None and objgen in self._dicts:
            return self._dicts[objgen]
        if self._table is None:
            self._table = self.view.get_xref_table()
        entry = self._table.get(objgen)
        if entry is None or objgen[0] == 0:
            raise _CannotCount(
                f"reference {objgen[0]} {objgen[1]} R names no object in the xref table"
            )
        num, gen = objgen
        if entry.type == 1 and entry.offset is not None:
            value, _ = _raw_object_after_header(
                self.data, entry.offset, num, gen, off_path=off_path, role=role
            )
        elif entry.type == 2:
            value = self._from_objstm(entry, num, off_path=off_path)
        else:
            raise _CannotCount("reference names an object the xref does not hold directly")
        if not off_path and role is None and len(self._dicts) < 4096:
            self._dicts[objgen] = value
        return value

    def packed_member(self, ref, slot, *, role=None, off_path=()):
        """Cache only a complete value in its proven object-stream slot."""
        value, end = _rawvalue(slot, 0, 0, role=role, off_path=off_path)
        if (
            isinstance(value, tuple)
            or slot[end:].strip(b"\0\t\n\f\r ")
            or ref in self._dicts
            or len(self._dicts) >= 4096
        ):
            raise _CannotCount("unverified object stream slot")
        if not off_path and role is None:
            self._dicts[ref] = value
        return value

    def _check_objstm_container(self, stm_num: int) -> pikepdf.Stream:
        """Check one object stream container directly (rounds 6-7): an
        uncompressed type-1 stream object at generation 0 whose own /Filter and
        /DecodeParms are direct-only (no references), read as written, and match
        in shape. Returns the container stream or raises `_CannotCount`."""
        if not isinstance(stm_num, int) or stm_num == 0:
            raise _CannotCount("an object stream number is not a non-zero integer")
        if self._table is None:
            self._table = self.view.get_xref_table()
        c_entry = self._table.get((stm_num, 0))
        if c_entry is None or c_entry.type != 1:
            raise _CannotCount("an object stream container is not an uncompressed type-1 object")
        stm = self.view.get_object((stm_num, 0))
        if not isinstance(stm, pikepdf.Stream) or stm.objgen != (stm_num, 0):
            raise _CannotCount("an object stream container is not a generation-0 stream object")
        _check_decode_refs(stm, self)
        # Round 9: check both numeric tokens (object number and relative
        # offset) of every header slot with the strict <=10-byte token reader
        # at container precheck, before any compressed entry is trusted.
        count = _integer(stm.get("/N"))
        first = _integer(stm.get("/First"))
        if count is None or first is None or not (0 <= count <= 1_000_000) or first < 0:
            raise _CannotCount("an object stream with an unreadable /N or /First")
        try:
            body = stm.read_bytes()
        except (pikepdf.PdfError, ValueError) as exc:
            raise _CannotCount("an object stream container whose data cannot be read") from exc
        if first > len(body):
            raise _CannotCount("an object stream whose /First is past its data")
        pos = 0
        for _slot in range(count):
            _, pos = _strict_uint(body, pos, first)
            _, pos = _strict_uint(body, pos, first)
        return stm

    def precheck_objstm_containers(self) -> None:
        """Round 7 (#169): refuse the whole `written_as` walk if ANY object
        stream named by a type-2 cross-reference entry has a container that
        fails the direct check, before any page, resource or compressed value
        is resolved. Runs once per `_RawObjects` (per clean walk view)."""
        if self._objstm_prechecked:
            return
        if self._table is None:
            self._table = self.view.get_xref_table()
        stm_nums = sorted(
            {entry.obj_stream_number for entry in self._table.values() if entry.type == 2}
        )
        for stm_num in stm_nums:
            self._check_objstm_container(stm_num)
        self._objstm_prechecked = True

    def _from_objstm(self, entry, num: int, *, off_path: _OffPath = ()) -> object:
        stm_num = entry.obj_stream_number
        index = entry.obj_stream_index
        if not isinstance(stm_num, int) or not isinstance(index, int):
            raise _CannotCount("an xref entry in an object stream lacks its stream or index")
        if self._objstm is None or self._objstm[0] != stm_num:
            # Rounds 6-7: check the object stream CONTAINER's own /Filter and
            # /DecodeParms with the same raw, direct-only, matching-shape rule
            # before trusting its decoded header or any entry from it.
            stm = self._check_objstm_container(stm_num)
            n = _integer(stm.get("/N"))
            first = _integer(stm.get("/First"))
            if n is None or first is None or not (0 <= n <= 1_000_000) or first < 0:
                raise _CannotCount("an object stream with an unreadable /N or /First")
            body = stm.read_bytes()
            if first > len(body):
                raise _CannotCount("an object stream whose /First is past its data")
            nums: list[int] = []
            rels: list[int] = []
            pos = 0
            for _i in range(n):
                onum, pos = _strict_uint(body, pos, first)
                rel, pos = _strict_uint(body, pos, first)
                nums.append(onum)
                rels.append(rel)
            self._objstm = (stm_num, body, first, nums, rels)
        _, body, first, nums, rels = self._objstm
        if not (0 <= index < len(nums)) or nums[index] != num:
            raise _CannotCount("object stream slot does not hold the object number written")
        offset = first + rels[index]
        if not (0 <= offset < len(body)):
            raise _CannotCount("an object stream entry's offset is outside its data")
        value, end = _rawvalue(body, offset, 0, off_path=off_path)
        if isinstance(value, dict):
            # As _read_otherwise: an object stream holds no stream objects.
            after = _rawskip(body, end)
            if body[after : after + 6] == b"stream":
                raise _CannotCount("an object stream slot holds a stream keyword")
        return value


class _RawCtx:
    """The raw /Resources of a _Context's `resources` and of its `fallback`."""

    __slots__ = ("raw_res", "raw_fb")

    def __init__(self, raw_res: object, raw_fb: object) -> None:
        self.raw_res = raw_res
        self.raw_fb = raw_fb


def _unwrap_dict(raw_val: object, got: object, raw_objs: _RawObjects) -> object:
    """The raw dict a written /Resources value holds, after checking that QPDF
    resolved it to the same object (for an indirect reference)."""
    if raw_val is None:
        return None
    if isinstance(raw_val, tuple):
        ref = (raw_val[0], raw_val[1])
        if (
            ref[0] == 0
            or not isinstance(got, (pikepdf.Dictionary, pikepdf.Stream))
            or not got.is_indirect
            or got.objgen != ref
        ):
            raise _CannotCount(f"QPDF resolved /Resources {ref[0]} {ref[1]} R to another object")
        return raw_objs.dict_at(ref)
    if isinstance(raw_val, dict):
        if _dict_of(got) is None:
            raise _CannotCount("QPDF does not read a written inline /Resources as a dictionary")
        return raw_val
    return _RAW_OTHER


def _raw_top(
    page: pikepdf.Dictionary, resources: object, raw_objs: _RawObjects, *, reject_null: bool = False
) -> _RawCtx:
    """Raw /Resources of `_inherited(page, "/Resources")` along the same chain."""
    node: object = page
    seen: set[tuple[int, int]] = set()
    while isinstance(node, pikepdf.Dictionary):
        if not node.is_indirect:
            raise _CannotCount("a page tree node that is not an indirect object")
        written = raw_objs.dict_at(node.objgen)
        raw_val = written.get(b"/Resources")
        got = node.get("/Resources")
        if reject_null and b"/Resources" in written and got is None:
            raise _CannotCount("a written /Resources masks inherited resources")
        if got is not None:
            raw_res = _unwrap_dict(raw_val, got, raw_objs)
            if raw_res is None:
                raise _CannotCount("a /Resources QPDF read is not in the written dictionary")
            return _RawCtx(raw_res, raw_res)
        if raw_val is not None and not (isinstance(raw_val, tuple) and raw_val[0] == 0):
            raise _CannotCount("a written /Resources QPDF read as nothing")
        if node.objgen in seen:
            break
        seen.add(node.objgen)
        raw_par = written.get(b"/Parent")
        nxt = node.get("/Parent")
        if isinstance(nxt, pikepdf.Dictionary):
            if not (
                isinstance(raw_par, tuple)
                and raw_par[0] != 0
                and nxt.is_indirect
                and nxt.objgen == raw_par
            ):
                raise _CannotCount("a /Parent link does not resolve to the generation written")
        elif nxt is not None:
            raise _CannotCount("a /Parent that is not a dictionary")
        elif isinstance(raw_par, tuple) and raw_par[0] != 0:
            raise _CannotCount("a written /Parent QPDF read as nothing")
        node = nxt
    if resources is not None:
        raise _CannotCount("inherited /Resources QPDF found is not in the written chain")
    return _RawCtx(None, None)


def _raw_drawing(
    ctx: _Context,
    rctx: _RawCtx,
    drawn: pikepdf.Stream,
    inner: _Context,
    raw_objs: _RawObjects,
) -> _RawCtx:
    """The raw context for `inner = ctx.drawing(drawn)` after checking its
    own /Resources identity (context.drawing falls back to `ctx` when `drawn`
    has none usable, which QPDF's placeholder or non-dict /Resources does)."""
    if not drawn.is_indirect:
        raise _CannotCount("a form stream that is not an indirect object")
    written = raw_objs.dict_at(drawn.objgen)
    raw_own = written.get(b"/Resources")
    got = drawn.get("/Resources")
    own = _dict_of(got)
    if own is None:
        if inner is not ctx:
            raise _CannotCount("context.drawing did not keep the context it promised")
        if isinstance(raw_own, tuple) and raw_own[0] != 0 or isinstance(raw_own, dict):
            raise _CannotCount("a written /Resources of a form QPDF read as no dictionary")
        return rctx
    raw_res = _unwrap_dict(raw_own, got, raw_objs)
    if not isinstance(raw_res, dict) or inner.fallback is not ctx.fallback:
        raise _CannotCount("a form's /Resources QPDF and the written bytes disagree on")
    return _RawCtx(raw_res, rctx.raw_fb)


def _raw_group(raw_res: object, resources: object, raw_objs: _RawObjects) -> tuple[object, object]:
    """The raw /XObject value of `raw_res` and QPDF's group object beside it,
    after checking a reference to it resolved to the generation written."""
    r_dict = raw_res if isinstance(raw_res, dict) else None
    raw_g = r_dict.get(b"/XObject") if r_dict is not None else None
    rd = _dict_of(resources)
    group_obj = rd.get("/XObject") if rd is not None else None
    if raw_g is None or (isinstance(raw_g, tuple) and raw_g[0] == 0):
        if group_obj is not None:
            raise _CannotCount("QPDF reads an /XObject group the written /Resources lack")
        return None, None
    if isinstance(raw_g, tuple):
        ref = (raw_g[0], raw_g[1])
        if (
            not isinstance(group_obj, (pikepdf.Dictionary, pikepdf.Stream))
            or not group_obj.is_indirect
            or group_obj.objgen != ref
        ):
            raise _CannotCount("an /XObject reference QPDF resolved to another object")
        if _dict_of(group_obj) is None:
            raise _CannotCount("an /XObject dictionary QPDF does not read as a dictionary")
        return raw_objs.dict_at(ref), group_obj
    if isinstance(raw_g, dict):
        if _dict_of(group_obj) is None:
            raise _CannotCount("an inline /XObject QPDF does not read as a dictionary")
        return raw_g, group_obj
    return _RAW_OTHER, group_obj


def _check_xobject_entry(
    raw_xobj: dict,
    name_bytes: bytes,
    expected_key: tuple,
    drawn: object,
    holder: tuple | None,
    raw_objs: _RawObjects,
) -> None:
    if holder != expected_key:
        raise _CannotCount("QPDF took an XObject from another resource group than written")
    raw_entry = raw_xobj.get(name_bytes)
    if raw_entry is None or (isinstance(raw_entry, tuple) and raw_entry[0] == 0):
        if drawn is not None:
            raise _CannotCount("QPDF found an XObject the written group does not hold")
        return
    if isinstance(raw_entry, tuple):
        ref = (raw_entry[0], raw_entry[1])
        if not (
            isinstance(drawn, (pikepdf.Dictionary, pikepdf.Stream))
            and drawn.is_indirect
            and drawn.objgen == ref
        ):
            raise _CannotCount("QPDF resolved an XObject name to another object than written")
        _read_otherwise(drawn, raw_objs.compressed)
        return
    if isinstance(drawn, pikepdf.Stream):
        raise _CannotCount("QPDF reads a stream XObject the file writes as a direct value")


def _check_written_lookup(
    ctx: _Context,
    rctx: _RawCtx,
    name: pikepdf.Name,
    drawn: object,
    holder: tuple | None,
    raw_objs: _RawObjects,
) -> None:
    """`_Context.lookup("/XObject", name)` (`drawn`, `holder`) against the raw
    entries at the same place in the resource lookup, refusing any step at
    which QPDF's lookup and the file's references diverge."""
    name_bytes = bytes(name)
    raw_g, group_obj = _raw_group(rctx.raw_res, ctx.resources, raw_objs)
    if isinstance(raw_g, dict):
        _check_xobject_entry(raw_g, name_bytes, ctx.key, drawn, holder, raw_objs)
        return
    if _dict_of(group_obj) is not None:
        raise _CannotCount("QPDF reads an /XObject group dictionary the file's bytes lack")
    if ctx.fallback is not None and ctx.fallback_key != ctx.key:
        raw_fb_g, fb_obj = _raw_group(rctx.raw_fb, ctx.fallback, raw_objs)
        if isinstance(raw_fb_g, dict):
            _check_xobject_entry(raw_fb_g, name_bytes, ctx.fallback_key, drawn, holder, raw_objs)
            return
        if _dict_of(fb_obj) is not None:
            raise _CannotCount("QPDF reads a fallback /XObject group the file's bytes lack")
    if drawn is not None or holder is not None:
        raise _CannotCount("QPDF found an XObject where the written resources name none")


def _check_no_indirect_raw(value: object, depth: int = 0) -> None:
    """Refuse an indirect reference (a (number, generation) tuple from _rawvalue)
    or `null` anywhere in a raw /Filter or /DecodeParms value, without touching
    QPDF's resolved objects and without following any reference."""
    if depth > 64:
        raise _CannotCount("a filter or decode parameter nests too deep")
    if value is None or isinstance(value, tuple):
        raise _CannotCount("an indirect reference or null in /Filter or /DecodeParms")
    if isinstance(value, list):
        for item in value:
            _check_no_indirect_raw(item, depth + 1)
    elif isinstance(value, dict):
        for item in value.values():
            _check_no_indirect_raw(item, depth + 1)


def _pdf_name_key_bytes(key: object) -> bytes:
    """The bytes (with leading slash) of one key pikepdf gives (a str like
    '/Predictor', or a pikepdf Name)."""
    if isinstance(key, str):
        return bytes(pikepdf.Name(key))
    if isinstance(key, pikepdf.Name):
        return bytes(key)
    raise TypeError(f"key of type {type(key).__name__}, not a PDF name")


def _check_direct_filter_value(raw_v: object, got: object) -> None:
    """QPDF's `got` agrees with a verified direct-only raw value `raw_v`.

    Allowed values (round 5 rule (2)): names, numbers, and direct arrays or
    dictionaries of those. Any reference or null was already refused by
    _check_no_indirect_raw without reading `got` through it. Catches sit only
    around the specific key conversion, never around this check."""
    if isinstance(raw_v, bytes):
        if not isinstance(got, pikepdf.Name) or bytes(got) != raw_v:
            raise _CannotCount(
                "QPDF reads a different name in /Filter or /DecodeParms than written"
            )
        return
    if (
        raw_v is _RAW_OTHER
        or isinstance(raw_v, _RawNumber)
        or (isinstance(raw_v, (int, Decimal)) and not isinstance(raw_v, bool))
    ):
        if isinstance(got, bool) or not isinstance(got, (int, Decimal)):
            raise _CannotCount("a non-number value in /Filter or /DecodeParms")
        if isinstance(raw_v, (int, Decimal)) and not isinstance(raw_v, bool) and got != raw_v:
            raise _CannotCount("QPDF reads a different number in /Filter or /DecodeParms")
        return
    if isinstance(raw_v, list):
        if not isinstance(got, pikepdf.Array) or len(got) != len(raw_v):
            raise _CannotCount("QPDF reads a different array in /Filter or /DecodeParms")
        for i, item in enumerate(raw_v):
            _check_direct_filter_value(item, got[i])
        return
    if isinstance(raw_v, dict):
        if not isinstance(got, pikepdf.Dictionary) or len(got) != len(raw_v):
            raise _CannotCount("QPDF reads a different dictionary in /Filter or /DecodeParms")
        # pikepdf dictionary keys are str like '/Predictor' (bytes(k) raises
        # TypeError). Convert only key names here; do not wrap the recursion.
        try:
            keys: dict[bytes, str] = {}
            for k in got.keys():
                kb = _pdf_name_key_bytes(k)
                if kb in keys:
                    raise ValueError("two keys with the same PDF name bytes")
                keys[kb] = k if isinstance(k, str) else str(k)
        except (TypeError, ValueError) as error:
            raise _CannotCount("a key of a decode parameter dict is not a PDF name") from error
        if len(keys) != len(raw_v):
            raise _CannotCount("QPDF reads different keys in a decode parameter dict")
        for k, item in raw_v.items():
            if k not in keys:
                raise _CannotCount("QPDF lacks a decode parameter key the file writes")
            _check_direct_filter_value(item, got.get(keys[k]))
        return
    raise _CannotCount("a value kind /Filter or /DecodeParms may not hold directly")


def _check_written_value(raw_v: object, got: object, raw_objs: object = None) -> None:
    """Verify a /Filter or /DecodeParms value under round 5 rule (2) (direct
    names, numbers and direct arrays/dicts of those only) and rule (3).

    Any indirect reference at any depth is refused without resolving it, so
    there are no generation checks here. `raw_objs` is accepted for caller
    compatibility and unused."""
    _check_no_indirect_raw(raw_v)
    _check_direct_filter_value(raw_v, got)


def _check_filter_shape(written: dict) -> None:
    """Round 7 (#169): `/Filter` and `/DecodeParms` shapes as written in the raw
    stream dictionary before QPDF's values are fetched. An absent `/DecodeParms`
    means default parameters for every filter, whether `/Filter` is a name or an
    array. Allowed shapes:
    - a name filter, with `/DecodeParms` absent or a dictionary;
    - an array filter, with `/DecodeParms` absent or an array of the same length;
    - no filter, with no `/DecodeParms`.
    Anything else raises `_CannotCount`."""
    has_f = b"/Filter" in written
    has_dp = b"/DecodeParms" in written
    if not has_f:
        if has_dp:
            raise _CannotCount("/DecodeParms without /Filter")
        return
    raw_f = written[b"/Filter"]
    if isinstance(raw_f, bytes):
        if has_dp and not isinstance(written[b"/DecodeParms"], dict):
            raise _CannotCount("/Filter name with a /DecodeParms that is no dictionary")
        return
    if isinstance(raw_f, list):
        if not has_dp:
            return
        if not isinstance(written[b"/DecodeParms"], list):
            raise _CannotCount("/Filter array with a /DecodeParms that is no array")
        if len(written[b"/DecodeParms"]) != len(raw_f):
            raise _CannotCount("/Filter and /DecodeParms arrays of different lengths")
        return
    raise _CannotCount("/Filter is neither a name nor an array")


def _check_filter_number_lengths(value: object, depth: int = 0) -> None:
    """Refuse any numeric token longer than 10 bytes (sign and point included)
    anywhere in a raw `/Filter` or `/DecodeParms` value, recursing into arrays
    and dictionaries (round 8, #169). Runs on `_RawNumber` token lengths from
    `_rawvalue`, so it never depends on #220's code."""
    if depth > 64:
        raise _CannotCount("a filter or decode parameter nests too deep")
    if isinstance(value, _RawNumber):
        if value.length > 10:
            raise _CannotCount(
                f"a number of {value.length} bytes in /Filter or /DecodeParms is longer than 10"
            )
    elif isinstance(value, list):
        for item in value:
            _check_filter_number_lengths(item, depth + 1)
    elif isinstance(value, dict):
        for item in value.values():
            _check_filter_number_lengths(item, depth + 1)


def _check_decode_refs(stream: pikepdf.Stream, raw_objs: _RawObjects) -> None:
    """Verify /Filter and /DecodeParms of a stream are present identically in
    the raw dictionary and QPDF's, have direct-only values, numeric tokens of
    at most 10 bytes, and matching shapes read as QPDF reads them. Shape, key
    presence, reference and number-length checks all run before any QPDF
    `.get` call can resolve one."""
    if not stream.is_indirect:
        raise _CannotCount("a decoded content stream that is not an indirect object")
    written = raw_objs.dict_at(stream.objgen)
    for raw_key, q_key in (
        (b"/Filter", "/Filter"),
        (b"/DecodeParms", "/DecodeParms"),
    ):
        if (raw_key in written) != (q_key in stream):
            raise _CannotCount(f"{q_key} is present in only one of the raw dictionary and QPDF's")
    _check_filter_shape(written)
    if b"/Filter" in written:
        raw_f = written[b"/Filter"]
        _check_no_indirect_raw(raw_f)
        _check_filter_number_lengths(raw_f)
        _check_direct_filter_value(raw_f, stream.get("/Filter"))
    if b"/DecodeParms" in written:
        raw_dp = written[b"/DecodeParms"]
        _check_no_indirect_raw(raw_dp)
        _check_filter_number_lengths(raw_dp)
        _check_direct_filter_value(raw_dp, stream.get("/DecodeParms"))


def _paint_subpaths(
    owner: pikepdf.Stream,
    context: _Context,
    depth: int,
    out: list[WalkedPath],
    forms: dict[tuple, tuple[WalkedPath, ...]],
    cap: int,
    *,
    raw_objs: _RawObjects | None = None,
    rctx: _RawCtx | Callable[[], _RawCtx] | None = None,
    max_subs: int = _MAX_WALK_SUBPATHS,
) -> None:
    """Add the paths of `owner` and their subpath origins to `out` for
    `written_as`: painting kind and first point of each path, and the first
    point and kind (`re`, `m` or after a close) of each subpath.

    Raises _CannotCount where the subpaths cannot be read as PDFium reads them:
    the refusals of _paint that are not only about colours, and an inline image
    the two engines do not end alike (_ends_alike). `forms` is local to one
    top-level walk and holds one form's result per context and depth. `subs`
    of one path never grows past `max_subs` even while paths are discarded."""
    raw = owner.read_bytes()
    if not raw and isinstance(owner, pikepdf.Stream):
        raw_stored = owner.read_raw_bytes()
        if raw_stored and not _NO_OPERATOR.fullmatch(raw_stored):
            raise _CannotCount("a stream that decodes to nothing while its raw bytes hold words")
    images: list[tuple[int, int, int]] = []
    point: tuple[float, float] | None = None
    first: tuple[float, float] | None = None
    subs: list[tuple[float, float, str]] = []
    open_start: tuple[float, float] | None = None
    open_seg = False
    close_start: tuple[float, float] | None = None

    def add_sub(sub: tuple[float, float, str]) -> None:
        if len(subs) >= max_subs:
            raise _CannotCount("a path holds more subpaths than the walk keeps")
        subs.append(sub)

    def read(op: str | None, operands: list, count: int) -> None:
        nonlocal point, first, subs, open_start, open_seg, close_start
        if op is None:
            # `images` got this image's entry right before `read` was called.
            begin, start, length = images[-1]
            if not _ends_alike(raw, begin, start, start + length):
                raise _CannotCount("an inline image, which the engines may end at different places")
            return
        if op not in _OPERATORS:
            raise _CannotCount(f"{op}, which QPDF takes for an operator and PDFium may not")
        if op in ("BI", "ID", "EI"):
            raise _CannotCount("an inline image, which the engines may end at different places")
        if not _well_formed(op, operands, count):
            raise _CannotCount(f"{op} with operands PDFium may read otherwise")
        if op == "m":
            point = (float(operands[0]), float(operands[1]))
            if open_start is not None and not open_seg and subs:
                subs[-1] = (point[0], point[1], "m")
            else:
                add_sub((point[0], point[1], "m"))
            open_start, open_seg = point, False
        elif op == "re":
            point = (float(operands[0]), float(operands[1]))
            first = first or point
            if open_start is not None and not open_seg and subs:
                subs.pop()
            add_sub((point[0], point[1], "re"))
            open_start = None
            close_start = point
        elif op in _SEGMENTS:
            first = first or point
            if open_start is not None:
                open_seg = True
            elif close_start is not None:
                add_sub((close_start[0], close_start[1], "h"))
                open_start, open_seg = close_start, True
        elif op == "h":
            if open_start is not None:
                if not open_seg and subs:
                    subs.pop()
                close_start, open_start = open_start, None
        elif op in _PAINTING:
            if first is not None:
                fill_mode, strokes = _PAINTING[op]
                keep = subs[:-1] if open_start is not None and not open_seg else subs
                out.append(WalkedPath(fill_mode, strokes, first, tuple(keep)))
                if len(out) > cap:
                    raise _CannotCount("QPDF reads more paths than PDFium makes")
            elif point is not None:
                raise _CannotCount("a move alone, of which PDFium may make a path")
            point = first = None
            subs, open_start, open_seg, close_start = [], None, False, None
        elif op == "n":
            point = first = None
            subs, open_start, open_seg, close_start = [], None, False, None
        elif op in ("cs", "CS", "sc", "scn", "K", "k", "SC", "SCN"):
            name = operands[-1] if isinstance(operands[-1], pikepdf.Name) else None
            if name is not None:
                _walk_operand_name(name)  # bytes only; looks up no colour space
        elif op == "Do":
            name = _walk_operand_name(operands[0])
            drawn, holder = context.lookup("/XObject", name)
            resolved_rctx = (
                (rctx() if callable(rctx) else rctx)
                if raw_objs is not None and rctx is not None
                else None
            )
            if resolved_rctx is not None and raw_objs is not None:
                _check_written_lookup(context, resolved_rctx, name, drawn, holder, raw_objs)
            if isinstance(drawn, pikepdf.Stream) and _drawn_form(drawn) and depth < _FORM_DEPTH:
                inner = context.drawing(drawn)
                inner_rctx = (
                    _once(
                        lambda parent_rctx=resolved_rctx, fctx=context, ap=drawn, ic=inner: (
                            _raw_drawing(fctx, parent_rctx, ap, ic, raw_objs)
                        )
                    )
                    if resolved_rctx is not None and raw_objs is not None
                    else None
                )
                key = (drawn.objgen, depth + 1, inner.key, inner.fallback_key)
                if key not in forms:
                    if raw_objs is not None:
                        _check_decode_refs(drawn, raw_objs)
                    part_w: list[WalkedPath] = []
                    _paint_subpaths(
                        drawn,
                        inner,
                        depth + 1,
                        part_w,
                        forms,
                        cap,
                        raw_objs=raw_objs,
                        rctx=inner_rctx,
                        max_subs=max_subs,
                    )
                    forms[key] = tuple(part_w)
                out.extend(forms[key])
                if len(out) > cap:
                    raise _CannotCount("QPDF reads more paths than PDFium makes")

    end_state: list[int] = []
    if fault := _parse_content(owner, read, inline=images, end_state=end_state):
        raise _CannotCount(fault)
    if end_state != [0]:
        raise _CannotCount("an inline image left unfinished at the end of a stream")
    if b"\x0b" in raw and _outside_strings_outside_images(raw, images):
        raise _CannotCount("a byte 0x0B outside a string, which QPDF reads otherwise")


def _strict_ref_pair(value: object) -> tuple[int, int]:
    """A raw reference `(n, g)` whose object and generation number tokens are
    each 1 to 10 bytes long, or `_CannotCount` (#169 round 9)."""
    if not isinstance(value, tuple) or len(value) != 2:
        raise _CannotCount("a /Contents reference is not a reference token pair")
    nl = getattr(value, "n_len", None)
    gl = getattr(value, "g_len", None)
    if not isinstance(nl, int) or not isinstance(gl, int):
        raise _CannotCount("a /Contents reference has no strict token lengths")
    if nl < 1 or gl < 1 or nl > 10 or gl > 10:
        raise _CannotCount("a /Contents reference numeric token is longer than 10 bytes")
    n, g = value[0], value[1]
    if not isinstance(n, int) or not isinstance(g, int) or n < 0 or g < 0:
        raise _CannotCount("a /Contents reference holds non-integer numbers")
    return n, g


def _check_contents_array_raw(raw_arr: list) -> list[tuple[int, int]]:
    """The expected `(number, generation)` of each member of a raw `/Contents`
    array, all checked by the strict reference token rule."""
    return [_strict_ref_pair(item) for item in raw_arr]


def _bind_array_streams(expected: list[tuple[int, int]], got: object) -> None:
    if not isinstance(got, pikepdf.Array) or len(got) != len(expected):
        raise _CannotCount("QPDF reads a different /Contents array than written")
    for (num, gen), item in zip(expected, got, strict=True):
        if (
            not isinstance(item, pikepdf.Stream)
            or not item.is_indirect
            or item.objgen != (num, gen)
        ):
            raise _CannotCount("a /Contents array member does not bind to its written stream")


def _check_written_contents(
    page_raw: dict, page: pikepdf.Dictionary, raw_objs: _RawObjects
) -> None:
    """Check the page's raw `/Contents` value, indirect array body and each
    member with strict numeric token lengths before QPDF's resolved entries
    are used, and bind QPDF's stream(s) to the written numbers (#169 round 9).
    Raises `_CannotCount` where any written token or binding is uncertain."""
    if b"/Contents" not in page_raw:
        return
    raw_c = page_raw[b"/Contents"]
    if isinstance(raw_c, list):
        expected = _check_contents_array_raw(raw_c)
        _bind_array_streams(expected, page.get("/Contents"))
        return
    if isinstance(raw_c, tuple):
        ref = _strict_ref_pair(raw_c)
        target_raw = raw_objs.value_at(ref)
        if isinstance(target_raw, list):
            expected = _check_contents_array_raw(target_raw)
            got = page.get("/Contents")
            if not isinstance(got, pikepdf.Array) or not got.is_indirect or got.objgen != ref:
                raise _CannotCount("an indirect /Contents array does not bind to its reference")
            _bind_array_streams(expected, got)
            return
        got = page.get("/Contents")
        if not isinstance(got, pikepdf.Stream) or not got.is_indirect or got.objgen != ref:
            raise _CannotCount("the page's /Contents does not bind to its written stream")
        return
    _check_filter_number_lengths(raw_c)
    raise _CannotCount("the page's /Contents is not a stream or array reference")


def _page_content_for_walk(
    page: pikepdf.Dictionary,
    compressed: frozenset[int],
    scratch: pikepdf.Pdf,
    raw_objs: _RawObjects | None = None,
) -> pikepdf.Stream | None:
    """The page's content as one stream for `written_as` (a lone stream itself,
    an array's parts joined with one space as _page_content joins them), or
    None where the walk refuses it: a part that is no stream to QPDF (non-
    stream or not in the array), a decode reference that does not resolve as
    written, or a part that decodes to nothing while its raw bytes hold words
    PDFium would read as operators (`_read_alike`'s rule, measured). Each part
    is decoded once here and reused in the join."""
    contents = page.get("/Contents")
    if isinstance(contents, pikepdf.Stream):
        # Real page stream (checked here, before the join/synthetic stream);
        # decoded once by _paint_subpaths, which checks raw bytes if empty.
        if raw_objs is not None:
            _check_decode_refs(contents, raw_objs)
        return contents
    if contents is not None and not isinstance(contents, pikepdf.Array):
        return None
    _read_otherwise(contents, compressed)
    parts: list[bytes] = []
    begun = False
    for one in contents if isinstance(contents, pikepdf.Array) else ():
        _read_otherwise(one, compressed)
        if not isinstance(one, pikepdf.Stream):
            return None
        if raw_objs is not None:
            _check_decode_refs(one, raw_objs)
        part = one.read_bytes()
        raw = b"" if part else one.read_raw_bytes()
        if raw and (begun or not _NO_OPERATOR.fullmatch(raw)):
            return None
        begun = begun or bool(part.strip(b"\x00\t\n\x0c\r "))
        parts.append(part)
    return pikepdf.Stream(scratch, b" ".join(parts))


def _page_subpaths_walk(
    view: pikepdf.Pdf,
    objgen: tuple[int, int],
    compressed: frozenset[int],
    cap: int,
    data: bytes = b"",
    *,
    raw_objs: _RawObjects | None = None,
) -> tuple[WalkedPath, ...] | None:
    view.get_warnings()  # drain anything left from opening the view
    try:
        if raw_objs is None:
            raw_objs = _RawObjects(view, data, compressed)
        raw_objs.precheck_objstm_containers()
        page = view.get_object(objgen)
        # Validate the written page dictionary's own names (e.g. a literal
        # 0x80 byte after /Contents) and nested inline dicts, even with no Do.
        page_raw = raw_objs.dict_at(objgen)
        _check_written_contents(page_raw, page, raw_objs)
        counter = _ParsedStreams(compressed)
        owner = _page_content_for_walk(page, compressed, counter._scratch, raw_objs)
        if owner is None:
            return None
        resources = _inherited(page, "/Resources")
        top = _Context(resources, ("page",), resources, ("page",))
        found = _walk_subpaths(
            lambda: owner,
            top,
            cap,
            raw_objs=raw_objs,
            rctx=_once(lambda: _raw_top(page, resources, raw_objs)),
        )
        warned = bool(view.get_warnings()) or bool(counter._scratch.get_warnings())
        return None if warned else found
    except MemoryError:
        raise
    except _WALK_REFUSAL_ERRORS:
        return None
    finally:
        view.get_warnings()


def _appearance_subpaths_walk(
    view: pikepdf.Pdf,
    objgen: tuple[int, int],
    position: int,
    cap: int,
    data: bytes = b"",
    compressed: frozenset[int] = frozenset(),
    *,
    raw_objs: _RawObjects | None = None,
) -> tuple[WalkedPath, ...] | None:
    view.get_warnings()
    try:
        if raw_objs is None:
            raw_objs = _RawObjects(view, data, compressed)
        raw_objs.precheck_objstm_containers()
        page = view.get_object(objgen)
        raw_objs.dict_at(objgen)
        annots = page.get("/Annots")
        if not isinstance(annots, pikepdf.Array) or not 0 <= position < len(annots):
            return None
        resources = _inherited(page, "/Resources")
        top = _Context(resources, ("page",), resources, ("page",))
        item = annots[position]
        selected = _selected_appearance(item) if isinstance(item, pikepdf.Dictionary) else None
        if not isinstance(selected, pikepdf.Stream):
            return None
        if raw_objs is not None:
            _check_decode_refs(selected, raw_objs)
        context = top.drawing(selected)

        def appearance_raw() -> _RawCtx:
            top_rctx = _raw_top(page, resources, raw_objs)
            return _raw_drawing(top, top_rctx, selected, context, raw_objs)

        found = _walk_subpaths(
            lambda: selected, context, cap, raw_objs=raw_objs, rctx=_once(appearance_raw)
        )
        warned = bool(view.get_warnings())
        return None if warned else found
    except MemoryError:
        raise
    except _WALK_REFUSAL_ERRORS:
        return None
    finally:
        view.get_warnings()


def _drawn_from(path: Painted, fill: Components | None, stroke: Components | None) -> Painted:
    """A path of a form drawn where the fill is `fill` and the stroke
    `stroke`: a colour the form keeps from where it is drawn is theirs."""
    return Painted(
        fill if path.fill == _ENTERED else path.fill,
        stroke if path.stroke == _ENTERED else path.stroke,
        path.fill_mode,
        path.stroked,
        path.first,
    )


def _whole_name(name: pikepdf.Name) -> pikepdf.Name:
    """A name an operator of a content stream takes, as _content_name, of 84
    bytes or fewer: PDFium reads no more than 254 bytes after a name's slash
    (measured in review, C1), and a name of more bytes may be written with
    that many, each byte as # and two digits. _CannotCount for a longer one."""
    name = _content_name(name)
    if len(bytes(name)) > 85:
        raise _CannotCount("a name longer than PDFium may read")
    return name


def _walk_operand_name(name: pikepdf.Name) -> pikepdf.Name:
    """_whole_name plus round 5 rule (1): every byte (after QPDF's #XX decoding)
    is in 0x21..0x7E. Used for Do operands and colour names of the walk only."""
    name = _whole_name(name)
    if _RAW_BAD_NAME_BYTE_RE.search(bytes(name)) is not None:
        raise _CannotCount("a content operand name with a byte outside 0x21..0x7E")
    return name


def _drawn_form(stream: pikepdf.Stream) -> bool:
    """Whether PDFium draws `stream` as a form: its /Subtype the name /Form,
    or the string (Form); not the string (/Form), which _subtype_is takes
    (measured in review, C1)."""
    subtype = stream.get("/Subtype")
    if isinstance(subtype, pikepdf.Name):
        return bytes(subtype) == b"/Form"
    return isinstance(subtype, pikepdf.String) and bytes(subtype) == b"Form"


def _number(value: object) -> float | None:
    """A PDF number as a finite float; None for anything else, a flag included.

    QPDF reads integers into 64 bits, so an int always fits a float; a real
    can still be too large and become infinite.
    """
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _box(value: object) -> Box | None:
    """Four numbers as written, corners not put in order; None otherwise."""
    if not isinstance(value, pikepdf.Array) or len(value) != 4:
        return None
    x0, y0, x1, y1 = (_number(item) for item in value)
    if x0 is None or y0 is None or x1 is None or y1 is None:
        return None
    return (x0, y0, x1, y1)


def _object_kind(obj: object) -> str:
    if isinstance(obj, pikepdf.Stream):
        kind = _looked_up(obj.stream_dict, "/Type")
        if kind == pikepdf.Name.ObjStm:
            return "object stream"
        if kind == pikepdf.Name.XRef:
            return "cross-reference stream"
        return "stream"
    if isinstance(obj, pikepdf.Dictionary):
        return "dictionary"
    if isinstance(obj, pikepdf.Array):
        return "array"
    return "other"


# An indirect reference as QPDF writes one in JSON.
_REFERENCE = re.compile(r"\d+ \d+ R")


def _page_contents(
    page: pikepdf.Object,
    read: dict[tuple[int, int], PageContents],
    lengths: dict[tuple[int, int], ContentStreamLength],
) -> PageContents:
    """What the page writes in /Contents; pikepdf hands out a null as None. A
    stream or an indirect array that several pages name is read once, `read`
    holding it by its object, and they share the value: pages that name one
    array of many entries would otherwise cost pages times entries. So is a
    stream's /Length, `lengths` holding it: an array that names one stream
    many times would otherwise cost its entries times the stream's
    dictionary."""
    value = page.get("/Contents")
    if value is None:
        return PageContents(form=ContentsForm.ABSENT, array_object=None, streams=(), others=0)
    if isinstance(value, (pikepdf.Stream, pikepdf.Array)) and value.is_indirect:
        objgen = (int(value.objgen[0]), int(value.objgen[1]))
        if objgen not in read:
            read[objgen] = _contents_of(value, lengths)
        return read[objgen]
    if isinstance(value, pikepdf.Array):
        return _contents_of(value, lengths)
    return PageContents(form=ContentsForm.OTHER, array_object=None, streams=(), others=1)


def _contents_of(
    value: pikepdf.Stream | pikepdf.Array, lengths: dict[tuple[int, int], ContentStreamLength]
) -> PageContents:
    def length(stream: pikepdf.Stream) -> ContentStreamLength:
        objgen = (int(stream.objgen[0]), int(stream.objgen[1]))
        if objgen not in lengths:
            lengths[objgen] = _stream_length(stream)
        return lengths[objgen]

    if isinstance(value, pikepdf.Stream):
        return PageContents(
            form=ContentsForm.STREAM, array_object=None, streams=(length(value),), others=0
        )
    streams = tuple(length(item) for item in value if isinstance(item, pikepdf.Stream))
    if value.is_indirect:
        form = ContentsForm.INDIRECT_ARRAY
        array_object = (int(value.objgen[0]), int(value.objgen[1]))
    else:
        form, array_object = ContentsForm.ARRAY, None
    others = len(value) - len(streams)
    return PageContents(form=form, array_object=array_object, streams=streams, others=others)


def _stream_length(stream: pikepdf.Stream) -> ContentStreamLength:
    """The /Length the stream's dictionary writes. pikepdf resolves a
    reference before it hands out the value; QPDF's JSON of the dictionary
    still names it."""
    length = _integer(stream.stream_dict.get("/Length"))
    if length is None:
        # QPDF reads no such stream (ContentStreamLength, measured); should it
        # ever, no length is made up.
        raise EngineFailure(FailureKind.OTHER, "QPDF read a stream whose /Length is no integer")
    written = json.loads(stream.stream_dict.to_json()).get("/Length")
    return ContentStreamLength(
        object_number=int(stream.objgen[0]),
        generation=int(stream.objgen[1]),
        length=length,
        length_indirect=isinstance(written, str) and _REFERENCE.fullmatch(written) is not None,
    )


def _encryption_entries(pdf: pikepdf.Pdf) -> EncryptionEntries:
    """The encryption dictionary as written, and QPDF's security handler."""
    info = pdf.encryption
    found = pdf.trailer.get("/Encrypt")
    dictionary = found if isinstance(found, pikepdf.Dictionary) else pikepdf.Dictionary()
    length = dictionary.get("/Length")
    metadata = dictionary.get("/EncryptMetadata")
    return EncryptionEntries(
        filter=_written_name(dictionary.get("/Filter"), "/Filter"),
        sub_filter=_written_name(dictionary.get("/SubFilter"), "/SubFilter"),
        v=_integer(dictionary.get("/V")),
        r=_integer(dictionary.get("/R")),
        length=_integer(length),
        length_invalid=length is not None and _integer(length) is None,
        p=_integer(dictionary.get("/P")),
        encrypt_metadata=metadata if isinstance(metadata, bool) else None,
        encrypt_metadata_invalid=metadata is not None and not isinstance(metadata, bool),
        key_bits=int(info.bits),
        user_password_matched=bool(pdf.user_password_matched),
        owner_password_matched=bool(pdf.owner_password_matched),
        dictionary=(int(found.objgen[0]), int(found.objgen[1]))
        if isinstance(found, pikepdf.Dictionary) and found.is_indirect
        else None,
        stream_filter=_written_name(dictionary.get("/StmF"), "/StmF"),
        string_filter=_written_name(dictionary.get("/StrF"), "/StrF"),
        file_filter=_written_name(dictionary.get("/EFF"), "/EFF"),
        crypt_filters=_crypt_filters(dictionary.get("/CF")),
    )


def _crypt_filters(defined: object) -> tuple[CryptFilterEntry, ...] | str:
    """The crypt filters of /CF, in the order of their keys; a str saying why
    where /CF is no dictionary."""
    if defined is None:
        return ()
    if not isinstance(defined, pikepdf.Dictionary):
        return "/CF is no dictionary"
    # A filter's dictionary, and a /CFM, that several keys share are read once
    # (_read_once).
    filters: dict[tuple[int, int], object] = {}
    methods: dict[tuple[int, int], object] = {}

    def method_of(value: object) -> object:
        if not isinstance(value, pikepdf.Dictionary):
            return "the crypt filter is no dictionary, so it has no /CFM"
        return _read_once(value.get("/CFM"), methods, lambda cfm: _written_name(cfm, "/CFM"))

    found = []
    for key, value in defined.items():
        name = _key_bytes(key)
        found.append(
            CryptFilterEntry(
                name=name if name is not None else f"a key of /CF is {_STRAY_NAME}",
                method=_read_once(value, filters, method_of),
            )
        )
    return tuple(found)


def _written_name(value: object, key: str) -> bytes | str | None:
    """An entry that ISO 32000-2 makes a name: its bytes; None where absent; a
    str saying why where it is no name, or a name without bytes. PDFium reads
    /StmF, /StrF and /CFM written as a string as the name, QPDF as absent
    (measured)."""
    if value is None:
        return None
    if not isinstance(value, pikepdf.Name):
        return f"{key} is no name"
    data = _name_bytes(value)
    return data if data is not None else f"{key} is {_STRAY_NAME}"


def _name_entry(value: object, key: str) -> bytes | str | None:
    """The bytes of a name; None for anything else; a str where the name has
    no bytes (_name_bytes)."""
    if not isinstance(value, pikepdf.Name):
        return None
    data = _name_bytes(value)
    return data if data is not None else f"{key} is {_STRAY_NAME}"


# The action types of ISO 32000-2, Table 201, as the bytes of their names. A
# dictionary whose /S names one, or whose /Type is /Action, is taken for an
# action wherever it is written. Names are compared as bytes: pikepdf decodes a
# name as UTF-8 to give it as a str, and raises for a name of other bytes.
_ACTION_TYPES = frozenset(
    (
        b"/GoTo",
        b"/GoToR",
        b"/GoToE",
        b"/GoToDp",
        b"/Launch",
        b"/Thread",
        b"/URI",
        b"/Sound",
        b"/Movie",
        b"/Hide",
        b"/Named",
        b"/SubmitForm",
        b"/ResetForm",
        b"/ImportData",
        b"/SetOCGState",
        b"/Rendition",
        b"/Trans",
        b"/GoTo3DView",
        b"/JavaScript",
        b"/RichMediaExecute",
    )
)
# The same, as _action_kind gives a name: without its slash.
_ACTION_KINDS = frozenset(name[1:] for name in _ACTION_TYPES)
# The page and the annotation's index of an entry on no page (ActionTrigger).
_NOWHERE: tuple[None, None] = (None, None)

# The events of each place's /AA (ISO 32000-2, Tables 197 to 200), in the order
# of their keys. A field that is a widget annotation too holds its events and
# the annotation's in one /AA; the two sets share no key.
_DOCUMENT_EVENTS = ("/DP", "/DS", "/WC", "/WP", "/WS")
_PAGE_EVENTS = ("/C", "/O")
_ANNOTATION_EVENTS = ("/Bl", "/D", "/E", "/Fo", "/PC", "/PI", "/PO", "/PV", "/U", "/X")
_FIELD_EVENTS = ("/C", "/F", "/K", "/V")

# Where a value is written: an object, and the keys and indices that lead to the
# value from it, each step paired with the path before it: () for the object
# itself, ((), "/A") for its /A, (((), "/A"), "/Next") for the /Next of that.
# Paired, a path costs one tuple per step however deep the value is written;
# two paths of the same steps are equal.
type _Path = tuple[()] | tuple[_Path, str | int]
type _At = tuple[tuple[int, int], _Path]


def _objgen(obj: pikepdf.Object) -> tuple[int, int]:
    return (int(obj.objgen[0]), int(obj.objgen[1]))


def _at(value: pikepdf.Object, holder: _At, step: str | int) -> _At:
    """Where `value`, found at `step` of what is written at `holder`, is written."""
    if value.is_indirect:
        return (_objgen(value), ())
    return (holder[0], (holder[1], step))


def _dictionaries_of(array: pikepdf.Array, array_at: _At) -> list[tuple[pikepdf.Object, _At]]:
    """The dictionaries in the array, a stream read as its dictionary
    (_dict_of), in order, each with where it is written."""
    return [
        (item, _at(item, array_at, index))
        for index, item in enumerate(array)
        if _dict_of(item) is not None
    ]


def _looks_like_action(
    dictionary: pikepdf.Dictionary,
    kinds: dict[tuple[int, int], object],
    types: dict[tuple[int, int], object],
) -> bool:
    if _read_once(_looked_up(dictionary, "/S"), kinds, _action_kind) in _ACTION_KINDS:
        return True
    return _read_once(_looked_up(dictionary, "/Type"), types, _names_action) is True


def _name_as_written(value: object) -> bytes | None:
    return bytes(value) if isinstance(value, pikepdf.Name) else None


def _names_action(value: object) -> bool:
    return isinstance(value, pikepdf.Name) and bytes(value) == b"/Action"


def _read_once(
    value: object, read: dict[tuple[int, int], object], reader: Callable[[object], object]
) -> object:
    """`reader(value)`; for a value written as an object of its own, read once,
    `read` holding what it gave by the object. A value many dictionaries
    share, a long name, would otherwise be read, and copied, for each."""
    if isinstance(value, pikepdf.Object) and value.is_indirect:
        objgen = (int(value.objgen[0]), int(value.objgen[1]))
        if objgen not in read:
            read[objgen] = reader(value)
        return read[objgen]
    return reader(value)


_FIELDS_NO_ARRAY = "the /Fields of the action is not an array"
_FIELDS_ENTRY = "the /Fields of the action holds an entry that is no string and no reference"
_FLAGS_NO_INTEGER = "the /Flags of the action is not an integer"

_SCRIPT_ABSENT = "the action has no /JS"
_SCRIPT_KIND = "the /JS of the action is neither a string nor a stream"
_SCRIPT_WARNED = "QPDF warns while the script is read"
_STREAM_UNREAD = "the bytes of the stream cannot be read"
_STREAM_ELSEWHERE = "the data of the stream is in another file"
_STREAM_FILTER = "the stream has a filter other than one /FlateDecode without a predictor"
_STREAM_DAMAGED = "the Flate data of the stream is damaged or ends early"
_BEYOND_BOUND = "the data is longer than what the bound leaves for it"

# Bytes, or None with a reason and a detail.
type _Bounded = tuple[bytes | None, str | None, str | None]


def _action_fields(value: object) -> tuple[bytes | tuple[int, int], ...] | str | None:
    """An action's /Fields: the bytes of each string written in it, the object
    of each reference, whatever it is; a detail where it holds anything else."""
    if value is None:
        return None
    if not isinstance(value, pikepdf.Array):
        return _FIELDS_NO_ARRAY
    with pikepdf.explicit_conversion():
        # Numbers too as objects, which know their reference.
        items = list(value)
    entries: list[bytes | tuple[int, int]] = []
    for entry in items:
        if entry is not None and entry.is_indirect:
            entries.append(_objgen(entry))
        elif isinstance(entry, pikepdf.String):
            entries.append(bytes(entry))
        else:
            return _FIELDS_ENTRY
    return tuple(entries)


def _action_flags(value: object) -> int | str | None:
    if value is None:
        return None
    number = _integer(value)
    return _FLAGS_NO_INTEGER if number is None else number


def _script(value: object, bound: int, filters: _Filters) -> _Bounded:
    """The bytes of an action's /JS, no more than `bound`."""
    if isinstance(value, pikepdf.Stream):
        return _stream_under_bound(value, bound, filters)
    if isinstance(value, pikepdf.String):
        data = bytes(value)
        return (data, None, None) if len(data) <= bound else (None, "not-read", _BEYOND_BOUND)
    return None, "invalid-in-file", _SCRIPT_ABSENT if value is None else _SCRIPT_KIND


_AP_NO_DICT = "the /AP of the annotation is not a dictionary"
_AP_KIND = "the entry of /AP is not a stream or a dictionary of states"
_AP_STATE = "the state entry of /AP is not a stream"
_AP_WARNED = "QPDF warns while an appearance stream is read"
_AP_SPENT = "the appearance streams were not read: the quiet views for this call are spent"
_AP_SPANS_UNBOUND = (
    "the written bytes of /Annots could not be bound unambiguously to the "
    "annotation list, so entry plans were not made in array order"
)


class _ViewsSpent(BaseException):
    """Control flow only: a step of one appearance_streams call found the views spent.

    A BaseException so _translated and step wrappers do not turn it into an engine
    error. Caught only in QpdfDocument.appearance_streams, which makes the whole call
    Unknown (`unreadable`, _AP_SPENT) instead of rows inferred from _SPENT.
    """


@dataclass(frozen=True, slots=True)
class _ApAbsent:
    """The entry is not there: not written, literal null, or a dangling reference
    that QPDF read as null without warning."""


@dataclass(frozen=True, slots=True)
class _ApFailed:
    """A reading that failed, or a value that is no appearance stream (reason, detail)."""

    reason: str
    detail: str


@dataclass(frozen=True, slots=True)
class _ApValue:
    """A value read without warning: `tag` says what `data` holds."""

    tag: str
    data: object = None


type _ApResult = _ApAbsent | _ApFailed | _ApValue

_AP_ABSENT = _ApAbsent()
_AP_FAIL_UNREAD = _ApFailed("unreadable", _AP_WARNED)
_AP_FAIL_KIND = _ApFailed("invalid-in-file", _AP_KIND)
_AP_FAIL_STATE = _ApFailed("invalid-in-file", _AP_STATE)
_AP_FAIL_NODICT = _ApFailed("invalid-in-file", _AP_NO_DICT)


class _ApStates(NamedTuple):
    """Kind-independent plan of one states dictionary, shared by kinds and placements.

    `entries` holds (state bytes or None, _ApFailed or _ApValue("stream", objgen))
    for each non-absent state entry (`_ApAbsent` entries are not in it). `fail`
    non-None means the states dictionary itself failed and gives one item.
    """

    entries: tuple
    fail: _ApFailed | None = None


class _Seg(NamedTuple):
    """One segment of an annotation's plan, not yet expanded to rows."""

    kind: str | None
    mode: str  # "fixed" (one _ApFailed row), "stream" (one stream), "states"
    payload: object


def _seg_count(seg: _Seg) -> int:
    if seg.mode == "states":
        plan = seg.payload
        assert isinstance(plan, _ApStates)
        return 1 if plan.fail is not None else len(plan.entries)
    return 1


def _ap_read(
    quiet: _QuietView, key: object, fn: Callable, *, warned_apart: bool = False
) -> _ApResult:
    """The one boundary between _QuietView steps and the tri-state appearance path.

    Every step function returns a plain `(tag, payload)` tuple for a value or
    `("absent", None)` for an absent entry. `_UNREAD` from quiet.read becomes
    `_ApFailed("unreadable", _AP_WARNED)` (never absent); `_SPENT` raises
    `_ViewsSpent` (never rows or kinds inferred from spent views). No other
    function of the appearance path inspects `_UNREAD` or `_SPENT`.
    """
    res = quiet.read(key, fn, warned_apart=warned_apart)
    if res is _SPENT:
        raise _ViewsSpent
    if res is _UNREAD:
        return _AP_FAIL_UNREAD
    tag, payload = res
    if tag == "absent":
        return _AP_ABSENT
    return _ApValue(tag, payload)


def _view_filters(quiet: _QuietView) -> _Filters:
    """The filter cache of the open view: discarded with that view."""
    filters = quiet.converted.filters
    if filters is None:
        filters = quiet.converted.filters = _Filters()
    return filters


def _ap_path(view: pikepdf.Pdf, holder: _Holder) -> object:
    """The value at holder's path without a stream's dict conversion, None where
    an intermediate holds no path to it. Warnings go to the view's queue."""
    base, keys = holder
    node: object = view.get_object(base)
    for key in keys:
        if isinstance(key, int):
            if not isinstance(node, pikepdf.Array) or not 0 <= key < len(node):
                return None
            node = node[key]
        elif isinstance(node, (pikepdf.Dictionary, pikepdf.Stream)):
            node = node.get(key)
        else:
            return None
        if node is None:
            return None
    return node


def _ap_parent_path(view: pikepdf.Pdf, holder: _Holder) -> tuple[object, object] | None:
    """(parent node, last key) of holder's non-empty path, None if parent path missing."""
    base, keys = holder
    if not keys:
        return None
    node: object = view.get_object(base)
    for key in keys[:-1]:
        if isinstance(key, int):
            if not isinstance(node, pikepdf.Array) or not 0 <= key < len(node):
                return None
            node = node[key]
        elif isinstance(node, (pikepdf.Dictionary, pikepdf.Stream)):
            node = node.get(key)
        else:
            return None
        if node is None:
            return None
    return node, keys[-1]


_R_WS = frozenset(b"\x00\t\n\x0c\r ")
_R_NAME_STOP = frozenset(b"\x00\t\n\x0c\r ()<>[]{}/%")


def _r_ws(data: bytes, i: int, end: int) -> int:
    while i < end:
        b = data[i]
        if b in _R_WS:
            i += 1
        elif b == 0x25:  # %
            i += 1
            while i < end and data[i] not in (0x0D, 0x0A):
                i += 1
        else:
            break
    return i


def _r_lit_end(data: bytes, i: int, end: int) -> int | None:
    depth = 1
    i += 1
    while i < end and depth:
        b = data[i]
        if b == 0x5C:
            i += 2
            continue
        if b == 0x28:
            depth += 1
        elif b == 0x29:
            depth -= 1
        i += 1
    return i if depth == 0 and i <= end else None


def _r_value_end(data: bytes, i: int, end: int, depth: int = 0) -> int | None:
    """Byte end of one raw PDF value in `[i, end)` (indirect `N G R` as one value)."""
    i = _r_ws(data, i, end)
    if i >= end or depth > 128:
        return None
    b = data[i]
    if b == 0x2F:  # name
        j = i + 1
        while j < end and data[j] not in _R_NAME_STOP:
            j += 1
        return j
    if b == 0x28:  # literal string
        return _r_lit_end(data, i, end)
    if b == 0x3C:
        if i + 1 < end and data[i + 1] == 0x3C:  # <<
            pos = i + 2
            while True:
                pos = _r_ws(data, pos, end)
                if pos >= end:
                    return None
                if data[pos : pos + 2] == b">>":
                    return pos + 2
                if data[pos] != 0x2F:
                    return None
                ke = pos + 1
                while ke < end and data[ke] not in _R_NAME_STOP:
                    ke += 1
                ve = _r_value_end(data, ke, end, depth + 1)
                if ve is None:
                    return None
                pos = ve
        e = data.find(b">", i + 1, end)
        return None if e == -1 else e + 1
    if b == 0x5B:  # array
        pos = i + 1
        while True:
            pos = _r_ws(data, pos, end)
            if pos >= end:
                return None
            if data[pos] == 0x5D:
                return pos + 1
            ve = _r_value_end(data, pos, end, depth + 1)
            if ve is None:
                return None
            pos = ve
    if b in (0x29, 0x3E, 0x5D):
        return None
    j = i
    while j < end and data[j] not in _R_NAME_STOP:
        j += 1
    if j == i:
        return None
    if data[i:j].isdigit():
        p2 = _r_ws(data, j, end)
        j2 = p2
        while j2 < end and data[j2] not in _R_NAME_STOP:
            j2 += 1
        if data[p2:j2] and data[p2:j2].isdigit():
            p3 = _r_ws(data, j2, end)
            if p3 < end and data[p3] == 0x52 and (p3 + 1 == end or data[p3 + 1] in _R_NAME_STOP):
                return p3 + 1
    return j


def _raw_obj_body_start(data: bytes, offset: int, objgen: tuple[int, int]) -> int | None:
    """Start of object `objgen`'s body only where `n g obj` stands at exact byte
    `offset` (the header-adjusted xref offset), with PDF white space and `%`
    comments as separators, else None. Never searches ahead of `offset`."""
    end = len(data)
    if offset < 0 or offset >= end:
        return None
    p = offset
    while p < end and 0x30 <= data[p] <= 0x39:
        p += 1
    if p == offset or int(data[offset:p]) != objgen[0]:
        return None
    q = _r_ws(data, p, end)
    if q == p or q >= end:
        return None
    g0 = q
    while q < end and 0x30 <= data[q] <= 0x39:
        q += 1
    if q == g0 or int(data[g0:q]) != objgen[1]:
        return None
    q2 = _r_ws(data, q, end)
    if q2 == q or data[q2 : q2 + 3] != b"obj":
        return None
    after = q2 + 3
    if after < end and data[after] not in _R_NAME_STOP:
        return None
    return _r_ws(data, after, end)


_AUTO_HEADER = object()


def _pdf_header_offset(data: bytes, qpdf_open_warnings: Sequence[str] = ()) -> int | None:
    """Origin QPDF used for xref offsets, or None where raw spans must refuse.

    QPDF's header start must be at most byte 1023 and QPDF must not have warned
    `"can't find PDF header"` when opening. The start bound `<= 1023` is applied
    to the match's start separately from the version spelling, so versions such
    as `%PDF-001.7` that QPDF accepts at 1023 are accepted here too."""
    if any("can't find PDF header" in w for w in qpdf_open_warnings):
        return None
    heading = _HEADER.search(data)
    if heading is None or heading.start() > 1023:
        return None
    return heading.start()


def _take_view_warnings(view: pikepdf.Pdf, out: list[str]) -> list[str]:
    """Drain `view`'s warning queue into `out` (in place) and return what was drained."""
    got = [str(m) for m in view.get_warnings()]
    if got:
        out.extend(got)
    return got


_HEX_DIGITS = frozenset(b"0123456789abcdefABCDEF")


def _raw_key_name(data: bytes, ks: int, ke: int) -> bytes | None:
    """Decoded bytes of raw PDF name token `data[ks:ke]` (leading `/` kept), with a
    stray `#` read as the NUL QPDF reads it as (never a `/Annots` byte)."""
    out = bytearray()
    i = ks
    while i < ke:
        b = data[i]
        if b == 0x23:  # #
            if i + 2 < ke and data[i + 1] in _HEX_DIGITS and data[i + 2] in _HEX_DIGITS:
                out.append(int(data[i + 1 : i + 3], 16))
                i += 3
            else:
                # QPDF reads a stray `#` (no two hex digits) as NUL, which cannot
                # make the decoded name `/Annots`; keep scanning other keys.
                out.append(0)
                i += 1
        else:
            out.append(b)
            i += 1
    return bytes(out)


def _raw_ref_token(data: bytes, vs: int, ve: int) -> tuple[int, int] | None:
    """(number, generation) where `data[vs:ve]` is exactly `<int> <ws> <int> <ws> R`, else None."""
    n1s = p = vs
    while p < ve and 0x30 <= data[p] <= 0x39:
        p += 1
    if p == n1s:
        return None
    n1e = p
    p = _r_ws(data, p, ve)
    if p == n1e:
        return None
    n2s = p
    while p < ve and 0x30 <= data[p] <= 0x39:
        p += 1
    if p == n2s:
        return None
    n2e = p
    q = _r_ws(data, p, ve)
    if q == n2e or q + 1 != ve or data[q] != 0x52:
        return None
    return int(data[n1s:n1e]), int(data[n2s:n2e])


def _objstm_header_ints(buf: bytes, first: int) -> list[int] | None:
    """Unsigned decimal integers of an object stream's header `buf[:first]`, or None."""
    nums: list[int] = []
    ws = b"\x00\t\n\x0c\r "
    p = 0
    while True:
        while p < first and buf[p] in ws:
            p += 1
        if p >= first:
            return nums
        st = p
        while p < first and 0x30 <= buf[p] <= 0x39:
            p += 1
        if p == st or (p < first and buf[p] not in ws):
            return None
        nums.append(int(buf[st:p]))


def _objstm_table(
    view: pikepdf.Pdf,
    xref: dict,
    objstm_num: int,
    cache: dict,
    warnings_out: list[str],
) -> tuple | None:
    """(buf, first, nums, offsets) of object stream `objstm_num`, decoded from its
    decrypted raw stream bytes locally (Flate only, Predictor 1 or none), or None
    where anything warned or needs another filter/predictor. Cached for this scan.

    Every warning drained from `view` is appended to `warnings_out`, never
    discarded, so a caller holding `view` can tell QPDF warned while it ran."""
    if objstm_num in cache:
        return cache[objstm_num]
    result = None
    og = (objstm_num, 0)
    ent = xref.get(og)
    try:
        _take_view_warnings(view, warnings_out)
        if ent is not None and ent.type == 1:
            objstm = view.get_object(og)
            if isinstance(objstm, pikepdf.Stream):
                flt = objstm.get("/Filter")
                if flt is None:
                    flate, ok_flt = False, True
                elif isinstance(flt, pikepdf.Name) and bytes(flt) == b"/FlateDecode":
                    flate, ok_flt = True, True
                elif (
                    isinstance(flt, pikepdf.Array)
                    and len(flt) == 1
                    and isinstance(flt[0], pikepdf.Name)
                    and bytes(flt[0]) == b"/FlateDecode"
                ):
                    flate, ok_flt = True, True
                else:
                    flate, ok_flt = False, False
                dp = objstm.get("/DecodeParms")
                if isinstance(dp, pikepdf.Array) and len(dp) == 1:
                    dp = dp[0]
                ok_dp = dp is None or (
                    isinstance(dp, pikepdf.Dictionary) and _integer(dp.get("/Predictor", 1)) == 1
                )
                n = _integer(objstm.get("/N"))
                first = _integer(objstm.get("/First"))
                raw = None
                _take_view_warnings(view, warnings_out)
                before_raw = len(warnings_out)
                if ok_flt and ok_dp and n is not None and first is not None and 0 <= n <= first:
                    raw = objstm.read_raw_bytes()
                during_raw = len(warnings_out) != before_raw
                clean = not during_raw and not _take_view_warnings(view, warnings_out)
                if raw is not None and clean:
                    ok_stream = True
                    if flate:
                        dec = zlib.decompressobj()
                        try:
                            buf = dec.decompress(raw) + dec.flush()
                        except zlib.error:
                            buf = b""
                            ok_stream = False
                        ok_stream = ok_stream and dec.eof
                    else:
                        buf = raw
                    if ok_stream and first <= len(buf):
                        toks = _objstm_header_ints(buf, first)
                        if toks is not None and len(toks) == 2 * n:
                            nums = tuple(toks[0::2])
                            offsets = tuple(toks[1::2])
                            body_len = len(buf) - first
                            if all(offsets[k] <= offsets[k + 1] for k in range(n - 1)) and (
                                n == 0 or (0 <= offsets[0] and offsets[-1] <= body_len)
                            ):
                                result = (buf, first, nums, offsets)
    except (pikepdf.PdfError, zlib.error):
        result = None
    finally:
        _take_view_warnings(view, warnings_out)
    cache[objstm_num] = result
    return result


def _raw_value_span(
    view: pikepdf.Pdf,
    data: bytes,
    xref: dict,
    og: tuple[int, int],
    header: int | None,
    cache: dict,
    warnings_out: list[str],
) -> tuple[bytes, int, int] | None:
    """(buffer, start, end) of object `og`'s raw written value bytes, whether the
    object is uncompressed in `data` or a contained object of an object stream,
    or None where its raw bytes cannot be read cleanly. Uncompressed objects are
    located only at `header + ent.offset` (QPDF's xref offset relative to
    `%PDF-` plus the header's byte position) with an exact `n g obj` header."""
    ent = xref.get(og)
    if ent is None:
        return None
    if ent.type == 1:
        if ent.offset is None or not isinstance(header, int):
            return None
        body = _raw_obj_body_start(data, header + int(ent.offset), og)
        if body is None:
            return None
        end = _r_value_end(data, body, len(data))
        if end is None or end <= body:
            return None
        return data, body, end
    if ent.type == 2:
        t = _objstm_table(view, xref, int(ent.obj_stream_number), cache, warnings_out)
        if t is None:
            return None
        buf, first, nums, offsets = t
        idx = int(ent.obj_stream_index) if ent.obj_stream_index is not None else -1
        if idx < 0 or idx >= len(nums) or nums[idx] != og[0]:
            return None
        lo = first + offsets[idx]
        hi = first + (offsets[idx + 1] if idx + 1 < len(offsets) else len(buf) - first)
        if lo >= hi or hi > len(buf):
            return None
        st = _r_ws(buf, lo, hi)
        end = _r_value_end(buf, st, hi)
        if end is None or end <= st or _r_ws(buf, end, hi) != hi:
            return None
        return buf, st, end
    return None


def _raw_annots_element_spans(
    pdf: pikepdf.Pdf,
    data: bytes,
    annots: pikepdf.Array,
    page_objgen: tuple[int, int],
    warnings_out: list[str] | None = None,
    header: object = _AUTO_HEADER,
) -> tuple[bytes, list[tuple[int, int]]] | None:
    """(buffer, element spans) of each top-level `/Annots` element in raw written
    bytes, or None when raw `/Annots` cannot be bound to `annots` unambiguously.

    Pure local bytes work on objects xref says belong to `page_objgen` (and to
    `annots.objgen` when `/Annots` is indirect and its raw reference in the page
    is that same objgen); never resolves `/Annots` entries. Uncompressed objects
    are read at the header-adjusted offset `header + ent.offset` with exact
    `<num> <gen> obj` at that spot (comments/white space separators). The page
    must have exactly one raw `/Annots` key; a `#xx` spelling is decoded. Any
    warnings drained from `pdf` are appended to `warnings_out` if given.
    """
    out_warnings = warnings_out if warnings_out is not None else []
    try:
        try:
            xref = pdf.get_xref_table()
        except pikepdf.PdfError:
            return None
        header_pos = _pdf_header_offset(data) if header is _AUTO_HEADER else header
        cache: dict = {}
        page_raw = _raw_value_span(pdf, data, xref, page_objgen, header_pos, cache, out_warnings)
        if page_raw is None:
            return None
        src_page, ps, pe = page_raw
        if pe - ps < 4 or src_page[ps : ps + 2] != b"<<" or src_page[pe - 2 : pe] != b">>":
            return None
        pend = pe - 2
        pos = ps + 2
        hits: list[tuple[int, int]] = []
        while True:
            pos = _r_ws(src_page, pos, pend)
            if pos >= pend:
                break
            if src_page[pos] != 0x2F:
                return None
            ks = pos
            ke = pos + 1
            while ke < pend and src_page[ke] not in _R_NAME_STOP:
                ke += 1
            name = _raw_key_name(src_page, ks, ke)
            if name is None:
                return None
            vs = _r_ws(src_page, ke, pend)
            ve = _r_value_end(src_page, vs, pend)
            if ve is None or ve <= vs:
                return None
            if name == b"/Annots":
                hits.append((vs, ve))
            pos = ve
        if len(hits) != 1:
            return None
        vs, ve = hits[0]
        if annots.is_indirect:
            aog = (int(annots.objgen[0]), int(annots.objgen[1]))
            if _raw_ref_token(src_page, vs, ve) != aog:
                return None
            arr_raw = _raw_value_span(pdf, data, xref, aog, header_pos, cache, out_warnings)
            if arr_raw is None:
                return None
            buf, s, e = arr_raw
        else:
            buf, s, e = src_page, vs, ve
        if e - s < 2 or buf[s] != 0x5B or buf[e - 1] != 0x5D:
            return None
        elements: list[tuple[int, int]] = []
        pos = _r_ws(buf, s + 1, e - 1)
        inner_end = e - 1
        while pos < inner_end:
            ve = _r_value_end(buf, pos, inner_end)
            if ve is None or ve <= pos:
                return None
            elements.append((pos, ve))
            pos = _r_ws(buf, ve, inner_end)
        return (buf, elements) if len(elements) == len(annots) else None
    finally:
        _take_view_warnings(pdf, out_warnings)


def _ap_places_step(
    view: pikepdf.Pdf, page_objgen: tuple[int, int], data: bytes, header: int | None
) -> tuple:
    """(canonical holder, entry holder, canonical key) per /Annots place; page warnings apart."""
    page = view.get_object(page_objgen)
    annots = page.get("/Annots") if isinstance(page, (pikepdf.Dictionary, pikepdf.Stream)) else None
    heard_page = bool(
        view.get_warnings()
    )  # page/ancestor warnings count in planning too (task-177)
    if not isinstance(annots, pikepdf.Array):
        return ("places", ()), heard_page
    if annots.is_indirect:
        arr_base = (int(annots.objgen[0]), int(annots.objgen[1]))
        arr_keys: tuple[str | int, ...] = ()
    else:
        arr_base = (int(page_objgen[0]), int(page_objgen[1]))
        arr_keys = ("/Annots",)
    raw_entries: list[tuple[int, tuple[int, int] | None]] = []
    for pos in range(len(annots)):
        try:
            item = annots[pos]
        except pikepdf.PdfError:
            item = None
        og = (
            (int(item.objgen[0]), int(item.objgen[1]))
            if isinstance(item, pikepdf.Dictionary) and item.is_indirect
            else None
        )
        raw_entries.append((pos, og))
    # Capture the places step's warning flag before any raw helper runs, because
    # raw helpers may read object streams in this view and drain its queue. Any
    # warning of the step (entry resolution or raw helper) makes `heard` True so
    # _QuietView.read(warned_apart=True) closes and discards this view before any
    # entry is read (#243/task-170: entries are never read from a view whose
    # warnings were drained).
    heard_before_raw = heard_page or bool(view.get_warnings())
    raw_warnings: list[str] = []
    spans_info = (
        None
        if all(og is not None for _p, og in raw_entries)
        else _raw_annots_element_spans(view, data, annots, page_objgen, raw_warnings, header)
    )
    _take_view_warnings(view, raw_warnings)
    heard = heard_before_raw or bool(raw_warnings)
    if any(og is None for _p, og in raw_entries) and spans_info is None:
        # Never fall back to planning a direct entry in array position order: refuse
        # the whole call with the documented Unknown instead.
        return ("unbound", _AP_SPANS_UNBOUND), heard
    src_buf, spans = spans_info if spans_info is not None else (b"", [])
    places = []
    for pos, og in raw_entries:
        if og is not None:
            entry_base: _Holder = (og, ())
            canon: tuple[str, object] = ("obj", og)
        else:
            entry_base = (arr_base, arr_keys + (pos,))
            canon = ("raw", src_buf[spans[pos][0] : spans[pos][1]])
        places.append((pos, entry_base, canon))
    return ("places", tuple(places)), heard


def _entry_plan_step(view: pikepdf.Pdf, holder: _Holder, subtypes: dict) -> tuple:
    """((entry, heard), heard) pair for _QuietView.read(warned_apart=True).

    Warnings of ancestors (page, /Annots) on the walk to the entry are drained
    and counted in `heard` (`pre_warned or bool(view.get_warnings())`): they do
    count, and as planning warnings they fail every planned item of the page.
    """
    base, keys = holder
    pre_warned = False
    if keys:
        pk = _ap_parent_path(view, holder)
        pre_warned = bool(view.get_warnings())
        node = None
        if pk is not None:
            parent, last = pk
            try:
                if isinstance(parent, pikepdf.Array) and isinstance(last, int):
                    node = parent[last] if 0 <= last < len(parent) else None
                elif isinstance(parent, (pikepdf.Dictionary, pikepdf.Stream)) and isinstance(
                    last, str
                ):
                    node = parent.get(last)
            except (pikepdf.PdfError, TypeError, IndexError):
                node = None
    else:
        node = view.get_object(base)
        pre_warned = bool(view.get_warnings())
    entry = _annotation_entry(0, node, subtypes)
    heard = pre_warned or bool(view.get_warnings())
    return ("entry", (entry, heard)), heard


def _ap_entry(view: pikepdf.Pdf, holder: _Holder) -> object:
    pair = _ap_parent_path(view, holder)
    if pair is not None:
        parent, key = pair
        if isinstance(parent, (pikepdf.Dictionary, pikepdf.Stream)) and isinstance(key, str):
            return _looked_up(parent, key)
    return None


def _ap_ref_step(view: pikepdf.Pdf, holder: _Holder) -> tuple:
    value = _ap_entry(view, holder)
    if value is None:
        return ("absent", None)
    if isinstance(value, pikepdf.Stream) or not isinstance(value, pikepdf.Dictionary):
        return ("other", None)
    return ("dict", _objgen(value) if value.is_indirect else None)


def _ap_kind_step(view: pikepdf.Pdf, holder: _Holder) -> tuple:
    value = _ap_entry(view, holder)
    if value is None:
        return ("absent", None)
    if isinstance(value, pikepdf.Stream):
        return ("stream", _objgen(value)) if value.is_indirect else ("invalid", None)
    if isinstance(value, pikepdf.Dictionary):
        return ("states", _objgen(value) if value.is_indirect else None)
    return ("invalid", None)


def _ap_state_names_step(view: pikepdf.Pdf, holder: _Holder) -> tuple:
    """State key bytes via _names_in (keys only); (value, heard) for _QuietView.read.

    Listing keys resolves values and burns their once-only QPDF warnings here: when
    QPDF warned (`heard`), _QuietView closes this view so the values step reads each
    value in a view whose warnings have not been spent.
    """
    res = _names_in(view, holder)
    named = res[0][0] if isinstance(res, tuple) and res and isinstance(res[0], tuple) else {}
    heard = bool(res[1]) if isinstance(res, tuple) and len(res) > 1 else True
    if not isinstance(named, dict):
        named, heard = {}, True
    return ("keys", tuple(sorted(named))), heard


def _state_bytes_of(key_bytes: bytes) -> bytes | None:
    raw = key_bytes[1:] if key_bytes.startswith(b"/") else key_bytes
    return None if b"\x00" in raw else raw


def _ap_state_values_step(view: pikepdf.Pdf, holder: _Holder, keys: tuple) -> tuple:
    """State values in one fast step for the clean case, plus where first warning was.

    Returns (("vals", (tris, first_warn)), any_warned): `tris` holds one
    _ApResult per key of `keys` (`_ApAbsent` for absent keys), `first_warn` the
    index in `keys` of the first entry that warned (or None). Entries before
    `first_warn` were read in a view with no warnings yet and are exact; keys
    after it may share a failed object's cached value and are re-read one by
    one in their own steps by _states_plan. `warned=any_warned` closes this
    view when any entry warned.
    """
    holding = _ap_path(view, holder)
    if not isinstance(holding, pikepdf.Dictionary):
        return ("vals", ((), None)), bool(view.get_warnings())
    tris = []
    any_warned = False
    first_warn: int | None = None
    with pikepdf.explicit_conversion():
        for idx, key_bytes in enumerate(keys):
            if view.get_warnings():
                any_warned = True
            pdf_failed = False
            try:
                v = holding.get(_name_of(key_bytes))
            except pikepdf.PdfError:
                v, pdf_failed = None, True
            warned = bool(view.get_warnings())
            if (warned or pdf_failed) and first_warn is None:
                first_warn = idx
            any_warned = any_warned or warned or pdf_failed
            if warned or pdf_failed:
                tri: _ApResult = _AP_FAIL_UNREAD
            elif v is None:
                tri = _AP_ABSENT
            elif isinstance(v, pikepdf.Stream) and v.is_indirect:
                tri = _ApValue("stream", _objgen(v))
            else:
                tri = _AP_FAIL_STATE
            tris.append(tri)
    if view.get_warnings():
        any_warned = True
    return ("vals", (tuple(tris), first_warn)), any_warned


def _ap_state_one_value_step(view: pikepdf.Pdf, holder: _Holder, key_bytes: bytes) -> tuple:
    """One state entry's value in its own step (`warned_apart=False` to _QuietView).

    _QuietView drains this step's warnings and closes the view on any warning,
    so a broken object warns on its own lookup and no warning is swallowed or
    shared with a sibling's reading. Null and dangling values give "absent".
    """
    holding = _ap_path(view, holder)
    if not isinstance(holding, pikepdf.Dictionary):
        return ("absent", None)
    with pikepdf.explicit_conversion():
        v = holding.get(_name_of(key_bytes))
        if v is None:
            return ("absent", None)
        if isinstance(v, pikepdf.Stream) and v.is_indirect:
            return ("stream", _objgen(v))
        return ("invalid", None)


def _states_plan(
    quiet: _QuietView, cache: dict, states_path: _Holder, states_key: object
) -> _ApStates:
    """States plan of one states dictionary in tri-state, shared by canonical key.

    `states_path` is the holder path walked in the view; `states_key` is the
    canonical cache key (independent of `/Annots` position).
    """
    if states_key in cache:
        return cache[states_key]
    kres = _ap_read(
        quiet,
        ("ap_names", states_key),
        lambda view, h=states_path: _ap_state_names_step(view, h),
        warned_apart=True,
    )
    if not isinstance(kres, _ApValue):
        result = _ApStates((), kres if isinstance(kres, _ApFailed) else _AP_FAIL_UNREAD)
        cache[states_key] = result
        return result

    keys: tuple = kres.data
    vres = _ap_read(
        quiet,
        ("ap_svals", states_key),
        lambda view, h=states_path, ks=keys: _ap_state_values_step(view, h, ks),
        warned_apart=True,
    )
    if not isinstance(vres, _ApValue):
        result = _ApStates((), vres if isinstance(vres, _ApFailed) else _AP_FAIL_UNREAD)
        cache[states_key] = result
        return result

    tris: tuple = vres.data[0]
    first_warn: int | None = vres.data[1]
    chosen: list[_ApResult] = list(tris) if first_warn is None else list(tris[: first_warn + 1])
    if first_warn is not None:
        # Keys after the first warning may have hit a failed object's cached
        # value in the shared view: resolve each independently in sorted key order.
        for key_bytes in keys[first_warn + 1 :]:
            one = _ap_read(
                quiet,
                ("ap_sone", states_key, key_bytes),
                lambda view, h=states_path, kb=key_bytes: _ap_state_one_value_step(view, h, kb),
            )
            if isinstance(one, _ApValue):
                chosen.append(one if one.tag == "stream" else _AP_FAIL_STATE)
            else:
                chosen.append(one)
    entries = tuple(
        (_state_bytes_of(kb), tri)
        for kb, tri in zip(keys, chosen, strict=True)
        if not isinstance(tri, _ApAbsent)
    )
    result = _ApStates(entries, None)
    cache[states_key] = result
    return result


def _kind_segment(
    quiet: _QuietView,
    kind_path: _Holder,
    kind_key: object,
    kind_letter: str,
    cache: dict,
) -> _Seg | None:
    kv = _ap_read(quiet, ("ap_kind", kind_key), lambda view, h=kind_path: _ap_kind_step(view, h))
    if isinstance(kv, _ApAbsent):
        return None
    if isinstance(kv, _ApFailed):
        return _Seg(kind_letter, "fixed", (None, kv))
    if kv.tag == "stream":
        return _Seg(kind_letter, "stream", kv.data)
    if kv.tag == "states":
        objgen = kv.data
        states_path = (objgen, ()) if objgen is not None else kind_path
        states_key = ("objstates", objgen) if objgen is not None else (kind_key, "states")
        return _Seg(kind_letter, "states", _states_plan(quiet, cache, states_path, states_key))
    return _Seg(kind_letter, "fixed", (None, _AP_FAIL_KIND))


def _plan_page_segments(
    quiet: _QuietView,
    page_objgen: tuple[int, int],
    data: bytes,
    header_origin: int | None,
) -> tuple[tuple, dict, int, bool] | _ApFailed:
    """(places, holder_plans, total_items, plan_failed) or _ApFailed whole-call failure.

    `holder_plans` maps each canonical holder key to `(entry, segments or None)`
    once per distinct canonical holder, and `places` is `/Annots` `(pos, holder,
    canon)` in place order. `total_items` is the exact number of items the groups
    will yield, computed by arithmetic from each group's multiplicity and its
    segments' counts WITHOUT building the per-place product. Callers run
    `check_items(total_items)` before expanding rows. Shared plans are left
    unchanged for that count; `plan_failed` is True when QPDF warned during
    planning, and the caller then emits failed rows only after `check_items`.

    An indirect annotation has one canonical plan per object (objgen key). A
    direct annotation in `/Annots` has one canonical plan per identical raw
    written byte span (never an array position); where raw bytes cannot be
    bound unambiguously the whole call fails. An indirect `/AP` is keyed by its
    `/AP` object and entry letter (`kind_key`), not by the annotation's key, so
    all annotations sharing that `/AP` object share its kind and states plans
    and the very same `segments` tuple. Groups are planned in canonical key
    order (`repr` of content/object keys, never array positions).
    """
    warned_at_start = quiet.warned_steps
    pres = _ap_read(
        quiet,
        ("ap_places", page_objgen),
        lambda view, o=page_objgen, d=data, h=header_origin: _ap_places_step(view, o, d, h),
        warned_apart=True,
    )
    if isinstance(pres, _ApValue) and pres.tag == "unbound":
        return _ApFailed("unreadable", _AP_SPANS_UNBOUND)
    if not (isinstance(pres, _ApValue) and pres.tag == "places"):
        return _AP_FAIL_UNREAD
    places = pres.data
    members: dict = {}
    for pos, entry_base, canon in places:
        members.setdefault(canon, []).append((pos, entry_base))

    cache: dict = {}
    seg_memo: dict = {}
    holder_plans: dict = {}
    for canon in sorted(members, key=repr):
        rholder = min(members[canon], key=lambda t: t[0])[1]
        res = _ap_read(
            quiet,
            ("ap_entry", canon),
            lambda view, h=rholder: _entry_plan_step(view, h, quiet.converted.ap_subtypes),
            warned_apart=True,
        )
        if not (isinstance(res, _ApValue) and res.tag == "entry"):
            return _AP_FAIL_UNREAD
        raw_entry, entry_warned = res.data
        if entry_warned:
            # A failed entry without a reference/subtype name for AnnotationRef
            # is never dropped and never gives a partial tuple: fail whole call.
            if (
                not raw_entry.dictionary
                or not isinstance(raw_entry.subtype, bytes)
                or not raw_entry.subtype
            ):
                return _AP_FAIL_UNREAD
            holder_plans[canon] = (
                raw_entry,
                (_Seg(None, "fixed", (None, _AP_FAIL_UNREAD)),),
            )
            continue
        if not isinstance(raw_entry.subtype, bytes) or not raw_entry.subtype:
            holder_plans[canon] = (raw_entry, None)
            continue
        ap_holder = (rholder[0], rholder[1] + ("/AP",))
        ap_ref = _ap_read(quiet, ("ap_ref", canon), lambda view, h=ap_holder: _ap_ref_step(view, h))
        if isinstance(ap_ref, _ApValue) and ap_ref.tag == "dict" and ap_ref.data is not None:
            seg_owner = ("ap_obj", ap_ref.data)
            if seg_owner in seg_memo:
                holder_plans[canon] = (raw_entry, seg_memo[seg_owner])
                continue
            ap_objgen: tuple[int, int] | None = ap_ref.data
            segments: list[_Seg] = []
            for key, kind_letter in (("/N", "N"), ("/R", "R"), ("/D", "D")):
                kind_holder: _Holder = (ap_objgen, (key,))
                kind_key = (ap_objgen, key)
                seg = _kind_segment(quiet, kind_holder, kind_key, kind_letter, cache)
                if seg is not None:
                    segments.append(seg)
            segs_t = tuple(segments)
            seg_memo[seg_owner] = segs_t
            holder_plans[canon] = (raw_entry, segs_t)
            continue
        segments = []
        if isinstance(ap_ref, _ApFailed):
            segments.append(_Seg(None, "fixed", (None, ap_ref)))
        elif isinstance(ap_ref, _ApValue):
            if ap_ref.tag == "other":
                segments.append(_Seg(None, "fixed", (None, _AP_FAIL_NODICT)))
            elif ap_ref.tag == "dict":
                for key, kind_letter in (("/N", "N"), ("/R", "R"), ("/D", "D")):
                    kind_holder = (ap_holder[0], ap_holder[1] + (key,))
                    kind_key = (canon, key)
                    seg = _kind_segment(quiet, kind_holder, kind_key, kind_letter, cache)
                    if seg is not None:
                        segments.append(seg)
        holder_plans[canon] = (raw_entry, tuple(segments))

    total_items = 0
    for canon, (_entry, segs) in holder_plans.items():
        if segs is not None:
            total_items += len(members[canon]) * sum(_seg_count(seg) for seg in segs)
    # Task-177/185 rule (same rule as #243): ANY warning QPDF gives while
    # planning this page's appearances (page, ancestors, /Annots, entries, /AP,
    # object streams — wherever QPDF resolves an object stream as a whole)
    # leaves every planned appearance item with the documented failed row.
    # Shared intermediate plans are kept untouched for the arithmetic count
    # above (`total_items`, already computed) and `check_items` runs first;
    # only then are failed rows built (never one failed _Seg per item per
    # holder, which grew memory quadratically).
    plan_failed = quiet.warned_steps != warned_at_start
    return tuple(places), holder_plans, total_items, plan_failed


def _failed_plan_rows(places: tuple, holder_plans: dict) -> tuple[AppearanceStreamRow, ...]:
    """The failed rows of a page whose planning warned, built after `check_items`.

    For each place whose holder has segments in the shared plan, emits one
    failed `AppearanceStreamRow` per planned item of that holder's segments,
    in place order. No intermediate failed `_Seg` tuples are allocated.
    """
    rows: list[AppearanceStreamRow] = []
    for pos, _entry_base, canon in places:
        raw_entry, segs = holder_plans[canon]
        if segs is None:
            continue
        entry = replace(raw_entry, index=pos)
        item_count = sum(_seg_count(seg) for seg in segs)
        for _ in range(item_count):
            rows.append(
                AppearanceStreamRow(
                    annotation=entry,
                    kind=None,
                    state=None,
                    ref=None,
                    bbox=None,
                    matrix=None,
                    data=None,
                    reason=_AP_FAIL_UNREAD.reason,
                    detail=_AP_FAIL_UNREAD.detail,
                )
            )
    return tuple(rows)


def _seg_rows(seg: _Seg) -> Iterator[tuple]:
    """(kind, state, objgen or None, _ApFailed or None) of a segment, after limit check.

    objgen is given exactly for stream candidates (fail None); failed items carry
    their _ApFailed and no objgen, so no known ref can come from a failed read.
    """
    if seg.mode == "stream":
        yield (seg.kind, None, seg.payload, None)
        return
    if seg.mode == "fixed":
        state_b, fail = seg.payload
        yield (seg.kind, state_b, None, fail)
        return
    plan = seg.payload
    if plan.fail is not None:
        yield (seg.kind, None, None, plan.fail)
        return
    for state_b, tri in plan.entries:
        if isinstance(tri, _ApFailed):
            yield (seg.kind, state_b, None, tri)
        else:
            yield (seg.kind, state_b, tri.data, None)


def _ap_stream_step(
    view: pikepdf.Pdf,
    objgen: tuple[int, int],
    bound: int,
    filters: _Filters,
    kept: _Kept,
) -> tuple:
    """One stream read in its step's view; "stream" with values or "not_stream" if no stream."""
    target = view.get_object(objgen)
    if not isinstance(target, pikepdf.Stream):
        return ("not_stream", None)
    b = target.get("/BBox")
    m = target.get("/Matrix")
    bbox_w = None if b is None else _written(b, 0, kept)
    matrix_w = None if m is None else _written(m, 0, kept)
    data, reason, detail = _stream_under_bound(target, bound, filters)
    return ("stream", (bbox_w, matrix_w, data, reason, detail))


def _planned_stream_rows(
    quiet: _QuietView, groups: tuple, max_bytes: int
) -> tuple[AppearanceStreamRow, ...]:
    """Rows built after the limit check; each distinct stream read once in one view step.

    Stream objgens are collected once per distinct segment plan (never by
    building the annotations x states product up front) and stream steps run
    in canonical objgen order. Only when every stream step finished without
    running views out are rows expanded, in plan order. Failed or warned steps
    give ref, bbox and matrix all None and data Unknown.
    """
    objgens: set[tuple[int, int]] = set()
    seen_ids: set[int] = set()
    for _entry, segments in groups:
        # `groups` stays alive for the whole function, so every `segments` tuple
        # in it is kept alive and its id() is never reused during this loop.
        if id(segments) in seen_ids:
            continue
        seen_ids.add(id(segments))
        for seg in segments:
            for _kind, _state_b, objgen, _fail in _seg_rows(seg):
                if objgen is not None:
                    objgens.add(objgen)

    left = max_bytes
    stream_parts: dict[tuple[int, int], _ApResult] = {}
    for objgen in sorted(objgens):
        part = _ap_read(
            quiet,
            ("ap_stream", objgen),
            lambda view, o=objgen, bound=left: _ap_stream_step(
                view, o, bound, _view_filters(quiet), quiet.converted
            ),
        )
        stream_parts[objgen] = part
        stream_vals = part.data if isinstance(part, _ApValue) and part.tag == "stream" else None
        left -= len((stream_vals[2] if stream_vals else None) or b"")

    rows: list[AppearanceStreamRow] = []
    for entry, segments in groups:
        for seg in segments:
            for kind, state_b, objgen, fail in _seg_rows(seg):
                ref = bbox = matrix = data = None
                reason = fail.reason if fail is not None else None
                detail = fail.detail if fail is not None else ""
                if objgen is not None:
                    part = stream_parts[objgen]
                    stream_vals = (
                        part.data if isinstance(part, _ApValue) and part.tag == "stream" else None
                    )
                    if stream_vals is not None:
                        ref = objgen
                        bbox, matrix, data, reason, detail = stream_vals
                        detail = detail or ""
                    elif isinstance(part, _ApValue):  # "not_stream" read cleanly
                        reason, detail = "invalid-in-file", _AP_STATE
                    else:  # _ApFailed: stream step warned or failed
                        reason, detail = part.reason, part.detail
                rows.append(
                    AppearanceStreamRow(
                        annotation=entry,
                        kind=kind,
                        state=state_b,
                        ref=ref,
                        bbox=bbox,
                        matrix=matrix,
                        data=data,
                        reason=reason,
                        detail=detail,
                    )
                )
    return tuple(rows)


class _Filters:
    """What the /Filter of each stream of a call says. A name can be long, and
    many streams can share it, or an array that holds it: each is read once."""

    def __init__(self) -> None:
        self._written: dict[tuple[int, int], object] = {}
        self._names: dict[tuple[int, int], object] = {}

    def flate_alone(self, written: object) -> object:
        """Whether `written` names one filter, /FlateDecode; None for no
        filter: no entry or an empty array."""
        return _read_once(written, self._written, self._read)

    def _read(self, written: object) -> object:
        if isinstance(written, pikepdf.Array):
            if len(written) == 0:
                return None
            written = written[0] if len(written) == 1 else False
        elif written is None:
            return None
        return _read_once(written, self._names, _is_flate)


def _is_flate(name: object) -> bool:
    return isinstance(name, pikepdf.Name) and bytes(name) == b"/FlateDecode"


def _stream_under_bound(
    stream: pikepdf.Stream, bound: int, filters: _Filters, *, complete: bool = False
) -> _Bounded:
    """The data of a stream, decrypted and decoded, no more than `bound`
    bytes: one byte more than that is the most that is decoded. Only a stream
    without a filter, or with one /FlateDecode without a predictor, is read;
    with another the bound could not be held. Bytes after the end of the Flate
    data are passed over, as the engines do, unless the caller needs
    proof that the entire stream is a single compressed member."""
    if _looked_up(stream, "/F") is not None:
        return None, "not-read", _STREAM_ELSEWHERE
    flate = filters.flate_alone(_looked_up(stream, "/Filter"))
    if flate is not None:
        parameters = _looked_up(stream, "/DecodeParms")
        if isinstance(parameters, pikepdf.Array) and len(parameters) == 1:
            parameters = parameters[0]
        plain = parameters is None or (
            isinstance(parameters, pikepdf.Dictionary)
            and _integer(parameters.get("/Predictor", 1)) == 1
        )
        if not (flate and plain):
            return None, "not-read", _STREAM_FILTER
    try:
        data = stream.read_raw_bytes()
    except pikepdf.PdfError:
        return None, "unreadable", _STREAM_UNREAD
    if flate:
        inflater = zlib.decompressobj()
        try:
            data = inflater.decompress(data, min(bound + 1, sys.maxsize))
        except zlib.error:
            return None, "unreadable", _STREAM_DAMAGED
        if len(data) <= bound and (not inflater.eof or (complete and inflater.unused_data)):
            return None, "unreadable", _STREAM_DAMAGED
    return (data, None, None) if len(data) <= bound else (None, "not-read", _BEYOND_BOUND)


# Sizing a content stream's decoded bytes for max_content_bytes_per_page (#213,
# decision of 2026-12-24). Raw bytes are read decrypted and not filter-decoded,
# so their size is bounded by the file's; Flate is inflated in pieces that are
# counted and dropped, never more than what is left plus one byte.
_CB_FLATE = b"/FlateDecode"
_CB_HEX = b"/ASCIIHexDecode"
_CB_A85 = b"/ASCII85Decode"
_CB_ASCII_NAMES = (_CB_HEX, _CB_A85)
# At most 64 KiB of inflated output is held at once, whatever the limit.
_CB_PIECE = 65_536
_CB_FILTER = "a content stream uses a filter or filter list whose size cannot be bounded"
_CB_PREDICTOR = "a content stream uses /FlateDecode with /Predictor other than 1"
_CB_ASCII = "the ASCIIHex or ASCII85 data of a content stream is malformed"
_CB_UNCOUNTED = (
    "QPDF cannot read a content stream of the page, or warns that it misread an"
    " object of the file, or reads a name without bytes in one"
)
_CB_PDF_SPACE = frozenset(b"\x00\t\n\x0c\r ")


def _cb_hex_table() -> tuple[int, ...]:
    table = [-3] * 256
    for digits in (b"0123456789abcdef", b"0123456789ABCDEF"):
        for value, digit in enumerate(digits):
            table[digit] = value
    for white in _CB_PDF_SPACE:
        table[white] = -1
    table[0x3E] = -2  # '>', EOD marker
    return tuple(table)


_CB_HEX_VALUES = _cb_hex_table()


def _content_filter_names(written: object) -> tuple[bytes, ...] | None:
    """Filter names of `/Filter` in decode order (() for none);
    None when `/Filter` is not a name or an array of names."""
    if written is None:
        return ()
    if isinstance(written, pikepdf.Name):
        return (bytes(written),)
    if isinstance(written, pikepdf.Array):
        out: list[bytes] = []
        for item in written:
            if not isinstance(item, pikepdf.Name):
                return None
            out.append(bytes(item))
        return tuple(out)
    return None


def _ascii_hex(data: bytes) -> bytes | None:
    """ASCIIHex decoded to '>' (later bytes ignored); None on a character outside it."""
    out = bytearray()
    high: int | None = None
    for byte in data:
        value = _CB_HEX_VALUES[byte]
        if value == -2:
            break
        if value == -1:
            continue
        if value == -3:
            return None
        if high is None:
            high = value
        else:
            out.append((high << 4) | value)
            high = None
    if high is not None:
        out.append(high << 4)
    return bytes(out)


def _ascii_85(data: bytes) -> bytes | None:
    """ASCII85 decoded to '~>' (or end); None on invalid characters, 'z' inside a group
    or a group value above 0xFFFFFFFF."""
    out = bytearray()
    pos = 0
    size = len(data)
    acc = 0
    count = 0
    while pos < size:
        byte = data[pos]
        if byte in _CB_PDF_SPACE:
            pos += 1
            continue
        if byte == 0x7E:  # '~'
            if data[pos + 1 : pos + 2] != b">":
                return None
            pos += 2
            break
        if byte == 0x7A:  # 'z'
            if count:
                return None
            out += b"\x00\x00\x00\x00"
            pos += 1
            continue
        if not 33 <= byte <= 117:
            return None
        acc = acc * 85 + (byte - 33)
        count += 1
        pos += 1
        if count == 5:
            if acc > 0xFFFFFFFF:
                return None
            out += acc.to_bytes(4, "big")
            acc = 0
            count = 0
    if count == 1:
        return None
    if count > 1:
        value = acc
        for _ in range(5 - count):
            value = value * 85 + 84
        if value > 0xFFFFFFFF:
            return None
        out += value.to_bytes(4, "big")[: count - 1]
    return bytes(out)


def _flate_size(data: bytes, remaining: int) -> int | None:
    """Inflated size of Flate `data` under `remaining` bytes left.

    Returns exact size when clean (no zlib error, end reached, at most one line
    end LF, CR or CRLF after the end — real `/Length` values often include one)
    and at most `remaining`; returns `remaining` plus one as soon as more than
    `remaining` bytes have been inflated; returns None when damaged before
    that. Each inflated piece is counted and dropped.
    """
    inflater = zlib.decompressobj()
    total = 0
    offset = 0
    pending = b""
    try:
        while True:
            if not pending:
                if offset >= len(data):
                    break
                pending = data[offset : offset + _CB_PIECE]
                offset += len(pending)
            before = len(pending)
            cap = min(remaining + 1 - total, _CB_PIECE, sys.maxsize)
            piece = inflater.decompress(pending, cap)
            produced = len(piece)
            total += produced
            del piece
            if total > remaining:
                return remaining + 1
            if inflater.eof:
                trailing = inflater.unused_data
                if offset < len(data):
                    trailing += data[offset:]
                if trailing not in (b"", b"\n", b"\r", b"\r\n"):
                    return None
                return total
            pending = inflater.unconsumed_tail
            if not pending and offset >= len(data):
                break
            if produced == 0 and len(pending) == before:
                return None
    except zlib.error:
        return None
    return None


def _flate_predictor_other_than_one(stream: pikepdf.Stream) -> bool:
    """Whether a `/DecodeParms` dictionary of a Flate stream gives `/Predictor`
    other than the integer 1 (above 1, non-integer, null or bool). QPDF pads an
    incomplete last row to a whole row and allocates row buffers of `/Columns`,
    so pre-predictor bytes do not bound decoded size (#213 amended decision of
    2026-12-25). Only Flate uses `/Predictor` among our accepted filters."""
    params = stream.get("/DecodeParms")
    if isinstance(params, pikepdf.Dictionary):
        candidates = [params]
    elif isinstance(params, pikepdf.Array):
        candidates = [
            params[i] for i in range(len(params)) if isinstance(params[i], pikepdf.Dictionary)
        ]
    else:
        return False
    for parms in candidates:
        if "/Predictor" in parms:
            pred = _integer(parms.get("/Predictor"))
            if pred is None or pred != 1:
                return True
    return False


def _content_bytes_of(stream: pikepdf.Stream, remaining: int) -> int:
    """Decoded byte size of `stream` for max_content_bytes_per_page: exact size
    when at most `remaining` (for ASCII-only or unfiltered streams always exact),
    else `remaining` plus one. Raises _SizeUndetermined when the size cannot be
    bounded cleanly within these rules (#213 decision of 2026-12-24 as amended
    2026-12-25)."""
    if stream.get("/F") is not None or stream.get("/FFilter") is not None:
        raise _SizeUndetermined(_STREAM_ELSEWHERE)
    names = _content_filter_names(stream.get("/Filter"))
    if names is None:
        raise _SizeUndetermined(_CB_FILTER)
    flate_at_end = bool(names) and names[-1] == _CB_FLATE
    prefixes = names[:-1] if flate_at_end else names
    if any(name not in _CB_ASCII_NAMES for name in prefixes):
        raise _SizeUndetermined(_CB_FILTER)
    if flate_at_end and _flate_predictor_other_than_one(stream):
        raise _SizeUndetermined(_CB_PREDICTOR)
    try:
        data = stream.read_raw_bytes()
    except (pikepdf.PdfError, RuntimeError):
        raise _SizeUndetermined(_STREAM_UNREAD) from None
    for name in prefixes:
        decoded = _ascii_hex(data) if name == _CB_HEX else _ascii_85(data)
        if decoded is None:
            raise _SizeUndetermined(_CB_ASCII)
        data = decoded
    if not flate_at_end:
        return len(data)
    size = _flate_size(data, remaining)
    if size is None:
        raise _SizeUndetermined(_STREAM_DAMAGED)
    return size


def _scan(
    pdf: pikepdf.Pdf,
    kinds: dict[tuple[int, int], object],
) -> tuple[
    list[tuple[pikepdf.Object, _At]],
    tuple[EmbeddedFile, ...],
    tuple[tuple[tuple[int, int], ...], ...],
]:
    """Every dictionary that looks like an action, and every file specification
    whose /EF is a dictionary, in object order: each object and the values
    written in it, depth first, a stream read as its dictionary; and the
    streams of each /EF. What waits to be read is one entry per level, so it
    grows with how deep a value is written, not with how many values are
    written beside it."""
    actions: list[tuple[pikepdf.Object, _At]] = []
    files: list[EmbeddedFile] = []
    # The streams of each /EF, and the index of each by where it is written:
    # one that several file specifications name is read once.
    streams: list[tuple[tuple[int, int], ...]] = []
    indices: dict[_At, int] = {}
    types: dict[tuple[int, int], object] = {}

    def looked_at(value: pikepdf.Object, dictionary: pikepdf.Object, where: _At) -> None:
        if isinstance(dictionary, pikepdf.Dictionary):
            if _looks_like_action(dictionary, kinds, types):
                actions.append((value, where))
            embedded = _looked_up(dictionary, "/EF")
            if _dict_of(embedded) is not None:
                embedded_at = _at(embedded, where, "/EF")
                if embedded_at not in indices:
                    indices[embedded_at] = len(streams)
                    streams.append(_embedded_streams(embedded))
                files.append(EmbeddedFile(specification=where[0], streams=indices[embedded_at]))

    for obj in pdf.objects:
        if isinstance(obj, pikepdf.Stream):
            at = (_objgen(obj), ())
            looked_at(obj, obj.stream_dict, at)
            stack = [_written_in(obj.stream_dict, at)]
        elif isinstance(obj, (pikepdf.Dictionary, pikepdf.Array)):
            at = (_objgen(obj), ())
            looked_at(obj, obj, at)
            stack = [_written_in(obj, at)]
        else:
            continue
        while stack:
            found = next(stack[-1], None)
            if found is None:
                stack.pop()
                continue
            value, where = found
            looked_at(value, value, where)
            stack.append(_written_in(value, where))
    return actions, tuple(files), tuple(streams)


def _written_in(value: pikepdf.Object, at: _At) -> Iterator[tuple[pikepdf.Object, _At]]:
    """The dictionaries and arrays written directly in `value`, in order, each
    taken when it is asked for."""
    steps = iter(value) if isinstance(value, pikepdf.Dictionary) else range(len(value))
    for step in steps:
        item = value[step]
        if isinstance(item, (pikepdf.Dictionary, pikepdf.Array)) and not item.is_indirect:
            yield item, (at[0], (at[1], step))


def _embedded_streams(embedded: pikepdf.Object) -> tuple[tuple[int, int], ...]:
    """The streams /EF names, in the order of their keys, each once."""
    streams: dict[tuple[int, int], None] = {}
    for _key, value in embedded.items():
        if isinstance(value, pikepdf.Stream):
            streams.setdefault(_objgen(value))
    return tuple(streams)


def _following(item: pikepdf.Object, at: _At, key: str) -> list[tuple[pikepdf.Object, _At]]:
    """The dictionary, or stream, the key of `item` names, if any."""
    value = _looked_up(item, key)
    return [(value, _at(value, at, key))] if _dict_of(value) is not None else []


class _ActionWalk:
    """The actions of a file and the entries that name them (ActiveContent).

    Each action is listed once, where it is first reached, and named by its
    index; an entry, or a /Next, that reaches it again names that index.
    Each entry, each field and each annotation is listed once, an /AA gives
    no more than its place's events, an array that several dictionaries
    name is read once as each kind of list, and a /Next that several actions
    name is listed once and named by its index. So what is listed, and the
    time it takes, grow with the objects QPDF reads, those an object stream
    holds included, whatever they share, and so does what a caller makes of
    it entry by entry.
    """

    def __init__(self, pdf: pikepdf.Pdf, kinds: dict[tuple[int, int], object]) -> None:
        self._pdf = pdf
        self._read_kinds = kinds
        # An annotation's /Subtype, read once where several share one (_read_once).
        self._read_subtypes: dict[tuple[int, int], object] = {}
        self._index: dict[_At, int] = {}
        self._kinds: list[bytes | str | None] = []
        self._written: list[tuple[int, int]] = []
        # The dictionary of each action, by its index.
        self.dictionaries: list[pikepdf.Object] = []
        # For each action, where its /Next is written, if it names any.
        self._next: list[_At | None] = []
        # For each /Next, where the actions it names are written.
        self._following: dict[_At, list[_At]] = {}
        # The arrays read, for each kind of list on its own: an array that is
        # a page's /Annots and a name tree's /Kids is read as each. And the
        # annotations listed, with the page and the index each is listed at.
        self._annots: set[_At] = set()
        self._fields_read: set[_At] = set()
        self._name_kids: set[_At] = set()
        self._names: set[_At] = set()
        self._listed: dict[_At, tuple[int, int]] = {}
        self._triggers: list[ActionTrigger] = []

    def walked(
        self,
        pages: tuple[tuple[int, int], ...],
        found: list[tuple[pikepdf.Object, _At]],
    ) -> tuple[tuple[Action, ...], tuple[tuple[int, ...], ...], tuple[ActionTrigger, ...]]:
        root = self._pdf.Root
        if not root.is_indirect:
            # PDFium opens no such file (measured), so open() never reads one.
            raise EngineFailure(FailureKind.OTHER, "the trailer's /Root is not a reference")
        root_at = (_objgen(root), ())
        open_action = root.get("/OpenAction")
        self._trigger(
            ActionPlace.DOCUMENT,
            root_at,
            _NOWHERE,
            b"OpenAction",
            open_action,
            root_at,
            "/OpenAction",
        )
        self._additional(root, root_at, ActionPlace.DOCUMENT, _NOWHERE, _DOCUMENT_EVENTS)
        self._document_javascript(root, root_at)
        widgets: list[tuple[pikepdf.Object, _At]] = []
        for index, objgen in enumerate(pages):
            page = self._pdf.get_object(objgen)
            page_at = (objgen, ())
            self._additional(page, page_at, ActionPlace.PAGE, (index, None), _PAGE_EVENTS)
            for annotation, at, position in self._annotations(page, page_at, index):
                subtype = _read_once(
                    annotation.get("/Subtype"), self._read_subtypes, _name_as_written
                )
                # A Movie annotation's /A is a flag or a movie activation
                # dictionary, no action (ISO 32000-1, Table 186).
                if subtype != b"/Movie":
                    self._trigger(
                        ActionPlace.ANNOTATION,
                        at,
                        (index, position),
                        b"A",
                        _looked_up(annotation, "/A"),
                        at,
                        "/A",
                    )
                self._additional(
                    annotation, at, ActionPlace.ANNOTATION, (index, position), _ANNOTATION_EVENTS
                )
                if subtype == b"/Widget":
                    widgets.append((annotation, at))
        for field, at in self._fields(root, root_at, widgets):
            where = self._listed.get(at, _NOWHERE)
            self._additional(field, at, ActionPlace.FIELD, where, _FIELD_EVENTS)
            if at not in self._listed:
                self._additional(field, at, ActionPlace.ANNOTATION, _NOWHERE, _ANNOTATION_EVENTS)
        self._outline(root, root_at)
        for dictionary, at in found:
            self._action(dictionary, at)
        sequence = {where: number for number, where in enumerate(self._following)}
        sequences = tuple(
            tuple(self._index[at] for at in listed) for listed in self._following.values()
        )
        # The /Fields arrays read, each once, however many actions name it.
        arrays: dict[tuple[int, int], object] = {}
        actions = []
        for kind, written, where, action in zip(
            self._kinds, self._written, self._next, self.dictionaries, strict=True
        ):
            on_fields = kind in (b"ResetForm", b"SubmitForm")
            hide = action.get("/H", True) if kind == b"Hide" else None
            actions.append(
                Action(
                    kind=kind,
                    written_in=written,
                    next=sequence[where] if where else None,
                    fields=_read_once(action.get("/Fields"), arrays, _action_fields)
                    if on_fields
                    else None,
                    flags=_action_flags(action.get("/Flags")) if on_fields else None,
                    hide=hide if type(hide) is bool else None,
                )
            )
        return tuple(actions), sequences, tuple(self._triggers)

    def _action(self, dictionary: pikepdf.Object, at: _At) -> int:
        """The index of the action written at `at`; one not listed yet is listed,
        and those its /Next names after it, depth first."""
        stack = [(dictionary, at)]
        while stack:
            action, where = stack.pop()
            if where in self._index:
                continue
            self._index[where] = len(self._kinds)
            self._kinds.append(_read_once(action.get("/S"), self._read_kinds, _action_kind))
            self._written.append(where[0])
            self.dictionaries.append(action)
            value = _looked_up(action, "/Next")
            if _dict_of(value) is None and not isinstance(value, pikepdf.Array):
                self._next.append(None)
                continue
            next_at = _at(value, where, "/Next")
            self._next.append(next_at)
            if next_at not in self._following:
                named = (
                    [(value, next_at)]
                    if _dict_of(value) is not None
                    else _dictionaries_of(value, next_at)
                )
                self._following[next_at] = [named_at for _, named_at in named]
                stack.extend(reversed(named))
        return self._index[at]

    def _trigger(
        self,
        place: ActionPlace,
        owner: _At,
        where: tuple[int | None, int | None],
        event: bytes | None,
        value: object,
        holder: _At,
        step: str | int,
    ) -> None:
        """The entry of `owner`, where its value is a dictionary or a stream,
        written at `step` of what is written at `holder`; `where` is the page
        and the annotation's index in its /Annots (ActionTrigger)."""
        if _dict_of(value) is None:
            return
        at = _at(value, holder, step)
        self._triggers.append(
            ActionTrigger(
                place=place,
                owner=owner[0],
                page=where[0],
                annotation=where[1],
                event=event,
                action=self._action(value, at),
            )
        )

    def _additional(
        self,
        owner: pikepdf.Object,
        owner_at: _At,
        place: ActionPlace,
        where: tuple[int | None, int | None],
        events: tuple[str, ...],
    ) -> None:
        """The events of the owner's /AA that are its place's, in the order of
        their keys; each is looked up, so an /AA of many other keys costs no
        more."""
        additional = _looked_up(owner, "/AA")
        if _dict_of(additional) is None:
            return
        additional_at = _at(additional, owner_at, "/AA")
        for key in events:
            value = _looked_up(additional, key)
            self._trigger(place, owner_at, where, key[1:].encode(), value, additional_at, key)

    def _unread(
        self, owner: pikepdf.Object, owner_at: _At, key: str, read: set[_At]
    ) -> list[tuple[pikepdf.Object, _At]]:
        """The dictionaries of the array the owner's key names, if that array
        is not in `read`, the arrays read as the same kind of list: one that
        several dictionaries name is read once, with the first."""
        array = _looked_up(owner, key)
        if not isinstance(array, pikepdf.Array):
            return []
        array_at = _at(array, owner_at, key)
        if array_at in read:
            return []
        read.add(array_at)
        return _dictionaries_of(array, array_at)

    def _document_javascript(self, root: pikepdf.Object, root_at: _At) -> None:
        """The values of the JavaScript name tree: each node's /Names, then its
        /Kids, depth first; an array reached again is not read again, so an
        entry is listed once, with the first node that names it, and a node
        reached again adds nothing."""
        names = root.get("/Names")
        if _dict_of(names) is None:
            return
        stack = _following(names, _at(names, root_at, "/Names"), "/JavaScript")
        while stack:
            node, node_at = stack.pop()
            entries = node.get("/Names")
            if isinstance(entries, pikepdf.Array):
                entries_at = _at(entries, node_at, "/Names")
                if entries_at not in self._names:
                    self._names.add(entries_at)
                    for index in range(1, len(entries), 2):
                        self._trigger(
                            ActionPlace.DOCUMENT_JAVASCRIPT,
                            node_at,
                            _NOWHERE,
                            None,
                            entries[index],
                            entries_at,
                            index,
                        )
            stack.extend(reversed(self._unread(node, node_at, "/Kids", self._name_kids)))

    def _annotations(
        self, page: pikepdf.Object, page_at: _At, page_index: int
    ) -> list[tuple[pikepdf.Object, _At, int]]:
        """The page's annotations not listed before, each with its index in
        the page's /Annots: each is listed once, with the first page that
        lists it."""
        listed = page.get("/Annots")
        if not isinstance(listed, pikepdf.Array):
            return []
        listed_at = _at(listed, page_at, "/Annots")
        if listed_at in self._annots:
            return []
        self._annots.add(listed_at)
        found = []
        for position, annotation in enumerate(listed):
            if _dict_of(annotation) is None:
                continue
            at = _at(annotation, listed_at, position)
            if at not in self._listed:
                self._listed[at] = (page_index, position)
                found.append((annotation, at, position))
        return found

    def _fields(
        self, root: pikepdf.Object, root_at: _At, widgets: list[tuple[pikepdf.Object, _At]]
    ) -> list[tuple[pikepdf.Object, _At]]:
        """The fields, each once: the dictionaries of /AcroForm's /Fields and of
        their /Kids, depth first; then those of its /CO not among them, whose
        C MuPDF runs (read); then the widget annotations the pages list, which
        PDFium takes for fields once a page is loaded (measured); then the
        /Parent of each of these, and of that."""
        found: list[tuple[pikepdf.Object, _At]] = []
        seen: set[_At] = set()

        def add(field: pikepdf.Object, at: _At) -> None:
            if at not in seen:
                seen.add(at)
                found.append((field, at))

        acroform = root.get("/AcroForm")
        if _dict_of(acroform) is not None:
            acroform_at = _at(acroform, root_at, "/AcroForm")
            stack = list(
                reversed(self._unread(acroform, acroform_at, "/Fields", self._fields_read))
            )
            while stack:
                field, at = stack.pop()
                add(field, at)
                stack.extend(reversed(self._unread(field, at, "/Kids", self._fields_read)))
            for field, at in self._unread(acroform, acroform_at, "/CO", self._fields_read):
                add(field, at)
        for widget, at in widgets:
            add(widget, at)
        index = 0
        while index < len(found):
            field, at = found[index]
            index += 1
            for parent, parent_at in _following(field, at, "/Parent"):
                add(parent, parent_at)
        return found

    def _outline(self, root: pikepdf.Object, root_at: _At) -> None:
        """Each outline item's /A: an item, its /First and the items after it,
        then its /Next, depth first; an item reached again is not read again."""
        outlines = root.get("/Outlines")
        if _dict_of(outlines) is None:
            return
        stack = _following(outlines, _at(outlines, root_at, "/Outlines"), "/First")
        seen: set[_At] = set()
        while stack:
            item, at = stack.pop()
            if at in seen:
                continue
            seen.add(at)
            self._trigger(ActionPlace.OUTLINE_ITEM, at, _NOWHERE, b"A", item.get("/A"), at, "/A")
            stack.extend(_following(item, at, "/Next"))
            stack.extend(_following(item, at, "/First"))


def _action_kind(value: object) -> bytes | str | None:
    """An action's /S: the bytes of the name; None where absent; a str saying
    why where it is no name."""
    if value is None:
        return None
    if not isinstance(value, pikepdf.Name):
        return "/S of the action is no name"
    return _name_bytes(value)


def _xfa(root: pikepdf.Dictionary) -> tuple[tuple[int, int], ...] | str | None:
    """The streams of /AcroForm's /XFA: itself, or those of its array, in order;
    a str saying why where it is neither (ISO 32000-2, Table 224)."""
    acroform = root.get("/AcroForm")
    if _dict_of(acroform) is None or "/XFA" not in acroform:
        return None
    value = acroform.get("/XFA")
    if isinstance(value, pikepdf.Stream):
        return (_objgen(value),)
    if isinstance(value, pikepdf.Array):
        # Pairs of a packet's name and its stream (ISO 32000-2, Table 224),
        # read in one pass; a stream named many times gives one value.
        not_pairs = "/XFA is an array, but not of pairs of a packet's name and its stream"
        streams: list[tuple[int, int]] = []
        read: dict[tuple[int, int], tuple[int, int]] = {}
        position = -1
        for position, item in enumerate(value):
            if position % 2 == 0:
                if not isinstance(item, pikepdf.String):
                    return not_pairs
            elif not isinstance(item, pikepdf.Stream):
                return not_pairs
            else:
                objgen = _objgen(item)
                streams.append(read.setdefault(objgen, objgen))
        if position % 2 == 0:
            return not_pairs
        return tuple(streams)
    return "/XFA is neither a stream nor an array"


def _integer(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)


_USER_UNIT = pikepdf.Name("/UserUnit")


def _read_units(
    walked: pikepdf.Pdf, pages: tuple[tuple[int, int], ...]
) -> tuple[tuple[str, ...], tuple[tuple[float | None, bool], ...] | None, tuple[str, ...]]:
    """What the walk said, the /UserUnit of each page as _user_unit gives it,
    and what QPDF said while it read them; the units None where QPDF could
    not read them (#288).

    Read in open(), right after the walk and before anything else reads the
    walked view, which nothing reads afterwards: so no other read can have
    taken the warning of a damaged unit first, and the answer does not depend
    on which page or fact is read first. QPDF warns of an object once, when it
    first resolves it, and reads a damaged one as null, which is also what an
    absent key gives. The walk resolves the page dictionaries, and an object
    stream as a whole: a unit damaged in one is heard in the walk, so a
    mis-read the walk heard leaves the units unknown too (QpdfDocument).
    """
    walk_said = tuple(str(message) for message in walked.get_warnings())
    key = _USER_UNIT
    try:
        # `in` first: pikepdf's get() costs about 36 µs for an absent key,
        # `in` and [] well under 1 (measured, #308); QPDF takes a key whose
        # value is null for absent in both.
        units: tuple[tuple[float | None, bool], ...] | None = tuple(
            _user_unit(page[key] if key in page else None) for page in map(walked.get_object, pages)
        )
    except pikepdf.PdfError:
        units = None
    units_said = tuple(str(message) for message in walked.get_warnings())
    return walk_said, units, units_said


def _user_unit(value: object) -> tuple[float | None, bool]:
    """The value and whether it is invalid: absent is not invalid."""
    if value is None:
        return None, False
    number = _number(value)
    if number is None or number <= 0:
        return None, True
    return number, False


def _navigation_number(value):
    return type(value) is int or (isinstance(value, Decimal) and math.isfinite(value))


class _Targets:
    """Resolve named destinations once per read, without following actions."""

    def __init__(self, root, pages):
        self.root = root
        self.indices = {ref: i for i, ref in enumerate(pages)}
        self.names = None
        self.error = None

    def _explicit(self, array):
        if not isinstance(array, pikepdf.Array) or not 2 <= len(array) <= 6:
            return None
        page, mode = array[0], array[1]
        if (
            not isinstance(page, pikepdf.Object)
            or not page.is_indirect
            or not isinstance(mode, pikepdf.Name)
        ):
            return None
        raw = _name_bytes(mode)
        params = []
        for i in range(2, len(array)):
            n = array[i]
            if n is not None and not _navigation_number(n):
                return None
            params.append(n)
        if raw:
            return ExplicitDestination(
                page.objgen, self.indices.get(page.objgen), raw, tuple(params)
            )
        return None

    def _add(self, key, value):
        if isinstance(value, pikepdf.Dictionary):
            value = value.get("/D")
        dest = self._explicit(value)
        if self.names.setdefault(key, dest) != dest:
            self.names[key] = None

    def _collect(self, *, entries=None):
        self.names = {}
        legacy = self.root.get("/Dests")
        remaining = 65536
        if legacy is not None:
            if not isinstance(legacy, pikepdf.Dictionary) or len(legacy) > remaining:
                return "invalid or oversized /Dests"
            remaining -= len(legacy)
            for key, value in legacy.items():
                self._add(_key_bytes(key), value)
        names = self.root.get("/Names")
        if names is None:
            return None
        if not isinstance(names, pikepdf.Dictionary):
            return "invalid /Names"
        tree = names.get("/Dests")
        # Walk in file order. Strict order across leaves also rules out
        # overlapping siblings. Exit frames check the actual descendant keys.
        stack = [] if tree is None else [(tree, 0, None)]
        keys = []
        seen = set()
        while stack:
            node, depth, first = stack.pop()
            if first is not None:
                limits = node.get("/Limits")
                if depth == 0 and limits is None:
                    continue
                if not (
                    isinstance(limits, pikepdf.Array)
                    and len(limits) == 2
                    and all(isinstance(v, pikepdf.String) for v in limits)
                    and bytes(limits[0]) == keys[first]
                    and bytes(limits[1]) == keys[-1]
                ):
                    return "missing or inconsistent destination /Limits"
                continue
            remaining -= 1
            if depth > 64 or remaining < 0:
                return "destination name tree exceeds the navigation bound"
            if not isinstance(node, pikepdf.Dictionary) or node.objgen in seen:
                return "invalid, cyclic or shared destination tree node"
            if node.is_indirect:
                seen.add(node.objgen)
            if depth and not node.is_indirect:
                return "direct destination tree child"
            if entries is not None:
                _selection_tree_keys(node, "/Names", "/Names/Dests")
            stack.append((node, depth, len(keys)))
            kids = node.get("/Kids")
            pairs = node.get("/Names")
            if isinstance(kids, pikepdf.Array) and pairs is None and len(kids):
                # Exclude the depth + 1 pending exit frames from the node count.
                if len(kids) + len(stack) > remaining + depth + 1:
                    return "too many name tree nodes"
                stack.extend((kids[i], depth + 1, None) for i in reversed(range(len(kids))))
            elif (
                isinstance(pairs, pikepdf.Array)
                and kids is None
                and len(pairs)
                and len(pairs) % 2 == 0
            ):
                remaining -= len(pairs) // 2
                if remaining < 0:
                    return "too many destinations"
                for i in range(0, len(pairs), 2):
                    if not isinstance(pairs[i], pikepdf.String):
                        return "invalid destination name"
                    key = bytes(pairs[i])
                    if keys and key <= keys[-1]:
                        return "destination keys are not in strictly increasing byte order"
                    keys.append(key)
                    if entries is not None:
                        entries.append((pairs[i], pairs[i + 1]))
                    self._add(key, pairs[i + 1])
            else:
                return "invalid destination name tree"
        return None

    def read(self, item):
        dest = item.get("/Dest")
        action = item.get("/A")
        kind = None
        if action is not None:
            if dest is not None or not isinstance(action, pikepdf.Dictionary):
                return NavigationTarget(error="conflicting /Dest and /A or malformed action")
            s = action.get("/S")
            kind = _name_bytes(s) if isinstance(s, pikepdf.Name) else None
            if not kind:
                return NavigationTarget(error="invalid action /S")
            if kind != b"GoTo":
                uri = action.get("/URI") if kind == b"URI" else None
                return NavigationTarget(
                    kind, bytes(uri) if isinstance(uri, pikepdf.String) else None
                )
            dest = action.get("/D")
        if isinstance(dest, (pikepdf.String, pikepdf.Name)):
            name = isinstance(dest, pikepdf.Name)
            key = _name_bytes(dest) if name else bytes(dest)
            if self.names is None:
                self.error = self._collect()
            found = self.names.get(key) if self.error is None and key is not None else None
            return NavigationTarget(
                kind,
                key=key,
                name=name,
                explicit=found,
                error=None
                if found
                else self.error or "missing, ambiguous or invalid named destination",
            )
        found = self._explicit(dest)
        return NavigationTarget(
            kind, explicit=found, error=None if found else "missing or invalid destination"
        )


def _link_points(item):
    points = item.get("/QuadPoints")
    if points is None:
        return None
    if (
        not isinstance(points, pikepdf.Array)
        or not 0 < len(points) <= 8 * 65536
        or len(points) % 8
        or not all(_navigation_number(n) for n in points)
    ):
        return "invalid or oversized /QuadPoints"
    return tuple(map(float, points))


def _bookmark_ref(value):
    if isinstance(value, pikepdf.Dictionary) and value.is_indirect:
        return value.objgen
    return None


def _bookmarks(root, pages):
    tree = root.get("/Outlines")
    if tree is None:
        return ()
    if not isinstance(tree, pikepdf.Dictionary):
        return "invalid /Outlines"
    if tree.get("/First") is None:
        return ()
    targets = _Targets(root, pages)
    result = []
    seen = {tree.objgen}
    # Each frame holds one sibling list's next item and its expected neighbours.
    stack = [(tree, tree.First, None, None, 0)]
    while stack:
        owner, item, previous, parent, depth = stack.pop()
        if depth > 64 or len(result) >= 65536:
            return "outline exceeds depth 64 or 65536 items"
        ref = _bookmark_ref(item)
        if ref is None or ref in seen:
            return "invalid, cyclic or shared outline item"
        seen.add(ref)
        if _bookmark_ref(item.get("/Parent")) != owner.objgen:
            return "inconsistent outline /Parent"
        prev = item.get("/Prev")
        if (previous is None and prev is not None) or _bookmark_ref(prev) != previous:
            return "inconsistent outline /Prev"
        sibling = item.get("/Next")
        if sibling is not None:
            stack.append((owner, sibling, ref, parent, depth))
        elif _bookmark_ref(owner.get("/Last")) != ref:
            return "inconsistent outline /Last"
        child = item.get("/First")
        if child is not None:
            stack.append((item, child, None, len(result), depth + 1))
        elif item.get("/Last") is not None:
            return "outline /Last without /First"
        title = item.get("/Title")
        count = item.get("/Count")
        target = targets.read(item) if "/Dest" in item or "/A" in item else None
        result.append(
            Bookmark(
                ref,
                parent,
                depth,
                bytes(title) if isinstance(title, pikepdf.String) else None,
                child is not None,
                count if type(count) is int else None,
                target,
            )
        )
    return tuple(result)


def _label_range(index, value):
    if isinstance(value, pikepdf.Dictionary):
        kind = value.get("/Type")
        if kind is not None and (
            not isinstance(kind, pikepdf.Name) or _name_bytes(kind) != b"PageLabel"
        ):
            return LabelRange(index, b"", None, 1, "invalid page label /Type")
        style = value.get("/S")
        prefix = value.get("/P")
        start = value.get("/St", 1)
        if (
            (style is None or isinstance(style, pikepdf.Name))
            and (prefix is None or isinstance(prefix, pikepdf.String))
            and type(start) is int
            and start >= 1
        ):
            return LabelRange(
                index,
                b"" if prefix is None else bytes(prefix),
                None if style is None else (_name_bytes(style) or b""),
                start,
            )
    return LabelRange(index, b"", None, 1, "invalid page label dictionary, prefix, style or start")


def _number_tree(root, count, *, entries=None):
    tree = root.get("/PageLabels")
    if tree is None:
        return None
    result = []
    seen = set()
    # An exit frame checks the keys actually visited under this node.
    stack = [(tree, 0, None)]
    remaining = 65536
    while stack:
        node, depth, first = stack.pop()
        if first is not None:
            limits = node.get("/Limits")
            if depth == 0 and limits is None:
                continue
            if not (
                isinstance(limits, pikepdf.Array)
                and len(limits) == 2
                and all(type(n) is int for n in limits)
                and limits[0] == result[first].index
                and limits[1] == result[-1].index
            ):
                return "inconsistent page label /Limits"
            continue
        remaining -= 1
        if remaining < 0 or depth > 64:
            return "page label number tree exceeds depth 64 or 65536 nodes and entries"
        if not isinstance(node, pikepdf.Dictionary) or node.objgen in seen:
            return "invalid, cyclic or shared page label node"
        if node.is_indirect:
            seen.add(node.objgen)
        if depth and not node.is_indirect:
            return "direct page label child"
        if entries is not None:
            _selection_tree_keys(node, "/Nums", "/PageLabels")
        kids = node.get("/Kids")
        nums = node.get("/Nums")
        stack.append((node, depth, len(result)))
        if isinstance(kids, pikepdf.Array) and nums is None and len(kids):
            if len(stack) + len(kids) > remaining + depth + 1:
                return "too many page label nodes"
            stack.extend((kids[i], depth + 1, None) for i in reversed(range(len(kids))))
        elif isinstance(nums, pikepdf.Array) and kids is None and len(nums) and len(nums) % 2 == 0:
            remaining -= len(nums) // 2
            if remaining < 0:
                return "too many page label entries"
            for i in range(0, len(nums), 2):
                key = nums[i]
                if (
                    type(key) is not int
                    or key >= count
                    or (key <= result[-1].index if result else key != 0)
                ):
                    return "page label keys must ascend from zero within the document"
                if entries is not None:
                    entries.append(nums[i + 1])
                result.append(_label_range(key, nums[i + 1]))
        else:
            return "invalid /Kids or /Nums in page label tree"
    return tuple(result)


# Page edits. All mutations happen on a private view. The projection used
# for verification below reads the original objects again on another view.


def _check_page_write(pdf):
    if pdf.is_encrypted or _lost_encryption(pdf):
        raise EngineFailure(FailureKind.FORMAT, "the input is encrypted")
    form = pdf.Root.get("/AcroForm")
    _check_signatures(pdf, form if isinstance(form, pikepdf.Dictionary) else {})


def _page_warnings(pdf):
    if notices := pdf.get_warnings():
        raise EngineFailure(FailureKind.FORMAT, notices[0])


def _save_pages(pdf):
    written = io.BytesIO()
    _write_preserving_streams(pdf, written)
    _page_warnings(pdf)
    return written.getvalue()


def _link_slots(links):
    dropped = {}
    for page, slot in links:
        dropped.setdefault(page, set()).add(slot)
    return dropped


_INHERITED_KEYS = ("/Resources", "/MediaBox", "/CropBox", "/Rotate")


def _select_page_tree(pdf, pages, plan):
    root = pdf.Root.Pages
    dropped = _link_slots(plan.links)
    kept = pikepdf.Array()
    for index in plan.order:
        page = pdf.get_object(pages[index])
        for key in _INHERITED_KEYS:
            if key not in page:
                value = _inherited(page, key)
                if value is not None:
                    page[key] = value
        if index in dropped:
            annots = pikepdf.Array(page.Annots)
            for slot in sorted(dropped[index], reverse=True):
                if not _subtype_is(annots[slot].get("/Subtype"), b"Link"):
                    raise EngineFailure(
                        FailureKind.FORMAT, f"page {index} /Annots[{slot}] is not a link"
                    )
                del annots[slot]
            page.Annots = annots
        kept.append(page)
    # Resolve all inheritance before replacing any parent.
    for page in kept:
        page.Parent = root
    for key in _INHERITED_KEYS:
        if key in root:
            del root[key]
    root.Kids = kept
    root.Count = len(kept)


def _selection_tree_keys(node, pairs, path):
    for key in node.keys():
        if key not in ("/Kids", "/Limits", pairs):
            raise EngineFailure(FailureKind.FORMAT, f"cannot carry {path}{key}")


def _only_keys(value, keys, path):
    for key in value.keys():
        if key not in keys:
            raise EngineFailure(FailureKind.FORMAT, f"cannot carry {path}{key}")


def _selection_labels(root, count):
    entries = []
    ranges = _number_tree(root, count, entries=entries)
    if isinstance(ranges, str):
        raise EngineFailure(FailureKind.FORMAT, f"/PageLabels: {ranges}")
    for i, value in enumerate(entries):
        at = f"/PageLabels/Nums[{2 * i + 1}]"
        if not isinstance(value, pikepdf.Dictionary):
            raise EngineFailure(FailureKind.FORMAT, f"invalid label at {at}")
        _only_keys(value, {"/Type", "/S", "/P", "/St"}, at)
    return ranges, entries


def _select_labels(root, count, order):
    ranges, entries = _selection_labels(root, count)
    if ranges is None:
        return
    starts = [r.index for r in ranges]
    nums = pikepdf.Array()
    previous = None
    for new, old in enumerate(order):
        slot = bisect.bisect_right(starts, old) - 1
        if previous != (slot, old - 1):
            value = pikepdf.Dictionary(entries[slot])
            r = ranges[slot]
            if r.style is not None and old != r.index:
                value.St = r.start + old - r.index
            nums.extend([new, value])
        previous = (slot, old)
    root.PageLabels = pikepdf.Dictionary(Nums=nums)


def _select_destinations(root, pages, removed):
    if not removed:
        return
    entries = []
    targets = _Targets(root, pages)
    if error := targets._collect(entries=entries):
        raise EngineFailure(FailureKind.FORMAT, f"/Names/Dests: {error}")
    legacy = root.get("/Dests")
    if legacy is not None:
        kept = pikepdf.Dictionary(legacy)
        for key in legacy.keys():
            if _key_bytes(key) in removed:
                del kept[key]
        if len(kept):
            root.Dests = kept
        else:
            del root.Dests
    if entries:
        names = pikepdf.Dictionary(root.Names)
        pairs = pikepdf.Array()
        for key, value in entries:
            if bytes(key) not in removed:
                pairs.extend([key, value])
        if len(pairs):
            names.Dests = pikepdf.Dictionary(
                Names=pairs, Limits=pikepdf.Array([pairs[0], pairs[-2]])
            )
        else:
            del names.Dests
        root.Names = names


def _check_discarded_action(action, path):
    if not isinstance(action, pikepdf.Dictionary):
        return
    _only_keys(action, {"/Type", "/S", "/D"}, path)
    if "/Type" in action and action.Type != pikepdf.Name.Action:
        raise EngineFailure(FailureKind.FORMAT, f"cannot carry {path}/Type")
    if action.get("/S") != pikepdf.Name.GoTo:
        raise EngineFailure(FailureKind.FORMAT, f"cannot carry {path}/S")


def _outline_items(root, pages):
    items = _bookmarks(root, pages)
    if isinstance(items, str):
        raise EngineFailure(FailureKind.FORMAT, f"/Outlines: {items}")
    return items


class _AnnotationScan:
    """Bound the additional work of following field names, including shared parents."""

    def __init__(self, decode: Callable[[bytes], str | None] | None = None, removed_fields=()):
        # The writer only needs the owner set. Source admission and
        # reopened verification also require the strict core decoder.
        self.decode = decode
        self.removed_fields = removed_fields
        self.steps = 1_000_000
        self.remaining = 8 * 1024 * 1024
        self.owners = set()
        self.listed_fields = set()
        self.annotations = {}
        self.retained_annotations = set()
        self.roles = {}
        self.merged = set()
        self.bad_declaration = None

    @staticmethod
    def conflict(first, second):
        raise EngineFailure(FailureKind.FORMAT, f"conflicting uses at {first} and {second}")

    def annotation(self, obj, page, slot, path):
        if (ref := _bookmark_ref(obj)) is None:
            return
        old_page, old_slot, first = self.annotations.setdefault(ref, (page.ref, slot, path))
        if (old_page, old_slot) != (page.ref, slot) and _widget_name(obj):
            self.conflict(first, path)
        if page.retained:
            self.retained_annotations.add(ref)

    def check_role(self, obj, role, path):
        """Record uses before deduplication. References cannot prove ownership."""
        if role is None:
            return
        if isinstance(role, _FieldKids):
            use = "kids"
        elif isinstance(role, _PageAnnots):
            use = "annots"
        elif isinstance(role, _NameMap):
            use = "name map"
        elif role == "listed-field":
            use = "field"
        else:
            use = role
        if obj.is_indirect:
            ref = obj.objgen
            uses = self.roles.setdefault(ref, {})
            if role == "listed-field":
                # Prefer the proved tree slot to a detour via /Parent.
                uses[use] = path
                if _widget_name(obj) and "/Kids" not in obj:
                    self.merged.add(ref)
            else:
                uses.setdefault(use, path)
        # Name-map entries are user names, even /Type and /Subtype.
        if use in ("name map", "resources", "appearances", "additional"):
            if not isinstance(obj, pikepdf.Dictionary):
                raise EngineFailure(FailureKind.FORMAT, f"invalid {use} at {path}")
            return
        if use in (
            "roots",
            "kids",
            "annots",
            "calculation",
            "targets",
            "hide-targets",
            "name-branches",
            "name-pairs",
        ):
            if not isinstance(obj, pikepdf.Array):
                raise EngineFailure(FailureKind.FORMAT, f"invalid {use} at {path}")
            return
        if use not in ("action", "annotation", "widget", "field", "acroform"):
            return
        if use == "action" and isinstance(obj, pikepdf.Array):
            return
        if not isinstance(obj, pikepdf.Dictionary):
            raise EngineFailure(FailureKind.FORMAT, f"invalid {use} at {path}")
        declared = obj.get("/Type")
        if (use != "action" and _subtype_is(declared, b"Action")) or (
            use == "action" and _subtype_is(declared, b"Annot")
        ):
            # Prefer a diagnostic with both paths when there is an alias.
            if self.bad_declaration is None:
                self.bad_declaration = f"{path}/Type conflicts with {use} use"

    def finish_roles(self):
        """Resolve forward references against slots proved in this view."""
        for ref, uses in self.roles.items():
            # /CO and action operands are demands on an existing role.
            # A reference alone never establishes a field or page slot.
            structural = {
                role: path
                for role, path in uses.items()
                if role not in ("calculation-field", "field-target", "hide-target")
            }
            if ref in self.merged and ref in self.annotations:
                # The page slot and the field slot prove one merged
                # terminal. Any third use still conflicts with the field.
                structural.pop("widget", None)
            if len(structural) > 1:
                paths = iter(structural.values())
                self.conflict(next(paths), next(paths))
            for demand, identities, kind in (
                ("calculation-field", self.listed_fields, "listed field"),
                ("field-target", self.listed_fields, "retained field"),
                ("hide-target", self.retained_annotations, "retained annotation"),
            ):
                if demand in uses and ref not in identities:
                    for role, other in uses.items():
                        if role != demand:
                            self.conflict(other, uses[demand])
                    raise EngineFailure(FailureKind.FORMAT, f"{uses[demand]} is not a {kind}")
        if self.bad_declaration:
            raise EngineFailure(FailureKind.FORMAT, self.bad_declaration)

    def charge(self, size, path):
        self.remaining -= size
        if self.remaining < 0:
            raise EngineFailure(FailureKind.FORMAT, f"annotation names exceed 8 MiB at {path}")

    def identity(self, item, path):
        if not isinstance(item, pikepdf.Dictionary):
            raise EngineFailure(FailureKind.FORMAT, f"invalid annotation at {path}")
        subtype = item.get("/Subtype")
        if isinstance(subtype, pikepdf.Name):
            kind = _name_bytes(subtype)
        elif isinstance(subtype, pikepdf.String):
            kind = bytes(subtype).removeprefix(b"/")
        else:
            kind = None
        if not kind:
            raise EngineFailure(FailureKind.FORMAT, f"invalid {path}/Subtype")
        self.charge(len(kind), path)
        rect = _edit_box(item.get("/Rect"))
        if rect is None:
            raise EngineFailure(FailureKind.FORMAT, f"invalid {path}/Rect")
        x, y, u, v = rect
        ordered = min(x, u), min(y, v), max(x, u), max(y, v)
        if kind != b"Widget":
            return (AnnotationIdentity(kind, ordered, None),)
        return tuple(AnnotationIdentity(kind, ordered, key) for key in self.field_names(item, path))

    def action_target(self, item, path, *, hide):
        # Hide can name ordinary annotations. Field-only references must
        # also occur in this view's actual field tree, which may be
        # visited later. Never identify a dictionary by its name alone.
        if _bookmark_ref(item) is not None:
            if hide:
                return "hide-target"
            names = self.field_names(item, path, require_type="/Kids" not in item)
            if not names or not names[1]:
                raise EngineFailure(FailureKind.FORMAT, f"unproved field target at {path}")
            return "field-target"
        if not isinstance(item, pikepdf.String):
            raise EngineFailure(FailureKind.FORMAT, f"unproved field target at {path}")
        raw = bytes(item)
        self.charge(len(raw), path)
        text = self.decode(raw)
        if text is None:
            raise EngineFailure(FailureKind.FORMAT, f"unreadable field target at {path}")
        if raw in self.removed_fields or text in self.removed_fields:
            raise EngineFailure(FailureKind.FORMAT, f"{path} names a removed field")

    def field_names(self, widget, path, *, require_type=False):
        written = []
        decoded = []
        seen = set()
        field = widget
        for depth in range(257):
            self.steps -= 1
            if self.steps < 0:
                raise EngineFailure(FailureKind.FORMAT, f"excessive /Parent walk at {path}")
            if not isinstance(field, pikepdf.Dictionary):
                raise EngineFailure(FailureKind.FORMAT, f"invalid field at {path}")
            if field.is_indirect:
                if field.objgen in seen:
                    raise EngineFailure(FailureKind.FORMAT, f"cycle in field ancestry at {path}")
                seen.add(field.objgen)
                if depth:
                    self.owners.add(field.objgen)
            if "/FT" in field:
                require_type = False
            part = field.get("/T")
            if part is not None:
                if not isinstance(part, pikepdf.String):
                    raise EngineFailure(FailureKind.FORMAT, f"invalid {path}/T")
                raw = bytes(part)
                self.charge(len(raw), f"{path}/T")
                if raw:
                    written.append(raw)
                if self.decode is not None:
                    text = self.decode(raw)
                    if text is None:
                        raise EngineFailure(
                            FailureKind.FORMAT, f"unreadable field name at {path}/T"
                        )
                    if text:
                        decoded.append(text)
            if "/Parent" not in field:
                if require_type:
                    # An ordinary annotation can have an author and a
                    # parent without being a field.
                    return None
                name = b".".join(reversed(written))
                if self.decode is None:
                    return (name,)
                text = ".".join(reversed(decoded))
                if name in self.removed_fields or text in self.removed_fields:
                    raise EngineFailure(FailureKind.FORMAT, f"{path} matches a removed field")
                return name, text
            if len(path) > 8192 - len("/Parent"):
                raise EngineFailure(
                    FailureKind.FORMAT, f"field path exceeds its bound at {path[:160]}"
                )
            path += "/Parent"
            field = field.Parent
        raise EngineFailure(FailureKind.FORMAT, f"excessive {path}/Parent depth")


def _state_bytes(name, path):
    if name is None:
        return None
    if isinstance(name, pikepdf.Name) and (raw := _name_bytes(name)):
        return raw
    raise EngineFailure(FailureKind.FORMAT, f"invalid button state at {path}")


def _has_state_stream(normal, name):
    # A Name lookup uses the original bytes, including non-UTF-8 names.
    return isinstance(normal, pikepdf.Dictionary) and isinstance(normal.get(name), pikepdf.Stream)


def _check_button_appearances(field, lost, path):
    """Prove displayability and, for radios, the original selected /Kids slot."""
    flags = _inherited(field, "/Ff")
    if type(flags) is int and flags & 65536:  # Pushbutton.
        return
    radio = type(flags) is int and bool(flags & 32768)
    value = _inherited(field, "/V")
    raw = _state_bytes(value, path + "/V")
    shown = value is None
    selected = None
    for i, widget in enumerate(field.Kids):
        if i in lost and not radio:
            continue
        at = f"{path}/Kids[{i}]/AS"
        state = widget.get("/AS")
        current = _state_bytes(state, at)
        ap = widget.get("/AP")
        normal = ap.get("/N") if isinstance(ap, pikepdf.Dictionary) else None
        if i not in lost:
            if state is not None and not _has_state_stream(normal, state):
                raise EngineFailure(FailureKind.FORMAT, f"{at} has no /AP/N stream")
            if not shown and _has_state_stream(normal, value):
                shown = True
        if not radio:
            continue
        # A shared on-name does not transfer the deleted kid's /Opt
        # entry to its neighbour. Even without /V an on /AS selects it.
        if current is None:
            if raw not in (None, b"Off") and _has_state_stream(normal, value):
                raise EngineFailure(FailureKind.FORMAT, f"ambiguous {path}/V at missing {at}")
        elif current != b"Off":
            if i in lost or selected is not None or (raw is not None and raw != current):
                raise EngineFailure(FailureKind.FORMAT, f"lost or ambiguous {path}/V at {at}")
            selected = i
    if not shown:
        raise EngineFailure(FailureKind.FORMAT, f"{path}/V has no remaining /AP/N stream")
    if radio and raw not in (None, b"Off") and selected is None:
        raise EngineFailure(FailureKind.FORMAT, f"{path}/V has no selected radio widget")


def _selection_forms(pdf, slots, scan):
    """Prune bottom up, using the same node order and links as fields()."""
    form = pdf.Root.get("/AcroForm")
    result = FormSelection(widgets=tuple(slots))
    if not slots or not isinstance(form, pikepdf.Dictionary):
        return result
    tree = _field_tree(pdf, _Kept())
    wanted = {ref for _, _, ref, _ in slots if ref is not None}
    refs = [(n.entry.object_number, n.entry.generation) for n in tree.nodes]
    if not wanted.intersection(refs):
        # The old ownership walk still rejects a field claiming a widget
        # through a shared holder or a nonreciprocal /Parent.
        return result
    listed = set(refs)
    for page, slot, ref, _ in slots:
        if ref not in listed:
            raise EngineFailure(FailureKind.FORMAT, f"unlisted page {page}/Annots[{slot}]/Parent")
    root = "/AcroForm/Fields"
    if tree.invalid or tree.cut or tree.kids_loop:
        raise EngineFailure(FailureKind.FORMAT, f"invalid {root}")
    nodes = tree.nodes
    paths = {}
    for i, index in enumerate(tree.roots):
        paths[index] = f"{root}[{i}]"
    for index, node in enumerate(nodes):
        path = paths[index]
        if node.reached_twice or not node.parent_matches or node.entry.kids_invalid:
            raise EngineFailure(FailureKind.FORMAT, f"ambiguous field at {path}")
        for i, kid in enumerate(node.kids):
            if kid is None:
                raise EngineFailure(FailureKind.FORMAT, f"invalid {path}/Kids[{i}]")
            paths[kid] = f"{path}/Kids[{i}]"

    dropped = set()
    cuts = []
    removed = {}
    reduced = {}
    for index in reversed(range(len(nodes))):
        node = nodes[index]
        ref = refs[index]
        path = paths[index]
        is_field = node.parent is None or b"T" in node.entry.entries or node.entry.kids
        if ref in wanted:
            if not node.entry.subtype_widget or node.kids:
                raise EngineFailure(FailureKind.FORMAT, f"ambiguous widget at {path}")
            dropped.add(index)
            if not is_field:
                continue
        else:
            lost = tuple(i for i, kid in enumerate(node.kids) if kid in dropped)
            if not lost:
                continue
            if ref[0] is None or node.entry.subtype_widget:
                raise EngineFailure(FailureKind.FORMAT, f"ambiguous owner at {path}")
            widget_kids = [
                nodes[k].entry.subtype_widget and b"T" not in nodes[k].entry.entries
                for k in node.kids
            ]
            if any(widget_kids) and not all(widget_kids):
                raise EngineFailure(FailureKind.FORMAT, f"mixed {path}/Kids")
            cuts.append(FormCut(ref, "/Kids", lost))
            if len(lost) == len(node.kids):
                dropped.add(index)
            elif not any(widget_kids):
                continue
            else:
                field = pdf.get_object(ref)
                _, name = scan.field_names(field, path)
                reduced[index] = ref, name, len(node.kids) - len(lost)
                # Button exports are paired with kid slots. Choice options
                # are properties of the field and stay intact.
                if _subtype_is(_inherited(field, "/FT"), b"Btn"):
                    _check_button_appearances(field, set(lost), path)
                    opt = _inherited(field, "/Opt")
                    if opt is not None:
                        if (
                            "/Opt" not in field
                            or not isinstance(opt, pikepdf.Array)
                            or len(opt) != len(node.kids)
                            or not all(isinstance(item, pikepdf.String) for item in opt)
                        ):
                            raise EngineFailure(FailureKind.FORMAT, f"unproved {path}/Opt")
                        cuts.append(FormCut(ref, "/Opt", lost))
                continue
        raw, name = scan.field_names(pdf.get_object(ref), path)
        removed[index] = ref, raw, name

    roots = tuple(i for i, index in enumerate(tree.roots) if index in dropped)
    if roots:
        cuts.append(FormCut(None, "/Fields", roots))
    order = form.get("/CO")
    calculation = []
    if order is not None:
        if not isinstance(order, pikepdf.Array):
            raise EngineFailure(FailureKind.FORMAT, "invalid /AcroForm/CO")
        names = {ref: name for ref, _, name in removed.values()}
        positions = []
        for i, item in enumerate(order):
            if isinstance(item, pikepdf.Dictionary) and item.objgen in names:
                positions.append(i)
                calculation.append(names[item.objgen])
        if positions:
            cuts.append(FormCut(None, "/CO", tuple(positions)))
    return FormSelection(
        tuple(cuts),
        tuple(slots),
        tuple(reversed(removed.values())),
        tuple(reversed(reduced.values())),
        tuple(calculation),
    )


def _form_edges(pdf, pages, forms):
    """Only these incoming edges may reach a deletion or a rewritten array.

    A direct array is identified by its slot in the nearest indirect
    holder. Protect an indirect array itself as well as each cut slot.
    """
    form = pdf.Root.get("/AcroForm")
    edges = {}
    if forms.cuts and form.is_indirect:
        edges[form.objgen] = {(pdf.Root.objgen, "/AcroForm")}
    removed = {ref for ref, _, _ in forms.removed}
    for cut in forms.cuts:
        owner = pdf.get_object(cut.owner) if cut.owner else form
        base = (owner.objgen,) if owner.is_indirect else (pdf.Root.objgen, "/AcroForm")
        location = (*base, cut.key)
        array = owner[cut.key]
        if array.is_indirect:
            if array.objgen in edges:
                raise EngineFailure(FailureKind.FORMAT, f"shared /AcroForm{cut.key}")
            edges[array.objgen] = {location}
            location = (array.objgen,)
        if cut.key == "/Opt":
            continue
        for i in cut.indices:
            ref = array[i].objgen
            edges.setdefault(ref, set()).add((*location, f"[{i}]"))
            if cut.owner in removed:
                edges.setdefault(cut.owner, set()).add((ref, "/Parent"))
    # The discarded page itself may refer to a deleted widget through
    # its exact /Annots slot. Check other edges even on that page, e.g.
    # a ResetForm action on a link that is also being discarded.
    holders = {}
    for page, slot, ref, _ in forms.widgets:
        if page not in holders:
            location = (pages[page], "/Annots")
            array = pdf.get_object(pages[page]).Annots
            if array.is_indirect:
                if array.objgen in edges:
                    (owner,) = edges[array.objgen]
                    key = owner[-1]
                    other = "/AcroForm" + key if key in ("/CO", "/Fields") else key
                    raise EngineFailure(
                        FailureKind.FORMAT, f"page {page}/Annots shared with {other}"
                    )
                edges[array.objgen] = {location}
                location = (array.objgen,)
            holders[page] = location
        # A direct widget can only be shared through its holder. An
        # unlisted indirect widget has no authorised tree slots.
        if forms.cuts and ref not in edges:
            raise EngineFailure(FailureKind.FORMAT, f"unproved page {page}/Annots[{slot}]")
        if ref is not None:
            edges.setdefault(ref, set()).add((*holders[page], f"[{slot}]"))
    return edges


def _project_forms(pdf, forms):
    """Derive expected arrays by identity, independently of the slot writer."""
    if not forms.cuts:
        return
    gone = {ref for ref, _, _ in forms.removed}
    gone.update(ref for _, _, ref, _ in forms.widgets)
    # Project /Opt while the original /Kids still identifies its entries.
    for cut in sorted(forms.cuts, key=lambda cut: cut.key != "/Opt"):
        owner = pdf.get_object(cut.owner) if cut.owner else pdf.Root.AcroForm
        values = owner[cut.key]
        refs = owner.Kids if cut.key == "/Opt" else values
        retained = pikepdf.Array()
        for i, item in enumerate(refs):
            if _bookmark_ref(item) not in gone:
                retained.append(values[i])
        owner[cut.key] = retained


def _select_forms(pdf, forms):
    for cut in forms.cuts:
        field = pdf.get_object(cut.owner) if cut.owner else pdf.Root.AcroForm
        array = field[cut.key]
        lost = set(cut.indices)
        field[cut.key] = pikepdf.Array(item for i, item in enumerate(array) if i not in lost)


def _selection_exclusions(pdf, pages, plan, decode=None):
    kept = {pages[i] for i in plan.order}
    omitted = set(pages) - kept
    blocked = set()
    scan = _AnnotationScan(decode)
    identities = set()
    slots = []
    for i, ref in enumerate(pages):
        if ref not in omitted:
            continue
        path = f"page {i}/Annots"
        array = pdf.get_object(ref).get("/Annots")
        if array is None:
            continue
        if not isinstance(array, pikepdf.Array):
            raise EngineFailure(FailureKind.FORMAT, f"invalid {path}")
        # Direct values can be shared only through a containing indirect
        # object. The page already owns a direct array. Protect an indirect
        # array in its own right, even if it has no indirect children.
        if array.is_indirect:
            if array.objgen in blocked:
                raise EngineFailure(FailureKind.FORMAT, f"shared {path}")
            blocked.add(array.objgen)
        for slot, item in enumerate(array):
            if isinstance(item, pikepdf.Dictionary) and item.is_indirect:
                if item.objgen in blocked:
                    if _subtype_is(item.get("/Subtype"), b"Widget"):
                        raise EngineFailure(FailureKind.FORMAT, f"shared widget at {path}[{slot}]")
                    continue
                blocked.add(item.objgen)
            keys = scan.identity(item, f"{path}[{slot}]")
            if decode is not None:
                identities.update(keys)
                if keys[0].subtype == b"Widget":
                    if "/P" in item and _bookmark_ref(item.P) != ref:
                        raise EngineFailure(FailureKind.FORMAT, f"invalid {path}[{slot}]/P")
                    slots.append((i, slot, _bookmark_ref(item), keys[1].field_name))
    forms = _selection_forms(pdf, slots, scan) if decode is not None else plan.forms
    # For a proven form every removed widget has a reciprocal chain to
    # a root. Only the pruned ancestors are lost, including when a kept
    # ancestor did not itself need a /Kids edit. Unlisted widgets retain
    # the original blanket protection for their unproved owner chain.
    owners = set() if forms.cuts else scan.owners
    return kept, omitted, blocked, owners, frozenset(identities), forms


def _preflight_selection(pdf, pages, plan, decode):
    """Bound the untouched graph, then check it against the actual losses."""
    root = pdf.Root
    isolated = set()
    allowed = set()
    if plan.bookmarks:
        # A sibling /Next is also an action /Next if *any* owner in this
        # outline is used as an action. Prove the only outside edge is
        # the catalog's /Outlines, even for items keeping their targets.
        items = _outline_items(root, pages)
        tree = root.Outlines.objgen
        isolated = {tree, *(item.ref for item in items)}
        allowed.add((root.objgen, "/Outlines", tree))
        for ref in isolated:
            owner = pdf.get_object(ref)
            keys = (
                ("/First", "/Last")
                if ref == tree
                else ("/First", "/Last", "/Parent", "/Prev", "/Next")
            )
            for key in keys:
                if (target := _bookmark_ref(owner.get(key))) in isolated:
                    allowed.add((ref, key, target))
    _check_page_references(pdf, set(pages), isolated=isolated, allowed=allowed)
    form = root.get("/AcroForm")
    if isinstance(form, pikepdf.Dictionary) and "/XFA" in form:
        raise EngineFailure(FailureKind.FORMAT, "unsupported /AcroForm/XFA")
    kept, omitted, blocked, owners, identities, forms = _selection_exclusions(
        pdf, pages, plan, decode
    )
    if forms.widgets:
        _check_page_references(
            pdf,
            set(pages),
            form_edges=_form_edges(pdf, pages, forms),
            retained_pages=kept,
            forms=forms,
            decode=decode if forms.cuts else None,
        )
    if blocked or owners:
        # Only the widgets proved above may also occur in the field tree.
        protected = blocked
        if forms.cuts:
            protected = blocked - {ref for _, _, ref, _ in forms.widgets}
        _check_page_references(pdf, set(pages), protected, owners=owners, terminals=omitted)
        blocked.update(ref for ref, _, _ in forms.removed)
        _project_forms(pdf, forms)
    _selection_labels(root, len(pages))
    if plan.names:
        lost = set(plan.names)
        entries = []
        if error := _Targets(root, pages)._collect(entries=entries):
            raise EngineFailure(FailureKind.FORMAT, f"/Names/Dests: {error}")
        for key, value in root.get("/Dests", {}).items():
            if _key_bytes(key) in lost and isinstance(value, pikepdf.Dictionary):
                _only_keys(value, {"/D"}, f"/Dests{key}")
        for i, (key, value) in enumerate(entries):
            if bytes(key) in lost and isinstance(value, pikepdf.Dictionary):
                _only_keys(value, {"/D"}, f"/Names/Dests/Names[{2 * i + 1}]")
    if plan.opening:
        _check_discarded_action(root.OpenAction, "/OpenAction")
    for ref in plan.bookmarks:
        _check_discarded_action(pdf.get_object(ref).get("/A"), f"/Outlines[{ref[0]}]/A")
    _check_page_references(
        pdf,
        kept,
        omitted | blocked,
        set(plan.names),
        owners,
        terminals=kept,
        cleared=set(plan.bookmarks),
        extras=_selection_entries(pdf, pages, plan, forms),
    )
    return identities, forms


def _selection_entries(pdf, pages, plan, forms):
    """Expose the original edges other than proved structural and target slots."""
    if forms.cuts:
        # Keep checking all other keys on discarded dictionaries. The
        # original /Kids edges were checked before the form projection.
        discarded = {ref: f"/AcroForm/Fields object {ref[0]}" for ref, _, _ in forms.removed}
        discarded.update(
            {ref: f"page {page}/Annots[{slot}]" for page, slot, ref, _ in forms.widgets}
        )
        for ref, path in discarded.items():
            value = pikepdf.Dictionary(pdf.get_object(ref))
            if "/Parent" in value:
                del value.Parent
            if _subtype_is(value.get("/Subtype"), b"Widget") and "/P" in value:
                del value.P
            yield path, value

    for node, path in _page_tree_nodes(pdf.Root.Pages, pages):
        # Even shadowed resources disappear when the tree is flattened.
        # Check each at its original path, including on omitted branches.
        if path != "/Pages":
            _only_keys(node, {"/Type", "/Count", "/Kids", "/Parent", *_INHERITED_KEYS}, path)
        if not _subtype_is(node.get("/Type"), b"Pages"):
            raise EngineFailure(FailureKind.FORMAT, f"invalid {path}/Type")
        if type(node.get("/Count")) is not int or node.Count < 0:
            raise EngineFailure(FailureKind.FORMAT, f"invalid {path}/Count")
        if "/Rotate" in node and (_integer(node.Rotate) is None or node.Rotate % 90):
            raise EngineFailure(FailureKind.FORMAT, f"invalid {path}/Rotate")
        for key in ("/MediaBox", "/CropBox"):
            if key in node and _edit_box(node[key]) is None:
                raise EngineFailure(FailureKind.FORMAT, f"invalid {path}{key}")
        if "/Resources" in node and not isinstance(node.Resources, pikepdf.Dictionary):
            raise EngineFailure(FailureKind.FORMAT, f"invalid {path}/Resources")
        values = pikepdf.Dictionary(node)
        del values.Kids
        if "/Parent" in values:
            del values.Parent
        yield path, values

    dropped = _link_slots(plan.links)
    for old in plan.order:
        page = pikepdf.Dictionary(pdf.get_object(pages[old]))
        if not _subtype_is(page.get("/Type"), b"Page"):
            raise EngineFailure(FailureKind.FORMAT, f"invalid page {old}/Type")
        # This direct dictionary represents the leaf's entries. Its
        # identity and structural links are checked on the actual tree.
        del page.Type
        del page.Parent
        if old in dropped:
            annots = pikepdf.Array(page.Annots)
            for slot in dropped[old]:
                path = f"page {old}/Annots[{slot}]"
                link = pikepdf.Dictionary(annots[slot])
                _check_discarded_action(link.get("/A"), path + "/A")
                del link["/A" if "/A" in link else "/Dest"]
                annots[slot] = link
            page.Annots = annots
        yield f"page {old}", page

    trailer = pikepdf.Dictionary(pdf.trailer)
    del trailer.Root
    yield "trailer", trailer
    yield from _catalog_entries(pdf.Root, pages, plan)


def _select_navigation(pdf, pages, plan):
    root = pdf.Root
    for ref in plan.bookmarks:
        item = pdf.get_object(ref)
        if "/A" in item:
            del item.A
        else:
            del item.Dest
    if plan.opening:
        del root.OpenAction
    _select_destinations(root, pages, set(plan.names))
    _select_labels(root, len(pages), plan.order)


class _SelectionGraph(_FormResources):
    """Check all kept page entries, the outline and the other catalog data.

    Retain the graph comparison across the whole selection. A link array
    or bookmark can have aliases outside the place being changed.
    """

    def outline(self, pdf, pages, plan):
        # Compare the proven topology by pre-order position. Project the
        # target loss only on each item's own dictionary, never by filtering
        # entries throughout the graph based on their object numbers.
        items = _outline_items(pdf.Root, pages)
        if not items:
            return
        tree = pdf.Root.Outlines
        cleared = set(plan.bookmarks)
        self.seen[tree.objgen] = len(self.seen)
        for item in items:
            self.seen[item.ref] = len(self.seen)
        self.add(pikepdf.Dictionary(tree))
        for item in items:
            value = pikepdf.Dictionary(pdf.get_object(item.ref))
            if item.ref in cleared:
                del value["/A" if "/A" in value else "/Dest"]
            self.add(value)

    def catalog(self, root, pages, plan):
        for _, value in _catalog_entries(root, pages, plan):
            self.add(value)


def _catalog_entries(root, pages, plan):
    # The number tree is checked through the labels of each kept page.
    # Compare both destination stores as exact retained key/value pairs,
    # independent of the rebuilt tree shape and any page renumbering.
    catalog = pikepdf.Dictionary(root)
    for key in ("/Pages", "/PageLabels", "/Dests", "/Names"):
        if key in catalog:
            del catalog[key]
    if plan.opening:
        del catalog.OpenAction
    yield "trailer/Root", catalog
    names = pikepdf.Dictionary(root.get("/Names", pikepdf.Dictionary()))
    if "/Dests" in names:
        del names.Dests
    yield "trailer/Root/Names", names
    lost = set(plan.names)
    legacy = pikepdf.Dictionary(root.get("/Dests", pikepdf.Dictionary()))
    for key in list(legacy.keys()):
        if _key_bytes(key) in lost:
            del legacy[key]
    yield "trailer/Root/Dests", legacy
    entries = []
    if error := _Targets(root, pages)._collect(entries=entries):
        raise EngineFailure(FailureKind.FORMAT, f"/Names/Dests: {error}")
    for i, (key, value) in enumerate(entries):
        if bytes(key) not in lost:
            yield f"trailer/Root/Names/Dests/Names[{2 * i}]", key
            yield f"trailer/Root/Names/Dests/Names[{2 * i + 1}]", value


def _reference_children(obj, catalog):
    if isinstance(obj, pikepdf.Array):
        for i in range(len(obj)):
            yield f"[{i}]", obj[i]
    elif obj.is_indirect and obj.objgen == catalog:
        # Prefer page-tree paths to detours through destinations or /P.
        yield "/Pages", obj.Pages
        yield from ((key, value) for key, value in obj.items() if key != "/Pages")
    else:
        yield from obj.items()


def _widget_name(obj):
    if not isinstance(obj, pikepdf.Dictionary):
        return False
    subtype = obj.get("/Subtype")
    return isinstance(subtype, pikepdf.Name) and _name_bytes(subtype) == b"Widget"


class _PageAnnots(NamedTuple):
    ref: tuple[int, int]
    retained: bool


class _NameMap(NamedTuple):
    value_role: str


class _FieldKids(NamedTuple):
    # Including the owner in the visit key makes an aliased indirect
    # array prove its child links separately for every owner.
    owner: tuple[int, int]
    listed: bool


def _field_operand(action, step, obj):
    if step == "/Fields":
        return True
    if step != "/F":
        return False
    kind = action.get("/S")
    if _subtype_is(kind, b"ResetForm"):
        return True
    if not _subtype_is(kind, b"SubmitForm"):
        return False
    # SubmitForm normally uses /F for its file specification. A filename
    # is not a field name. Do not excuse a field-shaped dictionary here.
    if isinstance(obj, pikepdf.String):
        return False
    if isinstance(obj, pikepdf.Dictionary) and not any(
        key in obj for key in ("/T", "/FT", "/Kids", "/Parent")
    ):
        return not any(key in obj for key in ("/F", "/UF", "/DOS", "/Mac", "/Unix"))
    return True


def _declares_action(obj):
    # Additional scrutiny for explicit actions outside standard slots.
    # This never assigns a structural role or suppresses a slot check.
    return isinstance(obj, pikepdf.Dictionary) and _subtype_is(obj.get("/Type"), b"Action")


def _selection_role(source, role, step, obj, scan, path, catalog, pages, retained):
    """Get the incoming role from the slot. Check it before deduplication."""
    if isinstance(role, _FieldKids):
        if (
            not isinstance(obj, pikepdf.Dictionary)
            or _bookmark_ref(obj.get("/Parent")) != role.owner
        ):
            raise EngineFailure(
                FailureKind.FORMAT,
                f"{path}/Parent: cannot exclude a removed field without a reciprocal link",
            )
        if _widget_name(obj) and "/T" not in obj and "/Kids" not in obj:
            return "widget"
        if role.listed and obj.is_indirect and ("/T" in obj or "/Kids" in obj):
            scan.listed_fields.add(obj.objgen)
        return "listed-field" if role.listed else "field"
    if role == "roots":
        if not isinstance(obj, pikepdf.Dictionary) or "/Parent" in obj:
            raise EngineFailure(FailureKind.FORMAT, f"unproved field root at {path}")
        if obj.is_indirect:
            scan.listed_fields.add(obj.objgen)
        return "listed-field"
    if isinstance(role, _PageAnnots):
        scan.annotation(obj, role, step, path)
        return "widget" if _widget_name(obj) else "annotation"
    if role == "calculation":
        if _bookmark_ref(obj) is None:
            raise EngineFailure(FailureKind.FORMAT, f"{path} is not a listed field")
        return "calculation-field"
    if role == "additional":
        return "action"
    if role in ("targets", "hide-targets"):
        return scan.action_target(obj, path, hide=role == "hide-targets")

    # A user name is never a structural key. Still visit each value
    # according to its containing map, even through indirect aliases.
    if isinstance(role, _NameMap):
        return role.value_role
    if role == "resources":
        return _NameMap("resource") if isinstance(obj, pikepdf.Dictionary) else None
    if role == "appearances":
        if step in ("/N", "/R", "/D"):
            return _NameMap("appearance") if isinstance(obj, pikepdf.Dictionary) else "appearance"
        return None
    if role == "name-tree":
        return {"/Kids": "name-branches", "/Names": "name-pairs"}.get(step)
    if role == "name-branches":
        return "name-tree"
    if role == "name-pairs":
        return "named-value" if int(step[1:-1]) % 2 else None
    if step in ("/AcroForm", "/Dests", "/Names") and source.objgen == catalog:
        if step == "/AcroForm":
            return "acroform"
        return _NameMap("named-value" if step == "/Dests" else "name-tree")
    if role == "acroform":
        if step == "/Fields":
            return "roots"
        if step == "/CO":
            return "calculation"
    if step == "/Annots" and source.objgen in pages:
        return _PageAnnots(source.objgen, source.objgen in retained)
    if role == "resource" and step == "/CharProcs":
        return _NameMap("char-procedure")
    if step in ("/Resources", "/DR"):
        return "resources"
    if step == "/AP":
        return "appearances"

    action = role == "action" or _declares_action(source)
    if action and (
        _field_operand(source, step, obj)
        or (step == "/T" and _subtype_is(source.get("/S"), b"Hide"))
    ):
        if isinstance(obj, pikepdf.Array):
            return "hide-targets" if step == "/T" else "targets"
        return scan.action_target(obj, path, hide=step == "/T")
    elif step == "/AA":
        return "additional"
    elif (
        step == "/A"
        or (step == "/OpenAction" and not isinstance(obj, pikepdf.Array))
        or (action and (step == "/Next" or isinstance(source, pikepdf.Array)))
    ):
        return "action"
    elif step == "/Kids" and (
        role in ("field", "listed-field") or "/FT" in source or "/T" in source
    ):
        if not isinstance(obj, pikepdf.Array):
            raise EngineFailure(FailureKind.FORMAT, f"invalid field children at {path}")
        return _FieldKids(source.objgen, role == "listed-field")
    return None


def _check_page_references(
    pdf,
    kept,
    excluded=(),
    removed_names=(),
    owners=(),
    *,
    removed_annotations=(),
    forms=None,
    form_edges=None,
    retained_pages=None,
    decode=None,
    terminals=(),
    isolated=(),
    allowed=(),
    cleared=(),
    extras=None,
):
    """Walk every trailer edge, including array slots and stream keys.

    Charge the size of each container before expanding it. Only indirect
    objects can form cycles. Retain the path of the first visit.
    """
    budget = 1_000_000
    # Terminal objects still have their incoming identities checked.
    # Only descent into their children is suppressed.
    seen = set(terminals)
    # A reduction changes the tree too. Only the script refusal depends
    # on loss of a whole field, independently of target validation.
    validate_forms = forms is not None and bool(forms.cuts)
    if retained_pages is None:
        retained_pages = kept
    removed_fields = (
        {name for _, raw, text in forms.removed for name in (raw, text)}
        if validate_forms
        else set()
    )
    if removed_fields:
        names = pdf.Root.get("/Names")
        if isinstance(names, pikepdf.Dictionary) and "/JavaScript" in names:
            raise EngineFailure(FailureKind.FORMAT, "removed field with /Names/JavaScript")
    scan = _AnnotationScan(decode, removed_fields) if decode is not None else None
    owner_path = None
    catalog = pdf.Root.objgen
    roots = iter([("trailer", pdf.trailer)]) if extras is None else extras
    stack = [("", None, roots, (), None)]
    while stack:
        parent, source, children, holder, role = stack[-1]
        try:
            step, obj = next(children)
        except StopIteration:
            stack.pop()
            continue
        if len(step) > 8192 - len(parent):
            raise EngineFailure(
                FailureKind.FORMAT, f"page reference path exceeds its bound at {parent[:160]}"
            )
        path = parent + step
        # Only the source deletion check can omit these slots, after
        # proving isolation on the unfiltered graph.
        if cleared and step in ("/A", "/Dest") and source.objgen in cleared:
            continue
        if (
            removed_names
            and not isinstance(role, _NameMap)
            and (step == "/Dest" or (step == "/D" and _subtype_is(source.get("/S"), b"GoTo")))
        ):
            if isinstance(obj, pikepdf.Name):
                name = _name_bytes(obj)
            elif isinstance(obj, pikepdf.String):
                name = bytes(obj)
            else:
                name = None
            if name in removed_names:
                raise EngineFailure(FailureKind.FORMAT, f"{path} names a removed destination")
        child_role = None
        if validate_forms:
            child_role = _selection_role(
                source, role, step, obj, scan, path, catalog, kept, retained_pages
            )
        if not isinstance(obj, (pikepdf.Stream, pikepdf.Dictionary, pikepdf.Array)):
            continue
        if validate_forms:
            scan.check_role(obj, child_role, path)
        location = (*holder, step) if form_edges else ()
        if obj.is_indirect:
            if form_edges and obj.objgen in form_edges and location not in form_edges[obj.objgen]:
                if (catalog, "/AcroForm") in form_edges[obj.objgen]:
                    _AnnotationScan.conflict("trailer/Root/AcroForm", path)
                raise EngineFailure(
                    FailureKind.FORMAT, f"{path} aliases a removed field, widget or form array"
                )
            location = (obj.objgen,)
            if obj.objgen in isolated and (
                source is None or (source.objgen, step, obj.objgen) not in allowed
            ):
                raise EngineFailure(
                    FailureKind.FORMAT, f"{path} aliases an outline losing a target"
                )
            if obj.objgen in excluded:
                raise EngineFailure(
                    FailureKind.FORMAT,
                    f"{path} refers to a removed page, annotation array or annotation",
                )
            if obj.objgen in owners and owner_path is None:
                # Prefer the exact /Kids slot if the walk reaches it.
                owner_path = path
            identity = (obj.objgen, type(child_role), child_role) if child_role else obj.objgen
            if identity in seen:
                continue
            seen.add(identity)
        if isinstance(obj, pikepdf.Stream):
            obj = obj.stream_dict
        budget -= len(obj)
        if budget < 0 or len(stack) > 257:
            raise EngineFailure(
                FailureKind.FORMAT, f"page reference walk exceeds its bound at {parent}"
            )
        stack.append((path, obj, _reference_children(obj, catalog), location, child_role))
        if isinstance(obj, pikepdf.Array) or isinstance(child_role, _NameMap):
            continue
        if (
            removed_fields
            and (child_role in ("action", "additional") or _declares_action(obj))
            and ("/JS" in obj or _subtype_is(obj.get("/S"), b"JavaScript"))
        ):
            key = "/JS" if "/JS" in obj else "/S"
            raise EngineFailure(FailureKind.FORMAT, f"removed field with JavaScript at {path}{key}")
        if _subtype_is(obj.get("/Type"), b"Page") and obj.objgen not in kept:
            raise EngineFailure(
                FailureKind.FORMAT, f"{path} refers to a page outside the page tree"
            )
        # On the original graph the removed objects are present by
        # design. The content scan below belongs to the reopened copy.
        if form_edges:
            continue
        if validate_forms and not _subtype_is(obj.get("/Subtype"), b"Widget"):
            # A Hide action's /T is a target, unless the dictionary also
            # has a field role. A stray /Subtype cannot hide inherited /FT.
            hide = child_role == "action" and _subtype_is(obj.get("/S"), b"Hide")
            if (
                "/FT" in obj
                or child_role in ("field", "listed-field")
                or ("/T" in obj and "/Kids" in obj)
            ):
                scan.field_names(obj, path)
            elif "/T" in obj and ("/Parent" in obj or (not hide and "/Subtype" not in obj)):
                scan.field_names(obj, path, require_type="/Subtype" in obj or hide)
        if scan is not None and "/Subtype" in obj:
            if removed_annotations and "/Rect" in obj:
                if any(key in removed_annotations for key in scan.identity(obj, path)):
                    raise EngineFailure(
                        FailureKind.FORMAT, f"{path} matches an annotation on a removed page"
                    )
            elif _subtype_is(obj.get("/Subtype"), b"Widget"):
                # Validate output names even without a rectangle or a
                # removed annotation to compare against.
                scan.charge(len(b"Widget"), path)
                scan.field_names(obj, path)
    if validate_forms:
        scan.finish_roles()
    if owner_path is not None:
        raise EngineFailure(FailureKind.FORMAT, f"{owner_path} owns a widget on a removed page")


def _edit_box(value) -> ExactBox | None:
    """Retain the written numeric bounds, including decimals between adjacent floats."""
    if not isinstance(value, pikepdf.Array) or len(value) != 4:
        return None
    if not all(type(v) in (int, Decimal) for v in value):
        return None
    x0, y0, x1, y1 = map(Decimal, value)
    return x0, y0, x1, y1


def _check_page_tree(root, pages):
    for _ in _page_tree_nodes(root, pages):
        pass


def _page_tree_nodes(root, pages):
    """Prove the ancestry used for inheritance, independently of /Parent."""
    if not isinstance(root, pikepdf.Dictionary) or not root.is_indirect or "/Parent" in root:
        raise EngineFailure(FailureKind.FORMAT, "invalid /Pages root or root /Parent")
    seen = {root.objgen}
    remaining = 1_000_000
    leaves = 0
    stack = [(root, "/Pages", 0)]
    while stack:
        node, path, i = stack.pop()
        kids = node.get("/Kids")
        if not isinstance(kids, pikepdf.Array):
            raise EngineFailure(FailureKind.FORMAT, f"invalid {path}/Kids")
        if i == 0:
            remaining -= len(kids)
            if remaining < 0 or len(stack) > 256:
                raise EngineFailure(FailureKind.FORMAT, f"page tree exceeds its bound at {path}")
            yield node, path
        if i == len(kids):
            continue
        stack.append((node, path, i + 1))
        kid = kids[i]
        at = f"{path}/Kids[{i}]"
        if not isinstance(kid, pikepdf.Dictionary) or not kid.is_indirect or kid.objgen in seen:
            raise EngineFailure(FailureKind.FORMAT, f"invalid or repeated page object at {at}")
        seen.add(kid.objgen)
        parent = kid.get("/Parent")
        if not isinstance(parent, pikepdf.Dictionary) or parent.objgen != node.objgen:
            raise EngineFailure(FailureKind.FORMAT, f"inconsistent {at}/Parent")
        if "/Kids" in kid:
            stack.append((kid, at, 0))
        else:
            if leaves >= len(pages) or pages[leaves] != kid.objgen:
                raise EngineFailure(FailureKind.FORMAT, f"wrong page identity at {at}")
            leaves += 1
    if leaves != len(pages):
        raise EngineFailure(FailureKind.FORMAT, "inconsistent page tree count")
