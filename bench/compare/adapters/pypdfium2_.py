"""pypdfium2: its classes, and where they have no question, one function of PDFium's C
interface, which it publishes as `pypdfium2.raw`."""

import ctypes
import math

import pypdfium2
import pypdfium2.raw as c
from asking import LowLevel, NotSaid, answer


def page_of(path: str) -> pypdfium2.PdfPage:
    document = pypdfium2.PdfDocument(path)
    document.init_forms()
    return document[0]


def words(path: str) -> list[str]:
    return page_of(path).get_textpage().get_text_range().split()


def known_text(path: str) -> str:
    textpage = page_of(path).get_textpage()
    if any(c.FPDFText_HasUnicodeMapError(textpage, i) for i in range(textpage.count_chars())):
        raise NotSaid("FPDFText_HasUnicodeMapError")
    return textpage.get_text_range()


def objects(path: str, kind: int) -> list[pypdfium2.PdfObject]:
    return list(page_of(path).get_objects([kind]))


def first_letters(letter: str):
    def ask(path: str) -> list:
        textpage = page_of(path).get_textpage()
        found = []
        for index in range(textpage.count_chars()):
            if chr(c.FPDFText_GetUnicode(textpage, index)) == letter:
                x, y = ctypes.c_double(), ctypes.c_double()
                c.FPDFText_GetCharOrigin(textpage, index, x, y)
                found.append([x.value, y.value])
        return found

    return ask


def rectangle(path: str) -> list:
    (found,) = objects(path, c.FPDF_PAGEOBJ_PATH)
    matrix = found.get_matrix()
    points = []
    for index in range(4):
        x, y = ctypes.c_float(), ctypes.c_float()
        c.FPDFPathSegment_GetPoint(c.FPDFPath_GetPathSegment(found, index), x, y)
        points.append(list(matrix.on_point(x.value, y.value)))
    return sorted(points)


def line_width(path: str) -> float:
    (found,) = objects(path, c.FPDF_PAGEOBJ_PATH)
    width = ctypes.c_float()
    c.FPDFPageObj_GetStrokeWidth(found, width)
    matrix = found.get_matrix()
    return width.value * math.hypot(matrix.a, matrix.b)


def image_boxes(path: str) -> list:
    return sorted(list(image.get_bounds()) for image in objects(path, c.FPDF_PAGEOBJ_IMAGE))


def wide(function, *arguments) -> str:
    """The text of a function that fills a buffer of UTF-16 and returns its size in bytes."""
    size = function(*arguments, None, 0)
    buffer = ctypes.create_string_buffer(size)
    function(*arguments, ctypes.cast(buffer, ctypes.POINTER(c.FPDF_WCHAR)), size)
    return buffer.raw[: size - 2].decode("utf-16-le")


def entry(page: pypdfium2.PdfPage, key: bytes) -> str:
    return wide(c.FPDFAnnot_GetStringValue, c.FPDFPage_GetAnnot(page, 0), key)


def field_value(page: pypdfium2.PdfPage) -> str:
    return wide(c.FPDFAnnot_GetFormFieldValue, page.formenv, c.FPDFPage_GetAnnot(page, 0))


def contradiction(path: str) -> list[str]:
    page = page_of(path)
    return [field_value(page), entry(page, b"AS")]


answer(
    {
        "words-space": words,
        "words-gap": words,
        "words-turned-90": words,
        "words-turned-30": words,
        "text-twice": lambda path: page_of(path).get_textpage().count_chars(),
        "text-invisible": LowLevel(
            lambda path: c.FPDFTextObj_GetTextRenderMode(objects(path, c.FPDF_PAGEOBJ_TEXT)[0])
        ),
        "text-in-form": LowLevel(first_letters("S")),
        "text-rotated-page": LowLevel(lambda path: first_letters("H")(path)[0]),
        "text-no-unicode": LowLevel(known_text),
        "field-inherited": LowLevel(lambda path: field_value(page_of(path))),
        "field-contradiction": LowLevel(contradiction),
        "rectangle-turned": LowLevel(rectangle),
        "line-width": LowLevel(line_width),
        "image-placed": image_boxes,
        "annotation-text": LowLevel(lambda path: entry(page_of(path), b"Contents")),
        "file-startxref": words,
        "file-cut": words,
        "file-no-password": words,
        "file-empty-password": words,
    },
    {
        "page-size": "documented in units of the page's space; /UserUnit cannot be asked",
        "text-no-unicode": "PDFium marks the three letters; `get_text_range()` alone gives ABC",
        "field-inherited": "PDFium does not take the widget for a field, since /FT is inherited",
        "text-twice": "PDFium removes a letter drawn again at its place",
        "field-options": "PDFium gives the text shown, not the export value",
        "colour-cmyk": "PDFium gives the colour converted to RGB",
        "annotation-colour": "PDFium gives the colour converted to RGB",
        "field-period": "PDFium gives the full name, in which the period is ambiguous",
    },
)
