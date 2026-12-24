"""pypdfium2: its classes, and where they have no question, one function of PDFium's C
interface, which it publishes as `pypdfium2.raw`."""

import ctypes
import math
import sys
from collections.abc import Iterator
from contextlib import contextmanager

import pypdfium2
import pypdfium2.raw as c
from asking import Failed, LowLevel, NeedsPassword, NotKnown, answer, measure


def page_of(path: str) -> pypdfium2.PdfPage:
    document = pypdfium2.PdfDocument(path)
    document.init_forms()
    return document[0]


def words(path: str) -> list[str]:
    return page_of(path).get_textpage().get_text_range().split()


def locked(path: str) -> list[str]:
    try:
        return words(path)
    except pypdfium2.PdfiumError as error:
        if "Incorrect password" in str(error):
            raise NeedsPassword(str(error)) from error
        raise


def done(result: int, function: str) -> None:
    """PDFium's functions return 0 where they fail."""
    if not result:
        raise Failed(f"{function} returns 0")


def known_text(path: str) -> str:
    textpage = page_of(path).get_textpage()
    marks = [c.FPDFText_HasUnicodeMapError(textpage, i) for i in range(textpage.count_chars())]
    if -1 in marks:
        raise Failed("FPDFText_HasUnicodeMapError returns -1")
    if 1 in marks:
        raise NotKnown("FPDFText_HasUnicodeMapError")
    return textpage.get_text_range()


def render_mode(path: str) -> int:
    mode = c.FPDFTextObj_GetTextRenderMode(objects(path, c.FPDF_PAGEOBJ_TEXT)[0])
    if mode == c.FPDF_TEXTRENDERMODE_UNKNOWN:
        raise Failed("FPDFTextObj_GetTextRenderMode returns FPDF_TEXTRENDERMODE_UNKNOWN")
    return mode


def objects(path: str, kind: int) -> list[pypdfium2.PdfObject]:
    return list(page_of(path).get_objects([kind]))


def first_letters(letter: str):
    def ask(path: str) -> list:
        textpage = page_of(path).get_textpage()
        found = []
        for index in range(textpage.count_chars()):
            if chr(c.FPDFText_GetUnicode(textpage, index)) == letter:
                x, y = ctypes.c_double(), ctypes.c_double()
                done(c.FPDFText_GetCharOrigin(textpage, index, x, y), "FPDFText_GetCharOrigin")
                found.append([x.value, y.value])
        return found

    return ask


def rectangle(path: str) -> list:
    (found,) = objects(path, c.FPDF_PAGEOBJ_PATH)
    matrix = found.get_matrix()
    points = []
    for index in range(4):
        x, y = ctypes.c_float(), ctypes.c_float()
        segment = c.FPDFPath_GetPathSegment(found, index)
        done(c.FPDFPathSegment_GetPoint(segment, x, y), "FPDFPathSegment_GetPoint")
        points.append(list(matrix.on_point(x.value, y.value)))
    return sorted(points)


def line_width(path: str) -> float:
    (found,) = objects(path, c.FPDF_PAGEOBJ_PATH)
    width = ctypes.c_float()
    done(c.FPDFPageObj_GetStrokeWidth(found, width), "FPDFPageObj_GetStrokeWidth")
    matrix = found.get_matrix()
    return width.value * math.hypot(matrix.a, matrix.b)


def image_boxes(path: str) -> list:
    return sorted(list(image.get_bounds()) for image in objects(path, c.FPDF_PAGEOBJ_IMAGE))


def wide(function, *arguments) -> str:
    """The text of a function that fills a buffer of UTF-16 and returns its size in bytes."""
    size = function(*arguments, None, 0)
    done(size, function.__name__)
    buffer = ctypes.create_string_buffer(size)
    done(
        function(*arguments, ctypes.cast(buffer, ctypes.POINTER(c.FPDF_WCHAR)), size),
        function.__name__,
    )
    return buffer.raw[: size - 2].decode("utf-16-le")


@contextmanager
def annotation(path: str) -> Iterator[tuple]:
    """The document's form environment and the first annotation of its page."""
    page = page_of(path)
    found = c.FPDFPage_GetAnnot(page, 0)
    if not found:
        raise Failed("FPDFPage_GetAnnot returns NULL")
    try:
        yield page.formenv, found
    finally:
        c.FPDFPage_CloseAnnot(found)


