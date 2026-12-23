"""The constructed files of the comparison, and the one question asked of each.

A case is a file built byte by byte, a question, and the answer that follows
from what the file was built with. No library takes part in an answer. Every
library is asked by its adapter in `adapters/`, in a process of its own. The
two encrypted files are the exception to "byte by byte": QPDF encrypts them.

Units are the page's user space, y upwards, unless the question says otherwise.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

from synthetic.builder import build, stream  # noqa: E402
from synthetic.encryption import encrypt  # noqa: E402


class Refusal(StrEnum):
    """The answer where the right one is to refuse, and the reason that has to be given."""

    NOT_KNOWN = "not known"
    PASSWORD = "password"


@dataclass(frozen=True)
class Case:
    name: str
    group: str
    question: str
    data: bytes
    answer: Any
    tolerance: float = 0.0


# Every character is 500 units of 1000 wide.
FONT = b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Made%s /FirstChar 32 /LastChar 126"
FONT += b" /Widths [" + b" ".join([b"500"] * 95) + b"] /FontDescriptor 9 0 R >>"
DESCRIPTOR = (
    b"<< /Type /FontDescriptor /FontName /ABCDEF+Made /Flags 32 /FontBBox [0 -200 1000 800]"
    b" /ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>"
)


def page(
    content: bytes = b"",
    *,
    box: bytes = b"[0 0 300 200]",
    entries: bytes = b"",
    resources: bytes = b"",
    catalog: bytes = b"",
    more: dict[int, bytes] | None = None,
) -> bytes:
    """A file of one page, object 3. /F1 is the font; `more` begins at object 10."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R %s >>" % catalog,
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox %s /Contents 4 0 R %s"
        b" /Resources << /Font << /F1 5 0 R >> %s >> >>" % (box, entries, resources),
        4: stream(content),
        5: FONT % b" /Encoding /WinAnsiEncoding",
        9: DESCRIPTOR,
    }
    return build(objects | (more or {}), 1)


def form(fields: bytes, annotations: bytes, more: dict[int, bytes]) -> bytes:
    return page(
        catalog=b"/AcroForm << /Fields [%s] /DR << /Font << /F1 5 0 R >> >> /DA (/F1 10 Tf) >>"
        % fields,
        entries=b"/Annots [%s]" % annotations,
        more=more,
    )


