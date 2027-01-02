"""The Python blocks of the README, run as written, one test each.

The file they read is built here, and what they print is compared with what it
was built from. The installation and the quick start run with nothing given; the
blocks after them are given `pdfacts` and `data`, as the README says.
"""

import re
from importlib import metadata
from pathlib import Path

import pytest

import pdfacts
from pdfacts import (
    AppearanceKind,
    DisplayColour,
    Matrix,
    Name,
    NameEncoding,
    ObjectRef,
    Point,
    Quad,
    Rect,
)
from synthetic.builder import build, stream, truncate
from synthetic.encryption import encrypt

README = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
BLOCKS = re.findall(r"^```python\n(.*?)^```$", README, flags=re.DOTALL | re.MULTILINE)

# Every glyph is 500 units of 1000 wide; the font reaches from -200 to 800.
SIZE, WIDTH, TOP, BOTTOM = 10, 5.0, 8.0, -2.0
TEXT, AT = "Hi all", (20, 60)
TURNED, TURNED_AT = "up", (130, 40)  # by 90 degrees, to the left
PAGE = (0, 0, 200, 100)
PATH = (60, 45, 40, 10)
FIELD, LINK = (20, 20, 80, 32), (20, 58, 50, 70)
BOX = (90, 20, 100, 30)
IMAGE_WIDTH, IMAGE_HEIGHT, IMAGE_AT = 30, 20, (150, 10)


def numbers(values) -> bytes:
    return " ".join(str(value) for value in values).encode()