def entries(*keys: bytes):
    """The strings or names the annotation's own dictionary holds."""

    def ask(path: str) -> list[str]:
        with annotation(path) as (_, found):
            return [wide(c.FPDFAnnot_GetStringValue, found, key) for key in keys]

    return ask


def field_value(path: str) -> str:
    with annotation(path) as (forms, found):
        return wide(c.FPDFAnnot_GetFormFieldValue, forms, found)


def partial_names(path: str) -> list[str]:
    """The full name without the field's own /T; what is left is one name where it holds
    no period."""
    with annotation(path) as (forms, found):
        full = wide(c.FPDFAnnot_GetFormFieldName, forms, found)
        own = wide(c.FPDFAnnot_GetStringValue, found, b"T")
    parent = full.removesuffix("." + own)
    if parent == full or not parent or "." in parent:
        raise Failed(f"{full!r} cannot be told apart with {own!r}")
    return [parent, own]


def time_open_pages(path: str, password: str | None) -> int:
    doc = pypdfium2.PdfDocument(path, password=password)
    try:
        return len(doc)
    finally:
        doc.close()


def time_fields(path: str, password: str | None) -> int:
    """Widget annotations of every page after init_forms(), as PDFium reads them.

    A negative FPDFPage_GetAnnotCount or a null FPDFPage_GetAnnot handle for an
    index inside that count is a failure of the file (`Failed`), never zero
    widgets and never a skipped annotation.
    """
    doc = pypdfium2.PdfDocument(path, password=password)
    count = 0
    try:
        doc.init_forms()
        for i in range(len(doc)):
            page = doc[i]
            try:
                n_annots = c.FPDFPage_GetAnnotCount(page.raw)
                if n_annots < 0:
                    raise Failed(f"FPDFPage_GetAnnotCount returned {n_annots} on page {i}")
                for j in range(n_annots):
                    annot = c.FPDFPage_GetAnnot(page.raw, j)
                    if not annot:
                        raise Failed(f"FPDFPage_GetAnnot gave null on page {i} at {j}")
                    try:
                        if c.FPDFAnnot_GetSubtype(annot) == c.FPDF_ANNOT_WIDGET:
                            count += 1
                    finally:
                        c.FPDFPage_CloseAnnot(annot)
            finally:
                page.close()
    finally:
        doc.close()
    return count


TIMED_TASKS = {
    "open-pages": time_open_pages,
    # PDFium's text page gives characters and character boxes, not words with boxes.
    "words-boxes": None,
    "fields": LowLevel(time_fields),
}

if sys.argv[1] in TIMED_TASKS:
    measure(TIMED_TASKS, (pypdfium2.PdfiumError,))
    sys.exit(0)

answer(
    {
        "page-size": None,
        "words-space": words,
        "words-gap": words,
        "words-turned-90": words,
        "words-turned-30": words,
        "text-twice": lambda path: page_of(path).get_textpage().count_chars(),
        "text-invisible": LowLevel(render_mode),
        "text-in-form": LowLevel(first_letters("S")),
        "text-rotated-page": LowLevel(lambda path: first_letters("H")(path)[0]),
        "text-no-unicode": LowLevel(known_text),
        "field-inherited": LowLevel(field_value),
        "field-period": LowLevel(partial_names),
        "field-options": None,
        "field-contradiction": LowLevel(entries(b"V", b"AS")),
        "rectangle-turned": LowLevel(rectangle),
        "line-width": LowLevel(line_width),
        "colour-cmyk": None,
        "image-placed": image_boxes,
        "annotation-text": LowLevel(lambda path: entries(b"Contents")(path)[0]),
        "annotation-colour": None,
        "file-startxref": words,
        "file-cut": words,
        "file-no-password": locked,
        "file-empty-password": words,
    },
    {
        "page-size": "documented in units of the page's space; /UserUnit cannot be asked",
        "text-no-unicode": "PDFium marks the codes as errors; `get_text_range()` alone gives ABC",
        "field-inherited": "PDFium does not take the widget for a field, since /FT is inherited",
        "text-twice": "PDFium's text page leaves out a letter drawn again at its place",
        "field-options": "PDFium gives the text shown, not the export value",
        "colour-cmyk": "PDFium gives the colour converted to RGB",
        "annotation-colour": "PDFium gives the colour converted to RGB",
        "field-period": "the full name without the field's own; a third level above it could "
        "not be told apart",
    },
    (pypdfium2.PdfiumError,),
)
