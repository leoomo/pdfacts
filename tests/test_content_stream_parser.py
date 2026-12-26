"""The one parser of content streams, which the text, the paths, the pattern
colours and the count of forms are read with (issue #212).

Every file is built here by code from its parameters.
"""

from __future__ import annotations

import contextlib
import gc
import importlib.metadata
import io
import pathlib
import re
import subprocess
import sys
import tomllib
import warnings
import zlib
from decimal import Decimal

import pikepdf
import pytest

import pdfacts
from pdfacts import Limits, TextRules, Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.content_text import ContentGlyph
from synthetic.builder import build, stream

ROOT = pathlib.Path(__file__).resolve().parents[1]

# The page text written in most of the malformed cases: BT, /F1 at 9 pt,
# Td to (5, 5), one (a) Tj, ET — one glyph "a" at (5, 5) of size 9.
T = b"BT /F1 9 Tf 5 5 Td (a) Tj ET "


def page_file(
    content: bytes, resources: bytes = b"", extra_objects: dict[int, bytes] | None = None
) -> bytes:
    """A one-page PDF whose /F1 is Helvetica and whose content is `content`."""
    res = b"<< /Font << /F1 3 0 R >>" + (b" " + resources if resources else b"") + b" >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Resources "
        + res
        + b" /Contents 5 0 R >>",
        5: stream(content),
    }
    if extra_objects:
        objects.update(extra_objects)
    return build(objects, 1)


# ---------------------------------------------------------------------------
# No grouped-list parser left in src/


def test_no_parse_content_stream_in_src():
    for path in sorted((ROOT / "src").rglob("*.py")):
        assert "parse_content_stream" not in path.read_text(encoding="utf-8"), path


