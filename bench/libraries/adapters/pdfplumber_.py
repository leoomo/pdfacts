"""pdfplumber with pdfminer.six. For form fields its documentation shows how to read them
from the objects of the file; the adapter does the same."""

import re
import sys

import pdfplumber
from asking import LowLevel, NeedsPassword, NotKnown, answer, measure
from pdfminer.converter import PDFLayoutAnalyzer
from pdfminer.pdfdocument import PDFPasswordIncorrect
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdftypes import resolve1
from pdfminer.utils import decode_text
from pdfplumber.utils.exceptions import PdfminerException


def page_of(path: str) -> pdfplumber.page.Page:
    return pdfplumber.open(path).pages[0]


def words(path: str) -> list[str]:
    return [word["text"] for word in page_of(path).extract_words()]


def turned_words(path: str) -> list[str]:
    """With the reading order of turned text stated: letters upwards, lines to the right."""
    found = page_of(path).extract_words(char_dir_rotated="btt", line_dir_rotated="ltr")
    return [word["text"] for word in found]


def close_words(path: str) -> list[str]:
    """With the gap between two words stated in type sizes; by default it is 3 units."""
    return [word["text"] for word in page_of(path).extract_words(x_tolerance_ratio=0.15)]


def locked(path: str) -> list[str]:
    try:
        return words(path)
    except PdfminerException as error:
        if isinstance(error.args[0], PDFPasswordIncorrect):
            raise NeedsPassword("PDFPasswordIncorrect") from error
        raise


class RenderModes(PDFPageInterpreter):
    """Keeps the operand of each `Tr`."""

    def __init__(self) -> None:
        manager = PDFResourceManager()
        super().__init__(manager, PDFLayoutAnalyzer(manager))
        self.found: list[object] = []

    def do_Tr(self, render) -> None:
        self.found.append(render)
        super().do_Tr(render)


def render_mode(path: str) -> object:
    interpreter = RenderModes()
    interpreter.process_page(page_of(path).page_obj)
    return interpreter.found[0]


def text(path: str) -> str:
    found = "".join(character["text"] for character in page_of(path).chars)
    if re.search(r"\(cid:\d+\)", found):
        raise NotKnown(found)
    return found


def page_size(path: str) -> list[float]:
    page = page_of(path)
    x0, y0, x1, y1 = page.cropbox
    unit = page.page_obj.attrs.get("UserUnit", 1)
    return [(x1 - x0) * unit, (y1 - y0) * unit]


def first_letters(letter: str):
    def ask(path: str) -> list:
        page = page_of(path)
        found = [c["matrix"][4:] for c in page.chars if c["text"] == letter]
        # The coordinates are those of the page as rotated.
        return [[page.height - y, x] for x, y in found] if page.rotation == 90 else found

    return ask


def rectangle(path: str) -> list:
    page = page_of(path)
    (curve,) = page.curves
    return sorted([x, page.height - top] for x, top in curve["pts"][:4])


def image_boxes(path: str) -> list:
    return sorted([i["x0"], i["y0"], i["x1"], i["y1"]] for i in page_of(path).images)


def widget(path: str) -> dict:
    return page_of(path).annots[0]["data"]


def inherited(path: str) -> str:
    field = widget(path)
    while "V" not in field:
        field = resolve1(field["Parent"])
    return decode_text(resolve1(field["V"]))


def partial_names(path: str) -> list[str]:
    field = widget(path)
    return [decode_text(resolve1(field["Parent"])["T"]), decode_text(field["T"])]


def options(path: str) -> list:
    return [[decode_text(part) for part in option] for option in resolve1(widget(path)["Opt"])]


def contradiction(path: str) -> list[str]:
    return [widget(path)["V"].name, widget(path)["AS"].name]


def time_open_pages(path: str, password: str | None) -> int:
    with pdfplumber.open(path, password=password) as pdf:
        return len(pdf.pages)


def time_words(path: str, password: str | None) -> int:
    with pdfplumber.open(path, password=password) as pdf:
        return sum(len(page.extract_words()) for page in pdf.pages)


def is_widget(data: dict) -> bool:
    subtype = resolve1(data.get("Subtype"))
    return getattr(subtype, "name", None) == "Widget" or str(subtype).lstrip("/") == "Widget"


def time_fields(path: str, password: str | None) -> int:
    """Widget annotations of page.annots, the way part 1 reads fields here.

    `raise_unicode_errors=False` (default True) keeps one broken annotation
    string from stopping the enumeration of the pages' annotations."""
    with pdfplumber.open(path, password=password, raise_unicode_errors=False) as pdf:
        return sum(1 for page in pdf.pages for a in page.annots if is_widget(a["data"]))


TIMED_TASKS = {
    "open-pages": time_open_pages,
    "words-boxes": time_words,
    "fields": LowLevel(time_fields),
}

if sys.argv[1] in TIMED_TASKS:
    measure(TIMED_TASKS, (PdfminerException,))
    sys.exit(0)

answer(
    {
        "page-size": LowLevel(page_size),
        "words-space": words,
        "words-gap": close_words,
        "words-turned-90": turned_words,
        "words-turned-30": turned_words,
        "text-twice": lambda path: len(page_of(path).chars),
        "text-invisible": LowLevel(render_mode),
        "text-in-form": first_letters("S"),
        "text-rotated-page": lambda path: first_letters("H")(path)[0],
        "text-no-unicode": text,
        "field-inherited": LowLevel(inherited),
        "field-period": LowLevel(partial_names),
        "field-options": LowLevel(options),
        "field-contradiction": LowLevel(contradiction),
        "rectangle-turned": rectangle,
        "line-width": lambda path: page_of(path).lines[0]["linewidth"],
        "colour-cmyk": lambda path: page_of(path).rects[0]["non_stroking_color"],
        "image-placed": image_boxes,
        "annotation-text": lambda path: page_of(path).annots[0]["contents"],
        "annotation-colour": LowLevel(lambda path: page_of(path).annots[0]["data"]["C"]),
        "file-startxref": words,
        "file-cut": words,
        "file-no-password": locked,
        "file-empty-password": words,
    },
    {
        "page-size": "the crop box from the page, /UserUnit from its object",
        "words-gap": "with `x_tolerance_ratio` set; by default Helloworld",
        "words-turned-90": "with `char_dir_rotated` and `line_dir_rotated` set; by default drawpU",
    },
    (PdfminerException,),
)
