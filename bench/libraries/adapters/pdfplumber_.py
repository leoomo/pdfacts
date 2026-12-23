"""pdfplumber with pdfminer.six. For form fields its documentation shows how to read them
from the objects of the file; the adapter does the same."""

import re

import pdfplumber
from asking import LowLevel, NotSaid, answer
from pdfminer.pdftypes import resolve1
from pdfminer.utils import decode_text


def page_of(path: str) -> pdfplumber.page.Page:
    return pdfplumber.open(path).pages[0]


def words(path: str) -> list[str]:
    return [word["text"] for word in page_of(path).extract_words()]


def text(path: str) -> str:
    found = "".join(character["text"] for character in page_of(path).chars)
    if re.search(r"\(cid:\d+\)", found):
        raise NotSaid(found)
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


answer(
    {
        "page-size": LowLevel(page_size),
        "words-space": words,
        "words-gap": words,
        "words-turned-90": words,
        "words-turned-30": words,
        "text-twice": lambda path: len(page_of(path).chars),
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
        "file-no-password": words,
        "file-empty-password": words,
    },
    {
        "page-size": "the crop box from the page, /UserUnit from its object",
        "words-turned-90": "read in order with `line_dir_rotated` and `char_dir_rotated` set",
    },
)