def test_all_four_content_readers_use_the_one_parser(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("pikepdf.parse_content_stream was called")

    monkeypatch.setattr(pikepdf, "parse_content_stream", forbidden)
    calls = []
    real_parse_content = qpdf_backend._parse_content

    def spy_parse_content(owner, read, *args, **kwargs):
        calls.append(owner)
        return real_parse_content(owner, read, *args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_parse_content", spy_parse_content)

    # The page shows a, sets a pattern colour and draws form /Fm (one path).
    pattern = (
        b"<< /Type /Pattern /PatternType 2 /Shading << /ShadingType 2 /ColorSpace /DeviceGray "
        b"/Coords [0 0 1 1] /Function << /FunctionType 2 /Domain [0 1] /N 1 >> >> >>"
    )
    form = stream(b"0 0 4 4 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 4 4]")
    resources = b"/Pattern << /P0 6 0 R >> /XObject << /Fm 7 0 R >>"
    data = page_file(
        T + b"/Pattern cs /P0 scn /Fm Do ",
        resources,
        {6: pattern, 7: form},
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=50)) as document:
        assert document.pages[0].index == 0  # max_forms_per_page counts via _ParsedStreams
        glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert [g.text for g in glyphs] == ["a"]
        glyphs3 = pdfacts.glyphs(document, 0, rules=TextRules.V3)
        assert [g.text for g in glyphs3] == ["a"]
        assert isinstance(pdfacts.paths(document, 0), tuple)
    # The count, the text twice, the pattern colour and the paths: the page each
    # time, and the form it draws.
    assert len(calls) >= 8


# ---------------------------------------------------------------------------
# The parser itself: operands, inline images, early stop, warnings


@pytest.mark.parametrize("count", [0, 1, 6, 7, 8, 50, 1000])
def test_parser_keeps_seven_operands_and_exact_count(count):
    operands = b" ".join(str(n).encode() for n in range(count))
    data = page_file(operands + b" cm " + operands + b" q ")
    seen = []
    qpdf = pikepdf.open(io.BytesIO(data))

    def read(op, opnds, n):
        seen.append((op, list(opnds), n))

    qpdf_backend._parse_content(qpdf.pages[0].Contents, read)
    expected_numbers = list(range(count))[-7:]
    assert seen[0] == ("cm", expected_numbers, count)
    assert seen[1] == ("q", expected_numbers, count)


def test_parser_inline_image_reported_once_and_bad_inline():
    # A complete inline image is reported once, as None with where its data
    # begins and how long it is; nothing of it reaches `read` as an operand of another operator.
    content = b"1 2 m " + b"BI /W 7 /H 3 /BPC 8 /CS /G ID xy EI " + b"3 4 l S"
    data = page_file(content)
    qpdf = pikepdf.open(io.BytesIO(data))
    seen = []
    bad = qpdf_backend._parse_content(
        qpdf.pages[0].Contents, lambda op, opnds, n: seen.append((op, list(opnds), n))
    )
    assert bad is None
    (image,) = [entry for entry in seen if entry[0] is None]
    assert image == (None, [content.index(b"xy "), 3], 2)
    normal = [entry for entry in seen if entry[0] is not None]
    assert [(op, opnds) for op, opnds, _ in normal] == [
        ("m", [1, 2]),
        ("l", [3, 4]),
        ("S", []),
    ]

    for bad_bytes in (b"BI EI ", b"BI /W 1 EI "):
        qpdf = pikepdf.open(io.BytesIO(page_file(bad_bytes)))
        assert qpdf_backend._parse_content(qpdf.pages[0].Contents, lambda *a: False)

    # An unclosed inline image header at EOF leaves nothing reported from it.
    qpdf = pikepdf.open(io.BytesIO(page_file(b"1 2 m BI /W 7 /H 3")))
    seen2 = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        bad2 = qpdf_backend._parse_content(
            qpdf.pages[0].Contents, lambda op, opnds, n: seen2.append((op, list(opnds), n))
        )
    assert bad2 is None
    assert seen2 == [("m", [1, 2], 2)]


def test_parser_stop_still_reads_to_eof_for_warnings():
    # /P0 scn sets a pattern right away, (abc leaves a string open at the end.
    # pikepdf's grouped reader warned of the open string before handing any
    # instruction to the reader; with warnings as errors that refused the page.
    # `q` comes after scn and must not be reported once read returns True;
    # (abc at EOF still leaves an operand on the stack for the warning.
    data = page_file(b"/P0 scn q (abc")
    qpdf = pikepdf.open(io.BytesIO(data))
    seen = []

    def read(op, opnds, n):
        seen.append(op)
        return True

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        qpdf_backend._parse_content(qpdf.pages[0].Contents, read)
    assert seen == ["scn"]
    assert "Unexpected end of stream" in [str(w.message) for w in caught]

    qpdf = pikepdf.open(io.BytesIO(data))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(UserWarning, match="Unexpected end of stream"):
            qpdf_backend._parse_content(qpdf.pages[0].Contents, read)


def test_context_lookup_caches_by_kind_and_name_bytes(monkeypatch):
    pdf = pikepdf.new()
    f1 = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Font))
    pdf_obj = pdf.make_indirect(
        pikepdf.Dictionary(Font=pdf.make_indirect(pikepdf.Dictionary(F1=f1)))
    )
    context = qpdf_backend._Context(pdf_obj, ("k",), pdf_obj, ("k",))
    real = qpdf_backend._Context._lookup
    calls = []

    def counting(self, kind, name):
        calls.append((kind, bytes(name)))
        return real(self, kind, name)

    monkeypatch.setattr(qpdf_backend._Context, "_lookup", counting)
    first, _ = context.lookup("/Font", pikepdf.Name.F1)
    second, _ = context.lookup("/Font", pikepdf.Name.F1)
    assert first.objgen == f1.objgen and second.objgen == f1.objgen
    assert calls == [("/Font", b"/F1")]
    context.lookup("/XObject", pikepdf.Name.F1)  # another kind: looked up
    assert len(calls) == 2
    other = qpdf_backend._Context(pdf_obj, ("other",), pdf_obj, ("other",))
    other.lookup("/Font", pikepdf.Name.F1)  # another context: looked up
    assert len(calls) == 3


