"""Errors and limits on paths the other tests do not take (#268).

A coverage audit before 1.0 found these paths untested; they are gaps in the
tests, not defects observed. Every file is built here with the byte-level
builder (encrypted by pikepdf where encryption is the point), and every value
expected follows from the construction: the objects counted, the forms drawn,
the characters shown, the bytes given (AGENTS.md, rule 2). An engine failure
is made at the engine boundary, a backend method raising EngineFailure, as
the other tests make it.
"""

from __future__ import annotations

import pypdfium2.raw as pdfium_c
import pytest

import pdfacts
from pdfacts import (
    ClosedError,
    DamagedFileError,
    EmptyInputError,
    EngineError,
    LimitExceededError,
    Limits,
    LimitUncheckedError,
    Matrix,
    NotPdfError,
    RecoveryFailedError,
    TextRules,
    Unknown,
    UnknownReason,
)
from pdfacts.backends import pdfium as pdfium_backend
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.protocols import DecryptedBytes, EngineFailure, FailureKind
from pdfacts.edit import Decrypt, EditSession, Rewrite
from pdfacts.edit.session import Edited
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

# QPDF looks for the header in the first 1024 bytes; PDFium further.
JUNK = b"x" * 1024

FONT = (
    b"<< /Type /Font /Subtype /TrueType /BaseFont /Gate /FirstChar 32 /LastChar 126"
    b" /Widths [" + b" ".join([b"1000"] * 95) + b"] /Encoding /WinAnsiEncoding"
    b" /FontDescriptor 6 0 R >>"
)
DESCRIPTOR = (
    b"<< /Type /FontDescriptor /FontName /Gate /Flags 32 /FontBBox [0 -200 1000 800]"
    b" /ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>"
)
LINE_FORM = stream(b"0 0 m 10 0 l S", b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]")
SQUARE = b"<< /Type /Annot /Subtype /Square /Rect [10 10 20 20] >>"


def page_file(
    content: bytes = b"",
    *,
    resources: bytes = b"",
    annots: bytes = b"",
    catalog: bytes = b"",
    fonts: bytes = b"/F1 5 0 R",
    box: bytes = b"[0 0 400 300]",
    objects: dict[int, bytes] | None = None,
) -> bytes:
    """One page, object 4, of 400 x 300 unless `box` says otherwise, whose
    content is object 3 and font /F1 object 5."""
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox " + box + b" /Contents 3 0 R"
        b" /Resources << /Font << " + fonts + b" >> " + resources + b" >>"
    )
    if annots:
        page += b" /Annots " + annots
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R " + catalog + b">>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: stream(content),
            4: page + b" >>",
            5: FONT,
            6: DESCRIPTOR,
            **(objects or {}),
        },
        1,
    )


def encrypted(data: bytes) -> bytes:
    return encrypt(data, user="", owner="o")


def failing(kind: FailureKind = FailureKind.OTHER, detail: str = "it failed"):
    """A backend method that fails as an engine fails."""

    def fail(*args, **kwargs):
        raise EngineFailure(kind, detail)

    return fail


# The page draws its one form three times: three streams for PDFium to parse.
THREE_FORMS = page_file(
    b"/X Do /X Do /X Do", resources=b"/XObject << /X 10 0 R >>", objects={10: LINE_FORM}
)
# "Hello": five characters, five codes.
HELLO = page_file(b"BT /F1 10 Tf 100 200 Td (Hello) Tj ET")


# --- High 1: decrypt() and EditSession.apply() -----------------------------------------
#
# decrypt() raises every error of open(), then the errors of pages[i] for a page
# of the input; apply() with a Decrypt every error of decrypt(), with a Rewrite
# or without an operation every error of recover() (docs/conventions.md, the
# table of errors).


def apply_decrypt(data, *, limits=None, password=None):
    return EditSession(data, password=password).add(Decrypt()).apply(limits=limits)


def apply_rewrite(data, *, limits=None, password=None):
    return EditSession(data, password=password).add(Rewrite()).apply(limits=limits)


def apply_empty(data, *, limits=None, password=None):
    return EditSession(data, password=password).apply(limits=limits)


