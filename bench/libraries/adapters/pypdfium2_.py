"""pypdfium2: its classes, and where they have no question, one function of PDFium's C
interface, which it publishes as `pypdfium2.raw`."""

import ctypes
import math

import pypdfium2
import pypdfium2.raw as c
from asking import Failed, LowLevel, NeedsPassword, NotKnown, answer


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
    if any(c.FPDFText_HasUnicodeMapError(textpage, i) for i in range(textpage.count_chars())):
        raise NotKnown("FPDFText_HasUnicodeMapError")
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


def entry(page: pypdfium2.PdfPage, key: bytes) -> str:
    return wide(c.FPDFAnnot_GetStringValue, c.FPDFPage_GetAnnot(page, 0), key)


def field_value(page: pypdfium2.PdfPage) -> str:
    return wide(c.FPDFAnnot_GetFormFieldValue, page.formenv, c.FPDFPage_GetAnnot(page, 0))


def contradiction(path: str) -> list[str]:
    page = page_of(path)
    return [entry(page, b"V"), entry(page, b"AS")]


answer(
    {
        "page-size": None,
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
        "field-period": None,
        "field-options": None,
        "field-contradiction": LowLevel(contradiction),
        "rectangle-turned": LowLevel(rectangle),
        "line-width": LowLevel(line_width),
        "colour-cmyk": None,
        "image-placed": image_boxes,
        "annotation-text": LowLevel(lambda path: entry(page_of(path), b"Contents")),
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
        "field-period": "PDFium gives the full name, in which the period is ambiguous",
    },
    (pypdfium2.PdfiumError,),
)
