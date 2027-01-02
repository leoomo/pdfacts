"""PDFium backend: text, geometry, rendering, annotations and what a page draws.

The only module allowed to import pypdfium2.
"""

from __future__ import annotations

import ctypes
import operator
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from types import MappingProxyType
from typing import TypeVar

import pypdfium2
import pypdfium2.raw as pdfium_c

from pdfacts.backends.closing import close_each
from pdfacts.backends.protocols import (
    FONT_BYTES,
    AnnotationView,
    AppearanceDrawing,
    BookmarkCheck,
    Box,
    CheckedTarget,
    Drawing,
    DrawnImage,
    DrawnPath,
    EngineFailure,
    FailureKind,
    PageText,
    RawBitmap,
    TextCharacter,
    TextPaint,
    Transform,
)

T = TypeVar("T")

# Every font info handed to PDFium by install_font_policy(). None may ever be
# freed, so the list is never cleared: PDFium keeps a pointer to the last one,
# and when a font info is replaced it reads the old one once more (the
# destructor of CFX_ExternalFontInfo looks at Release). There is more than one
# entry only when an exception interrupted an installation that was repeated.
_FONT_INFOS: list[pdfium_c.FPDF_SYSFONTINFO] = []
# True once FPDF_SetSystemFontInfo has returned.
_font_policy_installed = False


@dataclass(frozen=True)
class PdfiumVersions:
    binding: str
    engine: str
    origin: str
    flags: tuple[str, ...]


def versions() -> PdfiumVersions:
    info = pypdfium2.PDFIUM_INFO
    return PdfiumVersions(
        binding=str(pypdfium2.PYPDFIUM_INFO),
        engine=info.tag,  # the four numbers; str(info) appends the origin
        origin=str(info.origin),
        flags=tuple(str(flag) for flag in info.flags),
    )


def install_font_policy(policy: str) -> None:
    """Install the font policy for the whole process.

    "embedded-only": fonts installed on the host are ignored. PDFium gets a
    font info of version 1 whose callbacks are all null, so it uses only the
    fonts embedded in a file and its own built-in substitutes. Once a call has
    returned, every further call does nothing.

    PDFium's header marks GetFontData, DeleteFont and one of MapFont and
    GetFont as required. The pinned build checks every callback for null
    before calling it (fpdfsdk/fpdf_sysfontinfo.cpp, CFX_ExternalFontInfo, on
    the branch chromium/8216); that is what makes a font info without
    callbacks safe. An engine upgrade has to check it again. Any version other
    than 1 or 2 is ignored without an error.
    """
    global _font_policy_installed
    if policy != "embedded-only":
        raise ValueError(f"unknown font policy {policy!r}")
    if _font_policy_installed:
        return
    info = pdfium_c.FPDF_SYSFONTINFO()
    info.version = 1
    # Kept before PDFium gets the pointer and never dropped. An exception, for
    # example from a signal handler, can arrive just before the call or just
    # after it, and after it PDFium holds the pointer.
    _FONT_INFOS.append(info)
    pdfium_c.FPDF_SetSystemFontInfo(ctypes.byref(info))
    _font_policy_installed = True


# PDFium stands two variable fonts of its own in for every font that is neither
# embedded nor one of the standard 14: one without serifs, one with. The process
# shares them. Drawing a glyph sets their weight and width and leaves them so;
# the box of a glyph, and the widths of a font without /Widths, are taken from
# them as they stand (core/fxge/cfx_face.cpp, AdjustVariationParams, on the
# branch chromium/8216; issue #241).
#
# This file has a glyph in each. Its /FontWeight and its width 0 give a font the
# weight and width it has in a new process: PDFium takes four fifths of the
# weight for serifs, and width 0 for the font's own. An engine upgrade has to
# find the weights again; tests/test_text_substitutes.py tells when.
_SUBSTITUTES = (("Sans", 32, 469), ("Serif", 34, 375))