DECRYPTING = {"decrypt": pdfacts.decrypt, "apply with Decrypt": apply_decrypt}
REWRITING = {"apply with Rewrite": apply_rewrite, "apply without an operation": apply_empty}
EVERY_ENTRY = {**DECRYPTING, **REWRITING}
decrypting = pytest.mark.parametrize("call", list(DECRYPTING.values()), ids=list(DECRYPTING))
every_entry = pytest.mark.parametrize("call", list(EVERY_ENTRY.values()), ids=list(EVERY_ENTRY))


@every_entry
def test_an_empty_input(call):
    with pytest.raises(EmptyInputError):
        call(b"")


@every_entry
def test_an_input_without_a_header(call):
    # The header begins after the bytes QPDF and PDFium search.
    with pytest.raises(NotPdfError):
        call(b"x" * 1025 + encrypted(HELLO))


@every_entry
@pytest.mark.parametrize(
    "given, error",
    [
        ({"password": 1}, TypeError),
        ({"password": "a\0b"}, ValueError),
        ({"password": "\ud800"}, ValueError),
        ({"limits": {"max_bytes": 10}}, TypeError),
    ],
    ids=["a password not a string", "a NUL", "not UTF-8", "limits not Limits"],
)
def test_arguments_of_the_wrong_kind(call, given, error):
    with pytest.raises(error):
        call(encrypted(HELLO), **given)


@every_entry
def test_data_that_is_not_bytes(call):
    with pytest.raises(TypeError):
        call("%PDF-1.7")


@decrypting
def test_the_object_limit_holds_the_input(call, monkeypatch):
    """Objects 1 to 6 and /Size 7: refused as open() refuses it, before
    anything is written and before the encryption is looked at."""
    monkeypatch.setattr(qpdf_backend, "rewrite_decrypted", failing(detail="written"))
    with pytest.raises(LimitExceededError) as raised:
        call(HELLO, limits=Limits(max_objects=6))
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == ("max_objects", 6, 7)


@pytest.mark.parametrize("call", list(REWRITING.values()), ids=list(REWRITING))
def test_a_file_qpdf_cannot_rebuild(call):
    """A header and nothing else: no trailer to rebuild the file from."""
    with pytest.raises(RecoveryFailedError) as raised:
        call(b"%PDF-1.7\n")
    assert raised.value.detail.startswith("QPDF cannot rebuild the file: ")


@decrypting
def test_an_object_limit_that_cannot_be_checked(call):
    with pytest.raises(LimitUncheckedError) as raised:
        call(JUNK + encrypted(HELLO), limits=Limits(max_objects=100))
    assert (raised.value.limit, raised.value.allowed) == ("max_objects", 100)
    assert raised.value.reason.reason is UnknownReason.UNREADABLE
    assert raised.value.reason.detail.startswith("QPDF could not open the file: ")


@decrypting
def test_a_form_limit_that_cannot_be_checked(call):
    with pytest.raises(LimitUncheckedError) as raised:
        call(JUNK + encrypted(THREE_FORMS), limits=Limits(max_forms_per_page=10))
    assert (raised.value.limit, raised.value.allowed) == ("max_forms_per_page", 10)
    assert raised.value.reason.reason is UnknownReason.UNREADABLE
    assert raised.value.reason.detail.startswith("QPDF could not open the file: ")


@decrypting
def test_the_form_limit_holds_the_page_of_the_input(call, monkeypatch):
    """Three forms drawn, two allowed. The result written is replaced by a page
    that draws no form, so the count found is the input's."""
    data = encrypted(THREE_FORMS)
    call(data, limits=Limits(max_forms_per_page=3))
    monkeypatch.setattr(
        qpdf_backend,
        "rewrite_decrypted",
        lambda source, password: DecryptedBytes(data=HELLO, warnings=()),
    )
    with pytest.raises(LimitExceededError) as raised:
        call(data, limits=Limits(max_forms_per_page=2))
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_forms_per_page",
        2,
        3,
    )