OBJECTS = {
    1: (
        b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [8 0 R 10 0 R] >>"
        b" /OpenAction << /S /JavaScript /JS (app.alert(1)) >> >>"
    ),
    2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    3: b"<< /Type /Page /Parent 2 0 R /MediaBox [%s] /Rotate 180 /Contents 4 0 R"
    b" /Annots [8 0 R 9 0 R 10 0 R]"
    b" /Resources << /Font << /F1 5 0 R >> /XObject << /Im 7 0 R >> >> >>" % numbers(PAGE),
    4: stream(
        b"BT /F1 %d Tf %s Td (%s) Tj 0 1 -1 0 %s Tm (%s) Tj ET"
        b" 1 0 0 RG 2 w %s re S q %d 0 0 %d %s cm /Im Do Q"
        % (
            SIZE,
            numbers(AT),
            TEXT.encode(),
            numbers(TURNED_AT),
            TURNED.encode(),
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
    10: b"<< /Type /Annot /Subtype /Widget /FT /Btn /T (agree) /V /Yes /AS /Yes /F 4 /Rect [%s]"
    b" /AP << /N << /Yes 11 0 R /Off 11 0 R >> >> >>" % numbers(BOX),
    11: stream(b"", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]"),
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
    x, y = TURNED_AT
    turned_box = Rect(x - TOP, y, x - BOTTOM, y + len(TURNED) * WIDTH)
    turned = (
        (letter, Point(x, y + index * WIDTH), 90.0, float(SIZE))
        for index, letter in enumerate(TURNED)
    )
    return printed(
        ("Hi", text_box(0, 1)),
        ("all", text_box(3, 5)),
        (TURNED, turned_box),
        (TEXT, text_box(0, 5)),
        (TURNED, turned_box),
        *glyphs,
        *turned,
    )


def search_result() -> str:
    x, y = AT
    right = x + len(TEXT) * WIDTH
    quad = Quad(
        Point(x, y + BOTTOM), Point(right, y + BOTTOM), Point(right, y + TOP), Point(x, y + TOP)
    )
    return printed(((quad,),))


def quick_start() -> str:
    # The region of the example, 50 to 110 by 40 to 60, at 3 pixels per unit. The page is
    # shown upside down, so there the region reaches from 90 to 150 and from 40 to 60.
    return printed(
        (0, Rect(*PAGE), 180, 3),
        ((),),
        (180, 60, 180, Matrix(3, 0, 0, -3, -270, 180)),
        (pdfacts.engine_info(),),
    )


def state(name: str) -> Name:
    return Name(name.encode(), name, NameEncoding.UTF8)


def fields() -> str:
    yes, off = state("Yes"), state("Off")
    return printed(
        ("name", "Ada", Rect(*FIELD)),
        ("text", None, None),
        ("agree", yes, Rect(*BOX)),
        ("checkbox", yes, (off, yes)),
    )


def drawings() -> str:
    red = DisplayColour(255, 0, 0, 255)
    return printed((red, 2.0, 1), (2, 1, image_corners()))


def image_corners() -> Quad:
    (x, y), w, h = IMAGE_AT, IMAGE_WIDTH, IMAGE_HEIGHT
    return Quad(Point(x, y), Point(x + w, y), Point(x + w, y + h), Point(x, y + h))


INSTALLATION = "# the versions your facts depend on"
QUICK_START = 'data = Path("form.pdf").read_bytes()'
# The blocks that read the file: a line that only this block has, and what it
# prints, asked for after it ran.
READING = [
    ("info = pdfacts.document_info(document)", lambda: "None\n"),
    ("pdfacts.xmp_metadata(document", lambda: ""),
    ("pdfacts.links(document, 0)", lambda: printed((Rect(*LINK),))),
    ("pdfacts.outline(document)", lambda: "()\n"),
    ("pdfacts.page_labels(document)", lambda: "None\n"),
    (QUICK_START, quick_start),
    ("for word in pdfacts.words(document, 0, rules=pdfacts.TextRules.V3)", text),
    ("matches = pdfacts.find_text(", search_result),
    ("pdfacts.widgets(document, 0)", fields),
    ("pdfacts.paths(document, 0)", drawings),
    (
        "pdfacts.annotations(document, 0)",
        lambda: printed(("Link", Rect(*LINK), "a link")),
    ),
    ("limits = pdfacts.Limits(", lambda: "0\n"),
    ("pdfacts.inspect(document)", lambda: printed((len(OBJECTS), None, ()))),
    (
        "pdfacts.appearances(document, 0, max_bytes=100_000)",
        lambda: printed(
            *(
                (ObjectRef(object_number=11, generation=0), AppearanceKind.NORMAL, state(name), b"")
                for name in ("Off", "Yes")
            )
        ),
    ),
    (
        "pdfacts.scripts(document, max_script_bytes=100_000)",
        lambda: printed((0, None, "app.alert(1)")),
    ),
]
RECOVERY = "except pdfacts.DamagedFileError:"
DECRYPTION = "pdfacts.decrypt(data)"
PAGE_SELECTION = "pdfacts.SelectPages("
PAGE_EDIT = "pdfacts.RotatePage("
MARKING = "pdfacts.PlaceMark("
PLACING_TEXT = "pdfacts.PlaceText("
EDITING = "edited = pdfacts.EditSession(data)"
FILLING = 'pdfacts.Fill(name.ref, "Müller")'
CHINESE = 'pdfacts.Fill(name.ref, "张三", font=ttf_bytes, subset=True)'
MULTILINE = "pdfacts.Fill(notes.ref,"
RADIO = "pdfacts.Fill(route.ref, choice)"
CHOICES = "pdfacts.Fill(palette.ref, picks)"
FLATTENING = "pdfacts.FlattenForms()"
COMPATIBLE = 'pdfacts.FlattenForms(mode="compatible")'
STATIC = 'pdfacts.FlattenForms(mode="static")'


def run(block: str, given: dict | None = None) -> dict:
    """The names the block leaves behind."""
    names = dict(given or {})
    exec(compile(block, "README.md", "exec"), names)
    return names


def continued(block: str, data: bytes) -> dict:
    """The same, for a block that continues the quick start."""
    return run(block, {"pdfacts": pdfacts, "data": data})


def block_with(line: str) -> str:
    (block,) = [block for block in BLOCKS if line in block]
    return block


def test_every_block_has_its_test():
    lines = [
        INSTALLATION,
        *(line for line, _ in READING),
        RECOVERY,
        DECRYPTION,
        PAGE_EDIT,
        PAGE_SELECTION,
        MARKING,
        PLACING_TEXT,
        EDITING,
        FILLING,
        CHINESE,
        MULTILINE,
        RADIO,
        CHOICES,
        FLATTENING,
        COMPATIBLE,
        STATIC,
    ]
    assert sorted(block_with(line) for line in lines) == sorted(BLOCKS)


def test_page_selection_example():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R] /Count 3 /MediaBox [0 0 100 200] >>",
            3: b"<< /Type /Page /Parent 2 0 R >>",
            4: b"<< /Type /Page /Parent 2 0 R >>",
            5: b"<< /Type /Page /Parent 2 0 R >>",
        },
        1,
    )
    result = continued(block_with(PAGE_SELECTION), data)
    assert result["shorter"].carried.page_map == (0, None, 1)
    assert result["reversed_copy"].carried.page_map == (2, 1, 0)
    assert result["excerpt"].carried.page_map == (None, 0, None)
    assert result["first"].carried.page_map == (0, None, None)
    assert result["rest"].carried.page_map == (None, 0, 1)