def test_context_lookup_cache_is_bounded():
    pdf = pikepdf.new()
    resources = pdf.make_indirect(pikepdf.Dictionary(Font=pdf.make_indirect(pikepdf.Dictionary())))
    context = qpdf_backend._Context(resources, ("k",), resources, ("k",))
    for i in range(4200):
        context.lookup("/Font", pikepdf.Name(f"/F{i}"))
    assert len(context._lookups) <= 4096


# ---------------------------------------------------------------------------
# Guard for private pikepdf.Object._parse_stream (issue #212, decided item 4)


def test_private__parse_stream_used_for_bare_streams_and_pikepdf_pinned_exactly():
    """Why pdfacts calls pikepdf.Object._parse_stream although it is private:

    pikepdf's public `StreamParser` entry point is `Page.parse_contents`
    (`parse_contents(self, stream_parser: pikepdf._core.StreamParser)`). It is
    for pages: on a plain content stream object (not `/Subtype /Form`, such as
    a page's joined content stream in pdfacts's scratch document or a Type 3
    glyph procedure) `Page.parse_contents` parses no tokens, while a page
    dictionary's `/Contents` it reads. pdfacts reads the tokens of bare stream
    objects instruction by instruction through one `StreamParser`, and
    `pikepdf.Object` has no public method for that (`parse_content_stream`
    builds a list and goes through private `_parse_stream_grouped`). Because
    `_parse_stream` is private, pikepdf is pinned to one exact version in
    `pyproject.toml`; an upgrade is its own reviewed change (AGENTS.md rule 5).
    """
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "dependencies"
    ]
    pins = [d for d in deps if d.startswith("pikepdf")]
    assert len(pins) == 1
    match = re.fullmatch(r"pikepdf==(\d+\.\d+\.\d+)", pins[0])
    assert match is not None, f"pikepdf is not pinned to an exact version: {pins[0]}"
    pinned = match.group(1)
    assert importlib.metadata.version("pikepdf") == pinned
    assert pikepdf.__version__ == pinned

    # The stated reason, checked on objects built here.
    assert issubclass(qpdf_backend._ContentParser, pikepdf.StreamParser)
    assert callable(pikepdf.Object._parse_stream)

    pdf = pikepdf.new()
    plain = pdf.make_stream(b"0 0 10 10 re f")
    page_dict = pdf.make_indirect(
        pikepdf.Dictionary(Type=pikepdf.Name.Page, Contents=pdf.make_indirect(plain))
    )
    on_page = []
    qpdf_backend._parse_content(page_dict.Contents, lambda op, opnds, n: on_page.append(op))
    assert on_page == ["re", "f"]

    public_seen = []

    class Recorder(pikepdf.StreamParser):
        def handle_object(self, item, offset, length):
            public_seen.append(item)

        def handle_eof(self):
            pass

    # Public entry point: reads a page dictionary's /Contents, nothing on the
    # plain stream itself.
    pikepdf.Page(page_dict).parse_contents(Recorder())
    assert len(public_seen) == 6  # 0, 0, 10, 10, re, f: 4 numbers and 2 operators
    public_seen.clear()
    pikepdf.Page(plain).parse_contents(Recorder())
    assert public_seen == []


def test_stream_callback_types_for_operand_dispatch():
    # The parser uses one type code per native object. In particular a null
    # must stay distinct from all the native kinds and the inline image data
    # must arrive separately from its ID and EI.
    seen = []

    class Recorder(pikepdf.StreamParser):
        def handle_object(self, item, offset, length):
            seen.append(item._type_code if type(item) is pikepdf.Object else type(item))

        def handle_eof(self):
            pass

    with pikepdf.new() as pdf:
        content = pdf.make_stream(
            b"null true 12345 3.125 (text) /LongName [1 2] << /A 1 >> op BI /W 1 /H 1 ID x EI"
        )
        pikepdf.Object._parse_stream(content, Recorder())
    kind = pikepdf.ObjectType
    assert seen == [
        type(None),
        bool,
        int,
        Decimal,
        kind.string,
        kind.name_,
        kind.array,
        kind.dictionary,
        kind.operator,
        kind.operator,
        kind.name_,
        int,
        kind.name_,
        int,
        kind.operator,
        kind.inlineimage,
        kind.operator,
    ]