@decrypting
def test_the_item_limit_holds_the_characters(call):
    data = encrypted(HELLO)
    call(data, limits=Limits(max_items_per_page=5))
    with pytest.raises(LimitExceededError) as raised:
        call(data, limits=Limits(max_items_per_page=4))
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_items_per_page",
        4,
        5,
    )


@decrypting
def test_the_pixel_limit_holds_the_renderings(call):
    # 400 by 300 units, rendered at scale 1.
    data = encrypted(HELLO)
    call(data, limits=Limits(max_render_pixels=120_000))
    with pytest.raises(LimitExceededError) as raised:
        call(data, limits=Limits(max_render_pixels=119_999))
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_render_pixels",
        119_999,
        120_000,
    )


@decrypting
def test_a_failure_of_qpdf_while_writing_is_an_engine_error(call, monkeypatch):
    monkeypatch.setattr(qpdf_backend, "rewrite_decrypted", failing())
    with pytest.raises(EngineError) as raised:
        call(encrypted(HELLO))
    assert (raised.value.engine, raised.value.detail) == ("qpdf", "it failed")


@pytest.mark.parametrize("call", list(REWRITING.values()), ids=list(REWRITING))
def test_a_failure_of_qpdf_while_rebuilding_is_an_engine_error(call, monkeypatch):
    monkeypatch.setattr(qpdf_backend, "rewrite_recovered", failing())
    with pytest.raises(EngineError) as raised:
        call(HELLO)
    assert (raised.value.engine, raised.value.detail) == ("qpdf", "it failed")


# --- High 2: max_items_per_page ---------------------------------------------------------

GREY = stream(
    b"\x00\xff\x80\x40\x20\x10",
    b"/Type /XObject /Subtype /Image /Width 3 /Height 2 /ColorSpace /DeviceGray"
    b" /BitsPerComponent 8",
)


def test_images_fail_the_item_limit_called_first():
    """A path and an image in the content, one path in an appearance: three items."""
    data = page_file(
        b"0 0 m 1 0 l S q 30 0 0 20 5 5 cm /Im Do Q",
        resources=b"/XObject << /Im 7 0 R >>",
        annots=b"[8 0 R]",
        objects={
            7: GREY,
            8: b"<< /Type /Annot /Subtype /Square /Rect [10 10 210 50] /AP << /N 9 0 R >> >>",
            9: stream(b"0 0 100 20 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 100 20]"),
        },
    )
    with pdfacts.open(data, limits=Limits(max_items_per_page=3)) as document:
        assert len(pdfacts.images(document, 0)) == 1
    with pdfacts.open(data, limits=Limits(max_items_per_page=2)) as document:
        with pytest.raises(LimitExceededError) as raised:
            pdfacts.images(document, 0)
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_items_per_page",
        2,
        3,
    )


@pytest.mark.parametrize("read", [pdfacts.paths, pdfacts.images], ids=["paths", "images"])
def test_the_entries_of_annots_alone_fail_the_item_limit(read):
    """No content and three squares without an appearance: three entries, no item drawn."""
    data = page_file(annots=b"[7 0 R 8 0 R 9 0 R]", objects={7: SQUARE, 8: SQUARE, 9: SQUARE})
    with pdfacts.open(data, limits=Limits(max_items_per_page=3)) as document:
        assert read(document, 0) == ()
    with pdfacts.open(data, limits=Limits(max_items_per_page=2)) as document:
        with pytest.raises(LimitExceededError) as raised:
            read(document, 0)
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_items_per_page",
        2,
        3,
    )


# /F2 maps the code of A to "fi": PDFium makes two characters of that one glyph.
LIGATURE_CMAP = (
    b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /L def"
    b" 1 begincodespacerange <00> <FF> endcodespacerange"
    b" 1 beginbfchar <41> <00660069> endbfchar endcmap"
    b" CMapName currentdict /CMap defineresource pop end end"
)
LIGATURE = page_file(
    b"BT /F2 10 Tf 100 200 Td (BAB) Tj ET",
    fonts=b"/F1 5 0 R /F2 7 0 R",
    objects={7: FONT[:-2] + b" /ToUnicode 8 0 R >>", 8: stream(LIGATURE_CMAP)},
)
# The same glyphs in /F1, which has no /ToUnicode: three characters.
NO_LIGATURE = page_file(b"BT /F1 10 Tf 100 200 Td (BAB) Tj ET")
TEXT_READERS = [pdfacts.glyphs, pdfacts.words, pdfacts.lines]
text_readers = pytest.mark.parametrize("read", TEXT_READERS, ids=["glyphs", "words", "lines"])