def test_page_edit_example():
    result = continued(block_with(PAGE_EDIT), DATA)["copy"]
    with pdfacts.open(result) as doc:
        assert doc.pages[0].geometry.rotation == 270
        assert doc.pages[0].geometry.visible_box == Rect(10, 5, 190, 95)


def test_the_block_on_the_installation(capsys):
    run(block_with(INSTALLATION))
    shown = capsys.readouterr().out
    assert shown.startswith("EngineInfo(") and shown.count("\n") == 1
    for package in ("pdfacts", "pypdfium2", "pikepdf"):
        assert f"{package}='{metadata.version(package)}'" in shown


@pytest.mark.parametrize(("line", "expected"), READING, ids=[line for line, _ in READING])
def test_a_block_prints_what_the_file_was_built_from(line, expected, tmp_path, monkeypatch, capsys):
    (tmp_path / "form.pdf").write_bytes(DATA)
    monkeypatch.chdir(tmp_path)
    if line == QUICK_START:
        names = run(block_with(line))
        assert names["data"] == DATA
    else:
        names = continued(block_with(line), DATA)
    assert capsys.readouterr().out == expected()
    assert names["document"].closed


def test_the_block_on_damaged_files_opens_one_that_is_not(capsys):
    names = continued(block_with(RECOVERY), DATA)
    assert capsys.readouterr().out == "1\n"
    assert "recovery" not in names and names["document"].closed


def test_the_block_on_damaged_files_recovers_one(capsys):
    cut = truncate(DATA, before=b"xref")
    with pytest.raises(pdfacts.DamagedFileError):
        pdfacts.open(cut)
    names = continued(block_with(RECOVERY), cut)
    warnings = names["recovery"].warnings
    assert warnings
    assert capsys.readouterr().out == printed((1, warnings), (1,))
    assert names["data"] == names["recovery"].data != cut
    assert names["document"].closed


def test_the_block_on_decryption(capsys):
    names = continued(block_with(DECRYPTION), encrypt(DATA, user="", owner="owner"))
    assert capsys.readouterr().out == "1\n"
    with pdfacts.open(names["data"]) as document:
        assert pdfacts.inspect(document).encryption is None


def test_the_block_on_the_edit_session(capsys):
    names = continued(block_with(EDITING), DATA)
    edited = names["edited"]
    assert isinstance(edited, pdfacts.Edited)
    assert edited.data != DATA
    assert capsys.readouterr().out == f"1 {len(edited.data)}\n"
    with pdfacts.open(edited.data) as document:
        assert [w.field.value for w in pdfacts.widgets(document, 0)][0] == "Ada"


def test_mark_to_the_right_of_a_word():
    names = continued(block_with(MARKING), DATA)
    with pdfacts.open(names["marked"]) as doc:
        original, check = pdfacts.paths(doc, 0)
        assert original.subpaths[0].rect == Rect(60, 45, 100, 55)
        # "all" ends at 20 + 6 * 5. Its box is 10 units high.
        assert check.subpaths[0].segments[0].end == Point(55.5, 63.5)


def test_value_to_the_right_of_a_word():
    names = continued(block_with(PLACING_TEXT), DATA)
    with pdfacts.open(names["written"]) as doc:
        added = pdfacts.glyphs(doc, 0, rules=pdfacts.TextRules.V2)[-3:]
        assert "".join(g.text for g in added) == "Ada"
        # "all" ends at 20 + 6 * 5. The label's bottom is 60 - 2.
        assert added[0].origin == Point(54, 58)


def _form_input():
    objects = OBJECTS.copy()
    objects[1] = objects[1].replace(
        b"/Fields", b"/DR << /Font << /Body 13 0 R >> >> /DA (/Body 0 Tf 0 g) /Fields"
    )
    objects[13] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    objects[10] = (
        objects[10]
        .replace(b"/V /Yes /AS /Yes", b"/V /Off /AS /Off")
        .replace(b"/Yes 11 0 R", b"/Yes 12 0 R")
    )
    objects[12] = stream(b"1 1 8 8 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]")
    return build(objects, 1)