# ---------------------------------------------------------------------------
# The 35 malformed contents of mal.py, expected values from construction


# Expectation codes and their construction facts. In every non-ABAB shown
# case the only string drawn is (a) in a T block: BT /F1 9 Tf 5 5 Td (a) Tj ET.
# Two such blocks each draw "a" at (5, 5) of size 9 (BT resets the text line
# matrix, so both origins are (5, 5)); the two overlapping "a" glyphs group
# into one word and one line whose text is "aa".
_SHOWN = {
    "A": {"glyphs": 1, "gtext": "a", "words": (1, "a"), "lines": (1, "a")},
    "AA": {"glyphs": 2, "gtext": "aa", "words": (1, "aa"), "lines": (1, "aa")},
    # [(a) -5 (b)] TJ shows (a) and (b); (a) ' shows a; 1 2 (b) " sets word and
    # char spacing and shows b -> "abab", spaced into 2 words and 2 lines.
    "ABAB": {"glyphs": 4, "gtext": "abab", "words": (2, "abab"), "lines": (2, "abab")},
    "EMPTY": {"glyphs": 0, "gtext": "", "words": (0, ""), "lines": (0, "")},
}

# (content, expectation, construction reason)
MALFORMED_CASES = [
    (T, "A", "one complete T run"),
    (T + b"(b", "UNREAD", "(b is an unclosed string: QPDF warns while reading the content"),
    (
        T + b"1 2",
        "A",
        "trailing numbers 1 2 are operands with no operator after them and show nothing",
    ),
    (T + b"<<", "UNREAD", "unclosed dictionary << makes QPDF warn at EOF"),
    (T + b"[1 2", "UNREAD", "unclosed array [1 2 makes QPDF warn at EOF"),
    (
        T + b"BI /W 1 /H 1 /BPC 8 /CS /G ID x EI " + T,
        "AA",
        "complete inline image between two T runs draws no text",
    ),
    (
        T + b"BI EI " + T,
        "INVALID",
        "BI EI has EI before ID and image data (ISO 32000-1 8.9.3); "
        "invalid-in-file, not EngineError",
    ),
    (T + b"ID EI " + T, "UNREAD", "ID outside an inline image makes QPDF warn"),
    (
        T + b"EI " + T,
        "AA",
        "stray EI outside an inline image is ignored with no QPDF warning, so both T runs show",
    ),
    (
        T + b"BI /W 1 " + T,
        "A",
        "unclosed inline image header: everything after BI stays in its header",
    ),
    (
        T + b"BI /W 1 ID xxxx" + T,
        "UNREAD",
        "ID then data with no EI: QPDF warns reading inline image data",
    ),
    (
        T + b"BI /W 1 BI ID x EI " + T,
        "AA",
        "second BI in header followed by complete inline image; text on either side",
    ),
    (T + b"Q Q " + T, "AA", "unbalanced Q does not stop text; no QPDF warning"),
    (T + b"q q " + T, "AA", "extra q saved states only"),
    (T + b"qq " + T, "AA", "unknown operator token qq is ignored by QPDF and by text rules"),
    (T + b"QQ " + T, "AA", "unknown token QQ is ignored"),
    (
        T + b") " + T,
        "INVALID",
        ") is not a valid operand for Tj and QPDF warns; strict operand rule",
    ),
    (T + b"> " + T, "INVALID", "stray > token makes QPDF warn and invalid text content"),
    (T + b"} " + T, "INVALID", "stray } token makes QPDF warn and invalid text content"),
    (
        T + b"1 0 R " + T,
        "AA",
        "1 0 R tokenizes as numbers and operator token R, not text operands; no warning",
    ),
    (
        T + b"[1 0 R] TJ " + T,
        "INVALID",
        "[1 0 R] TJ holds an operator token R inside TJ's string array (not a string or number); "
        "invalid-in-file, not EngineError",
    ),
    (b"BT /F1 9 Tf (a) Tj (b", "UNREAD", "second string (b unclosed at EOF: QPDF warns"),
    (b"BT /F1 9 Tf 1 Td (a) Tj ET", "INVALID", "Td has one operand instead of two"),
    (
        b"BT /F1 9 Tf /x (a) Tj ET",
        "INVALID",
        "Tj gets two operands /x and (a) where it takes one string",
    ),
    (
        T + b"<zz> Tj " + T,
        "INVALID",
        "<zz> is a broken hex string: not a string operand for Tj, so invalid-in-file "
        "(operand check precedes the warning check)",
    ),
    (
        T + b"endstream " + T,
        "AA",
        "endstream outside a stream is an unknown operator token to QPDF's content parser",
    ),
    (T + b"obj " + T, "AA", "obj outside an indirect object is an unknown operator token"),
    (
        T + b"/Fx#zz 9 Tf " + T,
        "INVALID",
        "#zz is an invalid name escape: Tf font name operand has no valid name bytes, "
        "so invalid-in-file (operand check precedes the warning check)",
    ),
    (
        T + b"\x80\xff " + T,
        "INVALID",
        "an operator that is not UTF-8",
    ),
    (
        b"BT /F1 9 Tf [(a) -5 (b)] TJ (a) ' 1 2 (b) \" T* ET",
        "ABAB",
        "TJ array with strings and number plus ' and \" operators shows four glyphs a b a b",
    ),
    (
        T + b"<</A 1>> BDC " + T + b"EMC",
        "AA",
        "well-formed marked content wrapper BDC/EMC around two T runs",
    ),
    (b"", "EMPTY", "empty content stream shows nothing"),
    (b"%x", "EMPTY", "a comment only shows nothing"),
    (T + b"\x00" + T, "AA", "NUL byte is whitespace to QPDF between the two T runs"),
    (
        T + b"BI /W 1 /H 1 /F /Fl ID " + b"\x80" * 40 + b" EI " + T,
        "AA",
        "complete FlateDecode inline image with raw bytes then EI between two T runs",
    ),
]