@text_readers
def test_v1_counts_the_characters_of_a_glyph_that_holds_several(read):
    """Three glyphs, B A B, and four characters: B, f, i, B."""
    with pdfacts.open(LIGATURE, limits=Limits(max_items_per_page=4)) as document:
        found = [item.text for item in read(document, 0, rules=TextRules.V1)]
    assert found == (["B", "fi", "B"] if read is pdfacts.glyphs else ["BfiB"])
    with pdfacts.open(LIGATURE, limits=Limits(max_items_per_page=3)) as document:
        with pytest.raises(LimitExceededError) as raised:
            read(document, 0, rules=TextRules.V1)
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_items_per_page",
        3,
        4,
    )


@text_readers
def test_v1_counts_one_character_for_a_glyph_without_a_ligature(read):
    """The control: three glyphs, B A B, three characters."""
    with pdfacts.open(NO_LIGATURE, limits=Limits(max_items_per_page=3)) as document:
        found = [item.text for item in read(document, 0, rules=TextRules.V1)]
    assert found == (["B", "A", "B"] if read is pdfacts.glyphs else ["BAB"])
    with pdfacts.open(NO_LIGATURE, limits=Limits(max_items_per_page=2)) as document:
        with pytest.raises(LimitExceededError) as raised:
            read(document, 0, rules=TextRules.V1)
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_items_per_page",
        2,
        3,
    )


@pytest.mark.parametrize("rules", [TextRules.V1, TextRules.V3], ids=["V1", "V3"])
@pytest.mark.parametrize("read", [pdfacts.words, pdfacts.lines], ids=["words", "lines"])
def test_words_and_lines_fail_the_item_limit(read, rules):
    """Hello: five characters with V1, five codes with V3."""
    with pdfacts.open(HELLO, limits=Limits(max_items_per_page=5)) as document:
        assert [item.text for item in read(document, 0, rules=rules)] == ["Hello"]
    with pdfacts.open(HELLO, limits=Limits(max_items_per_page=4)) as document:
        with pytest.raises(LimitExceededError) as raised:
            read(document, 0, rules=rules)
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_items_per_page",
        4,
        5,
    )


def widget(number: int, name: bytes) -> bytes:
    return (
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (" + name + b") /Rect [10 %d 100 %d]"
        b" /P 4 0 R >>" % (10 + 30 * number, 30 + 30 * number)
    )


def test_fields_do_not_count_against_the_item_limit():
    """Three fields, each with its widget on the page, and one item allowed."""
    data = page_file(
        annots=b"[7 0 R 8 0 R 9 0 R]",
        catalog=b"/AcroForm << /Fields [7 0 R 8 0 R 9 0 R] >> ",
        objects={7: widget(0, b"a"), 8: widget(1, b"b"), 9: widget(2, b"c")},
    )
    with pdfacts.open(data, limits=Limits(max_items_per_page=1)) as document:
        assert [field.name for field in pdfacts.fields(document)] == ["a", "b", "c"]
        with pytest.raises(LimitExceededError) as raised:
            pdfacts.widgets(document, 0)
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_items_per_page",
        1,
        3,
    )


# --- Medium 3: EngineError, and the form count, through every reader ------------------


def test_document_warnings_meet_a_failure_of_qpdf(monkeypatch):
    with pdfacts.open(HELLO) as document:
        monkeypatch.setattr(qpdf_backend.QpdfDocument, "warnings", failing())
        with pytest.raises(EngineError) as raised:
            document.warnings  # noqa: B018
    assert (raised.value.engine, raised.value.detail) == ("qpdf", "it failed")