def test_the_form_filling_example():
    names = continued(block_with(FILLING), _form_input())
    with pdfacts.open(names["filled"]) as document:
        note, box = pdfacts.fields(document)
        assert note.value == "Müller"
        assert pdfacts.widgets(document, 0)[0].field == note
        assert box.value.raw == pdfacts.widgets(document, 0)[1].state.raw == b"Yes"


def test_the_chinese_filling_example():
    from test_fill_fonts import _font

    data = _form_input()
    with pdfacts.open(data) as document:
        name, box = pdfacts.fields(document)
    names = run(
        block_with(CHINESE), dict(pdfacts=pdfacts, data=data, name=name, box=box, ttf_bytes=_font())
    )
    with pdfacts.open(names["filled"]) as document:
        note, box = pdfacts.fields(document)
        assert note.value == "张三"
        assert box.value.raw == b"Yes"


def test_the_multiline_filling_example():
    from test_fill_text import _objects

    objects = _objects(existing=False, extra=b"/Ff 4096", da=b"/Body 9 Tf")
    objects[20] = objects[20].replace(b"(town)", b"(notes)")
    names = continued(block_with(MULTILINE), build(objects, 1))
    with pdfacts.open(names["filled"]) as document:
        note, box = pdfacts.fields(document)
        assert note.value == "North entrance\nPlease ring twice."
        assert box.value.raw == b"Off"
        assert pdfacts.appearances(document, 0, 4096)[0].data.count(b"Tj") == 2


def test_the_radio_example():
    from test_fill_radio import _radio

    names = continued(block_with(RADIO), build(_radio(), 1))
    with pdfacts.open(names["filled"]) as document:
        assert pdfacts.fields(document)[2].value.raw == b"East"
        assert pdfacts.widgets(document, 0)[-1].state.raw == b"Off"
        assert pdfacts.widgets(document, 1)[0].state.raw == b"East"


def test_the_choice_example():
    from test_fill_choices import MULTI, _form

    objects = _form()
    objects[1] = objects[1].replace(b"100 0 R]", b"100 0 R 110 0 R]")
    objects[4] = objects[4].replace(b"72 0 R]", b"72 0 R 110 0 R]")
    objects[110] = _form(MULTI)[100].replace(b"(colour)", b"(palette)")
    names = continued(block_with(CHOICES), build(objects, 1))
    with pdfacts.open(names["filled"]) as document:
        colour, palette = pdfacts.fields(document)[-2:]
        assert colour.value == ("b",)
        assert palette.value == ("r", "b")


@pytest.mark.parametrize("blank", [False, True])
def test_static_copy_example(capsys, blank):
    from test_flatten_static import form
    from test_flatten_static_blank import objects, packed

    data = packed(objects()) if blank else build(form(), 1)
    names = continued(block_with(STATIC), data)
    counts = "2 2 1 1 0" if blank else "2 2 0 0 0"
    assert capsys.readouterr().out == (
        f"{counts}\n0 0 K JavaScript\n0 0 F JavaScript\n0 1 F JavaScript\n"
    )
    assert names["preview"].width == 200


def test_static_copy_example_with_hairline(capsys):
    from test_flatten_compatible import REF, missing

    names = continued(block_with(STATIC), build(missing(), 1))
    assert names["result"].generated_appearances == (REF,)
    assert capsys.readouterr().out == "2 2 1 0 0\nLinks retained 1\nNew checkbox outline 0 2\n"
    assert names["preview"].width == 280


def test_static_copy_example_with_empty_extension(capsys):
    from test_flatten_static import form

    objects = form(False)
    objects[1] = objects[1].replace(b"/Fields", b"/TEST_Empty << >> /Fields")
    names = continued(block_with(STATIC), build(objects, 1))
    assert capsys.readouterr().out == "2 2 0 0 0\nEmpty form extensions removed 1\n"
    assert names["preview"].width == 200


def test_static_copy_example_with_empty_marker(capsys):
    from test_flatten_static import form
    from test_static_appearances import marker

    objects = form(False)
    objects[8] = marker(resources=b"/Resources << >>")
    names = continued(block_with(STATIC), build(objects, 1))
    assert capsys.readouterr().out == "2 2 0 0 0\nmarker 0 1\n"
    assert names["preview"].width == 200


