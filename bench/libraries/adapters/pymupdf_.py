"""PyMuPDF, through its documented classes.

Its coordinates have y downwards from the top left corner of the crop box, before the
page is rotated.
"""

import sys

import pymupdf
from asking import LowLevel, NeedsPassword, NotKnown, answer, measure

# Without this flag a code of unknown meaning is U+FFFD, not the code itself.
FLAGS = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE


def page_of(path: str) -> pymupdf.Page:
    return pymupdf.open(path)[0]


def words(path: str) -> list[str]:
    return [word[4] for word in page_of(path).get_text("words")]


def characters(path: str) -> list[dict]:
    return [
        character
        for block in page_of(path).get_text("rawdict", flags=FLAGS)["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
        for character in span["chars"]
    ]


def text(path: str) -> str:
    found = "".join(character["c"] for character in characters(path))
    if "\ufffd" in found:
        raise NotKnown("U+FFFD")
    return found


def user_space(page: pymupdf.Page, point) -> list[float]:
    back = pymupdf.Point(point) * ~page.transformation_matrix
    return [back.x + page.cropbox.x0, back.y + page.mediabox.y1 - page.cropbox.y1]


def first_letters(letter: str):
    def ask(path: str) -> list:
        page = page_of(path)
        return [user_space(page, c["origin"]) for c in characters(path) if c["c"] == letter]

    return ask


def boxes(path: str) -> list:
    page = page_of(path)
    found = []
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        found.append(user_space(page, (x0, y1)) + user_space(page, (x1, y0)))
    return sorted(found)


def locked(path: str) -> list[str]:
    if pymupdf.open(path).needs_pass:
        raise NeedsPassword("Document.needs_pass")
    return words(path)


class Cmyk(pymupdf.mupdf.PdfProcessor2):
    """Keeps the operands of `k`, which MuPDF calls while it runs a content."""

    def __init__(self) -> None:
        super().__init__()
        self.use_virtual_op_k()
        self.found: list[list[float]] = []

    def op_k(self, _context, *components) -> None:
        self.found.append(list(components))


def cmyk(path: str) -> list[float]:
    mupdf = pymupdf.mupdf
    document = mupdf.PdfDocument(path)
    page = document.pdf_load_page(0).obj()
    processor = Cmyk()
    mupdf.pdf_process_contents(
        processor,
        document,
        page.pdf_dict_gets("Resources"),
        page.pdf_dict_gets("Contents"),
        mupdf.FzCookie(),
    )
    return processor.found[0]


def rectangle(path: str) -> list:
    page = page_of(path)
    (drawing,) = page.get_drawings()
    points = []
    for item in drawing["items"]:
        if item[0] == "qu":
            points += [item[1].ul, item[1].ur, item[1].lr, item[1].ll]
        elif item[0] == "re":
            points += [item[1].tl, item[1].tr, item[1].br, item[1].bl]
        else:
            points += [item[1]]
    return sorted(user_space(page, point) for point in points)


def widget(path: str) -> pymupdf.Widget:
    # The page is kept, since a widget of a page that is gone cannot be asked.
    page = page_of(path)
    (found,) = page.widgets()
    found.kept = page
    return found


def annotation(path: str) -> dict:
    (found,) = [{**a.info, **a.colors} for a in page_of(path).annots()]
    return found


def entry(path: str, number: int, key: str) -> str:
    """An entry of an object, as `Document.xref_get_key` gives it."""
    return pymupdf.open(path).xref_get_key(number, key)[1]


def contradiction(path: str) -> list[str]:
    found = widget(path)
    return [found.field_value, entry(path, found.xref, "AS").removeprefix("/")]


def partial_names(path: str) -> list[str]:
    found = widget(path)
    parent = int(entry(path, found.xref, "Parent").split()[0])
    return [entry(path, parent, "T"), entry(path, found.xref, "T")]


def opened_with_password(path: str, password: str | None) -> pymupdf.Document:
    doc = pymupdf.open(path)
    if doc.needs_pass:
        if password is None or not doc.authenticate(password):
            doc.close()
            raise NeedsPassword("Document.needs_pass")
    return doc


def time_open_pages(path: str, password: str | None) -> int:
    doc = opened_with_password(path, password)
    try:
        return len(doc)
    finally:
        doc.close()


def time_words(path: str, password: str | None) -> int:
    doc = opened_with_password(path, password)
    try:
        return sum(len(page.get_text("words")) for page in doc)
    finally:
        doc.close()


def time_fields(path: str, password: str | None) -> int:
    doc = opened_with_password(path, password)
    try:
        return sum(len(list(page.widgets())) for page in doc)
    finally:
        doc.close()


TIMED_TASKS = {
    "open-pages": time_open_pages,
    "words-boxes": time_words,
    "fields": time_fields,
}

if sys.argv[1] in TIMED_TASKS:
    measure(TIMED_TASKS, (pymupdf.FileDataError, pymupdf.EmptyFileError))
    sys.exit(0)

answer(
    {
        "page-size": lambda path: [page_of(path).rect.width, page_of(path).rect.height],
        "words-space": words,
        "words-gap": words,
        "words-turned-90": words,
        "words-turned-30": words,
        "text-twice": lambda path: len(characters(path)),
        "text-invisible": lambda path: page_of(path).get_texttrace()[0]["type"],
        "text-in-form": first_letters("S"),
        "text-rotated-page": lambda path: first_letters("H")(path)[0],
        "text-no-unicode": text,
        "field-inherited": lambda path: widget(path).field_value,
        "field-period": LowLevel(partial_names),
        "field-contradiction": LowLevel(contradiction),
        "field-options": lambda path: widget(path).choice_values,
        "rectangle-turned": rectangle,
        "line-width": lambda path: page_of(path).get_drawings()[0]["width"],
        "colour-cmyk": LowLevel(cmyk),
        "image-placed": boxes,
        "annotation-text": lambda path: annotation(path)["content"],
        "annotation-colour": lambda path: annotation(path)["stroke"],
        "file-startxref": words,
        "file-cut": words,
        "file-no-password": locked,
        "file-empty-password": words,
    },
    {
        "colour-cmyk": "from MuPDF's callback for `k`; `get_drawings()` gives RGB",
        "text-no-unicode": "without TEXT_CID_FOR_UNKNOWN_UNICODE; by default codes come as text",
        "field-contradiction": "the value from the widget, /AS from its object",
    },
    (pymupdf.FileDataError, pymupdf.EmptyFileError),
)
