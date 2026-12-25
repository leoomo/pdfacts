"""pypdf, through `PdfReader`. It offers forms and annotations as the dictionaries of the
file, which its documentation shows as the way to read them. Graphics are asked through
the visitor of `extract_text`, which is called with each operator, its operands and the
matrix it is drawn under."""

import logging
import math
import sys

import pypdf
from asking import LowLevel, NeedsPassword, answer, measure
from pypdf.errors import FileNotDecryptedError, PyPdfError

logging.disable(logging.CRITICAL)


def page_of(path: str) -> pypdf.PageObject:
    return pypdf.PdfReader(path).pages[0]


def words(path: str) -> list[str]:
    return page_of(path).extract_text().split()


def page_size(path: str) -> list[float]:
    page = page_of(path)
    size = [float(page.cropbox.width) * page.user_unit, float(page.cropbox.height) * page.user_unit]
    return size[::-1] if page.rotation % 180 else size


def locked(path: str) -> list[str]:
    try:
        return words(path)
    except FileNotDecryptedError as error:
        raise NeedsPassword(str(error)) from error


def on_page(cm: list[float], x: float, y: float) -> list[float]:
    return [cm[0] * x + cm[2] * y + cm[4], cm[1] * x + cm[3] * y + cm[5]]


def places(path: str) -> list[list[float]]:
    """Where each `Tj` begins. Inside a form the matrices are those of the form, so the
    matrix each form is drawn under is kept while it runs."""
    forms: list[list[float]] = []
    found = []

    def before(operator, _operands, cm, tm) -> None:
        if operator == b"Do":
            forms.append(list(cm))
        elif operator == b"Tj":
            point = on_page(cm, tm[4], tm[5])
            for form in reversed(forms):
                point = on_page(form, *point)
            found.append(point)

    def after(operator, _operands, _cm, _tm) -> None:
        if operator == b"Do":
            forms.pop()

    page_of(path).extract_text(visitor_operand_before=before, visitor_operand_after=after)
    return found


def inherited(path: str) -> object:
    return pypdf.PdfReader(path).get_fields()["person.name.first"].get_inherited("/V")


def partial_names(path: str) -> list[str]:
    field = page_of(path).annotations[0].get_object()
    return [field["/Parent"]["/T"], field["/T"]]


def contradiction(path: str) -> list[str]:
    box = page_of(path).annotations[0].get_object()
    return [box["/V"].removeprefix("/"), box["/AS"].removeprefix("/")]


def drawn(path: str, wanted: bytes) -> list[tuple[list, list[float]]]:
    """The operands and the matrix of each operator `wanted`."""
    found = []

    def visit(operator, operands, cm, _tm) -> None:
        if operator == wanted:
            found.append((list(operands), list(cm)))

    page_of(path).extract_text(visitor_operand_before=visit)
    return found


def rectangle(path: str) -> list:
    (((x, y, w, h), cm),) = drawn(path, b"re")
    corners = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
    return sorted(on_page(cm, *corner) for corner in corners)


def line_width(path: str) -> float:
    (((width,), cm),) = drawn(path, b"w")
    return width * math.hypot(cm[0], cm[1])


def image_boxes(path: str) -> list:
    return sorted(on_page(cm, 0, 0) + on_page(cm, 1, 1) for _, cm in drawn(path, b"Do"))


def annotation(key: str):
    return lambda path: page_of(path).annotations[0].get_object()[key]


def time_open_pages(path: str, password: str | None) -> int:
    reader = pypdf.PdfReader(path, password=password)
    return len(reader.pages)


def time_fields(path: str, password: str | None) -> int:
    fields = pypdf.PdfReader(path, password=password).get_fields()
    return len(fields) if fields else 0


TIMED_TASKS = {
    "open-pages": time_open_pages,
    # extract_text gives text, not words with their boxes.
    "words-boxes": None,
    "fields": time_fields,
}

if sys.argv[1] in TIMED_TASKS:
    measure(TIMED_TASKS, (PyPdfError,))
    sys.exit(0)

answer(
    {
        "page-size": page_size,
        "words-space": words,
        "words-gap": words,
        "words-turned-90": words,
        "words-turned-30": words,
        "text-twice": lambda path: len("".join(words(path))),
        "text-in-form": LowLevel(places),
        "text-rotated-page": LowLevel(lambda path: places(path)[0]),
        "text-no-unicode": lambda path: page_of(path).extract_text(),
        "field-inherited": LowLevel(inherited),
        "field-period": LowLevel(partial_names),
        "field-options": LowLevel(
            lambda path: pypdf.PdfReader(path).get_fields()["country"]["/Opt"]
        ),
        "field-contradiction": LowLevel(contradiction),
        "text-invisible": LowLevel(lambda path: drawn(path, b"Tr")[0][0][0]),
        "rectangle-turned": LowLevel(rectangle),
        "line-width": LowLevel(line_width),
        "colour-cmyk": LowLevel(lambda path: drawn(path, b"k")[0][0]),
        "image-placed": LowLevel(image_boxes),
        "annotation-text": LowLevel(annotation("/Contents")),
        "annotation-colour": LowLevel(annotation("/C")),
        "file-startxref": words,
        "file-cut": words,
        "file-no-password": locked,
        "file-empty-password": words,
    },
    {
        "text-no-unicode": "gives the names of the glyphs as text",
    },
    (PyPdfError,),
)