def turned(degrees: float, x: float, y: float) -> bytes:
    """The operands of a matrix that turns by `degrees` and moves to (x, y)."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return b"%.6f %.6f %.6f %.6f %g %g" % (c, s, -s, c, x, y)


def through(matrix: bytes, point: tuple[float, float]) -> list[float]:
    """`point` under the matrix as written."""
    a, b, c, d, e, f = map(float, matrix.split())
    return [a * point[0] + c * point[1] + e, b * point[0] + d * point[1] + f]


def text_cases() -> list[Case]:
    def show(text: bytes, x: float, y: int, before: bytes = b"") -> bytes:
        return b"BT /F1 10 Tf %s %g %d Td (%s) Tj ET\n" % (before, x, y, text)

    def words(name: str, question: str, content: bytes, answer: list[str], **more) -> Case:
        return Case(name, "text", question, page(content, **more), answer)

    drawn_form = {
        10: stream(
            show(b"Stamp", 0, 0),
            b"/Type /XObject /Subtype /Form /BBox [0 -5 50 15]"
            b" /Resources << /Font << /F1 5 0 R >> >>",
        )
    }
    without_names = FONT % b" /Encoding << /Differences [65 /g1 /g2 /g3] >>"
    return [
        words(
            "words-space",
            "the words of a line, a space drawn between them",
            show(b"Hello world", 50, 100),
            ["Hello", "world"],
        ),
        words(
            "words-gap",
            "the words of a line, the second begun half a letter after the first ends, no space"
            " drawn between them",
            show(b"Hello", 50, 100) + show(b"world", 77.5, 100),
            ["Hello", "world"],
        ),
        words(
            "words-turned-90",
            "the words of a page with one word turned by 90 degrees",
            b"BT /F1 10 Tf 0 1 -1 0 100 50 Tm (Upward) Tj ET",
            ["Upward"],
        ),
        words(
            "words-turned-30",
            "the words of a page with one word turned by 30 degrees",
            b"BT /F1 10 Tf %s Tm (Sloping) Tj ET" % turned(30, 100, 50),
            ["Sloping"],
        ),
        Case(
            "text-twice",
            "text",
            "how many letters the content draws, a word of four drawn twice at one place",
            page(show(b"Bold", 50, 100) * 2),
            8,
        ),
        Case(
            "text-invisible",
            "text",
            "the text render mode of a word drawn invisibly",
            page(show(b"Hidden", 50, 100, b"3 Tr")),
            3,
        ),
        Case(
            "text-in-form",
            "text",
            "the origins on the baseline of the first letter of a word in a form, drawn at two"
            " places, in the order drawn",
            page(
                b"q 1 0 0 1 50 100 cm /Fm Do Q q 1 0 0 1 150 40 cm /Fm Do Q",
                resources=b"/XObject << /Fm 10 0 R >>",
                more=drawn_form,
            ),
            [[50, 100], [150, 40]],
            0.001,
        ),
        Case(
            "text-rotated-page",
            "text",
            "the origin on the baseline of the first letter, in the page's user space, the page"
            " rotated by 90 degrees and cropped",
            page(show(b"Here", 80, 120), entries=b"/Rotate 90 /CropBox [40 60 240 160]"),
            [80, 120],
            0.001,
        ),
        Case(
            "text-no-unicode",
            "text",
            "the text of three codes, where neither the names of the glyphs nor a /ToUnicode"
            " say it",
            page(show(b"ABC", 50, 100), more={5: without_names}),
            Refusal.NOT_KNOWN,
        ),
    ]


def page_cases() -> list[Case]:
    return [
        Case(
            "page-size",
            "page",
            "the width and height of a cropped page as it is shown, in points of 1/72 inch,"
            " rotated by 90 degrees and with a /UserUnit of 2",
            page(entries=b"/Rotate 90 /CropBox [40 60 240 160] /UserUnit 2"),
            [200, 400],
            0.001,
        )
    ]


def form_cases() -> list[Case]:
    widget = b"/Type /Annot /Subtype /Widget /F 4 /P 3 0 R"
    state = stream(b"0 0 9 9 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]")
    inherited = {
        10: b"<< /T (person) /FT /Tx /V (Ada) /Kids [11 0 R] >>",
        11: b"<< /T (name) /Parent 10 0 R /Kids [12 0 R] >>",
        12: b"<< %s /T (first) /Parent 11 0 R /Rect [50 50 150 70] >>" % widget,
    }
    period = {
        10: b"<< /T (section) /Kids [11 0 R] >>",
        11: b"<< %s /T (1.a) /FT /Tx /V (x) /Parent 10 0 R /Rect [50 50 150 70] >>" % widget,
    }
    choice = {
        10: b"<< %s /T (country) /FT /Ch /Ff 131072 /Opt [[(de) (Germany)] [(fr) (France)]]"
        b" /V (fr) /Rect [50 50 150 70] >>" % widget
    }
    box = {
        10: b"<< %s /T (agree) /FT /Btn /V /Yes /AS /Off /Rect [50 50 60 60]"
        b" /AP << /N << /Yes 11 0 R /Off 12 0 R >> >> >>" % widget,
        11: state,
        12: stream(b"", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]"),
    }
    return [
        Case(
            "field-inherited",
            "forms",
            "the value of a text field, written two levels above it",
            form(b"10 0 R", b"12 0 R", inherited),
            "Ada",
        ),
        Case(
            "field-period",
            "forms",
            "the partial names of a field, one of which holds a period",
            form(b"10 0 R", b"11 0 R", period),
            ["section", "1.a"],
        ),
        Case(
            "field-options",
            "forms",
            "the options of a combo box, each with its export value and the text shown",
            form(b"10 0 R", b"10 0 R", choice),
            [["de", "Germany"], ["fr", "France"]],
        ),
        Case(
            "field-contradiction",
            "forms",
            "the /V and the /AS of a checkbox, as written; they contradict each other",
            form(b"10 0 R", b"10 0 R", box),
            ["Yes", "Off"],
        ),
    ]


def graphics_cases() -> list[Case]:
    def corners(x: int, y: int, w: int, h: int) -> list[tuple[float, float]]:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]

    matrix = turned(30, 100, 50)
    places = [(20, 30, 60, 40), (120, 30, 30, 20), (200, 100, 60, 40)]
    image = stream(
        b"\x00\xff",
        b"/Type /XObject /Subtype /Image /Width 2 /Height 1 /ColorSpace /DeviceGray"
        b" /BitsPerComponent 8",
    )
    return [
        Case(
            "rectangle-turned",
            "graphics",
            "the four corners of a rectangle drawn with `re` under a matrix that turns by 30"
            " degrees, in any order",
            page(b"q %s cm 10 20 60 30 re f Q" % matrix),
            sorted(through(matrix, corner) for corner in corners(10, 20, 60, 30)),
            0.001,
        ),
        Case(
            "line-width",
            "graphics",
            "the width of a line on the page, 2 wide under a scale of 3",
            page(b"q 3 0 0 3 0 0 cm 2 w 10 10 m 60 10 l S Q"),
            6,
            0.001,
        ),
        Case(
            "colour-cmyk",
            "graphics",
            "the four components of a fill colour set with `k`",
            page(b"0.1 0.2 0.3 0.4 k 50 50 60 30 re f"),
            [0.1, 0.2, 0.3, 0.4],
            0.000001,
        ),
        Case(
            "image-placed",
            "graphics",
            "the boxes of an image drawn at three places",
            page(
                b"".join(b"q %d 0 0 %d %d %d cm /Im Do Q " % (w, h, x, y) for x, y, w, h in places),
                resources=b"/XObject << /Im 10 0 R >>",
                more={10: image},
            ),
            sorted([x, y, x + w, y + h] for x, y, w, h in places),
            0.001,
        ),
    ]


def annotation_cases() -> list[Case]:
    text = "Grüße, 你好"
    note = b"<< /Type /Annot /Subtype /Square /Rect [50 50 90 70] /F 4 /P 3 0 R %s >>"
    written = b"/Contents <FEFF%s>" % text.encode("utf-16-be").hex().encode()
    return [
        Case(
            "annotation-text",
            "annotations",
            "the /Contents of an annotation, written in UTF-16",
            page(entries=b"/Annots [10 0 R]", more={10: note % written}),
            text,
        ),
        Case(
            "annotation-colour",
            "annotations",
            "the four components of the /C of an annotation",
            page(entries=b"/Annots [10 0 R]", more={10: note % b"/C [0.1 0.2 0.3 0.4]"}),
            [0.1, 0.2, 0.3, 0.4],
            0.000001,
        ),
    ]


def file_cases() -> list[Case]:
    plain = page(b"BT /F1 10 Tf 50 100 Td (Hello) Tj ET")
    at = plain.rindex(b"startxref\n") + len(b"startxref\n")
    end = plain.index(b"\n", at)
    wrong = plain[:at] + b"%d" % (int(plain[at:end]) + 40) + plain[end:]
    cut = plain[: plain.rindex(b"xref\n0 ")]
    return [
        Case("file-startxref", "files", "the words, `startxref` 40 bytes off", wrong, ["Hello"]),
        Case(
            "file-cut",
            "files",
            "the words, the file cut before its cross-reference table",
            cut,
            ["Hello"],
        ),
        Case(
            "file-no-password",
            "files",
            "the words of an encrypted file, asked for without the password it needs",
            encrypt(plain, user="secret", owner="owner", R=6),
            Refusal.PASSWORD,
        ),
        Case(
            "file-empty-password",
            "files",
            "the words of an encrypted file whose user password is empty",
            encrypt(plain, user="", owner="owner", R=6),
            ["Hello"],
        ),
    ]


def cases() -> list[Case]:
    groups: list[Callable[[], list[Case]]] = [
        page_cases,
        text_cases,
        form_cases,
        graphics_cases,
        annotation_cases,
        file_cases,
    ]
    return [case for group in groups for case in group()]