@pytest.mark.parametrize(
    "read, method",
    [
        (pdfacts.fields, "field_tree"),
        (pdfacts.inspect, "structure"),
        (lambda document: pdfacts.scripts(document, max_script_bytes=100), "active_content"),
    ],
    ids=["fields", "inspect", "scripts"],
)
def test_the_document_readers_meet_a_failure_of_qpdf(read, method, monkeypatch):
    with pdfacts.open(HELLO) as document:
        monkeypatch.setattr(qpdf_backend.QpdfDocument, method, failing())
        with pytest.raises(EngineError) as raised:
            read(document)
    assert (raised.value.engine, raised.value.detail) == ("qpdf", "it failed")


@pytest.mark.parametrize(
    "backend, engine",
    [(pdfium_backend.PdfiumDocument, "pdfium"), (qpdf_backend.QpdfDocument, "qpdf")],
    ids=["PDFium", "QPDF"],
)
def test_leaving_with_meets_a_failure_to_close(backend, engine, monkeypatch):
    """The engine closes and then reports a failure: the document is closed all
    the same, and a further close() does nothing."""
    real = backend.close

    def close(self):
        real(self)
        raise EngineFailure(FailureKind.OTHER, "it failed")

    monkeypatch.setattr(backend, "close", close)
    with pytest.raises(EngineError) as raised:
        with pdfacts.open(HELLO) as document:
            pass
    assert (raised.value.engine, raised.value.detail) == (engine, "it failed")
    assert document.closed
    document.close()


def test_a_page_meets_a_failure_of_pdfium(monkeypatch):
    with pdfacts.open(HELLO) as document:
        monkeypatch.setattr(pdfium_backend.PdfiumDocument, "visible_box", failing())
        with pytest.raises(EngineError) as raised:
            document.pages[0]
    assert (raised.value.engine, raised.value.detail) == ("pdfium", "it failed")


@pytest.mark.parametrize(
    "rules, backend, method, engine",
    [
        (TextRules.V1, pdfium_backend.PdfiumDocument, "page_text", "pdfium"),
        (TextRules.V2, qpdf_backend.QpdfDocument, "page_content_text", "qpdf"),
    ],
    ids=["V1", "V2"],
)
def test_glyphs_meet_a_failure_of_an_engine(rules, backend, method, engine, monkeypatch):
    with pdfacts.open(HELLO) as document:
        document.pages[0]
        monkeypatch.setattr(backend, method, failing())
        with pytest.raises(EngineError) as raised:
            pdfacts.glyphs(document, 0, rules=rules)
    assert (raised.value.engine, raised.value.detail) == (engine, "it failed")


@pytest.mark.parametrize(
    "fails, detail",
    [
        ("FPDFFont_GetGlyphPath", "PDFium could not reset its substitute fonts"),
        ("FPDFText_CountChars", "PDFium could not measure its substitute fonts"),
    ],
    ids=["set", "measure"],
)
@pytest.mark.parametrize(
    "read",
    [lambda document: document.pages[0], lambda document: pdfacts.glyphs(document, 0)],
    ids=["pages", "glyphs"],
)
def test_substitute_fonts_pdfium_cannot_set_or_measure_are_an_engine_error(
    read, fails, detail, monkeypatch
):
    """As the first time in a process, when the fonts are set and measured
    before a page is loaded; the PDFium call that sets or measures gives nothing."""
    with pdfacts.open(HELLO) as document:
        monkeypatch.setattr(pdfium_backend, "_settled", None)
        monkeypatch.setattr(pdfium_c, fails, lambda *given: None)
        with pytest.raises(EngineError) as raised:
            read(document)
    assert (raised.value.engine, raised.value.detail) == ("pdfium", detail)


PAGE_READERS = {
    "widgets": pdfacts.widgets,
    "annotations": pdfacts.annotations,
    "paths": pdfacts.paths,
    "images": pdfacts.images,
    "glyphs": pdfacts.glyphs,
    "words": pdfacts.words,
    "lines": pdfacts.lines,
}
page_readers = pytest.mark.parametrize("read", list(PAGE_READERS.values()), ids=list(PAGE_READERS))


