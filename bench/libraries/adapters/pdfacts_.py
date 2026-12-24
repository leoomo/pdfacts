"""pdfacts, through what the package exports. PDFACTS_RULES names the text rules."""

import os
import sys
from pathlib import Path

from asking import Failed, NeedsPassword, NotKnown, answer, measure

import pdfacts

RULES = pdfacts.TextRules(os.environ.get("PDFACTS_RULES", "v1"))


def known(value):
    if isinstance(value, pdfacts.Unknown):
        raise NotKnown(str(value))
    return value


def read(facts):
    """The facts of a page. Where the page could not be read, that says nothing of the
    fact the case asks for."""
    if isinstance(facts, pdfacts.Unknown):
        raise Failed(str(facts))
    return facts


def opened(path: str) -> pdfacts.Document:
    data = Path(path).read_bytes()
    try:
        return pdfacts.open(data)
    except pdfacts.DamagedFileError:
        return pdfacts.open(pdfacts.recover(data).data)


def glyphs(path: str):
    return read(pdfacts.glyphs(opened(path), 0, rules=RULES))


def locked(path: str) -> list[str]:
    try:
        return words(path)
    except pdfacts.PasswordRequiredError as error:
        raise NeedsPassword(str(error)) from error


def words(path: str) -> list[str]:
    return [known(w.text) for w in read(pdfacts.words(opened(path), 0, rules=RULES))]


def text(path: str) -> str:
    return "".join(known(glyph.text) for glyph in glyphs(path))


def first_letters(letter: str):
    def ask(path: str) -> list:
        return [[g.origin.x, g.origin.y] for g in glyphs(path) if g.text == letter]

    return ask


def page_size(path: str) -> list[float]:
    geometry = opened(path).pages[0].geometry
    unit = known(geometry.user_unit)
    return [geometry.width * unit, geometry.height * unit]


def widget(path: str) -> pdfacts.Widget:
    (found,) = read(pdfacts.widgets(opened(path), 0))
    return found


def path_of(path: str) -> pdfacts.Path:
    (found,) = read(pdfacts.paths(opened(path), 0))
    return found


def rectangle(path: str) -> list:
    (sub,) = path_of(path).subpaths
    return sorted([p.x, p.y] for p in (sub.quad.p1, sub.quad.p2, sub.quad.p3, sub.quad.p4))


def images(path: str) -> list:
    boxes = []
    for image in read(pdfacts.images(opened(path), 0)):
        corners = known(image.corners)
        points = (corners.p1, corners.p2, corners.p3, corners.p4)
        xs, ys = [p.x for p in points], [p.y for p in points]
        boxes.append([min(xs), min(ys), max(xs), max(ys)])
    return sorted(boxes)


def annotation(path: str) -> pdfacts.Annotation:
    (found,) = read(pdfacts.annotations(opened(path), 0))
    return found


def opened_with_password(path: str, password: str | None) -> pdfacts.Document:
    """As opened(), with the manifest's password where the file has one."""
    data = Path(path).read_bytes()
    try:
        return pdfacts.open(data, password=password)
    except pdfacts.DamagedFileError:
        return pdfacts.open(pdfacts.recover(data).data, password=password)


def time_open_pages(path: str, password: str | None) -> int:
    with opened_with_password(path, password) as document:
        return document.page_count


def time_words(path: str, password: str | None) -> int:
    with opened_with_password(path, password) as document:
        return sum(
            len(read(pdfacts.words(document, i, rules=RULES))) for i in range(document.page_count)
        )


def time_fields(path: str, password: str | None) -> int:
    with opened_with_password(path, password) as document:
        return len(read(pdfacts.fields(document)))


TIMED_TASKS = {
    "open-pages": time_open_pages,
    "words-boxes": time_words,
    "fields": time_fields,
}

if sys.argv[1] in TIMED_TASKS:
    measure(TIMED_TASKS, (pdfacts.PdfactsError,))
    sys.exit(0)

answer(
    {
        "page-size": page_size,
        "words-space": words,
        "words-gap": words,
        "words-turned-90": words,
        "words-turned-30": words,
        "text-twice": lambda path: len(glyphs(path)),
        "text-invisible": lambda path: known(glyphs(path)[0].render_mode),
        "text-in-form": first_letters("S"),
        "text-rotated-page": lambda path: first_letters("H")(path)[0],
        "text-no-unicode": text,
        "field-inherited": lambda path: known(widget(path).field.value),
        "field-period": lambda path: known(widget(path).field.partial_names),
        "field-options": lambda path: [
            [o.export, o.display] for o in known(widget(path).field.options)
        ],
        "field-contradiction": lambda path: [
            known(widget(path).field.value).text,
            known(widget(path).state).text,
        ],
        "rectangle-turned": rectangle,
        "line-width": lambda path: known(path_of(path).line_width),
        "colour-cmyk": None,
        "image-placed": images,
        "annotation-text": lambda path: known(annotation(path).contents),
        "annotation-colour": lambda path: known(annotation(path).colour).components,
        "file-startxref": words,
        "file-cut": words,
        "file-no-password": locked,
        "file-empty-password": words,
    },
    {
        "colour-cmyk": "the colour is given as displayed, in RGB",
        "file-startxref": "opened after `recover()`; `open()` refuses the file",
        "file-cut": "opened after `recover()`; `open()` refuses the file",
    }
    | (
        {
            "words-turned-90": "V1 and V2 leave turned words out by their rules",
            "words-turned-30": "V1 and V2 leave turned words out by their rules",
        }
        if RULES is not pdfacts.TextRules.V3
        else {}
    )
    | (
        {"text-twice": "PDFium removes a letter drawn again at its place"}
        if RULES is pdfacts.TextRules.V1
        else {}
    ),
    (pdfacts.PdfactsError,),
)