def _substitutes_file(
    content: bytes, widths: bytes, slant: bytes, weights: tuple[int, ...] | None = None
) -> bytes:
    """A page with the two fonts that PDFium stands its variable fonts in for,
    showing `content`, with `widths` written in both, their /ItalicAngle `slant`,
    one object both name, and their own weights or `weights`."""
    fonts = " ".join(f"/{name} {4 + n} 0 R" for n, (name, _, _) in enumerate(_SUBSTITUTES))
    bodies = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] /Contents 6 0 R "
        f"/Resources << /Font << {fonts} >> >> >>".encode(),
        *(
            b"<< /Type /Font /Subtype /TrueType /BaseFont /%s %s /Encoding /WinAnsiEncoding "
            b"/FontDescriptor << /Type /FontDescriptor /FontName /%s /Flags %d /FontWeight %d "
            b"/ItalicAngle 7 0 R /Ascent 900 /Descent -200 /CapHeight 700 "
            b"/FontBBox [0 -200 1000 900] >> >>"
            % (name.encode(), widths, name.encode(), flags, weight)
            for (name, flags, weight) in (
                _SUBSTITUTES
                if weights is None
                else [(n, f, w) for (n, f, _), w in zip(_SUBSTITUTES, weights, strict=True)]
            )
        ),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
        slant,
    ]
    data = b"%PDF-1.7\n"
    entries = [b"0000000000 65535 f \n"]
    for number, body in enumerate(bodies, start=1):
        entries.append(b"%010d 00000 n \n" % len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = b"xref\n0 %d\n%s" % (len(entries), b"".join(entries))
    trailer = b"trailer\n<< /Size %d /Root 1 0 R >>\n" % len(entries)
    return data + table + trailer + b"startxref\n%d\n%%%%EOF\n" % len(data)


# The file that sets the fonts: the slant, ten digits, stands in one place.
_BEFORE_SLANT, _AFTER_SLANT = _substitutes_file(
    b"BT /Sans 1 Tf (H) Tj /Serif 1 Tf (H) Tj ET",
    b"/FirstChar 72 /LastChar 72 /Widths [0]",
    b"-##########",
).split(b"##########")
# The file that sets them otherwise, to the heaviest weight and a wide H; the
# first time, the fonts are set after it, and the measurement has to see the change.
_BEFORE_UPSET, _AFTER_UPSET = _substitutes_file(
    b"BT /Sans 1 Tf (H) Tj /Serif 1 Tf (H) Tj ET",
    b"/FirstChar 72 /LastChar 72 /Widths [1000]",
    b"-##########",
    (900, 900),
).split(b"##########")
# The file that measures them: three glyphs of each at 1000, whose boxes PDFium
# takes from the fonts as they are, without setting them.
_MEASURE = _substitutes_file(b"BT /Sans 1000 Tf (HNo) Tj /Serif 1000 Tf (HNo) Tj ET", b"", b"0")
# PDFium keeps the outline it made for a glyph, a weight, a width and a slant while
# a font that uses it is open, and then sets nothing. The file's /ItalicAngle is
# minus the slant, which PDFium keys the outline by as it is; the weight and the
# width do not depend on it. A slant not used before makes PDFium set the fonts,
# and keeps one more outline while such a font is open; so the fonts are set only
# where a measurement finds them changed. A file that wrote the same slant and
# weight would have taken that place first: the measurement after finds it, and
# the slants begin at a place of their own for each process, which no file can
# know (issue #241). From 1 to 2**31 - 1: minus it is an int that is not INT_MIN.
_MOST_SLANT = 2**31 - 1
_slant = 1 + secrets.randbelow(_MOST_SLANT)
# Slants tried in a row before the fonts are taken as not set.
_TRIES = 8
# The boxes _measure() gives once the fonts are set; None before the first time.
_settled: tuple[float, ...] | None = None


def _settle_substitutes() -> None:
    """Give PDFium's two variable fonts the weight and width they are set to, as
    the measurement before every page load finds them.

    Called before every page is loaded: a page's glyphs are measured then. Any
    code in the process may have drawn since, also without pdfacts. What PDFium
    measures while it draws, the text of a pattern or of an appearance, is not
    covered (docs/conventions.md, "Fonts").
    """
    global _settled
    if _settled is None:
        _settled = _calibrate()
        return
    if _measure() == _settled:
        return
    for _ in range(_TRIES):
        _set_substitutes()
        if _measure() == _settled:
            return
    raise EngineFailure(FailureKind.OTHER, "PDFium could not reset its substitute fonts")


def _calibrate() -> tuple[float, ...]:
    """The boxes of the fonts as they are set, taken where setting them is seen to
    change what setting them otherwise made of each: a slant a file holds sets
    nothing, and the measurement after it would only repeat the one before."""
    for _ in range(_TRIES):
        _draw_outlines(_BEFORE_UPSET, _AFTER_UPSET)
        upset = _measure()
        _set_substitutes()
        found = _measure()
        if all(map(operator.ne, _shapes(found), _shapes(upset))):
            return found
    raise EngineFailure(FailureKind.OTHER, "PDFium could not reset its substitute fonts")


def _shapes(found: tuple[float, ...]) -> tuple[tuple[float, ...], ...]:
    """For each font, the width and height of the boxes of its three glyphs in a
    measurement, to a thousandth. Unlike the places of the boxes, they do not
    depend on the other font: the second font's glyphs begin where the first
    font's end."""
    sizes = [
        (round(right - left, 3), round(top - bottom, 3))
        for left, right, bottom, top in zip(*[iter(found)] * 4, strict=True)
    ]
    half = len(sizes) // 2
    return tuple(sizes[:half]), tuple(sizes[half:])


def _set_substitutes() -> None:
    """Have PDFium draw an outline of each font with a slant of its own, which sets it."""
    _draw_outlines(_BEFORE_SLANT, _AFTER_SLANT)


def _draw_outlines(before: bytes, after: bytes) -> None:
    """Have PDFium make the outline of H in each font of the file `before`, the
    next slant and `after` make. Each handle is named in the try that closes it,
    and each close in a finally of its own."""
    global _slant
    slant = _slant
    _slant = slant % _MOST_SLANT + 1
    data = b"%s%010d%s" % (before, slant, after)
    raw = page = None
    try:
        raw = pdfium_c.FPDF_LoadMemDocument64(data, len(data), None)
        page = pdfium_c.FPDF_LoadPage(raw, 0) if raw else None
        for number in range(len(_SUBSTITUTES)):
            shown = pdfium_c.FPDFPage_GetObject(page, number) if page else None
            font = pdfium_c.FPDFTextObj_GetFont(shown) if shown else None
            if not font or not pdfium_c.FPDFFont_GetGlyphPath(font, ord("H"), 1.0):
                raise EngineFailure(
                    FailureKind.OTHER, "PDFium could not reset its substitute fonts"
                )
    finally:
        try:
            if page:
                pdfium_c.FPDF_ClosePage(page)
        finally:
            if raw:
                pdfium_c.FPDF_CloseDocument(raw)
            # PDFium reads from the bytes until the document is closed.
            del data


def _measure() -> tuple[float, ...]:
    """The boxes PDFium gives the glyphs of _MEASURE, which depend on how the
    fonts are set and set nothing: PDFium sets them where it makes a width it has
    not kept, and keeps the widths of these glyphs after the first time."""
    raw = page = text = None
    edges = [ctypes.c_double() for _ in range(4)]
    found: list[float] = []
    try:
        raw = pdfium_c.FPDF_LoadMemDocument64(_MEASURE, len(_MEASURE), None)
        page = pdfium_c.FPDF_LoadPage(raw, 0) if raw else None
        text = pdfium_c.FPDFText_LoadPage(page) if page else None
        count = pdfium_c.FPDFText_CountChars(text) if text else -1
        if count != 6:
            raise EngineFailure(FailureKind.OTHER, "PDFium could not measure its substitute fonts")
        for index in range(count):
            if not pdfium_c.FPDFText_GetCharBox(text, index, *edges):
                raise EngineFailure(
                    FailureKind.OTHER, "PDFium could not measure its substitute fonts"
                )
            found += (edge.value for edge in edges)
    finally:
        try:
            if text:
                pdfium_c.FPDFText_ClosePage(text)
        finally:
            try:
                if page:
                    pdfium_c.FPDF_ClosePage(page)
            finally:
                if raw:
                    pdfium_c.FPDF_CloseDocument(raw)
    return tuple(found)


# The most pixels a side of a rendered page may have: PDFium takes it as a C int.
_MOST_PIXELS = 2**31 - 1
# A bitmap whose memory PDFium allocates and pypdfium2 frees, rows packed.
_PACKED_BITMAP = partial(pypdfium2.PdfBitmap.new_foreign, force_packed=True)

# The error codes of FPDF_GetLastError that say something about the input.
_FAILURE_KINDS = {
    pdfium_c.FPDF_ERR_FORMAT: FailureKind.FORMAT,
    pdfium_c.FPDF_ERR_PASSWORD: FailureKind.PASSWORD,
}
# What public/fpdfview.h says each code means.
_ERROR_NAMES = {
    pdfium_c.FPDF_ERR_SUCCESS: "no error",
    pdfium_c.FPDF_ERR_UNKNOWN: "unknown error",
    pdfium_c.FPDF_ERR_FILE: "file not found or could not be opened",
    pdfium_c.FPDF_ERR_FORMAT: "file not in PDF format or corrupted",
    pdfium_c.FPDF_ERR_PASSWORD: "password required or incorrect password",
    pdfium_c.FPDF_ERR_SECURITY: "unsupported security scheme",
    pdfium_c.FPDF_ERR_PAGE: "page not found or content error",
}


@contextmanager
def _translated() -> Iterator[None]:
    """Every exception from the engine as EngineFailure.

    MemoryError passes unchanged, and so does everything that is not an
    Exception, such as KeyboardInterrupt.
    """
    try:
        yield
    except MemoryError:
        raise
    except EngineFailure:
        raise
    except pypdfium2.PdfiumError as error:
        kind = _FAILURE_KINDS.get(getattr(error, "err_code", None), FailureKind.OTHER)
        raise EngineFailure(kind, str(error)) from error
    except Exception as error:
        raise EngineFailure(FailureKind.OTHER, str(error)) from error


def _check_index(index: int, count: int) -> None:
    if not isinstance(index, int) or isinstance(index, bool):
        raise TypeError(f"a page index is an int, not {type(index).__name__}")
    if not 0 <= index < count:
        raise IndexError(f"page index {index} is outside the {count} pages")


class PdfiumDocument:
    """A document opened by PDFium.

    A GeometryReader, a Renderer, an AnnotationViewer, a DrawingReader and a
    TextReader. It holds the native handles; no method returns a pypdfium2
    object. A page is opened for one call and closed before the call returns.
    Only a third, preview-only document gets a form environment.

    Pages are rendered through a second document, opened from the same bytes
    and password when a page is first rendered: drawing an annotation of some
    kinds that has no appearance, PDFium adds one to it, which every later
    read of the document that drew it would see (measured, issue A1).
    """

    def __init__(self, document: pypdfium2.PdfDocument, data: bytes, secret: bytes | None) -> None:
        # Use open(); this takes a document that is already open.
        self._document = document
        # PDFium reads from these bytes for as long as the document is open.
        self._data = data
        # The password as PDFium was given it, for the document that renders;
        # kept for as long as the document is open, as the bytes are.
        self._secret = secret
        # The document that renders, once a page was rendered.
        self._drawing: pypdfium2.PdfDocument | None = None
        self._preview: pypdfium2.PdfDocument | None = None
        self._closed = False

    @classmethod
    def open(cls, data: bytes, password: str | None) -> PdfiumDocument:
        """Open `data` as the file writes it.

        A FORMAT failure also when PDFium could read the file only by
        rebuilding its cross-reference table, which is a repair, and when it
        finds no page (docs/conventions.md, "Damaged files"). Whether every
        page it counts is there is check_pages(), which takes longer.

        The document is loaded through the raw call, not through pypdfium2's
        PdfDocument, which leaves the handle of a document without pages open.
        The handle is wrapped at once, so that pypdfium2 alone closes it: if
        wrapping fails, the handle leaks rather than being closed twice.
        """
        secret = None if password is None else (password + "\x00").encode("utf-8")
        with _translated():
            raw = pdfium_c.FPDF_LoadMemDocument64(data, len(data), secret)
            if not raw:
                code = pdfium_c.FPDF_GetLastError()
                raise EngineFailure(
                    _FAILURE_KINDS.get(code, FailureKind.OTHER),
                    f"PDFium could not load the document: {_ERROR_NAMES.get(code, 'error')} "
                    f"(code {code})",
                )
            document = pypdfium2.PdfDocument(raw)
            try:
                _check_as_written(raw)
            except BaseException:
                # The first failure is the one to report. MemoryError is
                # never swallowed.
                with suppress(EngineFailure), _translated():
                    document.close()
                raise
        return cls(document, data, secret)

    def page_count(self) -> int:
        self._check_open()
        with _translated():
            return len(self._document)

    def security_handler_revision(self) -> int | None:
        """/R of the security handler; None where PDFium reads the file as not
        encrypted. PDFium merges the trailers of the file's sections, so it
        finds /Encrypt in an older one too (measured)."""
        self._check_open()
        with _translated():
            revision = pdfium_c.FPDF_GetSecurityHandlerRevision(self._document.raw)
        return None if revision == -1 else int(revision)

    def check_pages(self) -> None:
        """A FORMAT failure unless PDFium finds a dictionary for every page it counts.

        The count comes from /Count and can promise pages that are not there.
        Each size is read from the page dictionary without loading the page,
        but the time still grows with the page count: the core checks its
        page limit first.
        """
        self._check_open()
        with _translated():
            count = len(self._document)
            size = pdfium_c.FS_SIZEF()
            for index in range(count):
                if not pdfium_c.FPDF_GetPageSizeByIndexF(self._document.raw, index, size):
                    raise EngineFailure(
                        FailureKind.FORMAT,
                        f"PDFium finds no page dictionary for page {index} of the {count} "
                        "it counts",
                    )

    def crop_box(self, index: int) -> Box | None:
        """Local crop coordinates, before intersection with the media box."""
        return self._read_page(index, lambda page: page.get_cropbox(fallback_ok=False))

    def visible_box(self, index: int) -> Box:
        """The crop box intersected with the media box, corners in order.

        Inheritance is resolved and the box is not rotated. A page without a
        usable media box gets US letter, as PDFium assumes.
        """
        return self._read_page(index, _bounding_box)

    def rotation(self, index: int) -> int:
        """0, 90, 180 or 270; PDFium brings other values into that form."""
        return self._read_page(index, lambda page: int(page.get_rotation()))

    def render(
        self,
        index: int,
        *,
        scale: float,
        crop: tuple[float, float, float, float],
        rgb: bool,
        widgets: bool = False,
    ) -> RawBitmap:
        """The page at `scale` pixels per unit, without what `crop` cuts off.

        `scale` is finite and above 0, and `crop` is not negative; the core
        makes sure. The page's own rotation is applied, and the annotations'
        appearances are drawn as PDFium draws them by default. Only previews draw
        the widgets ("Rendering"). Width and
        height are what pypdfium2 makes of the page size, the scale and the
        crop. The pixels are copied out of PDFium's bitmap before it is freed.

        ValueError when the page at this scale is more pixels than PDFium
        addresses, or when less than one pixel is left after the crop.
        """
        rendered = self._read_drawn_page(
            index, lambda page: _rendered(page, scale, crop, rgb), widgets
        )
        if isinstance(rendered, str):
            raise ValueError(rendered)
        return rendered

    def annotation_count(self, index: int) -> int:
        """The number of annotations PDFium counts on the page, every entry."""
        return self._read_page(index, lambda page: int(pdfium_c.FPDFPage_GetAnnotCount(page.raw)))

    def page_drawing(self, index: int, cap: int | None, *, images_only: bool = False) -> Drawing:
        """The paths and images of the page's content, forms expanded, in drawing order.

        Reading stops once `cap` objects are read and another follows; a cap
        below 0 is a ValueError. With `images_only` each path counts and
        occupies a slot without reading its matrix, segments or style.
        """
        _check_cap(cap)
        return self._read_page(index, lambda page: _page_drawing(page, cap, images_only))

    def appearance_drawings(
        self, index: int, cap: int | None, *, images_only: bool = False
    ) -> tuple[AppearanceDrawing | None, ...]:
        """For each entry of the page's /Annots, what PDFium draws as its normal appearance.

        None where PDFium gives no annotation for the entry. `cap` counts the
        objects of all appearances together; reading stops as page_drawing
        stops, and the drawing that stopped is the last one given. PDFium
        parses an appearance when its objects are first asked for. An
        appearance PDFium generated for an annotation that has none is drawn
        only by the document that renders, which is not the one read here
        (issue A1).
        """
        _check_cap(cap)
        return self._read_page(index, lambda page: _appearance_drawings(page, cap, images_only))

    def page_text(self, index: int, cap: int | None) -> PageText:
        """The characters of the page's content, forms expanded, in content order.

        Once `cap` characters are given and another follows, the rest are left
        out; a cap below 0 is a ValueError.
        """
        _check_cap(cap)
        return self._read_page(index, lambda page: _page_text(page, cap))

    def page_text_paints(self, index: int) -> tuple[TextPaint, ...] | None:
        """What PDFium makes of each operator of the page's content that shows
        text, in content order; None where a form lies deeper than PDFium
        reads forms."""
        return self._read_page(index, _page_text_paints)

    def font_evidence(self, index: int) -> tuple[bytes, set[bytes]] | None:
        """One page selected by PDFium, and its embedded TrueType programs
        actually used by text objects. Only called for a suspect page (#344).

        PDFium exposes the program but not the PDF font subtype. Importing
        this page alone gives its declarations even where the original two
        page trees cannot be matched. Never draw or change the source.
        """
        with _translated():
            used = self._read_page(index, _used_programs)
            if not used:
                return None
            data = self.selected_page(index)
            return (data, used) if data else None

    def selected_page(self, index: int) -> bytes | None:
        """Export only the page PDFium selected, under the copy byte bound."""
        with _translated(), pypdfium2.PdfDocument.new() as copy:
            copy.import_pages(self._document, pages=[index])
            return _bounded_copy(copy)

    def bookmark_checks(self, requested):
        self._check_open()
        with _translated():
            return _bookmark_checks(self._document.raw, requested)

    def link_checks(self, index, requests):
        return self._read_page(
            index,
            lambda page: tuple(
                _link_check(self._document.raw, page, i, check) for i, check in requests
            ),
        )

    def meta_text(self, key):
        self._check_open()
        with _translated():
            doc = self._document.raw
            tag = key.encode("ascii")
            size = pdfium_c.FPDF_GetMetaText(doc, tag, None, 0)
            if size >= 2:
                buffer = ctypes.create_string_buffer(size)
                if pdfium_c.FPDF_GetMetaText(doc, tag, buffer, size) == size:
                    return buffer.raw[:-2].decode("utf-16-le", "replace")
        return None

    def page_label(self, index):
        self._check_open()
        with _translated():
            doc = self._document.raw
            size = pdfium_c.FPDF_GetPageLabel(doc, index, None, 0)
            if size >= 2:
                buffer = ctypes.create_string_buffer(size)
                if pdfium_c.FPDF_GetPageLabel(doc, index, buffer, size) == size:
                    return buffer.raw[:-2].decode("utf-16-le", "replace")
        return None

    def annotation_views(self, index: int) -> tuple[AnnotationView | None, ...]:
        """What PDFium reads in each annotation dictionary of the page's /Annots.

        One view per entry PDFium counts, `None` where `FPDFPage_GetAnnot`
        gives no annotation: for a NULL handle the reading functions answer as
        for an annotation without entries, so nothing but the None tells that
        there is no dictionary.
        """
        return self._read_page(index, _annotation_views)

    def close(self) -> None:
        """Close the document. A further call does nothing but finish this one.

        Every other method refuses from the start of the first call, whatever
        happens during it: an interrupt can come after PDFium freed the handle
        and before pypdfium2 forgot it. A close that was interrupted before
        pypdfium2 began is finished; pypdfium2 frees the handle at most once.
        Interrupted after pypdfium2 began and before it reached PDFium, the
        handle leaks, which is the lesser harm than freeing it twice.
        """
        self._closed = True
        documents = [self._document]
        if self._drawing is not None:
            documents.insert(0, self._drawing)
        if self._preview is not None:
            documents.insert(0, self._preview)
        try:
            with _translated():
                close_each(*documents)
        finally:
            self._secret = None
            # PDFium may read from the bytes until all documents are closed.
            if not any(document.raw for document in documents):
                self._drawing = self._preview = None
                self._data = b""

    def _check_open(self) -> None:
        # The backend's own flag: what the engine does with a closed handle
        # is not something to rely on.
        if self._closed:
            raise EngineFailure(FailureKind.OTHER, "closed")

    def _read_page(self, index: int, read: Callable[[pypdfium2.PdfPage], T]) -> T:
        count = self.page_count()
        _check_index(index, count)
        with _translated():
            _settle_substitutes()
            page = self._document[index]
            try:
                return read(page)
            finally:
                page.close()

    def _read_drawn_page(
        self, index: int, read: Callable[[pypdfium2.PdfPage], T], widgets: bool
    ) -> T:
        """As _read_page, the page taken from the document that renders."""
        count = self.page_count()
        _check_index(index, count)
        with _translated():
            if widgets and versions().flags:
                raise EngineFailure(
                    FailureKind.OTHER, "widget preview requires PDFium without optional features"
                )
            drawing = self._preview if widgets else self._drawing
            if drawing is None:
                # The same bytes opened as open() opened them, which they were.
                raw = pdfium_c.FPDF_LoadMemDocument64(self._data, len(self._data), self._secret)
                if not raw:
                    code = pdfium_c.FPDF_GetLastError()
                    raise EngineFailure(
                        _FAILURE_KINDS.get(code, FailureKind.OTHER),
                        f"PDFium could not load the document to render: "
                        f"{_ERROR_NAMES.get(code, 'error')} (code {code})",
                    )
                drawing = pypdfium2.PdfDocument(raw)
                if widgets:
                    try:
                        # Version 2, all callbacks and the JavaScript platform null.
                        config = pdfium_c.FPDF_FORMFILLINFO()
                        config.version = 2
                        drawing.init_forms(config)
                    except BaseException:
                        drawing.close()
                        raise
                    self._preview = drawing
                else:
                    self._drawing = drawing
            _settle_substitutes()
            page = drawing[index]
            try:
                return read(page)
            finally:
                page.close()


_IDENTITY: Transform = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
# PDFium reads forms 40 levels deep in a page's content and in an appearance;
# a form drawn deeper is an object without children (measured, issue G3).
_FORM_LEVELS = 40


def _used_programs(page: pypdfium2.PdfPage) -> set[bytes]:
    """Font handles are borrowed from text objects and live only on this page."""
    seen: set[int] = set()
    used: set[bytes] = set()
    left = FONT_BYTES
    for i, obj in enumerate(page.get_objects(max_depth=_FORM_LEVELS + 1)):
        if i >= 16384:
            break
        if obj.type != pdfium_c.FPDF_PAGEOBJ_TEXT:
            continue
        font = pdfium_c.FPDFTextObj_GetFont(obj.raw)
        if not font or (address := ctypes.addressof(font.contents)) in seen:
            continue
        seen.add(address)
        if pdfium_c.FPDFFont_GetIsEmbedded(font) != 1:
            continue
        size = ctypes.c_size_t()
        if not pdfium_c.FPDFFont_GetFontData(font, None, 0, ctypes.byref(size)):
            continue
        n = size.value
        if not 12 <= n <= left:
            continue
        left -= n
        buffer = (ctypes.c_ubyte * n)()
        if pdfium_c.FPDFFont_GetFontData(font, buffer, n, ctypes.byref(size)) and size.value == n:
            if bytes(buffer[:4]) in (b"\x00\x01\x00\x00", b"true"):
                used.add(bytes(buffer))
    return used


def _bounded_copy(copy: pypdfium2.PdfDocument) -> bytes | None:
    """Stop collecting the single-page PDF at 8 MiB, even if saving continues."""
    out = bytearray()
    failed: list[BaseException] = []
    full = False

    def write(_, data, size):
        nonlocal full
        if full or failed or len(out) + size > 8 * 1024 * 1024:
            full = True
            return 0
        try:
            out.extend(ctypes.string_at(data, size))
        except BaseException as error:
            # A ctypes callback cannot propagate an exception to its caller.
            failed.append(error)
            return 0
        return 1

    writer = pdfium_c.FPDF_FILEWRITE()
    writer.version = 1
    writer.WriteBlock = type(writer.WriteBlock)(write)
    saved = pdfium_c.FPDF_SaveAsCopy(copy.raw, ctypes.byref(writer), 0)
    if failed:
        raise failed[0]
    return bytes(out) if saved and not full else None


def _check_cap(cap: int | None) -> None:
    if cap is not None and cap < 0:
        raise ValueError(f"a cap is 0 or more, not {cap}")


class _Budget:
    """How many more objects, or characters, may be read."""

    def __init__(self, cap: int | None) -> None:
        self.left = cap
        self.stopped = False

    def take(self) -> bool:
        """False, and stopped, when the cap is used up."""
        if self.left is None:
            return True
        if self.left == 0:
            self.stopped = True
            return False
        self.left -= 1
        return True


def _count(value: int, what: str) -> int:
    """A count PDFium gives; an engine failure where it gives -1 instead."""
    if value < 0:
        raise EngineFailure(FailureKind.OTHER, f"PDFium gives no count of {what}")
    return value


class _Found:
    """The objects of one drawing so far, and whether a form lay too deep."""

    def __init__(self, images_only: bool) -> None:
        self.images_only = images_only
        self.objects: list[DrawnPath | DrawnImage | None] = []
        self.too_deep = False

    def drawing(self, budget: _Budget) -> Drawing:
        return Drawing(objects=tuple(self.objects), stopped=budget.stopped, too_deep=self.too_deep)


def _page_drawing(page: pypdfium2.PdfPage, cap: int | None, images_only: bool) -> Drawing:
    budget = _Budget(cap)
    found = _Found(images_only)
    raw = page.raw
    for i in range(_count(pdfium_c.FPDFPage_CountObjects(raw), "the page's objects")):
        if not _walk(pdfium_c.FPDFPage_GetObject(raw, i), _IDENTITY, 0, raw, found, budget):
            break
    return found.drawing(budget)


def _page_text(page: pypdfium2.PdfPage, cap: int | None) -> PageText:
    objects, too_deep = _text_objects(page.raw)
    order = {address: position for position, (address, _) in enumerate(objects)}
    found: list[tuple[int, int]] = []
    textpage = page.get_textpage()
    try:
        raw = textpage.raw
        for i in range(_count(pdfium_c.FPDFText_CountChars(raw), "the page's characters")):
            generated = pdfium_c.FPDFText_IsGenerated(raw, i)
            if generated == -1:
                raise EngineFailure(
                    FailureKind.OTHER, "PDFium does not say whether a character is its own"
                )
            if generated == 1:
                continue
            obj = pdfium_c.FPDFText_GetTextObject(raw, i)
            if not obj:
                # In right-to-left text PDFium puts in spaces of its own for
                # which IsGenerated answers 0 (measured, issue #210): they
                # have no text object and are none of the page's characters,
                # as the characters it flags generated are not.
                if pdfium_c.FPDFText_GetUnicode(raw, i) == 0x20:
                    continue
                raise EngineFailure(
                    FailureKind.OTHER, "PDFium gives a character of no text object on the page"
                )
            position = order.get(ctypes.cast(obj, ctypes.c_void_p).value)
            if position is None:
                raise EngineFailure(
                    FailureKind.OTHER,
                    "PDFium gives a character whose text object is not among the page's",
                )
            found.append((position, i))
        found.sort()
        budget = _Budget(cap)
        characters: list[TextCharacter] = []
        fonts: dict[int, tuple[float | None, float | None]] = {}
        for _, i in found:
            if not budget.take():
                break
            characters.append(_character(raw, i, fonts))
    finally:
        textpage.close()
    return PageText(characters=tuple(characters), stopped=budget.stopped, too_deep=too_deep)


def _answer(value: int) -> bool | None:
    """1 as True, 0 as False, and -1, PDFium's failure, as None."""
    return {1: True, 0: False}.get(value)


def _character(
    textpage: pdfium_c.FPDF_TEXTPAGE,
    index: int,
    fonts: dict[int, tuple[float | None, float | None]],
) -> TextCharacter:
    x, y = ctypes.c_double(), ctypes.c_double()
    origin = None
    if pdfium_c.FPDFText_GetCharOrigin(textpage, index, ctypes.byref(x), ctypes.byref(y)):
        origin = (x.value, y.value)
    m = pdfium_c.FS_MATRIX()
    matrix = None
    if pdfium_c.FPDFText_GetMatrix(textpage, index, ctypes.byref(m)):
        matrix = (m.a, m.b, m.c, m.d, m.e, m.f)
    rect = pdfium_c.FS_RECTF()
    loose_box = None
    if pdfium_c.FPDFText_GetLooseCharBox(textpage, index, ctypes.byref(rect)):
        loose_box = (rect.left, rect.bottom, rect.right, rect.top)
    obj = pdfium_c.FPDFText_GetTextObject(textpage, index)
    font_size = None
    render_mode = None
    ascent: float | None = None
    descent: float | None = None
    if obj:
        font_size = pdfium_c.FPDFText_GetFontSize(textpage, index)
        mode = pdfium_c.FPDFTextObj_GetTextRenderMode(obj)
        render_mode = mode if mode >= 0 else None
        ascent, descent = _font_metrics(obj, fonts)
    return TextCharacter(
        code=pdfium_c.FPDFText_GetUnicode(textpage, index),
        map_error=_answer(pdfium_c.FPDFText_HasUnicodeMapError(textpage, index)),
        hyphen=_answer(pdfium_c.FPDFText_IsHyphen(textpage, index)),
        origin=origin,
        matrix=matrix,
        font_size=font_size,
        loose_box=loose_box,
        render_mode=render_mode,
        ascent=ascent,
        descent=descent,
    )


def _font_metrics(
    obj: pdfium_c.FPDF_PAGEOBJECT, fonts: dict[int, tuple[float | None, float | None]]
) -> tuple[float | None, float | None]:
    """The ascent and descent of the text object's font, per unit of font size.

    Asked at size 1000, where PDFium's metrics in thousandths come back whole,
    and divided by 1000.
    """
    font = pdfium_c.FPDFTextObj_GetFont(obj)
    if not font:
        return None, None
    key = ctypes.addressof(font.contents)
    if key not in fonts:
        ascent, descent = ctypes.c_float(), ctypes.c_float()
        fonts[key] = (
            ascent.value / 1000
            if pdfium_c.FPDFFont_GetAscent(font, 1000.0, ctypes.byref(ascent))
            else None,
            descent.value / 1000
            if pdfium_c.FPDFFont_GetDescent(font, 1000.0, ctypes.byref(descent))
            else None,
        )
    return fonts[key]


def _page_text_paints(page: pypdfium2.PdfPage) -> tuple[TextPaint, ...] | None:
    objects, too_deep = _text_objects(page.raw)
    if too_deep:
        return None
    paints: list[TextPaint] = []
    for address, outer in objects:
        obj = ctypes.cast(address, pdfium_c.FPDF_PAGEOBJECT)
        own = _matrix(obj)
        origin = None if own is None or outer is None else _then(own, outer)[4:]
        paints.append(TextPaint(origin, _colour(pdfium_c.FPDFPageObj_GetFillColor, obj)))
    return tuple(paints)


def _text_objects(
    page: pdfium_c.FPDF_PAGE,
) -> tuple[list[tuple[int, Transform | None]], bool]:
    """Each text object of the page's content in content order, its address
    with the matrix of the forms it lies in, None where PDFium gives none; and
    whether a form lies deeper than PDFium reads forms."""
    found: list[tuple[int, Transform | None]] = []
    too_deep = False
    count = _count(pdfium_c.FPDFPage_CountObjects(page), "the page's objects")
    pending: list[tuple] = [
        (pdfium_c.FPDFPage_GetObject(page, i), 0, _IDENTITY) for i in reversed(range(count))
    ]
    while pending:
        obj, level, outer = pending.pop()
        if not obj:
            raise EngineFailure(FailureKind.OTHER, "PDFium gives no object at an index it counts")
        kind = pdfium_c.FPDFPageObj_GetType(obj)
        if kind == pdfium_c.FPDF_PAGEOBJ_TEXT:
            found.append((ctypes.cast(obj, ctypes.c_void_p).value, outer))
        elif kind == pdfium_c.FPDF_PAGEOBJ_FORM:
            if level >= _FORM_LEVELS:
                too_deep = True
                continue
            count = _count(pdfium_c.FPDFFormObj_CountObjects(obj), "a form's objects")
            own = _matrix(obj)
            inner = None if own is None or outer is None else _then(own, outer)
            pending.extend(
                (pdfium_c.FPDFFormObj_GetObject(obj, i), level + 1, inner)
                for i in reversed(range(count))
            )
    return found, too_deep


def _appearance_drawings(
    page: pypdfium2.PdfPage, cap: int | None, images_only: bool
) -> tuple[AppearanceDrawing | None, ...]:
    budget = _Budget(cap)
    drawings: list[AppearanceDrawing | None] = []
    raw = page.raw
    for index in range(pdfium_c.FPDFPage_GetAnnotCount(raw)):
        annot = pdfium_c.FPDFPage_GetAnnot(raw, index)
        if not annot:
            drawings.append(None)
            continue
        try:
            found = _Found(images_only)
            count = _count(pdfium_c.FPDFAnnot_GetObjectCount(annot), "an appearance's objects")
            for i in range(count):
                obj = pdfium_c.FPDFAnnot_GetObject(annot, i)
                if not _walk(obj, _IDENTITY, 0, raw, found, budget):
                    break
            drawings.append(
                AppearanceDrawing(
                    index=index,
                    appearance_text=_appearance_text(annot),
                    flags=pdfium_c.FPDFAnnot_GetFlags(annot),
                    drawing=found.drawing(budget),
                )
            )
        finally:
            pdfium_c.FPDFPage_CloseAnnot(annot)
        if budget.stopped:
            break
    return tuple(drawings)


def _walk(
    obj: pdfium_c.FPDF_PAGEOBJECT,
    outer: Transform | None,
    level: int,
    page: pdfium_c.FPDF_PAGE,
    found: _Found,
    budget: _Budget,
) -> bool:
    """Add the paths and images of `obj`, a form's in order; False once the cap is used up.

    `level` counts the forms that hold `obj`.
    """
    if not obj:
        raise EngineFailure(FailureKind.OTHER, "PDFium gives no object at an index it counts")
    kind = pdfium_c.FPDFPageObj_GetType(obj)
    if kind not in (
        pdfium_c.FPDF_PAGEOBJ_FORM,
        pdfium_c.FPDF_PAGEOBJ_PATH,
        pdfium_c.FPDF_PAGEOBJ_IMAGE,
    ):
        return True
    if kind != pdfium_c.FPDF_PAGEOBJ_FORM:
        if not budget.take():
            return False
        if found.images_only and kind == pdfium_c.FPDF_PAGEOBJ_PATH:
            found.objects.append(None)
            return True
    own = _matrix(obj)
    matrix = None if own is None or outer is None else _then(own, outer)
    if kind == pdfium_c.FPDF_PAGEOBJ_FORM:
        if level >= _FORM_LEVELS:
            found.too_deep = True
            return True
        for i in range(_count(pdfium_c.FPDFFormObj_CountObjects(obj), "a form's objects")):
            child = pdfium_c.FPDFFormObj_GetObject(obj, i)
            if not _walk(child, matrix, level + 1, page, found, budget):
                return False
        return True
    found.objects.append(
        _path(obj, matrix, level)
        if kind == pdfium_c.FPDF_PAGEOBJ_PATH
        else _image(obj, matrix, page)
    )
    return True


def _matrix(obj: pdfium_c.FPDF_PAGEOBJECT) -> Transform | None:
    m = pdfium_c.FS_MATRIX()
    if not pdfium_c.FPDFPageObj_GetMatrix(obj, ctypes.byref(m)):
        return None
    return (m.a, m.b, m.c, m.d, m.e, m.f)


def _then(first: Transform, second: Transform) -> Transform:
    """The transform that applies `first`, then `second`."""
    a1, b1, c1, d1, e1, f1 = first
    a2, b2, c2, d2, e2, f2 = second
    return (
        a2 * a1 + c2 * b1,
        b2 * a1 + d2 * b1,
        a2 * c1 + c2 * d1,
        b2 * c1 + d2 * d1,
        a2 * e1 + c2 * f1 + e2,
        b2 * e1 + d2 * f1 + f2,
    )


def _path(obj: pdfium_c.FPDF_PAGEOBJECT, matrix: Transform | None, level: int) -> DrawnPath:
    fill_mode, stroke = ctypes.c_int(), ctypes.c_int()
    drawn = pdfium_c.FPDFPath_GetDrawMode(obj, ctypes.byref(fill_mode), ctypes.byref(stroke))
    width, phase = ctypes.c_float(), ctypes.c_float()
    has_width = pdfium_c.FPDFPageObj_GetStrokeWidth(obj, ctypes.byref(width))
    has_phase = pdfium_c.FPDFPageObj_GetDashPhase(obj, ctypes.byref(phase))
    return DrawnPath(
        matrix=matrix,
        segments=_segments(obj),
        fill_mode=fill_mode.value if drawn else None,
        stroke=bool(stroke.value) if drawn else None,
        fill_colour=_colour(pdfium_c.FPDFPageObj_GetFillColor, obj),
        stroke_colour=_colour(pdfium_c.FPDFPageObj_GetStrokeColor, obj),
        width=width.value if has_width else None,
        dash=_dash(obj),
        dash_phase=phase.value if has_phase else None,
        cap=_style(pdfium_c.FPDFPageObj_GetLineCap(obj)),
        join=_style(pdfium_c.FPDFPageObj_GetLineJoin(obj)),
        form_depth=level,
        clip_count=_clip_count(obj),
    )


def _clip_count(obj: pdfium_c.FPDF_PAGEOBJECT) -> int | None:
    """Path clips PDFium counts for `obj`; None where PDFium gives none.

    The clip handle is borrowed and stays in this module (the caller never
    takes ownership, and never closes it). FPDFClipPath_CountPaths returns
    -1 when the clip path has none, given here as 0; any other negative
    number, or a NULL clip handle, fails this path's count alone (None).
    """
    clip = pdfium_c.FPDFPageObj_GetClipPath(obj)
    if not clip:
        return None
    count = pdfium_c.FPDFClipPath_CountPaths(clip)
    if count == -1:
        return 0
    return count if count >= 0 else None


def _style(value: int) -> int | None:
    """A line cap or join; None for PDFium's -1, which it gives when it has none."""
    return value if value >= 0 else None


def _segments(obj: pdfium_c.FPDF_PAGEOBJECT) -> tuple[tuple[int, float, float, bool], ...] | None:
    count = pdfium_c.FPDFPath_CountSegments(obj)
    if count < 0:
        return None
    segments = []
    x, y = ctypes.c_float(), ctypes.c_float()
    for i in range(count):
        segment = pdfium_c.FPDFPath_GetPathSegment(obj, i)
        if not segment or not pdfium_c.FPDFPathSegment_GetPoint(
            segment, ctypes.byref(x), ctypes.byref(y)
        ):
            return None
        segments.append(
            (
                pdfium_c.FPDFPathSegment_GetType(segment),
                x.value,
                y.value,
                bool(pdfium_c.FPDFPathSegment_GetClose(segment)),
            )
        )
    return tuple(segments)


def _dash(obj: pdfium_c.FPDF_PAGEOBJECT) -> tuple[float, ...] | None:
    count = pdfium_c.FPDFPageObj_GetDashCount(obj)
    if count < 0:
        return None
    lengths = (ctypes.c_float * count)()
    if count and not pdfium_c.FPDFPageObj_GetDashArray(obj, lengths, count):
        return None
    return tuple(lengths)


def _colour(
    get: Callable[..., int], obj: pdfium_c.FPDF_PAGEOBJECT
) -> tuple[int, int, int, int] | None:
    r, g, b, a = (ctypes.c_uint() for _ in range(4))
    if not get(obj, ctypes.byref(r), ctypes.byref(g), ctypes.byref(b), ctypes.byref(a)):
        return None
    return (r.value, g.value, b.value, a.value)


def _image(
    obj: pdfium_c.FPDF_PAGEOBJECT, matrix: Transform | None, page: pdfium_c.FPDF_PAGE
) -> DrawnImage:
    meta = pdfium_c.FPDF_IMAGEOBJ_METADATA()
    if not pdfium_c.FPDFImageObj_GetImageMetadata(obj, page, ctypes.byref(meta)):
        return DrawnImage(
            matrix=matrix, width=None, height=None, colour_space=None, bits_per_pixel=None
        )
    return DrawnImage(
        matrix=matrix,
        width=meta.width,
        height=meta.height,
        colour_space=meta.colorspace,
        bits_per_pixel=meta.bits_per_pixel,
    )


def _appearance_text(annot: pdfium_c.FPDF_ANNOTATION) -> str:
    """FPDFAnnot_GetAP, normal mode, as text; "" where PDFium gives none."""
    mode = pdfium_c.FPDF_ANNOT_APPEARANCEMODE_NORMAL
    needed = pdfium_c.FPDFAnnot_GetAP(annot, mode, None, 0)
    if needed <= 2:
        return ""
    buffer = ctypes.create_string_buffer(needed)
    pdfium_c.FPDFAnnot_GetAP(
        annot, mode, ctypes.cast(buffer, ctypes.POINTER(pdfium_c.FPDF_WCHAR)), needed
    )
    return buffer.raw[:-2].decode("utf-16-le", "surrogatepass")


def _annotation_views(page: pypdfium2.PdfPage) -> tuple[AnnotationView | None, ...]:
    views: list[AnnotationView | None] = []
    for index in range(pdfium_c.FPDFPage_GetAnnotCount(page.raw)):
        views.append(_annotation_view(page, index))
    return tuple(views)


def _annotation_view(page: pypdfium2.PdfPage, index: int) -> AnnotationView | None:
    annot = pdfium_c.FPDFPage_GetAnnot(page.raw, index)
    if not annot:
        return None
    try:
        rect: Box | None = None
        bounds = pdfium_c.FS_RECTF()
        if pdfium_c.FPDFAnnot_GetRect(annot, ctypes.byref(bounds)):
            rect = (bounds.left, bounds.bottom, bounds.right, bounds.top)
        values = {
            key: (pdfium_c.FPDFAnnot_GetValueType(annot, key), _annot_text(annot, key))
            for key in (b"V", b"DV", b"TU", b"FT")
        }
        return AnnotationView(
            index=index,
            widget=pdfium_c.FPDFAnnot_GetSubtype(annot) == pdfium_c.FPDF_ANNOT_WIDGET,
            rect=rect,
            flags=pdfium_c.FPDFAnnot_GetFlags(annot),
            t_type=pdfium_c.FPDFAnnot_GetValueType(annot, b"T"),
            t=_annot_text(annot, b"T"),
            as_type=pdfium_c.FPDFAnnot_GetValueType(annot, b"AS"),
            as_text=_annot_text(annot, b"AS"),
            parent_type=pdfium_c.FPDFAnnot_GetValueType(annot, b"Parent"),
            values=MappingProxyType(values),
        )
    finally:
        pdfium_c.FPDFPage_CloseAnnot(annot)


def _annot_text(annot: pdfium_c.FPDF_ANNOTATION, key: bytes) -> str:
    """FPDFAnnot_GetStringValue as text: UTF-16 with lone surrogates kept."""
    needed = pdfium_c.FPDFAnnot_GetStringValue(annot, key, None, 0)
    if needed <= 2:
        return ""
    buffer = ctypes.create_string_buffer(needed)
    pdfium_c.FPDFAnnot_GetStringValue(
        annot, key, ctypes.cast(buffer, ctypes.POINTER(pdfium_c.FPDF_WCHAR)), needed
    )
    return buffer.raw[:-2].decode("utf-16-le", "surrogatepass")


def _check_as_written(raw: pdfium_c.FPDF_DOCUMENT) -> None:
    """A FORMAT failure when PDFium repaired the document or finds no page."""
    if pdfium_c.FPDF_GetPageCount(raw) < 1:
        raise EngineFailure(FailureKind.FORMAT, "PDFium finds no page in the document")
    if not pdfium_c.FPDF_DocumentHasValidCrossReferenceTable(raw):
        raise EngineFailure(
            FailureKind.FORMAT,
            "PDFium could read the document only by rebuilding its cross-reference table",
        )


def _rendered(
    page: pypdfium2.PdfPage, scale: float, crop: tuple[float, float, float, float], rgb: bool
) -> RawBitmap | str:
    """The page drawn and copied, or why nothing was drawn.

    The page's size in pixels goes to PDFium as a C int. pypdfium2 raises
    ValueError when less than one pixel is left after the crop, before it
    makes a bitmap; for the options used here it has no other.

    The bitmap is one PDFium allocates, which pypdfium2 frees on close, and
    PDFium refuses one of more than 2^31 - 1 bytes before it takes memory.
    For pypdfium2's default bitmap Python allocates the buffer first, and
    PDFium then draws into larger ones too (measured, 46341 x 46341 grey
    pixels). Its rows are packed: PDFium would pad them to four bytes that it
    never draws. RGB is PDFium's BGR with the byte order reversed.
    """
    width, height = page.get_width() * scale, page.get_height() * scale
    if not (width <= _MOST_PIXELS and height <= _MOST_PIXELS):
        return f"at scale {scale} the page is {width} x {height} pixels, more than PDFium addresses"
    # Every bitmap made is closed here, under the engine lock, also when an
    # interrupt arrives inside pypdfium2 before it returns the bitmap. Not
    # covered: an interrupt while pypdfium2 makes the bitmap, which leaks the
    # handle or leaves it to pypdfium2's finalizer, outside the lock.
    made: list[pypdfium2.PdfBitmap] = []

    def make(*args: object, **kwargs: object) -> pypdfium2.PdfBitmap:
        made.append(_PACKED_BITMAP(*args, **kwargs))
        # pypdfium2 warns that closing frees memory a caller may still use. The
        # pixels are copied before the bitmap is closed, and it goes nowhere else.
        made[-1].warn_on_close = False
        return made[-1]

    try:
        try:
            bitmap = page.render(
                scale=scale, crop=crop, grayscale=not rgb, rev_byteorder=rgb, bitmap_maker=make
            )
        except ValueError:
            return f"at scale {scale} less than one pixel is left after the crop {crop}"
        return RawBitmap(
            width=bitmap.width,
            height=bitmap.height,
            row_length=bitmap.stride,
            channels=bitmap.n_channels,
            data=bytes(bitmap.buffer),
        )
    finally:
        for made_bitmap in made:
            made_bitmap.close()


def _bounding_box(page: pypdfium2.PdfPage) -> Box:
    rect = pdfium_c.FS_RECTF()
    if not pdfium_c.FPDF_GetPageBoundingBox(page.raw, rect):
        raise EngineFailure(FailureKind.OTHER, "FPDF_GetPageBoundingBox failed")
    return (float(rect.left), float(rect.bottom), float(rect.right), float(rect.top))


def _checked_destination(doc, dest, action):
    if not dest and action and pdfium_c.FPDFAction_GetType(action) == pdfium_c.PDFACTION_GOTO:
        dest = pdfium_c.FPDFAction_GetDest(doc, action)
    if dest:
        page = pdfium_c.FPDFDest_GetDestPageIndex(doc, dest)
        count = ctypes.c_ulong()
        values = (ctypes.c_float * 4)()
        mode = pdfium_c.FPDFDest_GetView(dest, ctypes.byref(count), values)
        return CheckedTarget(page if page >= 0 else None, mode, tuple(values[: count.value]))
    if action and pdfium_c.FPDFAction_GetType(action) == pdfium_c.PDFACTION_URI:
        size = pdfium_c.FPDFAction_GetURIPath(doc, action, None, 0)
        if size:
            buffer = ctypes.create_string_buffer(size)
            if pdfium_c.FPDFAction_GetURIPath(doc, action, buffer, size) == size:
                return CheckedTarget(uri=buffer.raw[:-1])
    return CheckedTarget()


def _link_check(doc, page, position, check_target):
    annot = pdfium_c.FPDFPage_GetAnnot(page.raw, position)
    if not annot:
        return None, None
    try:
        link = pdfium_c.FPDFAnnot_GetLink(annot)
        if not link:
            return None, None
        target = None
        if check_target:
            target = _checked_destination(
                doc, pdfium_c.FPDFLink_GetDest(doc, link), pdfium_c.FPDFLink_GetAction(link)
            )
        count = pdfium_c.FPDFLink_CountQuadPoints(link)
        if not 0 <= count <= 65536:
            return target, None
        points = []
        for i in range(count):
            quad = pdfium_c.FS_QUADPOINTSF()
            if not pdfium_c.FPDFLink_GetQuadPoints(link, i, quad):
                return target, None
            points.extend((quad.x1, quad.y1, quad.x2, quad.y2, quad.x3, quad.y3, quad.x4, quad.y4))
        return target, tuple(points)
    finally:
        pdfium_c.FPDFPage_CloseAnnot(annot)


def _bookmark_checks(doc, requested):
    # The validated QPDF count bounds even a cyclic PDFium traversal.
    result = []
    stack = [(None, pdfium_c.FPDFBookmark_GetFirstChild(doc, None))]
    while stack:
        parent, item = stack.pop()
        if not item:
            continue
        index = len(result)
        if index >= len(requested):
            return None
        stack.append((parent, pdfium_c.FPDFBookmark_GetNextSibling(doc, item)))
        stack.append((index, pdfium_c.FPDFBookmark_GetFirstChild(doc, item)))
        size = pdfium_c.FPDFBookmark_GetTitle(item, None, 0)
        title = None
        if size >= 2:
            buffer = ctypes.create_string_buffer(size)
            if pdfium_c.FPDFBookmark_GetTitle(item, buffer, size) == size:
                title = buffer.raw[:-2].decode("utf-16-le", "replace")
        check = None
        if requested[index]:
            check = _checked_destination(
                doc, pdfium_c.FPDFBookmark_GetDest(doc, item), pdfium_c.FPDFBookmark_GetAction(item)
            )
        result.append(BookmarkCheck(parent, title, check))
    return tuple(result)