@page_readers
def test_every_page_reader_refuses_a_page_without_a_visible_area(read):
    with pdfacts.open(page_file(box=b"[0 0 400 0]")) as document:
        with pytest.raises(DamagedFileError) as raised:
            read(document, 0)
    assert raised.value.detail == (
        "page 0 has no visible area: media box (0.0, 0.0, 400.0, 0.0), crop box None"
    )


@page_readers
def test_every_page_reader_meets_a_failure_of_pdfium_as_the_page_is_read(read, monkeypatch):
    with pdfacts.open(HELLO) as document:
        monkeypatch.setattr(pdfium_backend.PdfiumDocument, "visible_box", failing())
        with pytest.raises(EngineError) as raised:
            read(document, 0)
    assert (raised.value.engine, raised.value.detail) == ("pdfium", "it failed")


@page_readers
def test_every_page_reader_refuses_a_page_of_too_many_forms(read):
    with pdfacts.open(THREE_FORMS, limits=Limits(max_forms_per_page=3)) as document:
        read(document, 0)
    with pdfacts.open(THREE_FORMS, limits=Limits(max_forms_per_page=2)) as document:
        with pytest.raises(LimitExceededError) as raised:
            read(document, 0)
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_forms_per_page",
        2,
        3,
    )


@page_readers
def test_every_page_reader_refuses_a_page_whose_forms_cannot_be_counted(read):
    """A content stream in a filter QPDF does not know."""
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            3: b"<< /Length 6 /Filter /NoSuchFilter >>\nstream\n/X Do\nendstream",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 3 0 R"
            b" /Resources << /XObject << /X 10 0 R >> >> >>",
            10: LINE_FORM,
        },
        1,
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=10)) as document:
        with pytest.raises(LimitUncheckedError) as raised:
            read(document, 0)
    assert (raised.value.limit, raised.value.allowed) == ("max_forms_per_page", 10)
    assert raised.value.reason == Unknown(
        UnknownReason.UNREADABLE,
        "QPDF cannot read a content stream of page 0, or warns that it misread an object of"
        " the file, or reads a name without bytes in one",
    )


# --- Lower 4: arguments, closed documents, facts built by a caller --------------------


@pytest.mark.parametrize(
    "read", [pdfacts.images, pdfacts.words, pdfacts.lines], ids=["images", "words", "lines"]
)
def test_a_reader_takes_only_a_document_of_pdfacts(read):
    with pytest.raises(TypeError):
        read(HELLO, 0)


@pytest.mark.parametrize("read", [pdfacts.annotations, pdfacts.lines], ids=["annotations", "lines"])
@pytest.mark.parametrize("index", [1, -1])
def test_a_page_the_document_does_not_have(read, index):
    with pdfacts.open(HELLO) as document:
        with pytest.raises(IndexError):
            read(document, index)


@pytest.mark.parametrize(
    "read",
    [pdfacts.annotations, pdfacts.paths, pdfacts.images],
    ids=["annotations", "paths", "images"],
)
def test_a_closed_document(read):
    with pdfacts.open(HELLO) as document:
        document.pages[0]
    with pytest.raises(ClosedError):
        read(document, 0)


@pytest.mark.parametrize(
    "given, error",
    [
        ({"data": "%PDF-1.7", "page_count": 1, "warnings": ()}, TypeError),
        ({"data": b"", "page_count": 1, "warnings": ()}, ValueError),
        ({"data": b"%PDF-1.7", "page_count": 1.0, "warnings": ()}, TypeError),
        ({"data": b"%PDF-1.7", "page_count": 0, "warnings": ()}, ValueError),
        ({"data": b"%PDF-1.7", "page_count": 1, "warnings": ["w"]}, TypeError),
        ({"data": b"%PDF-1.7", "page_count": 1, "warnings": (1,)}, TypeError),
    ],
    ids=["data a str", "data empty", "a float page count", "no page", "a list", "not a str"],
)
def test_an_edited_file_of_the_wrong_kind(given, error):
    with pytest.raises(error):
        Edited(**given)


def test_matrix_then_beyond_a_float():
    big = Matrix(1e200, 0, 0, 1e200, 0, 0)
    with pytest.raises(ValueError):
        big.then(big)
