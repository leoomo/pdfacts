"""The Python blocks of the README, run as written, one test each.

The file they read is built here, and what they print is compared with what it
was built from. The blocks after the quick start are given `pdfacts` and
`data`, as the README says.
"""

import re
from pathlib import Path

import pytest

import pdfacts
from pdfacts import Matrix, Point, Quad, Rect
from synthetic.builder import build, stream, truncate
from synthetic.encryption import encrypt

README = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
BLOCKS = re.findall(r"^```python\n(.*?)^```$", README, flags=re.DOTALL | re.MULTILINE)

# Every glyph is 500 units of 1000 wide; the font reaches from -200 to 800.
SIZE, WIDTH, TOP, BOTTOM = 10, 5.0, 8.0, -2.0
TEXT, AT = "Hi all", (20, 60)
PAGE = (0, 0, 200, 100)
PATH = (60, 45, 40, 10)
FIELD, LINK = (20, 20, 80, 32), (20, 58, 50, 70)
IMAGE_WIDTH, IMAGE_HEIGHT, IMAGE_AT = 30, 20, (150, 10)


def numbers(values) -> bytes:
    return " ".join(str(value) for value in values).encode()


OBJECTS = {
    1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [8 0 R] >> >>",
    2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    3: b"<< /Type /Page /Parent 2 0 R /MediaBox [%s] /Contents 4 0 R /Annots [8 0 R 9 0 R]"
    b" /Resources << /Font << /F1 5 0 R >> /XObject << /Im 7 0 R >> >> >>" % numbers(PAGE),
    4: stream(
        b"BT /F1 %d Tf %s Td (%s) Tj ET 1 0 0 RG 2 w %s re S q %d 0 0 %d %s cm /Im Do Q"
        % (
            SIZE,
            numbers(AT),
            TEXT.encode(),
            numbers(PATH),
            IMAGE_WIDTH,
            IMAGE_HEIGHT,
            numbers(IMAGE_AT),
        )
    ),
    5: b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Made /Encoding /WinAnsiEncoding"
    b" /FirstChar 32 /LastChar 126 /Widths [%s] /FontDescriptor 6 0 R >>" % numbers([500] * 95),
    6: b"<< /Type /FontDescriptor /FontName /ABCDEF+Made /Flags 32 /FontBBox [0 -200 1000 800]"
    b" /ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>",
    7: stream(
        b"\x00\xff",
        b"/Type /XObject /Subtype /Image /Width 2 /Height 1 /ColorSpace /DeviceGray"
        b" /BitsPerComponent 8",
    ),
    8: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (name) /V (Ada) /F 4 /Rect [%s] >>"
    % numbers(FIELD),
    9: b"<< /Type /Annot /Subtype /Link /Contents (a link) /F 4 /Rect [%s] >>" % numbers(LINK),
}
DATA = build(OBJECTS, 1)


def printed(*rows) -> str:
    return "".join(" ".join(str(item) for item in row) + "\n" for row in rows)


def text_box(first: int, last: int) -> Rect:
    """The box of the characters `first` to `last` of TEXT."""
    x, y = AT
    return Rect(x + first * WIDTH, y + BOTTOM, x + (last + 1) * WIDTH, y + TOP)


def text() -> str:
    glyphs = (
        (letter, Point(AT[0] + index * WIDTH, AT[1]), 0.0, float(SIZE))
        for index, letter in enumerate(TEXT)
    )
    return printed(("Hi", text_box(0, 1)), ("all", text_box(3, 5)), (TEXT, text_box(0, 5)), *glyphs)


def quick_start() -> str:
    # The region of the example, 50 to 110 by 40 to 60, at 3 pixels per unit.
    return printed(
        (0, Rect(*PAGE), 0, 3),
        ((),),
        (180, 60, 180, Matrix(3, 0, 0, -3, -150, 180)),
        (pdfacts.engine_info(),),
    )


def image_corners() -> Quad:
    (x, y), w, h = IMAGE_AT, IMAGE_WIDTH, IMAGE_HEIGHT
    return Quad(Point(x, y), Point(x + w, y), Point(x + w, y + h), Point(x, y + h))


# The blocks that read the file: a line that only this block has, and what it
# prints, asked for after it ran.
READING = [
    ("# the versions your facts depend on", lambda: printed((pdfacts.engine_info(),))),
    ('data = Path("form.pdf").read_bytes()', quick_start),
    ("pdfacts.words(document, 0, rules=pdfacts.TextRules.V3)", text),
    (
        "pdfacts.widgets(document, 0)",
        lambda: printed(("name", "Ada", Rect(*FIELD)), ("text", None, None)),
    ),
    ("pdfacts.paths(document, 0)", lambda: printed((True, 2.0, 1), (2, 1, image_corners()))),
    (
        "pdfacts.annotations(document, 0)",
        lambda: printed(("Link", Rect(*LINK), "a link")),
    ),
    ("pdfacts.inspect(document)", lambda: printed((len(OBJECTS), None, ()))),
]
RECOVERY = "except pdfacts.DamagedFileError:"
DECRYPTION = "pdfacts.decrypt(data)"
EDITING = "pdfacts.EditSession(data)"


def run(block: str, data: bytes) -> dict:
    """The names the block leaves behind."""
    names = {"pdfacts": pdfacts, "data": data}
    exec(compile(block, "README.md", "exec"), names)
    return names


def block_with(line: str) -> str:
    (block,) = [block for block in BLOCKS if line in block]
    return block


def test_every_block_has_its_test():
    lines = [*(line for line, _ in READING), RECOVERY, DECRYPTION, EDITING]
    assert sorted(block_with(line) for line in lines) == sorted(BLOCKS)


@pytest.mark.parametrize(("line", "expected"), READING, ids=[line for line, _ in READING])
def test_a_block_prints_what_the_file_was_built_from(line, expected, tmp_path, monkeypatch, capsys):
    (tmp_path / "form.pdf").write_bytes(DATA)
    monkeypatch.chdir(tmp_path)
    pdfacts.open(DATA).close()  # the engines have started, whatever ran before
    run(block_with(line), DATA)
    assert capsys.readouterr().out == expected()


def test_the_block_on_damaged_files_opens_one_that_is_not(capsys):
    names = run(block_with(RECOVERY), DATA)
    assert capsys.readouterr().out == "1\n"
    assert "recovery" not in names


def test_the_block_on_damaged_files_recovers_one(capsys):
    cut = truncate(DATA, before=b"xref")
    with pytest.raises(pdfacts.DamagedFileError):
        pdfacts.open(cut)
    names = run(block_with(RECOVERY), cut)
    pages, last = capsys.readouterr().out.splitlines()
    assert pages.startswith("1 (") and last == "1"
    assert names["data"] == names["recovery"].data != cut
    assert names["document"].closed


def test_the_block_on_decryption(capsys):
    names = run(block_with(DECRYPTION), encrypt(DATA, user="", owner="owner"))
    assert capsys.readouterr().out == "1\n"
    with pdfacts.open(names["data"]) as document:
        assert pdfacts.inspect(document).encryption is None


def test_the_block_on_the_edit_session(capsys):
    names = run(block_with(EDITING), DATA)
    assert capsys.readouterr().out == f"1 {len(names['session'].data)}\n"
    with pdfacts.open(names["session"].data) as document:
        assert [w.field.value for w in pdfacts.widgets(document, 0)] == ["Ada"]
