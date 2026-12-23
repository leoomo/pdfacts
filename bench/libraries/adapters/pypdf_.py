"""pypdf, through `PdfReader`. It offers forms and annotations as the dictionaries of the
file, which its documentation shows as the way to read them. Graphics are asked through
the visitor of `extract_text`, which is called with each operator, its operands and the
matrix it is drawn under."""

import logging
import math

import pypdf
from asking import LowLevel, answer

logging.disable(logging.CRITICAL)


def page_of(path: str) -> pypdf.PageObject:
    return pypdf.PdfReader(path).pages[0]


def words(path: str) -> list[str]:
    return page_of(path).extract_text().split()


def page_size(path: str) -> list[float]:
    page = page_of(path)
    size = [float(page.cropbox.width) * page.user_unit, float(page.cropbox.height) * page.user_unit]
    return size[::-1] if page.rotation % 180 else size


def places(path: str) -> list[list[float]]:
    """Where each piece of text begins: the origin of its text matrix on the page."""
    found = []

    def visit(text, cm, tm, _font, _size) -> None:
        if text.strip():
            found.append(
                [
                    tm[4] * cm[0] + tm[5] * cm[2] + cm[4],
                    tm[4] * cm[1] + tm[5] * cm[3] + cm[5],
                ]
            )

    page_of(path).extract_text(visitor_text=visit)
    return found


def inherited(path: str) -> object:
    return pypdf.PdfReader(path).get_fields()["person.name.first"].value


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


def on_page(cm: list[float], x: float, y: float) -> list[float]:
    return [cm[0] * x + cm[2] * y + cm[4], cm[1] * x + cm[3] * y + cm[5]]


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


answer(
    {
        "page-size": page_size,
        "words-space": words,
        "words-gap": words,
        "words-turned-90": words,
        "words-turned-30": words,
        "text-twice": lambda path: len("".join(words(path))),
        "text-in-form": places,
        "text-rotated-page": lambda path: places(path)[0],
        "text-no-unicode": lambda path: page_of(path).extract_text(),
        "field-inherited": inherited,
        "field-period": LowLevel(partial_names),
        "field-options": lambda path: pypdf.PdfReader(path).get_fields()["country"]["/Opt"],
        "field-contradiction": LowLevel(contradiction),
        "text-invisible": LowLevel(lambda path: drawn(path, b"Tr")[0][0][0]),
        "rectangle-turned": LowLevel(rectangle),
        "line-width": LowLevel(line_width),
        "colour-cmyk": LowLevel(lambda path: drawn(path, b"k")[0][0]),
        "image-placed": LowLevel(image_boxes),
        "annotation-text": annotation("/Contents"),
        "annotation-colour": annotation("/C"),
        "file-startxref": words,
        "file-cut": words,
        "file-no-password": words,
        "file-empty-password": words,
    },
    {
        "field-inherited": "`get_fields()` gives the value with the ancestor that holds it",
        "text-in-form": "the matrices given for text in a form leave out where the form is drawn",
        "text-no-unicode": "gives the names of the glyphs as text",
    },
)
