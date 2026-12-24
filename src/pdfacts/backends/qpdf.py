"""QPDF backend: object access, rewrite and decryption.

The only module allowed to import pikepdf.
"""

from __future__ import annotations

import io
import json
import math
import re
import sys
import warnings
import zlib
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from decimal import Decimal
from types import MappingProxyType
from typing import NamedTuple

import pikepdf

from pdfacts.backends.closing import close_each
from pdfacts.backends.content_text import ALPHAS, TextMachine, TextUnread, TooMany
from pdfacts.backends.fonts import Font, FontEntries, FontInvalid, FontNotRead, font_of
from pdfacts.backends.protocols import (
    Action,
    ActionPlace,
    ActionScript,
    ActionTrigger,
    ActiveContent,
    AnnotationAppearance,
    AnnotationEntry,
    Box,
    ColoursUsed,
    Components,
    ContentsForm,
    ContentStreamLength,
    ContentText,
    CryptFilterEntry,
    DecryptedBytes,
    DecryptedOtherwise,
    EmbeddedFile,
    EncryptionEntries,
    EngineFailure,
    FailureKind,
    FieldEntry,
    FieldNode,
    FieldTree,
    FileStructure,
    KidEntry,
    Kids,
    ObjectCounts,
    OtherAnnotation,
    PageAnnotations,
    PageContents,
    PageObject,
    Painted,
    QuietAnnotation,
    RecoveredBytes,
    SelectedAppearance,
    StateKeys,
    WalkedPath,
    WidgetEntry,
    Written,
)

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
    ) -> None:
        # Use open(); this takes documents that are already open.
        self._walked = walked
        self._unwalked = unwalked
        self._sources = sources
        # The page objects as QPDF found them, read once: pikepdf takes time
        # in proportion to the page count for each access to its page list.
        self._pages = pages
        self._pages_as_written = pages_as_written
        self._objects_as_written = objects_as_written
        self._cross_reference = cross_reference
        # Plain data kept so that shared objects convert once (issue #36).
        self._kept = _Kept()
        self._warnings: list[str] = []
        # The same warnings as a set: a damaged file can give tens of thousands.
        self._known_warnings: set[str] = set()
        # The numbers of the compressed objects, read once (parsed_streams).
        self._compressed_objects: frozenset[int] | None = None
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
        # One more for the annotations, so that neither spends the views of the
        # other. A name QPDF warns of and keeps is no reason to doubt a value.
        self._annotation_view = _QuietView(data, password, _loses_a_value)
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
                as_written, table, objects_as_written = _prepared(unwalked)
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
        )

    def page_count(self) -> int:
        """The number of pages QPDF found."""
        self._check_open()
        return len(self._pages)

    def object_count(self) -> int | None:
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
        return any(_loses_a_value(message) for message in self.warnings())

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
            for position, item in enumerate(annots):
                entry = _annotation_entry(position, item)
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
            for position, item in enumerate(annots):
                entry = _annotation_entry(position, item)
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

    def field_tree(self) -> FieldTree | None:
        """The document's field tree from /AcroForm /Fields; None without /AcroForm."""
        self._check_open()
        if self._kept.tree_walked:
            return self._kept.tree
        with _translated():
            tree = _field_tree(self._unwalked, self._kept)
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
            user_unit, user_unit_invalid = _user_unit(page.get("/UserUnit"))
            return PageObject(
                object_number=int(objgen[0]),
                generation=int(objgen[1]),
                media_box=_box(_inherited(page, "/MediaBox")),
                crop_box=_box(_inherited(page, "/CropBox")),
                rotate=_integer(_inherited(page, "/Rotate")),
                user_unit=user_unit,
                user_unit_invalid=user_unit_invalid,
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
        if any(not _countable(message) for message in warnings):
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
        if any(not _countable(message) for message in warnings):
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
        (_selected_appearance). Where QPDF's parser has warned that it
        mis-read an object of the file (_misread), the selection is undecided
        and uses_pattern unknown: QPDF's view of the annotation is not the
        file's (measured, the review of the G2 draft, 2026-10-01).
        """
        self._check_open()
        objgen = self._annotated_page(index)
        with _translated():
            page = self._unwalked.get_object(objgen)
            annots = page.get("/Annots")
            if not isinstance(annots, pikepdf.Array):
                return ()
            resources = _inherited(page, "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            self.warnings()
            out = []
            for position, item in enumerate(annots):
                entry = _annotation_entry(position, item)
                if not entry.dictionary:
                    # QPDF can drop a whole annotation it cannot read; PDFium
                    # still draws it (measured, 2026-10-01), so say why.
                    out.append(
                        AnnotationAppearance(
                            entry,
                            None,
                            None,
                            None,
                            "QPDF warns that it misread an object of the file"
                            if self._misread()
                            else None,
                        )
                    )
                    continue
                kept = _Kept()
                rect = item.get("/Rect")
                flags = item.get("/F")
                selected = _selected_appearance(item)
                misread = self._misread()
                if misread and not isinstance(selected, str):
                    selected = "QPDF warns that it misread an object of the file"
                appearance = None
                if isinstance(selected, pikepdf.Stream):
                    appearance = _appearance(selected, top, kept, self._compressed())
                    # Reading it can warn of an object of its own (C1).
                    misread = self._misread()
                if misread and appearance is not None:
                    appearance = SelectedAppearance(
                        object_number=appearance.object_number,
                        generation=appearance.generation,
                        data=appearance.data,
                        bbox=appearance.bbox,
                        matrix=appearance.matrix,
                        uses_pattern=None,
                    )
                out.append(
                    AnnotationAppearance(
                        entry,
                        None if rect is None else _written(rect, 0, kept),
                        None if flags is None else _written(flags, 0, kept),
                        appearance,
                        selected if isinstance(selected, str) else None,
                    )
                )
            return tuple(out)

    def page_uses_pattern(self, index: int) -> bool | None:
        """Whether the page's content, or a form it draws, sets a pattern colour.

        A pattern colour is set by scn or SCN with a name; PDFium gives no
        colour for it that pdfacts can use (issue G2). None where QPDF cannot
        read the content, or a name an operator of it names has no bytes
        (_content_name).
        """
        self._check_open()
        objgen = self._annotated_page(index)
        with _translated():
            page = self._unwalked.get_object(objgen)
            resources = _inherited(page, "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            # The joined content lives in the counter's scratch document, which
            # must outlive the parsing.
            counter = _ParsedStreams(self._compressed())
            self.warnings()
            # Where QPDF warns that it mis-read an object, what the content
            # sets is as unreadable (issue #62's rule).
            found = _uses_pattern(lambda: counter._page_content(page), top, self._compressed())
            return None if self._misread() else found

    def page_painted(self, index: int, cap: int) -> tuple[Painted, ...] | None:
        """For each path PDFium makes of the page's content, in its order,
        forms where they are drawn: the colour QPDF reads for its fill and its
        stroke (_painted). None where page_uses_pattern is None for the same
        reasons, and where QPDF reads more than `cap` paths.
        """
        self._check_open()
        objgen = self._annotated_page(index)
        with _translated():
            page = self._unwalked.get_object(objgen)
            resources = _inherited(page, "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            counter = _ParsedStreams(self._compressed())
            self.warnings()
            misread = self._misread()
            found = _painted(lambda: counter._page_content(page), top, cap)
            # A warning QPDF gives while it reads the content, about the
            # content or an object, means PDFium may read it otherwise (C1).
            if self._heard() or counter._scratch.get_warnings():
                return None
            return None if misread else found

    def appearance_painted(self, index: int, position: int, cap: int) -> tuple[Painted, ...] | None:
        """As page_painted(), for the normal appearance PDFium would draw for
        the entry at `position` of the page's /Annots, which starts from the
        default state (measured, C1); None where QPDF selects none."""
        self._check_open()
        objgen = self._annotated_page(index)
        with _translated():
            page = self._unwalked.get_object(objgen)
            annots = page.get("/Annots")
            if not isinstance(annots, pikepdf.Array) or not 0 <= position < len(annots):
                return None
            resources = _inherited(page, "/Resources")
            top = _Context(resources, ("page",), resources, ("page",))
            self.warnings()
            item = annots[position]
            selected = _selected_appearance(item) if isinstance(item, pikepdf.Dictionary) else None
            if not isinstance(selected, pikepdf.Stream):
                return None
            misread = self._misread()
            found = _painted(lambda: selected, top.drawing(selected), cap)
            if self._heard():
                return None
            return None if misread else found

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
        objgen = self._annotated_page(index)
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
        if not said and not all(map(_countable, first)):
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
            said += [str(message) for message in joined._scratch.get_warnings()]
            if fonts.heard and not said:
                said.append("a font was read while QPDF warned")
            return machine, colours
        finally:
            # However the page ended, the document keeps the fonts it used.
            self._fonts = fonts.kept

    def _heard(self, said: list[str] | None = None, view: pikepdf.Pdf | None = None) -> bool:
        """Whether QPDF gave a warning since the queue of `view`, the unwalked
        one unless given, was last drained, about anything; the queue is
        drained into the collected warnings, and into `said` where it is given."""
        fresh = [str(message) for message in (view or self._unwalked).get_warnings()]
        for message in fresh:
            if message not in self._known_warnings:
                self._warnings.append(message)
                self._known_warnings.add(message)
        if said is not None:
            said.extend(fresh)
        return bool(fresh)

    def _misread(self) -> bool:
        """Whether QPDF's parser has warned that it mis-read an object of the file.

        Every warning so far counts, those of the walk in open() too, whether
        or not the caller has asked for them (issues #62 and #201).
        """
        return any(not _countable(message) for message in self.warnings())

    def parsed_streams(self, index: int) -> int | None:
        """The content streams PDFium parses for page `index` and its annotations.

        Counted as PDFium parses them (_ParsedStreams), without parsing
        anything for PDFium: each form each time it is drawn, down to
        _FORM_DEPTH; a tiling pattern, a soft mask group and the glyph
        procedures of a Type 3 font once, when first used; every stream of
        each annotation's normal appearance. None when the count cannot be
        had: a content stream QPDF cannot read, a warning of QPDF's parser
        about an object it mis-read, or an object the two engines read
        differently (measured, 2026-10-01: a stream-object body inside an
        object stream, which QPDF reads as a dictionary and PDFium parses as
        a stream); a name without bytes that an operator of a content stream
        names (_content_name). A FORMAT failure as page_object() gives one.
        """
        objgen = self._annotated_page(index)
        with _translated():
            # Both views' warnings so far, collected and drained, so that the
            # queue read after the count holds only what it raised.
            self.warnings()
            page = self._unwalked.get_object(objgen)
            found = _ParsedStreams(self._compressed()).page(page)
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
            # "Limits"). The corpus gives no warning.
            if any(not _countable(message) for message in (*fresh, *self._warnings)):
                return None
            return found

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
            self._annotation_view.forget()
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
    named = None
    for word in _STARTXREF_WORD.finditer(data, max(end, len(data) - _STARTXREF_WINDOW)):
        found = _STARTXREF.match(data, word.start())
        offset = None if found is None else _readable_offset(data, found.end())
        if offset is not None:
            named = header + offset
    if named is None or named >= len(data):
        return False
    theirs = _SECTION.match(data, named, named + _REACH)
    ours = _SECTION.match(data, section, section + _REACH)
    return theirs is not None and theirs.end() != ours.end()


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
    encryption = pdf.trailer.get("/Encrypt")
    metadata = pdf.Root.get("/Metadata")
    version = encryption.get("/V") if isinstance(encryption, pikepdf.Dictionary) else None
    if (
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
    ):
        # A direct one is named by the catalog that holds it.
        holder = metadata if metadata.is_indirect else pdf.Root
        objgen = (int(holder.objgen[0]), int(holder.objgen[1])) if holder.is_indirect else None
        found.append(DecryptedOtherwise(objgen=objgen, kind="metadata"))
    return tuple(found)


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
    if not isinstance(obj, pikepdf.Dictionary) or not isinstance(obj.get("/Filter"), pikepdf.Name):
        return False
    if "/ByteRange" in obj or "/Contents" in obj:
        return False
    return ("/O" in obj and "/U" in obj) or any(
        key in obj for key in ("/Recipients", "/CF", "/StmF", "/StrF", "/V")
    )


def _prepared(
    view: pikepdf.Pdf,
) -> tuple[
    tuple[tuple[int, int] | None, ...] | None, Mapping[tuple[int, int], pikepdf.XrefEntry], bool
]:
    """What open() reads of the view the values come from: the page objects as
    the file lists them, the cross-reference, and whether the compressed objects
    are as written. Reading them resolves the page tree and the object streams
    in an order of its own, and what QPDF makes of an object can depend on what
    it resolved before: a stream whose /N is in another object stream reads
    only once that one is read (measured, QPDF 12.4.4). So a view the text is
    read from is prepared the same way (QpdfDocument._text_view)."""
    as_written = _page_objects_as_written(view)
    table = view.get_xref_table()
    return as_written, table, _objects_as_written(view, table)


def _page_objects_as_written(pdf: pikepdf.Pdf) -> tuple[tuple[int, int] | None, ...] | None:
    """The page objects in the order the file's page tree lists them.

    Read without QPDF's walk. A node with a /Kids array is a node of the tree,
    any other dictionary a page. A kid that is not a dictionary is None; a
    page written directly into /Kids has the objgen (0, 0), which QPDF never
    lists, since it makes such a page an object of its own. None for the whole
    tree when an object is reached twice, by a loop or by a page listed twice:
    QPDF refuses a loop in the tree it walks, but it may walk another tree
    than the one the catalog names.
    """
    pages: list[tuple[int, int] | None] = []
    seen: set[tuple[int, int]] = set()
    stack: list[object] = [pdf.Root.get("/Pages")]
    while stack:
        node = stack.pop()
        if not isinstance(node, pikepdf.Dictionary):
            pages.append(None)
            continue
        if node.is_indirect:
            if node.objgen in seen:
                return None
            seen.add(node.objgen)
        kids = node.get("/Kids")
        if isinstance(kids, pikepdf.Array):
            stack.extend(reversed(list(kids)))
        else:
            pages.append(node.objgen)
    return tuple(pages)


def _objects_as_written(
    pdf: pikepdf.Pdf, table: Mapping[tuple[int, int], pikepdf.XrefEntry]
) -> bool:
    """Whether each compressed object is named once in its object stream, at its index.

    `table` is the view's cross-reference, as pikepdf gives it.

    The cross-reference gives a compressed object as an object stream and an
    index. QPDF finds the object by the number in the stream's header and
    keeps the last of two with one number; PDFium takes what sits at the
    index. Both read the same only when the header names the object at that
    index and names no number twice.
    """
    headers: dict[int, list[int]] = {}
    for (number, _), entry in table.items():
        if entry.type != 2:
            continue
        header = headers.get(entry.obj_stream_number)
        if header is None:
            header = _object_stream_header(pdf, entry.obj_stream_number)
            if header is None or 0 in header or len(set(header)) != len(header):
                return False
            headers[entry.obj_stream_number] = header
        index = entry.obj_stream_index
        if not 0 <= index < len(header) or header[index] != number:
            return False
    return True


def _object_stream_header(pdf: pikepdf.Pdf, number: int) -> list[int] | None:
    """The object numbers the header of object stream `number` names, in order.

    None when the object `(number, 0)` is not a stream, its /N or /First is
    not an integer from 0, reading its data raises, or the bytes before
    /First are not exactly 2 * N tokens of ASCII digits separated by PDF
    white space. The even tokens are the numbers.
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
        head = stream.read_bytes()[:first]
    except (pikepdf.PdfError, ValueError):
        return None
    tokens = re.split(rb"[\x00\t\n\x0c\r ]+", head.strip(b"\x00\t\n\x0c\r "))
    if len(tokens) != 2 * count:
        return None
    numbers = []
    for token in tokens:
        if not token.isdigit():
            return None
        numbers.append(int(token))
    return numbers[::2]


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
        value = dictionary.get(key)
        if value is not None:
            entries[key.encode("ascii")[1:]] = _written(value, 0, kept)
    objgen = dictionary.objgen if dictionary.is_indirect else None
    entry = FieldEntry(
        object_number=objgen[0] if objgen else None,
        generation=objgen[1] if objgen else None,
        entries=MappingProxyType(entries),
        kids=isinstance(dictionary.get("/Kids"), pikepdf.Array),
        subtype_widget=dictionary.get("/Subtype") == pikepdf.Name("/Widget"),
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
    )


def _parent_kids(dictionary: pikepdf.Dictionary, kept: _Kept) -> Kids | None:
    """The /Kids of the widget's own /Parent; the array is read once per document."""
    parent = dictionary.get("/Parent")
    if not (isinstance(parent, pikepdf.Dictionary) and parent.is_indirect):
        return None
    kids_value = parent.get("/Kids")
    if not isinstance(kids_value, pikepdf.Array):
        return None
    if kids_value.is_indirect:
        store, key = kept.kids, kids_value.objgen
    else:
        # A direct array is kept by the indirect parent that holds it, so that
        # parents sharing one array share one Kids.
        store, key = kept.direct_kids, parent.objgen
    if key not in store:
        store[key] = _kids(kids_value)
    return store[key]


def _taken(source: pikepdf.Dictionary, names, kept: _Kept) -> dict[bytes, Written]:
    taken = {}
    for pdf_key, bytes_key in names:
        value = source.get(pdf_key)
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
        value = dictionary.get(key)
        if value is not None:
            entries[key.encode("ascii")[1:]] = _written(value, 0, kept)
    mk = dictionary.get("/MK")
    mk_invalid = mk is not None and not isinstance(mk, pikepdf.Dictionary)
    if not mk_invalid and mk is not None:
        entries.update(_sub_entries(mk, _MK_KEYS, kept.mk, kept))
    bs = dictionary.get("/BS")
    bs_invalid = bs is not None and not isinstance(bs, pikepdf.Dictionary)
    if not bs_invalid and bs is not None:
        entries.update(_sub_entries(bs, _BS_KEYS, kept.bs, kept))
    ap = dictionary.get("/AP")
    states: StateKeys | None = None
    states_invalid = False
    if ap is not None:
        if not isinstance(ap, pikepdf.Dictionary):
            states_invalid = True
        else:
            n = ap.get("/N")
            if isinstance(n, pikepdf.Dictionary):
                states = _states(n, ap, kept)
            elif n is not None and not isinstance(n, pikepdf.Stream):
                states_invalid = True
    chain: list[FieldEntry] = [_field_entry(dictionary, kept)]
    seen = {dictionary.objgen} if dictionary.is_indirect else set()
    current = dictionary
    chain_loops = chain_cut = parent_invalid = False
    while True:
        parent = current.get("/Parent")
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
    kids_value = entry.get("/Kids")
    if isinstance(kids_value, pikepdf.Array):
        if level >= 32:
            walk.cut = True
        else:
            walk.kids[index] = _walk_kids(kids_value, key, index, level, walk)
    else:
        walk.kids[index] = ()
    return index


def _parent_matches(entry: pikepdf.Dictionary, parent: int | None, walk: _TreeWalk) -> bool:
    """Whether the node's /Parent is the dictionary of the node it was reached through."""
    named = entry.get("/Parent")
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
    return FieldTree(nodes, tuple(roots), invalid, walk.cut)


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
# Any such warning leaves the page uncountable: what PDFium makes of the same
# bytes may be more (measured, 2026-10-01: a name with a #00, an integer
# beyond 64 bits, a wrong or missing /Length, a broken hex string). The
# page-tree repairs of the walked view name no offset, the recoveries of a
# content stream name no object, and a stream cut short gives no such warning,
# so those stay countable; the corpus gives none of them.
_MISREAD = re.compile(r"\(object \d+ \d+, offset \d+\)")
_KEPT_NAME = re.compile(r"\): name with stray # will not work with PDF >= 1\.2$")


def _countable(message: str) -> bool:
    return _MISREAD.search(message) is None


def _loses_a_value(message: str) -> bool:
    """Whether QPDF mis-read an object so that a value of it may be lost."""
    return not _countable(message) and _KEPT_NAME.search(message) is None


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


def _dict_of(value: object):
    """The value read as a dictionary: a dictionary, or a stream, as PDFium reads one.

    PDFium reads a stream's dictionary wherever a dictionary is expected
    (measured, 2026-10-01: a form's /Resources, an /XObject group); None for
    anything else.
    """
    if isinstance(value, (pikepdf.Dictionary, pikepdf.Stream)):
        return value
    return None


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

    __slots__ = ("resources", "key", "fallback", "fallback_key", "_lookups")

    def __init__(self, resources, key, fallback, fallback_key) -> None:
        self.resources = resources
        self.key = key
        self.fallback = fallback
        self.fallback_key = fallback_key
        # The names looked up here, so that a stream that repeats one does not
        # have it looked up each time; no more than _KEPT_NAMES of them.
        self._lookups: dict[tuple[str, bytes], tuple[object, tuple | None]] = {}

    def drawing(self, stream: pikepdf.Stream) -> _Context:
        """The context of a form drawn here: its own /Resources, else these."""
        own = _dict_of(stream.get("/Resources"))
        if own is not None:
            return _Context(own, ("own", stream.objgen), self.fallback, self.fallback_key)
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


_OPERATOR = pikepdf.ObjectType.operator
_INLINE_IMAGE = pikepdf.ObjectType.inlineimage
# No operator a content reader looks at takes more than six operands (cm, Tm,
# c), so one with more than the parser keeps is known to have too many (#212).
_MAX_OPERANDS = 7
# How many names a context keeps the objects of.
_KEPT_NAMES = 4096
# The operators after which PDFium parses another content stream, and those
# that may set a pattern colour.
_PARSE_OPS_MAP = {b"Do": "Do", b"gs": "gs", b"scn": "scn", b"SCN": "SCN", b"Tf": "Tf"}
_PATTERN_OPS_MAP = {b"Do": "Do", b"scn": "scn", b"SCN": "SCN", b"cs": "cs", b"CS": "CS"}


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

    `fault` says what is wrong with the content: such an operand, an operator
    that is not UTF-8, or an EI before the ID of its BI.

    Once `read` returns true or raises it is not called again; QPDF reads on,
    so that its warnings are those of the whole stream, and `raised` holds
    what was raised. Operands that no operator follows at the end of the
    stream give the UserWarning pikepdf's own reader gives.
    """

    __slots__ = (
        "_read",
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
        "_stopped",
        "fault",
        "raised",
    )

    def __init__(
        self, read, ops_map=None, *, strict: bool = False, inline: list | None = None
    ) -> None:
        super().__init__()
        self._read = read
        self._ops_map = ops_map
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
        self._stopped = False
        self.fault: str | None = None
        self.raised: Exception | None = None

    def handle_object(self, item, offset, length) -> None:
        is_operator = type(item) is pikepdf.Object and item._type_code == _OPERATOR
        self._has_operands = not is_operator
        if self._stopped:
            return
        if is_operator:
            op = bytes(item)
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
                self._give(name, operands, count)
            return
        if self._inline:
            if (
                self._inline == 2
                and type(item) is pikepdf.Object
                and item._type_code == _INLINE_IMAGE
            ):
                self._inline = 3
                if self._inline_list is not None:
                    self._inline_list.append((self._bi_offset, offset, length))
                self._give(None, [offset, length], 2)
            return
        self._count += 1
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

    def handle_eof(self) -> None:
        if self._has_operands:
            warnings.warn("Unexpected end of stream", stacklevel=2)


def _parse_content(
    owner,
    read,
    ops_map=None,
    *,
    strict: bool = False,
    inline: list | None = None,
    end_state: list[int] | None = None,
) -> str | None:
    """Read `owner` to its end with _ContentParser, then raise what `read`
    raised, if it did; a failure of the reading itself comes before it. Gives
    the parser's `fault`. With `inline` given, each inline image is also added
    to it as (offset of its BI token, offset of its data, length of data).
    With `end_state` given, the parser's inline-image state at EOF (0 outside
    one; 1 to 3 inside its header, after ID, after its data) is appended to
    it, which a reader that must refuse an unfinished BI checks itself."""
    parser = _ContentParser(read, ops_map, strict=strict, inline=inline)
    # Private, for pikepdf's public way, Page.parse_contents, gives nothing
    # for a stream that is neither a page's nor a form, as the joined content of
    # a page or a Type 3 procedure is. pikepdf is pinned exactly, and a test
    # guards this.
    raised = None
    try:
        pikepdf.Object._parse_stream(owner, parser)
        if end_state is not None:
            end_state.append(parser._inline)
        raised = parser.raised
        if raised is not None:
            raise raised
    finally:
        # An exception holds the frames it went through, which would hold it in
        # turn, and all that was read, until Python looks for cycles.
        parser.raised = None
        del raised
    return parser.fault


class _ParsedStreams:
    """What parsing a page makes PDFium parse, counted without parsing it.

    Measured with PDFium 153.0.7999.0 (issue G1): a form is parsed each time it
    is drawn; a tiling pattern and a soft mask group once, when first used,
    however often they are used; a Type 3 font's glyph procedures once, and
    only those shown (all of them are counted here: an upper bound); an
    annotation's normal appearance once per annotation, also when two
    annotations share it (every stream of /N is counted here, whichever one
    PDFium selects: an upper bound). Names are looked up as PDFium looks them
    up (_Context), and a stream is counted once per depth and per context.
    """

    def __init__(self, compressed: frozenset[int]) -> None:
        # Where the parts of a page's /Contents are joined, apart from the
        # document, which a count must not change.
        self._scratch = pikepdf.new()
        self._compressed = compressed
        self._instructions: dict[tuple[int, int], dict] = {}
        self._counted: dict[tuple, int] = {}
        # Patterns, soft mask groups and Type 3 fonts already counted, and
        # where each font was counted.
        self._once: set = set()

    def page(self, page: pikepdf.Dictionary) -> int | None:
        """The count; None when QPDF cannot read one of the streams.

        A stream QPDF decodes only in part, with a warning, is counted as far
        as it decodes: PDFium draws the same part (measured, issue G1).
        """
        resources = _dict_of(_inherited(page, "/Resources"))
        top = _Context(resources, ("page",), resources, ("page",))
        try:
            total = self._content(self._page_content(page), None, top, 0)
            annots = page.get("/Annots")
            for annot in annots if isinstance(annots, pikepdf.Array) else ():
                for appearance in _normal_appearances(annot, self._compressed):
                    total += self._stream(appearance, top.drawing(appearance), 0)
        except MemoryError:
            raise
        except Exception:
            # pikepdf raises PdfError for a filter it does not know, TypeError
            # for an operator inside an array or a dictionary (measured, issue
            # G1), _CannotCount where the engines read an object differently,
            # and any exception where a warning filter makes one of its
            # warnings an error; none of them leaves a count.
            return None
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
        """What parsing `owner` at `depth` makes PDFium parse besides it."""
        total = 0
        for (operator, _), (name, times) in self._read(owner, key).items():
            if operator == "Do":
                drawn, _ = context.lookup("/XObject", name)
                if isinstance(drawn, pikepdf.Stream) and _subtype_is(
                    drawn.get("/Subtype"), b"Form"
                ):
                    total += times * self._stream(drawn, context.drawing(drawn), depth + 1)
                elif isinstance(drawn, pikepdf.Dictionary) and _subtype_is(
                    drawn.get("/Subtype"), b"Form"
                ):
                    _read_otherwise(drawn, self._compressed)
            elif operator == "gs":
                state, _ = context.lookup("/ExtGState", name)
                state = _dict_of(state)
                mask = state.get("/SMask") if state is not None else None
                mask = _dict_of(mask)
                group = mask.get("/G") if mask is not None else None
                if isinstance(group, pikepdf.Stream) and self._first(("mask", group.objgen)):
                    # Its own /Resources, else the page's (measured, issue G1).
                    page = _Context(
                        context.fallback,
                        context.fallback_key,
                        context.fallback,
                        context.fallback_key,
                    )
                    total += self._stream(group, page.drawing(group), 0)
                else:
                    _read_otherwise(group, self._compressed)
            elif operator in ("scn", "SCN"):
                pattern, _ = context.lookup("/Pattern", name)
                if (
                    isinstance(pattern, pikepdf.Stream)
                    and pattern.get("/PatternType") == 1
                    and self._first(("pattern", pattern.objgen))
                ):
                    # Its own /Resources or none, and no fallback (measured).
                    alone = _Context(None, ("none",), None, None)
                    total += self._stream(pattern, alone.drawing(pattern), 0)
                elif isinstance(pattern, pikepdf.Dictionary) and pattern.get("/PatternType") == 1:
                    _read_otherwise(pattern, self._compressed)
            else:  # Tf
                font, holder = context.lookup("/Font", name)
                font = _dict_of(font)
                if font is not None and _subtype_is(font.get("/Subtype"), b"Type3"):
                    total += self._type3(
                        font, (holder, name) if not font.is_indirect else font.objgen, context
                    )
        return total

    def _read(self, owner, key) -> dict[tuple[str, bytes], tuple[pikepdf.Name, int]]:
        """The operators of `owner` that make PDFium parse more, each with the
        name it takes and how often it takes it. A stream is read once, in
        however many contexts it is drawn."""
        if key is not None and key in self._instructions:
            return self._instructions[key]
        found: dict[tuple[str, bytes], tuple[pikepdf.Name, int]] = {}

        def read(op: str | None, operands: list, count: int) -> None:
            if op is None:
                return
            if not _operands_groupable(operands):
                raise _CannotCount("an operator inside an operand")
            # PDFium takes operands counted from the operator: the name is the
            # last operand of Do, gs and scn, the one before the size of Tf.
            at = 2 if op == "Tf" else 1
            if count < at or not isinstance(operands[-at], pikepdf.Name):
                return
            name = _content_name(operands[-at])
            place = (op, bytes(name))
            first, times = found.get(place, (name, 0))
            found[place] = (first, times + 1)

        _parse_content(owner, read, _PARSE_OPS_MAP)
        if key is not None:
            self._instructions[key] = found
        return found

    def _first(self, key) -> bool:
        """Whether `key` is met for the first time."""
        if key in self._once:
            return False
        self._once.add(key)
        return True

    def _stream(self, stream: pikepdf.Stream, context: _Context, depth: int) -> int:
        """1 for the stream, and what parsing it at `depth` in `context` makes PDFium parse."""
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

    def _type3(self, font: pikepdf.Dictionary, font_key, context: _Context) -> int:
        """A Type 3 font's glyph procedures, each counted once.

        With its own /Resources a glyph uses those, and the font is counted
        once. Without them a glyph uses the resources of where the font was
        selected before it is shown (measured, issue G1): the font is counted
        once for each place it is selected, an upper bound.
        """
        own = _dict_of(font.get("/Resources"))
        if own is not None:
            where = ("font", font_key)
            glyphs = _Context(own, where, own, where)
        else:
            where = ("font", font_key, context.key)
            glyphs = _Context(context.resources, context.key, context.resources, context.key)
        if not self._first(where):
            return 0
        procs = _dict_of(font.get("/CharProcs"))
        total = 0
        for proc in procs.values() if procs is not None else ():
            if isinstance(proc, pikepdf.Stream):
                total += self._stream(proc, glyphs.drawing(proc), 0)
            else:
                _read_otherwise(proc, self._compressed)
        return total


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


# Where a dictionary of the resources is, /ExtGState or /ColorSpace, for a view
# that is opened later: the object it lies in, and the keys that lead from there
# to it.
type _Holder = tuple[tuple[int, int], tuple[str, ...]]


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
    held = view.get_object(objgen)
    for key in keys:
        held = _resources_of(held)[0] if key == "/Resources" else held.get(key)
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

    if fault := _parse_content(owner, read, _TEXT_OPS_MAP, strict=True):
        raise TextUnread("invalid-in-file", fault)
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


def _annotation_entry(position: int, item: object) -> AnnotationEntry:
    """The entry at `position` of a page's /Annots, as the file writes it."""
    dictionary = isinstance(item, pikepdf.Dictionary)
    objgen = item.objgen if dictionary and item.is_indirect else None
    subtype = item.get("/Subtype") if dictionary else None
    return AnnotationEntry(
        position,
        objgen[0] if objgen else None,
        objgen[1] if objgen else None,
        dictionary,
        _name_entry(subtype, "/Subtype"),
    )


def _selected_appearance(annot: pikepdf.Dictionary) -> pikepdf.Stream | str | None:
    """The normal appearance PDFium draws for an annotation (measured, issue G2).

    /AP /N when it is a stream. When it is a dictionary of states: the state
    /AS names, and none when /N has no stream by that name; where /AS says
    nothing, the state the annotation's /V names, else its /Parent's /V, and
    /Off when that names no state of /N. None when PDFium draws none; a str
    where QPDF cannot tell which one PDFium draws, saying why.
    """
    ap = _dict_of(annot.get("/AP"))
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
    page = item.get("/P")
    if page is not None:
        named = isinstance(page, pikepdf.Dictionary) and page.is_indirect
        page = page.objgen if named else _ANNOT_P_DETAIL
    if page_only:
        return None, None, None, page

    def written(owner: pikepdf.Object, key: str) -> Written | None:
        value = owner.get(key)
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
        value = item.get(key)
        if value is not None:
            entries[key.encode("ascii")[1:]] = _written(value, 0, kept)
    values = entries
    selected = _selected_appearance(item)
    appearance: SelectedAppearance | str | None
    if isinstance(selected, pikepdf.Stream):
        appearance = _appearance(selected, page, kept, compressed)
    else:
        appearance = selected
    return OtherAnnotation(annotation=entry, entries=values, appearance=appearance)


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

    _parse_content(owner, read, _PATTERN_OPS_MAP)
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


# White space for both engines: QPDF takes 0x0B for it too, PDFium 0x80 and 0xFF.
_BLANK = rb"[\x00\t\n\x0c\r ]"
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
    take so, or the content or a form it draws holds a byte 0x0B or an
    inline image, which the engines read otherwise; where a painting operator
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
    if b"\x0b" in owner.read_bytes():
        raise _CannotCount("a byte 0x0B, which QPDF takes for white space and PDFium not")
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

    __slots__ = ("length",)

    def __init__(self, length: int) -> None:
        self.length = length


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


def _rawname(buf: bytes, pos: int) -> tuple[bytes, int]:
    """A PDF name with its leading slash, '#XX' decoded to the byte it spells
    (so it equals bytes(pikepdf.Name) for the same name).

    Refuses a name holding any byte outside printable ASCII 0x21..0x7E once
    '#XX' escapes are decoded, whether that byte was written literally or as an
    escape (round 5 rule (1)): PDFium and QPDF read such names otherwise, and
    telling literal bytes from escapes is not attempted."""
    m = _RAW_NAME_RE.match(buf, pos + 1)
    body = m.group() if m is not None else b""
    end = m.end() if m is not None else pos + 1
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
    if _RAW_BAD_NAME_BYTE_RE.search(body) is not None:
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


def _rawvalue(buf: bytes, pos: int, depth: int) -> tuple[object, int]:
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
        name, end = _rawname(buf, pos)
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
                key, p = _rawname(buf, p)
                if key in out:
                    raise _CannotCount("duplicate key in a raw dictionary")
                value, p = _rawvalue(buf, p, depth + 1)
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
        return _RawNumber(end1 - pos), end1
    p = pos
    while p < n and not _raw_boundary(buf[p]):
        p += 1
    if p == pos:
        raise _CannotCount("an unexpected delimiter in raw dictionary bytes")
    return (None if buf[pos:p] == b"null" else _RAW_OTHER), p


def _raw_object_after_header(buf: bytes, offset: int, num: int, gen: int) -> tuple[object, int]:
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
    return _rawvalue(buf, p + 3, 0)


class _RawObjects:
    """Raw unparsed dictionaries of the objects of a `written_as` walk.

    Lives for one clean walk view (shared by a session's walks on that clean
    view, else one top-level walk): holds the file's bytes, the xref table of
    that view on first need, the parsed raw dict of each object read (at most
    4096) and one object stream's decompressed bytes at a time. Nothing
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

    def __init__(self, view: pikepdf.Pdf, data: bytes, compressed: frozenset[int]) -> None:
        self.view = view
        self.data = data
        self.compressed = compressed
        self._table: dict | None = None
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

    def value_at(self, objgen: tuple[int, int]) -> object:
        """The raw parsed value of an object (dictionary, array or scalar), so
        indirect `/Contents` array bodies can be checked before QPDF resolves
        their members (#169 round 9). Cached per clean view like `dict_at`."""
        if objgen in self._dicts:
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
            value, _ = _raw_object_after_header(self.data, entry.offset, num, gen)
        elif entry.type == 2:
            value = self._from_objstm(entry, num)
        else:
            raise _CannotCount("reference names an object the xref does not hold directly")
        if len(self._dicts) < 4096:
            self._dicts[objgen] = value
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

    def _from_objstm(self, entry, num: int) -> object:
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
        value, end = _rawvalue(body, offset, 0)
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


def _raw_top(page: pikepdf.Dictionary, resources: object, raw_objs: _RawObjects) -> _RawCtx:
    """Raw /Resources of `_inherited(page, "/Resources")` along the same chain."""
    node: object = page
    seen: set[tuple[int, int]] = set()
    while isinstance(node, pikepdf.Dictionary):
        if not node.is_indirect:
            raise _CannotCount("a page tree node that is not an indirect object")
        written = raw_objs.dict_at(node.objgen)
        raw_val = written.get(b"/Resources")
        got = node.get("/Resources")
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
    if isinstance(value, bool) or not isinstance(value, int | Decimal):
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
        kind = obj.stream_dict.get("/Type")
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
    if _read_once(dictionary.get("/S"), kinds, _action_kind) in _ACTION_KINDS:
        return True
    return _read_once(dictionary.get("/Type"), types, _names_action) is True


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


def _stream_under_bound(stream: pikepdf.Stream, bound: int, filters: _Filters) -> _Bounded:
    """The data of a stream, decrypted and decoded, no more than `bound`
    bytes: one byte more than that is the most that is decoded. Only a stream
    without a filter, or with one /FlateDecode without a predictor, is read;
    with another the bound could not be held. Bytes after the end of the Flate
    data are passed over, as the engines do."""
    if stream.get("/F") is not None:
        return None, "not-read", _STREAM_ELSEWHERE
    flate = filters.flate_alone(stream.get("/Filter"))
    if flate is not None:
        parameters = stream.get("/DecodeParms")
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
        if len(data) <= bound and not inflater.eof:
            return None, "unreadable", _STREAM_DAMAGED
    return (data, None, None) if len(data) <= bound else (None, "not-read", _BEYOND_BOUND)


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
            embedded = dictionary.get("/EF")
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
    value = item.get(key)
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
                        annotation.get("/A"),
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
            actions.append(
                Action(
                    kind=kind,
                    written_in=written,
                    next=sequence[where] if where else None,
                    fields=_read_once(action.get("/Fields"), arrays, _action_fields)
                    if on_fields
                    else None,
                    flags=_action_flags(action.get("/Flags")) if on_fields else None,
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
            value = action.get("/Next")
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
        additional = owner.get("/AA")
        if _dict_of(additional) is None:
            return
        additional_at = _at(additional, owner_at, "/AA")
        for key in events:
            value = additional.get(key)
            self._trigger(place, owner_at, where, key[1:].encode(), value, additional_at, key)

    def _unread(
        self, owner: pikepdf.Object, owner_at: _At, key: str, read: set[_At]
    ) -> list[tuple[pikepdf.Object, _At]]:
        """The dictionaries of the array the owner's key names, if that array
        is not in `read`, the arrays read as the same kind of list: one that
        several dictionaries name is read once, with the first."""
        array = owner.get(key)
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


def _user_unit(value: object) -> tuple[float | None, bool]:
    """The value and whether it is invalid: absent is not invalid."""
    if value is None:
        return None, False
    number = _number(value)
    if number is None or number <= 0:
        return None, True
    return number, False