def _mal_pdf(content: bytes) -> bytes:
    """The file mal.py's builder made: page with /MediaBox [0 0 600 600],
    /Contents stream object 4, /F1 Helvetica font object 5."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        4: stream(content),
        5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    return build(objects, 1)


@pytest.mark.parametrize(
    "content, kind, why", MALFORMED_CASES, ids=[f"mal-{i}" for i in range(len(MALFORMED_CASES))]
)
def test_malformed_contents_thirty_five_cases(content, kind, why):
    assert len(MALFORMED_CASES) == 35
    data = _mal_pdf(content)

    for rules in (TextRules.V2, TextRules.V3):
        with pdfacts.open(data) as document:
            if kind == "UNREAD" or kind == "INVALID":
                expected_reason = (
                    UnknownReason.UNREADABLE if kind == "UNREAD" else UnknownReason.INVALID
                )
                for fn in (pdfacts.glyphs, pdfacts.words, pdfacts.lines):
                    value = fn(document, 0, rules=rules)
                    assert isinstance(value, Unknown), (kind, why, fn.__name__, value)
                    assert value.reason is expected_reason, (why, fn.__name__, value)
            else:
                facts = _SHOWN[kind]
                glyphs = pdfacts.glyphs(document, 0, rules=rules)
                assert not isinstance(glyphs, Unknown)
                assert len(glyphs) == facts["glyphs"]
                assert "".join(g.text for g in glyphs) == facts["gtext"]
                for g in glyphs:
                    assert g.size == 9.0
                    if kind in ("A", "AA"):
                        assert (g.origin.x, g.origin.y) == (5.0, 5.0)
                words = pdfacts.words(document, 0, rules=rules)
                lines = pdfacts.lines(document, 0, rules=rules)
                assert (len(words), "".join(w.text for w in words)) == facts["words"]
                assert (len(lines), "".join(line.text for line in lines)) == facts["lines"]

    # V1 (PDFium) and paths() are untouched and answer on all 35.
    with pdfacts.open(data) as document:
        v1 = pdfacts.glyphs(document, 0, rules=TextRules.V1)
        assert isinstance(v1, tuple)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert pdfacts.paths(document, 0) == ()


# ---------------------------------------------------------------------------
# What a stream says is not lost on the way to its reader

FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 30 30]"
GREEN = b"0 1 0 rg 10 5 5 5 re f "


def drawing(content: bytes) -> bytes:
    """A page that can draw the form /X, a rectangle."""
    return page_file(content, b"/XObject << /X 6 0 R >>", {6: stream(b"0 0 4 4 re f", FORM)})


@pytest.mark.parametrize(
    "content",
    [
        # QPDF takes the byte 0x0B for white space and begins an image, PDFium
        # reads another operator and draws both forms.
        b"BI\x0b /X Do 1 0 0 1 30 0 cm /X Do",
    ],
)
def test_forms_after_a_bi_are_counted(content):
    with pdfacts.open(drawing(content), limits=Limits(max_forms_per_page=1)) as document:
        with pytest.raises(pdfacts.LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.found == 2


def test_forms_between_a_bi_and_an_id_leave_the_page_unchecked():
    """QPDF reads both Do and begins an image at the ID, which no header of
    BI precedes for it; PDFium may take the operators for the header's
    entries. Where the image ends is not known, so the page is refused
    (the review of #266, round 8b); it was counted 2 before."""
    data = drawing(b"BI /X Do /X Do ID x EI")
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        with pytest.raises(pdfacts.LimitUncheckedError):
            document.pages[0]


@pytest.mark.parametrize(
    "content",
    [
        b"BI\x0b /Pattern cs 0 0 6 6 re f EI",
        GREEN + b"BI /Pattern cs ID x EI",
    ],
)
def test_a_colour_the_engines_may_read_otherwise_stays_unknown(content):
    with pdfacts.open(drawing(content)) as document:
        found = pdfacts.paths(document, 0)
    assert found
    assert all(isinstance(path.fill_colour, Unknown) for path in found)


def test_a_do_with_extra_operands_gives_unknown_paths():
    # Nine operands on the stack before Do (an array holding an operator,
    # seven numbers and one name): #276 refuses Do unless its operands are
    # exactly one name.
    with pdfacts.open(drawing(b"[1 0 R] 1 2 3 4 5 6 7 /X Do")) as document:
        found = pdfacts.paths(document, 0)
        pictures = pdfacts.images(document, 0)
    assert found == Unknown(UnknownReason.INVALID, "Do with operands ISO 32000-1 does not allow")
    assert pictures == ()


def test_a_colour_stays_known_beside_an_operator_with_many_operands():
    content = GREEN + b"/Pattern cs 1 2 3 4 5 6 7 8 MP"
    with pdfacts.open(drawing(content)) as document:
        (path,) = pdfacts.paths(document, 0)
    assert (path.fill_colour.red, path.fill_colour.green, path.fill_colour.blue) == (0, 255, 0)


@pytest.mark.parametrize("more", [0, 5, 6, 7, 8, 20])
def test_an_operand_that_holds_an_operator_is_met_however_many_follow(more):
    broken = b"[1 0 R] " + b"1 " * more
    with pdfacts.open(drawing(broken + b"/X Do"), limits=Limits(max_forms_per_page=50)) as document:
        with pytest.raises(pdfacts.LimitUncheckedError):
            document.pages[0]
    for op in (b"BDC ", b"gs ", b"Tj ", b"q "):
        for content in (broken + op + T, T + broken + op):
            with pdfacts.open(page_file(content)) as document:
                value = pdfacts.glyphs(document, 0, rules=TextRules.V2)
            assert isinstance(value, Unknown) and value.reason is UnknownReason.INVALID, content


@pytest.mark.parametrize(
    "content, limits",
    [(b"1 Td (bad", None), (T + T + b"(bad", Limits(max_items_per_page=1))],
    ids=["the text is invalid", "too many glyphs"],
)
@pytest.mark.parametrize("rules", [TextRules.V2, TextRules.V3])
def test_the_warnings_are_those_of_the_whole_content(content, limits, rules):
    with pdfacts.open(page_file(content), limits=limits) as document:
        if limits is None:
            value = pdfacts.glyphs(document, 0, rules=rules)
            assert isinstance(value, Unknown) and value.reason is UnknownReason.INVALID
        else:
            with pytest.raises(pdfacts.LimitExceededError):
                pdfacts.glyphs(document, 0, rules=rules)
        assert any("EOF while reading token" in str(text) for text in document.warnings)


@pytest.mark.parametrize("depth", [10, 400])
def test_operands_that_lie_deep_in_one_another_cost_no_text(depth):
    nested = b"/Span << /K " + b"[" * depth + b"1" + b"]" * depth + b" >> BDC "
    with pdfacts.open(page_file(nested + T + b"EMC")) as document:
        for rules in (TextRules.V2, TextRules.V3):
            glyphs = pdfacts.glyphs(document, 0, rules=rules)
            assert [glyph.text for glyph in glyphs] == ["a"]


@pytest.mark.parametrize("ending", [b"R] ", b"] "])
def test_an_operand_is_looked_into_once_for_each_operator(monkeypatch, ending):
    looked = []
    real = qpdf_backend._operands_groupable
    monkeypatch.setattr(
        qpdf_backend, "_operands_groupable", lambda operands: looked.append(1) or real(operands)
    )
    qpdf = pikepdf.open(io.BytesIO(page_file(b"[1 0 " + ending + b"[1] " * 100 + b"/X Do")))
    qpdf_backend._parse_content(
        qpdf.pages[0].Contents, lambda *found: None, qpdf_backend._PARSE_OPS_MAP
    )
    # 94 leave: a broken one is known from the first look, a sound one is gone.
    assert len(looked) == (1 if b"R" in ending else 95)


@pytest.mark.parametrize(
    ("ending", "limits"),
    [(b"1 Td", None), (b"", Limits(max_items_per_page=50))],
    ids=["the text is invalid", "too many glyphs"],
)
def test_a_page_that_fails_leaves_nothing_behind(ending, limits):
    """Not until Python looks for cycles, either."""
    gc.collect()
    gc.disable()
    try:
        for _ in range(3):
            with pdfacts.open(page_file(T * 100 + ending), limits=limits) as document:
                with contextlib.suppress(pdfacts.LimitExceededError):
                    pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert not [one for one in gc.get_objects() if isinstance(one, ContentGlyph)]
    finally:
        gc.enable()


def test_a_reading_that_fails_after_its_reader_leaves_nothing_behind():
    """The broken operand ends the count, the operand at the end the reading."""
    gc.collect()
    gc.disable()
    try:
        for _ in range(3):
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                with pdfacts.open(
                    drawing(b"[1 0 R] /X Do 1"), limits=Limits(max_forms_per_page=4)
                ) as document:
                    with contextlib.suppress(pdfacts.LimitUncheckedError):
                        document.pages[0]
        left = [one for one in gc.get_objects() if type(one) is qpdf_backend._ContentParser]
        assert not left
    finally:
        gc.enable()


def test_an_image_without_its_bi_costs_no_text():
    with pdfacts.open(page_file(T + b"ID x EI " + T)) as document:
        glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
    assert [glyph.text for glyph in glyphs] == ["a", "a"]


def test_what_ends_a_program_ends_the_reading_at_once():
    qpdf = pikepdf.open(io.BytesIO(page_file(b"q Q q")))
    seen = []

    def read(op, operands, count):
        seen.append(op)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        qpdf_backend._parse_content(qpdf.pages[0].Contents, read)
    assert seen == ["q"]


# ---------------------------------------------------------------------------
# A content that repeats one operator, in a process of its own

# Started through a small Python process, not from pytest: on Linux a child's
# peak can include the memory of its parent's address space before exec, and a
# large floor would hide the growth this test looks for (#255).
SMALL_PARENT = (
    "import subprocess, sys; "
    "sys.exit(subprocess.run([sys.executable, '-c', sys.argv[1]], timeout=120).returncode)"
)


_CHILD = r"""
import resource, sys, warnings
import pdfacts

warnings.simplefilter("ignore")
data = sys.stdin.buffer.read()


def peak():
    used = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return used / 2**20 if sys.platform == "darwin" else used / 2**10


with pdfacts.open(data, limits=pdfacts.Limits(max_forms_per_page=1000)) as document:
    for page in (0, 1):
        glyphs = pdfacts.glyphs(document, page, rules=pdfacts.TextRules.V2)
        paths = pdfacts.paths(document, page)
        print(len(glyphs), len(paths), peak())
"""


@pytest.mark.parametrize("unit", [b"q Q ", b"0 g ", b"1 ", b"/X Do ", b"/A cs "])
def test_memory_does_not_grow_with_the_operators_of_a_content(unit):
    """1 MiB of one operator, on the second page, after a page that has it once.
    With a list of the operators, the least of these took 77 MiB more
    (measured on macOS arm64)."""
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] /Resources << >> /Contents %d 0 R >>"
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
            3: page % 4,
            4: stream(unit),
            5: page % 6,
            6: stream(zlib.compress(unit * (2**20 // len(unit))), b"/Filter /FlateDecode"),
        },
        1,
    )
    done = subprocess.run(
        [sys.executable, "-c", SMALL_PARENT, _CHILD], input=data, capture_output=True, timeout=180
    )
    assert done.returncode == 0, done.stderr[-1000:]
    (*first, before), (*second, after) = (
        map(float, line.split()) for line in done.stdout.splitlines()
    )
    assert first == second == [0, 0]
    assert after - before < 40


def test_a_form_drawn_in_many_contexts_is_read_once_for_the_count(monkeypatch):
    """Each of 50 forms has resources of its own, in which it draws form 8;
    that one has none, and draws what theirs name /Y: form 9."""
    read = []
    real = qpdf_backend._parse_content
    monkeypatch.setattr(
        qpdf_backend,
        "_parse_content",
        lambda owner, *a, **k: read.append(owner) or real(owner, *a, **k),
    )
    form = b"/Type /XObject /Subtype /Form /BBox [0 0 9 9] "
    own = form + b"/Resources << /XObject << /X 8 0 R /Y 9 0 R >> >>"
    numbers = range(10, 60)
    names = b" ".join(b"/F%d %d 0 R" % (n, n) for n in numbers)
    data = page_file(
        b" ".join(b"/F%d Do" % n for n in numbers),
        b"/XObject << " + names + b" >>",
        {
            8: stream(b"/Y Do /Y Do", form),
            9: stream(b"", form),
            **{n: stream(b"/X Do", own) for n in numbers},
        },
    )
    # For each of the 50: itself, form 8, and form 9 twice.
    count = 50 * 4
    with pdfacts.open(data, limits=Limits(max_forms_per_page=count)) as document:
        assert document.pages[0].index == 0
    assert len(read) == 1 + 50 + 2
    with pdfacts.open(data, limits=Limits(max_forms_per_page=count - 1)) as document:
        with pytest.raises(pdfacts.LimitExceededError):
            _ = document.pages[0].geometry