def test_static_copy_example_with_separate_field_owner(capsys):
    from test_static_pipeline import nested

    objects = nested()
    objects[1] = objects[1].replace(b"/OpenAction 23 0 R", b"")
    del objects[23]
    names = continued(block_with(STATIC), build(objects, 1))
    assert capsys.readouterr().out == (
        "2 3 2 1 3\n12 0 K JavaScript\n12 0 F JavaScript\n0 0 K JavaScript\n"
    )
    assert names["preview"].width == 200


def test_compatible_flattening_example(capsys):
    from test_flatten_compatible import REF, missing

    names = continued(block_with(COMPATIBLE), build(missing(), 1))
    assert names["result"].generated_appearances == (REF,)
    assert capsys.readouterr().out == "0 2\n"
    assert names["preview"].width == 280


@pytest.mark.parametrize("tagged,blank", [(False, False), (True, False), (False, True)])
def test_the_flattening_example(tagged, blank):
    from test_fill_text import _objects

    objects = _objects(existing=False)
    objects[30] = objects[30].replace(b"/Subtype /Widget", b"/Subtype /Widget /F 4")
    if blank:
        objects[1] = objects[1].replace(b"30 0 R]", b"30 0 R 31 0 R]")
        objects[4] = objects[4].replace(b"/Annots []", b"/Annots [31 0 R]")
        objects[31] = b"<< /FT /Tx /T (notes) /Subtype /Widget /Rect [10 8 160 32] /F 4 >>"
    if tagged:
        objects[1] = objects[1].replace(
            b"/Pages", b"/MarkInfo << /Marked true >> /StructTreeRoot 70 0 R /Pages"
        )
        for i, n in enumerate((3, 4)):
            objects[n] = objects[n].replace(b"/Parent", b"/StructParents %d /Parent" % i)
        objects[70] = (
            b"<< /Type /StructTreeRoot /K [72 0 R 73 0 R] "
            b"/ParentTree << /Nums [0 [] 1 [] 2 72 0 R 3 73 0 R] >> >>"
        )
        for key, n in enumerate((20, 30), 2):
            objects[n] = objects[n].replace(b"/Rect", b"/StructParent %d /Rect" % key)
            objects[70 + key] = (
                b"<< /S /Form /P 70 0 R /K << /Type /OBJR /Pg 3 0 R /Obj %d 0 R >> >>" % n
            )
    data = build(objects, 1)
    names = continued(block_with(FLATTENING), data)
    with pdfacts.open(data) as original, pdfacts.open(names["saved"]) as saved:
        assert pdfacts.fields(original)[0].value is None
        assert pdfacts.fields(saved)[0].value == "München"
        assert len(pdfacts.widgets(saved, 0)) == 2
        if blank:
            (notes,) = pdfacts.widgets(saved, 1)
            assert notes.field.value is None and notes.appearance is None
    with pdfacts.open(names["flat"]) as document:
        assert all(pdfacts.widgets(document, i) == () for i in range(2))
    preview = names["preview"]
    assert (preview.width, preview.height) == (400, 80)
    assert min(preview.data) < 100


def test_static_example_reports_only_the_lost_date_count(capsys):
    from test_static_blank_evidence import blanks

    names = continued(block_with(STATIC), build(blanks(), 1))
    assert capsys.readouterr().out == "1 2 1 0 0\nWidget modification dates lost 1\n"
    assert names["result"].page_count == 2


def test_static_example_distinguishes_unused_lists_from_widgets(capsys):
    from test_flatten_static_blank import objects

    o = objects()
    o[14] = b"[5 0 R 6 0 R]"
    continued(block_with(STATIC), build(o, 1))
    assert capsys.readouterr().out == (
        "2 2 1 1 0\nUnused widget lists removed 1\n"
        "0 0 K JavaScript\n0 0 F JavaScript\n0 1 F JavaScript\n"
    )


def test_static_example_reports_navigation_without_targets(capsys):
    from test_static_navigation import old_subtree

    continued(block_with(STATIC), build(old_subtree(), 1))
    assert capsys.readouterr().out == (
        "2 2 0 0 0\nLinks retained 1\nBookmarks retained 3\nObsolete bookmarks removed 2\n"
        "0 0 K JavaScript\n0 0 F JavaScript\n0 2 F JavaScript\n"
    )


def test_static_example_reports_reset_without_names_or_script_text(capsys):
    from test_static_reset_interactions import controls

    continued(block_with(STATIC), build(controls(), 1))
    assert capsys.readouterr().out == (
        "2 2 0 0 0\nDocument scripts removed 1\nLinks retained 1\nBookmarks retained 3\n"
        "Check the saved view against the intended result. Scripts did not run.\n"
        "0 0 A ResetForm\nFields excluded from reset 2\n0 2 F JavaScript\n"
    )


def test_static_example_counts_visibility_changes_without_targets(capsys):
    from test_flatten_static import form
    from test_static_visibility import click

    continued(block_with(STATIC), build(click(form(False)), 1))
    assert (
        capsys.readouterr().out
        == "2 2 0 0 0\n0 0 A Hide\nHide instructions 2 show instructions 1\n"
    )


def test_static_example_identifies_only_the_screen_use_of_shared_art(capsys):
    from test_static_screen import screen

    continued(block_with(STATIC), build(screen(), 1))
    assert capsys.readouterr().out == (
        "2 2 0 0 0\nScreen only 0 0\nCheck that the printer respects layer settings.\n"
    )


def test_static_example_keeps_overlapping_drawings_separate(capsys):
    from test_static_marker_overlap import intersecting

    continued(block_with(STATIC), build(intersecting(), 1))
    assert capsys.readouterr().out == (
        "2 2 0 0 0\nOverlapping marker kept 0 0\nOverlapping marker kept 0 1\n"
    )


def test_static_example_does_not_count_a_saved_space_as_blank(capsys):
    from test_static_saved_space import two_pages

    continued(block_with(STATIC), build(two_pages(), 1))
    assert capsys.readouterr().out == (
        "1 2 0 0 0\nSingle-space drawing kept, editing defaults lost 1 0\n"
    )


def test_static_example_separates_unused_and_live_labels(capsys):
    from test_static_unused_fields import declarations

    continued(block_with(STATIC), build(declarations(), 1))
    assert capsys.readouterr().out == (
        "3 3 2 2 0\nUnused field records removed 1\nUnused field labels lost 1\n"
        "12 0 K JavaScript\n12 0 F JavaScript\n"
    )


@pytest.mark.parametrize("decoration", [False, True])
def test_static_example_distinguishes_a_missing_mark_from_an_unowned_one(capsys, decoration):
    from test_static_artifact_positions import holes
    from test_static_detached_marks import isolated

    if decoration:
        objects, label = holes(), "Decorations without a reading position"
    else:
        objects, label = isolated(), "Empty text positions preserved"
    continued(block_with(STATIC), build(objects, 1))
    assert capsys.readouterr().out == f"1 2 0 0 0\n{label} 1\nLinks retained 2\n"


def test_static_example_warns_about_text_marked_as_artifact(capsys):
    from test_static_logical_artifacts import conflict

    continued(block_with(STATIC), build(conflict(), 1))
    output = capsys.readouterr().out
    assert "Text marked as an artifact, readers may skip it 1" in output
    assert "sample" not in output


def test_static_example_warns_about_layout_outside_the_reading_order(capsys):
    from test_static_detached_layout import layout

    continued(block_with(STATIC), build(layout(), 1))
    output = capsys.readouterr().out
    assert "Readers may skip paragraphs outside the reading order 1" in output
    assert "sample" not in output


def test_static_example_separates_link_and_index_losses(capsys):
    from test_static_parent_integration import joint

    continued(block_with(STATIC), build(joint(), 1))
    output = capsys.readouterr().out
    assert "Independent index entries removed 2" in output
    assert "Empty title records removed 2" in output
    assert "Unlisted links and annotation contents removed 1" in output
    assert "Links retained 2" in output
    assert "Click actions removed, address text may remain 1" in output
    assert not any(token in output for token in ("private-", "example.invalid", "First", "sample"))


def test_static_example_reports_hidden_review_information(capsys):
    from test_flatten_strikeout import strikeout

    continued(block_with(STATIC), build(strikeout(), 1))
    assert capsys.readouterr().out == (
        "1 2 0 0 0\nHidden strikeouts retained, check contents and author 1\nLinks retained 2\n"
    )


def test_static_copy_example_with_cmyk_hairline(capsys):
    from test_static_cmyk import process, source

    continued(block_with(STATIC), source(process()))
    assert capsys.readouterr().out == (
        "2 2 1 0 0\nLinks retained 1\nNew checkbox outline 0 2\nCheck width and separations 0 2\n"
    )


def test_service_example_bounds_content_and_pixels():
    block = block_with("limits = pdfacts.Limits(")
    assert "max_render_pixels=" in block
    assert "max_content_bytes_per_page=" in block
